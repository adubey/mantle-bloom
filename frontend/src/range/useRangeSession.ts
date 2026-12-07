// The page's connection to the server's range: make one, step it, play it.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  DEFAULT_CONTROLS, fetchRangeFrame, fetchRangeState, newRange, stepRange, type RangeControls, type RangeState,
} from "./rangeApi";
import type { RangeFrame } from "./rangeFrame";

export interface RangeSnapshot {
  state: RangeState;
  frame: RangeFrame;
}

export function useRangeSession(stepYears: number) {
  const [snapshot, setSnapshot] = useState<RangeSnapshot | null>(null);
  const [controls, setControls] = useState<RangeControls>(DEFAULT_CONTROLS);
  const [busy, setBusy] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Read by the next step, so a slider moved during Play applies without restarting it.
  const latest = useRef({ controls, stepYears });
  useEffect(() => {
    latest.current = { controls, stepYears };
  }, [controls, stepYears]);

  const run = useCallback(async (work: () => Promise<RangeState | null>) => {
    setBusy(true);
    setError(null);
    try {
      const state = await work();
      if (state) setSnapshot({ state, frame: await fetchRangeFrame() });
      return state;
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
      setPlaying(false);
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  // Pick up the range the server already holds, e.g. after a reload.
  useEffect(() => {
    void run(fetchRangeState).then((state) => state && setControls(state.controls));
  }, [run]);

  const create = useCallback((resolutionM: number, seed: number) => {
    setPlaying(false);
    void run(() => newRange(resolutionM, seed, latest.current.controls));
  }, [run]);

  const step = useCallback(
    (steps: number) => run(() => stepRange(steps, latest.current.stepYears, latest.current.controls)),
    [run],
  );

  // Play: each finished step starts the next.
  useEffect(() => {
    if (playing && !busy) void step(1);
  }, [playing, busy, step]);

  return { snapshot, controls, setControls, busy, playing, setPlaying, error, create, step };
}
