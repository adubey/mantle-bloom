import { useState } from "react";
import GenerateOptionCheckbox from "./GenerateOptionCheckbox";
import VoronoiPreview from "./VoronoiPreview";
import ModalShell from "./ModalShell";
import {
  AtmosphereAndAlbedoControls,
  MoonControls,
  OrbitSliders,
  PLANET_VALUE_KEYS,
  PlanetSlider,
  resetButtonStyle,
} from "./PlanetControls";
import type { AtmosphereMode, PlanetValues } from "./api";
import { DEFAULT_AXIAL_TILT_DEG, DEFAULT_PLANET_VALUES } from "./uiDefaults";

type AdvancedTab = "plates" | "planet" | "atmosphere" | "sun" | "moons" | "seasons";

const ADVANCED_TABS: { id: AdvancedTab; label: string }[] = [
  { id: "plates", label: "Plate Generation" },
  { id: "planet", label: "Planet" },
  { id: "atmosphere", label: "Atmosphere" },
  { id: "sun", label: "Sun" },
  { id: "moons", label: "Moons" },
  { id: "seasons", label: "Year & Seasons" },
];

interface Props {
  landPercent: number;
  continentalPercent: number;
  autoPlates: boolean;
  numPlates: number;
  minPlates: number;
  maxPlates: number;
  // The "Voronoi points" slider -- the total number of Voronoi seed points the plate tiling
  // scatters before merging cells down to the plate count (see backend
  // lithosphere_plate.generate_plates' voronoi_points param). Applies to both Random and
  // Human-made generation.
  voronoiPoints: number;
  minVoronoiPoints: number;
  maxVoronoiPoints: number;
  // The plate count the Human-made Voronoi preview should merge down to -- the explicit
  // `numPlates` when "Auto" is off, or App.tsx's DEFAULT_PLATES stand-in when it's on (the
  // real auto count is only known seed-side at generation time).
  effectivePlateCount: number;
  // The current premade sketch and Generate World tab, used to decide whether -- and what --
  // to show in the Voronoi preview below the slider, and which sliders apply. Widened to accept "debug" too since
  // App.tsx passes its own generateMode verbatim even though the "Advanced..." button is
  // hidden outside Configure (see App.tsx).
  generateMode: "random" | "human" | "premade" | "debug";
  sketchImageDataUrl: string | null;
  seed: number;
  axialTiltDeg: number;
  initialSoilMaturityPercent: number;
  // Craton-first terrain and synthetic relief default on for the Configure tab
  // (#597); Advanced is the only place to turn them off.
  cratonsFirst: boolean;
  syntheticRelief: boolean;
  keepLandOffPoles: boolean;
  planet: PlanetValues;
  onPlanetChange: (key: keyof PlanetValues, v: number | AtmosphereMode) => void;
  onLandPercentChange: (v: number) => void;
  onContinentalPercentChange: (v: number) => void;
  onAutoPlatesChange: (v: boolean) => void;
  onNumPlatesChange: (v: number) => void;
  onVoronoiPointsChange: (v: number) => void;
  onAxialTiltDegChange: (v: number) => void;
  onInitialSoilMaturityPercentChange: (v: number) => void;
  onCratonsFirstChange: (v: boolean) => void;
  onSyntheticReliefChange: (v: boolean) => void;
  onKeepLandOffPolesChange: (v: boolean) => void;
  onClose: () => void;
}

