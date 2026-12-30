import { useCallback, useEffect, useRef } from "react";
import type { Projection, Segment } from "./api";
import type { HighlightTarget } from "./legendData";
import type { Mat3, Vec3 } from "./rotation";
import { getGraticule } from "./rotation";
import { useRotationDrag } from "./rotationDrag";
import { COASTLINE_HALO_RGB, COASTLINE_RGB } from "./inspectorDrawing";
import { ScreenProjector, trueLatLonDegAt } from "./screenProjector";

interface Props {
  imageBase64?: string | null;
  imageUrl?: string | null;
  onImagePainted?: (source: string) => void;
  // width/height: the canvas's backing-store resolution, matching the image's own pixel
  // dimensions (see api.ts's renderWorld). displayWidth/displayHeight: its CSS size --
  // requesting a higher backing-store resolution than the CSS size is what makes the map
  // render sharper (retina-style) without taking up more room on the page.
  width: number;
  height: number;
  displayWidth: number;
  displayHeight: number;
  projection: Projection;
  // The currently *committed* view rotation (see rotation.ts) -- each new drag starts from
  // this and composes its own incremental rotation on top; a completed drag is reported back
  // via onRotationCommitted, which the parent stores and re-renders with.
  rotation: Mat3;
  // Fired continuously while the user drags (long-press then move) with the map center's
  // live lat/lon under the *in-progress* rotation -- needed because the real legend is baked
  // server-side into the PNG and can't update mid-drag (see docs/simulation-model/maps-and-inspectors.md#views-at-a-glance).
  onRotationPreview: (latDeg: number, lonDeg: number) => void;
  onRotationCommitted: (rotation: Mat3) => void;
  // Legend-click-to-highlight (Biome and Combined views -- see Legend.tsx/App.tsx): when set,
  // every decoded pixel that isn't classified as `selected` is faded toward gray so the
  // selected swatch's cells visibly pop against the rest of the map (see applyHighlight
  // below). `null`/omitted paints the decoded frame as-is, same as before this feature existed.
  highlightTarget?: HighlightTarget | null;
  // Elevation & Biome / Elevation / Biome views only (App.tsx passes it just for those): a
  // plain click -- not a drag -- reports the clicked point's true-frame lat/lon plus its
  // position in display (CSS) pixels, for the click-to-inspect popup App renders over the
  // map. A click outside the projected globe silhouette reports null (dismiss the popup).
  // Omitted on every other view, which leaves a click doing nothing, exactly as before.
  onProbe?: (probe: { displayX: number; displayY: number; latDeg: number; lonDeg: number } | null) => void;
  // The "Points" (platesDetail) debug view's selected-node highlight (see App.tsx's
  // pointProbe): the selected node's world xyz, drawn as a dot on top of the base frame.
  // `null`/omitted draws nothing extra. Unlike highlightTarget (a per-pixel dim filter on the
  // *decoded* frame), this is an actual point, always projected fresh through the current
  // view rotation -- so, like the graticule, it's redrawn every drag frame at the live
  // preview rotation, not baked into the image.
  highlightPoint?: [number, number, number] | null;
  // Biome and Combined mode both encode a per-pixel *dominant* biome id in the PNG's alpha
  // channel (see backend render_image.py's COMBINED_LAKE_ID_CODE comment / legendData.ts) --
  // both views now blend a boundary cell's RGB toward its runner-up class, so RGB alone no
  // longer identifies a pixel's class. When true, every painted frame gets a full-canvas pass
  // that reads those ids and then resets alpha to fully opaque -- the 237..255 alpha spread is
  // a data channel, not meant to actually composite.
  alphaEncodedIds?: boolean;
  // While a background animation holds the world lock (see App.tsx), the rotate-drag + probe
  // click are inert -- a rotation/render there would only 503.
  interactionDisabled?: boolean;
  // The current world's coastline (land/lake/ocean boundary), same data LakeInspector/
  // RiverInspector/PlatesAndFaults already draw -- see App.tsx's coastlineSegments. Only
  // drawn during the rotate-drag preview (see drawGraticule below, issue #157): the idle
  // path already shows the real server-rendered frame, which draws its own coastline where
  // the view calls for one. Empty/omitted before the first step (climate_cache doesn't
  // exist yet) just means no outline is drawn, same as every other coastline consumer.
  coastlineSegments?: Segment[];
  // Map overlays (#1132, see mapOverlays.ts): transparent PNG sources, bottom first, drawn over
  // the base frame for the same projection/rotation/size. Composited here rather than baked
  // into the base render so each overlay is one cached image whatever else is on. Pass a
  // memoized array: a new identity re-syncs the decoded images.
  overlayImages?: string[];
}

