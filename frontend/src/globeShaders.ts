// GLSL 3 shaders for the 3D Globe (Globe3D.tsx, three.js ShaderMaterial with glslVersion
// GLSL3, so three prepends the version line, `position`, the matrices and `cameraPosition`).
// Colours come from the mesh header's palette as uniforms (globePalette.ts); nothing here is a
// colour constant. Both fragment shaders end with the same limb shade as globeTexture.ts's
// paintGlobe: 0.72 + 0.28 * cos(angle between the surface normal and the view direction).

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
in vec3 vNormal;
in vec3 vWorldPosition;

float limbShade() {
  vec3 viewDir = normalize(cameraPosition - vWorldPosition);
  return 0.72 + 0.28 * max(dot(normalize(vNormal), viewDir), 0.0);
}
`;

export const ELEVATION_VERTEX_SHADER = /* glsl */ `
in float elevation_m;
in float hillshade;
in float flags;
in float sea_ice_cover;

out float vElevation;
out float vHillshade;
out float vSeaIce;
// Flag bits (backend globe_mesh.FLAG_*) as 0/1 floats. Interpolated across a triangle and
// thresholded at 0.5 in the fragment shader, so a lake or glacier edge runs through the
// middle of each mesh edge instead of following whole triangles.
out float vLake;
out float vInlandSea;
out float vGlacier;
out float vFrozenLake;

${SHARED_VERTEX}

float flagBit(float bit) {
  return mod(floor(flags / exp2(bit)), 2.0);
}

void main() {
  vElevation = elevation_m;
  vHillshade = hillshade;
  vSeaIce = sea_ice_cover / 255.0;
  vLake = flagBit(1.0);
  vInlandSea = flagBit(2.0);
  vGlacier = flagBit(3.0);
  vFrozenLake = flagBit(4.0);
  passSurface();
}
`;

// Mirrors the Elevation branch of backend render_image._render_map_png in the same order:
// elevation_colors, hillshade, lake/inland-sea fill, _surface_ice_colors (sea-ice blend, then
// grounded glacier and frozen lake). The server rounds to uint8 between some of these steps
// and this works in float, so colours can differ by an RGB step or two. Elevation is
// interpolated per fragment, so the coastline falls on the sea-level crossing itself.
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
  float glacier = step(0.5, vGlacier);
  float frozenLake = step(0.5, vFrozenLake) * (1.0 - glacier);
  vec3 rgb = hypsometric(e) * vHillshade;
  if (vLake > 0.5) rgb = vInlandSea > 0.5 ? uSeaRGB : uLakeRGB;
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

// _biome_blend_rgb at each vertex: the winner's colour weighted by its share plus the
// runner-up's. Ids are looked up per vertex and only colours are interpolated, never ids.
export const BIOME_VERTEX_SHADER = /* glsl */ `
uniform sampler2D uPalette;

in float biome_id;
in float runner_up_id;
in float winner_share;

out vec3 vColor;

${SHARED_VERTEX}

void main() {
  vec3 winner = texelFetch(uPalette, ivec2(int(biome_id + 0.5), 0), 0).rgb;
  vec3 runner = texelFetch(uPalette, ivec2(int(runner_up_id + 0.5), 0), 0).rgb;
  vColor = mix(runner, winner, winner_share / 255.0);
  passSurface();
}
`;

export const BIOME_FRAGMENT_SHADER = /* glsl */ `
precision highp float;

in vec3 vColor;

out vec4 fragColor;

${LIMB_SHADE}

void main() {
  fragColor = vec4(vColor * limbShade(), 1.0);
}
`;
