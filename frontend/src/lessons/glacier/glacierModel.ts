// Pure numbers and shapes for the glacier-and-climate lesson (#1218, #1249).

import type { MessageKey } from "../i18n";

export const TEMP_MIN_C = -4;
export const TEMP_MAX_C = 4;
export const TEMP_STEP_C = 1;
export const WARM_TARGET_C = 2;

export interface GlacierRun {
  tempOffsetC: number;
  stepYears: number;
  distanceKm: number[];
  bedM: number[];
  snowlineM: number;
  baselineSnowlineM: number;
  iceFrames: number[][];
  lengthKm: number[];
  cropN: number;
  cropZ: Float32Array;
  cropRain: Float32Array;
  cropIceFrames: Float32Array[];
}

export type PredictionId = "instant" | "lags" | "grows";

export interface PredictionOption {
  id: PredictionId;
  label: MessageKey;
  short: MessageKey;
}

export const PREDICTIONS: PredictionOption[] = [
  { id: "instant", label: "glacier.prediction.instant", short: "glacier.prediction.instantShort" },
  { id: "lags", label: "glacier.prediction.lags", short: "glacier.prediction.lagsShort" },
  { id: "grows", label: "glacier.prediction.grows", short: "glacier.prediction.growsShort" },
];

// Elevation bounds (m) for the valley profile chart, rounded to 500 m steps.
export function heightAxis(bedM: number[], iceFrames: number[][]): { yMin: number; yMax: number } {
  const minBed = Math.min(...bedM);
  let maxSurface = Math.max(...bedM);
  for (const frame of iceFrames) {
    for (let i = 0; i < frame.length; i++) {
      const top = (bedM[i] ?? 0) + frame[i];
      if (top > maxSurface) maxSurface = top;
    }
  }
  const yMin = Math.floor(minBed / 500) * 500;
  const yMax = Math.ceil((maxSurface + 200) / 500) * 500;
  return { yMin, yMax: Math.max(yMax, yMin + 500) };
}

// Model years until the glacier's length reaches its final steady value (0 if unchanged).
export function lagYears(lengthKm: number[], stepYears: number): number {
  if (lengthKm.length <= 1) return 0;
  const finalLength = lengthKm[lengthKm.length - 1];
  for (let i = 0; i < lengthKm.length; i++) {
    if (Math.abs(lengthKm[i] - finalLength) < 0.05) {
      return i * stepYears;
    }
  }
  return (lengthKm.length - 1) * stepYears;
}

// Change in glacier length (km) between frame 0 and frame k.
export function lengthChangeKm(lengthKm: number[], frameIndex: number): number {
  if (lengthKm.length === 0) return 0;
  const k = Math.min(Math.max(frameIndex, 0), lengthKm.length - 1);
  return Math.round((lengthKm[k] - lengthKm[0]) * 10) / 10;
}
