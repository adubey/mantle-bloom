// Finds the ETOPO Earth world on the server and drives its sea level: one request in flight,
// the latest slider value always wins (#1224).

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE, fetchStats, fetchWorlds, renderWorld, updateControls } from "../../api";
import { worldBase } from "../../worldRoutes";
import { EARTH_WORLD_NAME } from "./seaLevelModel";

const MAP_WIDTH = 1100;
const MAP_HEIGHT = 611;

export type EarthState =
  | { status: "loading" }
  | { status: "missing" }
  | { status: "error"; message: string }
  | { status: "ready"; worldId: string };

export function useEarthWorld(): EarthState {
  const [state, setState] = useState<EarthState>({ status: "loading" });
  useEffect(() => {
    let cancelled = false;
    fetchWorlds().then(
      ({ worlds }) => {
        if (cancelled) return;
        const earth = worlds.find((w) => w.name === EARTH_WORLD_NAME && !w.load_error);
        setState(earth ? { status: "ready", worldId: earth.world_id } : { status: "missing" });
      },
      (err) => {
        if (!cancelled) setState({ status: "error", message: String(err) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);
  return state;
}

// What the sea-level hook needs from the server, so a test can stand in for the engine.
export interface SeaLevelApi {
  // Sets the sea level, then returns the map drawn at it and the land area the server reports.
  apply(worldId: string, levelM: number): Promise<{ imageUrl: string; landKm2: number }>;
  // Puts the shared world back to today's sea level. Must survive the page unloading.
  reset(worldId: string): Promise<void>;
}

export const engineApi: SeaLevelApi = {
  async apply(worldId, levelM) {
    await updateControls(worldId, { seaLevelM: levelM });
    const [render, stats] = await Promise.all([
      renderWorld(worldId, "eckert4", "elevation", MAP_WIDTH, MAP_HEIGHT),
      fetchStats(worldId),
    ]);
    return { imageUrl: `data:image/png;base64,${render.image_base64}`, landKm2: stats.total_land_area_km2 };
  },
  async reset(worldId) {
    // keepalive lets the request finish after the page has gone (a link to another page).
    await fetch(`${worldBase(API_BASE, worldId)}/controls`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ sea_level_m: 0 }),
      keepalive: true,
    });
  },
};

export interface SeaLevelView {
  // Where the slider is. The map may still show an earlier level while a request runs.
  levelM: number;
  setLevel: (levelM: number) => void;
  // Asks again for the slider's level after a failure.
  retry: () => void;
  // The map on screen and the level it was drawn at.
  shown: { levelM: number; imageUrl: string } | null;
  // Land area (km²) the server reported at each sea level the student has visited.
  landByLevel: Record<number, number>;
  busy: boolean;
  error: string | null;
}

export function useSeaLevel(worldId: string, api: SeaLevelApi = engineApi): SeaLevelView {
  const [levelM, setLevelM] = useState(0);
  const [shown, setShown] = useState<SeaLevelView["shown"]>(null);
  const [landByLevel, setLandByLevel] = useState<Record<number, number>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wanted = useRef<number | null>(0);
  const alive = useRef(true);
  const running = useRef(false);
  const inFlight = useRef<Promise<void> | null>(null);

  const pump = useCallback(() => {
    if (running.current) return;
    running.current = true;
    const run = async () => {
      setBusy(true);
      try {
        while (alive.current && wanted.current !== null) {
          const level = wanted.current;
          wanted.current = null;
          const { imageUrl, landKm2 } = await api.apply(worldId, level);
          if (!alive.current) return;
          setShown({ levelM: level, imageUrl });
          setLandByLevel((prev) => ({ ...prev, [level]: landKm2 }));
          setError(null);
        }
      } catch (err) {
        if (alive.current) setError(String(err));
      } finally {
        running.current = false;
        if (alive.current) setBusy(false);
      }
    };
    inFlight.current = run();
  }, [api, worldId]);

  useEffect(() => {
    alive.current = true;
    // Also after a StrictMode remount, whose cleanup cleared the wish for today's map.
    wanted.current = 0;
    pump();
    // Closing the tab or following "All lessons" unloads the page without unmounting React.
    const onPageHide = () => void api.reset(worldId).catch(() => {});
    window.addEventListener("pagehide", onPageHide);
    return () => {
      window.removeEventListener("pagehide", onPageHide);
      // Stop touching state, let the request in flight finish, then put the shared world back
      // at today's sea level: the controls re-solve its water budget, so leaving it at -120 m
      // would change the world for whoever uses it next.
      alive.current = false;
      wanted.current = null;
      void (inFlight.current ?? Promise.resolve()).then(() => api.reset(worldId)).catch(() => {});
    };
  }, [api, pump, worldId]);

  const setLevel = useCallback((next: number) => {
    setLevelM(next);
    wanted.current = next;
    pump();
  }, [pump]);

  const retry = useCallback(() => setLevel(levelM), [levelM, setLevel]);

  return { levelM, setLevel, retry, shown, landByLevel, busy, error };
}
