// Finds the ETOPO Earth world on the server and drives its sea level: one request in flight,
// the latest slider value always wins (#1224).

import { useCallback, useEffect, useRef, useState } from "react";
import { fetchStats, fetchWorlds, renderWorld, updateControls } from "../../api";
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

export interface SeaLevelView {
  levelM: number;
  setLevel: (levelM: number) => void;
  imageUrl: string | null;
  // Land area (km²) the server reported at each sea level the student has visited.
  landByLevel: Record<number, number>;
  busy: boolean;
  error: string | null;
}

export function useSeaLevel(worldId: string): SeaLevelView {
  const [levelM, setLevelM] = useState(0);
  const [imageUrl, setImageUrl] = useState<string | null>(null);
  const [landByLevel, setLandByLevel] = useState<Record<number, number>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wanted = useRef<number | null>(0);
  const running = useRef(false);

  const pump = useCallback(async () => {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    try {
      while (wanted.current !== null) {
        const level = wanted.current;
        wanted.current = null;
        await updateControls(worldId, { seaLevelM: level });
        const [render, stats] = await Promise.all([
          renderWorld(worldId, "eckert4", "elevation", MAP_WIDTH, MAP_HEIGHT),
          fetchStats(worldId),
        ]);
        setImageUrl(`data:image/png;base64,${render.image_base64}`);
        setLandByLevel((prev) => ({ ...prev, [level]: stats.total_land_area_km2 }));
        setError(null);
      }
    } catch (err) {
      setError(String(err));
    } finally {
      running.current = false;
      setBusy(false);
    }
  }, [worldId]);

  useEffect(() => {
    void pump();
  }, [pump]);

  const setLevel = useCallback((next: number) => {
    setLevelM(next);
    wanted.current = next;
    void pump();
  }, [pump]);

  return { levelM, setLevel, imageUrl, landByLevel, busy, error };
}
