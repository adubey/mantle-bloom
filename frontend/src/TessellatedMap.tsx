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
  BufferAttribute, BufferGeometry, ClampToEdgeWrapping, CubeCamera, DataTexture, DoubleSide, FrontSide, GLSL3,
  LinearFilter, LinearMipmapLinearFilter, Matrix3, Mesh, OrthographicCamera, PerspectiveCamera, PlaneGeometry,
  RGBAFormat, RepeatWrapping, Scene, ShaderMaterial, Sphere, UnsignedByteType, Vector2, Vector3, WebGLCubeRenderTarget,
  WebGLRenderTarget, WebGLRenderer,
} from "three";
import {
  fetchGlobeMesh, type GlobeField, type MapRiverSegments, type PlateSummary, type Projection, type RiverSummary,
  type Segment,
} from "./api";
import {
  GLOBE_FOV_DEG, centerPixelsPerRadian, clampDistance, cubeFaceSize, flatMapTransform, initialDistance,
  rotationToMatrix4Elements,
} from "./globeCamera";
import {
  buildCoastlineBatch, buildGraticuleBatch, buildPlateBoundaryBatch, buildRiverBatches,
} from "./globeLines";
import {
  clearDynamicLineBatches, createLinePass, disposeLinePass, renderLinePass, setLineBatch, type LinePass,
} from "./globeLinePass";
import { decodeGlobeMesh, type CombinedPalette, type ElevationPalette, type GlobeGrid } from "./globeMesh";
import { combinedUniformValues, elevationUniformValues, type BaseElevationUniformValues } from "./globePalette";
import {
  BIOME_FRAGMENT_SHADER, BIOME_VERTEX_SHADER, BLUR_FRAGMENT_SHADER, BLUR_VERTEX_SHADER, COMBINED_FRAGMENT_SHADER,
  COMBINED_VERTEX_SHADER, ELEVATION_FRAGMENT_SHADER, ELEVATION_VERTEX_SHADER, FLAT_MAP_FRAGMENT_SHADER,
  FLAT_MAP_VERTEX_SHADER,
} from "./globeShaders";
import { globeSurface, rgbaTexels, type GlobeSurface } from "./globeSurface";
import { createGlobeTextureLoader } from "./globeTextureLoader";
import { IDENTITY_ROTATION, type Mat3 } from "./rotation";
import { useRotationDrag } from "./rotationDrag";
import type { TessellatedLines } from "./tessellatedLines";
import type { WorldId } from "./worldRoutes";

// A mesh is several MB at high node density: during Play, wait for the steps to pause this long
// rather than fetching one per step.
const MESH_DEBOUNCE_MS = 1000;
// Wheel zoom: the camera distance scales by exp(deltaY * this).
const WHEEL_ZOOM_RATE = 0.001;
const BACKGROUND = 0x0b1020; // render_image.BACKGROUND_RGB
// Softening radius at reference width 1100 px (#1160): slightly lighter than 2D's
// CELL_BLUR_RADIUS_PX (1.0) because fwidth edge AA already softens coast/glacier cuts.
const SURFACE_BLUR_RADIUS_PX = 0.75;
const BLUR_REFERENCE_WIDTH_PX = 1100;

interface TessellatedMapProps {
  worldId: WorldId;
  // App's per-world-change counter (step, load, generate): a new value refetches the mesh.
  worldRevision: number;
  field: GlobeField;
  // "globe" is the perspective globe; "behrmann" and "eckert4" are flat maps.
  projection: Projection;
  rotation: Mat3;
  lines: TessellatedLines;
  rivers: RiverSummary[];
  mapRivers: MapRiverSegments | null;
  coastlineSegments: Segment[];
  plates: PlateSummary[];
  onRotationCommitted: (rotation: Mat3) => void;
  onRotationPreview?: (latDeg: number, lonDeg: number) => void;
  displayWidth: number;
  displayHeight: number;
  disabled: boolean;
  onError: (error: unknown) => void;
  // Switches to a 2D view when this browser can't draw the mesh.
  onFallback: () => void;
}

// The flat maps' pass: the cube map the mesh is rendered into, and the quad that samples it.
interface FlatPass {
  cubeCamera: CubeCamera;
  target: WebGLCubeRenderTarget;
  scene: Scene;
  camera: OrthographicCamera;
  material: ShaderMaterial;
  // The cube map no longer shows the current mesh.
  stale: boolean;
}

interface BlurPass {
  srcTarget: WebGLRenderTarget;
  midTarget: WebGLRenderTarget;
  scene: Scene;
  camera: OrthographicCamera;
  material: ShaderMaterial;
  width: number;
  height: number;
}

