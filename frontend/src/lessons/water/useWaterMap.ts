// Asks the server for the water lesson's prepared map (#1220) once, while the student reads the opening screen. The map is
// an extra: a lesson whose map did not load (or is from another dataset than the numbers) goes on without it.

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import { parseMapBody, type WaterMapData } from "./mapModel";

export interface WaterMapApi {
  map(signal?: AbortSignal): Promise<WaterMapData>;
}

// Answers are cached by the browser for an hour; bump this when the map's shape changes.
const RESPONSE_VERSION = 1;

export const waterMapApi: WaterMapApi = {
  async map(signal) {
    const res = await fetch(`${API_BASE}/public/lessons/water/map?planet=earth&v=${RESPONSE_VERSION}`, { signal });
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    const parsed = parseMapBody(await res.json().catch(() => null));
    if (!parsed) throw new Error(t("error.incomplete"));
    return parsed;
  },
};

export interface WaterMapView {
  map: WaterMapData | null;
  // True once a request has failed and none is on its way.
  failed: boolean;
  retry: () => void;
}

export function useWaterMap(api: WaterMapApi = waterMapApi): WaterMapView {
  const [map, setMap] = useState<WaterMapData | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    setFailed(false);
    api.map(abort.signal).then(
      (loaded) => { if (!abort.signal.aborted) setMap(loaded); },
      () => { if (!abort.signal.aborted) setFailed(true); },
    );
    return () => abort.abort();
  }, [api, attempt]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { map, failed, retry };
}
