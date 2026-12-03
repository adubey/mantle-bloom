import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  activeScalarOverlay,
  normalizeOverlays,
  overlayForLegacyView,
  overlayLayer,
  supportsOverlays,
  withLineOverlay,
  withScalarOverlay,
} from "../src/mapOverlays";

describe("map overlays (#1132)", () => {
  it("keeps at most one scalar overlay while line overlays stack", () => {
    let overlays = withLineOverlay([], "wind", true);
    overlays = withScalarOverlay(overlays, "temperature");
    overlays = withLineOverlay(overlays, "plateBoundaries", true);
    overlays = withScalarOverlay(overlays, "precipitation");
    assert.deepEqual(overlays, ["precipitation", "plateBoundaries", "wind"]);
    assert.equal(activeScalarOverlay(overlays), "precipitation");
    assert.deepEqual(withScalarOverlay(overlays, null), ["plateBoundaries", "wind"]);
    assert.deepEqual(withLineOverlay(overlays, "wind", false), ["precipitation", "plateBoundaries"]);
  });

  it("orders layers wash first, then boundaries, currents and wind on top", () => {
    assert.deepEqual(
      normalizeOverlays(["wind", "oceanCurrents", "humidity", "plateBoundaries"]),
      ["humidity", "plateBoundaries", "oceanCurrents", "wind"],
    );
  });

  it("sanitizes stored overlay lists", () => {
    assert.deepEqual(normalizeOverlays("wind"), []);
    assert.deepEqual(normalizeOverlays(["wind", "wind", "lava", 3, null]), ["wind"]);
    // Two scalars from a hand-edited cookie: the last one listed wins.
    assert.deepEqual(normalizeOverlays(["temperature", "humidity"]), ["humidity"]);
  });

  it("maps the removed standalone climate views to overlays", () => {
    assert.equal(overlayForLegacyView("temperature"), "temperature");
    assert.equal(overlayForLegacyView("oceanCurrents"), "oceanCurrents");
    assert.equal(overlayForLegacyView("combined"), null);
    assert.equal(overlayForLegacyView(undefined), null);
  });

  it("names the backend layer and the base views overlays draw over", () => {
    assert.equal(overlayLayer("plateBoundaries"), "plateBoundariesLayer");
    assert.ok(supportsOverlays("elevation") && supportsOverlays("biome") && supportsOverlays("combined"));
    assert.ok(!supportsOverlays("platesAndFaults") && !supportsOverlays("crossSection"));
  });
});
