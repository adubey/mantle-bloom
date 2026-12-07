// Which map view opens by default, and how a saved view cookie moves to it. Pure.

import type { MapView } from "./api";

// The tessellated Elevation & Biome (#1179).
export const DEFAULT_MAP_VIEW: MapView = "combinedTessellated";

// Written into the view cookie since the tessellated views became the default.
export const VIEW_COOKIE_VERSION = 2;

const TESSELLATED_TWINS: Record<string, MapView> = {
  combined: "combinedTessellated",
  elevation: "elevationTessellated",
  biome: "biomeTessellated",
};

// The view a saved cookie opens on. A cookie from before the tessellated views were the default
// names a 2D surface map because that was the default, so it moves to the tessellated twin once;
// a "(2D)" choice made since carries `version` and stays.
export function migratedMapView(mapView: unknown, version: unknown): unknown {
  if (version === VIEW_COOKIE_VERSION || typeof mapView !== "string") return mapView;
  return Object.hasOwn(TESSELLATED_TWINS, mapView) ? TESSELLATED_TWINS[mapView] : mapView;
}
