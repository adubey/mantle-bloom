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

// Attribute names are globeSurface.ts's channel names, all Loop-smoothed. `coast`, `lake`,
// `inland_sea`, `glacier` and `frozen_lake` are cut at 0 or 0.5 per pixel, so their edges
// curve (globeSurface.ts explains the [-1, 1] coding of the first two).
export const ELEVATION_VERTEX_SHADER = /* glsl */ `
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

void main() {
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

// Mirrors the Elevation branch of backend render_image._render_map_png in the same order:
// elevation_colors, hillshade, lake/inland-sea fill, _surface_ice_colors (sea-ice blend, then
// grounded glacier and frozen lake). The server rounds to uint8 between some of these steps
// and this works in float, so colours can differ by an RGB step or two. Land or sea is the
// smoothed coast channel; the interpolated elevation is held on its side of sea level so the
// colour can't disagree with it.
export const ELEVATION_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform float uSeaLevel;
uniform float uStopE[${ELEVATION_STOP_COUNT}];
uniform vec3 uStopRGB[${ELEVATION_STOP_COUNT}];
uniform vec3 uLakeRGB;
uniform vec3 uSeaRGB;
uniform vec3 uGlacierRGB;
uniform vec3 uGlacierTone; // base, range, full elevation (m)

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

void main() {
  float e = vElevation - uSeaLevel;
  e = vCoast > 0.0 ? max(e, 0.0) : min(e, -1.0);
  float glacier = step(0.5, vGlacier);
  // The frozen-lake and inland-sea flags reach one vertex ring past the water (the server
  // dilates them), so inside the shore they pick the water's colour.
  float water = vLake > 0.0 ? 1.0 : 0.0;
  float frozenLake = step(0.5, vFrozenLake) * water * (1.0 - glacier);
  vec3 rgb = hypsometric(e) * vHillshade;
  if (water > 0.5) rgb = vInlandSea > 0.5 ? uSeaRGB : uLakeRGB;
  rgb = mix(rgb, uGlacierRGB, vSeaIce * (1.0 - max(glacier, frozenLake)));
  if (glacier > 0.5) {
    float tone = uGlacierTone.x + uGlacierTone.y * clamp(e / uGlacierTone.z, 0.0, 1.0);
    rgb = min(uGlacierRGB * vHillshade * tone, vec3(1.0));
  } else if (frozenLake > 0.5) {
    rgb = uGlacierRGB;
  }
  fragColor = vec4(clamp(rgb, 0.0, 1.0) * limbShade(), 1.0);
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

uniform sampler2D uLandGrid;
uniform sampler2D uOceanGrid;

in vec3 vBody;
in float vCoast;

out vec4 fragColor;

${LIMB_SHADE}

const float PI = 3.141592653589793;

void main() {
  vec3 p = normalize(vBody);
  float lat = asin(clamp(p.z, -1.0, 1.0));
  float lon = atan(p.y, p.x);
  vec2 uv = vec2((lon + PI) / (2.0 * PI), (0.5 * PI - lat) / PI);
  vec3 rgb = vCoast > 0.0 ? texture(uLandGrid, uv).rgb : texture(uOceanGrid, uv).rgb;
  fragColor = vec4(rgb * limbShade(), 1.0);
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

export const FLAT_MAP_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

uniform samplerCube uSurface;
uniform mat3 uDisplayToWorld; // the transpose of the view rotation R
uniform int uProjection; // 0 Behrmann, 1 Eckert IV
uniform float uScale; // drawing-buffer pixels per projected unit
uniform vec2 uOffset; // drawing-buffer pixels, y down from the top
uniform float uBufferHeight;
uniform vec3 uBackground;

out vec4 fragColor;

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

void main() {
  vec2 pixel = vec2(gl_FragCoord.x, uBufferHeight - gl_FragCoord.y);
  vec2 xy = vec2(pixel.x - uOffset.x, uOffset.y - pixel.y) / uScale;
  vec2 latLon;
  if (!unproject(xy, latLon)) {
    fragColor = vec4(uBackground, 1.0);
    return;
  }
  vec3 display = vec3(cos(latLon.x) * cos(latLon.y), cos(latLon.x) * sin(latLon.y), sin(latLon.x));
  fragColor = vec4(texture(uSurface, uDisplayToWorld * display).rgb, 1.0);
}
`;
