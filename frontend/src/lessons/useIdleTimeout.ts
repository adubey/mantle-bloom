// Calls `onIdle` once after `ms` without the student touching the page (#1225). A lesson uses
// it to end the lesson for a student who has walked away. The server keeps no state per student
// (#1229), so this is only a lesson-flow choice.

import { useEffect, useRef } from "react";

// Ten minutes: long enough to read a step and think, short enough that a forgotten tab frees
// the server.
export const LESSON_IDLE_MS = 10 * 60 * 1000;

const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "input", "touchstart", "wheel"] as const;

export function useIdleTimeout(ms: number, onIdle: () => void, enabled = true): void {
  const latest = useRef(onIdle);
  useEffect(() => {
    latest.current = onIdle;
  });
  useEffect(() => {
    if (!enabled) return;
    let timer = setTimeout(() => latest.current(), ms);
    const touch = () => {
      clearTimeout(timer);
      timer = setTimeout(() => latest.current(), ms);
    };
    for (const name of ACTIVITY_EVENTS) window.addEventListener(name, touch, { passive: true });
    return () => {
      clearTimeout(timer);
      for (const name of ACTIVITY_EVENTS) window.removeEventListener(name, touch);
    };
  }, [ms, enabled]);
}
