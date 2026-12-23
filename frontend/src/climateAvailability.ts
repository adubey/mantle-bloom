// Which map views and overlays are usable while the world has no current climate (GitHub #1295).
// With `simulate_climate_biomes` off the cached climate describes an earlier plate geometry, so
// the biome-bearing views and the five climate overlays are disabled instead of showing it. This
// file is pure (no React, no DOM): App.tsx, the pickers, the public viewer and the tests share it.
//
// The user's choice (a view, a set of overlays) is kept as a preference and never rewritten by
// availability: the *effective* view and overlays are derived from it, so switching climate back on
// restores what they had.

import type { MapView } from "./api";
import { normalizeOverlays, type MapOverlay } from "./mapOverlays";

// `available`: a current climate exists. `off`: the world doesn't simulate climate. `pending`:
// climate is on but not yet computed for the current plate geometry (it needs one step).
export type ClimateAvailability = "available" | "off" | "pending";

export const CLIMATE_OVERLAYS: readonly MapOverlay[] = ["temperature", "humidity", "precipitation", "wind", "oceanCurrents"];

export const CLIMATE_OFF_MESSAGE = "Climate and biomes are off. Enable them in Controls → Climate, then advance one step.";
export const CLIMATE_PENDING_MESSAGE = "Advance one step to recalculate climate and biomes.";

export function climateMessage(availability: ClimateAvailability): string | null {
  return availability === "off" ? CLIMATE_OFF_MESSAGE : availability === "pending" ? CLIMATE_PENDING_MESSAGE : null;
}

export function isClimateAvailability(value: unknown): value is ClimateAvailability {
  return value === "available" || value === "off" || value === "pending";
}

// What the UI treats the climate as. Turning the toggle off takes effect at once, without waiting
// for the server. Turning it on does not: it waits for the server's own availability (a world
// that has not stepped since is "pending", not "available"). From a server that predates the
// field the toggle is all there is, so only an explicit "off" counts and its worlds behave as before.
export function resolveClimateAvailability(reported: unknown, simulateClimateBiomes: boolean | null): ClimateAvailability {
  if (simulateClimateBiomes === false) return "off";
  return isClimateAvailability(reported) ? reported : "available";
}

// The view (and tessellated twin) each biome-bearing view falls back to: terrain alone.
const TERRAIN_FALLBACK: Partial<Record<string, MapView>> = {
  biome: "elevation",
  combined: "elevation",
  biomeTessellated: "elevationTessellated",
  combinedTessellated: "elevationTessellated",
};

export function viewNeedsClimate(view: string): boolean {
  return Object.hasOwn(TERRAIN_FALLBACK, view);
}

export function effectiveMapView(view: MapView, availability: ClimateAvailability): MapView {
  return availability === "available" ? view : TERRAIN_FALLBACK[view] ?? view;
}

export function overlayNeedsClimate(overlay: MapOverlay): boolean {
  return CLIMATE_OVERLAYS.includes(overlay);
}

// The overlays actually drawn and requested: the saved ones minus the climate ones when climate
// isn't current. Plate boundaries and the like stay.
export function effectiveOverlays(saved: MapOverlay[], availability: ClimateAvailability): MapOverlay[] {
  return availability === "available" ? saved : saved.filter((overlay) => !overlayNeedsClimate(overlay));
}

// The saved overlays after the user changes the *effective* list in the picker. Climate overlays
// hidden by unavailability stay in the saved list (the picker can't have touched them), so they
// come back with the climate.
export function mergeOverlayChange(saved: MapOverlay[], next: MapOverlay[], availability: ClimateAvailability): MapOverlay[] {
  if (availability === "available") return normalizeOverlays(next);
  return normalizeOverlays([...saved.filter(overlayNeedsClimate), ...next]);
}
