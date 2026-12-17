// Asks the server for the range's rain under each wind (#1221). There are two answers, both fetched while the
// student reads the introduction; the server keeps nothing per student (#1229).

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import { WIND_SOUTH, WINDS, type RainRun, type WindFrom } from "./rainShadowModel";

export interface RainApi {
  run(windFrom: WindFrom): Promise<RainRun>;
}

// Answers are cached by the browser for an hour; bump this when the response's shape changes.
const RESPONSE_VERSION = 2;

interface RainBody {
  wind_from_deg: WindFrom; distance_km: number[]; height_m: number[]; rain_mm_per_yr: number[];
  upwind_mm_per_yr: number; lee_mm_per_yr: number; upwind_side: "left" | "right"; rain_ramp: { mm_per_yr: number; rgb: [number, number, number] }[];
  image_base64: string; relief_base64: string;
}

function isComplete(body: Partial<RainBody>): body is RainBody {
  return [body.distance_km, body.height_m, body.rain_mm_per_yr, body.rain_ramp].every(Array.isArray)
    && typeof body.image_base64 === "string" && typeof body.relief_base64 === "string"
    && (body.upwind_side === "left" || body.upwind_side === "right")
    && typeof body.upwind_mm_per_yr === "number" && typeof body.lee_mm_per_yr === "number";
}

async function fetchBody(windFrom: WindFrom, cache: RequestCache): Promise<Partial<RainBody>> {
  const res = await fetch(`${API_BASE}/public/lessons/rain-shadow?wind_from=${windFrom}&v=${RESPONSE_VERSION}`, { cache });
  if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
  return (await res.json()) as Partial<RainBody>;
}

export const rainApi: RainApi = {
  async run(windFrom) {
    let body = await fetchBody(windFrom, "default");
    // Ask again past the browser's cache once, in case an out-of-date answer was kept.
    if (!isComplete(body)) body = await fetchBody(windFrom, "reload");
    if (!isComplete(body)) throw new Error(t("error.incomplete"));
    return {
      windFrom: body.wind_from_deg, distanceKm: body.distance_km, heightM: body.height_m, rainMm: body.rain_mm_per_yr,
      upwindMm: body.upwind_mm_per_yr, leeMm: body.lee_mm_per_yr, upwindSide: body.upwind_side,
      ramp: body.rain_ramp.map((s) => ({ mmPerYr: s.mm_per_yr, rgb: s.rgb })),
      mapUrl: `data:image/jpeg;base64,${body.image_base64}`, reliefUrl: `data:image/jpeg;base64,${body.relief_base64}`,
    };
  },
};

export interface RainView {
  // Where the wind blows from. `run` is the answer for it once it has arrived.
  windFrom: WindFrom;
  setWind: (windFrom: WindFrom) => void;
  run: RainRun | null;
  // What to draw: the answer for the current wind, else the last one drawn, so the picture never blanks.
  shown: RainRun | null;
  // Every answer that has arrived, in WINDS order, and the winds the student has looked at.
  runs: RainRun[];
  visited: Set<WindFrom>;
  busy: boolean;
  error: string | null;
  retry: () => void;
}

export function useRainShadow(api: RainApi = rainApi): RainView {
  const [windFrom, setWind] = useState<WindFrom>(WIND_SOUTH);
  const [byWind, setByWind] = useState<Partial<Record<WindFrom, RainRun>>>({});
  const [visited, setVisited] = useState<Set<WindFrom>>(new Set());
  const [lastShown, setLastShown] = useState<RainRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const alive = useRef(true);
  const inflight = useRef(new Map<WindFrom, Promise<RainRun>>());
  const known = useRef(byWind);
  known.current = byWind;

  // One request per wind at a time, whoever asks: the warm-up or the student's choice.
  const load = useCallback((wind: WindFrom): Promise<RainRun> => {
    let pending = inflight.current.get(wind);
    if (!pending) {
      pending = api.run(wind).then((got) => {
        if (alive.current) setByWind((prev) => ({ ...prev, [wind]: got }));
        return got;
      });
      pending.catch(() => inflight.current.delete(wind));
      inflight.current.set(wind, pending);
    }
    return pending;
  }, [api]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // The warm-up: the south wind first, then the north, one after the other.
  useEffect(() => {
    let live = true;
    void (async () => {
      for (const wind of WINDS) {
        if (!live || !alive.current) return;
        if (known.current[wind] !== undefined) continue;
        try {
          await load(wind);
        } catch (err) {
          if (live && alive.current) setError(String(err));
          return;
        }
      }
      if (live && alive.current) setError(null);
    })();
    return () => {
      live = false;
    };
  }, [attempt, load]);

  // The student's own choice is asked for at once, not queued behind the warm-up.
  useEffect(() => {
    if (known.current[windFrom] !== undefined) return;
    load(windFrom).catch((err) => {
      if (alive.current) setError(String(err));
    });
  }, [windFrom, attempt, load]);

  const run = byWind[windFrom] ?? null;
  useEffect(() => {
    if (!run) return;
    setLastShown(run);
    setVisited((prev) => (prev.has(windFrom) ? prev : new Set(prev).add(windFrom)));
  }, [run, windFrom]);

  const retry = useCallback(() => {
    inflight.current.clear();
    setError(null);
    setAttempt((n) => n + 1);
  }, []);
  const runs = WINDS.flatMap((w) => (byWind[w] ? [byWind[w] as RainRun] : []));
  return { windFrom, setWind, run, shown: run ?? lastShown, runs, visited, busy: run === null && error === null, error, retry };
}
