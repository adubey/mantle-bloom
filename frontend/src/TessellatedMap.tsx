// The tessellated views (#1157, #1160), the default "Elevation & Biome", "Elevation" and "Biome"
// maps (#1179): the
// world's plate nodes as a WebGL triangle mesh, coloured in shaders from per-vertex values
// (GET /worlds/{world_id}/globe, decoded by globeMesh.ts) or, for Biome, a lat/lon colour grid.
// The mesh is Loop-subdivided in the browser first (globeSurface.ts) so colour boundaries
// don't follow the node layout.
//
// Two ways to show it. With the "globe" projection, a perspective globe: a perspective camera on
// the mesh, which carries the view rotation as its model matrix; the wheel zooms. With
// Behrmann or Eckert IV, a flat map: the mesh is rendered once into a cube map in the world
// frame, and a full-screen pass unprojects each pixel, rotates it and samples that cube map
// (globeShaders.ts FLAT_MAP_*), so no triangle ever has to be cut at the antimeridian.
// Either way rotating and zooming redraw one frame and make no server call. The committed
// rotation is App's shared `rotation`, so the 2D maps, the "Center:" readout and GlobeSelector
// stay in step with it. WebGL line overlays (rivers, plate boundaries, coastline, graticule)
// render on top via instanced screen-space capsules (globeLinePass.ts), the climate wash as a
// full-screen pass (globeShadingPass.ts), and wind, current and plate-motion arrows on a 2D
// canvas above (arrowDrawing.ts, #1179). A click reports the point under it for the probe.
//
// Loaded with React.lazy so three.js stays out of the main bundle.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchGlobeMesh, fetchMapLayers, type GlobeField, type MapRiverSegments, type PlateSummary, type Projection,
  type Segment,
} from "./api";
import { drawArrowLayers } from "./arrowDrawing";
import { arrowLayers, wantedMapLayers, type MapLayerData, type ScalarLayerData } from "./mapLayers";
import { tessellatedProjector, trueLatLonAt, type TessellatedCamera } from "./tessellatedPicking";
import { GLOBE_FOV_DEG, centerPixelsPerRadian, clampDistance, initialDistance } from "./globeCamera";
import { clearDynamicLineBatches, createLinePass, disposeLinePass } from "./globeLinePass";
import { decodeGlobeMesh } from "./globeMesh";
import { globeSurface, type GlobeSurface } from "./globeSurface";
import { isClimateUnavailableError } from "./apiResponse";
import { createGlobeTextureLoader } from "./globeTextureLoader";
import { type Mat3 } from "./rotation";
import { useRotationDrag } from "./rotationDrag";
import {
  BACKGROUND, createGlobeScene, disposeBlurPass, disposeGlobeScene, disposeMesh, emptyUploadedRefs,
  placeCamera, renderFrame, setHighlight, setViewRotation, showMesh, syncDataLines, syncGraticule, syncShading,
  type GlobeScene, type LegendHighlight, type UploadedLineRefs,
} from "./tessellatedRenderer";
import type { TessellatedLines } from "./tessellatedLines";
import type { WorldId } from "./worldRoutes";

// A mesh is several MB at high node density: during Play, wait for the steps to pause this long
// rather than fetching one per step.
const MESH_DEBOUNCE_MS = 1000;
// Wheel zoom: the camera distance scales by exp(deltaY * this).
const WHEEL_ZOOM_RATE = 0.001;
interface TessellatedMapProps {
  worldId: WorldId;
  // App's per-world-change counter (step, load, generate): a new value refetches the mesh.
  worldRevision: number;
  field: GlobeField;
  // "globe" is the perspective globe; "behrmann" and "eckert4" are flat maps.
  projection: Projection;
  rotation: Mat3;
  lines: TessellatedLines;
  mapRivers: MapRiverSegments | null;
  coastlineSegments: Segment[];
  plates: PlateSummary[];
  onRotationCommitted: (rotation: Mat3) => void;
  onRotationPreview?: (latDeg: number, lonDeg: number) => void;
  // The camera as zoomed and laid out: for measuring, and so a recording can fix the zoom for
  // its run (#1166).
  onCameraChange?: (camera: TessellatedCamera) => void;
  // The legend's biome highlight and terrain toggles. Pass a memoized object.
  highlight: LegendHighlight;
  // A plain click: the point's own lat/lon and its position in CSS pixels, or null off the map.
  onProbe?: (probe: { displayX: number; displayY: number; latDeg: number; lonDeg: number } | null) => void;
  displayWidth: number;
  displayHeight: number;
  disabled: boolean;
  onError: (error: unknown) => void;
  // Switches to a 2D view when this browser can't draw the mesh.
  onFallback: () => void;
}

