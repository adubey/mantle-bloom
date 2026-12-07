// GLSL 3 shaders for the tessellated views (TessellatedMap.tsx, three.js ShaderMaterial with
// glslVersion GLSL3, so three prepends the version line, `position`, the matrices and
// `cameraPosition`). Colours come from the mesh header's palette as uniforms (globePalette.ts);
// nothing here is a colour constant. On the perspective globe both surface fragment shaders end
// with the same limb shade as globeTexture.ts's paintGlobe: 0.72 + 0.28 * cos(angle between the
// surface normal and the view direction). Rendered into the flat maps' cube map they skip it
// (uLimbShade 0), as the 2D flat maps have none.

import { ELEVATION_STOP_COUNT } from "./globePalette";

const SHARED_VERTEX = /* glsl */ `
out vec3 vNormal;
out vec3 vWorldPosition;

void passSurface() {
  // The mesh is the unit sphere and its model matrix a pure rotation, so the rotated position
  // is the surface normal.
  vec4 world = modelMatrix * vec4(position, 1.0);
  vWorldPosition = world.xyz;
  vNormal = mat3(modelMatrix) * position;
  gl_Position = projectionMatrix * viewMatrix * world;
}
`;

const LIMB_SHADE = /* glsl */ `
uniform float uLimbShade; // 1 on the perspective globe, 0 into the flat maps' cube map

in vec3 vNormal;
in vec3 vWorldPosition;

float limbShade() {
  vec3 viewDir = normalize(cameraPosition - vWorldPosition);
  return mix(1.0, 0.72 + 0.28 * max(dot(normalize(vNormal), viewDir), 0.0), uLimbShade);
}
`;

// The legend's click-to-highlight, as MapCanvas does it on the 2D maps: every pixel whose class
// code isn't selected turns a dim gray.
const HIGHLIGHT_GLSL = /* glsl */ `
uniform sampler2D uLandId;
uniform sampler2D uOceanId;
uniform int uHighlightCount;
uniform int uHighlightCodes[16];

float classCode(sampler2D grid, vec2 uv) {
  return floor(texture(grid, uv).r * 255.0 + 0.5);
}

vec3 highlighted(vec3 rgb, float code) {
  if (uHighlightCount == 0) return rgb;
  for (int i = 0; i < uHighlightCount; i++) {
    if (abs(code - float(uHighlightCodes[i])) < 0.5) return rgb;
  }
  return vec3(dot(rgb, vec3(0.3, 0.59, 0.11)) * 0.35);
}
`;

const ELEVATION_VERTEX_IO = /* glsl */ `
in float elevation_m;
in float hillshade;
in float sea_ice;
in float coast;
in float lake;
in float inland_sea;
in float glacier;
in float frozen_lake;

out float vElevation;
out float vHillshade;
out float vSeaIce;
out float vCoast;
out float vLake;
out float vInlandSea;
out float vGlacier;
out float vFrozenLake;

${SHARED_VERTEX}

void passElevationSurface() {
  vElevation = elevation_m;
  vHillshade = hillshade;
  vSeaIce = sea_ice;
  vCoast = coast;
  vLake = lake;
  vInlandSea = inland_sea;
  vGlacier = glacier;
  vFrozenLake = frozen_lake;
  passSurface();
}
`;

// Attribute names are globeSurface.ts's channel names, all Loop-smoothed. `coast`, `lake`,
// `inland_sea`, `glacier` and `frozen_lake` are cut at 0 or 0.5 per pixel, so their edges
// curve (globeSurface.ts explains the [-1, 1] coding of the first two).
export const ELEVATION_VERTEX_SHADER = /* glsl */ `
in float mountain;
in float plains_plateau;

out float vMountain;
out float vPlains;

${ELEVATION_VERTEX_IO}

void main() {
  vMountain = mountain;
  vPlains = plains_plateau;
  passElevationSurface();
}
`;

const ELEVATION_FRAGMENT_COMMON = /* glsl */ `
uniform float uSeaLevel;
uniform float uStopE[${ELEVATION_STOP_COUNT}];
uniform vec3 uStopRGB[${ELEVATION_STOP_COUNT}];
uniform vec3 uLakeRGB;
uniform vec3 uSeaRGB;
uniform vec3 uGlacierRGB;

in float vElevation;
in float vHillshade;
in float vSeaIce;
in float vCoast;
in float vLake;
in float vInlandSea;
in float vGlacier;
in float vFrozenLake;

out vec4 fragColor;

${LIMB_SHADE}

float edgeMask(float value, float threshold) {
  float d = value - threshold;
  float w = max(fwidth(d), 1e-4);
  return smoothstep(-w, w, d);
}

// np.interp through the stops: clamped at both ends.
vec3 hypsometric(float e) {
  if (e <= uStopE[0]) return uStopRGB[0];
  for (int i = 1; i < ${ELEVATION_STOP_COUNT}; i++) {
    if (e <= uStopE[i]) {
      float t = (e - uStopE[i - 1]) / (uStopE[i] - uStopE[i - 1]);
      return mix(uStopRGB[i - 1], uStopRGB[i], t);
    }
  }
  return uStopRGB[${ELEVATION_STOP_COUNT - 1}];
}
`;

