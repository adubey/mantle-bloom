// The textbook half of the melting lesson (#1219). The model has no mantle temperature, water or melting, so none of
// these numbers come from it. Melting curves: Katz, Spiegelman & Langmuir (2003), simplified (the small cooling that
// melting causes is left out). Depths are km below sea level.

// The curve with water extrapolates past its calibration below this depth, and nothing in the lesson needs it deeper.
export const WET_MAX_DEPTH_KM = 110;
// The hot mantle above the sinking plate, at the lesson's hot-rock depth.
export const HOT_ROCK_C = 1300;

const RISING_C = { ridge: 1350, hotspot: 1500 } as const;
const RISE_GRADIENT_C_PER_KM = 0.45;
const WATER_DENSITY = 1030;
const ROCK_DENSITY = 3300;
const GRAVITY = 9.81;

export type RisingKind = keyof typeof RISING_C;

export function pressureGPa(depthKm: number, waterKm: number): number {
  const water = Math.max(0, Math.min(depthKm, waterKm));
  return ((WATER_DENSITY * water + ROCK_DENSITY * (depthKm - water)) * GRAVITY) / 1e6;
}

export function dryMeltC(depthKm: number, waterKm: number): number {
  const p = pressureGPa(depthKm, waterKm);
  return 1085.7 + 132.9 * p - 5.1 * p * p;
}

// The curve for rock soaked with all the water it can hold, or null below the depth it is drawn to.
export function wetMeltC(depthKm: number, waterKm: number): number | null {
  if (depthKm > WET_MAX_DEPTH_KM) return null;
  const p = pressureGPa(depthKm, waterKm);
  const water = 12 * Math.pow(p, 0.6) + p;
  return dryMeltC(depthKm, waterKm) - 43 * Math.pow(water, 0.75);
}

export function risingTempC(kind: RisingKind, depthKm: number, offsetC = 0): number {
  return RISING_C[kind] + RISE_GRADIENT_C_PER_KM * depthKm + offsetC;
}

export type MeltStart =
  | { kind: "crosses"; depthKm: number }
  | { kind: "solid" }
  | { kind: "already"; depthKm: number };

// Where rock rising from `startKm` to the plate base at `topKm` first starts to melt.
export function meltStart(rock: RisingKind, waterKm: number, topKm: number, startKm: number, offsetC = 0): MeltStart {
  const melts = (depth: number) => risingTempC(rock, depth, offsetC) >= dryMeltC(depth, waterKm);
  if (melts(startKm)) return { kind: "already", depthKm: startKm };
  // Whole kilometres, which are the sliders' stops, so the depth quoted is one the rock can be moved to and be melting.
  for (let depth = Math.ceil(startKm) - 1; depth >= topKm; depth--) if (melts(depth)) return { kind: "crosses", depthKm: depth };
  return { kind: "solid" };
}
