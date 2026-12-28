import { formatNumber, t } from "../i18n";

export interface Section {
  removed_m: number;
  surface_m: number[];
  base_rise_m: number[];
  shore_km: [number, number] | null;
}

export interface Coast {
  distance_km: number[];
  marker_km: number;
  frames: Section[];
}

export const TARGET = 1000;
export const STEP = 250;

export function validGuess(text: string) {
  return /^\d+$/.test(text) && Number.isSafeInteger(Number(text));
}

// Group the measurements used by the charts and result card so they always refer to
// the same marker and the original summit, even once the mountain has gone.
export function measurements(coast: Coast, frame: Section) {
  const top = coast.distance_km.indexOf(0);
  const marker = coast.distance_km.indexOf(coast.marker_km);
  return {
    height: frame.surface_m[top],
    drop: coast.frames[0].surface_m[top] - frame.surface_m[top],
    rise: frame.base_rise_m[top],
    markerHeight: frame.surface_m[marker],
  };
}

export interface Plot {
  left: number;
  right: number;
  min: number;
  max: number;
  ticks: number[];
  heights: number[];
  height: number;
}

export const mountain: Plot = {
  left: -48, right: 96, min: -200, max: 1200, height: 174,
  ticks: [-40, -20, 0, 20, 40, 60, 80], heights: [0, 500, 1000],
};
export const coastZoom: Plot = {
  left: 40, right: 72, min: -80, max: 100, height: 128,
  ticks: [44, 48, 52, 56, 60, 64, 68], heights: [-50, 0, 50],
};
export const base: Plot = { ...mountain, min: 0, max: 100, height: 96, heights: [0, 50, 100] };

export function axes(plot: Plot, width: number) {
  const x = (km: number) => width * (km - plot.left) / (plot.right - plot.left);
  const y = (m: number) => plot.height * (plot.max - m) / (plot.max - plot.min);
  const line = (km: number[], values: number[]) => km.flatMap((d, i) =>
    d < plot.left || d > plot.right ? [] : [`${x(d)},${y(values[i])}`]).join(" ");
  return { x, y, line };
}

export function shoreText(frame: Section) {
  const pair = frame.shore_km;
  return pair ? t("crust.chart.range", { left: formatNumber(pair[0]), right: formatNumber(pair[1]) }) : t("crust.chart.none");
}