export default function TessellatedMap({
  worldId, worldRevision, field, projection, rotation, lines, mapRivers, coastlineSegments, plates,
  onRotationCommitted, onRotationPreview, onCameraChange, highlight, onProbe, displayWidth, displayHeight,
  disabled, onError, onFallback,
}: TessellatedMapProps) {
  const arrowCanvasRef = useRef<HTMLCanvasElement | null>(null);
  const mapLayersRef = useRef<MapLayerData | null>(null);
  const uploadedShadingRef = useRef<{ shading: ScalarLayerData | null }>({ shading: null });
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const globeRef = useRef<GlobeScene | null>(null);
  const dataRef = useRef<GlobeSurface | null>(null);
  const frameRef = useRef<number | null>(null);
  const contextLostRef = useRef(false);
  const loadedMeshRevisionRef = useRef(0);
  const uploadedLinesRef = useRef<UploadedLineRefs>(emptyUploadedRefs());
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const [unsupported, setUnsupported] = useState(false);
  const [loading, setLoading] = useState(true);
  const [viewport, setViewport] = useState({ width: displayWidth, height: displayHeight });
  const [distance, setDistance] = useState(() => initialDistance(GLOBE_FOV_DEG, displayWidth, displayHeight));
  useEffect(() => {
    onCameraChange?.({ projection, distance, width: viewport.width, height: viewport.height });
  }, [projection, distance, viewport, onCameraChange]);
  // What a frame draws, read when the frame runs rather than when it was requested.
  const frameInputsRef = useRef({ projection, viewport, lines, distance });
  frameInputsRef.current = { projection, viewport, lines, distance };
  const lineInputsRef = useRef({ lines, mapRivers, coastlineSegments, plates, worldRevision });
  lineInputsRef.current = { lines, mapRivers, coastlineSegments, plates, worldRevision };

  const syncVisibleLines = useCallback((globe: GlobeScene) => {
    const inputs = lineInputsRef.current;
    const uploaded = uploadedLinesRef.current;
    syncGraticule(globe, uploaded, inputs.lines);
    if (loadedMeshRevisionRef.current !== inputs.worldRevision || inputs.worldRevision <= 0) return;
    syncDataLines(globe, uploaded, inputs.lines, inputs);
  }, []);

  // The arrows, redrawn with every GL frame so they turn with the planet.
  const drawArrows = useCallback((globe: GlobeScene) => {
    const canvas = arrowCanvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    const { projection, viewport, lines, distance } = frameInputsRef.current;
    const ratio = window.devicePixelRatio;
    const width = Math.round(viewport.width * ratio);
    const height = Math.round(viewport.height * ratio);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, width, height);
    if (!globe.mesh) return;
    const layers = arrowLayers(mapLayersRef.current, lines);
    if (layers.length === 0) return;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    const camera = { projection, distance, width: viewport.width, height: viewport.height };
    drawArrowLayers(context, layers, tessellatedProjector(camera, globe.rotation), viewport.width);
  }, []);

  const requestRender = useCallback(() => {
    if (frameRef.current !== null || contextLostRef.current) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      const globe = globeRef.current;
      if (!globe || contextLostRef.current) return;
      try {
        syncShading(globe, uploadedShadingRef.current, frameInputsRef.current.lines, mapLayersRef.current);
        renderFrame(globe, frameInputsRef.current.projection, frameInputsRef.current.viewport, frameInputsRef.current.lines);
        drawArrows(globe);
      } catch (error) {
        onErrorRef.current(error);
      }
    });
  }, [drawArrows]);

  const applyData = useCallback((data: GlobeSurface) => {
    const globe = globeRef.current;
    if (!globe) return;
    showMesh(globe, data);
    syncVisibleLines(globe);
    requestRender();
  }, [requestRender, syncVisibleLines]);

  // Renderer, once per mount.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let globe: GlobeScene;
    try {
      globe = createGlobeScene(canvas, { pixelRatio: window.devicePixelRatio });
    } catch {
      setUnsupported(true);
      return;
    }
    globeRef.current = globe;
    const onLost = (event: Event) => {
      event.preventDefault();
      contextLostRef.current = true;
    };
    const onRestored = () => {
      contextLostRef.current = false;
      // three resets its GL state on restore, the clear colour included.
      globe.renderer.setClearColor(BACKGROUND);
      if (globe.flat) globe.flat.stale = true;
      disposeBlurPass(globe);
      disposeLinePass(globe.linePass);
      globe.linePass = createLinePass();
      uploadedLinesRef.current = emptyUploadedRefs();
      uploadedShadingRef.current = { shading: null };
      if (dataRef.current) applyData(dataRef.current);
      syncVisibleLines(globe);
      requestRender();
    };
    canvas.addEventListener("webglcontextlost", onLost);
    canvas.addEventListener("webglcontextrestored", onRestored);
    return () => {
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
      disposeGlobeScene(globe);
      globeRef.current = null;
    };
  }, [applyData, requestRender, syncVisibleLines]);

  // The canvas's laid-out size (it can shrink below displayWidth on a narrow window).
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width > 0 && height > 0) setViewport({ width, height });
    });
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const globe = globeRef.current;
    if (!globe) return;
    globe.renderer.setSize(viewport.width, viewport.height, false);
    placeCamera(globe.camera, distance, viewport.width, viewport.height);
    requestRender();
  }, [viewport, distance, projection, requestRender]);

  useEffect(() => {
    const globe = globeRef.current;
    if (!globe) return;
    setViewRotation(globe, rotation);
    requestRender();
  }, [rotation, requestRender]);

  useEffect(() => {
    const globe = globeRef.current;
    if (!globe) return;
    syncVisibleLines(globe);
    requestRender();
  }, [lines, mapRivers, coastlineSegments, plates, worldRevision, syncVisibleLines, requestRender]);

  useEffect(() => {
    const globe = globeRef.current;
    if (!globe) return;
    setHighlight(globe, highlight);
    requestRender();
  }, [highlight, requestRender]);

  // The climate and motion layers that are on, refetched when the set or the world changes.
  const wantedLayers = wantedMapLayers(lines).join(",");
  const layerLoaderRef = useRef<ReturnType<typeof createGlobeTextureLoader<MapLayerData>> | null>(null);
  useEffect(() => {
    // Drop the buffers of every layer no longer wanted (say, climate went off while plate motion
    // stays on) without waiting for the replacement fetch, which may be slow or fail, and redraw.
    const wanted = new Set(wantedLayers.split(",").filter(Boolean));
    const held = mapLayersRef.current;
    if (held && Object.keys(held).some((name) => !wanted.has(name))) {
      const kept = Object.fromEntries(Object.entries(held).filter(([name]) => wanted.has(name))) as MapLayerData;
      mapLayersRef.current = Object.keys(kept).length > 0 ? kept : null;
      requestRender();
    }
    if (!wantedLayers) return;
    const loader = createGlobeTextureLoader<MapLayerData>({
      loadPixels: (id) => fetchMapLayers(id as WorldId, wantedMapLayers(frameInputsRef.current.lines)),
      onLoaded: (data) => {
        mapLayersRef.current = data;
        requestRender();
      },
      // A climate-unavailable refusal is the world's state, which the picker already reflects.
      isPermanentError: isClimateUnavailableError,
      onFailed: (error) => {
        // What is held no longer matches what is wanted: don't leave it drawn.
        mapLayersRef.current = null;
        requestRender();
        if (!isClimateUnavailableError(error)) onErrorRef.current(error);
      },
      onCleared: () => {
        mapLayersRef.current = null;
        requestRender();
      },
      debounceMs: MESH_DEBOUNCE_MS,
    });
    layerLoaderRef.current = loader;
    return () => {
      loader.dispose();
      layerLoaderRef.current = null;
    };
  }, [wantedLayers, requestRender]);
  // Another world's layers must not be drawn over this one's mesh.
  useEffect(() => {
    mapLayersRef.current = null;
    requestRender();
  }, [worldId, requestRender]);
  useEffect(() => {
    layerLoaderRef.current?.update({ worldId, worldRevision, visible: true });
  }, [worldId, worldRevision, wantedLayers]);

  // The terrain toggles need a relief classification the mesh only carries when asked.
  const terrainRelief = field === "elevation" && (highlight.mountains || highlight.plainsPlateaus);
  // One loader per field: the loader is keyed by (world, revision) alone.
  const loaderRef = useRef<ReturnType<typeof createGlobeTextureLoader<{ rev: number; buf: ArrayBuffer }>> | null>(null);
  const shownFieldRef = useRef(field);
  useEffect(() => {
    setLoading(true);
    // Drop the surface on screen. Used when another world is selected and when this field's
    // download has failed for good: the previous field's mesh (the biome map, say) must not stay
    // up under the new field's legend (#1295).
    const clearSurface = () => {
      loadedMeshRevisionRef.current = 0;
      uploadedLinesRef.current = { ...emptyUploadedRefs(), graticuleBuilt: uploadedLinesRef.current.graticuleBuilt };
      dataRef.current = null;
      if (globeRef.current) {
        disposeMesh(globeRef.current);
        clearDynamicLineBatches(globeRef.current.linePass);
      }
      requestRender();
    };
    // Moving to the terrain from a biome-bearing field (the climate went away, say): the biome
    // mesh must not stay up while the terrain loads.
    if (shownFieldRef.current !== "elevation" && field === "elevation") clearSurface();
    shownFieldRef.current = field;
    const loader = createGlobeTextureLoader<{ rev: number; buf: ArrayBuffer }>({
      loadPixels: async (id, rev) => ({ rev, buf: await fetchGlobeMesh(id as WorldId, field, terrainRelief) }),
      onLoaded: ({ rev, buf }) => {
        try {
          const data = globeSurface(decodeGlobeMesh(buf));
          loadedMeshRevisionRef.current = rev;
          dataRef.current = data;
          applyData(data);
          setLoading(false);
        } catch (error) {
          setLoading(false);
          onErrorRef.current(error);
        }
      },
      // The download kept failing: say so rather than leaving "Loading map…" up.
      isPermanentError: isClimateUnavailableError,
      onFailed: (error) => {
        setLoading(false);
        clearSurface();
        // The picker already says why a climate surface isn't there.
        if (!isClimateUnavailableError(error)) onErrorRef.current(error);
      },
      // Another world (or none) is selected: don't leave the old one on screen.
      onCleared: () => {
        clearSurface();
        setLoading(true);
      },
      debounceMs: MESH_DEBOUNCE_MS,
    });
    loaderRef.current = loader;
    return () => {
      loader.dispose();
      loaderRef.current = null;
    };
  }, [field, terrainRelief, applyData, requestRender]);
  useEffect(() => {
    loaderRef.current?.update({ worldId, worldRevision, visible: true });
  }, [worldId, worldRevision, field, terrainRelief]);

  // Wheel zoom on the perspective globe. Not a React onWheel: that listener is passive, so it can't
  // stop the page from scrolling. The flat maps don't zoom, so there the page scrolls.
  const perspective = projection === "globe";
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !perspective) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setDistance((d) => clampDistance(d * Math.exp(event.deltaY * WHEEL_ZOOM_RATE)));
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, [perspective]);

  const onFrame = useCallback((preview: Mat3) => {
    const globe = globeRef.current;
    if (!globe) return;
    setViewRotation(globe, preview);
    requestRender();
  }, [requestRender]);

  // The perspective globe's drag is calibrated to its perspective; the flat maps use the 2D views'.
  const ppr = centerPixelsPerRadian(distance, GLOBE_FOV_DEG, viewport.height);
  useRotationDrag({
    elementRef: canvasRef,
    width: viewport.width,
    height: viewport.height,
    displayWidth: viewport.width,
    displayHeight: viewport.height,
    projection,
    rotation,
    onFrame,
    onRotationCommitted,
    onRotationPreview,
    disabled: disabled || unsupported,
    longPressMs: 0,
    pixelsPerRadian: perspective ? { x: ppr, y: ppr } : undefined,
    onClick: onProbe
      ? (x, y) => {
        const camera = { projection, distance, width: viewport.width, height: viewport.height };
        const latLon = worldRevision > 0 ? trueLatLonAt(camera, rotation, x, y) : null;
        onProbe(latLon && { displayX: x, displayY: y, latDeg: latLon[0], lonDeg: latLon[1] });
      }
      : undefined,
  });

  if (unsupported) {
    return (
      <div style={{ width: displayWidth, maxWidth: "100%", height: displayHeight, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 8, background: "#0b1020" }}>
        <div>The tessellated views need WebGL2, which this browser isn't providing.</div>
        <button onClick={onFallback}>
          Switch to {field === "combined" ? "Elevation & Biome" : field === "biome" ? "Biome" : "Elevation"} (2D)
        </button>
      </div>
    );
  }
  return (
    <div style={{ position: "relative", width: displayWidth, maxWidth: "100%", height: displayHeight }}>
      <canvas
        ref={canvasRef}
        style={{ width: "100%", height: "100%", display: "block", cursor: disabled ? undefined : "grab", touchAction: "none" }}
      />
      <canvas
        ref={arrowCanvasRef}
        style={{ position: "absolute", left: 0, top: 0, width: "100%", height: "100%", pointerEvents: "none" }}
      />
      {/* No world yet (revision 0): nothing is loading, so show the empty map area as the
          2D views do. */}
      {loading && worldRevision > 0 && (
        <div style={{ position: "absolute", top: 8, left: 8, fontSize: 12, opacity: 0.75 }}>Loading map…</div>
      )}
    </div>
  );
}
