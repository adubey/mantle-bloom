// The tessellated views' climate and motion layers (#1179): the shapes of
// GET /worlds/{world_id}/map-layers (backend app/map_layer_data.py). Pure.

import type { TessellatedLines } from "./tessellatedLines";
import type { Vec3 } from "./rotation";

export type ScalarLayerName = "temperatureLayer" | "humidityLayer" | "precipitationLayer";
export type MapLayerName = ScalarLayerName | "windLayer" | "oceanCurrentsLayer" | "plateMotion";

export interface ScalarLayerData {
  width: number;
  height: number;
  // RGBA per cell, row 0 north: colour, and in alpha the encoded value (1..255).
  rgba_base64: string;
  levels: { code: number; major: boolean }[];
  // Wash opacity at the lowest and highest encoded values.
  alpha: [number, number];
}

export interface ArrowData {
  points: Vec3[]; // tail to tip, in the world's frame
  width_frac: number; // 0 thinnest, 1 widest
  color: [number, number, number];
}

export interface ArrowLayerData {
  arrows: ArrowData[];
  swells: Vec3[];
}

export type MapLayerData = Partial<
  Record<ScalarLayerName, ScalarLayerData> & Record<"windLayer" | "oceanCurrentsLayer" | "plateMotion", ArrowLayerData>
>;

// The layers the server has to send for these toggles.
export function wantedMapLayers(lines: TessellatedLines): MapLayerName[] {
  const wanted: MapLayerName[] = [];
  if (lines.shading) wanted.push(`${lines.shading}Layer`);
  if (lines.oceanCurrents) wanted.push("oceanCurrentsLayer");
  if (lines.wind) wanted.push("windLayer");
  if (lines.plateMotion) wanted.push("plateMotion");
  return wanted;
}

export function shadingData(data: MapLayerData | null, lines: TessellatedLines): ScalarLayerData | null {
  return lines.shading ? (data?.[`${lines.shading}Layer`] ?? null) : null;
}

// The enabled arrow layers, bottom first: plate motion under currents under wind.
export function arrowLayers(data: MapLayerData | null, lines: TessellatedLines): ArrowLayerData[] {
  const enabled = [
    lines.plateMotion ? data?.plateMotion : undefined,
    lines.oceanCurrents ? data?.oceanCurrentsLayer : undefined,
    lines.wind ? data?.windLayer : undefined,
  ];
  return enabled.filter((layer): layer is ArrowLayerData => layer !== undefined);
}
