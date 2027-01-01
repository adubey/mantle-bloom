import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import AdvancedSettingsModal from "../src/AdvancedSettingsModal";
import { DEFAULT_AXIAL_TILT_DEG, DEFAULT_PLANET_VALUES } from "../src/uiDefaults";

describe("AdvancedSettingsModal", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("groups generation settings under tabs", () => {
    render(
      <AdvancedSettingsModal
        landPercent={29}
        continentalPercent={70}
        autoPlates={true}
        numPlates={14}
        minPlates={8}
        maxPlates={40}
        voronoiPoints={500}
        minVoronoiPoints={8}
        maxVoronoiPoints={2000}
        effectivePlateCount={14}
        generateMode="random"
        sketchImageDataUrl={null}
        seed={1}
        axialTiltDeg={DEFAULT_AXIAL_TILT_DEG}
        initialSoilMaturityPercent={0}
        cratonsFirst={true}
        syntheticRelief={true}
        keepLandOffPoles={true}
        planet={DEFAULT_PLANET_VALUES}
        onPlanetChange={() => undefined}
        onLandPercentChange={() => undefined}
        onContinentalPercentChange={() => undefined}
        onAutoPlatesChange={() => undefined}
        onNumPlatesChange={() => undefined}
        onVoronoiPointsChange={() => undefined}
        onAxialTiltDegChange={() => undefined}
        onInitialSoilMaturityPercentChange={() => undefined}
        onCratonsFirstChange={() => undefined}
        onSyntheticReliefChange={() => undefined}
        onKeepLandOffPolesChange={() => undefined}
        onClose={() => undefined}
      />,
    );

    assert.ok(screen.getByRole("slider", { name: /^Initial land:/i }));
    assert.equal(screen.queryByRole("slider", { name: /Surface pressure/i }), null);

    fireEvent.click(screen.getByRole("tab", { name: "Atmosphere" }));
    assert.ok(screen.getByRole("slider", { name: /Surface pressure/i }));

    fireEvent.click(screen.getByRole("tab", { name: "Sun" }));
    assert.ok(screen.getByRole("slider", { name: /Star temperature/i }));

    fireEvent.click(screen.getByRole("tab", { name: "Moons" }));
    assert.ok(screen.getByRole("slider", { name: /Moon distance/i }));

    fireEvent.click(screen.getByRole("tab", { name: "Year & Seasons" }));
    assert.ok(screen.getByRole("slider", { name: /Axial tilt/i }));
    assert.ok(screen.getByRole("slider", { name: /Orbital eccentricity/i }));

    fireEvent.click(screen.getByRole("tab", { name: "Planet" }));
    assert.ok(screen.getByRole("slider", { name: /Planet radius/i }));
    assert.ok(screen.getByRole("slider", { name: /Initial soil maturity/i }));
  });
});
