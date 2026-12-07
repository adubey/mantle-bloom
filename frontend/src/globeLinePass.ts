// Three.js instanced capsule pass for the tessellated views' WebGL line overlays (#1159).
// Renders each enabled layer into an offscreen target with MaxEquation blending and composites
// it once over the blurred planet surface.

import {
  AddEquation, BufferAttribute, CustomBlending, GLSL3, InstancedBufferAttribute, InstancedBufferGeometry, Matrix3,
  MaxEquation, Mesh, OneFactor, OneMinusSrcAlphaFactor, OrthographicCamera, PerspectiveCamera, PlaneGeometry, Scene,
  ShaderMaterial, Vector2, Vector3, WebGLRenderTarget, WebGLRenderer,
} from "three";
import type { Projection } from "./api";
import { flatMapTransform, REFERENCE_WIDTH_PX } from "./globeCamera";
import {
  COASTLINE_COLOR_RGB, COASTLINE_HALO_RGB, COASTLINE_HALO_WIDTH_PX, COASTLINE_LINE_WIDTH_PX, GRATICULE_ALPHA,
  GRATICULE_RGB, GRATICULE_WIDTH_PX, PLATE_BOUNDARY_HALO_ALPHA, PLATE_BOUNDARY_HALO_RGB, PLATE_BOUNDARY_HALO_WIDTH_PX,
  PLATE_BOUNDARY_RGB, PLATE_BOUNDARY_WIDTH_PX, RIVER_BLUR_RADIUS_PX, RIVER_CANYON_SHADE, RIVER_COLOR_RGB, type LineSegmentBatch,
} from "./globeLines";
import {
  LINE_COMPOSITE_FRAGMENT_SHADER, LINE_MASK_FRAGMENT_SHADER, LINE_MASK_VERTEX_SHADER,
} from "./globeLineShaders";
import { BLUR_VERTEX_SHADER } from "./globeShaders";
import type { Mat3 } from "./rotation";
import type { TessellatedLines } from "./tessellatedLines";

export type LineBatchKey = "riverCanyon" | "riverHalo" | "riverWater" | "coastline" | "plateBoundaries" | "graticule";

const DYNAMIC_KEYS: LineBatchKey[] = ["riverCanyon", "riverHalo", "riverWater", "coastline", "plateBoundaries"];

interface BatchEntry {
  mesh: Mesh<InstancedBufferGeometry, ShaderMaterial>;
  count: number;
}

export interface LinePass {
  maskScene: Scene;
  maskMaterial: ShaderMaterial;
  compositeScene: Scene;
  compositeCamera: OrthographicCamera;
  compositeMaterial: ShaderMaterial;
  batches: Partial<Record<LineBatchKey, BatchEntry>>;
}

const QUAD_POSITIONS = new Float32Array([-1, -1, 0, 1, -1, 0, 1, 1, 0, -1, 1, 0]);
const QUAD_INDICES = [0, 1, 2, 0, 2, 3];

function createBatchGeometry(batch: LineSegmentBatch): InstancedBufferGeometry {
  const geom = new InstancedBufferGeometry();
  geom.setAttribute("position", new BufferAttribute(QUAD_POSITIONS, 3));
  geom.setIndex(QUAD_INDICES);
  geom.setAttribute("aStart", new InstancedBufferAttribute(batch.starts, 3));
  geom.setAttribute("aEnd", new InstancedBufferAttribute(batch.ends, 3));
  geom.setAttribute("aWidth", new InstancedBufferAttribute(batch.widths, 1));
  geom.setAttribute("aAlpha", new InstancedBufferAttribute(batch.alphas, 1));
  geom.instanceCount = batch.count;
  return geom;
}

