import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import { decodeGlobeMesh, type GlobeMeshData } from "../src/globeMesh.js";
import { SHORE_GRADE_M, coastChannel, globeSurface, lakeChannel, rgbaTexels } from "../src/globeSurface.js";

// Golden fixture (backend unit_tests/globe_fixtures.octahedron_mesh_and_attributes): elevation_m
// [-4000, -200, 0, 40, 1200, 6000], lake_shore_m [-1000, -1000, -3, 12, -1000, -1000],
// flags [1, 1, 0, 2, 4, 8], sea_ice_cover [255, 128, 0, 0, 0, 0], sea level 0, lake
// visibility depth 1 m.
function fixture(): GlobeMeshData {
  const bytes = readFileSync(new URL("./fixtures/globe_mesh_v1.bin", import.meta.url));
  return decodeGlobeMesh(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer);
}

describe("globeSurface", () => {
  it("bounds the coast to [-1, 1] with a shallow-water gradient", () => {
    assert.deepEqual(Array.from(coastChannel(fixture())), [-1, -1, 1, 1, 1, 1]);
    const shallow = fixture();
    shallow.attributes.elevation_m = Float32Array.from([-5, -200, 0, 40, 1200, 6000]);
    assert.equal(coastChannel(shallow)[0], Math.fround(-5 / SHORE_GRADE_M));
  });

  it("takes the Biome and Combined views' sea from the ocean flag, not sea level", () => {
    for (const field of ["biome", "combined"] as const) {
      const mesh = fixture();
      mesh.header = { ...mesh.header, field };
      mesh.attributes.flags = Uint8Array.from([1, 0, 1, 0, 0, 0]);
      assert.deepEqual(Array.from(coastChannel(mesh)), [-1, 1, -0, 1, 1, 1]);
    }
  });

  it("keeps all 9 channels for the combined field", () => {
    const combined = fixture();
    combined.header = { ...combined.header, field: "combined" };
    combined.attributes.biome_shade = Float32Array.from([0.8, 0.9, 1.0, 1.1, 1.2, 1.0]);
    const surface = globeSurface(combined, 6 * 16);
    assert.deepEqual(Object.keys(surface.channels), [
      "elevation_m", "hillshade", "sea_ice", "coast", "lake", "inland_sea", "glacier", "frozen_lake", "biome_shade",
    ]);
  });

  it("marks visible lake water +1 and grades the dry shore", () => {
    assert.deepEqual(Array.from(lakeChannel(fixture())), [-1, -1, -3 / SHORE_GRADE_M, 1, -1, -1].map(Math.fround));
  });

  it("subdivides within the vertex budget and keeps each channel per vertex", () => {
    const surface = globeSurface(fixture(), 6 * 16);
    assert.equal(surface.levels, 2);
    const vertexCount = surface.positions.length / 3;
    assert.equal(vertexCount, 66);
    assert.equal(surface.triangles.length / 3, 8 * 16);
    assert.deepEqual(Object.keys(surface.channels), [
      "elevation_m", "hillshade", "sea_ice", "coast", "lake", "inland_sea", "glacier", "frozen_lake",
      "mountain", "plains_plateau",
    ]);
    for (const values of Object.values(surface.channels)) assert.equal(values.length, vertexCount);
  });

  it("expands an RGB grid to opaque RGBA texels", () => {
    const texels = rgbaTexels({ height: 1, width: 2, components: 3, data: Uint8Array.from([1, 2, 3, 4, 5, 6]) });
    assert.deepEqual(Array.from(texels), [1, 2, 3, 255, 4, 5, 6, 255]);
  });
});
