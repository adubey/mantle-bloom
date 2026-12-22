import assert from "node:assert/strict";
import { test } from "node:test";
import { crossSectionUrl, requestCrossSection } from "../src/crossSectionApi.js";
import {
  advanceCrossSectionPosition,
  depthKmFromZoomU,
  nearbyCrossSectionPositions,
  sectionGeometryForDepth,
  sectionHorizontalScale,
} from "../src/crossSectionFrames.js";
import { projectGreatCirclePoint } from "../src/crossSectionLocator.js";

test("requests the selected cross-section frame with its dimensions and abort signal", async () => {
  const controller = new AbortController();
  let requestedUrl = "";
  let requestedSignal: AbortSignal | null | undefined;

  const response = await requestCrossSection(
    "http://localhost:8123/worlds/abc123",
    73,
    119,
    1100,
    611,
    controller.signal,
    async (input, init) => {
      requestedUrl = String(input);
      requestedSignal = init?.signal;
      return new Response(JSON.stringify({ image_base64: "cG5n" }), { status: 200 });
    },
  );

  const url = new URL(requestedUrl);
  assert.equal(url.origin, "http://localhost:8123");
  assert.equal(url.pathname, "/worlds/abc123/cross-section");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    plane_angle_deg: "73",
    position_index: "119",
    width: "1100",
    height: "611",
  });
  assert.equal(requestedSignal, controller.signal);
  assert.deepEqual(response, { image_base64: "cG5n" });
});

test("encodes the plumes flag only when enabled", () => {
  const without = crossSectionUrl("http://x", 10, 2, 320, 200);
  assert.equal(without.includes("show_plumes"), false);

  const withPlumes = crossSectionUrl("http://x", 10, 2, 320, 200, false, false, true);
  assert.equal(withPlumes.includes("show_plumes=true"), true);
});

test("omits default depth_km and show_slabs params and encodes non-defaults", () => {
  const defaults = new URL(crossSectionUrl("http://x", 0, 0, 1100, 611));
  assert.equal(defaults.searchParams.has("depth_km"), false);
  assert.equal(defaults.searchParams.has("show_slabs"), false);

  const custom = new URL(crossSectionUrl("http://x", 0, 0, 1100, 611, false, false, false, 1400, false));
  assert.equal(custom.searchParams.get("depth_km"), "1400");
  assert.equal(custom.searchParams.get("show_slabs"), "false");
});

// Shared numeric (depth_km, VE, arc_length_km) vectors pinned with backend/unit_tests/test_cross_section.py.
const ZOOM_VECTORS: ReadonlyArray<[number, number, number]> = [
  [350, 2.0, 3000.0],
  [700, 1.5929070369483649, 4970.027563593128],
  [1400, 1.26867641417981, 6940.055127186257],
  [2890, 1.0, 9000.0],
];

test("sectionGeometryForDepth matches shared backend vectors and round-trips depthKmFromZoomU", () => {
  for (const [depthKm, expectedVe, expectedArc] of ZOOM_VECTORS) {
    const geom = sectionGeometryForDepth(depthKm);
    assert.ok(Math.abs(geom.verticalExaggeration - expectedVe) < 1e-12);
    assert.ok(Math.abs(geom.arcLengthKm - expectedArc) < 1e-12);
    assert.ok(Math.abs(depthKmFromZoomU(geom.u) - depthKm) < 1e-9);
  }
  assert.throws(() => sectionGeometryForDepth(Number.NaN), RangeError);
  // Arc length scales with radius, keeping the same angular wedge (no fold-over on small planets).
  const small = sectionGeometryForDepth(0.4 * 2890, 0.4 * 6371);
  assert.ok(Math.abs(small.arcLengthKm - 0.4 * 9000) < 1e-9);
  const large = sectionGeometryForDepth(2 * 2890, 2 * 6371);
  assert.ok(Math.abs(large.arcLengthKm - 2 * 9000) < 1e-9);
});

test("sectionHorizontalScale matches backend dual-axis fit at 1100x611 and 320x180 CMB", () => {
  // 1100x611 at 350 km is width-bound; 320x180 at 2,890 km is height-bound (~0.024444 px/km).
  const wideScale = sectionHorizontalScale(1100, 611, 350);
  assert.ok(Math.abs(wideScale - 0.29558) < 1e-4);
  const thumbCmbScale = sectionHorizontalScale(320, 180, 2890);
  assert.ok(Math.abs(thumbCmbScale - 0.024444) < 1e-4);
});

test("preserves the backend status when section rendering is unavailable", async () => {
  await assert.rejects(
    requestCrossSection("", 0, 0, 1100, 611, undefined, async () =>
      new Response("section rendering is not implemented", { status: 501, statusText: "Not Implemented" })),
    /501 Not Implemented/,
  );
});

test("selects only nearby prefetch frames and wraps around the great circle", () => {
  assert.deepEqual(nearbyCrossSectionPositions(119, 120, 8), [118, 0, 117, 1, 116, 2, 115, 3]);
  assert.deepEqual(nearbyCrossSectionPositions(4, 8, 20), [3, 5, 2, 6, 1, 7, 0]);
  const remainingFrames = nearbyCrossSectionPositions(37, 120, 119);
  assert.equal(remainingFrames.length, 119);
  assert.equal(new Set(remainingFrames).size, 119);
  assert.equal(remainingFrames.includes(37), false);
});

test("fast arc keyboard steps wrap across two positions", () => {
  assert.equal(advanceCrossSectionPosition(0, 120, -1, 2), 118);
  assert.equal(advanceCrossSectionPosition(119, 120, 1, 2), 1);
});

test("locator shows the equator horizontally and oblique planes tilted", () => {
  const equator = projectGreatCirclePoint(0, Math.PI / 2, 130, 130, 106);
  assert.ok(Math.abs(equator.x - 130) < 1e-10);
  assert.ok(equator.y > 130);

  const meridian = projectGreatCirclePoint(90, 0, 130, 130, 106);
  assert.ok(Math.abs(meridian.x - 130) < 1e-10);
  assert.ok(meridian.y < 130);

  const oblique = projectGreatCirclePoint(45, 0, 130, 130, 106);
  assert.ok(oblique.x > 130);
  assert.ok(oblique.y < 130);
});
