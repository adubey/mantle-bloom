import type { ClimateAvailability } from "./climateAvailability";
import { ApiError, asArrayBuffer, asBlob, asJson, expandColumnarStatsHistory, type ColumnarStatsHistory } from "./apiResponse";
import { requestProfile, type SectionTarget } from "./crossSectionApi";
import { worldBase, type WorldId } from "./worldRoutes";
import type { MapOverlayLayer } from "./mapOverlays";
import type { MapLayerData, MapLayerName, ScalarLayerName } from "./mapLayers";
import type { TessellatedLines } from "./tessellatedLines";

export type { WorldId } from "./worldRoutes";

/** One world's admin-route base (`${API_BASE}/worlds/<id>`), #563. */
const W = (worldId: WorldId, path: string) => `${worldBase(API_BASE, worldId)}${path}`;

/** The map views the logged-out viewer can show, as the owner picks one for
 * every viewer of a world (#755). */
export type SurfaceView = "elevation" | "biome" | "combined";
export type ViewerView = SurfaceView;

/** One row of `GET /worlds`: registry metadata plus state when populated. */
export interface WorldRecord {
  world_id: WorldId;
  name: string;
  is_public: boolean;
  // The one world /view opens on, and the shared /view presentation (#755).
  is_default: boolean;
  viewer_view: ViewerView;
  viewer_rotation: number[] | null;
  created_at: number;
  updated_at: number;
  load_error: string | null;
  run: { running: boolean; step_years: number; stepping: boolean; error: string | null } | null;
  summary: WorldSummary | null;
}

export function fetchWorlds(): Promise<{ worlds: WorldRecord[] }> {
  return fetch(`${API_BASE}/worlds`).then(asJson<{ worlds: WorldRecord[] }>);
}

export function createWorld(name?: string): Promise<WorldRecord> {
  return fetch(`${API_BASE}/worlds`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name ?? null }),
  }).then(asJson<WorldRecord>);
}

export function patchWorld(
  worldId: WorldId,
  patch: { name?: string; is_public?: boolean; is_default?: boolean; viewer_view?: ViewerView; viewer_rotation?: number[] },
): Promise<WorldRecord> {
  return fetch(W(worldId, ""), {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  }).then(asJson<WorldRecord>);
}

// A 404 means another tab got there first, which is the outcome asked for.
export async function deleteWorld(worldId: WorldId): Promise<void> {
  const resp = await fetch(W(worldId, ""), { method: "DELETE" });
  if (resp.status !== 404) await asJson(resp);
}

/** A world's name as the World selector and Manage Worlds dialog list it. */
export function worldLabel(world: WorldRecord): string {
  return `${world.name}${world.summary ? "" : " (empty)"}${world.run?.running ? " ▶" : ""}`;
}

// Overridable at build/dev time via VITE_API_BASE (see bin/restart.sh's --backend-port), so a
// non-default backend port stays wired up correctly instead of silently pointing at :8000.
// With no override, a production build talks to its own origin ("" -> same host/port) -- that's
// the packaged single-process app, where FastAPI serves this bundle itself (see
// backend/app/main.py's mount_frontend). A dev build with no override still points at :8000.
const API_ROOT =
  import.meta.env?.VITE_API_BASE ?? (import.meta.env?.PROD ? "" : "http://localhost:8000");

export const API_BASE = API_ROOT;

export type Projection = "behrmann" | "eckert4" | "globe";

// The kind of view requested from /worlds/{world_id}/render -- the server now bakes this choice
// directly into the returned image (fill color rule, whether boundaries/poles/velocity
// arrows or raw per-plate node dots are drawn), rather than the frontend deciding how to
// draw raw coordinate data it fetched. `crossSection` is served by its own
// /worlds/{world_id}/cross-section/profile endpoint and remains omitted from /worlds/{world_id}/render.
// Temperature, humidity, precipitation, wind and ocean currents are overlays on the
// Elevation/Biome/Combined maps since #1132 (see mapOverlays.ts), not views of their own; the
// server still renders them standalone for the API, but the app no longer asks for them.
export type MapView =
  | "crossSection"
  | "platesDetail"
  | "speckle"
  | "resources"
  | "soilQuality"
  | "geomorph"
  | "elevReason"
  | "overlapAge"
  | "nodeAge"
  | "plateInspector"
  | "riverInspector"
  | "lakeInspector"
  | "platesAndFaults"
  | "craton"
  | "plumes"
  | TessellatedView;

// The tessellated views (#1157, #1160), the only Elevation, Biome and Elevation & Biome
// map modes: the browser draws them from /worlds/{world_id}/globe's mesh (TessellatedMap.tsx),
// so they are never /render views.
export type TessellatedView = "combinedTessellated" | "elevationTessellated" | "biomeTessellated";
export type GlobeField = SurfaceView;

const TESSELLATED_FIELDS: Record<TessellatedView, GlobeField> = {
  combinedTessellated: "combined",
  elevationTessellated: "elevation",
  biomeTessellated: "biome",
};

export function isTessellatedView(view: string): view is TessellatedView {
  return Object.hasOwn(TESSELLATED_FIELDS, view);
}

// The mesh field a tessellated view draws, or null for any other view.
export function tessellatedField(view: string): GlobeField | null {
  return isTessellatedView(view) ? TESSELLATED_FIELDS[view] : null;
}

// Transparent RGBA layers /worlds/{world_id}/render also serves -- not maps of their own: the
// client-drawn "Plates & Faults" view composites render_image.LAYER_VIEWS under its vectors,
// and the base maps composite the map_overlays.OVERLAY_LAYERS over themselves (#1132).
export type OverlayLayer = "cratonLayer" | "waterLayer" | MapOverlayLayer;

export interface WorldEvent {
  elapsed_years: number;
  message: string;
}

export interface WorldSummary {
  world_id: WorldId;
  revision: string;
  seed: number;
  elapsed_years: number;
  num_plates: number;
  // `empty` is only possible for a loaded save with no plates.
  surface: "quad" | "empty";
  events: WorldEvent[];
  // Records the server's replay log wrote (backend replay_log.py, #442); shown with `events`
  // in the ?deb Event Console. Empty unless the server runs with a replay-log directory.
  replay_logs: WorldEvent[];
  // Whether the world has a current climate (GitHub #1295). Absent from a server that predates
  // it: see resolveClimateAvailability.
  climate_availability?: ClimateAvailability;
}

export interface RenderResponse {
  projection: Projection;
  elapsed_years: number;
  // Raw PNG bytes, base64-encoded -- decode via `data:image/png;base64,${image_base64}`.
  // See backend app/render_image.py for how it's drawn.
  image_base64: string;
}

// Plate Inspector data -- unlike RenderResponse, this is raw JSON the client renders itself
// (see PlateInspector.tsx), not a baked PNG. Un-rotated/true-frame throughout: the client
// applies its current view rotation only at draw time (see rotation.ts).
export interface BoundingEllipse {
  center_xyz: [number, number, number];
  diameter_a_km: number; // major
  diameter_b_km: number; // minor
  outline: [number, number, number][];
}

export interface PlateOverlap {
  plate_id: number;
  fraction: number; // share of THIS plate's nodes sitting on top of plate_id
  // elapsed_years at which the earliest still-overlapping node first went over another
  // plate (the `overlap_onset_years` node field). null if the save predates the field or the
  // overlap only appeared this step. Not partner-specific -- see backend _plate_overlaps.
  since_years: number | null;
}

export interface PlateSummary {
  plate_id: number;
  crust_type: "continental" | "oceanic";
  num_points: number;
  // Plate motion + shape health (see _plate_summary). `at_max_rate` true for most plates at
  // once is a long-run pathology; a continental plate with a high `submerged_fraction` is
  // over-stretched. `overlaps`/`collisions` expose stalled territory conflicts.
  speed_cm_per_yr: number;
  at_max_rate: boolean;
  euler_pole: { lat_deg: number; lon_deg: number } | null;
  age_years: number;
  median_elevation_m: number | null;
  submerged_fraction: number;
  overlaps: PlateOverlap[];
  collisions: { plate_id: number; years: number }[];
  outline: [number, number, number][];
  // Every node's own position (not just the outline loop) -- see PlateInspector.tsx, which
  // plots these individually, bright for the selected plate and dim for every other one.
  points: [number, number, number][];
  bounding_ellipse: BoundingEllipse | null;
}

export interface PlatesResponse {
  elapsed_years: number;
  plates: PlateSummary[];
}

// River Inspector data -- same "raw JSON, client renders itself" philosophy as
// PlatesResponse (see RiverInspector.tsx). `river_id` is only meaningful against the most
// recent /worlds/{world_id}/rivers response -- rivers are regrouped fresh on every call, not given a
// persistent identity across steps (see backend app/hydrology.py's group_rivers).
export interface RiverSummary {
  river_id: number;
  num_nodes: number;
  length_m: number; // summed geodesic length of flow edges, in meters
  // Each entry is one flow edge (a node and its downstream flow_target) as a pair of world-
  // space points -- a flat edge list, not an ordered polyline, since a river network can
  // branch (see PlateInspector.tsx's segment-based river rendering for the same shape used
  // server-side in render_image.py's _draw_rivers).
  segments: Segment[];
  mouth_xyz: [number, number, number];
  mouth_type: "ocean" | "lake" | "other";
  flow_rate: number; // physical discharge at the mouth, m^3/s
  // A stylized, unitless comparison value from hydrology.compute_river_speed.
  speed: number;
  num_tributaries: number;
}

// A world-space segment pair -- shared shape for both RiverSummary.segments and
// coastline_segments below.
export type Segment = [[number, number, number], [number, number, number]];

// Fault Line Inspector data -- same "raw JSON, client renders itself" philosophy as
// PlatesResponse/RiversResponse (see FaultInspector.tsx and backend app/faults.py). These
// are *intraplate* faults, distinct from plate boundaries (which the Plate Inspector shows).
// `fault_id` is stable within one world's lifetime (a monotonic counter, see
// World.next_fault_id) -- unlike river_id, it survives a step -- but not across a regenerate.
export type FaultKind = "normal" | "reverse" | "strike_slip";

export interface FaultSummary {
  fault_id: number;
  plate_id: number;
  kind: FaultKind;
  // The fault trace as an ordered list of *true* world-space points (see Segment for the
  // frame convention) -- a gently curved polyline, not an edge list.
  trace: [number, number, number][];
  // false once the fault has locked up and survives only as an inert scar (see faults.py).
  active: boolean;
  // true for a *boundary fault*: a trace laid along a live plate-boundary segment
  // (faults.generate_boundary_faults), regenerated every step -- so it has no meaningful
  // age/lifespan and its fault_id is not stable across steps.
  boundary: boolean;
  slip_rate_m_per_myr: number;
  cumulative_offset_m: number;
  age_myr: number;
  lifespan_myr: number | null;
  dip_deg: number;
  length_km: number;
  // Non-null for a member of a tight sub-parallel fault family (Basin-and-Range-style) --
  // equal to the family's first member's fault_id.
  set_id: number | null;
  // Non-null for a strand of a fault *system* (see FaultSystemSummary) -- a much larger,
  // spatially-extended zone than a `set_id` family.
  system_id: number | null;
  birth_distance_from_boundary_km: number;
  distance_from_boundary_km: number;
}

