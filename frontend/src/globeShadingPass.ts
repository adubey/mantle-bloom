// The tessellated views' climate wash (#1179): one full-screen pass over the surface that finds
// each pixel's latitude and longitude (unprojecting the flat map, or casting the camera ray at
// the globe), samples the layer's grid there, and draws the translucent colour and its isolines.
// Working per screen pixel keeps the isolines an even width on every projection.

import {
  AddEquation, ClampToEdgeWrapping, CustomBlending, DataTexture, GLSL3, LinearFilter, Matrix3, Mesh,
  OneFactor, OneMinusSrcAlphaFactor, OrthographicCamera, PlaneGeometry, RGBAFormat, RepeatWrapping, Scene,
  ShaderMaterial, UnsignedByteType, Vector2, WebGLRenderer,
} from "three";
import type { Projection } from "./api";
import { GLOBE_FOV_DEG } from "./globeCamera";
import { setScreenUniforms } from "./globeLinePass";
import { BLUR_VERTEX_SHADER, FLAT_MAP_UNPROJECT_GLSL } from "./globeShaders";
import type { ScalarLayerData } from "./mapLayers";
import type { Mat3 } from "./rotation";

const MAX_LEVELS = 12;

// Colours and widths mirror backend map_overlays (ISOLINE_*, LINE_HALO_*).
const FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform sampler2D uGrid;
uniform mat3 uDisplayToWorld;
uniform vec2 uBufferSize;
uniform float uDistance;
uniform float uFocal; // buffer pixels
uniform float uPixelScale;
uniform vec2 uAlpha;
uniform int uLevelCount;
uniform vec2 uLevels[${MAX_LEVELS}]; // encoded value, 1 for a major isoline

${FLAT_MAP_UNPROJECT_GLSL}

out vec4 fragColor;

bool worldDirection(vec2 fragCoord, out vec3 world) {
  vec3 display;
  if (uProjection == 2) {
    vec2 uv = (fragCoord - 0.5 * uBufferSize) / uFocal;
    float a = 1.0 + dot(uv, uv);
    float disc = uDistance * uDistance - a * (uDistance * uDistance - 1.0);
    if (disc < 0.0) return false;
    float t = (uDistance - sqrt(disc)) / a;
    display = vec3(uDistance - t, uv * t);
  } else {
    vec2 latLon;
    if (!flatMapLatLon(fragCoord, latLon)) return false;
    display = vec3(cos(latLon.x) * cos(latLon.y), cos(latLon.x) * sin(latLon.y), sin(latLon.x));
  }
  world = normalize(uDisplayToWorld * display);
  return true;
}

vec4 sampleGrid(vec3 world) {
  float lat = asin(clamp(world.z, -1.0, 1.0));
  float lon = atan(world.y, world.x);
  return texture(uGrid, vec2((lon + PI) / (2.0 * PI), (0.5 * PI - lat) / PI));
}

// Premultiplied src over premultiplied dst.
vec4 over(vec4 dst, vec3 rgb, float alpha) {
  return vec4(rgb * alpha, alpha) + dst * (1.0 - alpha);
}

