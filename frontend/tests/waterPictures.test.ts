import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { inflateSync } from "node:zlib";
import { rotationForCenter } from "../src/rotation";
import { bestViewCentre, paintGlobe } from "../src/lessons/water/mapModel";
import { WATER_PLANETS } from "../src/lessons/water/waterModel";
import { PLANET_PICTURE } from "../src/lessons/water/waterText";
import { fakeMap } from "./waterFixtures";

const SIZE = 280;
const pictureFile = (planet: (typeof WATER_PLANETS)[number]) => new URL(`../public${PLANET_PICTURE[planet]}`, import.meta.url);

// The RGBA pixels of a PNG written by bin/debug/render_water_planets.ts (8-bit RGBA, no filtering, one IDAT chunk run).
function decode(file: Buffer): { size: number; pixels: Uint8Array } {
  assert.deepEqual([...file.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a], "a PNG");
  const size = file.readUInt32BE(16);
  assert.equal(file.readUInt32BE(20), size, "square");
  const parts: Buffer[] = [];
  for (let at = 8; at < file.length;) {
    const length = file.readUInt32BE(at);
    if (file.toString("ascii", at + 4, at + 8) === "IDAT") parts.push(file.subarray(at + 8, at + 8 + length));
    at += 12 + length;
  }
  const rows = inflateSync(Buffer.concat(parts));
  const pixels = new Uint8Array(size * size * 4);
  for (let y = 0; y < size; y++) {
    assert.equal(rows[y * (size * 4 + 1)], 0, "filter none");
    pixels.set(rows.subarray(y * (size * 4 + 1) + 1, (y + 1) * (size * 4 + 1)), y * size * 4);
  }
  return { size, pixels };
}

describe("the still pictures of the planets on the opening screen", () => {
  for (const planet of WATER_PLANETS) {
    it(`${planet}: the checked-in picture is the committed dataset's planet, painted as the lesson opens it`, () => {
      const file = readFileSync(pictureFile(planet));
      assert.ok(file.length < 30_000, "small enough to load at once");
      const { size, pixels } = decode(file);
      assert.equal(size, SIZE);
      const map = fakeMap(undefined, planet);
      const [lat, lon] = bestViewCentre(map);
      const expected = paintGlobe(map, { size: SIZE, projection: "globe", rotation: rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180), selected: null });
      assert.ok(Buffer.from(pixels).equals(Buffer.from(expected.buffer)), "rerun bin/debug/render_water_planets.ts after rebuilding a dataset");
    });
  }

  it("shows two different planets", () => {
    const [a, b] = WATER_PLANETS.map((planet) => readFileSync(pictureFile(planet)));
    assert.ok(!a.equals(b));
  });
});