// A fault system / zone (see backend faults.FaultSystem): one long, gently curving master
// lineament that a family of `FaultSummary` strands (each carrying this `system_id`) is
// scattered along. The master trace itself applies no relief -- it's a scaffold.
export interface FaultSystemSummary {
  system_id: number;
  plate_id: number;
  kind: FaultKind;
  trace: [number, number, number][];
  active: boolean;
  length_km: number;
  age_myr: number;
  lifespan_myr: number;
}

export interface FaultsResponse {
  elapsed_years: number;
  faults: FaultSummary[];
  fault_systems: FaultSystemSummary[];
}

// A recent earthquake (see backend faults.Earthquake) -- a transient located event emitted
// when an active fault ruptures. Aged out of the backend's list after
// faults.EARTHQUAKE_RETAIN_MYR, so this list only ever holds the last few Myr of activity;
// the Fault Lines view draws each as an epicentre marker fading with `age_myr`.
export interface EarthquakeSummary {
  earthquake_id: number;
  fault_id: number;
  plate_id: number;
  kind: FaultKind;
  // Epicentre as a single *true* world-space point (see Segment for the frame convention).
  epicenter: [number, number, number];
  magnitude: number;
  age_myr: number;
  birth_years: number;
  // "ice_unloading" for a rupture set off by ice melting off the crust (issue #275 phase 5).
  trigger: "tectonic" | "ice_unloading";
}

export interface EarthquakesResponse {
  elapsed_years: number;
  earthquakes: EarthquakeSummary[];
}

export type VolcanoProvenance = {
  marker: ("continental_arc" | "hotspot_tail" | "unknown")[];
  vent: ("decompression_melting" | "early_rift" | "magmatic_opening" | "unknown")[];
};

export interface VolcanoSummary {
  provenance?: VolcanoProvenance;
  // A single *true* world-space point (see Segment for the frame convention).
  position: [number, number, number];
  // Still has eruption potential (volcano_active_years_remaining > 0) vs. a dormant cone.
  active: boolean;
}

export interface VolcanoesResponse {
  elapsed_years: number;
  volcanoes: VolcanoSummary[];
}

export interface MapRiverSegments {
  segments: Segment[];
  water_alpha: number[];
  canyon_alpha: number[];
  width_frac: number[];
}

export interface RiversResponse {
  elapsed_years: number;
  rivers: RiverSummary[];
  // The land/lake-vs-ocean boundary (see backend app/coastline.py) -- included here because
  // the River Inspector draws no filled backdrop at all, so without this there's no
  // land/ocean cue in this view whatsoever.
  coastline_segments: Segment[];
  // 2D map-filtered, meandered river segments + styling for the tessellated views (#1159).
  map_rivers?: MapRiverSegments;
}

// A river feeding into a lake/basin (see LakeSummary.inflow_rivers below) -- a small inline
// summary, not a full RiverSummary, since the Lake Inspector only needs to say "a river ends
// here, this big" rather than draw that river's own full path (that's what the River
// Inspector's own map mode is for). Contrast OutflowRiver below, which *does* need a full path.
export interface InflowRiver {
  mouth_xyz: [number, number, number];
  flow_rate: number; // physical discharge at the mouth, m^3/s
  num_nodes: number;
  length_m: number; // summed geodesic length of flow edges
}

// The river actually carrying a lake's current spill outward (see LakeSummary.outflow_river
// below) -- unlike InflowRiver, the Lake Inspector draws this one's whole path (see
// LakeInspector.tsx), so it needs the same real geometry RiverSummary carries, not just a
// one-line summary. Deliberately the same shape as RiverSummary minus `river_id`/`speed`/
// `num_tributaries`, which mean nothing outside the River Inspector's own ranked list.
export interface OutflowRiver {
  segments: Segment[];
  mouth_xyz: [number, number, number];
  mouth_type: "ocean" | "lake" | "other";
  flow_rate: number; // physical discharge at the mouth, m^3/s
  num_nodes: number;
  length_m: number; // summed geodesic length of flow edges
}

// Lake Inspector data -- same "raw JSON, client renders itself" philosophy as PlatesResponse/
// RiversResponse (see LakeInspector.tsx). `lake_id` is only meaningful against the most recent
// /worlds/{world_id}/lakes response -- lakes are regrouped fresh every call, same non-persistent-identity
// contract as `river_id` (see backend app/hydrology.py's group_rivers/lake_components).
// This same shape is also embedded (with `lake_id: null`) in a `LakeAtResponse` for a click
// that lands on a dry, never-flooded basin -- see backend app/main.py's `_lake_basin_summary`.
export interface LakeSummary {
  lake_id: number | null;
  is_lake: boolean;
  member_count: number;
  // Every member node's own position -- what the Lake Inspector plots per node, mirroring
  // PlateSummary.points (bright for the selected basin, dim for every other one).
  member_xyz: [number, number, number][];
  floor_xyz: [number, number, number];
  floor_elevation_m: number;
  // "The lowest point of the edge of the basin" -- the saddle a river out of it would source
  // from. `null` for an unresolved closed/endorheic basin with no known spill (a legitimate
  // state, not missing data -- see backend app/lakes.py's own docstring).
  outlet_xyz: [number, number, number] | null;
  outlet_elevation_m: number | null;
  // `null` unless `is_lake` (a dry basin has no water surface at all).
  water_elevation_m: number | null;
  is_spilling: boolean;
  inflow_rivers: InflowRiver[];
  // `null` whenever there's no live outflow to show: a closed/endorheic basin, a resolved rim
  // that isn't currently spilling, or (a real, narrow gap right after a lake first breaches)
  // a spilling rim whose flow hasn't yet grown into its own river network -- see backend app/
  // main.py's `_lake_basin_summary` docstring.
  outflow_river: OutflowRiver | null;
}

export interface LakesResponse {
  elapsed_years: number;
  lakes: LakeSummary[];
  coastline_segments: Segment[];
}

// The Lake Inspector's click hit-test result -- see backend app/main.py's `lake_at` for what
// each `kind` means. `basin` is `null` for "ocean"/"no_basin", set otherwise.
export interface LakeAtResponse {
  kind: "lake" | "basin" | "no_basin" | "ocean";
  basin: LakeSummary | null;
}

// Stats panel data (see backend app/stats.py) -- /worlds/{world_id}/stats is a stateless snapshot of the
// *current* world; the actual recorded time series lives on the backend now too (see
// World.stats_history / GET /worlds/{world_id}/stats_history below), persisted in every saved .mbworld,
// so App.tsx's statsHistory just mirrors that rather than accumulating its own copy client-
// side. Land/ocean
// temperature/elevation/depth fields are `null` when their domain has no grid cells at all
// (e.g. an all-ocean world has no land cells, so elevation_*/land_*/air_* are all null; a
// world with no ocean at all would similarly null out ocean_depth_*/ocean_temperature_*) --
// StatsModal must handle that, not assume every field is always present.
export interface WorldStats {
  hc_at_max_fraction?: number | null;
  hc_min_m?: number | null;
  hc_max_m?: number | null;
  hc_mean_m?: number | null;
  hc_std_m?: number | null;
  hm_at_max_fraction?: number | null;
  hm_min_m?: number | null;
  hm_max_m?: number | null;
  hm_mean_m?: number | null;
  hm_std_m?: number | null;
  elapsed_years: number;
  // Single running totals, not a spatial snapshot distribution like every field below --
  // the Simulation tab is what turns a run of these into a min/max/mean/std-dev over time.
  plate_count: number;
  // Per-plate angular speed as surface speed at the planet's radius, in cm/yr. Missing on
  // history records captured before this field was added.
  plate_speed_min_cm_per_yr?: number | null;
  plate_speed_max_cm_per_yr?: number | null;
  plate_speed_mean_cm_per_yr?: number | null;
  plate_speed_std_cm_per_yr?: number | null;
  elevation_point_count: number;
  // Read straight off world.plates (see backend app/stats.py's own docstring) rather than
  // the climate grid every field below uses -- a mass/volume-conservation check independent
  // of land_fraction: land area can swing a lot from tectonics moving existing crust above/
  // below sea level while total_continental_crust_volume_km3 (continental crust only --
  // oceanic crust is routinely created/destroyed by spreading/subduction by design) barely
  // moves, unless something is actually failing to conserve mass across a topology change.
  sea_level_m: number;
  total_land_area_km2: number;
  total_continental_crust_volume_km3: number;
  // Cratons (backend app/cratons.py). Absent on records captured before cratons existed.
  craton_area_km2?: number;
  craton_continental_fraction?: number;
  craton_volume_km3?: number;
  // Welded and rifted crust that never forms craton (RFC 0009). Absent before belt marks.
  belt_area_km2?: number;
  // Cumulative cratonic volume destroyed, every mechanism together; craton_ledger_km3 has
  // the per-mechanism split.
  craton_destroyed_km3?: number;
  craton_ledger_km3?: Record<string, number>;
  craton_rift_cuts?: Record<string, number>;
  // Persisted volume ledgers (backend app/continental_ledger.py, app/hydroclimate/mobile_cover.py,
  // app/orogeny.py, app/crust_transfer.py). Volumes are in m^3 unless noted.
  continental_material_ledger?: Record<string, number>;
  mobile_cover_ledger?: Record<string, number>;
  orogenic_relief_budget?: Record<string, number>;
  suture_crust_transfer?: Record<string, number>;
  crust_state_area_m2?: Record<string, number>;
  // Mantle plumes (backend app/plumes.py, RFC 0007). Absent before plumes existed.
  plume_active_heads?: number;
  plume_active_tails?: number;
  // Cumulative head arrivals (LIP events). Absent before the counter existed.
  plume_lip_events?: number;
  plume_heat_area_km2?: number;
  plume_plateau_area_km2?: number;
  // Buoyant-crust ledger by source (backend app/terranes.py): arc/plume_head/plume_tail,
  // each with the balance accounts. Absent before the ledger existed.
  buoyant_crust_ledger_km3?: Record<string, Record<string, number>>;
  // The climate-grid metrics below (land/ocean fraction, elevation, temperature, precipitation,
  // biomes) are null, or `{}` for the biome maps, on a row recorded while climate was off: the
  // cached grid then describes an earlier plate geometry, so it isn't reported (GitHub #1295).
  land_fraction: number | null;
  ocean_fraction: number | null;
  // Raw `elevation > sea_level_m` node fraction -- unlike land_fraction/ocean_fraction above,
  // not connectivity-aware and not cos(lat)-weighted, but always reflects the current world
  // rather than a possibly-frozen hydrology cache (see land_fraction_stale below and backend
  // app/stats.py's module docstring). Absent on WorldStats records captured before this field
  // was added -- treat missing as unknown, not 0. GitHub issue #121.
  land_fraction_node?: number | null;
  // True when land_fraction/ocean_fraction were resampled from a hydrology cache that wasn't
  // rebuilt this step while climate is on -- i.e. they may not match the world's current
  // coastline. Always false when climate is off: land_fraction is then null (see above), not
  // a stale number. Absent on older records -- treat missing as false (unknown). GitHub #121.
  land_fraction_stale?: boolean;
  // Fraction of land cells within 5% of the current maximum height above sea level.
  // Missing in older saved histories; null when there are no land cells.
  land_near_max_elevation_fraction?: number | null;
  // Land only (height above the current sea level) -- see stats.py's module docstring.
  elevation_min_m: number | null;
  elevation_max_m: number | null;
  elevation_mean_m: number | null;
  elevation_std_m: number | null;
  // Ocean only, positive meters below the current sea level.
  ocean_depth_min_m: number | null;
  ocean_depth_max_m: number | null;
  ocean_depth_mean_m: number | null;
  ocean_depth_std_m: number | null;
  land_temperature_min_c: number | null;
  land_temperature_max_c: number | null;
  land_temperature_mean_c: number | null;
  land_temperature_std_c: number | null;
  air_temperature_min_c: number | null;
  air_temperature_max_c: number | null;
  air_temperature_mean_c: number | null;
  air_temperature_std_c: number | null;
  ocean_temperature_min_c: number | null;
  ocean_temperature_max_c: number | null;
  ocean_temperature_mean_c: number | null;
  ocean_temperature_std_c: number | null;
  precipitation_min_mm: number | null;
  precipitation_max_mm: number | null;
  precipitation_mean_mm: number | null;
  precipitation_std_mm: number | null;
  // Percent of *land* cells (0 to 1 each) in each Köppen land class (see backend
  // app/biomes.py) -- the pelagic ocean classes are never keys here (always 0% of land, by
  // construction) and the dict is `{}` entirely when there are no land cells at all.
  biome_land_fraction: Record<string, number>;
  // The exact mirror for the pelagic (ocean) provinces: fraction of *ocean* cells in each,
  // Köppen land classes never keyed, `{}` when there are no ocean cells. (Absent on
  // WorldStats records captured before this field was added -- treat missing as `{}`.)
  biome_ocean_fraction?: Record<string, number>;
}

