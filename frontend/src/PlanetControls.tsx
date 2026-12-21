import type { PlanetDiagnostics, PlanetLiveKey, PlanetValues } from "./api";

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

const CREATION_ONLY_NOTE = "Creation-only — geometry/gravity coupling lands in MVS-2; fixed at Earth defaults for now.";

export function PlanetAdvancedSection({
  values,
  onChange,
}: {
  values: PlanetValues;
  onChange: (key: keyof PlanetValues, value: number) => void;
}) {
  return (
    <div style={{ borderTop: "1px solid #333", marginTop: 8, paddingTop: 12, marginBottom: 8 }}>
      <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }}>Planet</div>
      <div style={{ fontSize: 11, color: "#8b8fa3", marginBottom: 10 }}>
        Earth defaults unless changed. Radius and gravity are fixed for a generated world; the
        other forcing controls can also be edited live from Controls → Planet. These are
        first-order proxies, not a full climate or planet-formation model.
      </div>
      <PlanetSlider label="Planet radius" value={values.planetRadiusKm} display={`${Math.round(values.planetRadiusKm)} km (${(values.planetRadiusKm / 6371).toFixed(2)} R⊕)`} min={2548.4} max={15927.5} step={50} disabled note="Creation-only. Geometry wiring lands in MVS-2; fixed at Earth's radius for now." onChange={(v) => onChange("planetRadiusKm", v)} />
      <PlanetSlider label="Surface gravity" value={values.surfaceGravityMS2} display={`${values.surfaceGravityMS2.toFixed(2)} m/s² (${(values.surfaceGravityMS2 / 9.81).toFixed(2)} g)`} min={1.962} max={29.43} step={0.05} disabled note="Creation-only. Gravity/body-force wiring lands in MVS-2; fixed at Earth's gravity for now." onChange={(v) => onChange("surfaceGravityMS2", v)} />
      <PlanetSlider label="Atmosphere pressure" value={values.atmospherePressureBar} display={`${values.atmospherePressureBar.toFixed(3)} bar`} min={0.05} max={10} step={0.05} note="Seasonal heat-capacity damping proxy; also caps saturation at low pressure." onChange={(v) => onChange("atmospherePressureBar", v)} />
      <PlanetSlider label="Greenhouse effect (effective grey optical depth)" value={values.greenhouseOpticalDepth} display={values.greenhouseOpticalDepth.toFixed(2)} min={0} max={2} step={0.01} note="Grey-atmosphere proxy, not CO₂ concentration." onChange={(v) => onChange("greenhouseOpticalDepth", v)} />
      <PlanetSlider label="Water (× world baseline)" value={values.waterInventoryMultiplier} display={`${values.waterInventoryMultiplier.toFixed(2)}×`} min={0} max={5} step={0.05} note="0 is a dry world; live edits below trapped ice/lake water are rejected." onChange={(v) => onChange("waterInventoryMultiplier", v)} />
      <PlanetSlider label="Sun amount (bolometric)" value={values.solarMultiplier} display={`${values.solarMultiplier.toFixed(2)}×`} min={0.25} max={2} step={0.05} note="Fourth-root radiative scaling of the calibrated baseline." onChange={(v) => onChange("solarMultiplier", v)} />
      <PlanetSlider label="Star temperature" value={values.starTemperatureK} display={`${Math.round(values.starTemperatureK)} K`} min={2500} max={15000} step={100} note="Blackbody colour proxy; 5772 K is the Sun." onChange={(v) => onChange("starTemperatureK", v)} />
      <PlanetSlider label="Obliquity wobble amplitude" value={values.obliquityWobbleDeg} display={`±${values.obliquityWobbleDeg.toFixed(1)}°`} min={0} max={30} step={0.5} note="Earth-like preset: 1.2° on a 41,000 yr cycle." onChange={(v) => onChange("obliquityWobbleDeg", v)} />
      <PlanetSlider label="Obliquity wobble period" value={values.obliquityWobblePeriodYears} display={`${Math.round(values.obliquityWobblePeriodYears).toLocaleString()} yr`} min={1000} max={1000000} step={1000} onChange={(v) => onChange("obliquityWobblePeriodYears", v)} />
      <PlanetSlider label="Moons" value={values.moonCount} display={`${Math.round(values.moonCount)}`} min={0} max={4} step={1} onChange={(v) => onChange("moonCount", Math.round(v))} />
      <PlanetSlider label="Moon size (radius × Moon)" value={values.moonSizeEarthMoons} display={`${values.moonSizeEarthMoons.toFixed(2)}×`} min={0} max={2} step={0.05} note="Drives tidal forcing index and coastal wave erosion only." onChange={(v) => onChange("moonSizeEarthMoons", v)} />
      <PlanetSlider label="Rotation period (sidereal)" value={values.dayLengthHours} display={`${values.dayLengthHours.toFixed(2)} h`} min={4} max={240} step={0.5} note="Earth's sidereal day is 23.9345 h; affects Coriolis and pressure belts." onChange={(v) => onChange("dayLengthHours", v)} />
      <PlanetSlider label="Year length (Earth years)" value={values.yearLengthEarthYears} display={`${values.yearLengthEarthYears.toFixed(2)} yr (${Math.round(values.yearLengthEarthYears * 365.25)} d)`} min={0.1} max={20} step={0.1} note="Saturating seasonal response; annual-mean insolation is unchanged at fixed sun amount." onChange={(v) => onChange("yearLengthEarthYears", v)} />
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
  onChange: (key: PlanetLiveKey, value: number) => void;
}) {
  const rgb = diagnostics?.star_rgb ?? [255, 255, 255];
  return (
    <div>
      <div style={{ fontSize: 11, color: "#8b8fa3", marginBottom: 10 }}>
        Live planetary forcing controls. Changes apply to future climate and erosion steps;
        radius and gravity are fixed at generation.
      </div>
      <PlanetSlider label="Planet radius" value={values.planetRadiusKm} display={`${Math.round(values.planetRadiusKm)} km`} min={2548.4} max={15927.5} step={50} disabled note={CREATION_ONLY_NOTE} onChange={() => undefined} />
      <PlanetSlider label="Surface gravity" value={values.surfaceGravityMS2} display={`${values.surfaceGravityMS2.toFixed(2)} m/s²`} min={1.962} max={29.43} step={0.05} disabled note={CREATION_ONLY_NOTE} onChange={() => undefined} />
      <PlanetSlider label="Atmosphere pressure (heat-capacity proxy)" value={values.atmospherePressureBar} display={`${values.atmospherePressureBar.toFixed(3)} bar`} min={0.05} max={10} step={0.05} note="Does not rescale wind pressure gradients or the moisture column in MVS." onChange={(v) => onChange("atmospherePressureBar", v)} />
      <PlanetSlider label="Greenhouse effect (effective grey optical depth)" value={values.greenhouseOpticalDepth} display={values.greenhouseOpticalDepth.toFixed(2)} min={0} max={2} step={0.01} onChange={(v) => onChange("greenhouseOpticalDepth", v)} />
      <PlanetSlider label="Water (× world baseline)" value={values.waterInventoryMultiplier} display={`${values.waterInventoryMultiplier.toFixed(2)}×`} min={0} max={5} step={0.05} onChange={(v) => onChange("waterInventoryMultiplier", v)} />
      <PlanetSlider label="Star temperature" value={values.starTemperatureK} display={`${Math.round(values.starTemperatureK)} K`} min={2500} max={15000} step={100} onChange={(v) => onChange("starTemperatureK", v)} />
      <PlanetSlider label="Obliquity wobble amplitude" value={values.obliquityWobbleDeg} display={`±${values.obliquityWobbleDeg.toFixed(1)}°`} min={0} max={30} step={0.5} onChange={(v) => onChange("obliquityWobbleDeg", v)} />
      <PlanetSlider label="Obliquity wobble period" value={values.obliquityWobblePeriodYears} display={`${Math.round(values.obliquityWobblePeriodYears).toLocaleString()} yr`} min={1000} max={1000000} step={1000} onChange={(v) => onChange("obliquityWobblePeriodYears", v)} />
      <PlanetSlider label="Moons" value={values.moonCount} display={`${Math.round(values.moonCount)}`} min={0} max={4} step={1} onChange={(v) => onChange("moonCount", Math.round(v))} />
      <PlanetSlider label="Moon size (radius × Moon)" value={values.moonSizeEarthMoons} display={`${values.moonSizeEarthMoons.toFixed(2)}×`} min={0} max={2} step={0.05} onChange={(v) => onChange("moonSizeEarthMoons", v)} />
      <PlanetSlider label="Rotation period (sidereal)" value={values.dayLengthHours} display={`${values.dayLengthHours.toFixed(2)} h`} min={4} max={240} step={0.5} onChange={(v) => onChange("dayLengthHours", v)} />
      <PlanetSlider label="Year length (Earth years)" value={values.yearLengthEarthYears} display={`${values.yearLengthEarthYears.toFixed(2)} yr (${Math.round(values.yearLengthEarthYears * 365.25)} d)`} min={0.1} max={20} step={0.1} onChange={(v) => onChange("yearLengthEarthYears", v)} />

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
          <Readout label="Tidal index / wave factor" value={`${diagnostics.tidal_index.toFixed(2)} / ${diagnostics.tidal_erosion_factor.toFixed(2)}×`} />
          <Readout label="Effective obliquity" value={`${diagnostics.effective_axial_tilt_deg.toFixed(2)}°`} />
          <Readout label="Water boiling point" value={`${diagnostics.boiling_point_c.toFixed(1)} °C`} />
          <Readout label="Year length" value={`${diagnostics.year_length_days.toFixed(1)} Earth days`} />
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
