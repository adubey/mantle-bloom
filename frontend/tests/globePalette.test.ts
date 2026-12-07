import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { combinedUniformValues, elevationUniformValues } from "../src/globePalette.js";

describe("globePalette", () => {
  it("scales elevation colours to [0, 1] and keeps the stop order", () => {
    const stops = Array.from({ length: 11 }, (_, i) => i * 100);
    const values = elevationUniformValues({
      stops_m: stops,
      stops_rgb: stops.map(() => [255, 0, 51]),
      lake_rgb: [255, 255, 255],
      sea_rgb: [0, 0, 0],
      glacier_rgb: [51, 102, 153],
      glacier_tone_base: 0.93,
      glacier_tone_range: 0.07,
      glacier_tone_full_elevation_m: 4500,
      lake_visible_depth_m: 1,
      mountain_rgb: [255, 0, 0],
      plains_plateau_rgb: [0, 255, 0],
      terrain_overlay_alpha: 0.35,
    });
    assert.deepEqual(Array.from(values.stopE), stops);
    assert.deepEqual(Array.from(values.stopRGB.subarray(0, 3)), [1, 0, 0.2].map((v) => Math.fround(v)));
    assert.deepEqual(values.glacierRGB, [0.2, 0.4, 0.6]);
    assert.deepEqual(values.glacierTone, [0.93, 0.07, 4500]);
  });

  it("scales combined palette colours and carries relief blend constants", () => {
    const stops = Array.from({ length: 11 }, (_, i) => i * 100);
    const values = combinedUniformValues({
      stops_m: stops,
      stops_rgb: stops.map(() => [51, 102, 153]),
      lake_rgb: [0, 102, 255],
      sea_rgb: [0, 51, 204],
      glacier_rgb: [255, 255, 255],
      lake_visible_depth_m: 1,
      relief_blend_max: 0.55,
      relief_elevation_range_m: 6000,
      ocean_pelagic_relief_blend: 0.5,
      lake_id_code: 38,
      sea_id_code: 40,
    });
    assert.deepEqual(Array.from(values.stopE), stops);
    assert.deepEqual(Array.from(values.stopRGB.subarray(0, 3)), [0.2, 0.4, 0.6].map((v) => Math.fround(v)));
    assert.equal(values.reliefBlendMax, 0.55);
    assert.equal(values.reliefElevationRangeM, 6000);
    assert.equal(values.oceanPelagicReliefBlend, 0.5);
  });

  it("rejects a palette with the wrong number of stops", () => {
    assert.throws(() => elevationUniformValues({
      stops_m: [0], stops_rgb: [[0, 0, 0]], lake_rgb: [0, 0, 0], sea_rgb: [0, 0, 0], glacier_rgb: [0, 0, 0],
      glacier_tone_base: 1, glacier_tone_range: 0, glacier_tone_full_elevation_m: 1, lake_visible_depth_m: 1,
      mountain_rgb: [0, 0, 0], plains_plateau_rgb: [0, 0, 0], terrain_overlay_alpha: 0,
    }), /11 elevation stops/);
  });
});
