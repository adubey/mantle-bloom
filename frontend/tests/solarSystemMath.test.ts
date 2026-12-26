import assert from "node:assert/strict";
import { test } from "node:test";
import {
  approxAuFromYear,
  axisLineEndpoints,
  blackbodyRgb,
  equatorArcPaths,
  gravityForEarthDensity,
  impliedBulkDensityEarth,
  impliedMassEarth,
  isSolarSystemModified,
  moonRadiusVisual,
  orbitRadiusVisual,
  planetRadiusVisual,
  pointerOrbitRadius,
  tiltDegFromDrag,
  yearFromOrbitPointer,
  yearFromOrbitRadiusVisual,
} from "../src/solarSystemMath";

test("blackbodyRgb matches Solar, M-dwarf, and blue-white hues", () => {
  const [sr, sg, sb] = blackbodyRgb(5772);
  assert.equal(sr, 255);
  assert.ok(sg > 230 && sb > 200);

  const [mr, mg, mb] = blackbodyRgb(3000);
  assert.equal(mr, 255);
  assert.ok(mb < mg && mg < mr);

  const [br, bg, bb] = blackbodyRgb(12000);
  assert.equal(bb, 255);
  assert.ok(br < bg && bg < bb);
});

test("orbitRadiusVisual and yearFromOrbitRadiusVisual round-trip monotonically", () => {
  const rShort = orbitRadiusVisual(0.1);
  const rEarth = orbitRadiusVisual(1);
  const rLong = orbitRadiusVisual(20);
  assert.ok(rShort < rEarth && rEarth < rLong);
  assert.equal(yearFromOrbitRadiusVisual(rShort), 0.1);
  assert.equal(yearFromOrbitRadiusVisual(rEarth), 1);
  assert.equal(yearFromOrbitRadiusVisual(rLong), 20);
});

test("approxAuFromYear follows Kepler's third law", () => {
  assert.ok(Math.abs(approxAuFromYear(1) - 1) < 1e-9);
  assert.ok(Math.abs(approxAuFromYear(8) - 4) < 1e-9);
});

test("planetRadiusVisual and moonRadiusVisual increase monotonically", () => {
  assert.ok(planetRadiusVisual(2548.4) < planetRadiusVisual(6371));
  assert.ok(planetRadiusVisual(6371) < planetRadiusVisual(15927.5));
  assert.ok(moonRadiusVisual(0) < moonRadiusVisual(1));
  assert.ok(moonRadiusVisual(1) < moonRadiusVisual(2));
});

test("axisLineEndpoints and tiltDegFromDrag stay consistent", () => {
  const upright = axisLineEndpoints(100, 100, 50, 0);
  assert.equal(upright.northX, 100);
  assert.equal(upright.northY, 50);

  const sideways = axisLineEndpoints(100, 100, 50, 90);
  assert.ok(Math.abs(sideways.northX - 150) < 1e-9);
  assert.ok(Math.abs(sideways.northY - 100) < 1e-9);

  assert.equal(tiltDegFromDrag(100, 100, 100, 20), 0);
  assert.equal(tiltDegFromDrag(100, 100, 150, 50), 45);
  assert.equal(tiltDegFromDrag(100, 100, 200, 100), 90);
});

test("equatorArcPaths renders prograde front stub moving left-to-right", () => {
  const eq = equatorArcPaths(300, 180, 30, 0);
  assert.ok(eq.backPath.startsWith("M"));
  assert.ok(eq.frontArrowPath.startsWith("M"));
  assert.equal(eq.arrowHeadPoints.split(" ").length, 3);

  const coords = [...eq.frontArrowPath.matchAll(/[ML]([\d.-]+),([\d.-]+)/g)].map((m) => [
    Number(m[1]),
    Number(m[2]),
  ]);
  const [startX, startY] = coords[0];
  const [endX, endY] = coords[coords.length - 1];
  // Left limb moving rightward across the near (lower) side when north is up.
  assert.ok(startX < 300, `expected left-limb start, got ${startX}`);
  assert.ok(endX > startX, `expected prograde rightward arc, got ${startX} -> ${endX}`);
  assert.ok(endY > startY, `expected near (lower) side arc, got ${startY} -> ${endY}`);
});

test("gravityForEarthDensity and impliedBulkDensityEarth match backend formula", () => {
  assert.equal(gravityForEarthDensity(6371), 9.81);
  assert.equal(gravityForEarthDensity(6371 * 2), 19.62);
  assert.equal(gravityForEarthDensity(6371 * 0.5), 4.91);
  assert.ok(Math.abs(impliedBulkDensityEarth(6371 * 2, 19.62) - 1) < 0.01);
  assert.ok(Math.abs(impliedMassEarth(6371 * 2, 19.62) - 8) < 0.01);
  // Regression for backend parity at the 3.0× Earth density warning boundary (Astra review).
  const boundaryDensity = impliedBulkDensityEarth(2598.4, 12.012);
  assert.ok(boundaryDensity < 3.0, `expected backend-matching density < 3.0, got ${boundaryDensity}`);
});

test("pointerOrbitRadius, yearFromOrbitPointer, and isSolarSystemModified", () => {
  assert.equal(yearFromOrbitPointer(100, 180, 100 + orbitRadiusVisual(1), 180), 1);
  assert.ok(Math.abs(pointerOrbitRadius(100, 180, 200, 180 + 36) - Math.hypot(100, 100)) < 1e-9);
  assert.equal(isSolarSystemModified({ a: 1 }, { a: 1 }, 23.5, 23.5), false);
  assert.equal(isSolarSystemModified({ a: 2 }, { a: 1 }, 23.5, 23.5), true);
  assert.equal(isSolarSystemModified({ a: 1 }, { a: 1 }, 30, 23.5), true);
});
