// Pure helpers for the sea-level lesson (#1224, under #1225).

import { formatNumber, type MessageKey } from "../i18n";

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
  return formatNumber(km2 / 1e6, 1);
}

export interface Guess {
  // A message key, so the label can be translated.
  label: MessageKey;
  // The share of land the student expects to flood, as a number, for the comparison card.
  percent: number;
}

export const GUESSES: Guess[] = [
  { label: "seaLevel.guess.5", percent: 5 },
  { label: "seaLevel.guess.15", percent: 15 },
  { label: "seaLevel.guess.30", percent: 30 },
  { label: "seaLevel.guess.50", percent: 50 },
];
