import type { VolcanoProvenance } from "./api.js";
import { asJson } from "./apiResponse.js";

export type Category = "slab" | "volcano" | "plume" | "boundary" | "fault";
export type Setting = "convergent" | "divergent" | "tail";
export type TraceKind = "convergent" | "divergent" | "transform" | "fault";
export type Point = [number, number];
type Trace = { kind: TraceKind; points: Point[] };

export type Cut = { lon: number; lat: number; bearing: number };
export type SectionTarget = { category: Category | "auto"; index: number; cut?: Cut };

export interface SectionProfile {
  radius_km: number;
  revision: string;
  elapsed_years: number;
  counts: Record<Category, number>;
  category: Category;
  index: number;
  position: Point;
  bearing: number;
  kind: TraceKind | "volcano" | "head" | "tail" | "free" | "custom";
  id: number;
  lower: number | null;
  pair: Point | null;
  slip: number;
  dip: number | null;
  active: boolean;
  context: string | null;
  provenance?: VolcanoProvenance;
  context_id: number | null;
  footprint_km: number | null;
  // Depth below sea level every 5 km, from A (-300) to B (+300).
  surface: number[];
  crust: number[];
  base: number[];
  owners: number[];
  slabs: { source: number; front: number; top: Point[]; base: Point[]; window: Point; incoming_crust_km: number | null; crust_fraction: number }[];
  terrain: string;
  local: (Trace & { id: number; selected: boolean })[];
  world_map: string;
  lines: Trace[];
  plumes: { position: Point; kind: "head" | "tail"; id: number }[];
  settings: { position: Point; kind: Setting }[];
}

export function requestProfile(base: string, { category, index, cut }: SectionTarget, signal: AbortSignal) {
  const query = new URLSearchParams({ category, index: String(index) });
  if (cut) for (const [key, value] of Object.entries(cut)) query.set(key, String(value));
  return fetch(base + "/cross-section/profile?" + query, { signal }).then(asJson<SectionProfile>);
}
