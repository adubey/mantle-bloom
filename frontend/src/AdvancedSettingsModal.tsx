import GenerateOptionCheckbox from "./GenerateOptionCheckbox";
import VoronoiPreview from "./VoronoiPreview";
import ModalShell from "./ModalShell";
import { PlanetAdvancedSection } from "./PlanetControls";
import type { AtmosphereMode, PlanetValues } from "./api";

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
  // App.tsx passes its own generateMode verbatim even though the "Advanced settings" button is
  // hidden entirely in that tab (see App.tsx).
  generateMode: "random" | "human" | "premade" | "debug";
  sketchImageDataUrl: string | null;
  seed: number;
  axialTiltDeg: number;
  initialSoilMaturityPercent: number;
  // Craton-first terrain and synthetic relief default on for the Random tab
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

// The "Advanced settings" sub-window opened from the "Generate World" dialog (see App.tsx),
// holding the less commonly tweaked generation options -- unlike ControlsModal, these only
// take effect on the next Generate, not immediately. Controlled from App.tsx's own state (not
// local state here) since Generate itself reads these same values.
export default function AdvancedSettingsModal({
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
  axialTiltDeg,
  initialSoilMaturityPercent,
  cratonsFirst,
  syntheticRelief,
  keepLandOffPoles,
  planet,
  onPlanetChange,
  onLandPercentChange,
  onContinentalPercentChange,
  onAutoPlatesChange,
  onNumPlatesChange,
  onVoronoiPointsChange,
  onAxialTiltDegChange,
  onInitialSoilMaturityPercentChange,
  onCratonsFirstChange,
  onSyntheticReliefChange,
  onKeepLandOffPolesChange,
  onClose,
}: Props) {
  // A painted world (Human-made, #1161) lays its plates over the painting without Voronoi
  // points, and its land is the painting, so only premade sketches preview a tiling and only
  // Random worlds read the land and continental sliders.
  const showVoronoiPreview = generateMode === "premade" && sketchImageDataUrl != null;
  const painted = generateMode === "human";

  return (
    <ModalShell title="Advanced settings" onClose={onClose} maxWidth="66vw" zIndex={200}>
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

        <label style={{ display: "block", marginBottom: showVoronoiPreview ? 8 : 16 }}>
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
          <div style={{ marginBottom: 16 }}>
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

        <PlanetAdvancedSection values={planet} onChange={onPlanetChange} />

        <label style={{ display: "block", marginBottom: 16 }}>
          Axial tilt: {axialTiltDeg}°
          <input
            type="range"
            min={0}
            max={90}
            step={0.5}
            value={axialTiltDeg}
            onChange={(e) => onAxialTiltDegChange(Number(e.target.value))}
            style={{ width: "100%" }}
          />
        </label>

        <label style={{ display: "block", marginBottom: 16 }}>
          Initial soil maturity: {initialSoilMaturityPercent}%
          <input
            type="range"
            min={0}
            max={100}
            value={initialSoilMaturityPercent}
            onChange={(e) => onInitialSoilMaturityPercentChange(Number(e.target.value))}
            style={{ width: "100%" }}
          />
          <div style={{ fontSize: 11, color: "#999", marginTop: 4 }}>
            0% starts fully barren (bare rock, no soil) -- soil then forms gradually as the
            world steps forward. Higher values start with some soil already in place.
          </div>
        </label>

    </ModalShell>
  );
}