interface GlobeScene {
  renderer: WebGLRenderer;
  scene: Scene;
  camera: PerspectiveCamera;
  mesh: Mesh<BufferGeometry, ShaderMaterial> | null;
  textures: DataTexture[];
  rotation: Mat3;
  flat: FlatPass | null;
  blur: BlurPass | null;
  linePass: LinePass;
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

function baseElevationUniforms(seaLevelM: number, values: BaseElevationUniformValues) {
  return {
    uSeaLevel: { value: seaLevelM },
    uStopE: { value: values.stopE },
    uStopRGB: { value: values.stopRGB },
    uLakeRGB: { value: new Vector3(...values.lakeRGB) },
    uSeaRGB: { value: new Vector3(...values.seaRGB) },
    uGlacierRGB: { value: new Vector3(...values.glacierRGB) },
    uLimbShade: { value: 1 },
  };
}

function elevationMaterial(data: GlobeSurface): ShaderMaterial {
  const values = elevationUniformValues(data.header.palette as ElevationPalette);
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: ELEVATION_VERTEX_SHADER,
    fragmentShader: ELEVATION_FRAGMENT_SHADER,
    uniforms: {
      ...baseElevationUniforms(data.header.sea_level_m, values),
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
    uniforms: { uLandGrid: { value: land }, uOceanGrid: { value: ocean }, uLimbShade: { value: 1 } },
  });
}

function combinedMaterial(data: GlobeSurface, land: DataTexture, ocean: DataTexture): ShaderMaterial {
  const values = combinedUniformValues(data.header.palette as CombinedPalette);
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: COMBINED_VERTEX_SHADER,
    fragmentShader: COMBINED_FRAGMENT_SHADER,
    uniforms: {
      ...baseElevationUniforms(data.header.sea_level_m, values),
      uLandGrid: { value: land },
      uOceanGrid: { value: ocean },
      uReliefBlendMax: { value: values.reliefBlendMax },
      uReliefElevationRangeM: { value: values.reliefElevationRangeM },
      uOceanPelagicReliefBlend: { value: values.oceanPelagicReliefBlend },
    },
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
  if (globe.flat) globe.flat.stale = true;
}

function grid(data: GlobeSurface, name: string): GlobeGrid {
  const found = data.grids[name];
  if (!found) throw new Error(`globe mesh: grid ${name} missing`);
  return found;
}

// Replaces the drawn mesh with `data`, keeping the current view rotation.
function showMesh(globe: GlobeScene, data: GlobeSurface) {
  disposeMesh(globe);
  if (data.header.vertex_count === 0) return;
  const needsGrids = data.header.field === "biome" || data.header.field === "combined";
  const textures = needsGrids
    ? [biomeTexture(grid(data, "biome_land_rgb")), biomeTexture(grid(data, "biome_ocean_rgb"))]
    : [];
  const material = data.header.field === "combined"
    ? combinedMaterial(data, textures[0], textures[1])
    : data.header.field === "biome"
    ? biomeMaterial(textures[0], textures[1])
    : elevationMaterial(data);
  const mesh = new Mesh(buildGeometry(data), material);
  mesh.matrixAutoUpdate = false;
  setMeshRotation(mesh, globe.rotation);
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

// The flat maps sample the world-frame cube map at R^T times the display direction.
function setViewRotation(globe: GlobeScene, rotation: Mat3) {
  globe.rotation = rotation;
  if (globe.mesh) setMeshRotation(globe.mesh, rotation);
  if (globe.flat) {
    const r = rotation;
    (globe.flat.material.uniforms.uDisplayToWorld.value as Matrix3).set(r[0], r[3], r[6], r[1], r[4], r[7], r[2], r[5], r[8]);
  }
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
  return {
    renderer, scene: new Scene(), camera, mesh: null, textures: [], rotation: IDENTITY_ROTATION, flat: null, blur: null,
    linePass: createLinePass(),
  };
}

function backgroundVec3(): Vector3 {
  return new Vector3((BACKGROUND >> 16) / 255, ((BACKGROUND >> 8) & 0xff) / 255, (BACKGROUND & 0xff) / 255);
}

function createBlurPass(width: number, height: number): BlurPass {
  const opts = { minFilter: LinearFilter, magFilter: LinearFilter, format: RGBAFormat, type: UnsignedByteType };
  const srcTarget = new WebGLRenderTarget(width, height, { ...opts, samples: 4 });
  const midTarget = new WebGLRenderTarget(width, height, opts);
  const material = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: BLUR_VERTEX_SHADER,
    fragmentShader: BLUR_FRAGMENT_SHADER,
    uniforms: {
      uTex: { value: null },
      uDir: { value: new Vector2() },
      uRadius: { value: 1 },
      uComposite: { value: 0 },
      uBackground: { value: backgroundVec3() },
    },
    depthTest: false,
    depthWrite: false,
  });
  const quad = new Mesh(new PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  const scene = new Scene();
  scene.add(quad);
  return { srcTarget, midTarget, scene, camera: new OrthographicCamera(-1, 1, 1, -1, 0, 1), material, width, height };
}

