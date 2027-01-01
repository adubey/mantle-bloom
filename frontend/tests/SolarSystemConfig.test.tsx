import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import SolarSystemConfigModal from "../src/SolarSystemConfig";
import { DEFAULT_AXIAL_TILT_DEG, DEFAULT_PLANET_VALUES } from "../src/uiDefaults";
import type { PlanetValues } from "../src/api";
import { orbitRadiusVisual } from "../src/solarSystemMath";
import { EXOPLANET_PRESETS, solarSystemValuesForPreset } from "../src/exoplanetPresets";

function Harness({
  initialName = "18 Scorpii d",
  initialPlanet = DEFAULT_PLANET_VALUES,
  initialTilt = DEFAULT_AXIAL_TILT_DEG,
}: {
  initialName?: string;
  initialPlanet?: PlanetValues;
  initialTilt?: number;
}) {
  const [name, setName] = useState(initialName);
  const [planet, setPlanet] = useState<PlanetValues>(initialPlanet);
  const [tilt, setTilt] = useState(initialTilt);
  return (
    <SolarSystemConfigModal
      worldName={name}
      planet={planet}
      axialTiltDeg={tilt}
      onWorldNameChange={setName}
      onPlanetChange={(k, v) => setPlanet((prev) => ({ ...prev, [k]: v }))}
      onAxialTiltDegChange={setTilt}
      onClose={() => undefined}
    />
  );
}

