import { LIVE_PLANET_KEYS } from "./api";
import type { AtmosphereMode, PlanetDiagnostics, PlanetLiveKey, PlanetValues } from "./api";
import { DEFAULT_PLANET_VALUES } from "./uiDefaults";

interface SliderProps {
  label: string;
  value: number;
  display: string;
  min: number;
  max: number;
  step: number;
  disabled?: boolean;
  note?: string;
  onChange: (value: number) => void;
}

function PlanetSlider({ label, value, display, min, max, step, disabled, note, onChange }: SliderProps) {
  return (
    <label style={{ display: "block", marginBottom: 12, fontSize: 12, opacity: disabled ? 0.6 : 1 }}>
      <span style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
        <span>{label}</span>
        <span style={{ color: "#8b8fa3" }}>{display}</span>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        title={note}
        onChange={(e) => onChange(Number(e.target.value))}
        style={{ width: "100%" }}
      />
      {note && <span style={{ display: "block", fontSize: 11, color: "#8b8fa3", marginTop: 2 }}>{note}</span>}
    </label>
  );
}

const PLANET_VALUE_KEYS = Object.keys(DEFAULT_PLANET_VALUES) as (keyof PlanetValues)[];

// HTML range inputs snap to `min + k * step`, which never lands on several exact Earth
// defaults (radius 6371 km, gravity 9.81 m/s², 1.01325 bar, 5772 K, 23.9345 h). Without a
// reset, dragging any of those sliders permanently leaves the exact-default short-circuit.
const ALBEDO_SURFACE_ROWS: { label: string; shortKey: PlanetLiveKey; longKey: PlanetLiveKey }[] = [
  { label: "Ground", shortKey: "groundAlbedoShort", longKey: "groundAlbedoLong" },
  { label: "Vegetation", shortKey: "vegetationAlbedoShort", longKey: "vegetationAlbedoLong" },
  { label: "Ocean", shortKey: "oceanAlbedoShort", longKey: "oceanAlbedoLong" },
  { label: "Snow", shortKey: "snowAlbedoShort", longKey: "snowAlbedoLong" },
  { label: "Ice", shortKey: "iceAlbedoShort", longKey: "iceAlbedoLong" },
];

function AtmosphereAndAlbedoControls({
  values,
  onChange,
}: {
  values: PlanetValues;
  onChange: (key: PlanetLiveKey, value: number | AtmosphereMode) => void;
}) {
  const isComposition = values.atmosphereMode === "composition";
  return (
    <>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, marginBottom: 8, fontSize: 12 }}>
        <span>Atmosphere mode</span>
        <select
          value={values.atmosphereMode}
          onChange={(e) => onChange("atmosphereMode", e.target.value as AtmosphereMode)}
          style={{ background: "#1b1d24", color: "#e6e8f0", border: "1px solid #333", borderRadius: 4, fontSize: 11, padding: "2px 6px" }}
        >
          <option value="manual">Manual (pressure &amp; τ)</option>
          <option value="composition">Composition (CO₂ &amp; background)</option>
        </select>
      </div>
      {isComposition ? (
        <>
          <PlanetSlider label="CO₂ concentration (ppm)" value={values.co2Ppm} display={`${Math.round(values.co2Ppm).toLocaleString()} ppm`} min={1} max={100000} step={50} note="First-order proxy mapping CO₂ to effective grey optical depth and total surface pressure." onChange={(v) => onChange("co2Ppm", v)} />
          <PlanetSlider label="Background pressure (non-CO₂)" value={values.backgroundPressureBar} display={`${values.backgroundPressureBar.toFixed(3)} bar`} min={0.05} max={10} step={0.05} note="Earth default is 1.0128447 bar (total 1.01325 bar minus 400 ppm CO₂)." onChange={(v) => onChange("backgroundPressureBar", v)} />
        </>
      ) : (
        <>
          <PlanetSlider label="Surface pressure" value={values.atmospherePressureBar} display={`${values.atmospherePressureBar.toFixed(3)} bar`} min={0.05} max={10} step={0.05} note="Sets air density and moisture: in thin air the same water reads as higher specific humidity, and water boils at a lower temperature. Thicker air also damps seasonal swings. Alone it changes wind speed little." onChange={(v) => onChange("atmospherePressureBar", v)} />
          <PlanetSlider label="Greenhouse effect (effective grey optical depth)" value={values.greenhouseOpticalDepth} display={values.greenhouseOpticalDepth.toFixed(2)} min={0} max={2} step={0.01} note="Grey-atmosphere proxy, not CO₂ concentration." onChange={(v) => onChange("greenhouseOpticalDepth", v)} />
        </>
      )}
      <div style={{ borderTop: "1px solid #2a2d36", marginTop: 6, paddingTop: 8, marginBottom: 8 }}>
        <div style={{ fontSize: 11, fontWeight: 600, marginBottom: 6 }}>
          Per-surface spectral albedos (400–700 nm short / &gt;700 nm long)
        </div>
        {ALBEDO_SURFACE_ROWS.map(({ label, shortKey, longKey }) => (
          <div key={label} style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 8 }}>
            <PlanetSlider label={`${label} (short)`} value={values[shortKey] as number} display={(values[shortKey] as number).toFixed(2)} min={0} max={1} step={0.01} onChange={(v) => onChange(shortKey, v)} />
            <PlanetSlider label={`${label} (long)`} value={values[longKey] as number} display={(values[longKey] as number).toFixed(2)} min={0} max={1} step={0.01} onChange={(v) => onChange(longKey, v)} />
          </div>
        ))}
      </div>
    </>
  );
}

