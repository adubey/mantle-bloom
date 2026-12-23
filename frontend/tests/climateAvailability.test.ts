import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  appClimateAvailability,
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
    assert.equal(resolveClimateAvailability("available", true), "available");
    assert.equal(resolveClimateAvailability("available", false), "off");
    assert.equal(resolveClimateAvailability("off", false), "off");
  });

  it("calls a just-enabled climate pending until the summary catches up, never 'off'", () => {
    // The toggle is on but the summary still carries the old "off": that is a turn-on in flight.
    assert.equal(resolveClimateAvailability("off", true), "pending");
  });

  it("ignores an unknown value", () => {
    assert.equal(resolveClimateAvailability("nonsense", true), "available");
  });

  it("explains each unavailable state and nothing for the available one", () => {
    assert.equal(climateMessage("off"), CLIMATE_OFF_MESSAGE);
    assert.equal(climateMessage("pending"), CLIMATE_PENDING_MESSAGE);
    assert.equal(climateMessage("available"), null);
  });

  it("does not send a guest to Controls they do not have", () => {
    assert.equal(climateMessage("off", "guest"), "Climate and biomes are off for this world.");
    assert.equal(climateMessage("pending", "guest"), CLIMATE_PENDING_MESSAGE);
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

describe("appClimateAvailability (GitHub #1295)", () => {
  const applied = (worldId: string, on: boolean) => ({ worldId, on });

  it("follows the applied toggle, not a draft, and only for the same world", () => {
    assert.deepEqual(appClimateAvailability("off", "w1", applied("w1", true)), { availability: "pending", settled: true });
    assert.deepEqual(appClimateAvailability("available", "w1", applied("w1", false)), { availability: "off", settled: true });
    // Another world's toggle says nothing about this one.
    assert.deepEqual(appClimateAvailability("off", "w2", applied("w1", true)), { availability: "off", settled: true });
  });

  it("holds a legacy server's world as pending, unsettled, until its toggle is known", () => {
    assert.deepEqual(appClimateAvailability(undefined, "w1", null), { availability: "pending", settled: false });
    assert.deepEqual(appClimateAvailability(undefined, "w1", applied("w2", true)), { availability: "pending", settled: false });
    assert.deepEqual(appClimateAvailability(undefined, "w1", applied("w1", true)), { availability: "available", settled: true });
    assert.deepEqual(appClimateAvailability(undefined, "w1", applied("w1", false)), { availability: "off", settled: true });
  });

  it("is available with no world", () => {
    assert.deepEqual(appClimateAvailability(undefined, null, null), { availability: "available", settled: true });
  });
});
