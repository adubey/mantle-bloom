// The tessellated views' WebGL renderer, with no React in it (#1166): the scene, the flat-map
// cube pass, the blur and the line pass. TessellatedMap.tsx drives it for the live view; the
// recorder (tessellatedRecorder.ts) drives the same code on an offscreen canvas, so a recorded
// frame is drawn by the same path as the one on screen.

import {
  BufferAttribute, BufferGeometry, ClampToEdgeWrapping, CubeCamera, DataTexture, DoubleSide, FrontSide, GLSL3,
  LinearFilter, LinearMipmapLinearFilter, Matrix3, Mesh, NearestFilter, OrthographicCamera, PerspectiveCamera, PlaneGeometry,
  RGBAFormat, RepeatWrapping, Scene, ShaderMaterial, Sphere, UnsignedByteType, Vector2, Vector3, WebGLCubeRenderTarget,
  WebGLRenderTarget, WebGLRenderer,
} from "three";
import type { MapRiverSegments, PlateSummary, Projection, Segment } from "./api";
import {
  GLOBE_FOV_DEG, REFERENCE_WIDTH_PX, cubeFaceSize, flatMapTransform, rotationToMatrix4Elements,
} from "./globeCamera";
import {
  buildCoastlineBatch, buildGraticuleBatch, buildPlateBoundaryBatch, buildRiverBatches,
} from "./globeLines";
import { createLinePass, disposeLinePass, renderLinePass, setLineBatch, type LinePass } from "./globeLinePass";
import { createShadingPass, disposeShadingPass, renderShadingPass, setShading, type ShadingPass } from "./globeShadingPass";
import { type CombinedPalette, type ElevationPalette, type GlobeGrid } from "./globeMesh";
import { combinedUniformValues, elevationUniformValues, type BaseElevationUniformValues } from "./globePalette";
import {
  BIOME_FRAGMENT_SHADER, BIOME_VERTEX_SHADER, BLUR_FRAGMENT_SHADER, BLUR_VERTEX_SHADER, COMBINED_FRAGMENT_SHADER,
  COMBINED_VERTEX_SHADER, ELEVATION_FRAGMENT_SHADER, ELEVATION_VERTEX_SHADER, FLAT_MAP_FRAGMENT_SHADER,
  FLAT_MAP_VERTEX_SHADER,
} from "./globeShaders";
import { rgbaTexels, type GlobeSurface } from "./globeSurface";
import { IDENTITY_ROTATION, type Mat3 } from "./rotation";
import { shadingData, type MapLayerData, type ScalarLayerData } from "./mapLayers";
import type { TessellatedLines } from "./tessellatedLines";

export const BACKGROUND = 0x0b1020; // render_image.BACKGROUND_RGB
// Softening radius at reference width 1100 px (#1160): slightly lighter than 2D's
// CELL_BLUR_RADIUS_PX (1.0) because fwidth edge AA already softens coast/glacier cuts.
const SURFACE_BLUR_RADIUS_PX = 0.75;


// The flat maps' pass: the cube map the mesh is rendered into, and the quad that samples it.
export interface FlatPass {
  cubeCamera: CubeCamera;
  target: WebGLCubeRenderTarget;
  scene: Scene;
  camera: OrthographicCamera;
  material: ShaderMaterial;
  // The cube map no longer shows the current mesh.
  stale: boolean;
}

export interface BlurPass {
  srcTarget: WebGLRenderTarget;
  midTarget: WebGLRenderTarget;
  scene: Scene;
  camera: OrthographicCamera;
  material: ShaderMaterial;
  width: number;
  height: number;
}

export interface GlobeScene {
  renderer: WebGLRenderer;
  scene: Scene;
  camera: PerspectiveCamera;
  mesh: Mesh<BufferGeometry, ShaderMaterial> | null;
  textures: DataTexture[];
  rotation: Mat3;
  flat: FlatPass | null;
  blur: BlurPass | null;
  linePass: LinePass;
  shading: ShadingPass;
  // The legend's biome highlight and terrain toggles, applied to every mesh shown.
  highlight: LegendHighlight;
}

export interface LegendHighlight {
  // Class codes to keep lit (legendData.ts HighlightTarget.idCodes); empty highlights nothing.
  idCodes: number[];
  mountains: boolean;
  plainsPlateaus: boolean;
}

export const NO_HIGHLIGHT: LegendHighlight = { idCodes: [], mountains: false, plainsPlateaus: false };

