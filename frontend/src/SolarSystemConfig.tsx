import { useRef, useState } from "react";
import type { PointerEvent as ReactPointerEvent } from "react";
import ModalShell from "./ModalShell";
import type { AtmosphereMode, PlanetValues } from "./api";
import { DEFAULT_AXIAL_TILT_DEG, DEFAULT_PLANET_VALUES } from "./uiDefaults";
import { EXOPLANET_PRESETS, solarSystemValuesForPreset } from "./exoplanetPresets";
import {
  DENSITY_WARNING_MAX,
  DENSITY_WARNING_MIN,
  EARTH_RADIUS_KM,
  EARTH_YEAR_DAYS,
  GRAVITY_MAX,
  GRAVITY_MIN,
  ISO_Y_SCALE,
  approxAuFromYear,
  axisLineEndpoints,
  blackbodyRgb,
  equatorArcPaths,
  gravityForEarthDensity,
  impliedBulkDensityEarth,
  impliedMassEarth,
  isSolarSystemModified,
  moonRadiusVisual,
  orbitRadiusVisual,
  planetRadiusVisual,
  pointerOrbitRadius,
  starRadiusVisual,
  starSpectralClass,
  tiltDegFromDrag,
  yearFromOrbitRadiusVisual,
} from "./solarSystemMath";

export type SolarSystemSelection = "star" | "orbit" | "planet" | "tilt" | "rotation" | "moons";

interface Props {
  worldName: string;
  planet: PlanetValues;
  axialTiltDeg: number;
  onWorldNameChange: (value: string) => void;
  onPlanetChange: (key: keyof PlanetValues, value: number | AtmosphereMode) => void;
  onAxialTiltDegChange: (value: number) => void;
  onClose: () => void;
}

const SVG_W = 720;
const SVG_H = 340;
const STAR_X = 108;
const STAR_Y = 178;

const REFERENCE_ORBITS_YR = [0.1, 1, 5, 20];
const MOON_ANGLES_DEG = [208, 32, 310, 140];
const STAR_STARS: Array<[number, number, number]> = [
  [44, 34, 1.1], [156, 28, 0.8], [268, 42, 1.2], [388, 22, 0.9], [512, 38, 1.3],
  [642, 26, 0.9], [688, 86, 1.1], [662, 290, 1.0], [596, 318, 0.8], [462, 306, 1.2],
  [318, 322, 0.9], [198, 298, 1.1], [62, 308, 0.8], [28, 240, 1.0], [292, 82, 0.7],
  [578, 66, 0.8], [430, 56, 0.7], [680, 198, 0.9], [34, 118, 0.7], [228, 250, 0.8],
];

const STAR_PRESETS = [
  { label: "M dwarf", tempK: 3100 },
  { label: "K orange", tempK: 4400 },
  { label: "G Sun", tempK: 5772 },
  { label: "F white", tempK: 6800 },
  { label: "A white", tempK: 9500 },
];

const DAY_PRESETS = [
  { label: "Fast (8 h)", hours: 8 },
  { label: "Earth (23.9 h)", hours: 23.9345 },
  { label: "Slow (72 h)", hours: 72 },
  { label: "Very slow (240 h)", hours: 240 },
];

const SELECTION_TABS: Array<{ id: SolarSystemSelection; label: string }> = [
  { id: "star", label: "Star" },
  { id: "orbit", label: "Orbit & Year" },
  { id: "planet", label: "Planet" },
  { id: "tilt", label: "Tilt & Wobble" },
  { id: "rotation", label: "Rotation (Day)" },
  { id: "moons", label: "Moons" },
];

const chipStyle = (active: boolean) => ({
  padding: "4px 10px",
  fontSize: 11,
  borderRadius: 999,
  cursor: "pointer",
  border: active ? "1px solid #5b8cff" : "1px solid #2f3754",
  background: active ? "rgba(91, 140, 255, 0.2)" : "rgba(255, 255, 255, 0.03)",
  color: active ? "#e6e8ef" : "#9aa3bc",
});

function InspectorSlider({
  label,
  value,
  display,
  min,
  max,
  step,
  onChange,
}: {
  label: string;
  value: number;
  display: string;
  min: number;
  max: number;
  step: number;
  onChange: (value: number) => void;
}) {
  return (
    <label style={{ display: "block", fontSize: 12, flex: 1, minWidth: 180 }}>
      <span style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 2 }}>
        <span>{label}</span>
        <span style={{ color: "#9aa3bc" }}>{display}</span>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        style={{ width: "100%" }}
      />
    </label>
  );
}

