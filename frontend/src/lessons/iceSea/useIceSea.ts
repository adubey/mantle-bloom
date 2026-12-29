import { useEffect, useState } from "react";
import { API_BASE } from "../../api";
import { parsePair, type Pair } from "./iceSeaModel";

export type LoadPair = (signal: AbortSignal, fresh: boolean) => Promise<Pair>;

const loadPair: LoadPair = async (signal, fresh) => {
  const response = await fetch(`${API_BASE}/public/lessons/ice-sea`, {
    signal, cache: fresh ? "reload" : "no-cache",
  });
  if (!response.ok) throw new Error(String(response.status));
  return parsePair(await response.json());
};

export function useIceSea(load = loadPair) {
  const [attempt, setAttempt] = useState(0);
  const [data, setData] = useState<Pair | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    load(signal, attempt > 0).then(
      (pair) => { if (!signal.aborted) setData(pair); },
      () => { if (!signal.aborted) setFailed(true); },
    );
    return () => controller.abort();
  }, [attempt, load]);
  return { data, failed, retry: () => { setFailed(false); setAttempt((n) => n + 1); } };
}
