// Asks the server for the water lesson's prepared answers (#1220). Today's sunlight is asked for at once, the
// guided setting second, and any other setting only when the student selects it. One request per setting at a
// time, whoever asks. The server keeps nothing per student (#1229).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import { warmInOrder } from "../warmUp";
import { DEFAULT_PLANET, nearestStop, parseWaterBody, sameDataset, type WaterPlanet, type WaterRun } from "./waterModel";

export interface WaterApi {
  // `fresh` asks past the browser's cache, which a run that met a different dataset needs: the cached answers are what
  // disagreed.
  // `planet` is the prepared planet the answer is for (Earth when left out).
  run(sunlight: number, signal?: AbortSignal, fresh?: boolean, planet?: WaterPlanet): Promise<WaterRun>;
}

// Answers are cached by the browser for an hour; bump this when the response's shape changes so a page never meets
// an older cached copy of it.
const RESPONSE_VERSION = 2;

// The answer's text, or an error for a status that is not 200. Parsing it is the caller's, so an unreadable body can be
// asked for again past the cache like any other answer the page cannot use.
async function fetchBody(sunlight: number, planet: WaterPlanet, cache: RequestCache, signal?: AbortSignal): Promise<Response> {
  const res = await fetch(`${API_BASE}/public/lessons/water?planet=${planet}&sunlight=${sunlight}&v=${RESPONSE_VERSION}`, { cache, signal });
  if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
  return res;
}

async function readRun(res: Response): Promise<WaterRun> {
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new Error(t("error.incomplete"));
  }
  return parseWaterBody(body);
}

export const waterApi: WaterApi = {
  async run(sunlight, signal, fresh = false, planet = DEFAULT_PLANET) {
    // A failed request (the server answering 503, 429, the network down) is reported as it is; only an answer the page
    // cannot read is asked for again, because that is what an out-of-date copy kept by the browser looks like.
    const first = await fetchBody(sunlight, planet, fresh ? "reload" : "default", signal);
    try {
      return await readRun(first);
    } catch (err) {
      if (fresh || signal?.aborted) throw err;
      return readRun(await fetchBody(sunlight, planet, "reload", signal));
    }
  },
};

// Today's sunlight, then the guided change: the two the guided experiment compares. Other stops load on demand.
export const WARM_SUNLIGHT = [0, 4];

// A request that was cancelled (unmount, reload) is not a failure to tell the student about.
const isAbort = (err: unknown): boolean => err instanceof DOMException && err.name === "AbortError";
const messageOf = (err: unknown): string => String(err instanceof Error ? err.message : err);

export interface WaterView {
  // Where the selector is. `run` is the answer for that setting, and null until it has arrived.
  sunlight: number;
  setSunlight: (sunlight: number) => void;
  run: WaterRun | null;
  // What to draw: the answer for the selector, else the last one that was drawn, so the table does not blank while
  // a new setting is on its way. It is never what a result-dependent gate reads: use `run`, which is never stale.
  shown: WaterRun | null;
  // Today's sunlight, which every comparison is measured against, and the guided setting.
  baseline: WaterRun | null;
  guided: WaterRun | null;
  // How many of the warm-up settings have arrived, out of how many.
  warmed: number;
  warmTotal: number;
  busy: boolean;
  error: string | null;
  // An answer came from a different dataset than the earlier ones (the page is mid-deploy): reload to start clean.
  incompatible: boolean;
  retry: () => void;
  reload: () => void;
}

