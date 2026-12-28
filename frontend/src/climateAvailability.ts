// Which map views and overlays are usable while the world has no current climate (GitHub #1295).
// With `simulate_climate_biomes` off the cached climate describes an earlier plate geometry, so
// the biome-bearing views and the five climate overlays are disabled instead of showing it. This
// file is pure (no React, no DOM): App.tsx, the pickers, the public viewer and the tests share it.
//
// The user's choice (a view, a set of overlays) is kept as a preference and never rewritten by
// availability: the *effective* view and overlays are derived from it, so switching climate back on
// restores what they had.

import { normalizeOverlays, type MapOverlay } from "./mapOverlays";

// `available`: a current climate exists. `off`: the world doesn't simulate climate. `pending`:
// climate is on but not yet computed for the current plate geometry (it needs one step).
export type ClimateAvailability = "available" | "off" | "pending";

export const CLIMATE_OVERLAYS: readonly MapOverlay[] = ["temperature", "humidity", "precipitation", "wind", "oceanCurrents"];

// A guest has no Controls to turn climate on from.
export const CLIMATE_OFF_GUEST_MESSAGE = "Climate and biomes are off for this world.";
export const CLIMATE_OFF_MESSAGE = "Climate and biomes are off. Enable them in Controls → Climate, then advance one step.";
export const CLIMATE_PENDING_MESSAGE = "Advance one step to recalculate climate and biomes.";

export function climateMessage(availability: ClimateAvailability, audience: "owner" | "guest" = "owner"): string | null {
  return availability === "off" ? (audience === "guest" ? CLIMATE_OFF_GUEST_MESSAGE : CLIMATE_OFF_MESSAGE) : availability === "pending" ? CLIMATE_PENDING_MESSAGE : null;
}

export function isClimateAvailability(value: unknown): value is ClimateAvailability {
  return value === "available" || value === "off" || value === "pending";
}

// What the UI treats the climate as, from the server's reported availability and the *applied*
// Controls toggle (`null`: no toggle to consult, as for a guest). A toggle that is off is off. A
// toggle just turned on still sees the server's old "off" until its summary catches up, which is
// "pending", not a false "Climate is off". From a server that predates the field the toggle is all
// there is, so only an explicit "off" counts and its worlds behave as before.
export function resolveClimateAvailability(reported: unknown, simulateClimateBiomes: boolean | null): ClimateAvailability {
  if (simulateClimateBiomes === false) return "off";
  if (reported === "off" && simulateClimateBiomes === true) return "pending";
  return isClimateAvailability(reported) ? reported : "available";
}

// The full app's availability and whether it is settled. `appliedToggle` is the Controls toggle as
// the server last applied it, with the world it was read for: an edit queued during a recording
// is not applied yet, and another world's toggle says nothing about this one. From a server that
// does not report availability, a world whose toggle has not been read is held as "pending" (terrain
// only, no note) rather than guessed, so no climate request goes out for it.
export function appClimateAvailability(
  reported: unknown,
  summaryWorldId: string | null,
  appliedToggle: { worldId: string | null; on: boolean } | null,
): { availability: ClimateAvailability; settled: boolean } {
  if (summaryWorldId === null) return { availability: "available", settled: true };
  const toggle = appliedToggle !== null && appliedToggle.worldId === summaryWorldId ? appliedToggle.on : null;
  if (isClimateAvailability(reported)) return { availability: resolveClimateAvailability(reported, toggle), settled: true };
  if (toggle === null) return { availability: "pending", settled: false };
  return { availability: resolveClimateAvailability(undefined, toggle), settled: true };
}

// The view (and tessellated twin) each biome-bearing view falls back to: terrain alone.
// The public /view values are still the surface-view names; the app uses the tessellated pair.
const TERRAIN_FALLBACK: Record<string, string> = {
  biome: "elevation",
  combined: "elevation",
  biomeTessellated: "elevationTessellated",
  combinedTessellated: "elevationTessellated",
};

export function viewNeedsClimate(view: string): boolean {
  return Object.hasOwn(TERRAIN_FALLBACK, view);
}

export function effectiveMapView<T extends string>(view: T, availability: ClimateAvailability): T {
  return availability === "available" ? view : ((TERRAIN_FALLBACK[view] ?? view) as T);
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
