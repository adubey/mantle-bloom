import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  CLIMATE_OFF_MESSAGE,
  CLIMATE_PENDING_MESSAGE,
  climateMessage,
  effectiveMapView,
  effectiveOverlays,
  mergeOverlayChange,
  resolveClimateAvailability,
  viewNeedsClimate,
} from "../src/climateAvailability.js";
import type { MapView } from "../src/api.js";
import { overlayForLegacyView, type MapOverlay } from "../src/mapOverlays.js";

describe("resolveClimateAvailability (GitHub #1295)", () => {
  it("treats a server that predates the field as available unless the toggle is off", () => {
    assert.equal(resolveClimateAvailability(undefined, true), "available");
    assert.equal(resolveClimateAvailability(undefined, null), "available");
    assert.equal(resolveClimateAvailability(undefined, false), "off");
  });

  it("takes the server's word, but turning climate off applies at once", () => {
    assert.equal(resolveClimateAvailability("pending", true), "pending");
    assert.equal(resolveClimateAvailability("off", true), "off");
    assert.equal(resolveClimateAvailability("available", false), "off");
  });

  it("does not become available on the toggle alone once the server has said otherwise", () => {
    // Turning climate on: the toggle is true but the server still reports off or pending.
    assert.equal(resolveClimateAvailability("off", true), "off");
    assert.equal(resolveClimateAvailability("pending", true), "pending");
  });

  it("ignores an unknown value", () => {
    assert.equal(resolveClimateAvailability("nonsense", true), "available");
  });

  it("explains each unavailable state and nothing for the available one", () => {
    assert.equal(climateMessage("off"), CLIMATE_OFF_MESSAGE);
    assert.equal(climateMessage("pending"), CLIMATE_PENDING_MESSAGE);
    assert.equal(climateMessage("available"), null);
  });
});

describe("effectiveMapView", () => {
  const biomeBearing: [MapView, MapView][] = [
    ["biome", "elevation"],
    ["combined", "elevation"],
    ["biomeTessellated", "elevationTessellated"],
    ["combinedTessellated", "elevationTessellated"],
  ];

  it("falls back to terrain alone in both the 2D and the tessellated families", () => {
    for (const [saved, fallback] of biomeBearing) {
      assert.equal(effectiveMapView(saved, "off"), fallback, saved);
      assert.equal(effectiveMapView(saved, "pending"), fallback, saved);
      assert.equal(effectiveMapView(saved, "available"), saved, saved);
      assert.equal(viewNeedsClimate(saved), true, saved);
    }
  });

  it("leaves every view that needs no climate alone", () => {
    const independent: MapView[] = [
      "elevation", "elevationTessellated", "crossSection", "platesDetail", "resources", "soilQuality",
      "plateInspector", "platesAndFaults", "hc", "hm", "craton", "plumes",
    ];
    for (const view of independent) {
      assert.equal(effectiveMapView(view, "off"), view, view);
      assert.equal(viewNeedsClimate(view), false, view);
    }
  });
});

describe("overlays while climate is unavailable", () => {
  const saved: MapOverlay[] = ["precipitation", "plateBoundaries", "oceanCurrents", "wind"];

  it("hides the five climate overlays and keeps plate boundaries", () => {
    assert.deepEqual(effectiveOverlays(saved, "off"), ["plateBoundaries"]);
    assert.deepEqual(effectiveOverlays(["temperature", "humidity"], "pending"), []);
    assert.deepEqual(effectiveOverlays(saved, "available"), saved);
  });

  it("keeps the hidden ones saved when the picker changes the rest, and restores them with the climate", () => {
    const next = mergeOverlayChange(saved, [], "off");
    assert.deepEqual(next, ["precipitation", "oceanCurrents", "wind"]);
    assert.deepEqual(effectiveOverlays(next, "off"), []);
    assert.deepEqual(effectiveOverlays(next, "available"), next);
    assert.deepEqual(mergeOverlayChange(next, ["plateBoundaries"], "off"), ["precipitation", "plateBoundaries", "oceanCurrents", "wind"]);
  });

  it("is a plain normalization while climate is available", () => {
    assert.deepEqual(mergeOverlayChange(saved, ["wind", "temperature", "wind"], "available"), ["temperature", "wind"]);
  });

  it("keeps a legacy cookie's climate view as a hidden overlay over the terrain fallback", () => {
    // A saved "temperature" view opens as Elevation & Biome with that overlay (#1132); with no
    // climate that is Elevation with no overlay, and the choice survives for when it returns.
    const overlay = overlayForLegacyView("temperature");
    assert.equal(overlay, "temperature");
    assert.equal(effectiveMapView("combined", "off"), "elevation");
    assert.deepEqual(effectiveOverlays([overlay!], "off"), []);
    assert.deepEqual(effectiveOverlays([overlay!], "available"), ["temperature"]);
  });
});