class StreamInterrupted extends Error {}

// Shared by readProgressStream and animateWorld below -- both consume a newline-delimited
// JSON stream the same way: read a chunk, decode it, split on "\n", hand each complete line
// to `onLine`, and keep the last (possibly partial) line buffered for the next chunk.
// `onChunk`, if given, fires once per chunk read (animateWorld's own idle-timeout watchdog
// rearms off this). Always releases the reader's lock on the way out, whether the stream
// finished normally, `onLine` threw (both callers throw on a `{type: "error"}` line), or a
// network error occurred -- otherwise a reused `resp.body` (neither caller does this today,
// but nothing prevents a future one) would find itself permanently locked.
async function readNdjsonLines(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  onLine: (line: string) => void,
  onChunk?: (byteLength: number) => void,
): Promise<void> {
  const decoder = new TextDecoder();
  let buffered = "";
  try {
    for (;;) {
      const { value, done: streamDone } = await reader.read().catch((cause: unknown) => {
        throw new StreamInterrupted(String(cause), { cause });
      });
      if (streamDone) break;
      onChunk?.(value?.byteLength ?? 0);
      buffered += decoder.decode(value, { stream: true });
      const lines = buffered.split("\n");
      buffered = lines.pop() ?? "";
      for (const line of lines) {
        if (line.trim()) onLine(line);
      }
    }
    if (buffered.trim()) {
      // A disconnect can leave half a JSON line (especially a large final MP4).
      try {
        onLine(buffered);
      } catch (error) {
        if (error instanceof SyntaxError) throw new StreamInterrupted("truncated stream message", { cause: error });
        throw error;
      }
    }
  } finally {
    reader.releaseLock();
  }
}

// The `{type: ...}` protocol on top of readNdjsonLines that both streaming endpoints share:
// every `progress` message goes to `onProgress`, every `heartbeat` message goes to
// `onHeartbeat` (when given -- the animate reader ignores them, their bytes alone
// resetting its idle watchdog), an `error` message throws its `detail`, and
// the `done` message is returned (null if the stream ended without one).
async function readStreamMessages(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  onProgress: (msg: Record<string, unknown>) => void,
  onChunk?: (byteLength: number) => void,
  onHeartbeat?: (msg: Record<string, unknown>) => void,
  onFrameReady?: (frame: number) => void,
): Promise<Record<string, unknown> | null> {
  let done: Record<string, unknown> | null = null;
  await readNdjsonLines(
    reader,
    (line) => {
      const msg = JSON.parse(line) as Record<string, unknown>;
      if (msg.type === "progress" || msg.type === "preview") {
        onProgress(msg);
      } else if (msg.type === "heartbeat") {
        onHeartbeat?.(msg);
      } else if (msg.type === "frame_ready") {
        onFrameReady?.(Number(msg.frame));
      } else if (msg.type === "error") {
        throw new Error(String(msg.detail));
      } else if (msg.type === "done") {
        done = msg;
      }
    },
    onChunk,
  );
  return done;
}

// The WorldSummary fields of a stream's `done` message.
export function worldSummaryFrom(msg: Record<string, unknown>): WorldSummary {
  return {
    world_id: msg.world_id as string,
    revision: msg.revision as string,
    seed: msg.seed as number,
    elapsed_years: msg.elapsed_years as number,
    num_plates: msg.num_plates as number,
    surface: msg.surface as WorldSummary["surface"],
    events: msg.events as WorldEvent[],
    replay_logs: (msg.replay_logs as WorldEvent[] | undefined) ?? [],
    ...(msg.climate_availability !== undefined ? { climate_availability: msg.climate_availability as WorldSummary["climate_availability"] } : {}),
  };
}

// One backend run-progress checkpoint: the fraction (0 to 1) plus the backend's
// human-readable phase label for it (#629), e.g. "Creating cratons". Older servers
// send no label, so it stays optional.
export interface RunProgress {
  fraction: number;
  phase?: string;
  // "<bar>/<group>" of the phase (#801), e.g. "Stepping/Moving plates"; absent from older
  // servers and from progress lines that predate the span-driven labels.
  group?: string;
}

// Used by generateWorld below, which streams newline-delimited JSON progress the
// same shape /worlds/{world_id}/animate does (see AnimateProgress/animateWorld's own comment for that
// established contract): a `{type: "progress", fraction, phase}` line per phase/plate
// checkpoint (surfaced via `onProgress`), then a final `{type: "done", ...WorldSummary
// fields}`, or a `{type: "error", detail}` line if generation/stepping raises partway
// through (the HTTP status is already 200 by then, same as animate -- see backend
// app/main.py's own comment on that). No idle-timeout watchdog the way animateWorld's own
// reader has: a generate/step run is bounded to one server-side request's worth of work
// (not up to 480 animation frames back-to-back), so a plain fetch (no AbortController) is
// enough here. `heartbeat` ticks (see backend app/world.py's own comment on those) carry
// a fraction like any progress line and move the bar the same way, keeping the current phase.
async function readProgressStream(resp: Response, onProgress?: (progress: RunProgress) => void): Promise<WorldSummary> {
  if (!resp.ok || !resp.body) {
    const detail = await resp.text();
    throw new Error(`${resp.status} ${resp.statusText}: ${detail}`);
  }

  const progressOf = (msg: Record<string, unknown>): void => {
    if (typeof msg.fraction !== "number") return;
    onProgress?.({ fraction: msg.fraction, phase: msg.phase as string | undefined, group: msg.group as string | undefined });
  };
  const done = await readStreamMessages(resp.body.getReader(), progressOf, undefined, progressOf);
  if (!done) throw new Error("stream ended without a result");
  return worldSummaryFrom(done);
}

// `numPlates`: the "Number of plates" slider (see backend app/plates.py's MIN_AUTO_PLATES/
// MAX_AUTO_PLATES) -- `null`/omitted means "Auto," the world's original behavior of tiling
// itself into a plausible plate count drawn from the seed alone (see plates.generate_plates).
// voronoiPoints is the Advanced-settings "Voronoi points" slider -- the total number of
// Voronoi seed points scattered before the tiling merges cells down to numPlates plates (the
// server turns it into a per-plate extra-site count once the final plate count is known, see
// lithosphere_plate.generate_plates). More points -> lumpier, less convex plate outlines.
// continentalFraction/landFraction are the dialog's two sliders (0 to 1): the fraction of
// plates made continental, and the fraction of the whole sphere that starts above sea level
// (independent of the first -- see plates.py's _land_noise_threshold for how the two
// combine). axialTiltDeg is the dialog's fourth slider (degrees) -- doesn't affect plate
// generation, only climate.py's insolation at render time (see world.py's
// World.axial_tilt_deg). nodeDensity is the dialog's "point density" choice (0.5, 1, 2, or 4,
// see plates.NODE_DENSITY_CHOICES) -- how many terrain nodes each plate starts with, and
// stays scaled to for the rest of that world's life (see world.py's World.node_density).
// initialSoilMaturity is the dialog's fifth slider (0 to 1) -- how much soil the world starts
// with (0 = fully barren, matching every other persistent field's own zero-start default; see
// backend app/geology.py's seed_initial_soil), a one-time generation-time seed, not stored on
// World the way nodeDensity is (see world.generate_world's own docstring for why).
// climateDensity is the dialog's "climate & biome resolution" choice (0.5, 1, 2, or 4, see
// backend app/climate.py's CLIMATE_DENSITY_CHOICES) -- how finely climate.py's own grid (and the
// Biome/Combined/Resources/Soil-Quality views' own render grid, scaled the same way) resolves
// temperature/wind/humidity/precipitation; stored on World for the rest of that world's life,
// same reasoning nodeDensity's own storage gives (see world.py's World.climate_density).
// oceanNside is the dialog's "ocean solver resolution" choice (16 or 32, see backend
// app/hydroclimate/ocean.py's CLIMATE_OCEAN_NSIDE_CHOICES) -- stored on World for the rest of
// that world's life (see world.py's World.ocean_nside).
// sketchImageBase64 is a "Premade worlds" outline sketch (a PNG, base64-encoded without the
// `data:image/png;base64,` prefix -- see backend app/worldsketch.py for the ink convention)
// -- when non-null, land/sea (and mountains/rivers) come from that image instead of noise, and
// plate boundaries are fit to it (landFraction is then ignored server-side). `null` is the
// "Random" tab, unaffected. paintImageBase64 is the "Human-made" tab's painted map instead
// (#1161, backend app/painted_world.py).
// premadeWorldId is the "Premade worlds" tab's `"earth"`/`"pangaea"` pick (see
// premadeWorlds.ts's `backendId`) -- additionally swaps plate sites/mantle convection for
// real geometry/motion instead of the sketch alone (see world.generate_world's own
// `premade_world_id` param). `null` (every other tab, "Dragons & Zombie World" included) is
// unaffected.
// `onProgress`, if given, is called with each of the backend's
// generate_world_progress phase checkpoints (fraction plus phase label -- see backend
// app/main.py's /worlds/{world_id}/generate for the NDJSON contract this reads, same
// shape as animateWorld's own).
export interface GenerateWorldOptions extends Partial<PlanetValues> {
  seed: number;
  // The Generate World dialog's name field (null keeps the record's name: the
  // automatic exoplanet pick for a fresh world) and Public checkbox.
  name?: string | null;
  isPublic?: boolean | null;
  // The UI's march default (App DEFAULT_SIMULATE_GLACIER_MARCH); null keeps the model default.
  simulateGlacierMarch?: boolean | null;
  // Random-tab terrain layout; omitted follows the backend default. Sketches/premades ignore it.
  cratonsFirst?: boolean;
  // With cratonsFirst, relief from a synthetic tectonic history (#218); omitted follows the backend default.
  syntheticRelief?: boolean;
  // Reorient Random worlds to keep initial land outside 10° polar caps.
  keepLandOffPoles?: boolean;
  continentalFraction: number;
  landFraction: number;
  axialTiltDeg: number;