function OrbitSliders({
  values,
  onChange,
}: {
  values: PlanetValues;
  onChange: (key: "eccentricity" | "perihelionLongitudeDeg", value: number) => void;
}) {
  const e = values.eccentricity;
  const meanFlux = e > 0 ? 1 / Math.sqrt(1 - e * e) : 1;
  const periFlux = e > 0 ? 1 / (1 - e) ** 2 : 1;
  const aphFlux = e > 0 ? 1 / (1 + e) ** 2 : 1;
  return (
    <>
      <PlanetSlider
        label="Orbital eccentricity"
        value={e}
        display={`${e.toFixed(3)} (mean ${meanFlux.toFixed(3)}×)`}
        min={0}
        max={0.2}
        step={0.005}
        note={`Default 0 (circular); real Earth is 0.0167. Flux vs semi-major axis: ${periFlux.toFixed(2)}× / ${aphFlux.toFixed(2)}×. Fixed perihelion (no precession cycle).`}
        onChange={(v) => onChange("eccentricity", v)}
      />
      <PlanetSlider
        label="Perihelion season (solar longitude)"
        value={values.perihelionLongitudeDeg}
        display={`${values.perihelionLongitudeDeg.toFixed(1)}°`}
        min={0}
        max={360}
        step={1}
        note="Earth: 282.9° (near N. winter solstice). 90° = N. summer solstice; use Reset to restore exact 282.9°."
        onChange={(v) => onChange("perihelionLongitudeDeg", v)}
      />
    </>
  );
}
const resetButtonStyle = {
  background: "none", border: "1px solid #333", color: "#8b8fa3", cursor: "pointer",
  fontSize: 11, borderRadius: 4, padding: "2px 8px", marginBottom: 10,
} as const;

function MoonControls({ values, onChange }: {
  values: PlanetValues;
  onChange: (key: PlanetLiveKey, value: number) => void;
}) {
  const { moonCount, moonSizeEarthMoons, moonDistanceKm, moonWobbleCoupling } = values;
  return (
    <>
      <PlanetSlider label="Moons" value={moonCount} display={String(moonCount)}
        min={0} max={4} step={1} onChange={(v) => onChange("moonCount", v)} />
      <PlanetSlider label="Moon radius" value={moonSizeEarthMoons} display={`${moonSizeEarthMoons.toFixed(2)}× Moon`}
        min={0} max={2} step={0.05} onChange={(v) => onChange("moonSizeEarthMoons", v)}
        note="Earth has one Moon with a radius of 1,737 km. All moons share its density." />
      <PlanetSlider label="Moon distance" value={moonDistanceKm} display={`${moonDistanceKm.toLocaleString()} km`}
        min={192200} max={768800} step={200} onChange={(v) => onChange("moonDistanceKm", v)}
        note="Centre to centre for all moons. Earth averages 384,400 km. Orbital stability is unchecked." />
      <PlanetSlider label="Moon influence on wobble" value={moonWobbleCoupling}
        display={moonWobbleCoupling === 0 ? "Off" : `${+(moonWobbleCoupling * 100).toFixed(1)}%`}
        min={0} max={1} step={0.05} onChange={(v) => onChange("moonWobbleCoupling", v)}
        note="Off by default. A tidal index above 1 shrinks and shortens the wobble. Below 1, it grows and lengthens. Zero amplitude stays zero." />
    </>
  );
}

