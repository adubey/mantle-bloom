// Asks the server for the water lesson's prepared map (#1220) once, while the student reads the opening screen. The map is
// an extra: a lesson whose map did not load (or is from another dataset than the numbers) goes on without it.

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import { parseMapBody, type WaterMapData } from "./mapModel";
import { DEFAULT_PLANET, type WaterPlanet } from "./waterModel";

export interface WaterMapApi {
  // `fresh` asks past the browser's cache, for a retry: the cached map may be the old one a new deploy replaced.
  map(signal?: AbortSignal, fresh?: boolean, planet?: WaterPlanet): Promise<WaterMapData>;
}

// Answers are cached by the browser for an hour; bump this when the map's shape changes. It is also the version
// `parseMapBody` accepts (`lesson_water_map_format.MAP_VERSION` on the server): a server that moves on leaves the lesson
// running without a map, by design.
const RESPONSE_VERSION = 1;

export const waterMapApi: WaterMapApi = {
  async map(signal, fresh, planet = DEFAULT_PLANET) {
    const res = await fetch(`${API_BASE}/public/lessons/water/map?planet=${planet}&v=${RESPONSE_VERSION}`, { signal, ...(fresh ? { cache: "reload" as const } : {}) });
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    const parsed = parseMapBody(await res.json().catch(() => null));
    if (!parsed || parsed.planet !== planet) throw new Error(t("error.incomplete"));
    return parsed;
  },
};

export interface WaterMapView {
  map: WaterMapData | null;
  // True once a request has failed and none is on its way.
  failed: boolean;
  retry: () => void;
}

// The planet is fixed for the life of the hook (see `useWater`).
export function useWaterMap(api: WaterMapApi = waterMapApi, planet: WaterPlanet = DEFAULT_PLANET): WaterMapView {
  const [map, setMap] = useState<WaterMapData | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const abort = new AbortController();
    setFailed(false);
    api.map(abort.signal, attempt > 0, planet).then(
      (loaded) => { if (!abort.signal.aborted) { if (loaded.planet === planet) setMap(loaded); else setFailed(true); } },
      () => { if (!abort.signal.aborted) setFailed(true); },
    );
    return () => abort.abort();
  }, [api, attempt, planet]);

  const retry = useCallback(() => setAttempt((n) => n + 1), []);
  return { map, failed, retry };
}