// `api` must be stable between renders (a module constant or memoised): a new object restarts the warm-up. The planet is
// fixed for the life of the hook: the lesson gives each planet its own hook (a `key`), so a request for the planet the
// student left is aborted with it and can never write into the one they chose.
export function useWater(api: WaterApi = waterApi, warmList: number[] = WARM_SUNLIGHT, planet: WaterPlanet = DEFAULT_PLANET): WaterView {
  // Compared by value, so a caller that passes a fresh array each render does not restart the warm-up.
  const warmKey = warmList.join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `warmKey` is `warmList` by value
  const warm = useMemo(() => warmList, [warmKey]);
  const [sunlight, setSunlight] = useState(warm[0] ?? 0);
  const [runs, setRuns] = useState<Record<number, WaterRun>>({});
  const [lastShown, setLastShown] = useState<WaterRun | null>(null);
  // The selector's failure and the warm-up's are kept apart: choosing another setting clears the first, and only a retry
  // or a reload clears the second, so a guided answer that failed to load is not forgotten when the student moves on.
  const [selectError, setSelectError] = useState<string | null>(null);
  const [warmError, setWarmError] = useState<string | null>(null);
  const [incompatible, setIncompatible] = useState(false);
  // A dataset that changed is always an error to show: the selector's own error is cleared when the state flips, so the
  // page must not depend on either slot still holding it.
  const error = selectError ?? warmError ?? (incompatible ? t("water.error.incompatible") : null);
  const [attempt, setAttempt] = useState(0);
  const alive = useRef(true);
  const inflight = useRef(new Map<number, Promise<WaterRun>>());
  const known = useRef(runs);
  known.current = runs;
  // The stops of the first answer accepted: which prepared setting a raw selector value will be answered with.
  const stops = useRef<number[] | null>(null);
  const keyFor = useCallback((value: number): number => (stops.current ? nearestStop(value, stops.current) : value), []);
  // The first dataset this run accepted; later answers must match it.
  const reference = useRef<WaterRun | null>(null);
  // Set once a run has met a different dataset or been reloaded: every later request skips the browser's cache.
  const fresh = useRef(false);
  const aborter = useRef(new AbortController());  // replaced on mount; aborted on unmount and reload

  // One request per setting at a time, whoever asks: the warm-up or the selector.
  const load = useCallback((requested: number): Promise<WaterRun> => {
    // Asked for a setting the server will snap: ask for the stop itself once the stops are known, so 3 and 4 share one.
    const value = stops.current ? nearestStop(requested, stops.current) : requested;
    let pending = inflight.current.get(value);
    if (!pending) {
      const signal = aborter.current.signal;
      pending = api.run(value, signal, fresh.current, planet).then((got) => {
        // A request from before a reload or an unmount must not write into the run that replaced it.
        if (signal.aborted) throw new DOMException("aborted", "AbortError");
        // An answer for another planet than the one asked for (a stale or mixed-up copy) is not this planet's numbers.
        if (got.planet !== planet) throw new Error(t("error.incomplete"));
        // The server answers with the prepared stop nearest the one asked for. An answer for any other stop must not
        // satisfy this one: it would put another setting's numbers under today's name.
        if (got.sunlight !== nearestStop(value, got.stops)) throw new Error(t("error.incomplete"));
        if (reference.current === null) {
          reference.current = got;
          stops.current = got.stops;
        }
        if (!sameDataset(reference.current.dataset, got.dataset)) {
          fresh.current = true;
          if (alive.current) setIncompatible(true);
          throw new Error(t("water.error.incompatible"));
        }
        // Keyed by the stop the answer is for.
        if (alive.current) setRuns((prev) => ({ ...prev, [got.sunlight]: got }));
        return got;
      });
      const mine = pending;
      pending.catch(() => {
        // Only forget this request: a retry or reload may already have put a newer one under the same setting.
        if (inflight.current.get(value) === mine) inflight.current.delete(value);
      });
      inflight.current.set(value, pending);
    }
    return pending;
  }, [api, planet]);

  useEffect(() => {
    alive.current = true;
    // A fresh controller on every mount, so a remount (React's strict mode runs effects twice) is not born aborted.
    const controller = new AbortController();
    aborter.current = controller;
    const requests = inflight.current;
    return () => {
      alive.current = false;
      controller.abort();
      // Requests started under this controller are aborted and must not be handed to a remounted page.
      requests.clear();
    };
  }, []);

  // The selector's setting.
  useEffect(() => {
    setSelectError(null);
    if (known.current[keyFor(sunlight)] !== undefined || incompatible) return;
    load(sunlight).catch((err) => {
      if (alive.current && !isAbort(err)) setSelectError(messageOf(err));
    });
  }, [sunlight, attempt, load, incompatible, keyFor]);

  // The warm-up, one setting after another, stopping at the first error.
  useEffect(() => {
    if (incompatible) return; // a retry in that state would only ask for answers that are refused
    let live = true;
    void warmInOrder(warm, () => !live || !alive.current, (value) => known.current[keyFor(value)] !== undefined, load).then((failed) => {
      if (failed && live && alive.current && !isAbort(failed.error)) setWarmError(messageOf(failed.error));
    });
    return () => {
      live = false;
    };
  }, [warm, attempt, load, keyFor, incompatible]);

  const run = runs[keyFor(sunlight)] ?? null;
  useEffect(() => {
    if (run) setLastShown(run);
  }, [run]);

  // Tries again what failed. A request still in flight is kept (a stalled one is replaced only by `reload`), and in the
  // incompatible state only `reload` helps, so a page offers that and not this.
  const retry = useCallback(() => {
    // The requests still in flight are kept (a second one for the same setting would break "one at a time");
    // the ones that failed removed themselves.
    setSelectError(null);
    setWarmError(null);
    setAttempt((n) => n + 1);
  }, []);
  // A clean start: forget every answer and the dataset they came from.
  const reload = useCallback(() => {
    aborter.current.abort();
    aborter.current = new AbortController();
    inflight.current.clear();
    fresh.current = true;
    reference.current = null;
    known.current = {};
    setRuns({});
    setLastShown(null);
    setSelectError(null);
    setWarmError(null);
    stops.current = null;
    // Back to today's sunlight too: the selector must not stay on a changed setting the restarted lesson has not asked for.
    setSunlight(warm[0] ?? 0);
    setIncompatible(false);
    setAttempt((n) => n + 1);
  }, [warm]);

  const baseline = runs[keyFor(warm[0] ?? 0)] ?? null;
  const guided = warm.length > 1 ? runs[keyFor(warm[1])] ?? null : null;
  return {
    sunlight, setSunlight, run, shown: run ?? lastShown ?? baseline, baseline, guided,
    warmed: warm.filter((value) => runs[keyFor(value)] !== undefined).length, warmTotal: warm.length,
    busy: run === null && selectError === null && !incompatible, error, incompatible, retry, reload,
  };
}