export function PlanetAdvancedSection({
  values,
  onChange,
}: {
  values: PlanetValues;
  onChange: (key: keyof PlanetValues, value: number | AtmosphereMode) => void;
}) {
  const dirty = PLANET_VALUE_KEYS.some((key) => values[key] !== DEFAULT_PLANET_VALUES[key]);
  return (
    <div style={{ borderTop: "1px solid #333", marginTop: 8, paddingTop: 12, marginBottom: 8 }}>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 6 }}>
        <span style={{ fontSize: 12, fontWeight: 600 }}>Planet</span>
        {dirty && (
          <button
            type="button"
            style={resetButtonStyle}
            onClick={() => {
              for (const key of PLANET_VALUE_KEYS) {
                if (values[key] !== DEFAULT_PLANET_VALUES[key]) onChange(key, DEFAULT_PLANET_VALUES[key]);
              }
            }}
          >
            Reset to Earth
          </button>
        )}
      </div>
      <div style={{ fontSize: 11, color: "#8b8fa3", marginBottom: 10 }}>
        Earth defaults unless changed. Radius and gravity are fixed for a generated world; the
        other forcing controls can also be edited live from Controls → Planet. These are
        first-order proxies, not a full climate or planet-formation model.
      </div>
      <PlanetSlider label="Planet radius" value={values.planetRadiusKm} display={`${Math.round(values.planetRadiusKm)} km (${(values.planetRadiusKm / 6371).toFixed(2)} R⊕)`} min={2548.4} max={15927.5} step={50} note="Rescales geometry, cell areas, water volumes and ledgers as R², and interior depths as R." onChange={(v) => onChange("planetRadiusKm", v)} />
      <PlanetSlider label="Surface gravity" value={values.surfaceGravityMS2} display={`${values.surfaceGravityMS2.toFixed(2)} m/s² (${(values.surfaceGravityMS2 / 9.81).toFixed(2)} g)`} min={1.962} max={29.43} step={0.05} note="Sets the atmosphere's thickness and thermal winds; scales explicit g terms, erosion driving rates and crust/mantle thickness caps (clip(g⊕/g, 0.5–2.0))." onChange={(v) => onChange("surfaceGravityMS2", v)} />
      <AtmosphereAndAlbedoControls values={values} onChange={(k, v) => onChange(k, v)} />
      <PlanetSlider label="Water (× world baseline)" value={values.waterInventoryMultiplier} display={`${values.waterInventoryMultiplier.toFixed(2)}×`} min={0} max={5} step={0.05} note="0 is a dry world; live edits below trapped ice/lake water are rejected." onChange={(v) => onChange("waterInventoryMultiplier", v)} />
      <PlanetSlider label="Sun amount (bolometric)" value={values.solarMultiplier} display={`${values.solarMultiplier.toFixed(2)}×`} min={0.25} max={2} step={0.05} note="Fourth-root radiative scaling of the calibrated baseline." onChange={(v) => onChange("solarMultiplier", v)} />
      <PlanetSlider label="Star temperature" value={values.starTemperatureK} display={`${Math.round(values.starTemperatureK)} K`} min={2500} max={15000} step={100} note="Blackbody colour proxy; 5772 K is the Sun." onChange={(v) => onChange("starTemperatureK", v)} />
      <PlanetSlider label="Obliquity wobble amplitude" value={values.obliquityWobbleDeg} display={`±${values.obliquityWobbleDeg.toFixed(1)}°`} min={0} max={30} step={0.5} note="Earth-like preset: 1.2° on a 41,000 yr cycle." onChange={(v) => onChange("obliquityWobbleDeg", v)} />
      <PlanetSlider label="Obliquity wobble period" value={values.obliquityWobblePeriodYears} display={`${Math.round(values.obliquityWobblePeriodYears).toLocaleString()} yr`} min={1000} max={1000000} step={1000} onChange={(v) => onChange("obliquityWobblePeriodYears", v)} />
      <MoonControls values={values} onChange={onChange} />
      <PlanetSlider label="Rotation period (sidereal)" value={values.dayLengthHours} display={`${values.dayLengthHours.toFixed(2)} h`} min={4} max={240} step={0.5} note="Earth's sidereal day is 23.9345 h; affects Coriolis and pressure belts." onChange={(v) => onChange("dayLengthHours", v)} />
      <PlanetSlider label="Year length (Earth years)" value={values.yearLengthEarthYears} display={`${values.yearLengthEarthYears.toFixed(2)} yr (${Math.round(values.yearLengthEarthYears * 365.25)} d)`} min={0.1} max={20} step={0.1} note="Saturating seasonal response on a circular orbit; sea-ice growth/melt scales per orbit." onChange={(v) => onChange("yearLengthEarthYears", v)} />
      <OrbitSliders values={values} onChange={(k, v) => onChange(k, v)} />
    </div>
  );
}