// Mirrors the Elevation branch of backend render_image._render_map_png in the same order:
// elevation_colors, hillshade, lake/inland-sea fill, _surface_ice_colors (sea-ice blend, then
// grounded glacier and frozen lake). The server rounds to uint8 between some of these steps
// and this works in float, so colours can differ by an RGB step or two. Land or sea is the
// smoothed coast channel; the interpolated elevation is held on its side of sea level so the
// colour can't disagree with it.
export const ELEVATION_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

${ELEVATION_FRAGMENT_COMMON}
uniform vec3 uGlacierTone; // base, range, full elevation (m)
uniform vec3 uMountainRGB;
uniform vec3 uPlainsRGB;
uniform float uTerrainAlpha;
uniform float uShowMountains;
uniform float uShowPlains;

in float vMountain;
in float vPlains;

void main() {
  float eRaw = vElevation - uSeaLevel;
  float eLand = max(eRaw, 0.0);
  float eSea = min(eRaw, -1.0);
  float landMask = edgeMask(vCoast, 0.0);
  float glacier = edgeMask(vGlacier, 0.5);
  // The frozen-lake and inland-sea flags reach one vertex ring past the water (the server
  // dilates them), so inside the shore they pick the water's colour.
  float water = edgeMask(vLake, 0.0);
  float frozenLake = edgeMask(vFrozenLake, 0.5) * water * (1.0 - glacier);
  vec3 rgb = mix(hypsometric(eSea), hypsometric(eLand), landMask) * vHillshade;
  // Under the water and ice, which win over a terrain tint as on the 2D view.
  rgb = mix(rgb, uMountainRGB, uTerrainAlpha * uShowMountains * edgeMask(vMountain, 0.5));
  rgb = mix(rgb, uPlainsRGB, uTerrainAlpha * uShowPlains * edgeMask(vPlains, 0.5));
  vec3 waterRgb = vInlandSea > 0.5 ? uSeaRGB : uLakeRGB;
  rgb = mix(rgb, waterRgb, water);
  rgb = mix(rgb, uGlacierRGB, vSeaIce * (1.0 - max(glacier, frozenLake)));
  float eTone = mix(eSea, eLand, landMask);
  float tone = uGlacierTone.x + uGlacierTone.y * clamp(eTone / uGlacierTone.z, 0.0, 1.0);
  vec3 glacierRgb = min(uGlacierRGB * vHillshade * tone, vec3(1.0));
  rgb = mix(rgb, uGlacierRGB, frozenLake);
  rgb = mix(rgb, glacierRgb, glacier);
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * limbShade(), 1.0);
}
`;

const BIOME_GRID_UV = /* glsl */ `
uniform sampler2D uLandGrid;
uniform sampler2D uOceanGrid;

const float PI = 3.141592653589793;

vec2 biomeGridUv(vec3 body) {
  vec3 p = normalize(body);
  float lat = asin(clamp(p.z, -1.0, 1.0));
  float lon = atan(p.y, p.x);
  return vec2((lon + PI) / (2.0 * PI), (0.5 * PI - lat) / PI);
}
`;

// The Biome view's blended colours (globe_mesh.biome_attributes) as two textures, one carrying
// land colours and one ocean colours, each extended across the coast. The smoothed coast
// channel picks which to sample, so the coast follows the mesh rather than the grid's cells.
// Sampled bilinearly at each pixel's latitude and longitude, so inland biome boundaries blend
// across a cell rather than stepping at its edges. The position is the unrotated one: the grids
// are in the world's own frame, row 0 at the north edge and column 0 at longitude -180 (the
// textures repeat in u, so the seam blends too, and clamp in v at the poles).
export const BIOME_VERTEX_SHADER = /* glsl */ `
in float coast;

out vec3 vBody;
out float vCoast;

${SHARED_VERTEX}

