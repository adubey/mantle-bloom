// The 3D Globe map view (#1157): the world's plate nodes as a WebGL triangle mesh, coloured in
// shaders from per-vertex values (GET /worlds/{world_id}/globe, decoded by globeMesh.ts) or,
// for Biome, a lat/lon colour grid. The mesh is Loop-subdivided in the browser first
// (globeSurface.ts) so colour boundaries don't follow the node layout.
// Rotating and zooming only change the mesh's model matrix or the camera distance and redraw
// one frame, so neither makes a server call. The committed rotation is App's shared `rotation`,
// so the 2D maps, the "Center:" readout and GlobeSelector stay in step with it.
//
// Loaded with React.lazy so three.js stays out of the main bundle.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BufferAttribute, BufferGeometry, ClampToEdgeWrapping, DataTexture, GLSL3, LinearFilter, Mesh, PerspectiveCamera,
  RGBAFormat, RepeatWrapping, Scene, ShaderMaterial, Sphere, UnsignedByteType, Vector3, WebGLRenderer,
} from "three";
import { fetchGlobeMesh, type GlobeField } from "./api";
import {
  GLOBE_FOV_DEG, centerPixelsPerRadian, clampDistance, initialDistance, rotationToMatrix4Elements,
} from "./globeCamera";
import { decodeGlobeMesh, type ElevationPalette, type GlobeGrid } from "./globeMesh";
import { elevationUniformValues } from "./globePalette";
import {
  BIOME_FRAGMENT_SHADER, BIOME_VERTEX_SHADER, ELEVATION_FRAGMENT_SHADER, ELEVATION_VERTEX_SHADER,
} from "./globeShaders";
import { globeSurface, rgbaTexels, type GlobeSurface } from "./globeSurface";
import { createGlobeTextureLoader } from "./globeTextureLoader";
import type { Mat3 } from "./rotation";
import { useRotationDrag } from "./rotationDrag";
import type { WorldId } from "./worldRoutes";

// A mesh is several MB at high node density: during Play, wait for the steps to pause this long
// rather than fetching one per step.
const MESH_DEBOUNCE_MS = 1000;
// Wheel zoom: the camera distance scales by exp(deltaY * this).
const WHEEL_ZOOM_RATE = 0.001;
const BACKGROUND = 0x0b1020; // render_image.BACKGROUND_RGB

interface Globe3DProps {
  worldId: WorldId;
  // App's per-world-change counter (step, load, generate): a new value refetches the mesh.
  worldRevision: number;
  field: GlobeField;
  rotation: Mat3;
  onRotationCommitted: (rotation: Mat3) => void;
  onRotationPreview?: (latDeg: number, lonDeg: number) => void;
  displayWidth: number;
  displayHeight: number;
  disabled: boolean;
  onError: (error: unknown) => void;
  // Switches to a 2D view when this browser can't draw the globe.
  onFallback: () => void;
}

interface GlobeScene {
  renderer: WebGLRenderer;
  scene: Scene;
  camera: PerspectiveCamera;
  mesh: Mesh<BufferGeometry, ShaderMaterial> | null;
  textures: DataTexture[];
}

function buildGeometry(data: GlobeSurface): BufferGeometry {
  const geometry = new BufferGeometry();
  geometry.setAttribute("position", new BufferAttribute(data.positions, 3));
  geometry.setIndex(new BufferAttribute(data.triangles, 1));
  for (const [name, values] of Object.entries(data.channels)) {
    geometry.setAttribute(name, new BufferAttribute(values, 1));
  }
  // Unit vectors: skip three's pass over every vertex to find this.
  geometry.boundingSphere = new Sphere(new Vector3(0, 0, 0), 1);
  return geometry;
}

function elevationMaterial(data: GlobeSurface): ShaderMaterial {
  const values = elevationUniformValues(data.header.palette as ElevationPalette);
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: ELEVATION_VERTEX_SHADER,
    fragmentShader: ELEVATION_FRAGMENT_SHADER,
    uniforms: {
      uSeaLevel: { value: data.header.sea_level_m },
      uStopE: { value: values.stopE },
      uStopRGB: { value: values.stopRGB },
      uLakeRGB: { value: new Vector3(...values.lakeRGB) },
      uSeaRGB: { value: new Vector3(...values.seaRGB) },
      uGlacierRGB: { value: new Vector3(...values.glacierRGB) },
      uGlacierTone: { value: new Vector3(...values.glacierTone) },
    },
  });
}

