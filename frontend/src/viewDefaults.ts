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

// The view a saved cookie opens on. The old 2D Elevation, Biome and Elevation & Biome views are
// gone, so any cookie naming one (from before the default change or a later "(2D)" choice)
// moves to its tessellated view.
export function migratedMapView(mapView: unknown, _version: unknown): unknown {
  if (typeof mapView !== "string") return mapView;
  return Object.hasOwn(TESSELLATED_TWINS, mapView) ? TESSELLATED_TWINS[mapView] : mapView;
}
