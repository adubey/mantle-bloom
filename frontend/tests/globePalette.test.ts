import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { biomePaletteTexels, elevationUniformValues } from "../src/globePalette.js";

describe("globePalette", () => {
  it("packs one opaque RGBA texel per biome id", () => {
    const texels = biomePaletteTexels({ rgb: [[1, 2, 3], [40, 50, 60]], names: ["a", "b"] });
    assert.deepEqual(Array.from(texels), [1, 2, 3, 255, 40, 50, 60, 255]);
  });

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
    });
    assert.deepEqual(Array.from(values.stopE), stops);
    assert.deepEqual(Array.from(values.stopRGB.subarray(0, 3)), [1, 0, 0.2].map((v) => Math.fround(v)));
    assert.deepEqual(values.glacierRGB, [0.2, 0.4, 0.6]);
    assert.deepEqual(values.glacierTone, [0.93, 0.07, 4500]);
  });

  it("rejects a palette with the wrong number of stops", () => {
    assert.throws(() => elevationUniformValues({
      stops_m: [0], stops_rgb: [[0, 0, 0]], lake_rgb: [0, 0, 0], sea_rgb: [0, 0, 0], glacier_rgb: [0, 0, 0],
      glacier_tone_base: 1, glacier_tone_range: 0, glacier_tone_full_elevation_m: 1,
    }), /11 elevation stops/);
  });
});