export function createLinePass(): LinePass {
  const maskMaterial = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: LINE_MASK_VERTEX_SHADER,
    fragmentShader: LINE_MASK_FRAGMENT_SHADER,
    uniforms: {
      uRotation: { value: new Matrix3() },
      uProjection: { value: 0 },
      uScale: { value: 1 },
      uOffset: { value: new Vector2() },
      uBufferHeight: { value: 1 },
      uBufferSize: { value: new Vector2(1, 1) },
      uPixelScale: { value: 1 },
      uWidthScale: { value: 1 },
      uWidthAdd: { value: 0 },
      uAlpha: { value: 1 },
      uChannel: { value: new Vector3(1, 0, 0) },
      uLimbShade: { value: 0 },
      uBlurSigma: { value: 0 },
    },
    depthTest: false,
    depthWrite: false,
    transparent: true,
    blending: CustomBlending,
    blendEquation: MaxEquation,
    blendEquationAlpha: MaxEquation,
    blendSrc: OneFactor,
    blendDst: OneFactor,
    blendSrcAlpha: OneFactor,
    blendDstAlpha: OneFactor,
  });

  const compositeMaterial = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: BLUR_VERTEX_SHADER,
    fragmentShader: LINE_COMPOSITE_FRAGMENT_SHADER,
    uniforms: {
      uTex: { value: null },
      uMode: { value: 0 },
      uColorA: { value: new Vector3() },
      uAlphaA: { value: 1 },
      uColorB: { value: new Vector3() },
      uAlphaB: { value: 1 },
    },
    depthTest: false,
    depthWrite: false,
    transparent: true,
    blending: CustomBlending,
    blendEquation: AddEquation,
    blendEquationAlpha: AddEquation,
    blendSrc: OneFactor,
    blendDst: OneMinusSrcAlphaFactor,
    blendSrcAlpha: OneFactor,
    blendDstAlpha: OneMinusSrcAlphaFactor,
  });

  const quad = new Mesh(new PlaneGeometry(2, 2), compositeMaterial);
  quad.frustumCulled = false;
  const compositeScene = new Scene();
  compositeScene.add(quad);

  return {
    maskScene: new Scene(),
    maskMaterial,
    compositeScene,
    compositeCamera: new OrthographicCamera(-1, 1, 1, -1, 0, 1),
    compositeMaterial,
    batches: {},
  };
}

export function setLineBatch(pass: LinePass, key: LineBatchKey, batch: LineSegmentBatch): void {
  const existing = pass.batches[key];
  if (existing) {
    pass.maskScene.remove(existing.mesh);
    existing.mesh.geometry.dispose();
    delete pass.batches[key];
  }
  if (batch.count === 0) return;
  const mesh = new Mesh(createBatchGeometry(batch), pass.maskMaterial);
  mesh.frustumCulled = false;
  mesh.visible = false;
  pass.maskScene.add(mesh);
  pass.batches[key] = { mesh, count: batch.count };
}

export function clearDynamicLineBatches(pass: LinePass): void {
  for (const key of DYNAMIC_KEYS) {
    const existing = pass.batches[key];
    if (!existing) continue;
    pass.maskScene.remove(existing.mesh);
    existing.mesh.geometry.dispose();
    delete pass.batches[key];
  }
}

export function disposeLinePass(pass: LinePass): void {
  for (const key of Object.keys(pass.batches) as LineBatchKey[]) {
    const entry = pass.batches[key];
    if (!entry) continue;
    pass.maskScene.remove(entry.mesh);
    entry.mesh.geometry.dispose();
    delete pass.batches[key];
  }
  pass.maskMaterial.dispose();
  pass.compositeMaterial.dispose();
  pass.compositeScene.traverse((obj) => { if (obj instanceof Mesh) obj.geometry.dispose(); });
}

function hasAnyVisibleBatch(pass: LinePass, visible: TessellatedLines): boolean {
  if (visible.graticule && pass.batches.graticule) return true;
  if (visible.rivers && (pass.batches.riverCanyon || pass.batches.riverHalo || pass.batches.riverWater)) return true;
  if (visible.coastline && pass.batches.coastline) return true;
  if (visible.plateBoundaries && pass.batches.plateBoundaries) return true;
  return false;
}

function drawBatchMask(
  renderer: WebGLRenderer, pass: LinePass, camera: PerspectiveCamera, key: LineBatchKey,
  widthScale: number, widthAdd: number, alpha: number, cx: number, cy: number, cz: number, limbShade: number,
): boolean {
  const entry = pass.batches[key];
  if (!entry) return false;
  const u = pass.maskMaterial.uniforms;
  u.uWidthScale.value = widthScale;
  u.uWidthAdd.value = widthAdd;
  u.uAlpha.value = alpha;
  (u.uChannel.value as Vector3).set(cx, cy, cz);
  u.uLimbShade.value = limbShade;
  entry.mesh.visible = true;
  renderer.render(pass.maskScene, camera);
  entry.mesh.visible = false;
  return true;
}

function compositeMask(
  renderer: WebGLRenderer, pass: LinePass, target: WebGLRenderTarget, mode: number,
  colorA: [number, number, number], alphaA: number, colorB: [number, number, number], alphaB: number,
): void {
  const u = pass.compositeMaterial.uniforms;
  u.uTex.value = target.texture;
  u.uMode.value = mode;
  (u.uColorA.value as Vector3).set(...colorA);
  u.uAlphaA.value = alphaA;
  (u.uColorB.value as Vector3).set(...colorB);
  u.uAlphaB.value = alphaB;
  renderer.setRenderTarget(null);
  renderer.render(pass.compositeScene, pass.compositeCamera);
}

