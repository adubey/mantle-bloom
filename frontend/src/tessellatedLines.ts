// Toggle state and persistence helpers for the tessellated views' layers: the WebGL lines
// (#1159) and the climate and motion layers (#1179).
// Pure (no three.js or DOM), so App.tsx, OverlayControls.tsx and unit tests share one definition.

import { activeScalarOverlay, type MapOverlay, type ScalarOverlay } from "./mapOverlays";

export type TessellatedLineLayer =
  "wind" | "oceanCurrents" | "plateBoundaries" | "plateMotion" | "rivers" | "coastline" | "graticule";

export type TessellatedLines = Record<TessellatedLineLayer, boolean> & {
  // At most one climate wash, as on the 2D maps.
  shading: ScalarOverlay | null;
};

// The shading, wind, ocean currents and plate boundaries live in App's shared `mapOverlays`, so
// they stay in sync with the 2D views and persist in the same cookie field; the tessellated-only
// layers persist beside it.
export type PersistedTessellatedLines = Pick<TessellatedLines, "rivers" | "coastline" | "graticule" | "plateMotion">;

export const DEFAULT_PERSISTED_TESSELLATED_LINES: PersistedTessellatedLines = {
  rivers: true,
  coastline: false,
  graticule: false,
  plateMotion: false,
};

export const TESSELLATED_LINE_OPTIONS: { id: TessellatedLineLayer; label: string }[] = [
  { id: "wind", label: "Wind" },
  { id: "oceanCurrents", label: "Ocean currents" },
  { id: "plateBoundaries", label: "Plate boundaries" },
  { id: "plateMotion", label: "Plate motion" },
  { id: "rivers", label: "Rivers" },
  { id: "coastline", label: "Coastline" },
  { id: "graticule", label: "Graticule" },
];

export function tessellatedLinesFor(persisted: PersistedTessellatedLines, overlays: MapOverlay[]): TessellatedLines {
  return {
    ...persisted,
    wind: overlays.includes("wind"),
    oceanCurrents: overlays.includes("oceanCurrents"),
    plateBoundaries: overlays.includes("plateBoundaries"),
    shading: activeScalarOverlay(overlays),
  };
}

export function normalizePersistedTessellatedLines(raw: unknown): PersistedTessellatedLines {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_PERSISTED_TESSELLATED_LINES };
  const record = raw as Record<string, unknown>;
  return {
    rivers: typeof record.rivers === "boolean" ? record.rivers : DEFAULT_PERSISTED_TESSELLATED_LINES.rivers,
    coastline: typeof record.coastline === "boolean" ? record.coastline : DEFAULT_PERSISTED_TESSELLATED_LINES.coastline,
    graticule: typeof record.graticule === "boolean" ? record.graticule : DEFAULT_PERSISTED_TESSELLATED_LINES.graticule,
    plateMotion: typeof record.plateMotion === "boolean" ? record.plateMotion : DEFAULT_PERSISTED_TESSELLATED_LINES.plateMotion,
  };
}
