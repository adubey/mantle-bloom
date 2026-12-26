import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { TUNING_MULTIPLIER_KEYS } from "../src/api.js";
import {
  DEFAULT_GLACIER_MAX_SUBSTEPS,
  DEFAULT_GLACIER_STEP_YEARS,
  DEFAULT_GLACIER_STOP_MODE,
  DEFAULT_KEEP_LAND_OFF_POLES,
  DEFAULT_LAKE_MAX_SUBSTEPS,
  DEFAULT_LAKE_STEP_YEARS,
  DEFAULT_LAKE_STOP_MODE,
  DEFAULT_SIMULATE_GLACIER_MARCH,
  DEFAULT_SPLIT_METHOD,
  DEFAULT_STEP_YEARS,
  DEFAULT_TUNING,
  DEFAULT_PLANET_VALUES,
  freshWorldControls,
} from "../src/uiDefaults.js";
import { PLATE_STEP_YEARS_TICKS } from "../src/timeSettings.js";

// The standard UI defaults from #1007. Backend model defaults are unchanged;
// these pin only what a fresh UI session / fresh UI world starts from.
describe("uiDefaults (#1007)", () => {
  it("sets the standard defaults", () => {
    assert.equal(DEFAULT_KEEP_LAND_OFF_POLES, true);
    assert.equal(DEFAULT_STEP_YEARS, 10_000);
    assert.equal(DEFAULT_SIMULATE_GLACIER_MARCH, true);
    assert.equal(DEFAULT_GLACIER_STEP_YEARS, 250);
    assert.equal(DEFAULT_GLACIER_STOP_MODE, "resolve");
    assert.equal(DEFAULT_GLACIER_MAX_SUBSTEPS, 40);
    assert.equal(DEFAULT_LAKE_STEP_YEARS, 50);
    assert.equal(DEFAULT_LAKE_STOP_MODE, "resolve");
    assert.equal(DEFAULT_LAKE_MAX_SUBSTEPS, 20);
    assert.equal(DEFAULT_SPLIT_METHOD, "rift_lines");
  });

  it("sets the RFC 0023 Stage 3 + #998 plate-motion setting and leaves every other knob at 1x", () => {
    assert.equal(DEFAULT_TUNING.contact_drag_multiplier, 0.5);
    assert.equal(DEFAULT_TUNING.craton_drag_multiplier, 1);
    assert.equal(DEFAULT_TUNING.mantle_flow_multiplier, 0);
    for (const key of TUNING_MULTIPLIER_KEYS) {
      if (key === "contact_drag_multiplier" || key === "mantle_flow_multiplier") continue;
      assert.equal(DEFAULT_TUNING[key], 1, key);
    }
  });

  it("pushes exactly the divergent defaults to a fresh world", () => {
    assert.deepEqual(freshWorldControls(), {
      lakeStepYears: 50,
      lakeStopMode: "resolve",
      lakeMaxSubsteps: 20,
      glacierStepYears: 250,
      glacierStopMode: "resolve",
      glacierMaxSubsteps: 40,
      splitMethod: "rift_lines",
      ridgePushForm: "potential_energy",
      slabDragForm: "trench_normal",
      ageForceColumn: true,
      tuning: DEFAULT_TUNING,
    });
  });

  it("uses the RFC 0025 Earth planet defaults", () => {
    assert.deepEqual(DEFAULT_PLANET_VALUES, {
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
    });
  });

  it("keeps the plate step on the Time slider's tick grid", () => {
    assert.ok(PLATE_STEP_YEARS_TICKS.includes(DEFAULT_STEP_YEARS));
  });
});