  nodeDensity: number;
  initialSoilMaturity: number;
  climateDensity: number;
  oceanNside: number;
  numPlates: number | null;
  voronoiPoints: number;
  sketchImageBase64?: string | null;
  premadeWorldId?: string | null;
  // The Human-made tab's painted map (#1161), base64 PNG; land is exactly what's painted.
  paintImageBase64?: string | null;
  // With a painted map: seed the continents' deep interiors as starting cratons.
  paintCratons?: boolean;
  // With a painted map: its drawn plates (a label-map PNG, bare base64, and each plate's
  // settings in the backend's PaintPlate shape); null lets generation lay them out.
  paintPlates?: { labelsBase64: string; settings: PaintPlateSettings[] } | null;
  onProgress?: (progress: RunProgress) => void;
}

export function generateWorld(worldId: WorldId, options: GenerateWorldOptions): Promise<WorldSummary> {
  const {
    seed, cratonsFirst, syntheticRelief, keepLandOffPoles = false, continentalFraction, landFraction, axialTiltDeg, nodeDensity,
    initialSoilMaturity, climateDensity, oceanNside, numPlates, voronoiPoints,
    sketchImageBase64 = null, premadeWorldId = null, name = null, isPublic = null,
    simulateGlacierMarch = null, paintImageBase64 = null, paintCratons = true, paintPlates = null, onProgress,
    planetRadiusKm, surfaceGravityMS2, atmospherePressureBar, greenhouseOpticalDepth,
    atmosphereMode, co2Ppm, backgroundPressureBar,
    groundAlbedoShort, groundAlbedoLong, vegetationAlbedoShort, vegetationAlbedoLong,
    oceanAlbedoShort, oceanAlbedoLong, snowAlbedoShort, snowAlbedoLong,
    iceAlbedoShort, iceAlbedoLong,
    waterInventoryMultiplier, solarMultiplier, starTemperatureK, obliquityWobbleDeg,
    obliquityWobblePeriodYears, moonCount, moonSizeEarthMoons, moonDistanceKm, moonWobbleCoupling, dayLengthHours,
    yearLengthEarthYears, eccentricity, perihelionLongitudeDeg,
  } = options;
  return fetch(`${worldBase(API_BASE, worldId)}/generate`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      seed,
      cratons_first: cratonsFirst,
      synthetic_relief: syntheticRelief,
      keep_land_off_poles: keepLandOffPoles,
      num_plates: numPlates,
      voronoi_points: voronoiPoints,
      continental_fraction: continentalFraction,
      land_fraction: landFraction,
      axial_tilt_deg: axialTiltDeg,
      planet_radius_km: planetRadiusKm,
      surface_gravity_m_s2: surfaceGravityMS2,
      atmosphere_mode: atmosphereMode,
      // The dialog retains both sets of sliders, but generation accepts only the active pair (#1376).
      ...(atmosphereMode === "composition"
        ? { co2_ppm: co2Ppm, background_pressure_bar: backgroundPressureBar }
        : { atmosphere_pressure_bar: atmospherePressureBar, greenhouse_optical_depth: greenhouseOpticalDepth }),
      ground_albedo_short: groundAlbedoShort,
      ground_albedo_long: groundAlbedoLong,
      vegetation_albedo_short: vegetationAlbedoShort,
      vegetation_albedo_long: vegetationAlbedoLong,
      ocean_albedo_short: oceanAlbedoShort,
      ocean_albedo_long: oceanAlbedoLong,
      snow_albedo_short: snowAlbedoShort,
      snow_albedo_long: snowAlbedoLong,
      ice_albedo_short: iceAlbedoShort,
      ice_albedo_long: iceAlbedoLong,
      water_inventory_multiplier: waterInventoryMultiplier,
      solar_multiplier: solarMultiplier,
      star_temperature_k: starTemperatureK,
      obliquity_wobble_deg: obliquityWobbleDeg,
      obliquity_wobble_period_years: obliquityWobblePeriodYears,
      moon_count: moonCount,
      moon_size_earth_moons: moonSizeEarthMoons,
      moon_distance_km: moonDistanceKm,
      moon_wobble_coupling: moonWobbleCoupling,
      day_length_hours: dayLengthHours,
      year_length_earth_years: yearLengthEarthYears,
      eccentricity,
      perihelion_longitude_deg: perihelionLongitudeDeg,
      node_density: nodeDensity,
      initial_soil_maturity: initialSoilMaturity,
      climate_density: climateDensity,
      ocean_nside: oceanNside,
      sketch: sketchImageBase64 ? { image_base64: sketchImageBase64 } : null,
      paint: paintImageBase64
        ? {
            image_base64: paintImageBase64,
            cratons: paintCratons,
            plates: paintPlates ? { image_base64: paintPlates.labelsBase64, plates: paintPlates.settings } : null,
          }
        : null,
      premade_world_id: premadeWorldId,
      name,
      is_public: isPublic,
      simulate_glacier_march: simulateGlacierMarch,
    }),
  }).then((resp) => readProgressStream(resp, onProgress));
}

// A drawn plate's settings as backend main.py's PaintPlate reads them (#1161).
export interface PaintPlateSettings {
  crust: "auto" | "continental" | "oceanic";
  motion: { lat_deg: number; lon_deg: number; east_cm_per_yr: number; north_cm_per_yr: number } | null;
}