function disposeBlurPass(globe: GlobeScene) {
  const blur = globe.blur;
  if (!blur) return;
  blur.srcTarget.dispose();
  blur.midTarget.dispose();
  blur.material.dispose();
  blur.scene.traverse((object) => { if (object instanceof Mesh) object.geometry.dispose(); });
  globe.blur = null;
}

function ensureBlurPass(globe: GlobeScene, width: number, height: number): BlurPass {
  if (globe.blur && (globe.blur.width !== width || globe.blur.height !== height)) disposeBlurPass(globe);
  if (!globe.blur) globe.blur = createBlurPass(width, height);
  return globe.blur;
}

function createFlatPass(faceSize: number): FlatPass {
  const target = new WebGLCubeRenderTarget(faceSize, {
    generateMipmaps: true, minFilter: LinearMipmapLinearFilter, magFilter: LinearFilter,
  });
  const material = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: FLAT_MAP_VERTEX_SHADER,
    fragmentShader: FLAT_MAP_FRAGMENT_SHADER,
    uniforms: {
      uSurface: { value: target.texture },
      uDisplayToWorld: { value: new Matrix3() },
      uProjection: { value: 0 },
      uScale: { value: 1 },
      uOffset: { value: new Vector2() },
      uBufferHeight: { value: 1 },
      // Raw sRGB: three's Color would convert to linear, and this shader writes its colour as is.
      uBackground: { value: backgroundVec3() },
      uOffMapAlpha: { value: 1 },
    },
    depthTest: false,
    depthWrite: false,
  });
  const quad = new Mesh(new PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  const scene = new Scene();
  scene.add(quad);
  return {
    cubeCamera: new CubeCamera(0.01, 10, target),
    target, scene, camera: new OrthographicCamera(-1, 1, 1, -1, 0, 1), material, stale: true,
  };
}

function disposeFlatPass(globe: GlobeScene) {
  const flat = globe.flat;
  if (!flat) return;
  flat.target.dispose();
  flat.material.dispose();
  flat.scene.traverse((object) => { if (object instanceof Mesh) object.geometry.dispose(); });
  globe.flat = null;
}

// The flat pass for the current drawing-buffer width, made or remade when the face size changes.
function ensureFlatPass(globe: GlobeScene, bufferWidth: number): FlatPass {
  const size = cubeFaceSize(bufferWidth, globe.renderer.capabilities.maxCubemapSize);
  if (globe.flat && globe.flat.target.width !== size) disposeFlatPass(globe);
  if (!globe.flat) {
    globe.flat = createFlatPass(size);
    setViewRotation(globe, globe.rotation);
  }
  return globe.flat;
}

// Renders the mesh, unrotated and unshaded, into the cube map. Seen from the centre the mesh's
// outward faces are back faces, so it is drawn double-sided for this.
function updateCubeMap(globe: GlobeScene, flat: FlatPass) {
  const mesh = globe.mesh;
  flat.stale = false;
  if (!mesh) return;
  mesh.matrix.identity();
  mesh.matrixWorldNeedsUpdate = true;
  mesh.material.side = DoubleSide;
  mesh.material.uniforms.uLimbShade.value = 0;
  flat.cubeCamera.update(globe.renderer, globe.scene);
  mesh.material.side = FrontSide;
  mesh.material.uniforms.uLimbShade.value = 1;
  setMeshRotation(mesh, globe.rotation);
}

function renderSceneContent(
  globe: GlobeScene, projection: Projection, viewport: { width: number; height: number },
  buffer: Vector2, offMapAlpha: number,
) {
  if (projection === "globe") {
    globe.renderer.render(globe.scene, globe.camera);
    return;
  }
  const flat = ensureFlatPass(globe, buffer.x);
  if (flat.stale) updateCubeMap(globe, flat);
  const transform = flatMapTransform(projection, viewport.width, viewport.height, buffer.x);
  const uniforms = flat.material.uniforms;
  uniforms.uProjection.value = projection === "behrmann" ? 0 : 1;
  uniforms.uScale.value = transform.scale;
  (uniforms.uOffset.value as Vector2).set(transform.offsetX, transform.offsetY);
  uniforms.uBufferHeight.value = buffer.y;
  uniforms.uOffMapAlpha.value = offMapAlpha;
  flat.scene.visible = globe.mesh !== null;
  globe.renderer.render(flat.scene, flat.camera);
}

