// Real confirmed exoplanets within RFC 0025's bounds (0.4-2.5 R⊕, 2500-15000 K,
// 0.1-20 yr, 0.25-2.0× bolometric flux), offered as presets in Solar System Config.
// Values are approximate published figures (NASA Exoplanet Archive, Dec 2026).
// Gravity uses Earth-like bulk density (g ∝ R) because many transit worlds have only
// mass upper limits; unmeasured properties (tilt, wobble, moons, day length, atmosphere,
// greenhouse, water) stay at Earth defaults.

import type { PlanetValues } from "./api";
import { EARTH_RADIUS_KM, gravityForEarthDensity } from "./solarSystemMath";
import { DEFAULT_PLANET_VALUES } from "./uiDefaults";

export interface ExoplanetPreset {
  name: string;
  planetRadiusEarth: number;
  starTemperatureK: number;
  yearLengthEarthYears: number;
  solarMultiplier: number;
  spectralType: string;
  note?: string;
}

export const EXOPLANET_PRESETS: readonly ExoplanetPreset[] = [
  {
    name: "Kepler-442 b",
    planetRadiusEarth: 1.34,
    starTemperatureK: 4402,
    yearLengthEarthYears: 0.31,
    solarMultiplier: 0.70,
    spectralType: "K5V",
  },
  {
    name: "Kepler-186 f",
    planetRadiusEarth: 1.17,
    starTemperatureK: 3755,
    yearLengthEarthYears: 0.36,
    solarMultiplier: 0.29,
    spectralType: "M1V",
    note: "Controversial archive flag.",
  },
  {
    name: "Kepler-62 e",
    planetRadiusEarth: 1.61,
    starTemperatureK: 4925,
    yearLengthEarthYears: 0.34,
    solarMultiplier: 1.20,
    spectralType: "K2V",
  },
  {
    name: "Kepler-62 f",
    planetRadiusEarth: 1.41,
    starTemperatureK: 4925,
    yearLengthEarthYears: 0.73,
    solarMultiplier: 0.41,
    spectralType: "K2V",
  },
  {
    name: "Kepler-452 b",
    planetRadiusEarth: 1.63,
    starTemperatureK: 5757,
    yearLengthEarthYears: 1.05,
    solarMultiplier: 1.10,
    spectralType: "G2V",
    note: "Controversial archive flag.",
  },
  {
    name: "TOI-700 d",
    planetRadiusEarth: 1.07,
    starTemperatureK: 3480,
    yearLengthEarthYears: 0.10,
    solarMultiplier: 0.86,
    spectralType: "M2V",
  },
  {
    name: "K2-3 d",
    planetRadiusEarth: 1.52,
    starTemperatureK: 3896,
    yearLengthEarthYears: 0.12,
    solarMultiplier: 1.45,
    spectralType: "M0V",
  },
  {
    name: "Kepler-22 b",
    planetRadiusEarth: 2.10,
    starTemperatureK: 5518,
    yearLengthEarthYears: 0.79,
    solarMultiplier: 1.09,
    spectralType: "G5V",
    note: "Likely sub-Neptune at this radius.",
  },
  {
    name: "Kepler-296 f",
    planetRadiusEarth: 1.80,
    starTemperatureK: 3740,
    yearLengthEarthYears: 0.17,
    solarMultiplier: 0.44,
    spectralType: "M2V",
    note: "Likely sub-Neptune.",
  },
  {
    name: "Kepler-283 c",
    planetRadiusEarth: 1.82,
    starTemperatureK: 4351,
    yearLengthEarthYears: 0.25,
    solarMultiplier: 0.90,
    spectralType: "K5V",
    note: "Likely sub-Neptune.",
  },
  {
    name: "Kepler-1229 b",
    planetRadiusEarth: 1.40,
    starTemperatureK: 3784,
    yearLengthEarthYears: 0.24,
    solarMultiplier: 0.49,
    spectralType: "M0V",
  },
  {
    name: "Kepler-1544 b",
    planetRadiusEarth: 1.78,
    starTemperatureK: 4886,
    yearLengthEarthYears: 0.46,
    solarMultiplier: 0.84,
    spectralType: "K2V",
  },
  {
    name: "Kepler-1606 b",
    planetRadiusEarth: 2.07,
    starTemperatureK: 5422,
    yearLengthEarthYears: 0.54,
    solarMultiplier: 1.40,
    spectralType: "G8V",
    note: "Likely sub-Neptune.",
  },
  {
    name: "Kepler-1638 b",
    planetRadiusEarth: 1.87,
    starTemperatureK: 5710,
    yearLengthEarthYears: 0.71,
    solarMultiplier: 1.38,
    spectralType: "G4V",
    note: "Likely sub-Neptune.",
  },
  {
    name: "Kepler-1652 b",
    planetRadiusEarth: 1.60,
    starTemperatureK: 3638,
    yearLengthEarthYears: 0.10,
    solarMultiplier: 0.81,
    spectralType: "M2V",
  },
  {
    name: "Kepler-69 c",
    planetRadiusEarth: 1.71,
    starTemperatureK: 5638,
    yearLengthEarthYears: 0.66,
    solarMultiplier: 1.91,
    spectralType: "G4V",
  },
];

/** Builds PlanetValues for a preset, starting from Earth defaults for unmeasured fields. */
export function planetValuesForPreset(preset: ExoplanetPreset): PlanetValues {
  const planetRadiusKm = Math.round(preset.planetRadiusEarth * EARTH_RADIUS_KM * 10) / 10;
  return {
    ...DEFAULT_PLANET_VALUES,
    planetRadiusKm,
    surfaceGravityMS2: gravityForEarthDensity(planetRadiusKm),
    starTemperatureK: preset.starTemperatureK,
    yearLengthEarthYears: preset.yearLengthEarthYears,
    solarMultiplier: preset.solarMultiplier,
  };
}

function roundToStep(value: number, step: number): number {
  return Math.round(value / step) * step;
}

/**
 * Builds PlanetValues and axial tilt for a non-Earth preset, randomizing moons (0-3),
 * axial tilt, and obliquity wobble. Planets without moons can have no tilt or wobble.
 */
export function solarSystemValuesForPreset(
  preset: ExoplanetPreset,
  rng: () => number = Math.random,
): { planet: PlanetValues; axialTiltDeg: number } {
  const moonCount = Math.floor(rng() * 4);
  let axialTiltDeg: number;
  let obliquityWobbleDeg: number;
  let obliquityWobblePeriodYears: number;

  if (moonCount === 0) {
    if (rng() < 0.35) {
      axialTiltDeg = 0;
      obliquityWobbleDeg = 0;
      obliquityWobblePeriodYears = DEFAULT_PLANET_VALUES.obliquityWobblePeriodYears;
    } else {
      axialTiltDeg = roundToStep(rng() * 45, 0.5);
      obliquityWobbleDeg = roundToStep(rng() * 20, 0.5);
      obliquityWobblePeriodYears = roundToStep(10000 + rng() * 190000, 1000);
    }
  } else {
    axialTiltDeg = roundToStep(2 + rng() * 38, 0.5);
    obliquityWobbleDeg = roundToStep(rng() * 12, 0.5);
    obliquityWobblePeriodYears = roundToStep(20000 + rng() * 100000, 1000);
  }

  return {
    planet: {
      ...planetValuesForPreset(preset),
      moonCount,
      obliquityWobbleDeg,
      obliquityWobblePeriodYears,
    },
    axialTiltDeg,
  };
}
