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

// One dab of the elevation-lowering brush; the server edits the range it steps from.
export function lowerRange(eastKm: number, northKm: number, radiusKm: number, depthM: number): Promise<RangeState> {
  return post("/lower", { east_km: eastKm, north_km: northKm, radius_km: radiusKm, depth_m: depthM });
}