function Readout({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "flex", justifyContent: "space-between", gap: 8, fontSize: 11, padding: "2px 0" }}>
      <span style={{ color: "#8b8fa3" }}>{label}</span>
      <span>{value}</span>
    </div>
  );
}

export function PlanetControlsTab({
  values,
  diagnostics,
  onChange,
}: {
  values: PlanetValues;
  diagnostics: PlanetDiagnostics | null;
  onChange: (key: PlanetLiveKey, value: number | AtmosphereMode) => void;
}) {
  const rgb = diagnostics?.star_rgb ?? [255, 255, 255];
  const dirty = LIVE_PLANET_KEYS.some((key) => values[key] !== DEFAULT_PLANET_VALUES[key]);
  return (
    <div>
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: 10 }}>
        <span style={{ fontSize: 11, color: "#8b8fa3" }}>
          Live planetary forcing controls. Changes apply to future climate and erosion steps;
          radius and gravity are fixed at generation.
        </span>
        {dirty && (
          <button
            type="button"
            style={resetButtonStyle}
            title="Resets live planet fields to Earth defaults; solar amount is on the Climate tab."
            onClick={() => {
              for (const key of LIVE_PLANET_KEYS) {
                if (values[key] !== DEFAULT_PLANET_VALUES[key]) onChange(key, DEFAULT_PLANET_VALUES[key]);
              }
            }}
          >
            Reset to Earth
          </button>
        )}
      </div>
      <PlanetSlider label="Planet radius" value={values.planetRadiusKm} display={`${Math.round(values.planetRadiusKm)} km (${(values.planetRadiusKm / 6371).toFixed(2)} R⊕)`} min={2548.4} max={15927.5} step={50} note="Live-editable. Rescales geometry, cell areas, water volumes and ledgers as R²." onChange={(v) => onChange("planetRadiusKm", v)} />
      <PlanetSlider label="Surface gravity" value={values.surfaceGravityMS2} display={`${values.surfaceGravityMS2.toFixed(2)} m/s² (${(values.surfaceGravityMS2 / 9.81).toFixed(2)} g)`} min={1.962} max={29.43} step={0.05} note="Live-editable. Rejected if existing crust/mantle columns exceed the new gravity cap." onChange={(v) => onChange("surfaceGravityMS2", v)} />
      <AtmosphereAndAlbedoControls values={values} onChange={onChange} />
      <PlanetSlider label="Water (× world baseline)" value={values.waterInventoryMultiplier} display={`${values.waterInventoryMultiplier.toFixed(2)}×`} min={0} max={5} step={0.05} onChange={(v) => onChange("waterInventoryMultiplier", v)} />
      <PlanetSlider label="Star temperature" value={values.starTemperatureK} display={`${Math.round(values.starTemperatureK)} K`} min={2500} max={15000} step={100} onChange={(v) => onChange("starTemperatureK", v)} />
      <PlanetSlider label="Obliquity wobble amplitude" value={values.obliquityWobbleDeg} display={`±${values.obliquityWobbleDeg.toFixed(1)}°`} min={0} max={30} step={0.5} onChange={(v) => onChange("obliquityWobbleDeg", v)} />
      <PlanetSlider label="Obliquity wobble period" value={values.obliquityWobblePeriodYears} display={`${Math.round(values.obliquityWobblePeriodYears).toLocaleString()} yr`} min={1000} max={1000000} step={1000} onChange={(v) => onChange("obliquityWobblePeriodYears", v)} />
      <MoonControls values={values} onChange={onChange} />
      <PlanetSlider label="Rotation period (sidereal)" value={values.dayLengthHours} display={`${values.dayLengthHours.toFixed(2)} h`} min={4} max={240} step={0.5} onChange={(v) => onChange("dayLengthHours", v)} />
      <PlanetSlider label="Year length (Earth years)" value={values.yearLengthEarthYears} display={`${values.yearLengthEarthYears.toFixed(2)} yr (${Math.round(values.yearLengthEarthYears * 365.25)} d)`} min={0.1} max={20} step={0.1} onChange={(v) => onChange("yearLengthEarthYears", v)} />
      <OrbitSliders values={values} onChange={(k, v) => onChange(k, v)} />

      {diagnostics && (
        <div style={{ borderTop: "1px solid #333", marginTop: 12, paddingTop: 10 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 8, fontSize: 12 }}>
            <span
              aria-label="Star colour swatch"
              style={{
                width: 18,
                height: 18,
                borderRadius: 9,
                border: "1px solid #555",
                background: `rgb(${rgb[0]}, ${rgb[1]}, ${rgb[2]})`,
              }}
            />
            <span>Derived diagnostics</span>
          </div>
          <Readout label="Planet mass" value={`${diagnostics.planet_mass_earth.toFixed(2)} M⊕`} />
          <Readout label="Implied bulk density" value={`${diagnostics.bulk_density_earth.toFixed(2)}× Earth`} />
          <Readout label="Radiative / greenhouse factor" value={`${diagnostics.radiative_factor.toFixed(3)}×`} />
          <Readout label="Spectral gain / ice contrast" value={`${diagnostics.spectral_gain.toFixed(3)} / ${diagnostics.ice_contrast.toFixed(3)}`} />
          <Readout label="Tidal index / wave factor" value={`${diagnostics.tidal_index.toPrecision(3)} / ${diagnostics.tidal_erosion_factor.toFixed(2)}×`} />
          <Readout label="Lunar equilibrium range" value={`${diagnostics.tidal_range_m.toPrecision(3)} m`} />
          <div style={{ fontSize: 11, color: "#8b8fa3", marginBottom: 4 }}>
            High to low with aligned moons. Hypothetical on dry worlds. Local tides can differ.
          </div>
          <Readout label="Effective wobble" value={`±${diagnostics.effective_obliquity_wobble_deg.toFixed(2)}°`} />
          <Readout label="Effective period" value={`${Math.round(diagnostics.effective_obliquity_wobble_period_years).toLocaleString()} Earth yr`} />
          <Readout label="Effective obliquity" value={`${diagnostics.effective_axial_tilt_deg.toFixed(2)}°`} />
          <Readout label="Water boiling point" value={`${diagnostics.boiling_point_c.toFixed(1)} °C`} />
          <Readout label="Year length" value={`${diagnostics.year_length_days.toFixed(1)} Earth days`} />
          <Readout label="Orbit mean / peri / aph flux" value={`${diagnostics.orbit_mean_flux_factor.toFixed(4)}× / ${diagnostics.perihelion_flux_ratio.toFixed(2)}× / ${diagnostics.aphelion_flux_ratio.toFixed(2)}×`} />
          <Readout label="Liquid ocean / trapped water" value={`${diagnostics.liquid_ocean_water_volume_m3.toExponential(2)} / ${diagnostics.trapped_water_volume_m3.toExponential(2)} m³`} />
          <Readout label="Total water / Earth oceans" value={`${diagnostics.ocean_water_volume_m3.toExponential(2)} m³ (${diagnostics.earth_ocean_equivalent.toFixed(2)}×)`} />
          {diagnostics.validity_warnings.length > 0 && (
            <div style={{ marginTop: 8, padding: "6px 8px", border: "1px solid #7a4a1d", borderRadius: 4, background: "#2a1c10", fontSize: 11, color: "#ffd7a8" }}>
              {diagnostics.validity_warnings.map((warning) => (
                <div key={warning}>{warning}</div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
