// Interactive 3D Three.js mountain-range mesh stage for the glacier lesson (#1249).

import { useEffect, useRef, useState } from "react";
import type { RangeFrame, RangeState } from "../../range/rangeFrame";
import { createRangeRenderer, type RangeRenderer } from "../../range/rangeRenderer";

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
      const r = createRangeRenderer(canvas);
      // The 96 km crop spans MAP_KM = 1000 in the range shader, so 30x exaggeration
      // gives a natural 3x vertical relief.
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

  useEffect(() => {
    const r = rendererRef.current;
    if (!r) return;
    const frame: RangeFrame = {
      state: { ...EMPTY_STATE, n: cropN },
      n: cropN,
      coarseN: cropN,
      elevationM,
      iceM,
      rainM,
      surface: new Uint8Array(cropN * cropN * 4),
    };
    r.setFrame(frame, [], []);
  }, [cropN, elevationM, rainM, iceM]);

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