// The most codes one legend row names (legendData.ts's largest group fits comfortably).
export const MAX_HIGHLIGHT_CODES = 16;

function highlightUniforms() {
  return {
    uHighlightCount: { value: 0 },
    uHighlightCodes: { value: new Array<number>(MAX_HIGHLIGHT_CODES).fill(0) },
  };
}

export function buildGeometry(data: GlobeSurface): BufferGeometry {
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

export function baseElevationUniforms(seaLevelM: number, values: BaseElevationUniformValues) {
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

export function elevationMaterial(data: GlobeSurface): ShaderMaterial {
  const values = elevationUniformValues(data.header.palette as ElevationPalette);
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: ELEVATION_VERTEX_SHADER,
    fragmentShader: ELEVATION_FRAGMENT_SHADER,
    uniforms: {
      ...baseElevationUniforms(data.header.sea_level_m, values),
      uGlacierTone: { value: new Vector3(...values.glacierTone) },
      uMountainRGB: { value: new Vector3(...values.mountainRGB) },
      uPlainsRGB: { value: new Vector3(...values.plainsRGB) },
      uTerrainAlpha: { value: values.terrainAlpha },
      uShowMountains: { value: 0 },
      uShowPlains: { value: 0 },
    },
  });
}

// No mipmaps: the shader's longitude jumps from +pi to -pi across the seam, and a mip chain
// would pick its coarsest level along that line.
export function biomeTexture(grid: GlobeGrid): DataTexture {
  const texture = new DataTexture(rgbaTexels(grid), grid.width, grid.height, RGBAFormat, UnsignedByteType);
  texture.minFilter = LinearFilter;
  texture.magFilter = LinearFilter;
  texture.wrapS = RepeatWrapping;
  texture.wrapT = ClampToEdgeWrapping;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  return texture;
}

// Class codes must be read exactly, never blended between cells.
export function biomeIdTexture(grid: GlobeGrid): DataTexture {
  const texture = biomeTexture(grid);
  texture.minFilter = NearestFilter;
  texture.magFilter = NearestFilter;
  return texture;
}

export function biomeMaterial(land: DataTexture, ocean: DataTexture, landId: DataTexture, oceanId: DataTexture): ShaderMaterial {
  return new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: BIOME_VERTEX_SHADER,
    fragmentShader: BIOME_FRAGMENT_SHADER,
    uniforms: {
      uLandGrid: { value: land }, uOceanGrid: { value: ocean }, uLimbShade: { value: 1 },
      uLandId: { value: landId }, uOceanId: { value: oceanId }, ...highlightUniforms(),
    },
  });
}

export function combinedMaterial(
  data: GlobeSurface, land: DataTexture, ocean: DataTexture, landId: DataTexture, oceanId: DataTexture,
): ShaderMaterial {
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
      uLandId: { value: landId },
      uOceanId: { value: oceanId },
      uLakeCode: { value: values.lakeCode },
      uSeaCode: { value: values.seaCode },
      ...highlightUniforms(),
    },
  });
}