function clientToSvg(svg: SVGSVGElement, clientX: number, clientY: number): [number, number] {
  const rect = svg.getBoundingClientRect();
  return [
    ((clientX - rect.left) / (rect.width || 1)) * SVG_W,
    ((clientY - rect.top) / (rect.height || 1)) * SVG_H,
  ];
}

function moonPositions(cx: number, cy: number, planetR: number, count: number) {
  const rx = planetR * 2.0 + 18;
  const ry = planetR * 0.62 + 8;
  const list: Array<{ index: number; x: number; y: number; back: boolean }> = [];
  for (let i = 0; i < count; i += 1) {
    const angle = (MOON_ANGLES_DEG[i % MOON_ANGLES_DEG.length] * Math.PI) / 180;
    const x = cx + rx * Math.cos(angle);
    const y = cy + ry * Math.sin(angle);
    list.push({ index: i, x, y, back: Math.sin(angle) < 0 });
  }
  return { rx, ry, list };
}

function planetSurfaceColors(waterMultiplier: number): { light: string; mid: string; dark: string } {
  if (waterMultiplier <= 0.1) return { light: "#d6b084", mid: "#9e7348", dark: "#3b2615" };
  if (waterMultiplier >= 2.2) return { light: "#7ed2ff", mid: "#2d7ec9", dark: "#0d284d" };
  return { light: "#8fd49c", mid: "#3b82b8", dark: "#122645" };
}

function PlanetInspector({
  planet,
  lockDensity,
  onLockDensityChange,
  onPlanetChange,
}: {
  planet: PlanetValues;
  lockDensity: boolean;
  onLockDensityChange: (locked: boolean) => void;
  onPlanetChange: (key: keyof PlanetValues, value: number | AtmosphereMode) => void;
}) {
  const mass = impliedMassEarth(planet.planetRadiusKm, planet.surfaceGravityMS2);
  const density = impliedBulkDensityEarth(planet.planetRadiusKm, planet.surfaceGravityMS2);
  const densityWarning = density < DENSITY_WARNING_MIN || density > DENSITY_WARNING_MAX;
  return (
    <div>
      <div style={{ display: "flex", gap: 14, flexWrap: "wrap", alignItems: "center", marginBottom: 8, fontSize: 11 }}>
        <label style={{ display: "flex", alignItems: "center", gap: 6, cursor: "pointer" }}>
          <input
            type="checkbox"
            checked={lockDensity}
            onChange={(e) => {
              const next = e.target.checked;
              onLockDensityChange(next);
              if (next) onPlanetChange("surfaceGravityMS2", gravityForEarthDensity(planet.planetRadiusKm));
            }}
          />
          <span>Lock density (Earth-like: g ∝ R)</span>
        </label>
        <span style={{ color: densityWarning ? "#ffd166" : "#9aa3bc" }}>
          {`Mass: ${mass.toFixed(2)} M⊕ · Density: ${density.toFixed(2)}× Earth${densityWarning ? " (unusual)" : ""}`}
        </span>
      </div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 12 }}>
        <InspectorSlider
          label="Planet radius"
          value={planet.planetRadiusKm}
          display={`${Math.round(planet.planetRadiusKm)} km (${(planet.planetRadiusKm / EARTH_RADIUS_KM).toFixed(2)} R⊕)`}
          min={2548.4}
          max={15927.5}
          step={50}
          onChange={(v) => {
            onPlanetChange("planetRadiusKm", v);
            if (lockDensity) onPlanetChange("surfaceGravityMS2", gravityForEarthDensity(v));
          }}
        />
        <InspectorSlider
          label="Surface gravity"
          value={planet.surfaceGravityMS2}
          display={`${planet.surfaceGravityMS2.toFixed(2)} m/s² (${(planet.surfaceGravityMS2 / 9.81).toFixed(2)} g)`}
          min={GRAVITY_MIN}
          max={GRAVITY_MAX}
          step={0.05}
          onChange={(v) => {
            if (lockDensity) onLockDensityChange(false);
            onPlanetChange("surfaceGravityMS2", v);
          }}
        />
        <InspectorSlider
          label="Water inventory"
          value={planet.waterInventoryMultiplier}
          display={`${planet.waterInventoryMultiplier.toFixed(2)}×`}
          min={0}
          max={5}
          step={0.05}
          onChange={(v) => onPlanetChange("waterInventoryMultiplier", v)}
        />
        {planet.atmosphereMode === "composition" ? (
          <div style={{ fontSize: 11, color: "#8b8fa3" }}>
            Surface pressure and greenhouse depth come from the atmosphere composition (Advanced settings).
          </div>
        ) : (
          <>
            <InspectorSlider
              label="Surface pressure"
              value={planet.atmospherePressureBar}
              display={`${planet.atmospherePressureBar.toFixed(2)} bar`}
              min={0.05}
              max={10}
              step={0.05}
              onChange={(v) => onPlanetChange("atmospherePressureBar", v)}
            />
            <InspectorSlider
              label="Greenhouse optical depth"
              value={planet.greenhouseOpticalDepth}
              display={planet.greenhouseOpticalDepth.toFixed(2)}
              min={0}
              max={2}
              step={0.01}
              onChange={(v) => onPlanetChange("greenhouseOpticalDepth", v)}
            />
          </>
        )}
      </div>
    </div>
  );
}