const BACKGROUND = "#0b1020";
const GRATICULE_COLOR = "rgba(235, 238, 245, 0.85)";
const GRATICULE_LINE_WIDTH = 1;
// A graticule line segment longer than this multiple of the line's own median segment length
// is skipped -- the same "don't draw across a projection discontinuity" technique
// render_image.py's _stroke_robust_loop uses for plate boundaries.
const SEGMENT_BREAK_FACTOR = 6;
// How much a non-matching pixel's grayscale brightness is scaled down by when a legend
// highlight is active -- low enough that landmass/ocean shapes are still legible as context,
// enough contrast that the exact-match biome cells still read as clearly "lit up" next to it.
const HIGHLIGHT_DIM_FACTOR = 0.35;

// Neither the Biome nor the Combined view matches on color: both blend a boundary cell's RGB
// toward its runner-up class (see backend app/render_image.py's _biome_blend_rgb), so a pixel's
// RGB alone no longer reliably identifies its class. Each carries its per-pixel *dominant*
// (>50% share) biome id in the alpha channel instead (see legendData.ts's highlightTargetFor /
// the `idCodes` branch below), read straight off each pixel with no color-distance ambiguity
// and no risk of two biomes' colors colliding.
//
// The elevReason debug view still matches on color (see legendData.ts) -- every pixel there is
// exactly one of a small fixed palette, no blending -- so `classifyPixel` stays for that case:
// nearest-neighbor across the *entire* palette, not just a within-tolerance check against the
// selected label's own colors, so one label's highlight can't bleed into a neighbour whose
// color lands nearby. `tolerance` bounds how far the *closest* match can be before a pixel
// counts as belonging to no known label at all (coastline overlay, etc).
function classifyPixel(r: number, g: number, b: number, palette: HighlightTarget["palette"], tolerance2: number): string | null {
  let bestLabel: string | null = null;
  let bestDist2 = Infinity;
  for (const entry of palette) {
    for (const [cr, cg, cb] of entry.colors) {
      const dr = r - cr, dg = g - cg, db = b - cb;
      const dist2 = dr * dr + dg * dg + db * db;
      if (dist2 < bestDist2) {
        bestDist2 = dist2;
        bestLabel = entry.label;
      }
    }
  }
  return bestDist2 <= tolerance2 ? bestLabel : null;
}

// Paints the highlight dim-filter and/or (for alpha-encoded-id frames) resets alpha to
// opaque, in a single full-canvas pixel pass. Called on every frame when `alphaEncodedIds`
// so the encoded 237..255 alpha never actually composites; called only while a highlight is
// active otherwise. A no-op combination (no highlight, no alpha reset) skips the pass.
function applyHighlight(
  ctx: CanvasRenderingContext2D,
  width: number,
  height: number,
  target: HighlightTarget | null,
  resetAlpha: boolean,
): void {
  if (!target && !resetAlpha) return;
  const tolerance2 = target ? target.tolerance * target.tolerance : 0;
  const idCodes = target?.idCodes ?? null;
  const imageData = ctx.getImageData(0, 0, width, height);
  const data = imageData.data;
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i], g = data[i + 1], b = data[i + 2];
    const matches = target
      ? idCodes
        ? idCodes.includes(255 - data[i + 3])
        : classifyPixel(r, g, b, target.palette, tolerance2) === target.selected
      : true;
    if (!matches) {
      const gray = (0.3 * r + 0.59 * g + 0.11 * b) * HIGHLIGHT_DIM_FACTOR;
      data[i] = gray;
      data[i + 1] = gray;
      data[i + 2] = gray;
    }
    if (resetAlpha) data[i + 3] = 255;
  }
  ctx.putImageData(imageData, 0, 0);
}