void main() {
  vBody = position;
  vCoast = coast;
  passSurface();
}
`;

export const BIOME_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

${BIOME_GRID_UV}
${HIGHLIGHT_GLSL}

in vec3 vBody;
in float vCoast;

out vec4 fragColor;

${LIMB_SHADE}

void main() {
  vec2 uv = biomeGridUv(vBody);
  float w = max(fwidth(vCoast), 1e-4);
  float landMask = smoothstep(-w, w, vCoast);
  vec3 rgb = mix(texture(uOceanGrid, uv).rgb, texture(uLandGrid, uv).rgb, landMask);
  rgb = highlighted(rgb, vCoast > 0.0 ? classCode(uLandId, uv) : classCode(uOceanId, uv));
  fragColor = vec4(rgb * limbShade(), 1.0);
}
`;

// Mirrors backend render_image._render_combined_view: uLandGrid carries the unshaded blended
// biome colour, scaled here by the Loop-smoothed per-vertex biome_relative_shade_factor
// (`vBiomeShade`), then blended toward hypsometric relief at high elevation and multiplied by
// hillshade; uOceanGrid carries the unshaded pelagic colour, blended toward hypsometric depth
// with no hillshade. Lakes, inland seas and surface ice follow _render_combined_view
// (grounded glaciers take glacier_tone = 1.0, unlike Elevation).
export const COMBINED_VERTEX_SHADER = /* glsl */ `
in float biome_shade;

out vec3 vBody;
out float vBiomeShade;

${ELEVATION_VERTEX_IO}

void main() {
  vBody = position;
  vBiomeShade = biome_shade;
  passElevationSurface();
}
`;

export const COMBINED_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

${ELEVATION_FRAGMENT_COMMON}
${BIOME_GRID_UV}
${HIGHLIGHT_GLSL}
uniform float uLakeCode;
uniform float uSeaCode;
uniform float uReliefBlendMax;
uniform float uReliefElevationRangeM;
uniform float uOceanPelagicReliefBlend;

in vec3 vBody;
in float vBiomeShade;

void main() {
  float eRaw = vElevation - uSeaLevel;
  float eLand = max(eRaw, 0.0);
  float eSea = min(eRaw, -1.0);
  float landMask = edgeMask(vCoast, 0.0);
  vec2 uv = biomeGridUv(vBody);
  vec3 shadedBiome = min(texture(uLandGrid, uv).rgb * vBiomeShade, vec3(1.0));
  float blend = clamp(eLand / uReliefElevationRangeM, 0.0, 1.0) * uReliefBlendMax;
  vec3 landRgb = mix(shadedBiome, hypsometric(eLand), blend) * vHillshade;
  vec3 oceanRgb = mix(texture(uOceanGrid, uv).rgb, hypsometric(eSea), uOceanPelagicReliefBlend);
  vec3 rgb = mix(oceanRgb, landRgb, landMask);
  float glacier = edgeMask(vGlacier, 0.5);
  float water = edgeMask(vLake, 0.0) * landMask;
  float frozenLake = edgeMask(vFrozenLake, 0.5) * water * (1.0 - glacier);
  vec3 waterRgb = vInlandSea > 0.5 ? uSeaRGB : uLakeRGB;
  rgb = mix(rgb, waterRgb, water);
  rgb = mix(rgb, uGlacierRGB, vSeaIce * (1.0 - max(glacier, frozenLake)));
  // Combined passes glacier_tone = 1.0 to _surface_ice_colors, unlike Elevation's GLACIER_TONE_*.
  rgb = mix(rgb, uGlacierRGB, frozenLake);
  rgb = mix(rgb, min(uGlacierRGB * vHillshade, vec3(1.0)), glacier);
  float code = landMask > 0.5 ? classCode(uLandId, uv) : classCode(uOceanId, uv);
  // Open water has its own legend rows; ice over it keeps the grid's ice class.
  if (water > 0.5 && max(glacier, frozenLake) <= 0.5) code = vInlandSea > 0.5 ? uSeaCode : uLakeCode;
  rgb = highlighted(rgb, code);
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * limbShade(), 1.0);
}
`;

// The flat maps (Behrmann, Eckert IV): one full-screen quad. Each pixel goes back through the
// 2D views' render transform (rotation.ts getRenderTransform) and inverse projection
// (rotation.ts unproject) to a display-frame direction, then through the inverse view rotation
// to the world frame, where it samples the cube map the surface shaders were rendered into.
// Pixels off the map get the background colour.
export const FLAT_MAP_VERTEX_SHADER = /* glsl */ `
void main() {
  gl_Position = vec4(position.xy, 0.0, 1.0);
}
`;

export const FLAT_MAP_UNPROJECT_GLSL = /* glsl */ `
uniform int uProjection; // 0 Behrmann, 1 Eckert IV
uniform float uScale; // drawing-buffer pixels per projected unit
uniform vec2 uOffset; // drawing-buffer pixels, y down from the top
uniform float uBufferHeight;