function beginMaskTarget(renderer: WebGLRenderer, target: WebGLRenderTarget): void {
  renderer.setRenderTarget(target);
  renderer.setClearColor(0x000000, 0);
  renderer.clearColor();
}

// The uniforms a screen-space overlay pass needs to place things on any of the projections.
export function setScreenUniforms(
  u: ShaderMaterial["uniforms"], projection: Projection, viewport: { width: number; height: number }, buffer: Vector2,
): void {
  u.uProjection.value = projection === "globe" ? 2 : projection === "behrmann" ? 0 : 1;
  u.uBufferHeight.value = buffer.y;
  (u.uBufferSize.value as Vector2).set(buffer.x, buffer.y);
  u.uPixelScale.value = buffer.x / REFERENCE_WIDTH_PX;
  if (projection !== "globe") {
    const transform = flatMapTransform(projection, viewport.width, viewport.height, buffer.x);
    u.uScale.value = transform.scale;
    (u.uOffset.value as Vector2).set(transform.offsetX, transform.offsetY);
  }
}

export function renderLinePass(
  renderer: WebGLRenderer, pass: LinePass, target: WebGLRenderTarget, camera: PerspectiveCamera,
  projection: Projection, rotation: Mat3, viewport: { width: number; height: number }, buffer: Vector2,
  visible: TessellatedLines,
): void {
  if (!hasAnyVisibleBatch(pass, visible)) return;
  const u = pass.maskMaterial.uniforms;
  (u.uRotation.value as Matrix3).set(
    rotation[0], rotation[1], rotation[2],
    rotation[3], rotation[4], rotation[5],
    rotation[6], rotation[7], rotation[8],
  );
  setScreenUniforms(u, projection, viewport, buffer);

  const prevAutoClear = renderer.autoClear;
  renderer.autoClear = false;
  try {
    if (visible.graticule && pass.batches.graticule) {
      beginMaskTarget(renderer, target);
      drawBatchMask(renderer, pass, camera, "graticule", 0, GRATICULE_WIDTH_PX, 1, 1, 0, 0, 0);
      compositeMask(renderer, pass, target, 0, GRATICULE_RGB, GRATICULE_ALPHA, GRATICULE_RGB, 0);
    }
    if (visible.rivers && (pass.batches.riverCanyon || pass.batches.riverHalo || pass.batches.riverWater)) {
      const limbShade = projection === "globe" ? 1 : 0;
      u.uBlurSigma.value = RIVER_BLUR_RADIUS_PX * u.uPixelScale.value;
      beginMaskTarget(renderer, target);
      drawBatchMask(renderer, pass, camera, "riverCanyon", 1, 0, 1, 1, 0, 0, 0);
      drawBatchMask(renderer, pass, camera, "riverHalo", 1, 0, 1, 0, 1, 1, limbShade);
      drawBatchMask(renderer, pass, camera, "riverWater", 1, 0, 1, 0, 1, 1, limbShade);
      u.uBlurSigma.value = 0;
      compositeMask(renderer, pass, target, 1, RIVER_COLOR_RGB, RIVER_CANYON_SHADE, RIVER_COLOR_RGB, 0);
    }
    if (visible.coastline && pass.batches.coastline) {
      beginMaskTarget(renderer, target);
      drawBatchMask(renderer, pass, camera, "coastline", 0, COASTLINE_HALO_WIDTH_PX, 1, 1, 0, 0, 0);
      drawBatchMask(renderer, pass, camera, "coastline", 0, COASTLINE_LINE_WIDTH_PX, 1, 0, 1, 0, 0);
      compositeMask(renderer, pass, target, 0, COASTLINE_HALO_RGB, 1, COASTLINE_COLOR_RGB, 1);
    }
    if (visible.plateBoundaries && pass.batches.plateBoundaries) {
      beginMaskTarget(renderer, target);
      drawBatchMask(renderer, pass, camera, "plateBoundaries", 0, PLATE_BOUNDARY_HALO_WIDTH_PX, 1, 1, 0, 0, 0);
      drawBatchMask(renderer, pass, camera, "plateBoundaries", 0, PLATE_BOUNDARY_WIDTH_PX, 1, 0, 1, 0, 0);
      compositeMask(
        renderer, pass, target, 0, PLATE_BOUNDARY_HALO_RGB, PLATE_BOUNDARY_HALO_ALPHA, PLATE_BOUNDARY_RGB, 1,
      );
    }
  } finally {
    renderer.autoClear = prevAutoClear;
    renderer.setRenderTarget(null);
  }
}
