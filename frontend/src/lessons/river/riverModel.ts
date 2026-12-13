// Pure helpers for the river and base-level lesson (#1217).

import { formatNumber, t, type MessageKey } from "../i18n";

export const CHANGE_MIN_M = -500;
export const CHANGE_MAX_M = 300;
export const CHANGE_STEP_M = 100;
// Room under sea level and over the head of the river on the side view.
const SEA_MARGIN_M = 150;
const HEAD_MARGIN_M = 100;
export const DROP_TARGET_M = -500;
// A stretch counts as "cut" once its bed is this far below where it would be with no change.
export const CUT_THRESHOLD_M = 30;

// One run from the server: bed height along the river after each step.
export interface RiverRun {
  changeM: number;
  stepYears: number;
  distanceKm: number[];
  frames: number[][];
  lakeDepthM: number[];
  // How far the bowl (negative) or dome (positive) at the outlet moved the ground under each cell of the river.
  carveAlong: number[];
  // Water depth (m) on each cell of the river after each step.
  lakeAlong: number[][];
  // The range after each step, as ready-to-show image URLs (north up).
  imageUrls: string[];
  // Transparent images of the other land cut lower, the same size as the maps, to lay over them.
  cutOverlayUrls: string[];
}

export type PredictionId = "mouth" | "upstream" | "all";

export interface Prediction {
  id: PredictionId;
  // Message keys, so the words can be translated: the full choice, and a short name for the result card.
  label: MessageKey;
  short: MessageKey;
}

export const PREDICTIONS: Prediction[] = [
  { id: "mouth", label: "river.prediction.mouth", short: "river.prediction.mouthShort" },
  { id: "upstream", label: "river.prediction.upstream", short: "river.prediction.upstreamShort" },
  { id: "all", label: "river.prediction.all", short: "river.prediction.allShort" },
];

// The model's profile is jagged where the cut is passing; a short moving average makes the
// shape readable. The ends keep their true values, so the outlet height is exact.
export function smooth(profile: number[], half = 2): number[] {
  return profile.map((value, i) => {
    if (i === 0 || i === profile.length - 1) return value;
    const lo = Math.max(0, i - half);
    const hi = Math.min(profile.length - 1, i + half);
    let sum = 0;
    for (let j = lo; j <= hi; j++) sum += profile[j];
    return sum / (hi - lo + 1);
  });
}

// What the student expected, drawn at the final moment: the starting profile with their idea
// applied to a change of `changeM` at the outlet.
export function predictionProfile(id: PredictionId, start: number[], distanceKm: number[], changeM: number): number[] {
  if (id === "all") return start.map((h) => h + changeM);
  if (id === "mouth") {
    const reachKm = 20;
    return start.map((h, i) => h + changeM * Math.max(0, 1 - distanceKm[i] / reachKm));
  }
  return start;
}

// Which stretches of the river (outlet first) have been more than CUT_THRESHOLD_M lower, at step `k` or earlier, than the
// unchanged river plus the bowl's own sinking: the stretches the map draws pink.
export function cutMask(run: RiverRun, still: RiverRun, k: number): boolean[] {
  // Cut at this step or any earlier one: sediment settling back a few metres must not make the cut retreat.
  const cut = run.frames[0].map(() => false);
  for (let j = 1; j <= k; j++) {
    const now = smooth(run.frames[j]);
    const base = smooth(still.frames[j]);
    now.forEach((h, i) => {
      if (base[i] + run.carveAlong[i] - h > CUT_THRESHOLD_M) cut[i] = true;
    });
  }
  return cut;
}

// Gaps this short in the river's cells under the sea still count as sea (the server uses the same number).
const SEA_GAP_CELLS = 12;

// How the river is coloured at step `k`, in cells counted from the outlet: the first `mouth` cells are under
// the sea (display height below 0, bridging short gaps), and the first `red` cells are cut or under the sea.
// Past `red` the river is yellow, so the colour changes once; the mouth is not drawn, as on the map.
export function riverZones(run: RiverRun, still: RiverRun, k: number): { mouth: number; red: number } {
  const cut = cutMask(run, still, k);
  let mouth = 0;
  let red = 0;
  let open = true;
  run.frames[k].forEach((h, i) => {
    if (h < 0) {
      if (open && i - mouth <= SEA_GAP_CELLS) mouth = i + 1;
      else open = false;
    }
    if (h < 0 || cut[i]) red = i + 1;
  });
  return { mouth, red };
}

// How far up the river (km from the outlet) the cut has reached at step `k`. Zero before any step.
export function cutReachKm(run: RiverRun, still: RiverRun, k: number): number {
  const cut = cutMask(run, still, k);
  let reach = 0;
  cut.forEach((c, i) => {
    if (c) reach = run.distanceKm[i];
  });
  return reach;
}

// The side view's height axis, fixed for a whole lesson so the land never seems to rise or fall as the
// outlet moves: from a little under sea level to a little above the river's head.
export function heightAxis(start: number[]): { yMin: number; yMax: number } {
  return { yMin: -(SEA_MARGIN_M), yMax: Math.max(...start) + HEAD_MARGIN_M };
}

// "300 thousand years", "1 million years".
export function formatYears(years: number): string {
  if (years >= 1_000_000) return t("units.years.million", { n: formatNumber(years / 1_000_000, 2, 0) });
  return t("units.years.thousand", { n: formatNumber(years / 1000, 1, 0) });
}
