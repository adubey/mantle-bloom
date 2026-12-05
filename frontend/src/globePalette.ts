// Shader inputs for the 3D Globe built from a globe mesh header's `palette` (globeMesh.ts), so
// the colours come from the server (backend globe_mesh.palette) rather than a hand-synced copy.
// Pure: Globe3D.tsx wraps these arrays in three.js uniforms and a DataTexture.

import type { BiomePalette, ElevationPalette } from "./globeMesh";

// GLSL array sizes are fixed at compile time, so the shader's uStopE/uStopRGB arrays have this
// many entries (render_image._ELEVATION_STOP_E has 11).
export const ELEVATION_STOP_COUNT = 11;

export interface ElevationUniformValues {
  stopE: Float32Array; // ELEVATION_STOP_COUNT elevations relative to sea level, m
  stopRGB: Float32Array; // ELEVATION_STOP_COUNT * 3 channels in [0, 1]
  lakeRGB: [number, number, number];
  seaRGB: [number, number, number];
  glacierRGB: [number, number, number];
  glacierTone: [number, number, number]; // base, range, full elevation (m)
}

function unitRgb(rgb: number[]): [number, number, number] {
  return [rgb[0] / 255, rgb[1] / 255, rgb[2] / 255];
}

export function elevationUniformValues(palette: ElevationPalette): ElevationUniformValues {
  if (palette.stops_m.length !== ELEVATION_STOP_COUNT || palette.stops_rgb.length !== ELEVATION_STOP_COUNT) {
    throw new Error(`globe palette: expected ${ELEVATION_STOP_COUNT} elevation stops, got ${palette.stops_m.length}`);
  }
  return {
    stopE: Float32Array.from(palette.stops_m),
    stopRGB: Float32Array.from(palette.stops_rgb.flatMap(unitRgb)),
    lakeRGB: unitRgb(palette.lake_rgb),
    seaRGB: unitRgb(palette.sea_rgb),
    glacierRGB: unitRgb(palette.glacier_rgb),
    glacierTone: [palette.glacier_tone_base, palette.glacier_tone_range, palette.glacier_tone_full_elevation_m],
  };
}

// RGBA bytes, one texel per biome id (width = class count, height 1), for the biome shader's
// texelFetch lookup.
export function biomePaletteTexels(palette: BiomePalette): Uint8Array {
  const texels = new Uint8Array(palette.rgb.length * 4);
  palette.rgb.forEach((rgb, id) => {
    texels.set([rgb[0], rgb[1], rgb[2], 255], id * 4);
  });
  return texels;
}
