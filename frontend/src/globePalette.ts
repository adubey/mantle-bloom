// Shader inputs for the tessellated views built from a globe mesh header's `palette` (globeMesh.ts), so
// the colours come from the server (backend globe_mesh.palette) rather than a hand-synced copy.
// Pure: TessellatedMap.tsx wraps these arrays in three.js uniforms.

import type { BaseElevationPalette, CombinedPalette, ElevationPalette } from "./globeMesh";

// GLSL array sizes are fixed at compile time, so the shader's uStopE/uStopRGB arrays have this
// many entries (elevation_palette._ELEVATION_STOP_E has 11).
export const ELEVATION_STOP_COUNT = 11;

export interface BaseElevationUniformValues {
  stopE: Float32Array; // ELEVATION_STOP_COUNT elevations relative to sea level, m
  stopRGB: Float32Array; // ELEVATION_STOP_COUNT * 3 channels in [0, 1]
  lakeRGB: [number, number, number];
  seaRGB: [number, number, number];
  glacierRGB: [number, number, number];
}

export interface ElevationUniformValues extends BaseElevationUniformValues {
  glacierTone: [number, number, number]; // base, range, full elevation (m)
  mountainRGB: [number, number, number];
  plainsRGB: [number, number, number];
  terrainAlpha: number;
}

export interface CombinedUniformValues extends BaseElevationUniformValues {
  reliefBlendMax: number;
  reliefElevationRangeM: number;
  oceanPelagicReliefBlend: number;
  lakeCode: number;
  seaCode: number;
}

function unitRgb(rgb: number[]): [number, number, number] {
  return [rgb[0] / 255, rgb[1] / 255, rgb[2] / 255];
}

function baseUniformValues(palette: BaseElevationPalette): BaseElevationUniformValues {
  if (palette.stops_m.length !== ELEVATION_STOP_COUNT || palette.stops_rgb.length !== ELEVATION_STOP_COUNT) {
    throw new Error(`globe palette: expected ${ELEVATION_STOP_COUNT} elevation stops, got ${palette.stops_m.length}`);
  }
  return {
    stopE: Float32Array.from(palette.stops_m),
    stopRGB: Float32Array.from(palette.stops_rgb.flatMap(unitRgb)),
    lakeRGB: unitRgb(palette.lake_rgb),
    seaRGB: unitRgb(palette.sea_rgb),
    glacierRGB: unitRgb(palette.glacier_rgb),
  };
}

export function elevationUniformValues(palette: ElevationPalette): ElevationUniformValues {
  return {
    ...baseUniformValues(palette),
    glacierTone: [palette.glacier_tone_base, palette.glacier_tone_range, palette.glacier_tone_full_elevation_m],
    mountainRGB: unitRgb(palette.mountain_rgb),
    plainsRGB: unitRgb(palette.plains_plateau_rgb),
    terrainAlpha: palette.terrain_overlay_alpha,
  };
}

export function combinedUniformValues(palette: CombinedPalette): CombinedUniformValues {
  return {
    ...baseUniformValues(palette),
    reliefBlendMax: palette.relief_blend_max,
    reliefElevationRangeM: palette.relief_elevation_range_m,
    oceanPelagicReliefBlend: palette.ocean_pelagic_relief_blend,
    lakeCode: palette.lake_id_code,
    seaCode: palette.sea_id_code,
  };
}
