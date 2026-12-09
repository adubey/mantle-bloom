// Start/stop state for recording the /range canvas.

import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { startCanvasRecording, type CanvasRecording } from "./canvasRecorder";

export function useCanvasRecorder(canvasRef: RefObject<HTMLCanvasElement | null>) {
  const [recording, setRecording] = useState(false);
  const [seconds, setSeconds] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const active = useRef<CanvasRecording | null>(null);

  useEffect(() => {
    if (!recording) return;
    const started = Date.now();
    setSeconds(0);
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 500);
    return () => clearInterval(timer);
  }, [recording]);

  const start = useCallback(() => {
    if (!canvasRef.current || active.current) return;
    try {
      active.current = startCanvasRecording(canvasRef.current);
      setError(null);
      setRecording(true);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }, [canvasRef]);

  const stop = useCallback(async () => {
    const current = active.current;
    active.current = null;
    setRecording(false);
    await current?.stop();
  }, []);

  // Leaving the page keeps what was recorded so far.
  useEffect(() => () => void active.current?.stop(), []);

  return { recording, seconds, error, start, stop };
}
