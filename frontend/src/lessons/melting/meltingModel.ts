// The melting lesson's data (#1219): the server's prepared sections, checked, and the arithmetic on them.

import { WET_MAX_DEPTH_KM } from "./meltingCurve";

export type SiteKind = "ridge" | "trench" | "hotspot";

export interface Profile {
  distance_km: number[];
  surface_depth_km: number[];
  crust_base_depth_km: number[];
  plate_base_depth_km: number[];
}

export interface Slab {
  distance_km: number[];
  top_depth_km: number[];
  thickness_km: number;
}

export interface Site {
  id: string;
  kind: SiteKind;
  guided: boolean;
  profile: Profile;
  button: { x_pct: number; y_pct: number };
  opening_cm_per_yr?: number;
  closing_cm_per_yr?: number;
  lava_km3_per_yr?: number;
  slab?: Slab;
  target_x_km?: number;
  marker_max_km?: number;
}

export interface Guide {
  hot_rock_depth_km: number;
  rise_start_depth_km: number;
  target_slab_depth_km: number;
  marker_max_depth_km: number;
}

export interface MeltingData {
  engine_revision: string;
  // The checksum of the whole dataset: a run of the lesson stays on one.
  fingerprints: { content: string };
  prepared: { date: string };
  picture: { file: string; width: number; height: number };
  guide: Guide;
  sites: Site[];
}

const KINDS: SiteKind[] = ["ridge", "trench", "hotspot"];
const finite = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const numbers = (value: unknown, length?: number): value is number[] =>
  Array.isArray(value) && (length === undefined || value.length === length) && value.every(finite);
// At least two values, each larger than the last, so it can be read in either direction.
const rising = (value: unknown): value is number[] => numbers(value) && value.length >= 2 && value.every((v, i) => i === 0 || v > value[i - 1]);

function siteOk(site: Site): boolean {
  const profile = site?.profile;
  if (typeof site.id !== "string" || !profile || !KINDS.includes(site.kind) || !rising(profile.distance_km)) return false;
  const n = profile.distance_km.length;
  if (![profile.surface_depth_km, profile.crust_base_depth_km, profile.plate_base_depth_km].every((a) => numbers(a, n))) return false;
  if (!finite(site.button?.x_pct) || !finite(site.button?.y_pct)) return false;
  if (site.kind === "ridge") return finite(site.opening_cm_per_yr);
  if (site.kind === "hotspot") return finite(site.lava_km3_per_yr);
  const slab = site.slab;
  return finite(site.closing_cm_per_yr) && finite(site.target_x_km) && finite(site.marker_max_km) &&
    !!slab && rising(slab.distance_km) && rising(slab.top_depth_km) && slab.top_depth_km.length === slab.distance_km.length && finite(slab.thickness_km);
}

// Refuses an incomplete response, so the page never draws half a planet.
export function parseMelting(body: unknown): MeltingData {
  const data = body as MeltingData;
  const guide = data?.guide;
  const complete = !!data?.picture?.file && finite(data.picture.width) && finite(data.picture.height) && !!guide &&
    typeof data.engine_revision === "string" && typeof data.prepared?.date === "string" && typeof data.fingerprints?.content === "string" &&
    [guide.hot_rock_depth_km, guide.rise_start_depth_km, guide.target_slab_depth_km, guide.marker_max_depth_km].every(finite) &&
    // The curve with water is not drawn below this depth.
    guide.hot_rock_depth_km <= WET_MAX_DEPTH_KM &&
    Array.isArray(data.sites) && data.sites.every(siteOk) &&
    KINDS.every((kind) => data.sites.some((s) => s.kind === kind && s.guided));
  if (!complete) throw new Error("incomplete melting lesson data");
  return data;
}

export function guidedSite(data: MeltingData, kind: SiteKind): Site {
  return data.sites.find((s) => s.kind === kind && s.guided)!;
}

// Straight-line interpolation along sorted `xs`; clamps to the ends.
export function interpolate(xs: number[], ys: number[], x: number): number {
  if (x <= xs[0]) return ys[0];
  for (let i = 1; i < xs.length; i++) {
    if (x <= xs[i]) return ys[i - 1] + ((ys[i] - ys[i - 1]) * (x - xs[i - 1])) / (xs[i] - xs[i - 1] || 1);
  }
  return ys[ys.length - 1];
}

export const atAxis = (site: Site, key: "surface_depth_km" | "plate_base_depth_km") =>
  interpolate(site.profile.distance_km, site.profile[key], 0);

// The water above the rock the lesson follows: at the axis for rising rock, above the hot rock at a trench. The chart,
// the readout and the controls all take it from here, so their melting lines agree.
export const waterAboveRockKm = (site: Site) =>
  interpolate(site.profile.distance_km, site.profile.surface_depth_km, site.kind === "trench" ? site.target_x_km! : 0);

// The sinking plate's underside, one thickness from its top measured across the plate, mitred at bends so that both
// neighbouring stretches keep that thickness (as `lower_face` in the extractor does).
export function lowerFace(slab: Slab): [number, number][] {
  const points = slab.distance_km.map((x, i) => [x, slab.top_depth_km[i]] as const);
  const normals = points.slice(1).map(([x, z], i) => {
    const length = Math.hypot(x - points[i][0], z - points[i][1]) || 1;
    return [-(z - points[i][1]) / length, (x - points[i][0]) / length] as const;
  });
  return points.map(([x, z], i) => {
    const a = normals[Math.max(0, i - 1)];
    const b = normals[Math.min(normals.length - 1, i)];
    const scale = slab.thickness_km / (1 + a[0] * b[0] + a[1] * b[1]);
    return [x + (a[0] + b[0]) * scale, z + (a[1] + b[1]) * scale];
  });
}

// Depth of the sinking plate's top a given distance from the trench, and the reverse.
export const slabDepthAt = (slab: Slab, distanceKm: number) => interpolate(slab.distance_km, slab.top_depth_km, distanceKm);
export const slabDistanceAt = (slab: Slab, depthKm: number) => interpolate(slab.top_depth_km, slab.distance_km, depthKm);
