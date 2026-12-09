// The /range page: a 1000 km square mountain range rising between two colliding continents.
// Loaded with React.lazy (main.tsx) so three.js stays out of the main bundle.

import { useEffect, useRef, useState } from "react";
import { channelWidthM, MAP_KM, readCell, type CellReading } from "./rangeFrame";
import RangePanel from "./RangePanel";
import { createRangeRenderer, type RangeRenderer, type RangeViewOptions } from "./rangeRenderer";
import { useRangeSession } from "./useRangeSession";
import "./range.css";

const SCALE_BAR_PX = 120;

function Reading({ reading }: { reading: CellReading }) {
  const parts = [
    `${Math.round(reading.elevationM).toLocaleString()} m`,
    `${reading.rainM.toFixed(2)} m/yr rain`,
  ];
  if (reading.iceM > 2) parts.push(`${Math.round(reading.iceM)} m of ice`);
  if (reading.lakeM > 20) parts.push(`lake ${reading.lakeM} m deep`);
  if (reading.iceM <= 2 && reading.dischargeM3s >= 1.5) {
    const q = reading.dischargeM3s;
    parts.push(`river ${q < 10 ? q.toFixed(1) : Math.round(q).toLocaleString()} m³/s, ~${Math.round(channelWidthM(q))} m wide`);
  }
  return <div className="range-reading">{parts.join(" · ")}</div>;
}

export default function RangeApp() {
  const [stepYears, setStepYears] = useState(20000);
  const [options, setOptions] = useState<RangeViewOptions>({
    mode: 0, showRivers: true, exaggerateChannels: true, showSuture: false, showFaults: false, exaggeration: 5,
  });
  const session = useRangeSession(stepYears);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rendererRef = useRef<RangeRenderer | null>(null);
  const [reading, setReading] = useState<CellReading | null>(null);
  const [kmPerPixel, setKmPerPixel] = useState(1);

  useEffect(() => {
    const renderer = createRangeRenderer(canvasRef.current!);
    rendererRef.current = renderer;
    return () => {
      renderer.dispose();
      rendererRef.current = null;
    };
  }, []);

  useEffect(() => {
    rendererRef.current?.setOptions(options);
  }, [options]);

  useEffect(() => {
    if (session.snapshot) rendererRef.current?.setFrame(session.snapshot, session.snapshot.state.suture_km, session.snapshot.state.faults_km.frontal_thrust);
  }, [session.snapshot]);

  const onPointerMove = (event: React.PointerEvent<HTMLCanvasElement>) => {
    const renderer = rendererRef.current;
    const frame = session.snapshot;
    if (!renderer || !frame || event.buttons) return;
    const point = renderer.pick(event.nativeEvent.offsetX, event.nativeEvent.offsetY);
    setReading(point ? readCell(frame, point.eastKm, point.northKm) : null);
  };

  const scaleKm = kmPerPixel * SCALE_BAR_PX;

  return (
    <div className="range-app">
      <RangePanel
        session={session} options={options} onOptions={setOptions}
        stepYears={stepYears} onStepYears={setStepYears}
      />
      <main>
        <canvas
          ref={canvasRef}
          onPointerMove={onPointerMove}
          onWheel={() => setKmPerPixel(rendererRef.current?.kmPerPixel() ?? 1)}
          onPointerEnter={() => setKmPerPixel(rendererRef.current?.kmPerPixel() ?? 1)}
        />
        <div className="range-hint">Drag to pan · right-drag to tilt and turn · scroll to zoom · map is {MAP_KM} km square</div>
        <div className="range-scale" style={{ width: SCALE_BAR_PX }}>
          {scaleKm >= 10 ? Math.round(scaleKm) : scaleKm.toFixed(1)} km
        </div>
        {reading && <Reading reading={reading} />}
        {!session.snapshot && !session.busy && <div className="range-message">Create a range to begin.</div>}
        {session.busy && !session.playing && <div className="range-message">Working…</div>}
        {session.error && <div className="range-message range-error">{session.error}</div>}
      </main>
    </div>
  );
}
