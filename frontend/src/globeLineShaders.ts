// GLSL 3 shaders for the tessellated views' WebGL line overlays (#1159).
// Instanced screen-space capsules rendered into an offscreen mask target with MaxEquation
// blending (so overlapping vertices, confluences, and shared plate edges never double-blend),
// then composited once per layer onto the main canvas.

import { FLAT_MAP_UNPROJECT_GLSL } from "./globeShaders";

export const LINE_MASK_VERTEX_SHADER = /* glsl */ `
in vec3 aStart;
in vec3 aEnd;
in float aWidth;
in float aAlpha;

uniform mat3 uRotation;
uniform int uProjection; // 0 Behrmann, 1 Eckert IV, 2 Perspective Globe
uniform float uScale;
uniform vec2 uOffset;
uniform vec2 uBufferSize;
uniform float uPixelScale;
uniform float uWidthScale;
uniform float uWidthAdd;
uniform float uAlpha;
uniform float uBlurSigma;

out vec2 vLocal;
out float vHalfLen;
out float vHalfWidth;
out float vAlpha;
out vec3 vDisplayPos;

const float PI = 3.141592653589793;
const float BEHRMANN_COS_PHI0 = 0.8660254037844387;
const float ECKERT4_C = 0.4222382003157712;
const float ECKERT4_RHS_SCALE = 3.5707963267948966;

float eckert4Theta(float lat) {
  if (abs(abs(lat) - 0.5 * PI) < 1e-6) return sign(lat) * (0.5 * PI);
  float target = ECKERT4_RHS_SCALE * sin(lat);
  float theta = 0.5 * lat;
  for (int i = 0; i < 10; i++) {
    float s = sin(theta);
    float c = cos(theta);
    float f = theta + s * c + 2.0 * s - target;
    float fp = 2.0 * c * (c + 1.0);
    theta -= f / max(fp, 1e-6);
  }
  return theta;
}

vec2 projectFlat(float lat, float lon) {
  if (uProjection == 0) {
    return vec2(lon * BEHRMANN_COS_PHI0, sin(lat) / BEHRMANN_COS_PHI0);
  }
  float theta = eckert4Theta(lat);
  return vec2(ECKERT4_C * lon * (1.0 + cos(theta)), ECKERT4_C * PI * sin(theta));
}

void main() {
  vec3 d0 = normalize(uRotation * aStart);
  vec3 d1 = normalize(uRotation * aEnd);
  vec2 p0;
  vec2 p1;

  if (uProjection == 2) {
    float horizonX = 1.0 / max(cameraPosition.x, 1.01);
    if (d0.x < horizonX - 0.04 && d1.x < horizonX - 0.04) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      return;
    }
    vec4 clip0 = projectionMatrix * viewMatrix * vec4(d0, 1.0);
    vec4 clip1 = projectionMatrix * viewMatrix * vec4(d1, 1.0);
    p0 = ((clip0.xy / clip0.w) * 0.5 + 0.5) * uBufferSize;
    p1 = ((clip1.xy / clip1.w) * 0.5 + 0.5) * uBufferSize;
  } else {
    float lat0 = asin(clamp(d0.z, -1.0, 1.0));
    float lon0 = atan(d0.y, d0.x);
    float lat1 = asin(clamp(d1.z, -1.0, 1.0));
    float rawLon1 = atan(d1.y, d1.x);
    float lon1 = lon0 + (mod(rawLon1 - lon0 + PI, 2.0 * PI) - PI);
    vec2 xy0 = projectFlat(lat0, lon0);
    vec2 xy1 = projectFlat(lat1, lon1);
    // Discard segments whose unwrapped coordinates jump across a polar singularity.
    if (length(xy1 - xy0) > 0.5) {
      gl_Position = vec4(2.0, 2.0, 2.0, 1.0);
      return;
    }
    p0 = vec2(uOffset.x + xy0.x * uScale, uBufferSize.y - (uOffset.y - xy0.y * uScale));
    p1 = vec2(uOffset.x + xy1.x * uScale, uBufferSize.y - (uOffset.y - xy1.y * uScale));
  }

  vec2 delta = p1 - p0;
  float segLen = length(delta);
  vec2 dir = segLen > 1e-4 ? delta / segLen : vec2(1.0, 0.0);
  vec2 perp = vec2(-dir.y, dir.x);
  vec2 mid = 0.5 * (p0 + p1);
  float halfLen = 0.5 * segLen;
  float widthPx = max((aWidth * uWidthScale + uWidthAdd) * uPixelScale, 0.75);
  float halfWidth = 0.5 * widthPx;
  float aaPad = 1.0 + 3.0 * uBlurSigma;
  float along = position.x * (halfLen + halfWidth + aaPad);
  float across = position.y * (halfWidth + aaPad);
  vec2 pixel = mid + dir * along + perp * across;

  gl_Position = vec4((pixel / uBufferSize) * 2.0 - 1.0, 0.0, 1.0);
  vLocal = vec2(along, across);
  vHalfLen = halfLen;
  vHalfWidth = halfWidth;
  vAlpha = uAlpha * aAlpha;
  vDisplayPos = mix(d0, d1, clamp(position.x * 0.5 + 0.5, 0.0, 1.0));
}
`;

