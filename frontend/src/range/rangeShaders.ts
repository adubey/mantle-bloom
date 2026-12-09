// Terrain shaders for the mountain-range view. The mesh is displaced from the elevation
// texture; shading, glaciers, lakes and river channels are computed per pixel from the
// full-resolution grid, so channels keep their physical width at any zoom.

import { CHANNEL_WIDTH_COEFFICIENT, MAP_KM } from "./rangeFrame";

const SAMPLING = /* glsl */ `
uniform sampler2D uElevation;
uniform float uCells;
const float MAP_KM = ${MAP_KM.toFixed(1)};

float texel(sampler2D tex, ivec2 c) {
  ivec2 size = textureSize(tex, 0);
  return texelFetch(tex, clamp(c, ivec2(0), size - 1), 0).r;
}

// Bilinear in cell coordinates, where integers are cell centres.
float bilinear(sampler2D tex, vec2 g) {
  ivec2 c = ivec2(floor(g));
  vec2 f = g - floor(g);
  return mix(
    mix(texel(tex, c), texel(tex, c + ivec2(1, 0)), f.x),
    mix(texel(tex, c + ivec2(0, 1)), texel(tex, c + ivec2(1, 1)), f.x),
    f.y);
}
`;

export const TERRAIN_VERTEX_SHADER = /* glsl */ `
${SAMPLING}
uniform float uExaggeration;
uniform vec2 uChunkOrigin;  // km east, km north
uniform float uChunkSize;   // km
in float skirt;
out vec2 vMapKm;

void main() {
  vec2 km = uChunkOrigin + position.xy * uChunkSize;
  float height = bilinear(uElevation, km / MAP_KM * uCells - 0.5) / 1000.0;
  // Skirts hang below chunk edges to hide cracks between levels of detail.
  vec3 world = vec3(km.x, height * uExaggeration - skirt * 6.0, -km.y);
  vMapKm = km;
  gl_Position = projectionMatrix * viewMatrix * vec4(world, 1.0);
}
`;

