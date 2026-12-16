// Pure helpers for the rain-shadow lesson (#1221): what the server sends, the student's guess, and the
// colours that match the map.

import type { MessageKey } from "../i18n";

// The compass bearing the wind blows from. The lesson turns it between the two winds that cross the range.
export type WindFrom = 0 | 180;
export const WIND_SOUTH: WindFrom = 180;
export const WIND_NORTH: WindFrom = 0;
export const WINDS: WindFrom[] = [WIND_SOUTH, WIND_NORTH];

// Which way the wind blows on the screen, as an angle in degrees (0 is toward the right, 180 toward the left).
export function windAngle(run: Pick<RainRun, "upwindSide">): number {
  return run.upwindSide === "left" ? 0 : 180;
}

// The role of the band on one side of the crest: the one the wind reaches first is "upwind".
export function bandRole(run: Pick<RainRun, "upwindSide">, side: "left" | "right"): "upwind" | "lee" {
  return run.upwindSide === side ? "upwind" : "lee";
}

// The bands (km each side of the crest) the server averages the upwind and lee rain over.
export const BAND_NEAR_KM = 20;
export const BAND_FAR_KM = 100;
// The chart's rain axis is at least this tall, so a dry run does not look wet.
const RAIN_AXIS_MIN_MM = 3000;
const RAIN_AXIS_STEP_MM = 500;

export interface RampStop {
  mmPerYr: number;
  rgb: [number, number, number];
}

// One answer from the server: the range under one wind, lined up on its crest, upwind first.
export interface RainRun {
  windFrom: WindFrom;
  distanceKm: number[];
  heightM: number[];
  rainMm: number[];
  upwindMm: number;
  leeMm: number;
  // Which side of the picture the wind comes from. The picture is never turned, so this is how the chart
  // knows which band is upwind.
  upwindSide: "left" | "right";
  ramp: RampStop[];
  // The rain map and the same view with no rain on it, as ready-to-show image URLs (wind blows left to right).
  mapUrl: string;
  reliefUrl: string;
}

export type PredictionId = "upwind" | "lee" | "same";

export interface Prediction {
  id: PredictionId;
  // Message keys: the full choice, a short name for the result card, and the word on the chart bands.
  label: MessageKey;
  short: MessageKey;
}

export const PREDICTIONS: Prediction[] = [
  { id: "upwind", label: "rain.prediction.upwind", short: "rain.prediction.upwindShort" },
  { id: "lee", label: "rain.prediction.lee", short: "rain.prediction.leeShort" },
  { id: "same", label: "rain.prediction.same", short: "rain.prediction.sameShort" },
];

// What the model shows: which side gets more rain, or "same" when the two bands are within a tenth.
export function wetterSide(run: Pick<RainRun, "upwindMm" | "leeMm">): PredictionId {
  const high = Math.max(run.upwindMm, run.leeMm);
  if (high === 0 || Math.abs(run.upwindMm - run.leeMm) <= 0.1 * high) return "same";
  return run.upwindMm > run.leeMm ? "upwind" : "lee";
}

// How much rain the far side gets for each 100 that falls on the wind's side, as a whole number.
export function leePercent(run: Pick<RainRun, "upwindMm" | "leeMm">): number {
  return run.upwindMm > 0 ? Math.round((100 * run.leeMm) / run.upwindMm) : 0;
}

// A band's word on the chart for the student's guess: what they expected of that side.
export type BandGuess = "wetter" | "drier" | "same";
export const BAND_WORDS: Record<BandGuess, MessageKey> = {
  wetter: "rain.chart.guessWetter", drier: "rain.chart.guessDrier", same: "rain.chart.guessSame",
};
export function bandGuess(choice: PredictionId | null, band: "upwind" | "lee"): BandGuess | null {
  if (choice === null) return null;
  if (choice === "same") return "same";
  return choice === band ? "wetter" : "drier";
}

// The colour for `mm` of rain, from the server's ramp (the same stops the map is painted with).
export function rainColor(ramp: RampStop[], mm: number): string {
  if (ramp.length === 0) return "rgb(128 128 128)";
  if (mm <= ramp[0].mmPerYr) return css(ramp[0].rgb);
  for (let i = 1; i < ramp.length; i++) {
    if (mm <= ramp[i].mmPerYr) {
      const a = ramp[i - 1];
      const b = ramp[i];
      const f = (mm - a.mmPerYr) / (b.mmPerYr - a.mmPerYr);
      return css([0, 1, 2].map((k) => a.rgb[k] + (b.rgb[k] - a.rgb[k]) * f) as [number, number, number]);
    }
  }
  return css(ramp[ramp.length - 1].rgb);
}

function css(rgb: [number, number, number]): string {
  return `rgb(${rgb.map((v) => Math.round(v)).join(" ")})`;
}

// The rain axis, fixed over both winds so turning the wind never changes the scale.
export function rainAxisMax(runs: RainRun[]): number {
  const peak = Math.max(0, ...runs.flatMap((r) => r.rainMm));
  return Math.max(RAIN_AXIS_MIN_MM, Math.ceil(peak / RAIN_AXIS_STEP_MM) * RAIN_AXIS_STEP_MM);
}
