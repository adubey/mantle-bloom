import { asJson } from "./apiResponse.js";

export interface CrossSectionResponse {
  // Raw PNG bytes, base64-encoded, following the /worlds/{world_id}/render image response convention.
  image_base64: string;
  arc_length_km?: number;
  section_depth_km?: number;
  vertical_exaggeration?: number;
  show_slabs?: boolean;
}

export function crossSectionUrl(
  apiBase: string,
  planeAngleDeg: number,
  positionIndex: number,
  width: number,
  height: number,
  showBoundaries = false,
  showFaults = false,
  showPlumes = false,
  depthKm = 350,
  showSlabs = true,
): string {
  const params = new URLSearchParams({
    plane_angle_deg: String(planeAngleDeg),
    position_index: String(positionIndex),
    width: String(width),
    height: String(height),
  });
  if (showBoundaries) params.set("show_boundaries", "true");
  if (showFaults) params.set("show_faults", "true");
  if (showPlumes) params.set("show_plumes", "true");
  if (depthKm !== 350) params.set("depth_km", String(depthKm));
  if (!showSlabs) params.set("show_slabs", "false");
  return `${apiBase}/cross-section?${params}`;
}

export function requestCrossSection(
  apiBase: string,
  planeAngleDeg: number,
  positionIndex: number,
  width: number,
  height: number,
  signal?: AbortSignal,
  fetcher: typeof fetch = fetch,
  showBoundaries = false,
  showFaults = false,
  showPlumes = false,
  depthKm = 350,
  showSlabs = true,
): Promise<CrossSectionResponse> {
  return fetcher(
    crossSectionUrl(apiBase, planeAngleDeg, positionIndex, width, height, showBoundaries, showFaults, showPlumes, depthKm, showSlabs),
    { signal },
  ).then(asJson<CrossSectionResponse>);
}

export type Category = "slab" | "volcano" | "plume" | "boundary" | "fault";
export type Setting = "convergent" | "divergent" | "tail";
export type TraceKind = "convergent" | "divergent" | "transform" | "fault";
export type Point = [number, number];
type Trace = { kind: TraceKind; points: Point[] };

export interface SectionProfile {
  revision: string;
  elapsed_years: number;
  counts: Record<Category, number>;
  category: Category;
  index: number;
  position: Point;
  bearing: number;
  kind: TraceKind | "volcano" | "head" | "tail" | "free";
  id: number;
  lower: number | null;
  pair: Point | null;
  slip: number;
  dip: number | null;
  active: boolean;
  context: string | null;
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

export function requestProfile(base: string, category: Category | "auto", index: number, signal: AbortSignal) {
  const query = new URLSearchParams({ category, index: String(index) });
  return fetch(base + "/cross-section/profile?" + query, { signal }).then(asJson<SectionProfile>);
}

export function setting(data: SectionProfile): Setting | null {
  const kind = data.kind === "volcano" ? data.context : data.kind;
  if (kind === "tail" || kind === "divergent") return kind;
  return kind === "convergent" && (data.kind === "volcano" || data.slabs.some(s => s.front === data.id))
    ? kind : null;
}
