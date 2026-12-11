// Asks the server for the river after an outlet change; the latest slider value wins (#1217).
// Runs are cached for the life of the page, and the server keeps nothing per student (#1229).

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import type { RiverRun } from "./riverModel";

export interface RiverApi {
  run(changeM: number): Promise<RiverRun>;
}

// Answers are cached by the browser for an hour; bump this when the response's shape changes so a
// page never meets an older cached copy of it.
const RESPONSE_VERSION = 5;

export const riverApi: RiverApi = {
  async run(changeM) {
    const res = await fetch(`${API_BASE}/public/lessons/river?change=${changeM}&v=${RESPONSE_VERSION}`);
    if (!res.ok) throw new Error(`The lesson server answered ${res.status}.`);
    const body = (await res.json()) as {
      change_m: number; step_years: number; distance_km: number[]; frames: number[][]; lake_depth_m: number[]; carve_along: number[]; lake_along: number[][]; images: string[]; cut_overlays: string[];
    };
    return {
      changeM: body.change_m, stepYears: body.step_years, distanceKm: body.distance_km,
      frames: body.frames, lakeDepthM: body.lake_depth_m, lakeAlong: body.lake_along, carveAlong: body.carve_along,
      imageUrls: body.images.map((b64) => `data:image/jpeg;base64,${b64}`),
      cutOverlayUrls: body.cut_overlays.map((b64) => `data:image/png;base64,${b64}`),
    };
  },
};

export interface RiverView {
  // Where the slider is. `run` is for the level the server last answered for.
  changeM: number;
  setChange: (changeM: number) => void;
  // The run for the slider's value once it has arrived, else null.
  run: RiverRun | null;
  // The run with no change, which every comparison is measured against.
  still: RiverRun | null;
  // Outlet changes the student has seen a run for.
  visited: Set<number>;
  busy: boolean;
  error: string | null;
  retry: () => void;
}

export function useRiverRun(api: RiverApi = riverApi): RiverView {
  const [changeM, setChangeM] = useState(0);
  const [runs, setRuns] = useState<Record<number, RiverRun>>({});
  const [visited, setVisited] = useState<Set<number>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  const known = useRef(runs);
  known.current = runs;

  // The slider's value and, until we have it, the unchanged river.
  useEffect(() => {
    let live = true;
    const wanted = [changeM, 0].filter((c, i, all) => all.indexOf(c) === i && known.current[c] === undefined);
    if (wanted.length === 0) return;
    setError(null);
    Promise.all(wanted.map((c) => api.run(c)))
      .then((got) => {
        if (!live) return;
        setRuns((prev) => ({ ...prev, ...Object.fromEntries(got.map((r) => [r.changeM, r])) }));
      })
      .catch((err) => {
        if (live) setError(String(err));
      });
    return () => {
      live = false;
    };
  }, [api, changeM, attempt]);

  const run = runs[changeM] ?? null;
  useEffect(() => {
    if (run) setVisited((prev) => (prev.has(changeM) ? prev : new Set(prev).add(changeM)));
  }, [run, changeM]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return {
    changeM, setChange: setChangeM, run, still: runs[0] ?? null, visited,
    busy: run === null && error === null, error, retry,
  };
}
