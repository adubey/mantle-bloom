import assert from "node:assert/strict";
import { test } from "node:test";
import { IDENTITY_ROTATION, matApply, rotationMatrix, toPixels, type Vec3 } from "../src/rotation";
import { ScreenProjector, type Pixel } from "../src/screenProjector";

const front: Vec3 = [1, 0, 0];
const globe = new ScreenProjector("globe", IDENTITY_ROTATION, 800, 600);

// Same east/north parameter order as plate_bounding_ellipse, centered at +X.
function ellipse(major: number, minor = major): Vec3[] {
  return Array.from({ length: 72 }, (_, i) => {
    const angle = i * Math.PI / 36;
    const y = major * Math.PI / 180 * Math.cos(angle);
    const z = minor * Math.PI / 180 * Math.sin(angle);
    const r = Math.hypot(y, z);
    return [Math.cos(r), y * Math.sin(r) / r, z * Math.sin(r) / r];
  });
}

function rotated(degrees: number, major: number, minor = major) {
  const rotation = rotationMatrix([0, 0, 1], degrees * Math.PI / 180);
  return new ScreenProjector("globe", rotation, 800, 600).fillRings(ellipse(major, minor), front);
}

// Canvas fills all subpaths together using nonzero winding. Count signed crossings
// of a ray to the right of a known point in the unit disc.
function filled(rings: Pixel[][], y: number, z: number) {
  const [x, row] = toPixels(globe.transform, y, z);
  let winding = 0;
  for (const ring of rings) {
    let [ax, ay] = ring.at(-1)!;
    for (const [bx, by] of ring) {
      assert.ok(Number.isFinite(bx) && Number.isFinite(by));
      if ((ay > row) !== (by > row) && ax + (row - ay) * (bx - ax) / (by - ay) > x) {
        winding += by > ay ? 1 : -1;
      }
      [ax, ay] = [bx, by];
    }
  }
  return winding !== 0;
}

test("a cap centered on the rim fills to the edge, including crossings at sampled vertices", () => {
  const cap = rotated(90, 30);
  assert.ok(filled(cap, 0.999, 0));
  assert.ok(!filled(cap, 0.8, 0));
  const large = rotated(90, 125);
  assert.ok(filled(large, 0, 0));
  assert.ok(filled(large, 0.999, 0));
  assert.ok(!filled(large, -0.8, 0));
});

test("four crossings can form a continuous band or two disjoint tips", () => {
  for (const angle of [0, 180]) {
    const rings = rotated(angle, 120, 60);
    assert.equal(rings.length, angle === 0 ? 1 : 2);
    assert.ok(filled(rings, -0.95, 0));
    assert.ok(filled(rings, 0.95, 0));
    assert.equal(filled(rings, 0, 0), angle === 0);
    assert.ok(!filled(rings, 0, 0.95));
  }
});

test("an outline on just one hemisphere can bound a cap, a hole, the disc, or nothing", () => {
  const cap = rotated(0, 30);
  assert.ok(filled(cap, 0, 0));
  assert.ok(!filled(cap, 0.8, 0));
  const hole = rotated(180, 120);
  assert.ok(!filled(hole, 0, 0));
  assert.ok(filled(hole, 0.95, 0));
  for (const radius of [90, 120]) {
    const disc = rotated(0, radius);
    assert.ok(filled(disc, 0, 0));
    assert.ok(filled(disc, 0, -0.999));
    assert.deepEqual(rotated(180, 180 - radius), []);
  }
});

test("touching the rim does not open a gap or flood the disc", () => {
  assert.deepEqual(rotated(120, 30), []);
  assert.ok(filled(rotated(-60, 150), 0, 0));
  const tangent = rotated(60, 30);
  assert.ok(!filled(tangent, 0, 0));
  assert.ok(filled(tangent, Math.sin(Math.PI / 3), 0));
});

test("a rounded sliver viewed edge-on never tints the whole disc", () => {
  // A nearly collinear fit, rounded to the six decimals sent by plate_summary.
  const major = 0.03;
  const minor = major * Math.sqrt(1e-9);
  const tilt = rotationMatrix([2, 3, 1], 33 * Math.PI / 360);
  const points = ellipse(major * 180 / Math.PI, minor * 180 / Math.PI).map((p) =>
    matApply(tilt, p).map((n) => Math.round(n * 1e6) / 1e6) as Vec3);
  // Undo the tilt in the view, leaving the plate barely inside the rim.
  const view = rotationMatrix([0, 1, 0], Math.PI / 2 - 1.5 * minor);
  const rotation = [0, 3, 6].flatMap((i) => matApply(tilt, view.slice(i, i + 3) as Vec3));
  const rings = new ScreenProjector("globe", rotation, 800, 600).fillRings(points, matApply(tilt, front));
  assert.ok(!filled(rings, 0, 0));
});

test("invalid or collapsed globe outlines have no fill", () => {
  const bad: Vec3[][] = [
    [], [front, front, front], ellipse(35, 0), ellipse(120, 0),
    [front, [0, 0, 0], [0, 1, 0]],
    // A figure eight with two consecutive entries in rim order.
    [
      [-1, 1, -1], [1, 1, -1], [1, -1, 1], [-1, -1, 1],
      [-1, 1, 1], [1, 1, 1], [1, -1, -1], [-1, -1, -1],
    ],
    [front, [-1, 0, 0], [0, 1, 0]], [front, [NaN, 0, 0], [0, 0, 1]],
  ];
  for (const points of bad) assert.deepEqual(globe.fillRings(points, front), []);
});

test("both flat projections preserve the existing seam unwrap", () => {
  for (const projection of ["behrmann", "eckert4"] as const) {
    const flat = new ScreenProjector(projection, rotationMatrix([0, 0, 1], 3), 800, 600);
    const points = ellipse(35);
    assert.deepEqual(flat.fillRings(points, front), [flat.loop(points, front)]);
  }
});
