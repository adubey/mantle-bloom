import { TUNING_MULTIPLIER_KEYS } from "./api";
import type { PlanetValues, SplitMethod, StopMode, TuningMultipliers } from "./api";

// Standard UI defaults for a fresh session and every freshly generated UI
// world (#1007). These are UI choices only: the backend model defaults in
// backend/app/world.py are unchanged, so API/replay worlds keep the model
// values. Where a default below diverges from the backend world default,
// App's fresh-Generate flow pushes it to the new world through the existing
// controls endpoint (see freshWorldControls below); loading an existing
// world still adopts that world's own stored values instead.

// (1) Generate -> Advanced: keep initial land outside the polar caps.
export const DEFAULT_KEEP_LAND_OFF_POLES = true;
// (2) Tectonic plate step: 10,000 yr/step (Time dialog's Plates slider).
export const DEFAULT_STEP_YEARS = 10_000;
// (5) Lake substeps: 50 yr, stopping once lakes resolve.
export const DEFAULT_LAKE_STEP_YEARS = 50;
export const DEFAULT_LAKE_STOP_MODE: StopMode = "resolve";
export const DEFAULT_LAKE_MAX_SUBSTEPS = 20;
// (3) Glacier march on, and (4) 250 yr substeps stopping once ice resolves.
// With the 10,000 yr plate step above a march is 40 substeps, not the
// minutes-long Myr-step march the old off default guarded against.
export const DEFAULT_SIMULATE_GLACIER_MARCH = true;
export const DEFAULT_GLACIER_STEP_YEARS = 250;
export const DEFAULT_GLACIER_STOP_MODE: StopMode = "resolve";
// Average steps to resolution across historical settled glacier runs (~40 in #789, ~43 in #811).
export const DEFAULT_GLACIER_MAX_SUBSTEPS = 40;
// (6) RFC 0018 rift-line plate splitting.
export const DEFAULT_SPLIT_METHOD: SplitMethod = "rift_lines";
// (7) RFC 0023 Stage 3 + #998 plate-motion setting (#1277): collision braking at 0.5x (craton component
// left at 1x) and static background mantle flow at 0x so plates run on physical slab suction, while every
// other geomorphic-budget knob stays at 1x.
export const DEFAULT_TUNING: TuningMultipliers = {
  ...(Object.fromEntries(TUNING_MULTIPLIER_KEYS.map((k) => [k, 1])) as TuningMultipliers),
  contact_drag_multiplier: 0.5,
  mantle_flow_multiplier: 0,
};
// Generate -> Climate solver resolution: matches backend app/hydroclimate/climate_grid.py's
// CLIMATE_DENSITY_CHOICES / DEFAULT_CLIMATE_DENSITY.
export const DEFAULT_CLIMATE_DENSITY = 4;
export const CLIMATE_DENSITY_CHOICES: { value: number; label: string }[] = [
  { value: 8, label: "High" },
  { value: 4, label: "Standard" },
  { value: 2, label: "Medium" },
  { value: 1, label: "Low" },
  { value: 0.5, label: "Very Low" },
];
// Generate -> Ocean solver resolution (#1383): HEALPix nside the climate ocean solver runs
// on. 16 is the calibrated default with smooth interpolation onto the climate grid; 32
// matches the moisture solve grid for real added ocean detail at about four times the
// spin-up cost. Values mirror backend app/hydroclimate/ocean.py's
// CLIMATE_OCEAN_NSIDE_CHOICES / CLIMATE_OCEAN_NSIDE.
export const DEFAULT_OCEAN_NSIDE = 16;
export const OCEAN_NSIDE_CHOICES: { value: number; label: string }[] = [
  { value: 16, label: "Standard (smooth)" },
  { value: 32, label: "High (finer ocean detail, slower)" },
];
// (8) RFC 0021's force forms the #998 setting was run with (B.1 ridge push, B.2 sunk-slab drag, B.3 age force column).
export const DEFAULT_RIDGE_PUSH_FORM = "potential_energy";
export const DEFAULT_SLAB_DRAG_FORM = "trench_normal";
export const DEFAULT_AGE_FORCE_COLUMN = true;
// RFC 0025 Earth-default planet parameters (UI defaults equal backend defaults).
// Degrees, matching backend app/world.py's DEFAULT_AXIAL_TILT_DEG (Earth's real tilt).
export const DEFAULT_AXIAL_TILT_DEG = 23.5;

export const DEFAULT_PLANET_VALUES: PlanetValues = {
  planetRadiusKm: 6371,
  surfaceGravityMS2: 9.81,
  atmospherePressureBar: 1.01325,
  greenhouseOpticalDepth: 0.62,
  atmosphereMode: "manual",
  co2Ppm: 400,
  backgroundPressureBar: 1.0128447,
  groundAlbedoShort: 0.2,
  groundAlbedoLong: 0.3,
  vegetationAlbedoShort: 0.1,
  vegetationAlbedoLong: 0.45,
  oceanAlbedoShort: 0.07,
  oceanAlbedoLong: 0.05,
  snowAlbedoShort: 0.85,
  snowAlbedoLong: 0.55,
  iceAlbedoShort: 0.55,
  iceAlbedoLong: 0.3,
  waterInventoryMultiplier: 1,
  solarMultiplier: 1,
  starTemperatureK: 5772,
  obliquityWobbleDeg: 0,
  obliquityWobblePeriodYears: 41000,
  moonCount: 1,
  moonSizeEarthMoons: 1,
  moonDistanceKm: 384400,
  moonWobbleCoupling: 0,
  dayLengthHours: 23.9345,
  yearLengthEarthYears: 1,
  eccentricity: 0,
  perihelionLongitudeDeg: 282.9,
};

// The controls payload a freshly generated world needs so its stored values
// match the UI defaults above. Plate step years travel on step/Play, and
// keep-land-off-poles / glacier march travel on the generate request itself,
// so none of those belong here.
// Matching backend groundwater.GROUNDWATER_SHARE_DEFAULT, the share a newly generated world
// gets (#1285). Used only until the world's own controls load, so a loaded old save shows 0%.
export const DEFAULT_GROUNDWATER_SHARE = 0.6;

export function freshWorldControls(): {
  lakeStepYears: number;
  lakeStopMode: StopMode;
  lakeMaxSubsteps: number;
  glacierStepYears: number;
  glacierStopMode: StopMode;
  glacierMaxSubsteps: number;
  splitMethod: SplitMethod;
  ridgePushForm: string;
  slabDragForm: string;
  ageForceColumn: boolean;
  tuning: TuningMultipliers;
} {
  return {
    lakeStepYears: DEFAULT_LAKE_STEP_YEARS,
    lakeStopMode: DEFAULT_LAKE_STOP_MODE,
    lakeMaxSubsteps: DEFAULT_LAKE_MAX_SUBSTEPS,
    glacierStepYears: DEFAULT_GLACIER_STEP_YEARS,
    glacierStopMode: DEFAULT_GLACIER_STOP_MODE,
    glacierMaxSubsteps: DEFAULT_GLACIER_MAX_SUBSTEPS,
    splitMethod: DEFAULT_SPLIT_METHOD,
    ridgePushForm: DEFAULT_RIDGE_PUSH_FORM,
    slabDragForm: DEFAULT_SLAB_DRAG_FORM,
    ageForceColumn: DEFAULT_AGE_FORCE_COLUMN,
    tuning: DEFAULT_TUNING,
  };
}
