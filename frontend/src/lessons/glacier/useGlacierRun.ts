// Fetches glacier runs from /public/lessons/glacier; the latest slider value wins (#1249).
// Runs are cached for the life of the page, and the server keeps nothing per student.

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import type { GlacierRun } from "./glacierModel";

export interface GlacierApi {
  run(tempOffsetC: number): Promise<GlacierRun>;
  runCustom(bedM: number[], tempOffsetC: number): Promise<GlacierRun>;
}

const RESPONSE_VERSION = 1;

interface GlacierBody {
  temp_offset_c: number;
  step_years: number;
  distance_km: number[];
  bed_m: number[];
  snowline_m: number;
  baseline_snowline_m: number;
  ice_frames: number[][];
  length_km: number[];
  images: string[];
}

function isComplete(body: Partial<GlacierBody>): body is GlacierBody {
  return (
    typeof body.temp_offset_c === "number" &&
    typeof body.step_years === "number" &&
    typeof body.snowline_m === "number" &&
    typeof body.baseline_snowline_m === "number" &&
    [body.distance_km, body.bed_m, body.ice_frames, body.length_km, body.images].every(Array.isArray)
  );
}

async function fetchBody(tempOffsetC: number, cache: RequestCache): Promise<Partial<GlacierBody>> {
  const res = await fetch(`${API_BASE}/public/lessons/glacier?temp=${tempOffsetC}&v=${RESPONSE_VERSION}`, { cache });
  if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
  return (await res.json()) as Partial<GlacierBody>;
}

export const glacierApi: GlacierApi = {
  async run(tempOffsetC) {
    let body = await fetchBody(tempOffsetC, "default");
    if (!isComplete(body)) body = await fetchBody(tempOffsetC, "reload");
    if (!isComplete(body)) throw new Error(t("error.incomplete"));
    return {
      tempOffsetC: body.temp_offset_c,
      stepYears: body.step_years,
      distanceKm: body.distance_km,
      bedM: body.bed_m,
      snowlineM: body.snowline_m,
      baselineSnowlineM: body.baseline_snowline_m,
      iceFrames: body.ice_frames,
      lengthKm: body.length_km,
      imageUrls: body.images.map((b64) => `data:image/jpeg;base64,${b64}`),
    };
  },
  async runCustom(bedM, tempOffsetC) {
    const res = await fetch(`${API_BASE}/public/lessons/glacier/custom`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bed_m: bedM, temp_offset_c: tempOffsetC }),
    });
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    const body = (await res.json()) as Partial<GlacierBody>;
    if (
      typeof body.temp_offset_c !== "number" ||
      typeof body.step_years !== "number" ||
      typeof body.snowline_m !== "number" ||
      typeof body.baseline_snowline_m !== "number" ||
      ![body.distance_km, body.bed_m, body.ice_frames, body.length_km, body.images].every(Array.isArray)
    ) {
      throw new Error(t("error.incomplete"));
    }
    return {
      tempOffsetC: body.temp_offset_c,
      stepYears: body.step_years,
      distanceKm: body.distance_km as number[],
      bedM: body.bed_m as number[],
      snowlineM: body.snowline_m,
      baselineSnowlineM: body.baseline_snowline_m,
      iceFrames: body.ice_frames as number[][],
      lengthKm: body.length_km as number[],
      imageUrls: (body.images as string[]).map((b64) => `data:image/jpeg;base64,${b64}`),
    };
  },
};

// Warmed one at a time while the student reads the intro and early steps.
export const WARM_TEMPS = [0, 2, -2, 4, -4];

export interface GlacierView {
  tempOffsetC: number;
  setTemp: (tempOffsetC: number) => void;
  run: GlacierRun | null;
  shown: GlacierRun | null;
  baseline: GlacierRun | null;
  visited: Set<number>;
  busy: boolean;
  error: string | null;
  retry: () => void;
}

export function useGlacierRun(api: GlacierApi = glacierApi, warm: number[] = WARM_TEMPS): GlacierView {
  const [tempOffsetC, setTempOffsetC] = useState(0);
  const [runs, setRuns] = useState<Record<number, GlacierRun>>({});
  const [visited, setVisited] = useState<Set<number>>(new Set());
  const [lastShown, setLastShown] = useState<GlacierRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const alive = useRef(true);
  const inflight = useRef(new Map<number, Promise<GlacierRun>>());
  const known = useRef(runs);
  known.current = runs;

  const load = useCallback((tempValue: number): Promise<GlacierRun> => {
    let pending = inflight.current.get(tempValue);
    if (!pending) {
      pending = api.run(tempValue).then((got) => {
        if (alive.current) setRuns((prev) => ({ ...prev, [got.tempOffsetC]: got }));
        return got;
      });
      pending.catch(() => inflight.current.delete(tempValue));
      inflight.current.set(tempValue, pending);
    }
    return pending;
  }, [api]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  useEffect(() => {
    if (known.current[tempOffsetC] !== undefined) return;
    setError(null);
    load(tempOffsetC).catch((err) => {
      if (alive.current) setError(String(err));
    });
  }, [tempOffsetC, attempt, load]);

  useEffect(() => {
    let live = true;
    void (async () => {
      for (const value of warm) {
        if (!live || !alive.current) return;
        if (known.current[value] !== undefined) continue;
        try {
          await load(value);
        } catch {
          return;
        }
      }
    })();
    return () => {
      live = false;
    };
  }, [attempt, load, warm]);

  const run = runs[tempOffsetC] ?? null;
  useEffect(() => {
    if (!run) return;
    setLastShown(run);
    setVisited((prev) => (prev.has(run.tempOffsetC) ? prev : new Set(prev).add(run.tempOffsetC)));
  }, [run]);

  return {
    tempOffsetC,
    setTemp: setTempOffsetC,
    run,
    shown: run ?? lastShown,
    baseline: runs[0] ?? null,
    visited,
    busy: run === null && error === null,
    error,
    retry: () => setAttempt((a) => a + 1),
  };
}
