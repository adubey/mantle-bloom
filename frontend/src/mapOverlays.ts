// The map overlays (#1132): climate layers and plate boundaries drawn over the Elevation,
// Biome and Elevation & Biome maps instead of replacing them as standalone views. Each overlay
// is a transparent PNG the server renders for the map's projection, orientation and size
// (backend app/map_overlays.py) and the canvas composites over the base frame (MapCanvas.tsx),
// so any combination costs one image per overlay rather than one per combination.
//
// Scalar overlays (temperature, moisture, precipitation) are a translucent colour wash with
// isolines; two washes at once mix into colours neither legend describes, so at most one is
// on at a time. Line overlays (wind, ocean currents, plate boundaries) stack freely.

export type ScalarOverlay = "temperature" | "humidity" | "precipitation";
export type LineOverlay = "wind" | "oceanCurrents" | "plateBoundaries";
export type MapOverlay = ScalarOverlay | LineOverlay;
// The backend's layer name for an overlay (map_overlays.OVERLAY_LAYERS).
export type MapOverlayLayer = `${MapOverlay}Layer`;

export const SCALAR_OVERLAYS: { id: ScalarOverlay; label: string }[] = [
  { id: "temperature", label: "Temperature" },
  { id: "humidity", label: "Moisture (humidity)" },
  { id: "precipitation", label: "Precipitation" },
];

export const LINE_OVERLAYS: { id: LineOverlay; label: string }[] = [
  { id: "wind", label: "Wind" },
  { id: "oceanCurrents", label: "Ocean currents" },
  { id: "plateBoundaries", label: "Plate boundaries" },
];

// Bottom to top: the wash under every line, boundaries under the arrows, and wind (which
// crosses land and sea) above currents (sea only).
const DRAW_ORDER: MapOverlay[] = ["temperature", "humidity", "precipitation", "plateBoundaries", "oceanCurrents", "wind"];
const SCALAR_IDS = new Set<string>(SCALAR_OVERLAYS.map((o) => o.id));

// The map views overlays draw over.
export const OVERLAY_BASE_VIEWS = ["elevation", "biome", "combined"] as const;
export type OverlayBaseView = (typeof OVERLAY_BASE_VIEWS)[number];

export function supportsOverlays(view: string): view is OverlayBaseView {
  return (OVERLAY_BASE_VIEWS as readonly string[]).includes(view);
}

export function isScalarOverlay(id: MapOverlay): id is ScalarOverlay {
  return SCALAR_IDS.has(id);
}

export function overlayLayer(id: MapOverlay): MapOverlayLayer {
  return `${id}Layer`;
}

// Any stored or requested overlay list, made valid: known ids only, no repeats, at most one
// scalar (the last one listed wins, as the most recent choice), in drawing order.
export function normalizeOverlays(raw: unknown): MapOverlay[] {
  if (!Array.isArray(raw)) return [];
  const known = raw.filter((v): v is MapOverlay => typeof v === "string" && (DRAW_ORDER as string[]).includes(v));
  const scalar = [...known].reverse().find(isScalarOverlay);
  const wanted = new Set(known.filter((id) => !isScalarOverlay(id) || id === scalar));
  return DRAW_ORDER.filter((id) => wanted.has(id));
}

// The scalar shading choice: `null` turns shading off, any other replaces the current one.
export function withScalarOverlay(overlays: MapOverlay[], scalar: ScalarOverlay | null): MapOverlay[] {
  return normalizeOverlays([...overlays.filter((id) => !isScalarOverlay(id)), ...(scalar ? [scalar] : [])]);
}

export function withLineOverlay(overlays: MapOverlay[], id: LineOverlay, on: boolean): MapOverlay[] {
  return normalizeOverlays(on ? [...overlays, id] : overlays.filter((o) => o !== id));
}

export function activeScalarOverlay(overlays: MapOverlay[]): ScalarOverlay | null {
  return overlays.find(isScalarOverlay) ?? null;
}

// Temperature, Wind, Ocean currents, Humidity and Precipitation were standalone map views
// before #1132. A saved view (the mantle-bloom-view cookie) naming one opens on Elevation &
// Biome with that layer as an overlay, rather than on a view the picker no longer offers.
const LEGACY_CLIMATE_VIEWS = new Set<string>(["temperature", "wind", "oceanCurrents", "humidity", "precipitation"]);

export function overlayForLegacyView(view: unknown): MapOverlay | null {
  return typeof view === "string" && LEGACY_CLIMATE_VIEWS.has(view) ? (view as MapOverlay) : null;
}