export function disposeMesh(globe: GlobeScene) {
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

export function grid(data: GlobeSurface, name: string): GlobeGrid {
  const found = data.grids[name];
  if (!found) throw new Error(`globe mesh: grid ${name} missing`);
  return found;
}

// Replaces the drawn mesh with `data`, keeping the current view rotation.
export function showMesh(globe: GlobeScene, data: GlobeSurface) {
  disposeMesh(globe);
  if (data.header.vertex_count === 0) return;
  const needsGrids = data.header.field === "biome" || data.header.field === "combined";
  const textures = needsGrids
    ? [
      biomeTexture(grid(data, "biome_land_rgb")), biomeTexture(grid(data, "biome_ocean_rgb")),
      biomeIdTexture(grid(data, "biome_land_id")), biomeIdTexture(grid(data, "biome_ocean_id")),
    ]
    : [];
  const material = data.header.field === "combined"
    ? combinedMaterial(data, textures[0], textures[1], textures[2], textures[3])
    : data.header.field === "biome"
    ? biomeMaterial(textures[0], textures[1], textures[2], textures[3])
    : elevationMaterial(data);
  const mesh = new Mesh(buildGeometry(data), material);
  mesh.matrixAutoUpdate = false;
  setMeshRotation(mesh, globe.rotation);
  globe.mesh = mesh;
  globe.textures = textures;
  globe.scene.add(mesh);
  applyHighlight(globe);
}

function applyHighlight(globe: GlobeScene) {
  const uniforms = globe.mesh?.material.uniforms;
  if (!uniforms) return;
  const { idCodes, mountains, plainsPlateaus } = globe.highlight;
  if (uniforms.uHighlightCount) {
    uniforms.uHighlightCount.value = Math.min(idCodes.length, MAX_HIGHLIGHT_CODES);
    (uniforms.uHighlightCodes.value as number[]).forEach((_, i, codes) => { codes[i] = idCodes[i] ?? 0; });
  }
  if (uniforms.uShowMountains) {
    uniforms.uShowMountains.value = mountains ? 1 : 0;
    uniforms.uShowPlains.value = plainsPlateaus ? 1 : 0;
  }
}

export function setHighlight(globe: GlobeScene, highlight: LegendHighlight) {
  globe.highlight = highlight;
  applyHighlight(globe);
  // The flat maps sample the mesh's colours from the cube map.
  if (globe.flat) globe.flat.stale = true;
}

// The server's display frame applies p' = R p (render_image._rotate); R is the mesh's model
// matrix, and the camera never moves for rotation.
export function setMeshRotation(mesh: Mesh, rotation: Mat3) {
  mesh.matrix.fromArray(rotationToMatrix4Elements(rotation));
  mesh.matrixWorldNeedsUpdate = true;
}

// The flat maps sample the world-frame cube map at R^T times the display direction.
export function setViewRotation(globe: GlobeScene, rotation: Mat3) {
  globe.rotation = rotation;
  if (globe.mesh) setMeshRotation(globe.mesh, rotation);
  if (globe.flat) {
    const r = rotation;
    (globe.flat.material.uniforms.uDisplayToWorld.value as Matrix3).set(r[0], r[3], r[6], r[1], r[4], r[7], r[2], r[5], r[8]);
  }
}

export function placeCamera(camera: PerspectiveCamera, distance: number, width: number, height: number) {
  camera.aspect = width / height;
  camera.position.set(distance, 0, 0);
  camera.lookAt(0, 0, 0);
  camera.updateProjectionMatrix();
}

export interface GlobeSceneOptions {
  // The canvas's device-pixel ratio. A recording passes 1 so its frames are exactly the recorded size.
  pixelRatio: number;
  // Keep the drawing buffer after a frame is presented, so a recording can read the canvas back.
  preserveDrawingBuffer?: boolean;
}

export function createGlobeScene(canvas: HTMLCanvasElement, options: GlobeSceneOptions): GlobeScene {
  const renderer = new WebGLRenderer({ canvas, antialias: true, preserveDrawingBuffer: options.preserveDrawingBuffer });
  renderer.setPixelRatio(options.pixelRatio);
  renderer.setClearColor(BACKGROUND);
  const camera = new PerspectiveCamera(GLOBE_FOV_DEG, 1, 0.01, 100);
  // +z up and +y to the right, looking down -x at display (lat 0, lon 0): globeCamera.ts.
  camera.up.set(0, 0, 1);
  return {
    renderer, scene: new Scene(), camera, mesh: null, textures: [], rotation: IDENTITY_ROTATION, flat: null, blur: null,
    linePass: createLinePass(), shading: createShadingPass(), highlight: NO_HIGHLIGHT,
  };
}

export function backgroundVec3(): Vector3 {
  return new Vector3((BACKGROUND >> 16) / 255, ((BACKGROUND >> 8) & 0xff) / 255, (BACKGROUND & 0xff) / 255);
}

export function createBlurPass(width: number, height: number): BlurPass {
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

export function disposeBlurPass(globe: GlobeScene) {
  const blur = globe.blur;
  if (!blur) return;
  blur.srcTarget.dispose();
  blur.midTarget.dispose();
  blur.material.dispose();
  blur.scene.traverse((object) => { if (object instanceof Mesh) object.geometry.dispose(); });
  globe.blur = null;
}

export function ensureBlurPass(globe: GlobeScene, width: number, height: number): BlurPass {
  if (globe.blur && (globe.blur.width !== width || globe.blur.height !== height)) disposeBlurPass(globe);
  if (!globe.blur) globe.blur = createBlurPass(width, height);
  return globe.blur;
}

export function createFlatPass(faceSize: number): FlatPass {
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

export function disposeFlatPass(globe: GlobeScene) {
  const flat = globe.flat;
  if (!flat) return;
  flat.target.dispose();
  flat.material.dispose();
  flat.scene.traverse((object) => { if (object instanceof Mesh) object.geometry.dispose(); });
  globe.flat = null;
}

// The flat pass for the current drawing-buffer width, made or remade when the face size changes.
export function ensureFlatPass(globe: GlobeScene, bufferWidth: number): FlatPass {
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
export function updateCubeMap(globe: GlobeScene, flat: FlatPass) {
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

export function renderSceneContent(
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

export function renderFrame(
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
  const radiusPx = SURFACE_BLUR_RADIUS_PX * (buffer.x / REFERENCE_WIDTH_PX);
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

  // Over the surface and under every line, as the 2D maps stack their overlays.
  if (lines.shading) {
    renderShadingPass(globe.renderer, globe.shading, projection, globe.rotation, globe.camera.position.x, viewport, buffer);
  }
  renderLinePass(
    globe.renderer, globe.linePass, blur.midTarget, globe.camera, projection, globe.rotation, viewport, buffer, lines,
  );
}

// Which line-layer data has been uploaded to the line pass, so an unchanged layer isn't rebuilt.
export interface UploadedLineRefs {
  mapRiversRef: MapRiverSegments | null;
  coastlineRef: Segment[] | null;
  platesRef: PlateSummary[] | null;
  graticuleBuilt: boolean;
}

export function emptyUploadedRefs(): UploadedLineRefs {
  return { mapRiversRef: null, coastlineRef: null, platesRef: null, graticuleBuilt: false };
}

// The data each line layer draws.
export interface LineData {
  mapRivers: MapRiverSegments | null;
  coastlineSegments: Segment[];
  plates: PlateSummary[];
}

export function syncGraticule(globe: GlobeScene, uploaded: UploadedLineRefs, lines: TessellatedLines) {
  if (lines.graticule && !uploaded.graticuleBuilt) {
    setLineBatch(globe.linePass, "graticule", buildGraticuleBatch());
    uploaded.graticuleBuilt = true;
  }
}

// Uploads the climate wash the toggles ask for, if it changed since `uploaded` was updated.
export function syncShading(
  globe: GlobeScene, uploaded: { shading: ScalarLayerData | null }, lines: TessellatedLines, data: MapLayerData | null,
) {
  const wanted = shadingData(data, lines);
  if (uploaded.shading === wanted) return;
  setShading(globe.shading, wanted);
  uploaded.shading = wanted;
}

// Uploads the data layers that are on and changed since `uploaded` was last updated.
export function syncDataLines(globe: GlobeScene, uploaded: UploadedLineRefs, lines: TessellatedLines, data: LineData) {
  if (lines.rivers && uploaded.mapRiversRef !== data.mapRivers) {
    const batches = buildRiverBatches(data.mapRivers);
    setLineBatch(globe.linePass, "riverCanyon", batches.canyon);
    setLineBatch(globe.linePass, "riverHalo", batches.halo);
    setLineBatch(globe.linePass, "riverWater", batches.water);
    uploaded.mapRiversRef = data.mapRivers;
  }
  if (lines.coastline && uploaded.coastlineRef !== data.coastlineSegments) {
    setLineBatch(globe.linePass, "coastline", buildCoastlineBatch(data.coastlineSegments));
    uploaded.coastlineRef = data.coastlineSegments;
  }
  if (lines.plateBoundaries && uploaded.platesRef !== data.plates) {
    setLineBatch(globe.linePass, "plateBoundaries", buildPlateBoundaryBatch(data.plates));
    uploaded.platesRef = data.plates;
  }
}

export function disposeGlobeScene(
  globe: GlobeScene,
  { releaseContext = true }: { releaseContext?: boolean } = {},
) {
  disposeMesh(globe);
  disposeFlatPass(globe);
  disposeBlurPass(globe);
  disposeLinePass(globe.linePass);
  disposeShadingPass(globe.shading);
  globe.renderer.dispose();
  // Release the WebGL context now rather than on GC for disposable offscreen canvases: a
  // long-lived Firefox can hit the browser's context limit across repeated recordings without
  // this. React-managed canvases pass releaseContext: false so StrictMode remounts can reuse
  // the same <canvas> element (#1520).
  if (releaseContext) globe.renderer.forceContextLoss();
}
