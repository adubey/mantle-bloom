// The mountain-range view's controls and readouts.

import { useRef, useState } from "react";
import type { BrushMode } from "./rangeApi";
import type { RangeControls } from "./rangeFrame";
import type { RangeViewOptions } from "./rangeRenderer";
import type { useCanvasRecorder } from "./useCanvasRecorder";
import type { useRangeSession } from "./useRangeSession";

export interface BrushSettings {
  active: boolean;
  mode: BrushMode;
  radiusKm: number;
  strengthM: number;
}

type Session = ReturnType<typeof useRangeSession>;

const SLIDERS: { key: keyof RangeControls; label: string; min: number; max: number; step: number; unit: string }[] = [
  { key: "convergence_mm_per_yr", label: "Plate convergence", min: 0, max: 60, step: 1, unit: "mm/yr" },
  { key: "wind_from_deg", label: "Wind from", min: 0, max: 360, step: 5, unit: "°" },
  { key: "rainfall_m_per_yr", label: "Lowland rainfall", min: 0.1, max: 3, step: 0.1, unit: "m/yr" },
  { key: "temperature_offset_c", label: "Temperature shift", min: -10, max: 6, step: 0.5, unit: "°C" },
  { key: "latitude_deg", label: "Latitude", min: 0, max: 65, step: 1, unit: "°" },
];

function Slider(props: {
  label: string; value: number; min: number; max: number; step: number; unit: string;
  onChange: (value: number) => void;
}) {
  return (
    <label className="range-slider">
      <span>{props.label}</span>
      <output>{props.value} {props.unit}</output>
      <input
        type="range" min={props.min} max={props.max} step={props.step} value={props.value}
        onChange={(event) => props.onChange(Number(event.target.value))}
      />
    </label>
  );
}

function Stats({ session }: { session: Session }) {
  const state = session.snapshot?.state;
  if (!state) return null;
  const rows: [string, string][] = [
    ["Elapsed", `${(state.years / 1e6).toFixed(2)} Myr`],
    ["Highest point", `${Math.round(state.max_elevation_m).toLocaleString()} m`],
    ["Shortening", `${Math.round(state.shortening_km)} km`],
    ["Deforming belt", `${Math.round(state.wedge_width_km)} km wide`],
    ["Glaciers", `${Math.round(state.ice_area_km2).toLocaleString()} km²`],
    ["Biggest river", `${Math.round(state.max_discharge_m3s).toLocaleString()} m³/s`],
    ["Grid", `${state.n} × ${state.n}, ${state.dx_m} m`],
  ];
  return (
    <dl className="range-stats">
      {rows.map(([name, value]) => (
        <div key={name}><dt>{name}</dt><dd>{value}</dd></div>
      ))}
    </dl>
  );
}