function PlateGenerationTab({
  landPercent,
  continentalPercent,
  autoPlates,
  numPlates,
  minPlates,
  maxPlates,
  voronoiPoints,
  minVoronoiPoints,
  maxVoronoiPoints,
  effectivePlateCount,
  generateMode,
  sketchImageDataUrl,
  seed,
  cratonsFirst,
  syntheticRelief,
  keepLandOffPoles,
  onLandPercentChange,
  onContinentalPercentChange,
  onAutoPlatesChange,
  onNumPlatesChange,
  onVoronoiPointsChange,
  onCratonsFirstChange,
  onSyntheticReliefChange,
  onKeepLandOffPolesChange,
}: Pick<
  Props,
  | "landPercent"
  | "continentalPercent"
  | "autoPlates"
  | "numPlates"
  | "minPlates"
  | "maxPlates"
  | "voronoiPoints"
  | "minVoronoiPoints"
  | "maxVoronoiPoints"
  | "effectivePlateCount"
  | "generateMode"
  | "sketchImageDataUrl"
  | "seed"
  | "cratonsFirst"
  | "syntheticRelief"
  | "keepLandOffPoles"
  | "onLandPercentChange"
  | "onContinentalPercentChange"
  | "onAutoPlatesChange"
  | "onNumPlatesChange"
  | "onVoronoiPointsChange"
  | "onCratonsFirstChange"
  | "onSyntheticReliefChange"
  | "onKeepLandOffPolesChange"
>) {
  // A painted world (Human-made, #1161) lays its plates over the painting without Voronoi
  // points, and its land is the painting, so only premade sketches preview a tiling and only
  // Random worlds read the land and continental sliders.
  const showVoronoiPreview = generateMode === "premade" && sketchImageDataUrl != null;
  const painted = generateMode === "human";

  return (
    <div>
      <label style={{ display: "block", marginBottom: 16 }}>
        Initial land: {landPercent}%
        <input
          type="range"
          min={0}
          max={100}
          value={landPercent}
          disabled={painted}
          onChange={(e) => onLandPercentChange(Number(e.target.value))}
          style={{ width: "100%" }}
        />
      </label>

      <label style={{ display: "block", marginBottom: 16 }}>
        Continental plates: {continentalPercent}%
        <input
          type="range"
          min={0}
          max={100}
          value={continentalPercent}
          disabled={painted}
          onChange={(e) => onContinentalPercentChange(Number(e.target.value))}
          style={{ width: "100%" }}
        />
      </label>

      <GenerateOptionCheckbox
        checked={cratonsFirst}
        onChange={onCratonsFirstChange}
        disabled={generateMode !== "random"}
        title="Craton-first terrain"
      >
        Build continents from cratons before assigning plates. On by default for
        Random worlds; turn it off for the existing plate-first approach.
      </GenerateOptionCheckbox>
      {cratonsFirst && (
        <GenerateOptionCheckbox
          checked={syntheticRelief}
          onChange={onSyntheticReliefChange}
          disabled={generateMode !== "random"}
          title="Relief from a synthetic history"
        >
          Draw mountain belts where cratons once collided and on continents'
          leading edges, with hilly interiors and shelves, instead of noise-shaped
          relief.
        </GenerateOptionCheckbox>
      )}
      <GenerateOptionCheckbox
        checked={keepLandOffPoles}
        onChange={onKeepLandOffPolesChange}
        disabled={generateMode !== "random"}
        title="Keep land away from the poles"
      >
        Rigidly rotate Random worlds so initial land stays outside 10° polar caps.
        If that is impossible, choose an orientation with the least polar land.
        Sketches and premade worlds keep their chosen orientation.
      </GenerateOptionCheckbox>

      <label style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 6, fontSize: 12 }}>
        <input type="checkbox" checked={autoPlates} onChange={(e) => onAutoPlatesChange(e.target.checked)} />
        Number of plates: Auto (seed-based)
      </label>
      {!autoPlates && (
        <label style={{ display: "block", marginBottom: 16 }}>
          Plates: {numPlates}
          <input
            type="range"
            min={minPlates}
            max={maxPlates}
            value={numPlates}
            onChange={(e) => onNumPlatesChange(Number(e.target.value))}
            style={{ width: "100%" }}
          />
        </label>
      )}

      <label style={{ display: "block", marginBottom: showVoronoiPreview ? 8 : 0 }}>
        Voronoi points: {voronoiPoints}
        <input
          type="range"
          min={minVoronoiPoints}
          max={maxVoronoiPoints}
          value={voronoiPoints}
          disabled={painted}
          onChange={(e) => onVoronoiPointsChange(Number(e.target.value))}
          style={{ width: "100%" }}
        />
        <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
          Total Voronoi seed points scattered before the tiling merges them down to the plate
          count. More points give lumpier, more organic plate outlines; fewer give smoother,
          more convex ones.
        </div>
      </label>

      {showVoronoiPreview && (
        <div style={{ marginTop: 8 }}>
          <VoronoiPreview
            sketchImageDataUrl={sketchImageDataUrl!}
            seed={seed}
            numPoints={voronoiPoints}
            plateCount={effectivePlateCount}
            continentalPercent={continentalPercent}
          />
          <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
            Approximate preview of how the plates split over your drawn coastline -- the
            generated world's plates won't match this exactly.
          </div>
        </div>
      )}
    </div>
  );
}