// The plate boundaries generation would lay over a painted map (backend POST
// /worlds/paint/plates, painted_world.suggest_plate_boundaries), as white lines on
// transparent for the painter's Plates step. Takes and returns bare base64.
export async function suggestPaintPlates(imageBase64: string, seed: number, numPlates: number | null, nodeDensity: number): Promise<string> {
  const resp = await fetch(`${API_BASE}/worlds/paint/plates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image_base64: imageBase64, seed, num_plates: numPlates, node_density: nodeDensity }),
  });
  return (await asJson<{ image_base64: string }>(resp)).image_base64;
}

// An image from another program converted to a painted map (backend POST
// /worlds/paint/import, painted_world.import_image): a blue sea, a colored map on white, or
// a dark coastline on white. Takes and returns bare base64 (no data-URL prefix).
export async function importPaintImage(imageBase64: string): Promise<string> {
  const resp = await fetch(`${API_BASE}/worlds/paint/import`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ image_base64: imageBase64 }),
  });
  return (await asJson<{ image_base64: string }>(resp)).image_base64;
}

export interface DebugScenario {
  name: string;
  label: string;
}

// The "Debugging Worlds" Generate World tab's scenario picker options -- see backend
// debug_worlds.py's DEBUG_SCENARIOS / DEBUG_SCENARIO_LABELS.
// An unused exoplanet-style name for the Generate World dialog to offer up front
// (#597): advisory only, duplicate display names are allowed.
export function fetchSuggestedName(): Promise<{ name: string }> {
  return fetch(`${API_BASE}/worlds/suggest-name`).then(asJson<{ name: string }>);
}

export function fetchDebugScenarios(): Promise<{ scenarios: DebugScenario[] }> {
  return fetch(`${API_BASE}/debug/scenarios`).then(asJson<{ scenarios: DebugScenario[] }>);
}

// Generates one of the tiny, hand-scripted plate configurations above -- see
// backend debug_worlds.py. Unlike generateWorld, there's no plate count/land fraction/etc to
// choose: each scenario name is its own complete, fixed configuration.
export function generateDebugWorld(
  worldId: WorldId,
  scenario: string,
  seed: number,
  options?: { name?: string | null; isPublic?: boolean | null; simulateGlacierMarch?: boolean | null },
): Promise<WorldSummary> {
  return fetch(`${worldBase(API_BASE, worldId)}/generate_debug`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ scenario, seed, name: options?.name ?? null, is_public: options?.isPublic ?? null, simulate_glacier_march: options?.simulateGlacierMarch ?? null }),
  }).then(asJson<WorldSummary>);
}

// The geomorphic-budget tuning knobs (backend world.TUNING_MULTIPLIER_FIELDS) -- all
// dimensionless multipliers, 1.0 == the model's untuned behaviour. Kept as one list so the
// request body, the response type and the Controls UI all stay in sync from a single source.
export const TUNING_MULTIPLIER_KEYS = [
  "rain_erosion_multiplier",
  "river_erosion_multiplier",
  "wind_erosion_multiplier",
  "ocean_erosion_multiplier",
  "coastal_leveling_multiplier",
  "glacier_erosion_multiplier",
  "seismic_erosion_multiplier",
  "river_deposition_multiplier",
  "ocean_deposition_multiplier",
  "collision_uplift_multiplier",
  "collision_uplift_reach_multiplier",
  "contact_drag_multiplier",
  "craton_drag_multiplier",
  "mantle_flow_multiplier",
  "volcanism_multiplier",
  "fault_relief_multiplier",
  "craton_formation_multiplier",
  "craton_decratonization_multiplier",
] as const;
export type TuningKey = (typeof TUNING_MULTIPLIER_KEYS)[number];
export type TuningMultipliers = Record<TuningKey, number>;

// Live-adjusts sea level, solar heat, the plate-movement/climate-biomes step toggles,
// and the geomorphic-budget tuning multipliers on the current world (the
// "Controls" window -- see backend app/world.py's World.sea_level_m/World.solar_multiplier/
// World.simulate_plate_movement/World.simulate_climate_biomes, its
// tuning-knob field group, and main.py's /worlds/{world_id}/controls) -- any argument may be omitted to
// leave that value untouched. Forces an immediate server-side climate recompute, so the
// caller should re-fetch /worlds/{world_id}/render and /worlds/{world_id}/stats right after this resolves to see the
// effect.
export type SplitMethod = "great_circle" | "rift_lines";
export type StopMode = "exhaust" | "resolve" | "max";

export type AtmosphereMode = "manual" | "composition";
export type PlanetLiveKey = keyof typeof PLANET_LIVE_WIRE;
export type PlanetLiveControls = Partial<Record<PlanetLiveKey, number | AtmosphereMode>>;

export type PlanetValues = {
  planetRadiusKm: number;
  surfaceGravityMS2: number;
  atmospherePressureBar: number;
  greenhouseOpticalDepth: number;
  atmosphereMode: AtmosphereMode;
  co2Ppm: number;
  backgroundPressureBar: number;
  groundAlbedoShort: number;
  groundAlbedoLong: number;
  vegetationAlbedoShort: number;
  vegetationAlbedoLong: number;
  oceanAlbedoShort: number;
  oceanAlbedoLong: number;
  snowAlbedoShort: number;
  snowAlbedoLong: number;
  iceAlbedoShort: number;
  iceAlbedoLong: number;
  waterInventoryMultiplier: number;
  solarMultiplier: number;
  starTemperatureK: number;
  obliquityWobbleDeg: number;
  obliquityWobblePeriodYears: number;
  moonCount: number;
  moonSizeEarthMoons: number;
  moonDistanceKm: number;
  moonWobbleCoupling: number;
  dayLengthHours: number;
  yearLengthEarthYears: number;
  eccentricity: number;
  perihelionLongitudeDeg: number;
};

export type PlanetDiagnostics = {
  planet_mass_earth: number;
  bulk_density_earth: number;
  spectral_gain: number;
  ice_contrast: number;
  star_rgb: [number, number, number];
  tidal_index: number;
  tidal_range_m: number;
  effective_obliquity_wobble_deg: number;
  effective_obliquity_wobble_period_years: number;
  tidal_erosion_factor: number;
  radiative_factor: number;
  pressure_factor: number;
  year_factor_land: number;
  year_factor_ocean: number;
  effective_axial_tilt_deg: number;
  boiling_point_c: number;
  year_length_days: number;
  orbit_mean_flux_factor: number;
  perihelion_flux_ratio: number;
  aphelion_flux_ratio: number;
  earth_ocean_volume_m3: number;
  ocean_water_volume_m3: number;
  liquid_ocean_water_volume_m3: number;
  trapped_water_volume_m3: number;
  reference_water_volume_m3: number | null;
  earth_ocean_equivalent: number;
  validity_warnings: string[];
};

const PLANET_LIVE_WIRE = {
  planetRadiusKm: "planet_radius_km",
  surfaceGravityMS2: "surface_gravity_m_s2",
  atmospherePressureBar: "atmosphere_pressure_bar",
  greenhouseOpticalDepth: "greenhouse_optical_depth",
  atmosphereMode: "atmosphere_mode",
  co2Ppm: "co2_ppm",
  backgroundPressureBar: "background_pressure_bar",
  groundAlbedoShort: "ground_albedo_short",
  groundAlbedoLong: "ground_albedo_long",
  vegetationAlbedoShort: "vegetation_albedo_short",
  vegetationAlbedoLong: "vegetation_albedo_long",
  oceanAlbedoShort: "ocean_albedo_short",
  oceanAlbedoLong: "ocean_albedo_long",
  snowAlbedoShort: "snow_albedo_short",
  snowAlbedoLong: "snow_albedo_long",
  iceAlbedoShort: "ice_albedo_short",
  iceAlbedoLong: "ice_albedo_long",
  waterInventoryMultiplier: "water_inventory_multiplier",
  starTemperatureK: "star_temperature_k",
  obliquityWobbleDeg: "obliquity_wobble_deg",
  obliquityWobblePeriodYears: "obliquity_wobble_period_years",
  moonCount: "moon_count",
  moonSizeEarthMoons: "moon_size_earth_moons",
  moonDistanceKm: "moon_distance_km",
  moonWobbleCoupling: "moon_wobble_coupling",
  dayLengthHours: "day_length_hours",
  yearLengthEarthYears: "year_length_earth_years",
  eccentricity: "eccentricity",
  perihelionLongitudeDeg: "perihelion_longitude_deg",
} as const satisfies Record<Exclude<keyof PlanetValues, "solarMultiplier">, keyof ControlsState>;

export const LIVE_PLANET_KEYS = Object.keys(PLANET_LIVE_WIRE) as PlanetLiveKey[];

export type ControlsState = {
  sea_level_m: number;
  solar_multiplier: number;
  ice_age_period_years: number;
  simulate_plate_movement: boolean;
  simulate_climate_biomes: boolean;
  simulate_glacier_march: boolean;
  lake_step_years: number;
  lake_stop_mode: StopMode;
  // Share of rain runoff that travels underground past lakes and closed basins (#1285).
  groundwater_share: number;
  // API-only for now: no UI sends these two (updateControls forwards groundwaterShare only).
  groundwater_reach_km: number | null;
  lake_sediment_capture: boolean;
  lake_max_substeps: number;
  glacier_step_years: number;
  glacier_stop_mode: StopMode;
  glacier_max_substeps: number;
  wind_model: string; // Legacy response field.
  fault_deformation_mode: string;
  split_method: SplitMethod;
  // RFC 0021's force forms (backend World.ridge_push_form / slab_drag_form / age_force_column, #971).
  ridge_push_form: string;
  slab_drag_form: string;
  age_force_column: boolean;
  // Gate for the debug-only diagnostics (see backend World.debug_diagnostics) -- on by
  // default for a Debugging Worlds tab world, off/toggleable here for any other loaded save.
  debug_diagnostics: boolean;
  // RFC 0025 planet controls and derived diagnostics (snake_case from the backend).
  planet_radius_km: number;
  surface_gravity_m_s2: number;
  atmosphere_pressure_bar: number;
  greenhouse_optical_depth: number;
  atmosphere_mode?: AtmosphereMode;
  co2_ppm?: number;
  background_pressure_bar?: number;
  ground_albedo_short?: number;
  ground_albedo_long?: number;
  vegetation_albedo_short?: number;
  vegetation_albedo_long?: number;
  ocean_albedo_short?: number;
  ocean_albedo_long?: number;
  snow_albedo_short?: number;
  snow_albedo_long?: number;
  ice_albedo_short?: number;
  ice_albedo_long?: number;
  water_inventory_multiplier: number;
  reference_water_volume_m3: number | null;
  star_temperature_k: number;
  obliquity_wobble_deg: number;
  obliquity_wobble_period_years: number;
  moon_count: number;
  moon_size_earth_moons: number;
  moon_distance_km: number;
  moon_wobble_coupling: number;
  day_length_hours: number;
  year_length_earth_years: number;
  eccentricity: number;
  perihelion_longitude_deg: number;
  axial_tilt_deg: number;
  last_step_years: number;
  // True when the update was queued on the server because an animation is in progress (#1033).
  pending?: boolean;
  // Last queued-control rejection surfaced by the server, if any.
  controls_error?: string | null;
} & TuningMultipliers & PlanetDiagnostics;

export function planetValuesFromControls(controls: ControlsState): PlanetValues {
  const live = Object.fromEntries(
    LIVE_PLANET_KEYS.map((key) => [key, controls[PLANET_LIVE_WIRE[key]]]),
  ) as Record<PlanetLiveKey, number | AtmosphereMode>;
  return {
    ...live,
    planetRadiusKm: controls.planet_radius_km,
    surfaceGravityMS2: controls.surface_gravity_m_s2,
    solarMultiplier: controls.solar_multiplier,
  } as PlanetValues;
}

export function fetchControls(worldId: WorldId): Promise<ControlsState> {
  return fetch(`${worldBase(API_BASE, worldId)}/controls`).then(asJson<ControlsState>);
}

export function updateControls(worldId: WorldId, controls: {
  seaLevelM?: number;
  solarMultiplier?: number;
  iceAgePeriodYears?: number;
  simulatePlateMovement?: boolean;
  simulateClimateBiomes?: boolean;
  simulateGlacierMarch?: boolean;
  lakeStepYears?: number;
  lakeStopMode?: StopMode;
  groundwaterShare?: number;
  lakeMaxSubsteps?: number;
  glacierStepYears?: number;
  glacierStopMode?: StopMode;
  glacierMaxSubsteps?: number;
  faultDeformationMode?: string;
  splitMethod?: SplitMethod;
  ridgePushForm?: string;
  slabDragForm?: string;
  ageForceColumn?: boolean;
  debugDiagnostics?: boolean;
  planet?: PlanetLiveControls;
  tuning?: Partial<TuningMultipliers>;
}): Promise<ControlsState> {
  return fetch(`${worldBase(API_BASE, worldId)}/controls`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      sea_level_m: controls.seaLevelM,
      solar_multiplier: controls.solarMultiplier,
      ice_age_period_years: controls.iceAgePeriodYears,
      simulate_plate_movement: controls.simulatePlateMovement,
      simulate_climate_biomes: controls.simulateClimateBiomes,
      simulate_glacier_march: controls.simulateGlacierMarch,
      lake_step_years: controls.lakeStepYears,
      lake_stop_mode: controls.lakeStopMode,
      groundwater_share: controls.groundwaterShare,
      lake_max_substeps: controls.lakeMaxSubsteps,
      glacier_step_years: controls.glacierStepYears,
      glacier_stop_mode: controls.glacierStopMode,
      glacier_max_substeps: controls.glacierMaxSubsteps,
      fault_deformation_mode: controls.faultDeformationMode,
      split_method: controls.splitMethod,
      ridge_push_form: controls.ridgePushForm,
      slab_drag_form: controls.slabDragForm,
      age_force_column: controls.ageForceColumn,
      debug_diagnostics: controls.debugDiagnostics,
      ...Object.fromEntries(
        Object.entries(controls.planet ?? {}).map(([key, value]) => [
          PLANET_LIVE_WIRE[key as PlanetLiveKey],
          value,
        ]),
      ),
      ...controls.tuning,
    }),
  }).then(asJson<ControlsState>);
}

// Active or finished-uncollected server-side animation job (#1033).
export interface AnimationJobStatus {
  job_id: string;
  active: boolean;
  stopping: boolean;
  frame: number;
  total: number;
  unbounded: boolean;
  elapsed_years: number;
  seconds_per_step?: number | null;
  has_result: boolean;
  stopped_early: boolean;
  error: string | null;
  projection: Projection;
  view: MapView;
  // "client_rendered" for a tessellated view, whose frames this tab draws (#1166);
  // `client_render` then says how, so a reloaded tab can carry on.
  mode?: "server_rendered" | "client_rendered";
  client_render?: (ClientRenderRecord & { width: number; height: number; rotation: string | null }) | null;
}

// Play/Stop (backend app/run_control.py, #375): the server steps the world itself while
// `running`, and keeps that status across a restart. `error` says why a run stopped on its own.
// `stepping` can outlast Stop: a step under way finishes, and the world moves once more.
export interface RunState {
  running: boolean;
  step_years: number;
  stepping: boolean;
  error: string | null;
  run_version: number;
  // The phase of the step under way (#801); polled separately from the long poll because a
  // phase change must not wake every viewer. Null between steps.
  phase: { label: string; group: string | null; fraction: number } | null;
  world: { revision: string; seed: number; elapsed_years: number } | null;
  animation?: AnimationJobStatus | null;
}

// A refusal that retrying won't fix, such as an expired session (401).
export class RunStateRefused extends Error {}

// With `after` (the revision on screen) and `runVersion` (the last run_version seen), a long
// poll: the server answers once the world or the run state moves on, or after ~25 s.
export async function fetchRunState(worldId: WorldId, after?: string, runVersion?: number, signal?: AbortSignal): Promise<RunState> {
  const params = new URLSearchParams();
  if (after !== undefined) params.set("after", after);
  if (runVersion !== undefined) params.set("run_version", String(runVersion));
  const query = params.size ? `?${params}` : "";
  const resp = await fetch(`${worldBase(API_BASE, worldId)}/run${query}`, { signal });
  if (resp.status >= 400 && resp.status < 500) throw new RunStateRefused(`${resp.status} ${await resp.text()}`);
  return asJson<RunState>(resp);
}

export function setRunState(worldId: WorldId, running: boolean, stepYears?: number): Promise<RunState> {
  return fetch(`${worldBase(API_BASE, worldId)}/run`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ running, step_years: stepYears }),
  }).then(asJson<RunState>);
}

// width/height are the actual pixel dimensions of the returned image -- pass a higher
// resolution than the canvas's displayed CSS size for a sharper (retina-style) render; the
// server scales line widths/dot/pole sizes to match (see render_image.py's pixel_scale).
// `rotation` is the map's current view orientation (see rotation.ts and
// docs/simulation-model/maps-and-inspectors.md#views-at-a-glance) -- a flattened row-major 3x3 matrix, default
// identity (center at lat=0/lon=0) when omitted, matching backend main.py's own default.
export function renderWorld(
  worldId: WorldId,
  projection: Projection,
  view: Exclude<MapView, TessellatedView> | OverlayLayer,
  width: number,
  height: number,
  rotation?: number[],
): Promise<RenderResponse> {
  const params = new URLSearchParams({ projection, view, width: String(width), height: String(height) });
  if (rotation) params.set("rotation", rotation.join(","));
  return fetch(`${worldBase(API_BASE, worldId)}/render?${params}`).then(asJson<RenderResponse>);
}

// A small unrotated Behrmann elevation map for the sidebar globe
// (globeTexture.ts). The elevation map view itself is tessellated-only in the app.
export function renderElevationMap(worldId: WorldId, width: number, height: number): Promise<RenderResponse> {
  const params = new URLSearchParams({ width: String(width), height: String(height) });
  return fetch(`${worldBase(API_BASE, worldId)}/elevation-map?${params}`).then(asJson<RenderResponse>);
}

// The tessellated views' node mesh and one field's per-vertex values, as the binary body
// globeMesh.ts's decodeGlobeMesh reads (see docs/api-reference.md, GET /worlds/{world_id}/globe).
// Takes the route's smooth_sea_ice / soft_sea_ice_edge defaults, as renderWorld does for the
// 2D maps today; a UI toggle for either would have to be passed here too.
export function fetchGlobeMesh(worldId: WorldId, field: GlobeField, terrainRelief = false): Promise<ArrayBuffer> {
  const params = new URLSearchParams({ field });
  if (terrainRelief) params.set("terrain_relief", "true");
  return fetch(`${worldBase(API_BASE, worldId)}/globe?${params}`).then(asArrayBuffer);
}

// The tessellated views' climate and motion layers as data (#1179, see mapLayers.ts).
export function fetchMapLayers(worldId: WorldId, layers: MapLayerName[]): Promise<MapLayerData> {
  const params = new URLSearchParams({ layers: layers.join(",") });
  return fetch(`${worldBase(API_BASE, worldId)}/map-layers?${params}`).then(asJson<MapLayerData>);
}

export function fetchSectionProfile(worldId: WorldId, target: SectionTarget, signal: AbortSignal) {
  return requestProfile(worldBase(API_BASE, worldId), target, signal);
}

export function fetchPlates(worldId: WorldId): Promise<PlatesResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/plates`).then(asJson<PlatesResponse>);
}

