import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { PlanetAdvancedSection, PlanetControlsTab } from "../src/PlanetControls";
import { generateWorld, planetValuesFromControls, updateControls, type ControlsState, type PlanetDiagnostics } from "../src/api";
import { DEFAULT_PLANET_VALUES } from "../src/uiDefaults";

describe("Lunar forcing (#1289)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("offers the Earth orbit and both endpoints in generation", () => {
    const edits: Record<string, number | string> = {};
    render(<PlanetAdvancedSection values={DEFAULT_PLANET_VALUES} onChange={(k, v) => { edits[k] = v; }} />);
    const distance = screen.getByLabelText(/Moon distance/) as HTMLInputElement;
    assert.deepEqual([distance.min, distance.value, distance.max, distance.step], ["192200", "384400", "768800", "200"]);
    fireEvent.change(distance, { target: { value: "192200" } });
    fireEvent.change(screen.getByLabelText(/Moon influence/), { target: { value: "0.5" } });
    assert.deepEqual(edits, { moonDistanceKm: 192200, moonWobbleCoupling: 0.5 });
  });

  it("round-trips the same moon inputs through generation and live controls", async (t) => {
    const requests: Record<string, number>[] = [];
    t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
      const body = JSON.parse(String(init.body));
      requests.push(body);
      return Response.json({ type: "done", ...body });
    });
    const planet = { ...DEFAULT_PLANET_VALUES, moonDistanceKm: 192200, moonWobbleCoupling: 0.5 };
    await generateWorld("test", {
      ...planet, seed: 1, continentalFraction: 0.7, landFraction: 0.3, axialTiltDeg: 23.5,
      nodeDensity: 1, initialSoilMaturity: 0, climateDensity: 1, numPlates: null, voronoiPoints: 0,
    });
    await updateControls("test", { planet: { moonDistanceKm: 192200, moonWobbleCoupling: 0.5 } });
    assert.deepEqual(requests[1], { moon_distance_km: 192200, moon_wobble_coupling: 0.5 });
    assert.deepEqual(planetValuesFromControls(requests[0] as unknown as ControlsState), planet);
  });

  it("shows effective diagnostics and resets both live inputs to Earth", () => {
    const edits: Record<string, number | string> = {};
    const values = { ...DEFAULT_PLANET_VALUES, moonDistanceKm: 192200, moonWobbleCoupling: 1 };
    const diagnostics: PlanetDiagnostics = {
      planet_mass_earth: 1, bulk_density_earth: 1, spectral_gain: 1, ice_contrast: 1,
      star_rgb: [255, 255, 255], tidal_index: 8, tidal_erosion_factor: 2.08, tidal_range_m: 4.29,
      effective_obliquity_wobble_deg: 0, effective_obliquity_wobble_period_years: 25056,
      effective_axial_tilt_deg: 23.5, radiative_factor: 1, pressure_factor: 1, year_factor_land: 1,
      year_factor_ocean: 1, boiling_point_c: 100, year_length_days: 365,
      orbit_mean_flux_factor: 1, perihelion_flux_ratio: 1, aphelion_flux_ratio: 1, earth_ocean_volume_m3: 1,
      ocean_water_volume_m3: 1, liquid_ocean_water_volume_m3: 1, trapped_water_volume_m3: 0,
      reference_water_volume_m3: 1, earth_ocean_equivalent: 1, validity_warnings: ["Wobble proxy"],
    };
    render(<PlanetControlsTab values={values} diagnostics={diagnostics}
      onChange={(k, v) => { edits[k] = v; }} />);
    assert.ok(screen.getByText("4.29 m"));
    assert.ok(screen.getByText("Wobble proxy"));
    assert.ok(screen.getByText(/Earth yr$/));
    fireEvent.click(screen.getByText("Reset to Earth"));
    assert.deepEqual(edits, { moonDistanceKm: 384400, moonWobbleCoupling: 0 });
  });
});

describe("Surface pressure (#1287)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("is labelled as surface pressure and explains what it drives", () => {
    render(<PlanetAdvancedSection values={DEFAULT_PLANET_VALUES} onChange={() => {}} />);
    assert.ok(screen.getByLabelText(/Surface pressure/));
    assert.ok(screen.getByText(/Sets air density and moisture/));
    assert.equal(screen.queryByText(/heat-capacity proxy/i), null);
  });
});
