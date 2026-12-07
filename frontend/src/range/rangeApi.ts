// Client for the mountain-range routes (backend/app/range_api.py).

import { API_BASE } from "../api";
import { asArrayBuffer, asJson } from "../apiResponse";
import { decodeRangeFrame, type RangeFrame } from "./rangeFrame";

export interface RangeControls {
  convergence_mm_per_yr: number;
  wind_from_deg: number;
  rainfall_m_per_yr: number;
  temperature_offset_c: number;
  latitude_deg: number;
}

export const DEFAULT_CONTROLS: RangeControls = {
  convergence_mm_per_yr: 20,
  wind_from_deg: 200,
  rainfall_m_per_yr: 1,
  temperature_offset_c: 0,
  latitude_deg: 32,
};

export interface RangeState {
  n: number;
  dx_m: number;
  years: number;
  max_elevation_m: number;
  mean_elevation_m: number;
  ice_area_km2: number;
  max_discharge_m3s: number;
  wedge_width_km: number;
  shortening_km: number;
  sediment_out_km3: number;
  controls: RangeControls;
  suture_km: number[];
}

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
export async function fetchRangeState(): Promise<RangeState | null> {
  const response = await fetch(`${base()}/state`);
  if (response.status === 404) return null;
  return asJson<RangeState>(response);
}

export function fetchRangeFrame(): Promise<RangeFrame> {
  return fetch(`${base()}/frame`).then(asArrayBuffer).then(decodeRangeFrame);
}