void main() {
  vec3 world;
  if (!worldDirection(gl_FragCoord.xy, world)) discard;
  vec4 cell = sampleGrid(world);
  float value = cell.a * 255.0;
  float opacity = mix(uAlpha.x, uAlpha.y, clamp((value - 1.0) / 254.0, 0.0, 1.0));
  vec4 color = vec4(cell.rgb * opacity, opacity);

  // The value's change per screen pixel, from samples one pixel over (screen-space derivatives
  // of the lat/lon lookup itself would spike at the antimeridian).
  vec3 right;
  vec3 up;
  float dx = worldDirection(gl_FragCoord.xy + vec2(1.0, 0.0), right) ? sampleGrid(right).a * 255.0 - value : 0.0;
  float dy = worldDirection(gl_FragCoord.xy + vec2(0.0, 1.0), up) ? sampleGrid(up).a * 255.0 - value : 0.0;
  float slope = max(length(vec2(dx, dy)), 1e-4);
  for (int i = 0; i < uLevelCount; i++) {
    float pixels = abs(value - uLevels[i].x) / slope;
    float half_ = 0.5 * (uLevels[i].y > 0.5 ? 1.6 : 0.8) * uPixelScale;
    float line = 1.0 - smoothstep(half_ - 0.5, half_ + 0.5, pixels);
    float halo = 1.0 - smoothstep(half_ + 0.9 * uPixelScale - 0.5, half_ + 0.9 * uPixelScale + 0.5, pixels);
    color = over(color, vec3(8.0, 12.0, 26.0) / 255.0, halo * 0.6);
    color = over(color, vec3(246.0 / 255.0), line * 0.8);
  }
  fragColor = color;
}
`;

export interface ShadingPass {
  scene: Scene;
  camera: OrthographicCamera;
  material: ShaderMaterial;
  texture: DataTexture | null;
}

export function createShadingPass(): ShadingPass {
  const material = new ShaderMaterial({
    glslVersion: GLSL3,
    vertexShader: BLUR_VERTEX_SHADER,
    fragmentShader: FRAGMENT_SHADER,
    uniforms: {
      uGrid: { value: null },
      uDisplayToWorld: { value: new Matrix3() },
      uProjection: { value: 0 },
      uScale: { value: 1 },
      uOffset: { value: new Vector2() },
      uBufferHeight: { value: 1 },
      uBufferSize: { value: new Vector2(1, 1) },
      uDistance: { value: 3 },
      uFocal: { value: 1 },
      uPixelScale: { value: 1 },
      uAlpha: { value: new Vector2() },
      uLevelCount: { value: 0 },
      uLevels: { value: Array.from({ length: MAX_LEVELS }, () => new Vector2()) },
    },
    depthTest: false,
    depthWrite: false,
    transparent: true,
    blending: CustomBlending,
    blendEquation: AddEquation,
    blendSrc: OneFactor,
    blendDst: OneMinusSrcAlphaFactor,
  });
  const quad = new Mesh(new PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  const scene = new Scene();
  scene.add(quad);
  return { scene, camera: new OrthographicCamera(-1, 1, 1, -1, 0, 1), material, texture: null };
}

// Uploads the layer to draw, or null for none.
export function setShading(pass: ShadingPass, data: ScalarLayerData | null): void {
  pass.texture?.dispose();
  pass.texture = null;
  if (!data) return;
  const bytes = Uint8Array.from(atob(data.rgba_base64), (c) => c.charCodeAt(0));
  const texture = new DataTexture(bytes, data.width, data.height, RGBAFormat, UnsignedByteType);
  texture.minFilter = LinearFilter;
  texture.magFilter = LinearFilter;
  texture.wrapS = RepeatWrapping;
  texture.wrapT = ClampToEdgeWrapping;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  pass.texture = texture;
  const u = pass.material.uniforms;
  u.uGrid.value = texture;
  (u.uAlpha.value as Vector2).set(...data.alpha);
  const levels = data.levels.slice(0, MAX_LEVELS);
  u.uLevelCount.value = levels.length;
  levels.forEach((level, i) => (u.uLevels.value as Vector2[])[i].set(level.code, level.major ? 1 : 0));
}

export function disposeShadingPass(pass: ShadingPass): void {
  setShading(pass, null);
  pass.material.dispose();
  pass.scene.traverse((object) => { if (object instanceof Mesh) object.geometry.dispose(); });
}

export function renderShadingPass(
  renderer: WebGLRenderer, pass: ShadingPass, projection: Projection, rotation: Mat3,
  distance: number, viewport: { width: number; height: number }, buffer: Vector2,
): void {
  if (!pass.texture) return;
  const u = pass.material.uniforms;
  const r = rotation;
  (u.uDisplayToWorld.value as Matrix3).set(r[0], r[3], r[6], r[1], r[4], r[7], r[2], r[5], r[8]);
  setScreenUniforms(u, projection, viewport, buffer);
  u.uDistance.value = distance;
  u.uFocal.value = buffer.y / 2 / Math.tan((GLOBE_FOV_DEG * Math.PI) / 360);
  const prevAutoClear = renderer.autoClear;
  renderer.autoClear = false;
  renderer.setRenderTarget(null);
  renderer.render(pass.scene, pass.camera);
  renderer.autoClear = prevAutoClear;
}