export const TERRAIN_FRAGMENT_SHADER = /* glsl */ `
${SAMPLING}
uniform sampler2D uIce;
uniform sampler2D uRain;
uniform sampler2D uSurface;  // log-discharge code, flow direction, lake depth
uniform sampler2D uThrust;   // frontal thrust, km north of the south edge, west to east
uniform sampler2D uSuture;   // km north of the south edge, west to east
uniform float uExaggeration;
uniform int uMode;           // 0 natural, 1 elevation, 2 rainfall
uniform bool uShowRivers;
uniform bool uExaggerateChannels;
uniform bool uShowSuture;
uniform bool uShowFaults;
in vec2 vMapKm;
out vec4 outColor;

const ivec2 STEPS[8] = ivec2[8](
  ivec2(1, 0), ivec2(1, 1), ivec2(0, 1), ivec2(-1, 1),
  ivec2(-1, 0), ivec2(-1, -1), ivec2(0, -1), ivec2(1, -1));

vec3 ramp(float t, vec3 stops[6], float at[6]) {
  vec3 color = stops[0];
  for (int i = 1; i < 6; i++) {
    color = mix(color, stops[i], clamp((t - at[i - 1]) / (at[i] - at[i - 1]), 0.0, 1.0));
  }
  return color;
}

vec3 elevationColor(float m) {
  vec3 stops[6] = vec3[6](
    vec3(0.22, 0.40, 0.24), vec3(0.47, 0.57, 0.31), vec3(0.74, 0.66, 0.40),
    vec3(0.59, 0.41, 0.27), vec3(0.56, 0.52, 0.50), vec3(0.97, 0.97, 0.97));
  float at[6] = float[6](0.0, 600.0, 1500.0, 3000.0, 4800.0, 6800.0);
  return ramp(m, stops, at);
}

// Vegetation follows rainfall and thins to bare rock with height.
vec3 naturalColor(float m, float rain) {
  vec3 dry = vec3(0.72, 0.62, 0.44);
  vec3 grass = vec3(0.46, 0.52, 0.27);
  vec3 forest = vec3(0.13, 0.30, 0.15);
  vec3 ground = mix(dry, grass, smoothstep(0.2, 0.8, rain));
  ground = mix(ground, forest, smoothstep(0.8, 2.0, rain));
  ground = mix(ground, vec3(0.52, 0.46, 0.36), smoothstep(2800.0, 3800.0, m));
  return mix(ground, vec3(0.50, 0.48, 0.47), smoothstep(3800.0, 4800.0, m));
}

vec3 rainColor(float rain) {
  vec3 stops[6] = vec3[6](
    vec3(0.86, 0.75, 0.52), vec3(0.93, 0.91, 0.74), vec3(0.62, 0.82, 0.62),
    vec3(0.25, 0.65, 0.70), vec3(0.13, 0.37, 0.70), vec3(0.28, 0.10, 0.52));
  float at[6] = float[6](0.1, 0.4, 0.9, 1.7, 3.0, 5.0);
  return ramp(rain, stops, at);
}

// Channel centrelines wander within their cells, so rivers don't run on the grid's eight bearings.
vec2 node(ivec2 c) {
  vec2 h = fract(sin(vec2(dot(vec2(c), vec2(127.1, 311.7)), dot(vec2(c), vec2(269.5, 183.3)))) * 43758.5453);
  return vec2(c) + (h - 0.5) * 0.6;
}

// Fraction of this pixel covered by river, from the channel segments near it.
float riverCoverage(vec2 g, float pixelCells) {
  float cellM = MAP_KM * 1000.0 / uCells;
  // Zoomed out, only the larger rivers are drawn, so the network stays legible.
  float minDischarge = clamp(pixelCells * cellM / 120.0, 1.5, 12.0);
  int radius = int(clamp(ceil(pixelCells * 1.5), 1.0, 3.0));
  ivec2 here = ivec2(floor(g + 0.5));
  float coverage = 0.0;
  for (int y = -radius; y <= radius; y++) {
    for (int x = -radius; x <= radius; x++) {
      ivec2 c = clamp(here + ivec2(x, y), ivec2(0), ivec2(int(uCells) - 1));
      vec4 s = texelFetch(uSurface, c, 0);
      int direction = int(s.g * 255.0 + 0.5);
      float q = pow(10.0, s.r * 255.0 / 40.0) - 1.0;
      if (direction > 7 || q < minDischarge) continue;
      vec2 a = node(c);
      vec2 ab = node(c + STEPS[direction]) - a;
      float t = clamp(dot(g - a, ab) / dot(ab, ab), 0.0, 1.0);
      float dist = length(g - a - ab * t);
      float width = ${CHANNEL_WIDTH_COEFFICIENT.toFixed(1)} * sqrt(q) / cellM;
      float drawn = width;
      float strength = 1.0;
      if (uExaggerateChannels) {
        // A floor in pixels that still grows with discharge.
        drawn = max(width, pixelCells * (0.35 + 0.55 * log(q) / log(10.0)));
      } else if (width < pixelCells) {
        drawn = pixelCells;
        strength = width / pixelCells;
      }
      float edge = clamp((0.5 * drawn - dist) / pixelCells + 0.5, 0.0, 1.0);
      coverage = max(coverage, edge * strength);
    }
  }
  return coverage;
}

void main() {
  vec2 g = vMapKm / MAP_KM * uCells - 0.5;
  float cellKm = MAP_KM / uCells;
  float pixelCells = max(length(fwidth(vMapKm)) * 0.7071 / cellKm, 1e-4);
  float m = bilinear(uElevation, g);
  float rain = bilinear(uRain, vMapKm / MAP_KM * float(textureSize(uRain, 0).x) - 0.5);
  float ice = bilinear(uIce, g);

  vec3 color = uMode == 2 ? rainColor(rain) : uMode == 1 ? elevationColor(m) : naturalColor(m, rain);

  float lake = texelFetch(uSurface, ivec2(floor(g + 0.5)), 0).b * 255.0;
  // A few metres of water in a basin that sagged during the step is marsh, not open lake.
  float openLake = smoothstep(8.0, 40.0, lake);
  if (uMode != 2) color = mix(color, vec3(0.13, 0.36, 0.60), openLake);
  if (uShowRivers && ice < 5.0) {
    // Rivers stop at the shore: no channel is drawn where the lake tint is (not drawn in rainfall view).
    color = mix(color, vec3(0.10, 0.33, 0.72), riverCoverage(g, pixelCells) * (uMode != 2 ? 1.0 - openLake : 1.0));
  }
  if (uMode != 2) {
    vec3 glacier = mix(vec3(0.93, 0.96, 0.98), vec3(0.66, 0.80, 0.90), smoothstep(80.0, 400.0, ice));
    color = mix(color, glacier, smoothstep(2.0, 25.0, ice));
  }

  // Hillshade from the full grid, differenced over at least a pixel to avoid shimmer.
  float reach = max(1.0, pixelCells);
  float dx = bilinear(uElevation, g + vec2(reach, 0.0)) - bilinear(uElevation, g - vec2(reach, 0.0));
  float dy = bilinear(uElevation, g + vec2(0.0, reach)) - bilinear(uElevation, g - vec2(0.0, reach));
  vec2 slope = vec2(dx, dy) / (2.0 * reach * cellKm * 1000.0) * uExaggeration;
  vec3 normal = normalize(vec3(-slope.x, -slope.y, 1.0));
  float light = max(dot(normal, normalize(vec3(-0.6, 0.6, 0.55))), 0.0);
  color *= 0.45 + 0.9 * light;

  if (uShowSuture) {
    float north = texel(uSuture, ivec2(int(vMapKm.x / MAP_KM * float(textureSize(uSuture, 0).x)), 0));
    float off = abs(vMapKm.y - north) / max(fwidth(vMapKm.y), 1e-4);
    float dash = step(0.5, fract(vMapKm.x / 14.0));
    color = mix(color, vec3(0.85, 0.15, 0.10), dash * clamp(1.8 - off, 0.0, 1.0));
  }
  if (uShowFaults) {
    // Solid dark-orange line (the suture is dashed red) on the frontal thrust.
    float north = texel(uThrust, ivec2(int(vMapKm.x / MAP_KM * float(textureSize(uThrust, 0).x)), 0));
    float off = abs(vMapKm.y - north) / max(fwidth(vMapKm.y), 1e-4);
    color = mix(color, vec3(0.95, 0.55, 0.05), clamp(1.8 - off, 0.0, 1.0));
  }
  outColor = vec4(color, 1.0);
}
`;