function SolarSystemInspector({
  selected,
  planet,
  axialTiltDeg,
  lockDensity,
  onLockDensityChange,
  onPlanetChange,
  onAxialTiltDegChange,
}: {
  selected: SolarSystemSelection;
  planet: PlanetValues;
  axialTiltDeg: number;
  lockDensity: boolean;
  onLockDensityChange: (locked: boolean) => void;
  onPlanetChange: (key: keyof PlanetValues, value: number | AtmosphereMode) => void;
  onAxialTiltDegChange: (value: number) => void;
}) {
  if (selected === "star") {
    return (
      <div>
        <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
          <InspectorSlider
            label="Star temperature"
            value={planet.starTemperatureK}
            display={`${Math.round(planet.starTemperatureK)} K · ${starSpectralClass(planet.starTemperatureK)}`}
            min={2500}
            max={15000}
            step={100}
            onChange={(v) => onPlanetChange("starTemperatureK", v)}
          />
          <InspectorSlider
            label="Sunlight brightness (bolometric)"
            value={planet.solarMultiplier}
            display={`${planet.solarMultiplier.toFixed(2)}×`}
            min={0.25}
            max={2}
            step={0.05}
            onChange={(v) => onPlanetChange("solarMultiplier", v)}
          />
        </div>
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
          {STAR_PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              style={chipStyle(Math.abs(planet.starTemperatureK - p.tempK) < 150)}
              onClick={() => onPlanetChange("starTemperatureK", p.tempK)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>
    );
  }
  if (selected === "orbit") {
    return (
      <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "center" }}>
        <InspectorSlider
          label="Year length / orbital distance"
          value={planet.yearLengthEarthYears}
          display={`${planet.yearLengthEarthYears.toFixed(2)} yr (${Math.round(planet.yearLengthEarthYears * EARTH_YEAR_DAYS)} d · ~${approxAuFromYear(planet.yearLengthEarthYears).toFixed(2)} AU)`}
          min={0.1}
          max={20}
          step={0.1}
          onChange={(v) => onPlanetChange("yearLengthEarthYears", v)}
        />
          <span style={{ fontSize: 11, color: "#8b8fa3", maxWidth: 260 }}>
          Click or drag along the orbital ring above. Shown distance is log-scaled (not to scale;
          AU assumes a Sun-mass star). At fixed sunlight amount, year length changes seasonal swing
          rather than mean heat.
        </span>
      </div>
    );
  }
  if (selected === "planet") {
    return (
      <PlanetInspector
        planet={planet}
        lockDensity={lockDensity}
        onLockDensityChange={onLockDensityChange}
        onPlanetChange={onPlanetChange}
      />
    );
  }
  if (selected === "tilt") {
    return (
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 12 }}>
        <InspectorSlider
          label="Axial tilt"
          value={axialTiltDeg}
          display={`${axialTiltDeg.toFixed(1)}°`}
          min={0}
          max={90}
          step={0.5}
          onChange={onAxialTiltDegChange}
        />
        <InspectorSlider
          label="Obliquity wobble"
          value={planet.obliquityWobbleDeg}
          display={`±${planet.obliquityWobbleDeg.toFixed(1)}°`}
          min={0}
          max={30}
          step={0.5}
          onChange={(v) => onPlanetChange("obliquityWobbleDeg", v)}
        />
        <InspectorSlider
          label="Wobble period"
          value={planet.obliquityWobblePeriodYears}
          display={`${Math.round(planet.obliquityWobblePeriodYears).toLocaleString()} yr`}
          min={1000}
          max={1000000}
          step={1000}
          onChange={(v) => onPlanetChange("obliquityWobblePeriodYears", v)}
        />
      </div>
    );
  }
  if (selected === "rotation") {
    return (
      <div>
        <InspectorSlider
          label="Rotation period (sidereal day)"
          value={planet.dayLengthHours}
          display={`${planet.dayLengthHours.toFixed(2)} h`}
          min={4}
          max={240}
          step={0.5}
          onChange={(v) => onPlanetChange("dayLengthHours", v)}
        />
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
          {DAY_PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              style={chipStyle(Math.abs(planet.dayLengthHours - p.hours) < 0.6)}
              onClick={() => onPlanetChange("dayLengthHours", p.hours)}
            >
              {p.label}
            </button>
          ))}
        </div>
      </div>
    );
  }
  return (
    <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
      <InspectorSlider
        label="Number of moons"
        value={planet.moonCount}
        display={`${Math.round(planet.moonCount)}`}
        min={0}
        max={4}
        step={1}
        onChange={(v) => onPlanetChange("moonCount", Math.round(v))}
      />
      <InspectorSlider
        label="Moon size (radius × Earth's Moon)"
        value={planet.moonSizeEarthMoons}
        display={`${planet.moonSizeEarthMoons.toFixed(2)}×`}
        min={0}
        max={2}
        step={0.05}
        onChange={(v) => onPlanetChange("moonSizeEarthMoons", v)}
      />
    </div>
  );
}