// No mipmaps: the shader's longitude jumps from +pi to -pi across the seam, and a mip chain
// would pick its coarsest level along that line.
function biomeTexture(grid: GlobeGrid): DataTexture {
  const texture = new DataTexture(rgbaTexels(grid), grid.width, grid.height, RGBAFormat, UnsignedByteType);
  texture.minFilter = LinearFilter;
  texture.magFilter = LinearFilter;
  texture.wrapS = RepeatWrapping;
  texture.wrapT = ClampToEdgeWrapping;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  return texture;
}

function biomeMaterial(land: DataTexture, ocean: DataTexture): ShaderMaterial {
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: BIOME_VERTEX_SHADER,
    fragmentShader: BIOME_FRAGMENT_SHADER,
    uniforms: { uLandGrid: { value: land }, uOceanGrid: { value: ocean } },
  });
}

function disposeMesh(globe: GlobeScene) {
  if (globe.mesh) {
    globe.scene.remove(globe.mesh);
    globe.mesh.geometry.dispose();
    globe.mesh.material.dispose();
    globe.mesh = null;
  }
  for (const texture of globe.textures) texture.dispose();
  globe.textures = [];
}

function grid(data: GlobeSurface, name: string): GlobeGrid {
  const found = data.grids[name];
  if (!found) throw new Error(`globe mesh: grid ${name} missing`);
  return found;
}

// Replaces the drawn mesh with `data`, keeping the current view rotation.
function showMesh(globe: GlobeScene, data: GlobeSurface, rotation: Mat3) {
  disposeMesh(globe);
  if (data.header.vertex_count === 0) return;
  const textures = data.header.field === "biome"
    ? [biomeTexture(grid(data, "biome_land_rgb")), biomeTexture(grid(data, "biome_ocean_rgb"))]
    : [];
  const material = textures.length ? biomeMaterial(textures[0], textures[1]) : elevationMaterial(data);
  const mesh = new Mesh(buildGeometry(data), material);
  mesh.matrixAutoUpdate = false;
  setMeshRotation(mesh, rotation);
  globe.mesh = mesh;
  globe.textures = textures;
  globe.scene.add(mesh);
}

// The server's display frame applies p' = R p (render_image._rotate); R is the mesh's model
// matrix, and the camera never moves for rotation.
function setMeshRotation(mesh: Mesh, rotation: Mat3) {
  mesh.matrix.fromArray(rotationToMatrix4Elements(rotation));
  mesh.matrixWorldNeedsUpdate = true;
}

function placeCamera(camera: PerspectiveCamera, distance: number, width: number, height: number) {
  camera.aspect = width / height;
  camera.position.set(distance, 0, 0);
  camera.lookAt(0, 0, 0);
  camera.updateProjectionMatrix();
}

function createGlobeScene(canvas: HTMLCanvasElement): GlobeScene {
  const renderer = new WebGLRenderer({ canvas, antialias: true });
  renderer.setPixelRatio(window.devicePixelRatio);
  renderer.setClearColor(BACKGROUND);
  const camera = new PerspectiveCamera(GLOBE_FOV_DEG, 1, 0.01, 100);
  // +z up and +y to the right, looking down -x at display (lat 0, lon 0): globeCamera.ts.
  camera.up.set(0, 0, 1);
  return { renderer, scene: new Scene(), camera, mesh: null, textures: [] };
}

