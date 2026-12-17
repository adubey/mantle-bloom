// Interactive 3D Three.js mountain-range mesh stage for the glacier lesson (#1249).

import { useEffect, useMemo, useRef, useState } from "react";
import { MAP_KM, type RangeFrame, type RangeState } from "../../range/rangeFrame";
import { createRangeRenderer, type RangeRenderer } from "../../range/rangeRenderer";

function catmullRom(p0: number, p1: number, p2: number, p3: number, t: number): number {
  const t2 = t * t;
  const t3 = t2 * t;
  return 0.5 * (
    2 * p1
    + (-p0 + p2) * t
    + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t2
    + (-p0 + 3 * p1 - 3 * p2 + p3) * t3
  );
}

// Separable bicubic upsample so the 3D mesh and glacier margins are smooth without inflating payloads.
function upsampleGrid(src: Float32Array, n: number, scale: number, clampMin?: number): Float32Array {
  const outN = n * scale;
  const tmp = new Float32Array(n * outN);
  const dst = new Float32Array(outN * outN);
  const at = (arr: Float32Array, stride: number, row: number, col: number) =>
    arr[Math.min(Math.max(row, 0), n - 1) * stride + Math.min(Math.max(col, 0), n - 1)];

  for (let r = 0; r < n; r++) {
    for (let oc = 0; oc < outN; oc++) {
      const gx = (oc + 0.5) / scale - 0.5;
      const c = Math.floor(gx);
      const t = gx - c;
      tmp[r * outN + oc] = catmullRom(
        at(src, n, r, c - 1), at(src, n, r, c), at(src, n, r, c + 1), at(src, n, r, c + 2), t,
      );
    }
  }
  for (let or = 0; or < outN; or++) {
    const gy = (or + 0.5) / scale - 0.5;
    const r = Math.floor(gy);
    const t = gy - r;
    const r0 = Math.min(Math.max(r - 1, 0), n - 1);
    const r1 = Math.min(Math.max(r, 0), n - 1);
    const r2 = Math.min(Math.max(r + 1, 0), n - 1);
    const r3 = Math.min(Math.max(r + 2, 0), n - 1);
    for (let oc = 0; oc < outN; oc++) {
      const v = catmullRom(tmp[r0 * outN + oc], tmp[r1 * outN + oc], tmp[r2 * outN + oc], tmp[r3 * outN + oc], t);
      dst[or * outN + oc] = clampMin !== undefined && v < clampMin ? clampMin : v;
    }
  }
  return dst;
}

const EMPTY_STATE: RangeState = {
  n: 96,
  dx_m: 1000,
  years: 0,
  max_elevation_m: 3000,
  mean_elevation_m: 1500,
  ice_area_km2: 0,
  max_discharge_m3s: 0,
  wedge_width_km: 0,
  shortening_km: 0,
  controls: {
    convergence_mm_per_yr: 0,
    wind_from_deg: 200,
    rainfall_m_per_yr: 1,
    temperature_offset_c: 0,
    latitude_deg: 48,
  },
  suture_km: [],
  faults_km: { frontal_thrust: [] },
};

export default function GlacierMesh({
  cropN,
  elevationM,
  rainM,
  iceM,
  alt,
}: {
  cropN: number;
  elevationM: Float32Array;
  rainM: Float32Array;
  iceM: Float32Array;
  alt: string;
}) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rendererRef = useRef<RangeRenderer | null>(null);
  const [webglError, setWebglError] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    try {
      const r = createRangeRenderer(canvas, {
        cameraPosition: [MAP_KM / 2, 850, -MAP_KM / 2 + 1280],
      });
      // Preset crops span 160 km (exaggeration 20) and custom valleys span 40 km (exaggeration 30)
      // when mapped onto MAP_KM = 1000 in the range shader, keeping ~3x vertical relief.
      r.setOptions({
        mode: 0,
        showRivers: false,
        exaggerateChannels: false,
        showSuture: false,
        showFaults: false,
        exaggeration: 30,
      });
      rendererRef.current = r;
      return () => {
        rendererRef.current = null;
        r.dispose();
      };
    } catch {
      setWebglError(true);
      return undefined;
    }
  }, []);

  const scale = cropN < 64 ? 4 : cropN < 128 ? 3 : 2;
  const upN = cropN * scale;
  const upElevation = useMemo(() => upsampleGrid(elevationM, cropN, scale), [elevationM, cropN, scale]);
  const upRain = useMemo(() => upsampleGrid(rainM, cropN, scale, 0), [rainM, cropN, scale]);
  const upIce = useMemo(() => upsampleGrid(iceM, cropN, scale, 0), [iceM, cropN, scale]);
  const emptySurface = useMemo(() => new Uint8Array(upN * upN * 4), [upN]);

  useEffect(() => {
    const r = rendererRef.current;
    if (!r) return;
    r.setOptions({
      mode: 0,
      showRivers: false,
      exaggerateChannels: false,
      showSuture: false,
      showFaults: false,
      exaggeration: cropN > 100 ? 20 : 30,
    });
    const frame: RangeFrame = {
      state: { ...EMPTY_STATE, n: upN },
      n: upN,
      coarseN: upN,
      elevationM: upElevation,
      iceM: upIce,
      rainM: upRain,
      surface: emptySurface,
    };
    r.setFrame(frame, [], []);
  }, [cropN, upN, upElevation, upRain, upIce, emptySurface]);

  if (webglError) {
    return <p className="lesson-note" role="status">{alt}</p>;
  }

  return (
    <canvas
      ref={canvasRef}
      className="lesson-map"
      data-shape="square"
      aria-label={alt}
    />
  );
}