function PlanetSystemGroup({
  planetX,
  planetY,
  planet,
  axialTiltDeg,
  selected,
  dragging,
  onSelect,
  onStartTiltDrag,
}: {
  planetX: number;
  planetY: number;
  planet: PlanetValues;
  axialTiltDeg: number;
  selected: SolarSystemSelection;
  dragging: "tilt" | "orbit" | null;
  onSelect: (tab: SolarSystemSelection) => void;
  onStartTiltDrag: (e: ReactPointerEvent<Element>) => void;
}) {
  const planetR = planetRadiusVisual(planet.planetRadiusKm);
  const axisHalf = planetR + 40;
  const axis = axisLineEndpoints(planetX, planetY, axisHalf, axialTiltDeg);
  const wobbleMin = axisLineEndpoints(planetX, planetY, axisHalf - 6, axialTiltDeg - planet.obliquityWobbleDeg);
  const wobbleMax = axisLineEndpoints(planetX, planetY, axisHalf - 6, axialTiltDeg + planet.obliquityWobbleDeg);
  const eq = equatorArcPaths(planetX, planetY, planetR, axialTiltDeg);
  const moonCount = Math.round(planet.moonCount);
  const moonR = moonRadiusVisual(planet.moonSizeEarthMoons);
  const moons = moonPositions(planetX, planetY, planetR, moonCount);
  const arrowThickness = 5.5 + Math.max(0, 1 - planet.dayLengthHours / 240) * 3.5;

  const moonStroke = selected === "moons" ? "#ffd479" : "#67708a";
  const eqColor = selected === "rotation" ? "#8bf0ff" : "#4cc8f5";
  const tiltColor = selected === "tilt" ? "#ffd166" : "#d0d8f0";

  return (
    <>
      <ellipse
        cx={planetX}
        cy={planetY}
        rx={moons.rx}
        ry={moons.ry}
        fill="none"
        stroke={selected === "moons" ? "#ffd479" : "#434c6e"}
        strokeWidth={selected === "moons" ? 1.8 : 1}
        strokeDasharray={moonCount === 0 ? "2 5" : undefined}
        opacity={moonCount === 0 ? 0.35 : 0.7}
        style={{ cursor: "pointer" }}
        onClick={() => onSelect("moons")}
      />

      {moons.list.filter((m) => m.back).map((m) => (
        <circle
          key={`back-${m.index}`}
          cx={m.x}
          cy={m.y}
          r={moonR}
          fill="#b5bac9"
          stroke={moonStroke}
          strokeWidth={selected === "moons" ? 1.6 : 0.8}
          style={{ cursor: "pointer" }}
          onClick={() => onSelect("moons")}
        />
      ))}

      {planet.obliquityWobbleDeg > 0 && (
        <path
          d={`M ${planetX},${planetY} L ${wobbleMin.northX},${wobbleMin.northY} A ${axisHalf - 6},${axisHalf - 6} 0 0,1 ${wobbleMax.northX},${wobbleMax.northY} Z`}
          fill="rgba(130, 207, 255, 0.16)"
          stroke="rgba(130, 207, 255, 0.4)"
          strokeWidth="0.8"
        />
      )}

      {/* Back half of thick equator rotation arrow (behind planet) */}
      <path
        d={eq.backPath}
        fill="none"
        stroke={eqColor}
        strokeWidth={arrowThickness}
        strokeLinecap="round"
        opacity={selected === "rotation" ? 0.95 : 0.72}
        style={{ cursor: "pointer" }}
        onClick={() => onSelect("rotation")}
      />
      <path
        d={eq.hitPath}
        fill="none"
        stroke="transparent"
        strokeWidth={18}
        style={{ cursor: "pointer" }}
        onClick={() => onSelect("rotation")}
      />

      <g style={{ cursor: "pointer" }} onClick={() => onSelect("planet")}>
        <circle cx={planetX} cy={planetY} r={planetR + 7} fill="url(#ssc-atmo)" />
        <circle
          cx={planetX}
          cy={planetY}
          r={planetR}
          fill="url(#ssc-planet-shade)"
          stroke={selected === "planet" ? "#ffffff" : "rgba(255,255,255,0.22)"}
          strokeWidth={selected === "planet" ? 2.2 : 1}
        />
      </g>

      {/* Front stub + arrowhead of equator rotation arrow */}
      <g style={{ cursor: "pointer" }} onClick={() => onSelect("rotation")}>
        <path
          d={eq.frontArrowPath}
          fill="none"
          stroke={eqColor}
          strokeWidth={arrowThickness}
          strokeLinecap="round"
        />
        <polygon points={eq.arrowHeadPoints} fill={eqColor} />
      </g>

      {moons.list.filter((m) => !m.back).map((m) => (
        <circle
          key={`front-${m.index}`}
          cx={m.x}
          cy={m.y}
          r={moonR}
          fill="#cdd2df"
          stroke={moonStroke}
          strokeWidth={selected === "moons" ? 1.6 : 0.8}
          style={{ cursor: "pointer" }}
          onClick={() => onSelect("moons")}
        />
      ))}

      <line
        x1={axis.southX}
        y1={axis.southY}
        x2={axis.northX}
        y2={axis.northY}
        stroke={tiltColor}
        strokeWidth={selected === "tilt" ? 2.2 : 1.6}
        strokeDasharray="4 4"
        style={{ cursor: "grab" }}
        onPointerDown={onStartTiltDrag}
      />
      <line
        x1={axis.southX}
        y1={axis.southY}
        x2={axis.northX}
        y2={axis.northY}
        stroke="transparent"
        strokeWidth={14}
        style={{ cursor: dragging === "tilt" ? "grabbing" : "grab" }}
        onPointerDown={onStartTiltDrag}
      />
      <circle
        cx={axis.northX}
        cy={axis.northY}
        r={6.5}
        fill={selected === "tilt" || dragging === "tilt" ? "#ffd166" : "#7aa8ff"}
        stroke="#0b1020"
        strokeWidth="1.5"
        style={{ cursor: "grab" }}
      />
      <circle
        cx={axis.northX}
        cy={axis.northY}
        r={16}
        fill="transparent"
        style={{ cursor: dragging === "tilt" ? "grabbing" : "grab" }}
        onPointerDown={onStartTiltDrag}
        aria-label="Drag to adjust axial tilt"
      />
      <text
        x={axis.northX + 12}
        y={axis.northY - 6}
        fontSize="11"
        fill={tiltColor}
        style={{ cursor: "pointer" }}
        onClick={() => onSelect("tilt")}
      >
        {`${axialTiltDeg.toFixed(1)}° tilt`}
      </text>
      <text x={planetX} y={planetY + planetR + moons.ry + 22} textAnchor="middle" fontSize="11" fill="#e6e8ef">
        {`${(planet.planetRadiusKm / EARTH_RADIUS_KM).toFixed(2)} R⊕ · ${(planet.surfaceGravityMS2 / 9.81).toFixed(2)} g · ${planet.dayLengthHours.toFixed(1)} h day · ${moonCount} moon${moonCount === 1 ? "" : "s"}`}
      </text>
    </>
  );
}