describe("SolarSystemConfigModal", () => {
  beforeEach(() => {
    resetDom("http://localhost/");
  });

  afterEach(() => {
    cleanup();
  });

  it("initializes density lock unlocked when planet already has custom gravity", () => {
    render(
      <Harness
        initialPlanet={{ ...DEFAULT_PLANET_VALUES, surfaceGravityMS2: 15 }}
      />,
    );
    const checkbox = screen.getByRole("checkbox", { name: /Lock density/i }) as HTMLInputElement;
    assert.equal(checkbox.checked, false);

    // Changing radius while unlocked must preserve the custom gravity.
    const radiusSlider = screen.getByLabelText(/Planet radius/i) as HTMLInputElement;
    const gravitySlider = screen.getByLabelText(/Surface gravity/i) as HTMLInputElement;
    fireEvent.change(radiusSlider, { target: { value: "8000" } });
    assert.equal(Number(gravitySlider.value), 15);
  });

  it("unlocks on manual gravity edit and re-locks on Reset to Earth", () => {
    render(<Harness />);
    const checkbox = screen.getByRole("checkbox", { name: /Lock density/i }) as HTMLInputElement;
    const gravitySlider = screen.getByLabelText(/Surface gravity/i) as HTMLInputElement;
    assert.equal(checkbox.checked, true);

    fireEvent.change(gravitySlider, { target: { value: "15" } });
    assert.equal(checkbox.checked, false);

    fireEvent.click(screen.getByRole("button", { name: "Reset to Earth" }));
    assert.equal(checkbox.checked, true);
    assert.equal(Number(gravitySlider.value), DEFAULT_PLANET_VALUES.surfaceGravityMS2);
  });

  it("offers the surface pressure slider only where it takes effect", () => {
    render(<Harness />);
    assert.ok(screen.getByLabelText(/Surface pressure/));
    assert.equal(screen.queryByLabelText(/Atmosphere pressure/), null);
    cleanup();

    render(<Harness initialPlanet={{ ...DEFAULT_PLANET_VALUES, atmosphereMode: "composition" }} />);
    assert.equal(screen.queryByLabelText(/Surface pressure/), null);
    assert.equal(screen.queryByLabelText(/Greenhouse optical depth/), null);
    assert.ok(screen.getByText(/come from the atmosphere composition/));
  });

  it("marks star glow non-interactive so orbit drags are never blocked", () => {
    const { container } = render(
      <Harness
        initialPlanet={{ ...DEFAULT_PLANET_VALUES, solarMultiplier: 2, yearLengthEarthYears: 0.1 }}
      />,
    );
    const glow = container.querySelector('circle[fill="url(#ssc-star-glow)"]');
    assert.ok(glow);
    assert.equal(glow.getAttribute("pointer-events"), "none");
  });

  it("preserves grab offset during orbit drag and ignores non-matching pointers", () => {
    const { container } = render(
      <Harness initialPlanet={{ ...DEFAULT_PLANET_VALUES, yearLengthEarthYears: 10 }} />,
    );
    const svg = container.querySelector("svg") as SVGSVGElement;
    Object.defineProperty(svg, "getBoundingClientRect", {
      value: () => ({ left: 0, top: 0, width: 720, height: 340 }),
    });
    const orbitHit = container.querySelector('ellipse[stroke="transparent"]') as SVGEllipseElement;
    const startX = 108 + orbitRadiusVisual(10);
    // Start slightly inside/outside the exact ellipse line; a 1 px move must not jump years.
    fireEvent.pointerDown(orbitHit, { button: 0, pointerId: 1, clientX: startX + 8, clientY: 178 });
    fireEvent.pointerMove(svg, { pointerId: 1, clientX: startX + 9, clientY: 178 });
    // Unrelated pointerId 2 must not change the orbit.
    fireEvent.pointerMove(svg, { pointerId: 2, clientX: startX + 120, clientY: 178 });
    fireEvent.pointerUp(svg, { pointerId: 1 });

    const yearSlider = screen.getByRole("slider", { name: /Year length/i }) as HTMLInputElement;
    assert.ok(Math.abs(Number(yearSlider.value) - 10) < 0.5, `expected ~10 yr, got ${yearSlider.value}`);
  });

  it("allows renaming the planet and seeding parameters from an exoplanet preset", () => {
    render(<Harness />);
    const nameInput = screen.getByLabelText(/Planet name/i) as HTMLInputElement;
    assert.equal(nameInput.value, "18 Scorpii d");
    fireEvent.change(nameInput, { target: { value: "My Custom World" } });
    assert.equal(nameInput.value, "My Custom World");

    const presetSelect = screen.getByLabelText(/Exoplanet preset/i) as HTMLSelectElement;
    fireEvent.change(presetSelect, { target: { value: "Kepler-442 b" } });
    assert.equal(nameInput.value, "Kepler-442 b");

    const radiusSlider = screen.getByRole("slider", { name: /Planet radius/i }) as HTMLInputElement;
    assert.ok(Math.abs(Number(radiusSlider.value) - 1.34 * 6371) < 60);
    assert.ok(screen.getByText(/Earth-like density assumed for gravity/i));
  });

  it("randomizes moons (0-3), tilt, and wobble for exoplanet presets, allowing zero tilt/wobble without moons", () => {
    const preset = EXOPLANET_PRESETS[0];

    // Low RNG produces 0 moons and triggers the zero-tilt, zero-wobble branch.
    const moonless = solarSystemValuesForPreset(preset, () => 0.1);
    assert.equal(moonless.planet.moonCount, 0);
    assert.equal(moonless.axialTiltDeg, 0);
    assert.equal(moonless.planet.obliquityWobbleDeg, 0);

    // Mid-range RNG produces 2 moons with non-zero tilt and wobble.
    const seq = [0.6, 0.5, 0.5, 0.5];
    let idx = 0;
    const withMoons = solarSystemValuesForPreset(preset, () => seq[idx++ % seq.length]);
    assert.equal(withMoons.planet.moonCount, 2);
    assert.ok(withMoons.axialTiltDeg >= 2 && withMoons.axialTiltDeg <= 40);
    assert.ok(withMoons.planet.obliquityWobbleDeg >= 0 && withMoons.planet.obliquityWobbleDeg <= 12);
    assert.ok(withMoons.planet.obliquityWobblePeriodYears >= 20000);
  });
});
