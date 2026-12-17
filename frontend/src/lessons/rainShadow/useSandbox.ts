// The draw-your-own-range step's state (#1221): the painted ground, the wind and the model's rain for them. Each
// change asks the server once things have settled; the latest request wins and the last picture stays up while it runs.
// The server keeps nothing: the whole request is the terrain and the wind (#1229).

import { useCallback, useEffect, useRef, useState } from "react";
import { API_BASE } from "../../api";
import { t } from "../i18n";
import type { RampStop } from "./rainShadowModel";
import { blankLevels, DEFAULT_SANDBOX_WIND, isBlank, paint, ridge, toTerrain } from "./sandboxModel";

export interface SandboxAnswer {
  windFrom: number;
  ramp: RampStop[];
  mapUrl: string;
  driestMm: number;
  wettestMm: number;
}

export interface SandboxApi {
  answer(terrain: string, windFrom: number): Promise<SandboxAnswer>;
}

interface SandboxBody {
  wind_from_deg: number; rain_ramp: { mm_per_yr: number; rgb: [number, number, number] }[];
  image_base64: string; driest_mm_per_yr: number; wettest_mm_per_yr: number;
}

export const sandboxApi: SandboxApi = {
  async answer(terrain, windFrom) {
    const res = await fetch(`${API_BASE}/public/lessons/rain-shadow/sandbox?terrain=${terrain}&wind_from=${windFrom}`);
    if (!res.ok) throw new Error(t("error.serverStatus", { status: res.status }));
    const body = (await res.json()) as Partial<SandboxBody>;
    if (!Array.isArray(body.rain_ramp) || typeof body.image_base64 !== "string"
      || typeof body.driest_mm_per_yr !== "number" || typeof body.wettest_mm_per_yr !== "number" || typeof body.wind_from_deg !== "number") {
      throw new Error(t("error.incomplete"));
    }
    return {
      windFrom: body.wind_from_deg, ramp: body.rain_ramp.map((s) => ({ mmPerYr: s.mm_per_yr, rgb: s.rgb })),
      mapUrl: `data:image/jpeg;base64,${body.image_base64}`, driestMm: body.driest_mm_per_yr, wettestMm: body.wettest_mm_per_yr,
    };
  },
};

// How long after the last change the server is asked, so a stroke is one request and not hundreds.
export const SETTLE_MS = 250;

export type Tool = "raise" | "lower";

export interface SandboxView {
  levels: Float32Array;
  // Bumps on every change to `levels`, so the canvas knows to redraw.
  version: number;
  windFrom: number;
  setWind: (windFrom: number) => void;
  tool: Tool;
  setTool: (tool: Tool) => void;
  // One brush sample at a point, in cells.
  brush: (x: number, y: number) => void;
  startWithRidge: () => void;
  clear: () => void;
  answer: SandboxAnswer | null;
  busy: boolean;
  error: string | null;
  retry: () => void;
}

export function useSandbox(api: SandboxApi = sandboxApi, settleMs = SETTLE_MS): SandboxView {
  const levels = useRef(blankLevels());
  const [version, setVersion] = useState(0);
  const [windFrom, setWindFrom] = useState(DEFAULT_SANDBOX_WIND);
  const [tool, setTool] = useState<Tool>("raise");
  const [answer, setAnswer] = useState<SandboxAnswer | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(0);
  // Brush samples change the ground without a re-render each, so the request waits on the settle timer.
  const [stamp, setStamp] = useState(0);

  const touched = useCallback(() => {
    setVersion((v) => v + 1);
    setStamp((s) => s + 1);
  }, []);
  const brush = useCallback((x: number, y: number) => {
    paint(levels.current, x, y, tool === "raise" ? 1 : -1);
    touched();
  }, [tool, touched]);
  const startWithRidge = useCallback(() => {
    levels.current = ridge();
    touched();
  }, [touched]);
  const clear = useCallback(() => {
    levels.current = blankLevels();
    touched();
  }, [touched]);
  const retry = useCallback(() => setAttempt((n) => n + 1), []);

  useEffect(() => {
    if (isBlank(levels.current)) {
      // Nothing is drawn, so there is no rain to compute.
      latest.current += 1;
      setAnswer(null);
      setBusy(false);
      setError(null);
      return;
    }
    const mine = ++latest.current;
    const timer = setTimeout(() => {
      setBusy(true);
      setError(null);
      api.answer(toTerrain(levels.current), windFrom).then(
        (got) => {
          if (latest.current !== mine) return;
          setAnswer(got);
          setBusy(false);
        },
        (err) => {
          if (latest.current !== mine) return;
          setError(String(err));
          setBusy(false);
        },
      );
    }, settleMs);
    return () => clearTimeout(timer);
  }, [stamp, windFrom, attempt, api, settleMs]);

  // Leaving the step abandons any answer still on its way.
  useEffect(() => () => { latest.current += 1; }, []);

  return {
    levels: levels.current, version, windFrom, setWind: setWindFrom, tool, setTool, brush, startWithRidge, clear,
    answer, busy, error, retry,
  };
}