export default function Globe3D({
  worldId, worldRevision, field, rotation, onRotationCommitted, onRotationPreview, displayWidth, displayHeight,
  disabled, onError, onFallback,
}: Globe3DProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const globeRef = useRef<GlobeScene | null>(null);
  const dataRef = useRef<GlobeSurface | null>(null);
  const frameRef = useRef<number | null>(null);
  const contextLostRef = useRef(false);
  const rotationRef = useRef(rotation);
  rotationRef.current = rotation;
  const onErrorRef = useRef(onError);
  onErrorRef.current = onError;
  const [unsupported, setUnsupported] = useState(false);
  const [loading, setLoading] = useState(true);
  const [viewport, setViewport] = useState({ width: displayWidth, height: displayHeight });
  const [distance, setDistance] = useState(() => initialDistance(GLOBE_FOV_DEG, displayWidth, displayHeight));

  const requestRender = useCallback(() => {
    if (frameRef.current !== null || contextLostRef.current) return;
    frameRef.current = requestAnimationFrame(() => {
      frameRef.current = null;
      const globe = globeRef.current;
      if (globe && !contextLostRef.current) globe.renderer.render(globe.scene, globe.camera);
    });
  }, []);

  const applyData = useCallback((data: GlobeSurface) => {
    const globe = globeRef.current;
    if (!globe) return;
    showMesh(globe, data, rotationRef.current);
    requestRender();
  }, [requestRender]);

  // Renderer, once per mount.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let globe: GlobeScene;
    try {
      globe = createGlobeScene(canvas);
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
      if (dataRef.current) applyData(dataRef.current);
      requestRender();
    };
    canvas.addEventListener("webglcontextlost", onLost);
    canvas.addEventListener("webglcontextrestored", onRestored);
    return () => {
      canvas.removeEventListener("webglcontextlost", onLost);
      canvas.removeEventListener("webglcontextrestored", onRestored);
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
      disposeMesh(globe);
      globe.renderer.dispose();
      globeRef.current = null;
    };
  }, [applyData, requestRender]);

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
  }, [viewport, distance, requestRender]);

  useEffect(() => {
    const mesh = globeRef.current?.mesh;
    if (!mesh) return;
    setMeshRotation(mesh, rotation);
    requestRender();
  }, [rotation, requestRender]);

  // One loader per field: the loader is keyed by (world, revision) alone.
  const loaderRef = useRef<ReturnType<typeof createGlobeTextureLoader<ArrayBuffer>> | null>(null);
  useEffect(() => {
    setLoading(true);
    const loader = createGlobeTextureLoader<ArrayBuffer>({
      loadPixels: (id) => fetchGlobeMesh(id as WorldId, field),
      onLoaded: (buf) => {
        try {
          const data = globeSurface(decodeGlobeMesh(buf));
          dataRef.current = data;
          applyData(data);
          setLoading(false);
        } catch (error) {
          onErrorRef.current(error);
        }
      },
      // Another world (or none) is selected: don't leave the old one on screen.
      onCleared: () => {
        dataRef.current = null;
        if (globeRef.current) disposeMesh(globeRef.current);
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

  // Wheel zoom. Not a React onWheel: that listener is passive, so it can't stop the page
  // from scrolling.
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const onWheel = (event: WheelEvent) => {
      event.preventDefault();
      setDistance((d) => clampDistance(d * Math.exp(event.deltaY * WHEEL_ZOOM_RATE)));
    };
    canvas.addEventListener("wheel", onWheel, { passive: false });
    return () => canvas.removeEventListener("wheel", onWheel);
  }, []);

  const onFrame = useCallback((preview: Mat3) => {
    const mesh = globeRef.current?.mesh;
    if (!mesh) return;
    setMeshRotation(mesh, preview);
    requestRender();
  }, [requestRender]);

  const ppr = centerPixelsPerRadian(distance, GLOBE_FOV_DEG, viewport.height);
  useRotationDrag({
    elementRef: canvasRef,
    width: viewport.width,
    height: viewport.height,
    displayWidth: viewport.width,
    displayHeight: viewport.height,
    projection: "globe",
    rotation,
    onFrame,
    onRotationCommitted,
    onRotationPreview,
    disabled: disabled || unsupported,
    longPressMs: 0,
    pixelsPerRadian: { x: ppr, y: ppr },
  });

  if (unsupported) {
    return (
      <div style={{ width: displayWidth, maxWidth: "100%", height: displayHeight, display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 8, background: "#0b1020" }}>
        <div>3D Globe needs WebGL2, which this browser isn't providing.</div>
        <button onClick={onFallback}>Switch to Elevation</button>
      </div>
    );
  }
  return (
    <div style={{ position: "relative", width: displayWidth, maxWidth: "100%", height: displayHeight }}>
      <canvas
        ref={canvasRef}
        style={{ width: "100%", height: "100%", display: "block", cursor: disabled ? undefined : "grab", touchAction: "none" }}
      />
      {loading && (
        <div style={{ position: "absolute", top: 8, left: 8, fontSize: 12, opacity: 0.75 }}>Loading globe…</div>
      )}
    </div>
  );
}
