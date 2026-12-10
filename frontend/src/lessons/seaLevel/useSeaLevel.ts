// Asks the server for the Earth map at a sea level; the latest slider value always wins (#1224).
// The server keeps no state per student (#1229), so there is nothing to reset when a lesson ends.

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";

// What the sea-level hook needs from the server, so a test can stand in for it.
export interface SeaLevelApi {
  // The map drawn at a sea level and the land area the server reports for it.
  apply(levelM: number): Promise<{ imageUrl: string; landKm2: number }>;
}

export const lessonApi: SeaLevelApi = {
  async apply(levelM) {
    const res = await fetch(`${API_BASE}/public/lessons/sea-level?level=${levelM}`);
    if (!res.ok) throw new Error(`The lesson server answered ${res.status}.`);
    const body = (await res.json()) as { image_base64: string; land_area_km2: number };
    return { imageUrl: `data:image/png;base64,${body.image_base64}`, landKm2: body.land_area_km2 };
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

export function useSeaLevel(api: SeaLevelApi = lessonApi): SeaLevelView {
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
          const { imageUrl, landKm2 } = await api.apply(level);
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
  }, [api]);

  useEffect(() => {
    alive.current = true;
    // Also after a StrictMode remount, whose cleanup cleared the wish for today's map.
    wanted.current = 0;
    pump();
    return () => {
      alive.current = false;
      wanted.current = null;
    };
  }, [pump]);

  const setLevel = useCallback((next: number) => {
    setLevelM(next);
    wanted.current = next;
    pump();
  }, [pump]);

  const retry = useCallback(() => setLevel(levelM), [levelM, setLevel]);

  return { levelM, setLevel, retry, shown, landByLevel, busy, error };
}