export default function RangePanel(props: {
  session: Session;
  options: RangeViewOptions;
  onOptions: (options: RangeViewOptions) => void;
  stepYears: number;
  onStepYears: (years: number) => void;
  brush: BrushSettings;
  onBrush: (brush: BrushSettings) => void;
  onOpenBloom: (file: File) => void;
  bloomBusy: boolean;
  recorder: ReturnType<typeof useCanvasRecorder>;
}) {
  const { session, options, onOptions, brush, onBrush, onOpenBloom, bloomBusy, recorder } = props;
  const [resolution, setResolution] = useState(500);
  const [seed, setSeed] = useState(1);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const bloomInputRef = useRef<HTMLInputElement>(null);
  const ready = Boolean(session.snapshot);
  const toggle = (key: "showRivers" | "exaggerateChannels" | "showSuture" | "showFaults", label: string) => (
    <label className="range-check">
      <input type="checkbox" checked={options[key]} onChange={(e) => onOptions({ ...options, [key]: e.target.checked })} />
      {label}
    </label>
  );

  return (
    <aside className="range-panel">
      <h1>Mountain range</h1>
      <p><a href="/">Back to the planet</a></p>

      <fieldset>
        <legend>New range</legend>
        <label>
          Grid spacing
          <select value={resolution} onChange={(e) => setResolution(Number(e.target.value))}>
            <option value={500}>500 m (slow)</option>
            <option value={1000}>1 km</option>
            <option value={2000}>2 km (fast)</option>
          </select>
        </label>
        <label>
          Seed
          <input type="number" min={0} value={seed} onChange={(e) => setSeed(Number(e.target.value))} />
        </label>
        <button type="button" disabled={session.busy} onClick={() => session.create(resolution, seed)}>Create</button>
      </fieldset>

      <fieldset disabled={!ready}>
        <legend>Time</legend>
        <label>
          Step
          <select value={props.stepYears} onChange={(e) => props.onStepYears(Number(e.target.value))}>
            <option value={5000}>5,000 years</option>
            <option value={20000}>20,000 years</option>
            <option value={50000}>50,000 years</option>
          </select>
        </label>
        <div className="range-buttons">
          <button type="button" onClick={() => session.setPlaying(!session.playing)}>
            {session.playing ? "Pause" : "Play"}
          </button>
          <button type="button" disabled={session.busy || session.playing} onClick={() => void session.step(1)}>Step</button>
          <button type="button" disabled={session.busy || session.playing} onClick={() => void session.step(10)}>Step ×10</button>
        </div>
      </fieldset>

      <fieldset>
        <legend>Save &amp; load</legend>
        <div className="range-buttons">
          <button type="button" disabled={!ready || session.busy} onClick={() => void session.save()}>
            Save range
          </button>
          <button type="button" disabled={session.busy} onClick={() => fileInputRef.current?.click()}>
            Load range
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept=".mbrange,.npz"
            style={{ display: "none" }}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) session.load(file);
              event.target.value = "";
            }}
          />
        </div>
        <div className="range-buttons">
          <button
            type="button"
            disabled={session.busy || bloomBusy}
            onClick={() => bloomInputRef.current?.click()}
          >
            {bloomBusy ? "Reading .bloom…" : "Import patch from .bloom"}
          </button>
          <input
            ref={bloomInputRef}
            type="file"
            accept=".bloom"
            style={{ display: "none" }}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) onOpenBloom(file);
              event.target.value = "";
            }}
          />
        </div>
      </fieldset>

      <fieldset disabled={!ready}>
        <legend>Drawing brush</legend>
        <label className="range-check">
          <input type="checkbox" checked={brush.active} onChange={(e) => onBrush({ ...brush, active: e.target.checked })} />
          Brush on (hold the pointer on the map)
        </label>
        <label>
          Mode
          <select value={brush.mode} onChange={(e) => onBrush({ ...brush, mode: e.target.value as BrushMode })}>
            <option value="lower">Lower / flatten</option>
            <option value="suture">Draw plate suture</option>
            <option value="raise">Raise</option>
            <option value="blend">Blend (raise low, flatten high)</option>
          </select>
        </label>
        {brush.mode !== "suture" && (
          <>
            <Slider
              label="Radius" min={2} max={60} step={1} unit="km" value={brush.radiusKm}
              onChange={(radiusKm) => onBrush({ ...brush, radiusKm })}
            />
            <Slider
              label="Strength per dab" min={5} max={300} step={5} unit="m" value={brush.strengthM}
              onChange={(strengthM) => onBrush({ ...brush, strengthM })}
            />
          </>
        )}
      </fieldset>

      <fieldset>
        <legend>Video</legend>
        <div className="range-buttons">
          <button type="button" disabled={!ready && !recorder.recording} onClick={recorder.recording ? () => void recorder.stop() : recorder.start}>
            {recorder.recording ? "Stop and download" : "Record"}
          </button>
          {recorder.recording && (
            <span className="range-recording">● Recording {Math.floor(recorder.seconds / 60)}:{String(recorder.seconds % 60).padStart(2, "0")}</span>
          )}
        </div>
        {recorder.error && <span className="range-error">{recorder.error}</span>}
      </fieldset>

      <details className="range-expando">
        <summary>Tectonics and climate</summary>
        <div className="range-expando-body">
          {SLIDERS.map(({ key, ...slider }) => (
            <Slider
              key={key} {...slider} value={session.controls[key]}
              onChange={(value) => session.setControls({ ...session.controls, [key]: value })}
            />
          ))}
        </div>
      </details>

      <details className="range-expando">
        <summary>View</summary>
        <div className="range-expando-body">
          <label>
            Colour
            <select value={options.mode} onChange={(e) => onOptions({ ...options, mode: Number(e.target.value) })}>
              <option value={0}>Natural</option>
              <option value={1}>Elevation</option>
              <option value={2}>Precipitation</option>
            </select>
          </label>
          <Slider
            label="Vertical exaggeration" min={1} max={20} step={1} unit="×" value={options.exaggeration}
            onChange={(exaggeration) => onOptions({ ...options, exaggeration })}
          />
          {toggle("showRivers", "Rivers")}
          {toggle("exaggerateChannels", "Widen small channels")}
          {toggle("showSuture", "Plate suture")}
          {toggle("showFaults", "Thrust faults")}
        </div>
      </details>

      <Stats session={session} />
    </aside>
  );
}