function PlanetBodyTab({
  planet,
  initialSoilMaturityPercent,
  onPlanetChange,
  onInitialSoilMaturityPercentChange,
}: {
  planet: PlanetValues;
  initialSoilMaturityPercent: number;
  onPlanetChange: (key: keyof PlanetValues, v: number | AtmosphereMode) => void;
  onInitialSoilMaturityPercentChange: (v: number) => void;
}) {
  return (
    <div>
      <PlanetSlider
        label="Planet radius"
        value={planet.planetRadiusKm}
        display={`${Math.round(planet.planetRadiusKm)} km (${(planet.planetRadiusKm / 6371).toFixed(2)} R⊕)`}
        min={2548.4}
        max={15927.5}
        step={50}
        note="Rescales geometry, cell areas, water volumes and ledgers as R², and interior depths as R."
        onChange={(v) => onPlanetChange("planetRadiusKm", v)}
      />
      <PlanetSlider
        label="Surface gravity"
        value={planet.surfaceGravityMS2}
        display={`${planet.surfaceGravityMS2.toFixed(2)} m/s² (${(planet.surfaceGravityMS2 / 9.81).toFixed(2)} g)`}
        min={1.962}
        max={29.43}
        step={0.05}
        note="Sets the atmosphere's thickness and thermal winds; scales explicit g terms, erosion driving rates and crust/mantle thickness caps (clip(g⊕/g, 0.5–2.0))."
        onChange={(v) => onPlanetChange("surfaceGravityMS2", v)}
      />
      <PlanetSlider
        label="Water (× world baseline)"
        value={planet.waterInventoryMultiplier}
        display={`${planet.waterInventoryMultiplier.toFixed(2)}×`}
        min={0}
        max={5}
        step={0.05}
        note="0 is a dry world; live edits below trapped ice/lake water are rejected."
        onChange={(v) => onPlanetChange("waterInventoryMultiplier", v)}
      />
      <label style={{ display: "block", marginTop: 12, fontSize: 12 }}>
        <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
          <span>Initial soil maturity</span>
          <span style={{ color: "#8b8fa3" }}>{initialSoilMaturityPercent}%</span>
        </span>
        <input
          type="range"
          min={0}
          max={100}
          value={initialSoilMaturityPercent}
          onChange={(e) => onInitialSoilMaturityPercentChange(Number(e.target.value))}
          style={{ width: "100%" }}
        />
        <span style={{ display: "block", fontSize: 11, color: "#8b8fa3", marginTop: 2 }}>
          0% starts fully barren (bare rock, no soil) -- soil then forms gradually as the
          world steps forward. Higher values start with some soil already in place.
        </span>
      </label>
    </div>
  );
}

function SeasonsTab({
  planet,
  axialTiltDeg,
  onPlanetChange,
  onAxialTiltDegChange,
}: {
  planet: PlanetValues;
  axialTiltDeg: number;
  onPlanetChange: (key: keyof PlanetValues, v: number | AtmosphereMode) => void;
  onAxialTiltDegChange: (v: number) => void;
}) {
  return (
    <div>
      <PlanetSlider
        label="Axial tilt"
        value={axialTiltDeg}
        display={`${axialTiltDeg}°`}
        min={0}
        max={90}
        step={0.5}
        onChange={onAxialTiltDegChange}
      />
      <PlanetSlider
        label="Obliquity wobble amplitude"
        value={planet.obliquityWobbleDeg}
        display={`±${planet.obliquityWobbleDeg.toFixed(1)}°`}
        min={0}
        max={30}
        step={0.5}
        note="Earth-like preset: 1.2° on a 41,000 yr cycle."
        onChange={(v) => onPlanetChange("obliquityWobbleDeg", v)}
      />
      <PlanetSlider
        label="Obliquity wobble period"
        value={planet.obliquityWobblePeriodYears}
        display={`${Math.round(planet.obliquityWobblePeriodYears).toLocaleString()} yr`}
        min={1000}
        max={1000000}
        step={1000}
        onChange={(v) => onPlanetChange("obliquityWobblePeriodYears", v)}
      />
      <PlanetSlider
        label="Rotation period (sidereal)"
        value={planet.dayLengthHours}
        display={`${planet.dayLengthHours.toFixed(2)} h`}
        min={4}
        max={240}
        step={0.5}
        note="Earth's sidereal day is 23.9345 h; affects Coriolis and pressure belts."
        onChange={(v) => onPlanetChange("dayLengthHours", v)}
      />
      <PlanetSlider
        label="Year length (Earth years)"
        value={planet.yearLengthEarthYears}
        display={`${planet.yearLengthEarthYears.toFixed(2)} yr (${Math.round(planet.yearLengthEarthYears * 365.25)} d)`}
        min={0.1}
        max={20}
        step={0.1}
        note="Saturating seasonal response on a circular orbit; sea-ice growth/melt scales per orbit."
        onChange={(v) => onPlanetChange("yearLengthEarthYears", v)}
      />
      <OrbitSliders values={planet} onChange={(k, v) => onPlanetChange(k, v)} />
    </div>
  );
}

