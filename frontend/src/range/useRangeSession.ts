// The page's connection to the server's range: make one, step it, play it.

import { useCallback, useEffect, useRef, useState } from "react";
import {
  DEFAULT_CONTROLS, fetchRangeFrame, lowerRange, newRange, stepRange,
} from "./rangeApi";
import type { RangeControls, RangeFrame } from "./rangeFrame";

export function useRangeSession(stepYears: number) {
  // Decodes lend these buffers, so keep this fetch path serialized; concurrent decodes would alias them.
  const frameStorage = useRef<RangeFrame | null>(null);
  const [snapshot, setSnapshot] = useState<RangeFrame | null>(null);
  const [controls, setControls] = useState<RangeControls>(DEFAULT_CONTROLS);
  const [busy, setBusy] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Read by the next step, so a slider moved during Play applies without restarting it.
  const latest = useRef({ controls, stepYears });
  useEffect(() => {
    latest.current = { controls, stepYears };
  }, [controls, stepYears]);

  // Do `work` on the server, then show the range it holds.
  const runNow = useCallback(async (work?: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work?.();
      const frame = await fetchRangeFrame(frameStorage.current);
      if (frame) {
        frameStorage.current = frame;
        setSnapshot(frame);
      }
      return frame;
    } catch (reason) {
      // Keep the last good frame visible, show a recoverable message, and retain details for diagnosis.
      console.error("[range] Failed to refresh frame; keeping the last good frame", reason);
      setError(reason instanceof Error ? reason.message : String(reason));
      setPlaying(false);
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  // One at a time, in order, so a brush dab and a step never overlap and a slower earlier
  // frame can't replace a newer one.
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  const run = useCallback((work?: () => Promise<unknown>) => {
    const job = queue.current.then(() => runNow(work));
    queue.current = job;
    return job;
  }, [runNow]);

  // Pick up the range the server already holds, e.g. after a reload.
  useEffect(() => {
    void run().then((frame) => frame && setControls(frame.state.controls));
  }, [run]);

  const create = useCallback((resolutionM: number, seed: number) => {
    setPlaying(false);
    void run(() => newRange(resolutionM, seed, latest.current.controls));
  }, [run]);

  const step = useCallback(
    (steps: number) => run(() => stepRange(steps, latest.current.stepYears, latest.current.controls)),
    [run],
  );

  // One dab of the brush, in map km; the edit is on the server before the frame is fetched.
  const lower = useCallback(
    (eastKm: number, northKm: number, radiusKm: number, depthM: number) =>
      run(() => lowerRange(eastKm, northKm, radiusKm, depthM)),
    [run],
  );

  // Play: each finished step starts the next.
  useEffect(() => {
    if (playing && !busy) void step(1);
  }, [playing, busy, step]);

  return { snapshot, controls, setControls, busy, playing, setPlaying, error, create, step, lower };
}