type DragState =
  | { kind: "tilt"; pointerId: number }
  | { kind: "orbit"; pointerId: number; startRadius: number; startOrbitRx: number }
  | null;

export default function SolarSystemConfigModal({
  worldName,
  planet,
  axialTiltDeg,
  onWorldNameChange,
  onPlanetChange,
  onAxialTiltDegChange,
  onClose,
}: Props) {
  const svgRef = useRef<SVGSVGElement | null>(null);
  const [selected, setSelected] = useState<SolarSystemSelection>("planet");
  const [drag, setDrag] = useState<DragState>(null);
  const [selectedPresetName, setSelectedPresetName] = useState("");
  const [lockDensity, setLockDensity] = useState(
    () => Math.abs(impliedBulkDensityEarth(planet.planetRadiusKm, planet.surfaceGravityMS2) - 1) < 0.01,
  );
  const dragging = drag?.kind ?? null;
  const activePreset = EXOPLANET_PRESETS.find((p) => p.name === selectedPresetName) ?? null;

  const [starR, starG, starB] = blackbodyRgb(planet.starTemperatureK);
  const starColor = `rgb(${starR}, ${starG}, ${starB})`;
  const starRadius = starRadiusVisual(planet.solarMultiplier, planet.starTemperatureK);
  const glowRadius = starRadius * (1.75 + Math.min(planet.solarMultiplier, 2) * 0.45);

  const orbitRx = orbitRadiusVisual(planet.yearLengthEarthYears);
  const orbitRy = orbitRx * ISO_Y_SCALE;
  const planetX = STAR_X + orbitRx;
  const planetY = STAR_Y;
  const planetR = planetRadiusVisual(planet.planetRadiusKm);
  const surface = planetSurfaceColors(planet.waterInventoryMultiplier);
  const atmoOpacity = Math.min(0.85, 0.14 + planet.atmospherePressureBar * 0.08 + planet.greenhouseOpticalDepth * 0.12);
  const dirty = isSolarSystemModified(planet, DEFAULT_PLANET_VALUES, axialTiltDeg, DEFAULT_AXIAL_TILT_DEG);

  const handlePointerMove = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (!drag || e.pointerId !== drag.pointerId || !svgRef.current) return;
    const [x, y] = clientToSvg(svgRef.current, e.clientX, e.clientY);
    if (drag.kind === "tilt") {
      onAxialTiltDegChange(tiltDegFromDrag(planetX, planetY, x, y));
    } else {
      const nextRadius = pointerOrbitRadius(STAR_X, STAR_Y, x, y);
      onPlanetChange("yearLengthEarthYears", yearFromOrbitRadiusVisual(drag.startOrbitRx + (nextRadius - drag.startRadius)));
    }
  };

  const handlePointerUp = (e: ReactPointerEvent<SVGSVGElement>) => {
    if (drag && e.pointerId === drag.pointerId) {
      setDrag(null);
    }
  };

  const startTiltDrag = (e: ReactPointerEvent<Element>) => {
    if (e.button !== 0) return;
    e.stopPropagation();
    setSelected("tilt");
    setDrag({ kind: "tilt", pointerId: e.pointerId });
    svgRef.current?.setPointerCapture?.(e.pointerId);
  };

  const startOrbitDrag = (e: ReactPointerEvent<Element>) => {
    if (e.button !== 0 || !svgRef.current) return;
    e.stopPropagation();
    const [x, y] = clientToSvg(svgRef.current, e.clientX, e.clientY);
    setSelected("orbit");
    setDrag({
      kind: "orbit",
      pointerId: e.pointerId,
      startRadius: pointerOrbitRadius(STAR_X, STAR_Y, x, y),
      startOrbitRx: orbitRx,
    });
    svgRef.current.setPointerCapture?.(e.pointerId);
  };

  const handlePresetChange = (presetName: string) => {
    setSelectedPresetName(presetName);
    if (!presetName) {
      handleReset();
      return;
    }
    const preset = EXOPLANET_PRESETS.find((p) => p.name === presetName);
    if (!preset) return;
    const { planet: nextValues, axialTiltDeg: nextTiltDeg } = solarSystemValuesForPreset(preset);
    const keys = Object.keys(DEFAULT_PLANET_VALUES) as (keyof PlanetValues)[];
    for (const key of keys) {
      onPlanetChange(key, nextValues[key]);
    }
    onAxialTiltDegChange(nextTiltDeg);
    onWorldNameChange(preset.name);
    setLockDensity(true);
  };

  const handleReset = () => {
    const keys = Object.keys(DEFAULT_PLANET_VALUES) as (keyof PlanetValues)[];
    for (const key of keys) {
      if (planet[key] !== DEFAULT_PLANET_VALUES[key]) onPlanetChange(key, DEFAULT_PLANET_VALUES[key]);
    }
    if (axialTiltDeg !== DEFAULT_AXIAL_TILT_DEG) onAxialTiltDegChange(DEFAULT_AXIAL_TILT_DEG);
    setSelectedPresetName("");
    setLockDensity(true);
  };

  return (
    <ModalShell title="Solar system config" onClose={onClose} width={760} maxWidth="94vw" maxHeight="92vh" zIndex={210}>
      <div style={{ display: "flex", gap: 12, flexWrap: "wrap", alignItems: "end", marginBottom: 8 }}>
        <label style={{ display: "block", fontSize: 11, color: "#9aa3bc", flex: "1 1 200px" }}>
          Planet name
          <input
            type="text"
            value={worldName}
            onChange={(e) => onWorldNameChange(e.target.value)}
            placeholder="Leave blank for an automatic name"
            style={{ display: "block", width: "100%", marginTop: 3, boxSizing: "border-box" }}
          />
        </label>
        <label style={{ display: "block", fontSize: 11, color: "#9aa3bc", flex: "1 1 220px" }}>
          Exoplanet preset
          <select
            value={selectedPresetName}
            onChange={(e) => handlePresetChange(e.target.value)}
            style={{ display: "block", width: "100%", marginTop: 3, boxSizing: "border-box" }}
          >
            <option value="">Earth (default)</option>
            {EXOPLANET_PRESETS.map((preset) => (
              <option key={preset.name} value={preset.name}>
                {`${preset.name} (${preset.spectralType} · ${preset.planetRadiusEarth.toFixed(2)} R⊕ · ${preset.yearLengthEarthYears.toFixed(2)} yr)`}
              </option>
            ))}
          </select>
        </label>
      </div>
      {activePreset && (
        <div style={{ fontSize: 11, color: "#9aa3bc", marginBottom: 8 }}>
          {`${activePreset.name}: ${activePreset.spectralType} (${activePreset.starTemperatureK} K) · ${activePreset.planetRadiusEarth.toFixed(2)} R⊕ · ${Math.round(activePreset.yearLengthEarthYears * EARTH_YEAR_DAYS)} d · ${activePreset.solarMultiplier.toFixed(2)}× sun. Earth-like density assumed for gravity; moons (0–3), tilt, and wobble are randomized; day length, atmosphere, greenhouse, and water stay at Earth defaults.${activePreset.note ? ` ${activePreset.note}` : ""}`}
        </div>
      )}
      <div style={{ fontSize: 11, color: "#9aa3bc", marginBottom: 10 }}>
        Isometric view <strong style={{ color: "#c9d0e4" }}>(not to scale)</strong> — click the star,
        orbit, planet, moons, or equator arrow to edit, or drag the dotted tilt axis.
      </div>

      <div style={{ border: "1px solid #2b3350", borderRadius: 8, overflow: "hidden", background: "#070b17", marginBottom: 12 }}>
        <svg
          ref={svgRef}
          viewBox={`0 0 ${SVG_W} ${SVG_H}`}
          width="100%"
          role="img"
          aria-label="Isometric solar system configuration diagram (not to scale)"
          style={{ display: "block", touchAction: "none", userSelect: "none" }}
          onPointerMove={handlePointerMove}
          onPointerUp={handlePointerUp}
          onPointerCancel={handlePointerUp}
        >
          <defs>
            <radialGradient id="ssc-space-bg" cx="15%" cy="52%" r="85%">
              <stop offset="0%" stopColor="#121c38" />
              <stop offset="55%" stopColor="#090e1f" />
              <stop offset="100%" stopColor="#050711" />
            </radialGradient>
            <radialGradient id="ssc-star-glow" cx="50%" cy="50%" r="50%">
              <stop offset="0%" stopColor={starColor} stopOpacity={Math.min(0.95, 0.45 + planet.solarMultiplier * 0.25)} />
              <stop offset="45%" stopColor={starColor} stopOpacity={Math.min(0.45, 0.14 + planet.solarMultiplier * 0.16)} />
              <stop offset="100%" stopColor={starColor} stopOpacity="0" />
            </radialGradient>
            <radialGradient id="ssc-planet-shade" cx="22%" cy="38%" r="72%">
              <stop offset="0%" stopColor={surface.light} />
              <stop offset="48%" stopColor={surface.mid} />
              <stop offset="100%" stopColor={surface.dark} />
            </radialGradient>
            <radialGradient id="ssc-atmo" cx="50%" cy="50%" r="50%">
              <stop offset="68%" stopColor="#82cfff" stopOpacity="0" />
              <stop offset="92%" stopColor="#82cfff" stopOpacity={atmoOpacity} />
              <stop offset="100%" stopColor="#82cfff" stopOpacity="0" />
            </radialGradient>
          </defs>

          <rect x="0" y="0" width={SVG_W} height={SVG_H} fill="url(#ssc-space-bg)" />
          {STAR_STARS.map(([sx, sy, sr], idx) => (
            <circle key={idx} cx={sx} cy={sy} r={sr} fill="#dce4ff" opacity={0.35 + (idx % 4) * 0.14} />
          ))}

          {/* Reference isometric orbits (not to scale) */}
          {REFERENCE_ORBITS_YR.map((yr) => {
            const rx = orbitRadiusVisual(yr);
            return (
              <ellipse
                key={yr}
                cx={STAR_X}
                cy={STAR_Y}
                rx={rx}
                ry={rx * ISO_Y_SCALE}
                fill="none"
                stroke="#39446b"
                strokeWidth="1"
                strokeDasharray="3 6"
                opacity={0.45}
              />
            );
          })}

          {/* Interactive orbital path */}
          <ellipse
            cx={STAR_X}
            cy={STAR_Y}
            rx={orbitRx}
            ry={orbitRy}
            fill="none"
            stroke={selected === "orbit" ? "#7aa8ff" : "#53679e"}
            strokeWidth={selected === "orbit" ? 2.5 : 1.75}
            style={{ cursor: "pointer" }}
            onClick={() => setSelected("orbit")}
          />
          <ellipse
            cx={STAR_X}
            cy={STAR_Y}
            rx={orbitRx}
            ry={orbitRy}
            fill="none"
            stroke="transparent"
            strokeWidth={18}
            style={{ cursor: "ew-resize" }}
            onPointerDown={startOrbitDrag}
            aria-label="Orbit path (drag to adjust year length and distance)"
          />

          {/* Distance line between star and planet */}
          <line
            x1={STAR_X + starRadius + 4}
            y1={STAR_Y}
            x2={planetX - planetR - 6}
            y2={planetY}
            stroke={selected === "orbit" ? "#8ab4ff" : "#4b5882"}
            strokeWidth="1.2"
            strokeDasharray="4 4"
          />
          <text
            x={(STAR_X + starRadius + planetX - planetR) / 2}
            y={STAR_Y - 10}
            textAnchor="middle"
            fontSize="11"
            fill="#b6c4ea"
            style={{ cursor: "pointer" }}
            onClick={() => setSelected("orbit")}
          >
            {`~${approxAuFromYear(planet.yearLengthEarthYears).toFixed(2)} AU · ${planet.yearLengthEarthYears.toFixed(1)} yr`}
          </text>

          {/* Star glow (non-interactive so it never blocks orbit clicks/drags) and body */}
          <circle cx={STAR_X} cy={STAR_Y} r={glowRadius} fill="url(#ssc-star-glow)" pointerEvents="none" />
          <g style={{ cursor: "pointer" }} onClick={() => setSelected("star")}>
            <circle
              cx={STAR_X}
              cy={STAR_Y}
              r={starRadius}
              fill={starColor}
              stroke={selected === "star" ? "#ffffff" : "rgba(255,255,255,0.25)"}
              strokeWidth={selected === "star" ? 2.5 : 1}
            />
            <text x={STAR_X} y={STAR_Y + starRadius + 20} textAnchor="middle" fontSize="11" fill="#e6e8ef">
              {`${Math.round(planet.starTemperatureK)} K · ${planet.solarMultiplier.toFixed(2)}×`}
            </text>
          </g>

          <PlanetSystemGroup
            planetX={planetX}
            planetY={planetY}
            planet={planet}
            axialTiltDeg={axialTiltDeg}
            selected={selected}
            dragging={dragging}
            onSelect={setSelected}
            onStartTiltDrag={startTiltDrag}
          />
          <text x={SVG_W - 12} y={SVG_H - 10} textAnchor="end" fontSize="10" fill="#687394">
            Not to scale
          </text>
        </svg>
      </div>

      {/* Selection chips */}
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginBottom: 12 }}>
        {SELECTION_TABS.map((tab) => (
          <button
            key={tab.id}
            type="button"
            aria-pressed={selected === tab.id}
            style={chipStyle(selected === tab.id)}
            onClick={() => setSelected(tab.id)}
          >
            {tab.label}
          </button>
        ))}
        <div style={{ marginLeft: "auto", display: "flex", gap: 8 }}>
          {dirty && (
            <button type="button" style={chipStyle(false)} onClick={handleReset}>
              Reset to Earth
            </button>
          )}
        </div>
      </div>

      <div style={{ borderTop: "1px solid #2b3350", paddingTop: 12, marginBottom: 14, minHeight: 76 }}>
        <SolarSystemInspector
          selected={selected}
          planet={planet}
          axialTiltDeg={axialTiltDeg}
          lockDensity={lockDensity}
          onLockDensityChange={setLockDensity}
          onPlanetChange={onPlanetChange}
          onAxialTiltDegChange={onAxialTiltDegChange}
        />
      </div>

      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <button type="button" onClick={onClose}>
          Done
        </button>
      </div>
    </ModalShell>
  );
}
