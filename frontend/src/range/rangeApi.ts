// Client for the mountain-range routes (backend/app/range_api.py).

import { API_BASE } from "../api";
import { asArrayBuffer, asJson } from "../apiResponse";
import { decodeRangeFrame, type RangeControls, type RangeFrame, type RangeState } from "./rangeFrame";

export const DEFAULT_CONTROLS: RangeControls = {
  convergence_mm_per_yr: 20,
  wind_from_deg: 200,
  rainfall_m_per_yr: 1,
  temperature_offset_c: 0,
  latitude_deg: 32,
};

const base = () => `${API_BASE}/range/api`;

function post<T>(path: string, body: unknown): Promise<T> {
  return fetch(`${base()}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then(asJson<T>);
}

export function newRange(resolutionM: number, seed: number, controls: RangeControls): Promise<RangeState> {
  return post("/new", { resolution_m: resolutionM, seed, controls });
}

export function stepRange(steps: number, stepYears: number, controls: RangeControls): Promise<RangeState> {
  return post("/step", { steps, step_years: stepYears, controls });
}

// The server's range, or null when none has been made yet.
export async function fetchRangeFrame(previous?: RangeFrame | null): Promise<RangeFrame | null> {
  const response = await fetch(`${base()}/frame`);
  if (response.status === 404) return null;
  return decodeRangeFrame(await asArrayBuffer(response), previous);
}

export type TerrainBrushMode = "lower" | "raise" | "blend";
export type BrushMode = TerrainBrushMode | "suture";

// One dab of the drawing brush; the server edits the range it steps from.
export function brushRange(
  mode: TerrainBrushMode, eastKm: number, northKm: number, radiusKm: number, strengthM: number,
): Promise<RangeState> {
  return post("/brush", { mode, east_km: eastKm, north_km: northKm, radius_km: radiusKm, strength_m: strengthM });
}

// One point or stroke segment of a user-drawn plate suture, in map kilometres.
export function drawSutureRange(
  eastKm: number, northKm: number, prevEastKm?: number, prevNorthKm?: number,
): Promise<RangeState> {
  return post("/suture", {
    east_km: eastKm,
    north_km: northKm,
    prev_east_km: prevEastKm ?? null,
    prev_north_km: prevNorthKm ?? null,
  });
}

// Download the server's current range as a `.mbrange` file.
export async function downloadRange(): Promise<void> {
  const response = await fetch(`${base()}/save`);
  if (!response.ok) {
    const text = await response.text();
    throw new Error(text || `HTTP ${response.status}`);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  const filename = match?.[1] ?? "range.mbrange.npz";
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

// Upload a `.mbrange` file to replace the server's current range.
export function loadRangeFile(file: File): Promise<RangeState> {
  return fetch(`${base()}/load`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  }).then(asJson<RangeState>);
}

export interface BloomCollision {
  lat_deg: number;
  lon_deg: number;
  closing_mm_per_yr: number;
  continental: boolean;
  plate_a: number;
  plate_b: number;
}

export interface BloomPreview {
  seed: number;
  elapsed_years: number;
  plate_count: number;
  surface_gravity_m_s2: number;
  collision_count: number;
  continental_collision_count: number;
  collisions: BloomCollision[];
}

export function bloomMapUrl(): string {
  return `${base()}/bloom/map?t=${Date.now()}`;
}

export function loadBloomFile(file: File): Promise<BloomPreview> {
  return fetch(`${base()}/bloom/load`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  }).then(asJson<BloomPreview>);
}

export function seedRangeFromBloom(latDeg: number, lonDeg: number, resolutionM: number): Promise<RangeState> {
  return post("/bloom/seed", { lat_deg: latDeg, lon_deg: lonDeg, resolution_m: resolutionM });
}