const float PI = 3.141592653589793;
const float BEHRMANN_COS_PHI0 = 0.8660254037844387; // cos 30 deg
const float ECKERT4_C = 0.4222382003157712; // 2 / sqrt(pi (4 + pi))
const float ECKERT4_RHS_SCALE = 3.5707963267948966; // 2 + pi / 2

// (lat, lon) for projected (x, y); false off the map.
bool unproject(vec2 xy, out vec2 latLon) {
  if (uProjection == 0) {
    float sinLat = xy.y * BEHRMANN_COS_PHI0;
    float lon = xy.x / BEHRMANN_COS_PHI0;
    latLon = vec2(asin(clamp(sinLat, -1.0, 1.0)), lon);
    return abs(sinLat) <= 1.0 && abs(lon) <= PI;
  }
  float sinTheta = xy.y / (ECKERT4_C * PI);
  if (abs(sinTheta) > 1.0) return false;
  float theta = asin(sinTheta);
  float sinLat = (theta + sinTheta * cos(theta) + 2.0 * sinTheta) / ECKERT4_RHS_SCALE;
  float lon = xy.x / (ECKERT4_C * (1.0 + cos(theta)));
  latLon = vec2(asin(clamp(sinLat, -1.0, 1.0)), lon);
  return abs(sinLat) <= 1.0 && abs(lon) <= PI;
}

bool flatMapLatLon(vec2 fragCoord, out vec2 latLon) {
  vec2 pixel = vec2(fragCoord.x, uBufferHeight - fragCoord.y);
  vec2 xy = vec2(pixel.x - uOffset.x, uOffset.y - pixel.y) / uScale;
  return unproject(xy, latLon);
}
`;

export const FLAT_MAP_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform samplerCube uSurface;
uniform mat3 uDisplayToWorld; // the transpose of the view rotation R
uniform vec3 uBackground;
uniform float uOffMapAlpha;

${FLAT_MAP_UNPROJECT_GLSL}

out vec4 fragColor;

void main() {
  vec2 latLon;
  if (!flatMapLatLon(gl_FragCoord.xy, latLon)) {
    // Premultiplied so transparent off-map pixels (uOffMapAlpha = 0) resolve as (0, 0, 0, 0).
    fragColor = vec4(uBackground * uOffMapAlpha, uOffMapAlpha);
    return;
  }
  vec3 display = vec3(cos(latLon.x) * cos(latLon.y), cos(latLon.x) * sin(latLon.y), sin(latLon.x));
  fragColor = vec4(texture(uSurface, uDisplayToWorld * display).rgb, 1.0);
}
`;

// Separable alpha-weighted Gaussian blur pass (#1160): softens cell/coast transitions like
// 2D's CELL_BLUR_RADIUS_PX, treating inputs as premultiplied alpha (so MSAA limb coverage k
// resolves to k*mesh, k without squaring background mix at the limb). Both passes recover
// un-premultiplied RGB by dividing sum(g * s.rgb) by sum(g * s.a); Pass 1 re-premultiplies by
// center.a and Pass 2 mixes linearly over uBackground. Loop bound +/-8 covers sigma up to 3.2
// (~4,693 px drawing buffer width, >4x DPR at 1100 px).
export const BLUR_VERTEX_SHADER = /* glsl */ `
out vec2 vUv;
void main() {
  vUv = position.xy * 0.5 + 0.5;
  gl_Position = vec4(position.xy, 0.0, 1.0);
}
`;

export const BLUR_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform sampler2D uTex;
uniform vec2 uDir;
uniform float uRadius;
uniform int uComposite;
uniform vec3 uBackground;

in vec2 vUv;
out vec4 fragColor;

void main() {
  vec4 center = texture(uTex, vUv);
  float sigma = clamp(uRadius, 1e-4, 3.2);
  float limit = ceil(2.5 * sigma);
  vec3 sum = vec3(0.0);
  float wSum = 0.0;
  for (int i = -8; i <= 8; i++) {
    float x = float(i);
    if (abs(x) > limit) continue;
    float g = exp(-0.5 * (x * x) / (sigma * sigma));
    vec4 s = texture(uTex, clamp(vUv + x * uDir, vec2(0.0), vec2(1.0)));
    sum += g * s.rgb;
    wSum += g * s.a;
  }
  vec3 blurred = wSum > 0.0 ? sum / wSum : vec3(0.0);
  if (uComposite == 0) {
    fragColor = vec4(blurred * center.a, center.a);
  } else {
    fragColor = vec4(mix(uBackground, blurred, center.a), 1.0);
  }
}
`;