// All map drawing (fill colors, plate boundaries/poles/rotation arcs, per-plate node
// dots) happens server-side per requested view -- see backend app/render_image.py. This
// component decodes the returned PNG and paints it onto the canvas, and additionally handles
// the long-press-and-drag "rotate the planet" gesture (see rotationDrag.ts): while dragging,
// it draws a cheap wireframe graticule preview client-side (see rotation.ts) instead of
// re-requesting the real, much more expensive, detailed render on every mouse move.
// Every getContext("2d") call must pass the same options or the browser returns null on a
// mismatched re-request. willReadFrequently: the highlight / alpha-reset passes call
// getImageData on most frames.
const CTX_OPTIONS: CanvasRenderingContext2DSettings = { willReadFrequently: true };

export default function MapCanvas({
  imageBase64, imageUrl, onImagePainted, width, height, displayWidth, displayHeight, projection, rotation,
  onRotationPreview, onRotationCommitted, highlightTarget, onProbe, alphaEncodedIds, highlightPoint, interactionDisabled,
  coastlineSegments, overlayImages,
}: Props) {
  const imageSource = imageUrl ?? (imageBase64 ? `data:image/png;base64,${imageBase64}` : null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  // One Image element, reused for the component's whole lifetime rather than a fresh
  // `new Image()` per update -- lazily created here (the standard ref-during-render pattern
  // for a one-time, non-render-affecting object) since it doesn't depend on any prop.
  const imgRef = useRef<HTMLImageElement | null>(null);
  if (imgRef.current === null) {
    imgRef.current = new Image();
  }
  // Read from the highlight-toggle effect below without also making the (decode-driven) base
  // paint effect re-run just because the highlight selection changed.
  const highlightTargetRef = useRef(highlightTarget);
  highlightTargetRef.current = highlightTarget;
  const alphaEncodedIdsRef = useRef(alphaEncodedIds);
  alphaEncodedIdsRef.current = alphaEncodedIds;
  // Read from both the idle-path repaint (paintDecodedFrame) and the drag-preview path
  // (drawGraticule) without either needing highlightPoint/rotation in its own dependency
  // array -- same "ref updated every render" trick as highlightTargetRef above.
  const highlightPointRef = useRef(highlightPoint);
  highlightPointRef.current = highlightPoint;
  const rotationRef = useRef(rotation);
  rotationRef.current = rotation;
  // Decoded overlay images by source, and the sources to draw (in order) for this render.
  const overlayCacheRef = useRef(new Map<string, HTMLImageElement>());
  const overlaySourcesRef = useRef<string[]>([]);
  overlaySourcesRef.current = overlayImages ?? [];

  // Draws every overlay that has finished decoding; one still loading is skipped and painted
  // by its own onload (see the overlay effect below).
  const drawOverlays = (ctx: CanvasRenderingContext2D) => {
    for (const source of overlaySourcesRef.current) {
      const overlay = overlayCacheRef.current.get(source);
      if (overlay?.complete && overlay.naturalWidth > 0) ctx.drawImage(overlay, 0, 0, width, height);
    }
  };

  // Draws highlightPoint on top of whatever's already on the canvas, through `projector`
  // (built on the committed `rotation` when idle, or the live drag `previewRotation` when
  // dragging -- see drawGraticule below).
  const drawHighlightPoint = (ctx: CanvasRenderingContext2D, projector: ScreenProjector) => {
    const point = highlightPointRef.current;
    if (!point) return;
    const pixelScale = width / 1100;
    const [px, py] = projector.point(point as Vec3);
    ctx.fillStyle = "#ff3b3b";
    ctx.beginPath();
    ctx.arc(px, py, 3.8 * pixelScale, 0, Math.PI * 2);
    ctx.fill();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = Math.max(1, pixelScale);
    ctx.stroke();
  };

  // Draws the already-decoded frame plus, if a legend highlight is active, the dim-filter on
  // top of it -- shared by both the initial decode (below) and the highlight-toggle effect, so
  // toggling a legend swatch doesn't need a fresh server render to update the map. Reads
  // highlightTarget via a ref (not a direct closure) so its identity only changes with
  // width/height, not with the highlight selection -- see that effect's own comment for why.
  const paintDecodedFrame = useCallback(() => {
    const canvas = canvasRef.current;
    const img = imgRef.current;
    const ctx = canvas?.getContext("2d", CTX_OPTIONS);
    if (!canvas || !img || !ctx) return;
    // "copy" (not the default "source-over") so the source's alpha replaces the destination
    // rather than compositing over the retained previous frame -- keeps the flicker fix (still
    // one full-canvas paint) while leaving Combined's alpha-encoded ids intact to read back.
    ctx.globalCompositeOperation = "copy";
    ctx.drawImage(img, 0, 0, width, height);
    ctx.globalCompositeOperation = "source-over";
    applyHighlight(ctx, width, height, highlightTargetRef.current ?? null, alphaEncodedIdsRef.current ?? false);
    // After the highlight pass: it reads the base frame's alpha-encoded ids, and an overlay
    // isn't dimmed by a legend highlight.
    drawOverlays(ctx);
    drawHighlightPoint(ctx, new ScreenProjector(projection, rotationRef.current, width, height));
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [width, height, projection]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const img = imgRef.current;
    if (!canvas || !img) return;
    const ctx = canvas.getContext("2d", CTX_OPTIONS);
    if (!ctx) return;

    if (!imageSource) {
      // A frame still decoding must not paint over the cleared canvas when it lands.
      img.onload = null;
      ctx.fillStyle = BACKGROUND;
      ctx.fillRect(0, 0, width, height);
      return;
    }

    // The flicker fix: don't clear the canvas up front. The previous frame stays on screen,
    // fully intact, right up until the new one has actually finished decoding -- then
    // drawImage swaps it in with a single paint covering the whole canvas, so there's never
    // a moment where the canvas shows neither frame. Reassigning .src on the same element
    // (rather than creating a new Image) also means a still-decoding previous frame is
    // simply superseded -- the browser never fires onload for an aborted load, so stepping
    // faster than a decode completes can't paint a stale frame after a newer one.
    img.onload = () => {
      paintDecodedFrame();
      onImagePainted?.(imageSource);
    };
    img.src = imageSource;
  }, [imageSource, width, height, paintDecodedFrame, onImagePainted]);

  useEffect(() => {
    const img = imgRef.current;
    return () => {
      if (img) img.onload = null;
    };
  }, []);

  // Re-applies (or clears) the highlight filter the instant the legend selection changes,
  // without waiting for a fresh render -- the image element already holds the fully decoded
  // frame at this point, so it can be redrawn synchronously. Deliberately keyed on
  // highlightTarget alone (imageSource/paintDecodedFrame omitted from deps on purpose): this
  // effect exists to react to the highlight selection specifically, not to re-run
  // redundantly, one render after the effect above, on every image change too.
  useEffect(() => {
    if (imageSource && imgRef.current?.complete) paintDecodedFrame();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightTarget]);

  // Same "redraw the already-decoded frame in place" trick as the highlightTarget effect
  // above, so selecting a new point (see App.tsx's pointProbe) repaints instantly rather than
  // waiting on a fresh server render.
  useEffect(() => {
    if (imageSource && imgRef.current?.complete) paintDecodedFrame();
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [highlightPoint]);

  // Keeps the decoded overlay images in step with `overlayImages`: a removed overlay disappears
  // at once, an added one appears as soon as it decodes, and the base frame is never refetched.
  const repaintRef = useRef(() => {});
  repaintRef.current = () => {
    if (imageSource && imgRef.current?.complete) paintDecodedFrame();
  };
  useEffect(() => {
    const cache = overlayCacheRef.current;
    const wanted = new Set(overlayImages ?? []);
    for (const [source, overlay] of cache) {
      if (!wanted.has(source)) {
        overlay.onload = null;
        cache.delete(source);
      }
    }
    for (const source of wanted) {
      if (cache.has(source)) continue;
      const overlay = new Image();
      overlay.onload = () => repaintRef.current();
      overlay.src = source;
      cache.set(source, overlay);
    }
    repaintRef.current();
  }, [overlayImages]);

  const drawGraticule = (previewRotation: Mat3) => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d", CTX_OPTIONS);
    const img = imgRef.current;
    if (!canvas || !ctx || !img) return;
    if (imageSource) {
      // Fill first so a Combined frame's sub-255 alpha (see alphaEncodedIds) blends onto solid
      // background rather than showing the page through, then draws effectively opaque.
      if (alphaEncodedIds) {
        ctx.fillStyle = BACKGROUND;
        ctx.fillRect(0, 0, width, height);
      }
      ctx.drawImage(img, 0, 0, width, height);
      drawOverlays(ctx);
    } else {
      ctx.fillStyle = BACKGROUND;
      ctx.fillRect(0, 0, width, height);
    }

    const projector = new ScreenProjector(projection, previewRotation, width, height);
    ctx.strokeStyle = GRATICULE_COLOR;
    ctx.lineWidth = GRATICULE_LINE_WIDTH * (width / 1100);

    for (const line of getGraticule()) {
      const pixels = line.points.map((p) => projector.point(p));
      const segLengths: number[] = [];
      for (let i = 0; i < pixels.length - 1; i++) {
        segLengths.push(Math.hypot(pixels[i + 1][0] - pixels[i][0], pixels[i + 1][1] - pixels[i][1]));
      }
      const sorted = segLengths.filter(Number.isFinite).sort((a, b) => a - b);
      const median = sorted[Math.floor(sorted.length / 2)] || 0;
      const breakThreshold = Math.max(median * SEGMENT_BREAK_FACTOR, 20 * (width / 1100));

      ctx.beginPath();
      let penDown = false;
      for (let i = 0; i < pixels.length; i++) {
        if (i > 0 && segLengths[i - 1] > breakThreshold) penDown = false;
        // A far-side point on the globe (see ScreenProjector) lifts the pen too.
        if (Number.isNaN(pixels[i][0])) {
          penDown = false;
          continue;
        }
        if (!penDown) {
          ctx.moveTo(pixels[i][0], pixels[i][1]);
          penDown = true;
        } else {
          ctx.lineTo(pixels[i][0], pixels[i][1]);
        }
      }
      ctx.stroke();
    }

    // The coastline outline (issue #157): projected fresh every drag frame, same as the
    // graticule above, but per-segment rather than per-polyline -- coastline edges are a
    // flat, unordered edge list (see coastline.compute_coastline_segments), not loops that
    // could reuse the graticule's own break-on-long-segment heuristic. Unwrapping each
    // segment's second endpoint relative to its first (rather than projecting both
    // independently) is what ScreenProjector.segment does, as in every inspector, for the same
    // reason: two independently-projected endpoints can bow a short real-world edge all the
    // way across the map at the antimeridian once the view is rotated.
    //
    // This runs on every raw mousemove during a drag (see useRotationDrag's onFrame below),
    // with real-world coastlines running into the thousands of segments -- so each endpoint is
    // projected exactly once (not once per color pass) and both passes stroke a single batched
    // path each (one stroke() call apiece) rather than one beginPath/stroke() per segment.
    if (coastlineSegments && coastlineSegments.length > 0) {
      const projectedSegments = coastlineSegments.map(([a, b]) => projector.segment(a, b));
      const strokeCoastline = (color: string, lineWidth: number) => {
        ctx.strokeStyle = color;
        ctx.lineWidth = lineWidth;
        ctx.beginPath();
        for (const [[x1, y1], [x2, y2]] of projectedSegments) {
          ctx.moveTo(x1, y1);
          ctx.lineTo(x2, y2);
        }
        ctx.stroke();
      };
      const coastlineWidth = Math.max(1, width / 1100);
      strokeCoastline(`rgba(${COASTLINE_HALO_RGB}, 1.0)`, coastlineWidth * 2.6);
      strokeCoastline(`rgba(${COASTLINE_RGB}, 1.0)`, coastlineWidth * 1.1);
    }

    drawHighlightPoint(ctx, projector);
  };

  // A plain click (routed through useRotationDrag so a completed rotate-drag's terminating
  // mouseup is never mistaken for one -- same as the inspector views): unproject it through
  // the current view rotation to a true lat/lon and hand it up for the inspect popup.
  const handleProbeClick = useCallback((backingX: number, backingY: number) => {
    if (!onProbe) return;
    const latLon = trueLatLonDegAt(projection, rotation, width, height, backingX, backingY);
    if (!latLon) {
      onProbe(null); // clicked off the globe -- dismiss any open popup
      return;
    }
    onProbe({
      displayX: (backingX / width) * displayWidth,
      displayY: (backingY / height) * displayHeight,
      latDeg: latLon[0],
      lonDeg: latLon[1],
    });
  }, [onProbe, projection, width, height, displayWidth, displayHeight, rotation]);

  useRotationDrag({
    elementRef: canvasRef,
    width, height, displayWidth, displayHeight, projection, rotation,
    onFrame: drawGraticule,
    onRotationPreview,
    onRotationCommitted,
    onClick: onProbe ? handleProbeClick : undefined,
    disabled: interactionDisabled,
  });

  return (
    <canvas
      ref={canvasRef}
      width={width}
      height={height}
      style={{ borderRadius: 8, width: displayWidth, height: displayHeight }}
    />
  );
}
