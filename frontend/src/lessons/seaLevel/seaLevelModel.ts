// Pure helpers for the sea-level lesson (#1224, under #1225).

// The ETOPO Earth save's own name (bin/debug/build_earth_save.py stamps it into the save).
export const EARTH_WORLD_NAME = "Earth (ETOPO 2022)";

export const SEA_MIN_M = -150;
export const SEA_MAX_M = 250;
export const SEA_STEP_M = 10;
export const RISE_TARGET_M = 100;
export const FALL_TARGET_M = -120;

// Share of today's land that is gone (positive) or gained (negative) at another sea level.
export function landLossPercent(baselineKm2: number, nowKm2: number): number {
  if (!(baselineKm2 > 0)) return 0;
  return ((baselineKm2 - nowKm2) / baselineKm2) * 100;
}

// Share of today's land that is added at another sea level (positive when the sea is lower).
export function landGainPercent(baselineKm2: number, nowKm2: number): number {
  return -landLossPercent(baselineKm2, nowKm2);
}

export function millionKm2(km2: number): string {
  return (km2 / 1e6).toFixed(1);
}

export interface Guess {
  label: string;
  // The share of land the student expects to flood, as a number, for the comparison card.
  percent: number;
}

export const GUESSES: Guess[] = [
  { label: "A little: about 5%", percent: 5 },
  { label: "Some: about 15%", percent: 15 },
  { label: "A lot: about 30%", percent: 30 },
  { label: "Half: about 50%", percent: 50 },
];
