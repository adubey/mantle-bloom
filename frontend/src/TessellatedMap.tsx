// The tessellated views (#1157, #1160), "Elevation & Biome (tessellated)",
// "Elevation (tessellated)" and "Biome (tessellated)": the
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
// render on top via instanced screen-space capsules (globeLinePass.ts); climate washes,
// wind/current arrows, measuring and probing stay on the server-drawn maps.
//
// Loaded with React.lazy so three.js stays out of the main bundle.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchGlobeMesh, type GlobeField, type MapRiverSegments, type PlateSummary, type Projection, type Segment,
} from "./api";
import { GLOBE_FOV_DEG, centerPixelsPerRadian, clampDistance, initialDistance } from "./globeCamera";
import { clearDynamicLineBatches, createLinePass, disposeLinePass } from "./globeLinePass";
import { decodeGlobeMesh } from "./globeMesh";
import { globeSurface, type GlobeSurface } from "./globeSurface";
import { createGlobeTextureLoader } from "./globeTextureLoader";
import { type Mat3 } from "./rotation";
import { useRotationDrag } from "./rotationDrag";
import {
  BACKGROUND, createGlobeScene, disposeBlurPass, disposeGlobeScene, disposeMesh, emptyUploadedRefs,
  placeCamera, renderFrame, setViewRotation, showMesh, syncDataLines, syncGraticule, type GlobeScene,
  type UploadedLineRefs,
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
  // The globe camera distance as zoomed, so a recording can fix it for its run (#1166).
  onDistanceChange?: (distance: number) => void;
  displayWidth: number;
  displayHeight: number;
  disabled: boolean;
  onError: (error: unknown) => void;
  // Switches to a 2D view when this browser can't draw the mesh.
  onFallback: () => void;
}

export default function TessellatedMap({
  worldId, worldRevision, field, projection, rotation, lines, mapRivers, coastlineSegments, plates,
  onRotationCommitted, onRotationPreview, onDistanceChange, displayWidth, displayHeight, disabled, onError, onFallback,
}: TessellatedMapProps) {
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
    onDistanceChange?.(distance);
  }, [distance, onDistanceChange]);
  // What a frame draws, read when the frame runs rather than when it was requested.
  const frameInputsRef = useRef({ projection, viewport, lines });
  frameInputsRef.current = { projection, viewport, lines };
  const lineInputsRef = useRef({ lines, mapRivers, coastlineSegments, plates, worldRevision });
  lineInputsRef.current = { lines, mapRivers, coastlineSegments, plates, worldRevision };

  const syncVisibleLines = useCallback((globe: GlobeScene) => {
    const inputs = lineInputsRef.current;
    const uploaded = uploadedLinesRef.current;
    syncGraticule(globe, uploaded, inputs.lines);
    if (loadedMeshRevisionRef.current !== inputs.worldRevision || inputs.worldRevision <= 0) return;
    syncDataLines(globe, uploaded, inputs.lines, inputs);
  }, []);

  const requestRender = useCallback(() => {
    if (frameRef.current !== null || contextLostRef.current) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      const globe = globeRef.current;
      if (!globe || contextLostRef.current) return;
      try {
        renderFrame(globe, frameInputsRef.current.projection, frameInputsRef.current.viewport, frameInputsRef.current.lines);
      } catch (error) {
        onErrorRef.current(error);
      }
    });
  }, []);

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

  // One loader per field: the loader is keyed by (world, revision) alone.
  const loaderRef = useRef<ReturnType<typeof createGlobeTextureLoader<{ rev: number; buf: ArrayBuffer }>> | null>(null);
  useEffect(() => {
    setLoading(true);
    const loader = createGlobeTextureLoader<{ rev: number; buf: ArrayBuffer }>({
      loadPixels: async (id, rev) => ({ rev, buf: await fetchGlobeMesh(id as WorldId, field) }),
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
      onFailed: (error) => {
        setLoading(false);
        onErrorRef.current(error);
      },
      // Another world (or none) is selected: don't leave the old one on screen.
      onCleared: () => {
        loadedMeshRevisionRef.current = 0;
        uploadedLinesRef.current = { ...emptyUploadedRefs(), graticuleBuilt: uploadedLinesRef.current.graticuleBuilt };
        dataRef.current = null;
        if (globeRef.current) {
          disposeMesh(globeRef.current);
          clearDynamicLineBatches(globeRef.current.linePass);
        }
        requestRender();
        setLoading(true);
      },
      debounceMs: MESH_DEBOUNCE_MS,
    });
    loaderRef.current = loader;
    return () => {
      loader.dispose();
      loaderRef.current = null;
    };
  }, [field, applyData, requestRender]);
  useEffect(() => {
    loaderRef.current?.update({ worldId, worldRevision, visible: true });
  }, [worldId, worldRevision, field]);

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
  });

  if (unsupported) {
    return (
      <div style={{ width: displayWidth, maxWidth: "100%", height: displayHeight, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 8, background: "#0b1020" }}>
        <div>The tessellated views need WebGL2, which this browser isn't providing.</div>
        <button onClick={onFallback}>
          Switch to {field === "combined" ? "Elevation & Biome" : field === "biome" ? "Biome" : "Elevation"}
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
      {/* No world yet (revision 0): nothing is loading, so show the empty map area as the
          2D views do. */}
      {loading && worldRevision > 0 && (
        <div style={{ position: "absolute", top: 8, left: 8, fontSize: 12, opacity: 0.75 }}>Loading map…</div>
      )}
    </div>
  );
}
