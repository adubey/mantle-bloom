import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { loopSubdivide, subdivide, subdivisionLevels } from "../src/globeSubdivide.js";

function octahedron() {
  const positions = Float32Array.from([1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 1, 0, 0, -1]);
  // Outward winding: (a, b, c) with (b - a) x (c - a) pointing away from the centre.
  const triangles = Uint32Array.from([
    0, 2, 4, 2, 1, 4, 1, 3, 4, 3, 0, 4,
    2, 0, 5, 1, 2, 5, 3, 1, 5, 0, 3, 5,
  ]);
  return { positions, triangles };
}

function vertex(positions: Float32Array, i: number): [number, number, number] {
  return [positions[i * 3], positions[i * 3 + 1], positions[i * 3 + 2]];
}

function assertClosedOutward(positions: Float32Array, triangles: Uint32Array) {
  const edgeUses = new Map<string, number>();
  for (let t = 0; t < triangles.length; t += 3) {
    const [a, b, c] = [0, 1, 2].map((k) => vertex(positions, triangles[t + k]));
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
    const v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
    const normal = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    const centre = [a[0] + b[0] + c[0], a[1] + b[1] + c[1], a[2] + b[2] + c[2]];
    assert.ok(normal[0] * centre[0] + normal[1] * centre[1] + normal[2] * centre[2] > 0, `triangle ${t / 3} faces inward`);
    for (let side = 0; side < 3; side++) {
      const p = triangles[t + side];
      const q = triangles[t + ((side + 1) % 3)];
      const key = `${p},${q}`;
      edgeUses.set(key, (edgeUses.get(key) ?? 0) + 1);
    }
  }
  // Closed and consistently wound: every directed edge once, and its reverse once.
  for (const [key, uses] of edgeUses) {
    assert.equal(uses, 1);
    const [p, q] = key.split(",");
    assert.equal(edgeUses.get(`${q},${p}`), 1);
  }
}

describe("loopSubdivide", () => {
  it("gives V + E vertices and 4T triangles on a closed outward surface", () => {
    const { positions, triangles } = octahedron();
    const out = loopSubdivide({ positions, triangles, channels: [] });
    assert.equal(out.positions.length / 3, 6 + 12);
    assert.equal(out.triangles.length / 3, 32);
    assert.deepEqual(Array.from(out.positions.subarray(0, 18)), Array.from(positions));
    assertClosedOutward(out.positions, out.triangles);
    const twice = subdivide({ positions, triangles, channels: [] }, 2);
    assert.equal(twice.positions.length / 3, 18 + 48);
    assertClosedOutward(twice.positions, twice.triangles);
  });

  it("keeps vertices on the unit sphere", () => {
    const { positions, triangles } = octahedron();
    const out = subdivide({ positions, triangles, channels: [] }, 2);
    for (let i = 0; i < out.positions.length / 3; i++) {
      assert.ok(Math.abs(Math.hypot(...vertex(out.positions, i)) - 1) < 1e-6);
    }
  });

  it("keeps a constant channel constant and smooths a step", () => {
    const { positions, triangles } = octahedron();
    const constant = new Float32Array(6).fill(7);
    const step = Float32Array.from([0, 0, 0, 0, 1, 0]); // only the north pole set
    const out = loopSubdivide({ positions, triangles, channels: [constant, step] });
    for (const value of out.channels[0]) assert.ok(Math.abs(value - 7) < 1e-5);
    // North pole: Loop's vertex rule, valence 4: beta = 3/32, 1 - 4 beta = 5/8.
    assert.ok(Math.abs(out.channels[1][4] - 0.625) < 1e-6);
    // Edge (0, 4): 3/8 (0 + 1) + 1/8 (0 + 0).
    const north = Array.from(out.channels[1].subarray(6)).filter((value) => Math.abs(value - 0.375) < 1e-6);
    assert.equal(north.length, 4);
    // Equatorial edge (0, 2) has the pole as one opposite vertex: 1/8.
    const equator = Array.from(out.channels[1].subarray(6)).filter((value) => Math.abs(value - 0.125) < 1e-6);
    assert.equal(equator.length, 4);
  });
});

describe("subdivisionLevels", () => {
  it("subdivides while the result stays within the vertex budget", () => {
    assert.equal(subdivisionLevels(30_000), 2);
    assert.equal(subdivisionLevels(140_000), 1);
    assert.equal(subdivisionLevels(200_000), 0);
    assert.equal(subdivisionLevels(0), 0);
    assert.equal(subdivisionLevels(10, 1e9, 3), 3);
  });
});