// The "Advanced settings" sub-window opened from the "Generate World" dialog (see App.tsx),
// holding generation options organized by tabs -- unlike ControlsModal, these only
// take effect on the next Generate, not immediately. Controlled from App.tsx's own state (not
// local state here) since Generate itself reads these same values.
export default function AdvancedSettingsModal(props: Props) {
  const { planet, axialTiltDeg, onPlanetChange, onAxialTiltDegChange, onClose } = props;
  const [activeTab, setActiveTab] = useState<AdvancedTab>("plates");
  const planetDirty =
    PLANET_VALUE_KEYS.some((key) => planet[key] !== DEFAULT_PLANET_VALUES[key]) ||
    axialTiltDeg !== DEFAULT_AXIAL_TILT_DEG;

  const handleResetPlanet = () => {
    for (const key of PLANET_VALUE_KEYS) {
      if (planet[key] !== DEFAULT_PLANET_VALUES[key]) onPlanetChange(key, DEFAULT_PLANET_VALUES[key]);
    }
    if (axialTiltDeg !== DEFAULT_AXIAL_TILT_DEG) onAxialTiltDegChange(DEFAULT_AXIAL_TILT_DEG);
  };

  return (
    <ModalShell title="Advanced settings" onClose={onClose} width={640} maxWidth="88vw" zIndex={200}>
      <div
        role="tablist"
        aria-label="Advanced settings categories"
        style={{ display: "flex", flexWrap: "wrap", gap: 4, borderBottom: "1px solid #333", marginBottom: 14 }}
      >
        {ADVANCED_TABS.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setActiveTab(tab.id)}
              style={{
                padding: "6px 10px",
                fontSize: 12,
                border: "none",
                background: "none",
                cursor: "pointer",
                color: active ? "#e6e8ef" : "#8b8fa3",
                borderBottom: active ? "2px solid #5b8cff" : "2px solid transparent",
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      {activeTab !== "plates" && (
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
          <span style={{ fontSize: 11, color: "#8b8fa3" }}>
            Earth defaults unless changed. These can also be edited on a generated world from Controls → Planet.
          </span>
          {planetDirty && (
            <button type="button" style={{ ...resetButtonStyle, marginBottom: 0, flexShrink: 0 }} onClick={handleResetPlanet}>
              Reset to Earth
            </button>
          )}
        </div>
      )}

      {activeTab === "plates" && <PlateGenerationTab {...props} />}
      {activeTab === "planet" && (
        <PlanetBodyTab
          planet={planet}
          initialSoilMaturityPercent={props.initialSoilMaturityPercent}
          onPlanetChange={onPlanetChange}
          onInitialSoilMaturityPercentChange={props.onInitialSoilMaturityPercentChange}
        />
      )}
      {activeTab === "atmosphere" && (
        <AtmosphereAndAlbedoControls values={planet} onChange={(k, v) => onPlanetChange(k, v)} />
      )}
      {activeTab === "sun" && (
        <div>
          <PlanetSlider
            label="Sun amount (bolometric)"
            value={planet.solarMultiplier}
            display={`${planet.solarMultiplier.toFixed(2)}×`}
            min={0.25}
            max={2}
            step={0.05}
            note="Fourth-root radiative scaling of the calibrated baseline."
            onChange={(v) => onPlanetChange("solarMultiplier", v)}
          />
          <PlanetSlider
            label="Star temperature"
            value={planet.starTemperatureK}
            display={`${Math.round(planet.starTemperatureK)} K`}
            min={2500}
            max={15000}
            step={100}
            note="Blackbody colour proxy; 5772 K is the Sun."
            onChange={(v) => onPlanetChange("starTemperatureK", v)}
          />
        </div>
      )}
      {activeTab === "moons" && <MoonControls values={planet} onChange={(k, v) => onPlanetChange(k, v)} />}
      {activeTab === "seasons" && (
        <SeasonsTab
          planet={planet}
          axialTiltDeg={axialTiltDeg}
          onPlanetChange={onPlanetChange}
          onAxialTiltDegChange={onAxialTiltDegChange}
        />
      )}

      <div style={{ display: "flex", justifyContent: "flex-end", marginTop: 14 }}>
        <button type="button" onClick={onClose}>
          Done
        </button>
      </div>
    </ModalShell>
  );
}
