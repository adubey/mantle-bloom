// Asks the server for the melting lesson's prepared sections once, while the student reads the opening screen (#1219).

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../../api";
import { parseMelting, type MeltingData } from "./meltingModel";

export interface MeltingApi {
  // `fresh` skips the browser's cache, for a dataset whose picture no longer exists.
  load(signal?: AbortSignal, fresh?: boolean): Promise<MeltingData>;
}

export const meltingApi: MeltingApi = {
  async load(signal, fresh) {
    const res = await fetch(`${API_BASE}/public/lessons/melting`, { signal, ...(fresh ? { cache: "reload" as const } : {}) });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return parseMelting(await res.json());
  },
};

export interface MeltingView {
  data: MeltingData | null;
  failed: boolean;
  retry: () => void;
  // Asks again, past the cache.
  reload: () => void;
}

export function useMelting(api: MeltingApi = meltingApi): MeltingView {
  const [data, setData] = useState<MeltingData | null>(null);
  const [failed, setFailed] = useState(false);
  const [request, setRequest] = useState({ n: 0, fresh: false });

  useEffect(() => {
    const controller = new AbortController();
    setFailed(false);
    api.load(controller.signal, request.fresh).then(
      (next) => { if (!controller.signal.aborted) setData(next); },
      () => { if (!controller.signal.aborted) setFailed(true); },
    );
    return () => controller.abort();
  }, [api, request]);

  const retry = useCallback(() => setRequest((r) => ({ n: r.n + 1, fresh: false })), []);
  const reload = useCallback(() => setRequest((r) => ({ n: r.n + 1, fresh: true })), []);
  return { data, failed, retry, reload };
}
