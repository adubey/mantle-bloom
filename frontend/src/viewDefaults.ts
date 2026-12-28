// Which map view opens by default, and how a saved view cookie moves to it. Pure.

import type { MapView } from "./api";

// The tessellated Elevation & Biome (#1179).
export const DEFAULT_MAP_VIEW: MapView = "combinedTessellated";

interface MapViewGroup {
  label: string;
  options: [MapView, string][];
}

const MAPS: MapViewGroup = {
  label: "Maps",
  options: [
    ["combinedTessellated", "Elevation & Biome"],
    ["elevationTessellated", "Elevation"],
    ["biomeTessellated", "Biome"],
    ["crossSection", "Mantle cross-section"],
    ["platesAndFaults", "Plates & Faults"],
    ["riverInspector", "Rivers"],
  ],
};

const DEBUG: MapViewGroup = {
  label: "Debug >",
  options: [
    ["platesDetail", "Points"],
    ["speckle", "Coastal dither (speckle)"],
    ["geomorph", "Erosion & Deposition"],
    ["elevReason", "Last elevation change"],
    ["overlapAge", "Plate overlap age"],
    ["nodeAge", "Added/removed points"],
    ["plateInspector", "Plate Inspector"],
    ["lakeInspector", "Lake Inspector"],
    ["resources", "Resources"],
    ["soilQuality", "Soil Quality"],
    ["craton", "Cratons"],
    ["plumes", "Plumes"],
  ],
};

export function mapViewGroups(debugUi: boolean): MapViewGroup[] {
  return debugUi ? [MAPS, DEBUG] : [MAPS];
}

// A cookie can name a retired view or a debug option that isn't available this session (#1400).
export function mapViewForMenu(view: unknown, debugUi: boolean): MapView {
  for (const group of mapViewGroups(debugUi)) {
    for (const [value] of group.options) {
      if (value === view) return value;
    }
  }
  return DEFAULT_MAP_VIEW;
}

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
export function migratedMapView(mapView: unknown, _version: unknown): MapView {
  if (typeof mapView !== "string") return DEFAULT_MAP_VIEW;
  if (Object.hasOwn(TESSELLATED_TWINS, mapView)) return TESSELLATED_TWINS[mapView];
  // The session is still loading. Keep valid debug choices until we know which menu to show.
  return mapViewForMenu(mapView, true);
}