// The Plate Inspector's click hit-test -- (latDeg, lonDeg) must already be in the *true*
// (un-rotated) frame; the caller unprojects the click through whatever view rotation is
// currently active first (see rotation.ts's unproject/matTranspose).
export function fetchPlateAt(worldId: WorldId, latDeg: number, lonDeg: number): Promise<{ plate_id: number | null }> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/plate_at?${params}`).then(asJson<{ plate_id: number | null }>);
}

export interface PointSample {
  lat_deg: number;
  lon_deg: number;
  elevation_m: number;
  bed_elevation_m: number;
  is_ocean: boolean;
  // The climate fields are null while the world has no current climate (GitHub #1295); the
  // terrain, plate and ocean fields still describe the current world.
  biome_id: number | null;
  biome: string | null;
  surface_climate: string | null;
  temperature_c: number | null;
  precipitation_mm: number | null;
  sea_ice_state: "ice-free" | "seasonal" | "perennial" | null;
  sea_ice_fraction: number | null;
  plate_id: number | null;
  // Absent from a server that predates it.
  climate_availability?: ClimateAvailability;
}

// The Elevation & Biome / Elevation / Biome views' click-to-inspect popup (see App.tsx) --
// like fetchPlateAt, (latDeg, lonDeg) must already be in the *true* (un-rotated) frame; the
// caller unprojects the click through the active view rotation first.
export function fetchPointSample(worldId: WorldId, latDeg: number, lonDeg: number): Promise<PointSample> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/sample_at?${params}`).then(asJson<PointSample>);
}

export interface NodeAtResponse {
  lat_deg: number;
  lon_deg: number;
  // null only if the world has no live nodes at all (shouldn't happen via the API).
  node: {
    plate_id: number;
    phi: number; // plate-local latitude, radians
    theta: number; // plate-local longitude, radians
    elevation_m: number;
    // Creation date in simulation years; negative values are new-world genesis rock ages before
    // t=0, while -1 = predates tracking in an older save. See the `node_created_years` node field.
    node_created_years: number;
  } | null;
  // The nearest World.removed_points_log entry, only if one sits within the backend's own
  // match radius of the click -- independent of `node` (a removed point has no live node to
  // report instead, so both can be present, or just one, or neither).
  removed: {
    removed_years: number;
    plate_id: number;
    distance_rad: number;
  } | null;
}

// The "Added/Removed Points" (nodeAge) debug view's click-to-inspect popup -- same true-frame
// contract as fetchPlateAt/fetchPointSample.
export function fetchNodeAt(worldId: WorldId, latDeg: number, lonDeg: number): Promise<NodeAtResponse> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/node_at?${params}`).then(asJson<NodeAtResponse>);
}

// The "Points" (platesDetail) debug view's click-to-inspect response: the nearest terrain
// node's plate-local coordinates and elevation, plus its world position for the map highlight.
export interface ElevationPointResponse {
  plate_id: number;
  point: {
    phi: number; // plate-local latitude, radians
    theta: number; // plate-local longitude, radians
    elevation_m: number;
    node_created_years: number;
  };
  point_xyz: [number, number, number];
}

// The click-to-inspect hit-test -- same true-frame contract as fetchPlateAt/fetchNodeAt.
export function fetchElevationPointAt(worldId: WorldId, latDeg: number, lonDeg: number): Promise<ElevationPointResponse> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/elevation_point_at?${params}`).then(asJson<ElevationPointResponse>);
}

export function fetchStats(worldId: WorldId): Promise<WorldStats> {
  return fetch(`${worldBase(API_BASE, worldId)}/stats`).then(asJson<WorldStats>);
}

// The full recorded time series (see World.stats_history) -- persisted server-side and so
// present in every saved .mbworld, unlike the single instantaneous fetchStats() snapshot
// above. App.tsx calls this after a Load to restore the Stats panel's history charts instead
// of resetting them to empty.
export async function fetchStatsHistory(worldId: WorldId): Promise<{ history: WorldStats[] }> {
  const payload = await fetch(`${worldBase(API_BASE, worldId)}/stats_history`).then(asJson<ColumnarStatsHistory>);
  return { history: expandColumnarStatsHistory<WorldStats>(payload) };
}

// Re-syncs with whatever world is already sitting in server memory -- used on page load to
// restore the map after a browser refresh (see App.tsx) without generating a new world.
// Rejects (404) if no world has been generated yet in this server session.
export function fetchWorldSummary(worldId: WorldId): Promise<WorldSummary> {
  return fetch(`${worldBase(API_BASE, worldId)}/summary`).then(asJson<WorldSummary>);
}

export function fetchRivers(worldId: WorldId): Promise<RiversResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/rivers`).then(asJson<RiversResponse>);
}

// The River Inspector's click hit-test -- same true-frame contract as fetchPlateAt.
export function fetchRiverAt(worldId: WorldId, latDeg: number, lonDeg: number): Promise<{ river_id: number | null }> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/river_at?${params}`).then(asJson<{ river_id: number | null }>);
}

export function fetchLakes(worldId: WorldId): Promise<LakesResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/lakes`).then(asJson<LakesResponse>);
}

export function fetchFaults(worldId: WorldId): Promise<FaultsResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/faults`).then(asJson<FaultsResponse>);
}

export function fetchEarthquakes(worldId: WorldId): Promise<EarthquakesResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/earthquakes`).then(asJson<EarthquakesResponse>);
}

export function fetchVolcanoes(worldId: WorldId): Promise<VolcanoesResponse> {
  return fetch(`${worldBase(API_BASE, worldId)}/volcanoes`).then(asJson<VolcanoesResponse>);
}

// "File > Save World" -- the entire current world state as an opaque binary blob (see
// backend app/persistence.py -- deliberately pickle, no cross-version compatibility
// promise). The caller downloads this via the usual SPA blob-download pattern
// (URL.createObjectURL + a synthetic <a download>), not a plain navigation, so the browser
// doesn't need a same-origin/CORS-friendly direct link.
export function saveWorld(worldId: WorldId): Promise<Blob> {
  return fetch(`${worldBase(API_BASE, worldId)}/save`).then(asBlob);
}

// The `409` payload of POST /worlds/import when the resolved name is taken --
// the duplicate-name dialog's three options (keep both, rename, cancel) are
// built on exactly these fields (see backend app/main.py's import_world).
export interface WorldImportConflict {
  duplicateName: string;
  existingWorldId: string;
  // Equal seeds: the upload is the same planet at another date, not a coincidence.
  samePlanet: boolean;
  uploadedElapsedYears: number;
  existingElapsedYears: number | null;
  suggestedName: string;
}

export class WorldImportConflictError extends Error {
  conflict: WorldImportConflict;
  constructor(conflict: WorldImportConflict) {
    super(`a world named "${conflict.duplicateName}" already exists`);
    this.name = "WorldImportConflictError";
    this.conflict = conflict;
  }
}

// "File > Load World" -- `file` is the raw bytes of a file saveWorld() previously produced
// (an <input type="file">'s File object, or any Blob). The save becomes a brand-new world
// record: loading never replaces the open planet and works with no worlds yet (#652).
// The record name is `opts.name`, else the name stamped into the save, else a fresh
// generated one. When the resolved name is taken (and `allowDuplicate` is unset) this
// throws WorldImportConflictError carrying the dialog's options; any other failure
// throws a plain Error like every other fetch helper here.
export async function importWorld(file: Blob, opts?: { name?: string; allowDuplicate?: boolean }): Promise<WorldRecord> {
  const params = new URLSearchParams();
  if (opts?.name !== undefined) params.set("name", opts.name);
  if (opts?.allowDuplicate) params.set("allow_duplicate", "true");
  const query = params.toString();
  const resp = await fetch(`${API_BASE}/worlds/import${query ? `?${query}` : ""}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
  if (resp.status === 409) {
    const body = (await resp.json()) as { detail: unknown };
    // A string detail is the world-cap refusal, not a name conflict.
    if (typeof body.detail === "object" && body.detail !== null) {
      const d = body.detail as Record<string, unknown>;
      throw new WorldImportConflictError({
        duplicateName: String(d.duplicate_name),
        existingWorldId: String(d.existing_world_id),
        samePlanet: d.same_planet === true,
        uploadedElapsedYears: Number(d.uploaded_elapsed_years),
        existingElapsedYears: typeof d.existing_elapsed_years === "number" ? d.existing_elapsed_years : null,
        suggestedName: String(d.suggested_name),
      });
    }
  }
  return asJson<WorldRecord>(resp);
}

export interface AnimateResponse extends WorldSummary {
  // The rendered animation, base64-encoded -- download.ts's saveRecordedVideo decodes it.
  videoBase64: string;
  // The video's MIME type (currently always "video/mp4" -- H.264, see backend
  // app/render_image.py's stream_animation_mp4).
  mime: string;
  // True if this run ended because stopAnimation() was called rather than reaching the
  // requested `numFrames` on its own -- see backend main.py's `stopped_early`. Distinguishes
  // "you pressed Stop" from "keep going" mode running out its (generous) safety ceiling.
  stoppedEarly: boolean;
  error?: string;
  // Server-side animation job id (#1033) for dismissing the buffered MP4 after Save/Discard.
  jobId?: string;
}

