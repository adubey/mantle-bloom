import { useState } from "react";
import type { AtmosphereMode, PlanetDiagnostics, PlanetLiveKey, PlanetValues, SplitMethod, TuningKey, TuningMultipliers } from "./api";
import ModalShell from "./ModalShell";
import { DEFAULT_TUNING } from "./uiDefaults";
import { PlanetControlsTab } from "./PlanetControls";

interface Props {
  seaLevelM: number;
  solarMultiplier: number;
  iceAgePeriodYears: number;
  groundwaterShare: number;
  simulatePlateMovement: boolean;
  simulateClimateBiomes: boolean;
  faultDeformationMode: string;
  splitMethod: SplitMethod;
  debugDiagnostics: boolean;
  tuning: TuningMultipliers;
  planet: PlanetValues;
  planetDiagnostics: PlanetDiagnostics | null;
  animating?: boolean;
  onSeaLevelChange: (v: number) => void;
  onSolarMultiplierChange: (v: number) => void;
  onIceAgePeriodChange: (v: number) => void;
  onGroundwaterShareChange: (v: number) => void;
  onSimulatePlateMovementChange: (v: boolean) => void;
  onSimulateClimateBiomesChange: (v: boolean) => void;
  onFaultDeformationModeChange: (v: string) => void;
  onSplitMethodChange: (v: SplitMethod) => void;
  onDebugDiagnosticsChange: (v: boolean) => void;
  onPlanetChange: (key: PlanetLiveKey, v: number | AtmosphereMode) => void;
  onTuningChange: (key: TuningKey, v: number) => void;
  onTuningReset: () => void;
  // The selected world's identity, edited on the World tab (#597).
  worldName: string;
  isPublic: boolean;
  onWorldNameChange: (name: string) => void;
  onWorldPublicChange: (isPublic: boolean) => void;
  onClose: () => void;
}

type TabKey = "climate" | "planet" | "erosion" | "tectonics" | "world";

// The geomorphic-budget tuning knobs, grouped and assigned to a Controls tab. Every one is a
// dimensionless multiplier on backend app/world.py's matching World.*_multiplier (1.0 ==
// untuned) -- see api.ts's TUNING_MULTIPLIER_KEYS and the backend field group. Order/labels
// here are the only place the UI copy lives. `tab` decides which tab the group renders under:
// erosion & deposition go under "Erosion", everything plate/volcano-related under "Tectonics".
const TUNING_GROUPS: { heading: string; tab: TabKey; knobs: { key: TuningKey; label: string }[] }[] = [
  {
    heading: "Erosion",
    tab: "erosion",
    knobs: [
      { key: "rain_erosion_multiplier", label: "Rain / sheet erosion" },
      { key: "river_erosion_multiplier", label: "River erosion" },
      { key: "wind_erosion_multiplier", label: "Wind erosion (weathering)" },
      { key: "ocean_erosion_multiplier", label: "Ocean erosion (submarine + coastal)" },
      { key: "coastal_leveling_multiplier", label: "Coastal planation" },
      { key: "glacier_erosion_multiplier", label: "Glacier erosion" },
      { key: "seismic_erosion_multiplier", label: "Seismic erosion" },
    ],
  },
  {
    heading: "Deposition",
    tab: "erosion",
    knobs: [
      { key: "river_deposition_multiplier", label: "River deposition (floodplains / deltas)" },
      { key: "ocean_deposition_multiplier", label: "Ocean deposition (shelf / beaches)" },
    ],
  },
  {
    heading: "Tectonics & volcanism",
    tab: "tectonics",
    knobs: [
      { key: "collision_uplift_multiplier", label: "Collision uplift — amount" },
      { key: "collision_uplift_reach_multiplier", label: "Collision uplift — reach" },
      { key: "contact_drag_multiplier", label: "Collision braking — all contacts" },
      { key: "craton_drag_multiplier", label: "Collision braking — craton only" },
      { key: "mantle_flow_multiplier", label: "Mantle flow strength" },
      { key: "volcanism_multiplier", label: "Volcanism" },
      { key: "craton_formation_multiplier", label: "Craton formation rate" },
      { key: "craton_decratonization_multiplier", label: "Craton loss to plume heads" },
    ],
  },
];

// Fault-based-only tectonics knobs -- rendered separately from TUNING_GROUPS (rather than
// folded into the "Tectonics & volcanism" group above) because these get disabled, not just
// listed, when faultDeformationMode is "boundary": see backend faults._relief_mode_scales,
// where fault_relief_multiplier is a genuine no-op in that mode (boundary mode's smooth
// polygon-edge bands carry the deformation instead of fault traces).
const FAULT_ONLY_KNOBS: { key: TuningKey; label: string }[] = [
  { key: "fault_relief_multiplier", label: "Fault relief strength" },
];

