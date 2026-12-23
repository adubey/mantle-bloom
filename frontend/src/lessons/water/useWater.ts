// Asks the server for the water lesson's prepared answers (#1220). Today's sunlight is asked for at once, the
// guided setting second, and any other setting only when the student selects it. One request per setting at a
// time, whoever asks. The server keeps nothing per student (#1229).

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import { warmInOrder } from "../warmUp";
import { parseWaterBody, sameDataset, type WaterRun } from "./waterModel";

export interface WaterApi {
  run(sunlight: number, signal?: AbortSignal): Promise<WaterRun>;
}

// Answers are cached by the browser for an hour; bump this when the response's shape changes so a page never meets
// an older cached copy of it.
const RESPONSE_VERSION = 1;

async function fetchBody(sunlight: number, cache: RequestCache, signal?: AbortSignal): Promise<unknown> {
  const res = await fetch(`${API_BASE}/public/lessons/water?sunlight=${sunlight}&v=${RESPONSE_VERSION}`, { cache, signal });
  if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
  return res.json();
}

export const waterApi: WaterApi = {
  async run(sunlight, signal) {
    try {
      return parseWaterBody(await fetchBody(sunlight, "default", signal));
    } catch (err) {
      if (signal?.aborted) throw err;
      // An out-of-date answer may have been kept by the browser: ask once more past its cache.
      return parseWaterBody(await fetchBody(sunlight, "reload", signal));
    }
  },
};

// Today's sunlight, then the guided change: the two the guided experiment compares. Other stops load on demand.
export const WARM_SUNLIGHT = [0, 4];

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

export function useWater(api: WaterApi = waterApi, warmList: number[] = WARM_SUNLIGHT): WaterView {
  // Compared by value, so a caller that passes a fresh array each render does not restart the warm-up.
  const warmKey = warmList.join(",");
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `warmKey` is `warmList` by value
  const warm = useMemo(() => warmList, [warmKey]);
  const [sunlight, setSunlight] = useState(warm[0] ?? 0);
  const [runs, setRuns] = useState<Record<number, WaterRun>>({});
  const [lastShown, setLastShown] = useState<WaterRun | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [incompatible, setIncompatible] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const alive = useRef(true);
  const inflight = useRef(new Map<number, Promise<WaterRun>>());
  const known = useRef(runs);
  known.current = runs;
  // The first dataset this run accepted; later answers must match it.
  const reference = useRef<WaterRun | null>(null);
  const aborter = useRef(new AbortController());  // replaced on mount; aborted on unmount and reload

  // One request per setting at a time, whoever asks: the warm-up or the selector.
  const load = useCallback((value: number): Promise<WaterRun> => {
    let pending = inflight.current.get(value);
    if (!pending) {
      const signal = aborter.current.signal;
      pending = api.run(value, signal).then((got) => {
        // An answer for another setting than the one asked for must not satisfy this one.
        if (got.sunlight !== value) throw new Error(t("error.incomplete"));
        if (reference.current === null) reference.current = got;
        if (!sameDataset(reference.current.dataset, got.dataset)) {
          if (alive.current) setIncompatible(true);
          throw new Error(t("water.error.incompatible"));
        }
        // Keyed by the setting that was asked for, which is the one the server snapped it to.
        if (alive.current) setRuns((prev) => ({ ...prev, [value]: got }));
        return got;
      });
      pending.catch(() => inflight.current.delete(value));
      inflight.current.set(value, pending);
    }
    return pending;
  }, [api]);

  useEffect(() => {
    alive.current = true;
    // A fresh controller on every mount, so a remount (React's strict mode runs effects twice) is not born aborted.
    const controller = new AbortController();
    aborter.current = controller;
    return () => {
      alive.current = false;
      controller.abort();
    };
  }, []);

  // The selector's setting.
  useEffect(() => {
    if (known.current[sunlight] !== undefined || incompatible) return;
    setError(null);
    load(sunlight).catch((err) => {
      if (alive.current) setError(String(err instanceof Error ? err.message : err));
    });
  }, [sunlight, attempt, load, incompatible]);

  // The warm-up, one setting after another, stopping at the first error.
  useEffect(() => {
    let live = true;
    void warmInOrder(warm, () => !live || !alive.current, (value) => known.current[value] !== undefined, load).then((failed) => {
      if (failed) setError(String(failed.error instanceof Error ? failed.error.message : failed.error));
    });
    return () => {
      live = false;
    };
  }, [warm, attempt, load]);

  const run = runs[sunlight] ?? null;
  useEffect(() => {
    if (run) setLastShown(run);
  }, [run]);

  const retry = useCallback(() => {
    inflight.current.clear();
    setError(null);
    setAttempt((n) => n + 1);
  }, []);
  // A clean start: forget every answer and the dataset they came from.
  const reload = useCallback(() => {
    aborter.current.abort();
    aborter.current = new AbortController();
    inflight.current.clear();
    reference.current = null;
    known.current = {};
    setRuns({});
    setLastShown(null);
    setError(null);
    setIncompatible(false);
    setAttempt((n) => n + 1);
  }, []);

  const baseline = runs[warm[0] ?? 0] ?? null;
  const guided = runs[warm[1] ?? 0] ?? null;
  return {
    sunlight, setSunlight, run, shown: run ?? lastShown ?? baseline, baseline, guided,
    warmed: warm.filter((value) => runs[value] !== undefined).length, warmTotal: warm.length,
    busy: run === null && error === null && !incompatible, error, incompatible, retry, reload,
  };
}