// Progress during a Record run -- `frame` of `total` frames rendered so far, plus
// that frame's own rendered PNG (base64, same shape as RenderResponse.image_base64) so the
// caller can paint it straight onto the live map while the run holds the world lock.
export interface AnimateProgress {
  frame: number;
  total: number;
  imageBase64?: string;
  // world.elapsed_years after this frame's step, so the caller can drive a live elapsed-time
  // display off the stream instead of it sitting frozen until the run's final `done` message.
  elapsedYears: number;
  // The latest stats.py snapshot recorded as of this frame (see backend main.py's own comment
  // on the "progress" line) -- lets the Stats panel update live during a recording instead of
  // sitting frozen until it finishes. `undefined` if this frame's step didn't record one or on
  // older servers that don't send the field. A climate-off step records a partial row (#1295).
  stats?: WorldStats;
  // Rolling average seconds per simulation step, once at least one step has finished.
  secondsPerStep?: number;
  // True for intermediate-step preview renders (not encoded into the MP4) and heartbeats.
  isPreview?: boolean;
}

// Each animation frame is a full step_world + render (see backend app/main.py's
// /worlds/{world_id}/animate), and up to MAX_ANIMATION_FRAMES=480 of those run back-to-back server-side
// before the video is complete -- by far the slowest request the app makes, and one that's
// only gotten slower as the simulation itself has picked up more per-step work (erosion,
// sediment redistribution, coastline stabilization, ...). A big/slow world's 480-frame worst
// case genuinely can run past any fixed whole-request deadline (the old 15-min total cap was
// aborting healthy runs mid-render), so instead of bounding the whole run we bound only the
// gap *between* stream lines: the endpoint sends a `{type: "progress"}` line after every
// single frame, and no one frame's step_world + render comes anywhere near this long, so a
// silence past it means the server or connection actually died rather than the render merely
// being slow.
const ANIMATE_IDLE_TIMEOUT_MS = 3 * 60 * 1000;

// #1432: Losing the HTTP response leaves the background job (including pending
// browser draws) alive. Only GET is safe to retry. Keep the same recorder and
// its frame deduplication queue for the entire job.
export class AnimationDisconnected extends Error {}

const RECONNECT_DELAYS_MS = [0, 1000, 2000, 4000, 8000];

async function reconnectDelay(attempt: number, signal?: AbortSignal): Promise<void> {
  signal?.throwIfAborted();
  const ms = RECONNECT_DELAYS_MS[attempt];
  if (!ms) return;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", abort);
      resolve();
    }, ms);
    function abort() {
      clearTimeout(timer);
      reject(signal?.reason);
    }
    signal?.addEventListener("abort", abort, { once: true });
  });
}

async function recordingStatus(worldId: WorldId, signal?: AbortSignal) {
  const timeout = AbortSignal.timeout(10_000);
  const run = await fetchRunState(worldId, undefined, undefined, signal ? AbortSignal.any([signal, timeout]) : timeout);
  return run.animation;
}

function matchesRecording(job: AnimationJobStatus, id: string | undefined, context: Record<string, unknown>) {
  if (id) return job.job_id === id;
  // The initial status probe can itself lose connectivity.
  return context.reconnected === true || (job.total === context.requestedFrames &&
    job.projection === context.projection && job.view === context.view);
}

function streamFailure(error: unknown, method: string | undefined, stage: string, status: number | null, idle: boolean) {
  const retryable = error instanceof StreamInterrupted || idle ||
    (method === "GET" && (stage === "request" || (status ?? 0) >= 500));
  return retryable ? StreamInterrupted : Error;
}

async function followAnimation(
  worldId: WorldId,
  initial: RequestInit,
  context: Record<string, unknown>,
  onProgress?: (progress: AnimateProgress) => void,
  signal?: AbortSignal,
  onFrameReady?: (frame: number) => void,
  jobId?: string,
): Promise<AnimateResponse> {
  const url = W(worldId, "/animate");
  let highest = 0;
  let attempts = 0;
  const progress = (p: AnimateProgress) => {
    // Reattaching replays the latest progress. Only new frames replenish the retry budget.
    if (!p.isPreview && p.frame > highest) {
      highest = p.frame;
      attempts = 0;
    }
    onProgress?.(p);
  };
  // The POST identifies its job only in the final line. Pin it through /run
  // as soon as the server accepts the request, without delaying the reader.
  let accepted: Promise<string | undefined> | undefined;
  const opened = () => {
    accepted = recordingStatus(worldId, signal).then(job => job?.job_id).catch(() => undefined);
  };
  const starting = initial.method === "POST";
  let failure: StreamInterrupted;
  try {
    return await consumeAnimationStream(starting ? url : url + "/stream", initial, context,
      progress, signal, onFrameReady, starting ? opened : undefined);
  } catch (error) {
    if (!(error instanceof StreamInterrupted)) throw error;
    failure = error;
  }

  jobId ??= await accepted;
  while (attempts < RECONNECT_DELAYS_MS.length) {
    await reconnectDelay(attempts++, signal);
    let job;
    try {
      job = await recordingStatus(worldId, signal);
    } catch (error) {
      signal?.throwIfAborted();
      if (error instanceof RunStateRefused) throw error;
      continue;
    }
    if (!job || !matchesRecording(job, jobId, context)) throw failure;
    if (!job.active && !job.has_result) throw new Error(job.error ?? failure.message);
    jobId = job.job_id;
    try {
      return await consumeAnimationStream(url + "/stream", { method: "GET" }, { reconnected: true },
        progress, signal, onFrameReady);
    } catch (error) {
      if (!(error instanceof StreamInterrupted)) throw error;
      failure = error;
    }
  }
  throw new AnimationDisconnected(failure.message, { cause: failure });
}

// The "Record" toolbar action -- renders `numFrames` frames of `view`/`projection`'s
// progress, starting from the world's current state (frame 0). Each subsequent frame costs
// `stepsPerFrame` real simulation steps of `stepYears` each -- only the last of which gets
// rendered -- encoded as an H.264/MP4 video. **This permanently advances the world** by up to
// `(numFrames - 1) * stepsPerFrame * stepYears` years, the same as that many
// /worlds/{world_id}/step calls -- not a side-effect-free preview (see backend app/main.py's /worlds/{world_id}/animate,
// and render_image.stream_animation_mp4's docstring for why a coarser render cadence still
// simulates every step rather than taking one bigger step). The caller should run the same
// refresh it runs when a running world advances (App.tsx's handleWorldAdvanced).
//
// The endpoint streams newline-delimited JSON: one `{type: "progress", frame, total,
// image_base64}` per frame (surfaced via `onProgress` -- the image lets the caller paint the
// live map), then a final `{type: "done", ...}` carrying the video, whether it ran to
// `numFrames` or was ended early by stopAnimation() below (either way this resolves normally
// with a complete video -- see `stoppedEarly` on the result). A failed step or render can
// also return a partial video with `error` set. A mid-stream `{type: "error"}`
// line (rendering blew up after the response already 200'd) is re-thrown here like any other
// failure. `cancelSignal` is a harder escape hatch than stopAnimation() -- aborting it (or the
// stream going silent for ANIMATE_IDLE_TIMEOUT_MS) drops this connection. Only a
// transport failure or idle timeout is eligible for reattachment.
async function consumeAnimationStream(
  url: string,
  init: RequestInit,
  logContext: Record<string, unknown>,
  onProgress?: (progress: AnimateProgress) => void,
  cancelSignal?: AbortSignal,
  onFrameReady?: (frame: number) => void,
  onOpened?: () => void,
): Promise<AnimateResponse> {
  const startedAt = Date.now();
  let stage = "request";
  let chunksReceived = 0;
  let bytesReceived = 0;
  let lastFrame = 0;
  let lastFrameReady = 0;
  let lastProgressAt: number | null = null;
  let lastChunkAt: number | null = null;
  let responseStatus: number | null = null;
  let responseContentType: string | null = null;
  // Idle watchdog: abort the fetch if no bytes arrive for ANIMATE_IDLE_TIMEOUT_MS. Rearmed
  // on every chunk (see the read loop below), so an actively-streaming run never trips it.
  const idleAbort = new AbortController();
  let idleTimer: ReturnType<typeof setTimeout> | undefined;
  const rearmIdleTimer = () => {
    clearTimeout(idleTimer);
    idleTimer = setTimeout(
      () => idleAbort.abort(new DOMException("animation stream stalled -- no data from server", "TimeoutError")),
      ANIMATE_IDLE_TIMEOUT_MS,
    );
  };
  rearmIdleTimer();
  const onCancel = () => idleAbort.abort(new DOMException("animation cancelled", "AbortError"));
  if (cancelSignal) {
    if (cancelSignal.aborted) onCancel();
    else cancelSignal.addEventListener("abort", onCancel, { once: true });
  }

  try {
    const resp = await fetch(url, { ...init, signal: idleAbort.signal });
    responseStatus = resp.status;
    responseContentType = resp.headers.get("content-type");
    stage = "response body";
    if (!resp.ok || !resp.body) {
      const detail = await resp.text();
      throw new Error(`${resp.status} ${resp.statusText}: ${detail}`);
    }
    console.info("[mantle-bloom] Animation stream opened", {
      status: responseStatus,
      contentType: responseContentType,
      ...logContext,
    });

    onOpened?.();
    stage = "reading animation stream";
    const done = await readStreamMessages(
      resp.body.getReader(),
      (msg) => {
        const isPreview = msg.type === "preview";
        if (!isPreview) lastFrame = Number(msg.frame) || lastFrame;
        lastProgressAt = Date.now();
        onProgress?.({
          frame: msg.frame as number,
          total: msg.total as number,
          imageBase64: msg.image_base64 as string | undefined,
          elapsedYears: msg.elapsed_years as number,
          stats: (msg.stats as WorldStats | null | undefined) ?? undefined,
          secondsPerStep: typeof msg.seconds_per_step === "number" ? msg.seconds_per_step : undefined,
          isPreview,
        });
      },
      (byteLength) => {
        chunksReceived++;
        bytesReceived += byteLength;
        lastChunkAt = Date.now();
        rearmIdleTimer();
      },
      (msg) => {
        if (typeof msg.seconds_per_step === "number" || typeof msg.elapsed_years === "number") {
          onProgress?.({
            frame: lastFrame,
            total: Number(msg.total) || 0,
            elapsedYears: Number(msg.elapsed_years) || 0,
            secondsPerStep: typeof msg.seconds_per_step === "number" ? msg.seconds_per_step : undefined,
            isPreview: true,
          });
        }
      },
      (frame) => {
        lastFrameReady = Math.max(lastFrameReady, frame);
        onFrameReady?.(frame);
      },
    );

    if (!done) throw new StreamInterrupted("animation stream ended without a result");
    console.info("[mantle-bloom] Animation stream completed", {
      lastFrame,
      chunksReceived,
      bytesReceived,
      elapsedMs: Date.now() - startedAt,
      stoppedEarly: Boolean(done.stopped_early),
    });
    return {
      ...worldSummaryFrom(done),
      videoBase64: done.video_base64 as string,
      mime: done.mime as string,
      stoppedEarly: Boolean(done.stopped_early),
      error: typeof done.error === "string" ? done.error : undefined,
      jobId: typeof done.job_id === "string" ? done.job_id : undefined,
    };
  } catch (error) {
    if (cancelSignal?.aborted) {
      throw new DOMException("animation cancelled", "AbortError");
    }
    const diagnostic = {
      stage,
      responseStatus,
      responseContentType,
      lastFrame,
      lastFrameReady,
      chunksReceived,
      bytesReceived,
      elapsedMs: Date.now() - startedAt,
      msSinceLastChunk: lastChunkAt === null ? null : Date.now() - lastChunkAt,
      msSinceLastProgress: lastProgressAt === null ? null : Date.now() - lastProgressAt,
      aborted: idleAbort.signal.aborted,
      abortReason: idleAbort.signal.reason instanceof Error ? idleAbort.signal.reason.message : undefined,
      errorName: error instanceof Error ? error.name : typeof error,
      errorMessage: error instanceof Error ? error.message : String(error),
    };
    console.error("[mantle-bloom] Animation stream failed", diagnostic, error);
    const Failure = streamFailure(error, init.method, stage, responseStatus, idleAbort.signal.aborted);
    throw new Failure(
      `Animation failed during ${stage} after frame ${lastFrame} (${chunksReceived} chunks, ${bytesReceived} bytes): ${diagnostic.errorName}: ${diagnostic.errorMessage}`,
      { cause: error },
    );
  } finally {
    clearTimeout(idleTimer);
    cancelSignal?.removeEventListener("abort", onCancel);
  }
}