const TABS: { key: TabKey; label: string }[] = [
  { key: "climate", label: "Climate" },
  { key: "planet", label: "Planet" },
  { key: "erosion", label: "Erosion" },
  { key: "tectonics", label: "Tectonics" },
  { key: "world", label: "World" },
];

const ICE_AGE_MAX_YEARS = 1_000_000;
const ICE_AGE_STEP_YEARS = 100_000;

const selectStyle = {
  width: "100%",
  background: "#0f1424",
  color: "#e6e8ef",
  border: "1px solid #333",
  borderRadius: 4,
  padding: "4px 6px",
  fontSize: 13,
} as const;

// Real-time controls for World's live-adjustable properties (see backend app/world.py's
// World.sea_level_m/World.solar_multiplier/World.ice_age_period_years/
// World.simulate_plate_movement/World.simulate_climate_biomes and its
// tuning-knob field group, plus main.py's /worlds/{world_id}/controls) -- unlike the "Generate World"
// dialog's sliders, these apply to the *current* world immediately, no regenerate needed.
// Controlled from App.tsx's own state (not local state here) since the same values also need
// to reset on a fresh Generate. Grouped into Climate / Erosion / Tectonics tabs.
export default function ControlsModal({
  seaLevelM,
  solarMultiplier,
  iceAgePeriodYears,
  groundwaterShare,
  simulatePlateMovement,
  simulateClimateBiomes,
  faultDeformationMode,
  splitMethod,
  debugDiagnostics,
  tuning,
  planet,
  planetDiagnostics,
  animating = false,
  onSeaLevelChange,
  onSolarMultiplierChange,
  onIceAgePeriodChange,
  onGroundwaterShareChange,
  onSimulatePlateMovementChange,
  onSimulateClimateBiomesChange,
  onFaultDeformationModeChange,
  onSplitMethodChange,
  onDebugDiagnosticsChange,
  onPlanetChange,
  onTuningChange,
  onTuningReset,
  worldName,
  isPublic,
  onWorldNameChange,
  onWorldPublicChange,
  onClose,
}: Props) {
  const [tab, setTab] = useState<TabKey>("climate");
  // "Tuned" means away from the UI defaults (#1007), not away from 1x: a fresh
  // world has collision braking at 0x by default and is not already tuned.
  const anyTuned = (Object.keys(DEFAULT_TUNING) as TuningKey[]).some((k) => tuning[k] !== DEFAULT_TUNING[k]);
  const bothSimsOff = !simulatePlateMovement && !simulateClimateBiomes;

  const tuningGroup = (heading: string, knobs: { key: TuningKey; label: string }[], disabled = false) => (
    <div key={heading} style={{ marginBottom: 12, opacity: disabled ? 0.5 : 1 }}>
      <div style={{ fontSize: 11, textTransform: "uppercase", letterSpacing: 0.5, color: "#8b8fa3", marginBottom: 6 }}>
        {heading}
      </div>
      {knobs.map(({ key, label }) => (
        <label key={key} style={{ display: "block", marginBottom: 10, fontSize: 12 }}>
          <span style={{ display: "flex", justifyContent: "space-between" }}>
            <span>{label}</span>
            <span style={{ color: tuning[key] === DEFAULT_TUNING[key] ? "#8b8fa3" : "#e6e8ef" }}>
              {disabled ? "—" : `${tuning[key].toFixed(1)}×`}
            </span>
          </span>
          <input
            type="range"
            min={0}
            max={3}
            step={0.1}
            value={tuning[key]}
            disabled={disabled}
            onChange={(e) => onTuningChange(key, Number(e.target.value))}
            style={{ width: "100%" }}
          />
        </label>
      ))}
    </div>
  );

  const tuningResetRow = (
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 10 }}>
      <span style={{ fontSize: 11, color: "#999" }}>
        Dimensionless multipliers on individual processes — 1× is the model's untuned value (collision braking is 0× in the UI default); changes apply immediately.
      </span>
      {anyTuned && (
        <button
          type="button"
          onClick={onTuningReset}
          style={{
            background: "none",
            border: "1px solid #333",
            color: "#8b8fa3",
            cursor: "pointer",
            fontSize: 11,
            borderRadius: 4,
            padding: "2px 6px",
            marginLeft: 8,
            flexShrink: 0,
          }}
        >
          Reset to UI defaults
        </button>
      )}
    </div>
  );

  return (
    <ModalShell title="Controls" onClose={onClose} width={340}>
        <div style={{ display: "flex", gap: 4, marginBottom: 16 }}>
          {TABS.map(({ key, label }) => (
            <button
              key={key}
              type="button"
              onClick={() => setTab(key)}
              style={{
                flex: 1,
                background: tab === key ? "#26304d" : "transparent",
                border: "1px solid #333",
                borderColor: tab === key ? "#6b7cea" : "#333",
                color: tab === key ? "#e6e8ef" : "#8b8fa3",
                cursor: "pointer",
                fontSize: 13,
                fontWeight: tab === key ? 600 : 400,
                borderRadius: 4,
                padding: "5px 0",
              }}
            >
              {label}
            </button>
          ))}
        </div>

        {animating && (
          <div
            style={{
              fontSize: 11,
              color: "#b7c9ff",
              background: "#1d2642",
              border: "1px solid #394b7a",
              borderRadius: 4,
              padding: "6px 8px",
              marginBottom: 12,
            }}
          >
            Animation in progress — changes are queued on the server and apply after the current
            frame finishes rendering.
          </div>
        )}

        {tab === "world" && (
          <div>
            <label style={{ display: "block", marginBottom: 12, fontSize: 12 }}>
              Name
              <input
                key={worldName}
                type="text"
                defaultValue={worldName}
                onBlur={(e) => {
                  const name = e.target.value.trim();
                  if (!name) {
                    // Blank names are rejected: restore the current one.
                    e.currentTarget.value = worldName;
                    return;
                  }
                  if (name !== worldName) onWorldNameChange(name);
                }}
                style={{
                  width: "100%",
                  marginTop: 4,
                  boxSizing: "border-box",
                  background: "#0f1424",
                  color: "#e6e8ef",
                  border: "1px solid #333",
                  borderRadius: 4,
                  padding: "4px 6px",
                  fontSize: 13,
                }}
              />
            </label>
            <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 12 }}>
              <input type="checkbox" checked={isPublic} onChange={(e) => onWorldPublicChange(e.target.checked)} />{" "}
              Public
            </label>
            <div style={{ fontSize: 11, color: "#999", marginTop: 6 }}>
              Public worlds list on /view for anyone to watch.
            </div>
          </div>
        )}

        {tab === "climate" && (
          <div>
            <label style={{ display: "block", marginBottom: 16 }}>
              Sea level: {seaLevelM.toFixed(1)} m
              <input
                type="range"
                min={Math.min(-3000, Math.floor(seaLevelM / 50) * 50)}
                max={Math.max(3000, Math.ceil(seaLevelM / 50) * 50)}
                step={50}
                value={seaLevelM}
                onChange={(e) => onSeaLevelChange(Number(e.target.value))}
                style={{ width: "100%" }}
              />
            </label>

            <label style={{ display: "block", marginBottom: 16 }}>
              Solar heat: {solarMultiplier.toFixed(2)}×
              <input
                type="range"
                min={0.25}
                max={2.0}
                step={0.05}
                value={solarMultiplier}
                onChange={(e) => onSolarMultiplierChange(Number(e.target.value))}
                style={{ width: "100%" }}
              />
            </label>

            <label style={{ display: "block", marginBottom: 6 }}>
              Ice Age Frequency: {iceAgePeriodYears === 0 ? "Never" : `every ${iceAgePeriodYears.toLocaleString()} yr`}
              <input
                type="range"
                min={0}
                max={ICE_AGE_MAX_YEARS}
                step={ICE_AGE_STEP_YEARS}
                value={iceAgePeriodYears}
                onChange={(e) => onIceAgePeriodChange(Number(e.target.value))}
                style={{ width: "100%" }}
              />
            </label>
            <div style={{ fontSize: 11, color: "#999", marginBottom: 16 }}>
              {iceAgePeriodYears === 0
                ? "No glacial cycle — climate is driven only by tectonics, insolation and the solar-heat slider."
                : "Full period of a slow glacial↔interglacial temperature swing. Glacial maxima cool the whole world, spread polar ice over the sea, and lower sea level as ice sheets lock up ocean water."}
            </div>

            <div style={{ borderTop: "1px solid #333", paddingTop: 14, marginBottom: 16 }}>
              <label style={{ display: "block", marginBottom: 6 }}>
                Rain that bypasses surface transport: {Math.round(groundwaterShare * 100)}%
                <input
                  type="range"
                  min={0}
                  max={1}
                  step={0.05}
                  value={groundwaterShare}
                  onChange={(e) => onGroundwaterShareChange(Number(e.target.value))}
                  style={{ width: "100%" }}
                />
              </label>
              <div style={{ fontSize: 11, color: "#999" }}>
                Share of rain runoff that travels as groundwater past lakes and closed basins and re-enters rivers
                downstream. Default from the global baseflow index (Xie et al. 2024). Applies from the next step.
              </div>
            </div>

            <div style={{ borderTop: "1px solid #333", paddingTop: 14 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={simulateClimateBiomes}
                  onChange={(e) => onSimulateClimateBiomesChange(e.target.checked)}
                />
                Simulate climate &amp; biomes
              </label>
              {!simulateClimateBiomes && (
                <div style={{ fontSize: 11, color: "#999", marginTop: 8 }}>
                  While this is off the world's climate is not kept current, so the biome maps, the climate
                  overlays and the hex export are disabled. Turn it on and advance one step to recalculate them.
                </div>
              )}
              {bothSimsOff && (
                <div style={{ fontSize: 11, color: "#999", marginTop: 8 }}>
                  Both this and "Simulate plate movement" (Tectonics tab) are off — stepping will only advance elapsed
                  years, nothing else changes.
                </div>
              )}
            </div>

          </div>
        )}

        {tab === "planet" && (
          <PlanetControlsTab values={planet} diagnostics={planetDiagnostics} onChange={onPlanetChange} />
        )}

        {tab === "erosion" && (
          <div>
            {tuningResetRow}
            {TUNING_GROUPS.filter((g) => g.tab === "erosion").map((g) => tuningGroup(g.heading, g.knobs))}
          </div>
        )}

        {tab === "tectonics" && (
          <div>
            <label style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, cursor: "pointer" }}>
              <input
                type="checkbox"
                checked={simulatePlateMovement}
                onChange={(e) => onSimulatePlateMovementChange(e.target.checked)}
              />
              Simulate plate movement
            </label>
            {bothSimsOff && (
              <div style={{ fontSize: 11, color: "#999", marginBottom: 8 }}>
                Both this and "Simulate climate &amp; biomes" (Climate tab) are off — stepping will only advance elapsed
                years, nothing else changes.
              </div>
            )}

            <div style={{ borderTop: "1px solid #333", paddingTop: 14, marginTop: 6 }}>
              <label style={{ display: "block", marginBottom: 6 }}>Fault deformation model</label>
              <select
                value={faultDeformationMode}
                onChange={(e) => onFaultDeformationModeChange(e.target.value)}
                style={selectStyle}
              >
                <option value="fault">Along fault lines (default)</option>
                <option value="boundary">Boundary bands (classic)</option>
                <option value="both">Both (superimposed)</option>
              </select>
              <div style={{ fontSize: 11, color: "#999", marginTop: 8 }}>
                {faultDeformationMode === "boundary"
                  ? "Uplift / rifting apply as smooth bands at the plate-polygon edge -- the pre-faults-rework behaviour."
                  : faultDeformationMode === "fault"
                    ? "Boundary uplift / rifting concentrates onto active fault traces, and the fault relief layer is scaled up to carry it. Faults spawn boundary-hugging, so the collision zone reads as fault-tracking ridges rather than one smooth swell."
                    : "Boundary bands at full strength plus the scaled-up fault relief layer on top."}
              </div>
              {tuningGroup("Fault-based tectonics", FAULT_ONLY_KNOBS, faultDeformationMode === "boundary")}
              {faultDeformationMode === "boundary" && (
                <div style={{ fontSize: 11, color: "#999", marginTop: -4, marginBottom: 4 }}>
                  Disabled in "Boundary bands" mode — deformation there comes entirely from the smooth
                  polygon-edge bands, not fault traces, so this knob has no effect.
                </div>
              )}
            </div>

            <div style={{ borderTop: "1px solid #333", paddingTop: 14, marginTop: 14 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={splitMethod === "rift_lines"}
                  onChange={(e) => onSplitMethodChange(e.target.checked ? "rift_lines" : "great_circle")}
                />
                Split plates along rift lines (RFC 0018)
              </label>
              <div style={{ fontSize: 11, color: "#999", marginTop: 8 }}>
                {splitMethod === "rift_lines"
                  ? "Plates accumulate extensional strain along weak pulled-apart lines and split when a line breaks."
                  : "Off: plates split instantaneously along a great circle between mantle-flow regimes (classic)."}
              </div>
            </div>

            <div style={{ borderTop: "1px solid #333", paddingTop: 14, marginTop: 14 }}>
              <label style={{ display: "flex", alignItems: "center", gap: 8, cursor: "pointer" }}>
                <input
                  type="checkbox"
                  checked={debugDiagnostics}
                  onChange={(e) => onDebugDiagnosticsChange(e.target.checked)}
                />
                Record debug diagnostics
              </label>
              <div style={{ fontSize: 11, color: "#999", marginTop: 8 }}>
                Books every step phase's crust and mantle-lithosphere change into the world's
                phase budget (see python -m app.phase_budget_diagnostics). Debug-only; slows
                stepping a little.
              </div>
            </div>

            <div style={{ borderTop: "1px solid #333", paddingTop: 14, marginTop: 14 }}>
              {tuningResetRow}
              {TUNING_GROUPS.filter((g) => g.tab === "tectonics").map((g) => tuningGroup(g.heading, g.knobs))}
            </div>
          </div>
        )}
    </ModalShell>
  );
}
