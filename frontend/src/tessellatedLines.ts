// Toggle state and persistence helpers for the tessellated views' WebGL line layers (#1159).
// Pure (no three.js or DOM), so App.tsx, OverlayControls.tsx and unit tests share one definition.

export type TessellatedLineLayer = "rivers" | "plateBoundaries" | "coastline" | "graticule";

export interface TessellatedLines {
  rivers: boolean;
  plateBoundaries: boolean;
  coastline: boolean;
  graticule: boolean;
}

// `plateBoundaries` lives in App's shared `mapOverlays` so it stays in sync with the 2D views
// and persists in the same cookie field; the three tessellated-only layers persist beside it.
export type PersistedTessellatedLines = Omit<TessellatedLines, "plateBoundaries">;

export const DEFAULT_PERSISTED_TESSELLATED_LINES: PersistedTessellatedLines = {
  rivers: true,
  coastline: false,
  graticule: false,
};

export const TESSELLATED_LINE_OPTIONS: { id: TessellatedLineLayer; label: string }[] = [
  { id: "rivers", label: "Rivers" },
  { id: "plateBoundaries", label: "Plate boundaries" },
  { id: "coastline", label: "Coastline" },
  { id: "graticule", label: "Graticule" },
];

export function normalizePersistedTessellatedLines(raw: unknown): PersistedTessellatedLines {
  if (!raw || typeof raw !== "object") return { ...DEFAULT_PERSISTED_TESSELLATED_LINES };
  const record = raw as Record<string, unknown>;
  return {
    rivers: typeof record.rivers === "boolean" ? record.rivers : DEFAULT_PERSISTED_TESSELLATED_LINES.rivers,
    coastline: typeof record.coastline === "boolean" ? record.coastline : DEFAULT_PERSISTED_TESSELLATED_LINES.coastline,
    graticule: typeof record.graticule === "boolean" ? record.graticule : DEFAULT_PERSISTED_TESSELLATED_LINES.graticule,
  };
}