function renderFrame(
  globe: GlobeScene, projection: Projection, viewport: { width: number; height: number }, lines: TessellatedLines,
) {
  const buffer = globe.renderer.getDrawingBufferSize(new Vector2());
  if (globe.mesh === null) {
    globe.renderer.setRenderTarget(null);
    globe.renderer.setClearColor(BACKGROUND, 1);
    renderSceneContent(globe, projection, viewport, buffer, 1);
    return;
  }
  if (projection !== "globe") {
    const flat = ensureFlatPass(globe, buffer.x);
    if (flat.stale) updateCubeMap(globe, flat);
  }
  const blur = ensureBlurPass(globe, buffer.x, buffer.y);
  const radiusPx = SURFACE_BLUR_RADIUS_PX * (buffer.x / BLUR_REFERENCE_WIDTH_PX);
  globe.renderer.setRenderTarget(blur.srcTarget);
  // Transparent black so MSAA limb coverage resolves premultiplied (k * mesh, k).
  globe.renderer.setClearColor(0x000000, 0);
  renderSceneContent(globe, projection, viewport, buffer, 0);

  const bu = blur.material.uniforms;
  bu.uRadius.value = radiusPx;
  bu.uTex.value = blur.srcTarget.texture;
  (bu.uDir.value as Vector2).set(1 / buffer.x, 0);
  bu.uComposite.value = 0;
  globe.renderer.setRenderTarget(blur.midTarget);
  globe.renderer.render(blur.scene, blur.camera);

  bu.uTex.value = blur.midTarget.texture;
  (bu.uDir.value as Vector2).set(0, 1 / buffer.y);
  bu.uComposite.value = 1;
  globe.renderer.setRenderTarget(null);
  globe.renderer.setClearColor(BACKGROUND, 1);
  globe.renderer.render(blur.scene, blur.camera);

  renderLinePass(
    globe.renderer, globe.linePass, blur.midTarget, globe.camera, projection, globe.rotation, viewport, buffer, lines,
  );
}

interface UploadedLineRefs {
  mapRiversRef: MapRiverSegments | null;
  riversRef: RiverSummary[] | null;
  coastlineRef: Segment[] | null;
  platesRef: PlateSummary[] | null;
  graticuleBuilt: boolean;
}

function emptyUploadedRefs(): UploadedLineRefs {
  return { mapRiversRef: null, riversRef: null, coastlineRef: null, platesRef: null, graticuleBuilt: false };
}

export default function TessellatedMap({
  worldId, worldRevision, field, projection, rotation, lines, rivers, mapRivers, coastlineSegments, plates,
  onRotationCommitted, onRotationPreview, displayWidth, displayHeight, disabled, onError, onFallback,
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
  // What a frame draws, read when the frame runs rather than when it was requested.
  const frameInputsRef = useRef({ projection, viewport, lines });
  frameInputsRef.current = { projection, viewport, lines };
  const lineInputsRef = useRef({ lines, rivers, mapRivers, coastlineSegments, plates, worldRevision });
  lineInputsRef.current = { lines, rivers, mapRivers, coastlineSegments, plates, worldRevision };

  const syncVisibleLines = useCallback((globe: GlobeScene) => {
    const inputs = lineInputsRef.current;
    const uploaded = uploadedLinesRef.current;
    if (inputs.lines.graticule && !uploaded.graticuleBuilt) {
      setLineBatch(globe.linePass, "graticule", buildGraticuleBatch());
      uploaded.graticuleBuilt = true;
    }
    if (loadedMeshRevisionRef.current !== inputs.worldRevision || inputs.worldRevision <= 0) return;
    if (inputs.lines.rivers && (uploaded.mapRiversRef !== inputs.mapRivers || uploaded.riversRef !== inputs.rivers)) {
      const batches = buildRiverBatches(inputs.mapRivers, inputs.rivers);
      setLineBatch(globe.linePass, "riverCanyon", batches.canyon);
      setLineBatch(globe.linePass, "riverHalo", batches.halo);
      setLineBatch(globe.linePass, "riverWater", batches.water);
      uploaded.mapRiversRef = inputs.mapRivers;
      uploaded.riversRef = inputs.rivers;
    }
    if (inputs.lines.coastline && uploaded.coastlineRef !== inputs.coastlineSegments) {
      setLineBatch(globe.linePass, "coastline", buildCoastlineBatch(inputs.coastlineSegments));
      uploaded.coastlineRef = inputs.coastlineSegments;
    }
    if (inputs.lines.plateBoundaries && uploaded.platesRef !== inputs.plates) {
      setLineBatch(globe.linePass, "plateBoundaries", buildPlateBoundaryBatch(inputs.plates));
      uploaded.platesRef = inputs.plates;
    }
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
      disposeMesh(globe);
      disposeFlatPass(globe);
      disposeBlurPass(globe);
      disposeLinePass(globe.linePass);
      globe.renderer.dispose();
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
  }, [lines, rivers, mapRivers, coastlineSegments, plates, worldRevision, syncVisibleLines, requestRender]);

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