export async function animateWorld(
  worldId: WorldId,
  projection: Projection,
  view: MapView,
  width: number,
  height: number,
  rotation: number[] | undefined,
  stepYears: number,
  stepsPerFrame: number,
  numFrames: number,
  onProgress?: (progress: AnimateProgress) => void,
  cancelSignal?: AbortSignal,
  unbounded = false,
  previewIntermediateSteps = false,
  clientRender?: ClientRenderParams,
  onFrameReady?: (frame: number) => void,
): Promise<AnimateResponse> {
  return followAnimation(
    worldId,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        projection,
        view,
        width,
        height,
        rotation: rotation ? rotation.join(",") : null,
        step_years: stepYears,
        steps_per_frame: stepsPerFrame,
        num_frames: numFrames,
        unbounded,
        preview_intermediate_steps: previewIntermediateSteps,
        client_render: clientRender ? clientRenderBody(clientRender) : undefined,
      }),
    },
    { projection, view, width, height, requestedFrames: numFrames, stepsPerFrame, unbounded, previewIntermediateSteps },
    onProgress,
    cancelSignal,
    onFrameReady,
  );
}

// What the browser needs to draw a tessellated recording's frames (#1166): the layers as
// enabled when it started, and the globe camera distance, fixed for the whole run.
export type ClientRenderParams = TessellatedLines & { globeDistance: number };

// The same as the server records it, for a reload or a recovery.
export interface ClientRenderRecord {
  rivers: boolean;
  plate_boundaries: boolean;
  coastline: boolean;
  graticule: boolean;
  wind?: boolean;
  ocean_currents?: boolean;
  plate_motion?: boolean;
  shading?: ScalarLayerName | null;
  globe_distance: number;
}

export function clientRenderBody(params: ClientRenderParams): ClientRenderRecord {
  return {
    rivers: params.rivers,
    plate_boundaries: params.plateBoundaries,
    coastline: params.coastline,
    graticule: params.graticule,
    wind: params.wind,
    ocean_currents: params.oceanCurrents,
    plate_motion: params.plateMotion,
    shading: params.shading && `${params.shading}Layer`,
    globe_distance: params.globeDistance,
  };
}

export function linesFromClientRender(record: ClientRenderRecord): TessellatedLines {
  return {
    rivers: record.rivers,
    plateBoundaries: record.plate_boundaries,
    coastline: record.coastline,
    graticule: record.graticule,
    wind: record.wind ?? false,
    oceanCurrents: record.ocean_currents ?? false,
    plateMotion: record.plate_motion ?? false,
    shading: record.shading ? (record.shading.replace(/Layer$/, "") as TessellatedLines["shading"]) : null,
  };
}

// One frame of a tessellated recording to draw: the GET /globe mesh and the line data the
// enabled layers draw (keys of a disabled layer are absent).
export interface RecordingFrameData {
  mesh: ArrayBuffer;
  lines: {
    map_rivers?: MapRiverSegments; coastline_segments?: Segment[]; plates?: PlateSummary[]; map_layers?: MapLayerData;
  };
}

// Splits GET /animate/frames/{n}'s body: a u32 little-endian mesh length, the mesh, then JSON.
export function parseRecordingFrame(body: ArrayBuffer): RecordingFrameData {
  const meshLength = new DataView(body).getUint32(0, true);
  const mesh = body.slice(4, 4 + meshLength);
  const json = new TextDecoder().decode(new Uint8Array(body, 4 + meshLength));
  return { mesh, lines: JSON.parse(json) as RecordingFrameData["lines"] };
}

// Bound each attempt. A timeout can affect an in-flight transfer independently
// of the event stream. Both snapshot reads and duplicate PNG submissions are
// idempotent (#1166), so retry the transfer without redrawing or stopping the job.
const FRAME_TRANSFER_TIMEOUT_MS = 60 * 1000;

async function transferFrame<T>(signal: AbortSignal | undefined, transfer: (attempt: AbortSignal) => Promise<T>): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    signal?.throwIfAborted();
    const timeout = AbortSignal.timeout(FRAME_TRANSFER_TIMEOUT_MS);
    try {
      return await transfer(signal ? AbortSignal.any([signal, timeout]) : timeout);
    } catch (error) {
      signal?.throwIfAborted();
      const transient = error instanceof TypeError || timeout.aborted ||
        (error instanceof DOMException && error.name === "TimeoutError") ||
        (error instanceof ApiError && error.status >= 500);
      if (!transient) throw error;
      if (attempt >= RECONNECT_DELAYS_MS.length) throw new AnimationDisconnected("Frame transfer failed", { cause: error });
      await reconnectDelay(attempt, signal);
    }
  }
}

// Null when the frame is no longer waiting (another tab already drew it).
export function fetchAnimationFrame(worldId: WorldId, frame: number, signal?: AbortSignal): Promise<ArrayBuffer | null> {
  return transferFrame(signal, async attempt => {
    const resp = await fetch(W(worldId, `/animate/frames/${frame}`), { signal: attempt });
    return resp.status === 404 ? null : asArrayBuffer(resp);
  });
}

export function uploadAnimationFrame(worldId: WorldId, frame: number, png: Blob, signal?: AbortSignal): Promise<void> {
  return transferFrame(signal, async attempt => {
    const resp = await fetch(W(worldId, `/animate/frames/${frame}`), {
      method: "POST",
      headers: { "Content-Type": "image/png" },
      body: png,
      signal: attempt,
    });
    if (!resp.ok) throw new ApiError(resp.status, resp.statusText, await resp.text());
  });
}

// Reconnect to an in-progress or finished-but-uncollected background animation (#1033).
export async function attachAnimationStream(
  worldId: WorldId,
  onProgress?: (progress: AnimateProgress) => void,
  cancelSignal?: AbortSignal,
  onFrameReady?: (frame: number) => void,
  jobId?: string,
): Promise<AnimateResponse> {
  return followAnimation(
    worldId,
    { method: "GET" },
    { reconnected: true },
    onProgress,
    cancelSignal,
    onFrameReady,
    jobId,
  );
}

// Clear a finished animation's buffered MP4 on the server after Save or Discard (#1033).
export async function dismissAnimationResult(worldId: WorldId, jobId?: string): Promise<void> {
  const query = jobId ? `?job_id=${encodeURIComponent(jobId)}` : "";
  const resp = await fetch(`${worldBase(API_BASE, worldId)}/animate/result${query}`, {
    method: "DELETE",
    signal: AbortSignal.timeout(15000),
  });
  if (!resp.ok) {
    throw new Error(`${resp.status} ${resp.statusText}: ${await resp.text()}`);
  }
}

// The toolbar's "Stop" button while an animation is recording -- asks the server to end the
// in-progress /worlds/{world_id}/animate run cleanly after its current frame (see backend main.py's
// POST /worlds/{world_id}/animate/stop) so animateWorld's stream still resolves normally with a complete
// (just shorter) video, rather than the caller aborting the connection and losing it. This is
// what makes the animation dialog's "keep going until Stop is pressed" mode useful. A no-op
// if no animation is running.
export async function stopAnimation(worldId: WorldId): Promise<void> {
  // Bounded so a hung server can't leave Stop hanging forever (#638), and checks
  // resp.ok so a refused stop (e.g. 503) lets the UI re-enable Stop for retry (#1033).
  const resp = await fetch(`${worldBase(API_BASE, worldId)}/animate/stop`, {
    method: "POST",
    signal: AbortSignal.timeout(30000),
  });
  if (!resp.ok) {
    throw new Error(`${resp.status} ${resp.statusText}: ${await resp.text()}`);
  }
}

// What GET /worlds/{world_id}/animate/recovery reports about an interrupted run
// (#638): how far it got plus the static run shape, so the client can resume the
// remaining frames from the checkpointed world instead of redoing the whole run.
export interface AnimationRecovery {
  completed_frames: number;
  total_frames: number;
  steps_per_frame: number;
  step_years: number;
  projection: string;
  view: string;
  width: number;
  height: number;
  // Present when the interrupted run was a tessellated recording (#1166).
  client_render?: ClientRenderRecord;
}

export async function fetchAnimationRecovery(worldId: WorldId): Promise<AnimationRecovery | null> {
  // Null (not a throw) when there is nothing to recover: the run never recorded a
  // frame, already finished with a video, or was already recovered. Anything else
  // non-OK still throws.
  const resp = await fetch(`${worldBase(API_BASE, worldId)}/animate/recovery`);
  if (resp.status === 404) return null;
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}: ${await resp.text()}`);
  return (await resp.json()) as AnimationRecovery;
}

// "File > Export Hex Grid" data -- a geodesic-icosahedron hex/pentagon tiling of the sphere
// (see backend app/geodesic.py), independent of the plate simulation's own node cloud, with
// the current world's elevation/biome sampled onto each tile. `vertices` is a shared,
// globally-indexed corner-point list -- `tiles[i].corner_vertex_ids`/`neighbor_ids` are
// index-aligned (neighbor_ids[k] is the tile sharing the edge between corner_vertex_ids[k]
// and corner_vertex_ids[(k+1) % length]) -- see docs/hex-export-format.md for the full
// shape and neighbor-finding pseudocode for a client application.
export interface HexTile {
  id: number;
  is_pentagon: boolean;
  center_lat_deg: number;
  center_lon_deg: number;
  center_xyz: [number, number, number];
  corner_vertex_ids: number[];
  elevation_m: number;
  is_ocean: boolean;
  biome: string;
  neighbor_ids: number[];
}

export interface HexGridExport {
  planet_radius_km: number;
  frequency: number;
  num_tiles: number;
  vertices: [number, number, number][];
  tiles: HexTile[];
}

// `frequency` is one of a small preset set (see backend app/geodesic.py's
// FREQUENCY_CHOICES) -- the UI offers it as a size dropdown, not a free-form input, same
// "discrete choices" pattern as node_density/climate_density in generateWorld.
export function exportHexGrid(worldId: WorldId, frequency: number): Promise<HexGridExport> {
  return fetch(`${worldBase(API_BASE, worldId)}/export_hexgrid`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ frequency }),
  }).then(asJson<HexGridExport>);
}

// The Lake Inspector's click hit-test -- same true-frame contract as fetchPlateAt/fetchRiverAt,
// but (unlike those) always resolves to *something* informative for any land click, not just a
// hit on the thing being inspected -- see LakeAtResponse's own comment.
export function fetchLakeAt(worldId: WorldId, latDeg: number, lonDeg: number): Promise<LakeAtResponse> {
  const params = new URLSearchParams({ lat_deg: String(latDeg), lon_deg: String(lonDeg) });
  return fetch(`${worldBase(API_BASE, worldId)}/lake_at?${params}`).then(asJson<LakeAtResponse>);
}