export const LINE_MASK_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform vec3 uChannel;
uniform float uLimbShade;
uniform float uBlurSigma; // buffer px; > 0 mimics the pixel renderer's Gaussian-blurred line mask

// Abramowitz-Stegun 7.1.26 (|error| < 1.5e-7).
float erfApprox(float x) {
  float sgn = x < 0.0 ? -1.0 : 1.0;
  float ax = abs(x);
  float t = 1.0 / (1.0 + 0.3275911 * ax);
  float poly = ((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t;
  return sgn * (1.0 - poly * exp(-ax * ax));
}

${FLAT_MAP_UNPROJECT_GLSL}

in vec2 vLocal;
in float vHalfLen;
in float vHalfWidth;
in float vAlpha;
in vec3 vDisplayPos;

out vec4 fragColor;

void main() {
  if (uProjection == 2) {
    if (dot(normalize(vDisplayPos), cameraPosition) < 1.0) discard;
  } else {
    vec2 latLon;
    if (!flatMapLatLon(gl_FragCoord.xy, latLon)) discard;
  }

  float dx = max(abs(vLocal.x) - vHalfLen, 0.0);
  float dist = length(vec2(dx, vLocal.y));
  float cov;
  if (uBlurSigma > 0.0) {
    // A hard-edged line of this half-width after a Gaussian blur of sigma uBlurSigma.
    float k = 1.0 / (uBlurSigma * 1.41421356);
    cov = 0.5 * (erfApprox((vHalfWidth - dist) * k) + erfApprox((vHalfWidth + dist) * k));
  } else {
    cov = 1.0 - smoothstep(vHalfWidth - 0.5, vHalfWidth + 0.5, dist);
  }
  if (cov <= 0.001) discard;

  float val = cov * vAlpha;
  float shade = 1.0;
  if (uLimbShade > 0.5) {
    vec3 n = normalize(vDisplayPos);
    vec3 viewDir = normalize(cameraPosition - n);
    shade = 0.72 + 0.28 * max(dot(n, viewDir), 0.0);
  }
  fragColor = vec4(val * uChannel.x, val * uChannel.y, val * uChannel.z * shade, 1.0);
}
`;

export const LINE_COMPOSITE_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform sampler2D uTex;
uniform int uMode; // 0 = halo + core layer, 1 = rivers (canyon + water)
uniform vec3 uColorA;
uniform float uAlphaA;
uniform vec3 uColorB;
uniform float uAlphaB;

in vec2 vUv;
out vec4 fragColor;

void main() {
  vec4 s = texture(uTex, vUv);
  if (uMode == 1) {
    float c = s.r;
    float w = s.g;
    float wShaded = s.b;
    if (c <= 0.001 && w <= 0.001) discard;
    float outA = 1.0 - (1.0 - uAlphaA * c) * (1.0 - w);
    fragColor = vec4(uColorA * wShaded, outA);
    return;
  }
  float h = s.r * uAlphaA;
  float c = s.g * uAlphaB;
  if (h <= 0.001 && c <= 0.001) discard;
  vec3 outRgb = uColorA * h * (1.0 - c) + uColorB * c;
  float outA = 1.0 - (1.0 - h) * (1.0 - c);
  fragColor = vec4(outRgb, outA);
}
`;
