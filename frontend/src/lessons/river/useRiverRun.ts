// Asks the server for the river after an outlet change; the latest slider value wins (#1217).
// Runs are cached for the life of the page, and the server keeps nothing per student (#1229).

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import type { RiverRun } from "./riverModel";

export interface RiverApi {
  run(changeM: number): Promise<RiverRun>;
}

// Answers are cached by the browser for an hour; bump this when the response's shape changes so a
// page never meets an older cached copy of it.
const RESPONSE_VERSION = 13;

interface RiverBody {
  change_m: number; step_years: number; distance_km: number[]; frames: number[][]; lake_depth_m: number[];
  carve_along: number[]; lake_along: number[][]; images: string[]; cut_overlays: string[];
}

// A cached or older answer may lack a field the page needs.
function isComplete(body: Partial<RiverBody>): body is RiverBody {
  return [body.distance_km, body.frames, body.lake_depth_m, body.carve_along, body.lake_along, body.images, body.cut_overlays]
    .every(Array.isArray);
}

async function fetchBody(changeM: number, cache: RequestCache): Promise<Partial<RiverBody>> {
  const res = await fetch(`${API_BASE}/public/lessons/river?change=${changeM}&v=${RESPONSE_VERSION}`, { cache });
  if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
  return (await res.json()) as Partial<RiverBody>;
}

export const riverApi: RiverApi = {
  async run(changeM) {
    let body = await fetchBody(changeM, "default");
    // Ask again past the browser's cache once, in case an out-of-date answer was kept.
    if (!isComplete(body)) body = await fetchBody(changeM, "reload");
    if (!isComplete(body)) throw new Error(t("error.incomplete"));
    return {
      changeM: body.change_m, stepYears: body.step_years, distanceKm: body.distance_km,
      frames: body.frames, lakeDepthM: body.lake_depth_m, lakeAlong: body.lake_along, carveAlong: body.carve_along,
      imageUrls: body.images.map((b64) => `data:image/jpeg;base64,${b64}`),
      cutOverlayUrls: body.cut_overlays.map((b64) => `data:image/png;base64,${b64}`),
    };
  },
};

// Outlet changes fetched in the background while the student reads the introduction, in this order, so a
// slider move in the lesson finds its run ready. The raised-dome runs are fetched only if asked for.
export const WARM_CHANGES = [0, -500, -100, -200, -300, -400];

export interface RiverView {
  // Where the slider is. `run` is for that value once it has arrived.
  changeM: number;
  setChange: (changeM: number) => void;
  run: RiverRun | null;
  // What to draw: the run for the slider's value, else the last run that was drawn, so the picture never
  // jumps back to the unchanged river while a new run is on its way.
  shown: RiverRun | null;
  // The run with no change, which every comparison is measured against.
  still: RiverRun | null;
  // Outlet changes the student has seen a run for.
  visited: Set<number>;
  // How many of the warm-up runs have arrived, out of how many.
  warmed: number;
  warmTotal: number;
  busy: boolean;
  error: string | null;
  retry: () => void;
}

export function useRiverRun(api: RiverApi = riverApi, warm: number[] = WARM_CHANGES): RiverView {
  const [changeM, setChangeM] = useState(0);
  const [runs, setRuns] = useState<Record<number, RiverRun>>({});
  const [visited, setVisited] = useState<Set<number>>(new Set());
  const [lastShown, setLastShown] = useState<RiverRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const alive = useRef(true);
  const inflight = useRef(new Map<number, Promise<RiverRun>>());
  const known = useRef(runs);
  known.current = runs;

  // One request per outlet change at a time, whoever asks: the warm-up or the slider.
  const load = useCallback((changeValue: number): Promise<RiverRun> => {
    let pending = inflight.current.get(changeValue);
    if (!pending) {
      pending = api.run(changeValue).then((got) => {
        if (alive.current) setRuns((prev) => ({ ...prev, [got.changeM]: got }));
        return got;
      });
      pending.catch(() => inflight.current.delete(changeValue));
      inflight.current.set(changeValue, pending);
    }
    return pending;
  }, [api]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // The slider's value.
  useEffect(() => {
    if (known.current[changeM] !== undefined) return;
    setError(null);
    load(changeM).catch((err) => {
      if (alive.current) setError(String(err));
    });
  }, [changeM, attempt, load]);

  // The warm-up, one run after another so the server is not asked for them all at once.
  useEffect(() => {
    let live = true;
    void (async () => {
      for (const value of warm) {
        if (!live || !alive.current) return;
        if (known.current[value] !== undefined) continue;
        try {
          await load(value);
        } catch (err) {
          if (live && alive.current) setError(String(err));
          return;
        }
      }
    })();
    return () => {
      live = false;
    };
  }, [warm, attempt, load]);

  const run = runs[changeM] ?? null;
  useEffect(() => {
    if (!run) return;
    setLastShown(run);
    setVisited((prev) => (prev.has(changeM) ? prev : new Set(prev).add(changeM)));
  }, [run, changeM]);

  const retry = useCallback(() => {
    inflight.current.clear();
    setError(null);
    setAttempt((n) => n + 1);
  }, []);
  return {
    changeM, setChange: setChangeM, run, shown: run ?? lastShown ?? runs[0] ?? null, still: runs[0] ?? null, visited,
    warmed: warm.filter((value) => runs[value] !== undefined).length, warmTotal: warm.length,
    busy: run === null && error === null, error, retry,
  };
}
