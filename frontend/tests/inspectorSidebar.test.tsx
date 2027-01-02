import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import InspectorSidebar from "../src/InspectorSidebar";
import type { MapView, PlateSummary, RiverSummary } from "../src/api";

function baseProps(mapView: MapView) {
  return {
    mapView,
    selectedPlate: null,
    showQuakesVolcanoes: true,
    onShowQuakesVolcanoesChange: () => {},
    showFaults: true,
    onShowFaultsChange: () => {},
    showCratons: false,
    onShowCratonsChange: () => {},
    showWater: false,
    onShowWaterChange: () => {},
    selectedRiver: null,
    hasVisibleRivers: false,
    selectedBasin: null,
    selectedBasinKind: null,
    hasLakes: false,
  };
}

describe("InspectorSidebar", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("renders selected plate details and overlay toggles in platesAndFaults view", () => {
    const toggled: boolean[] = [];
    const plate = {
      plate_id: 7,
      crust_type: "continental",
      num_points: 420,
      age_years: 25_000_000,
      speed_cm_per_yr: 4.5,
      at_max_rate: false,
      euler_pole: null,
      median_elevation_m: 600,
      submerged_fraction: 0.1,
      bounding_ellipse: null,
      overlaps: [],
      collisions: [],
    } as unknown as PlateSummary;

    render(
      <InspectorSidebar
        {...baseProps("platesAndFaults")}
        selectedPlate={plate}
        onShowFaultsChange={(checked) => toggled.push(checked)}
      />,
    );

    assert.ok(screen.getByText("id: 7"));
    assert.ok(screen.getByText("crust: continental"));
    fireEvent.click(screen.getByLabelText("Faults"));
    assert.deepEqual(toggled, [false]);
  });

  it("renders river and lake inspector panels according to mapView", () => {
    const river = {
      river_id: 3,
      mouth_type: "ocean",
      flow_rate: 123.4,
      speed: 0.85,
      num_tributaries: 2,
      num_nodes: 18,
    } as unknown as RiverSummary;

    const { rerender } = render(<InspectorSidebar {...baseProps("riverInspector")} selectedRiver={river} hasVisibleRivers />);
    assert.ok(screen.getByText("flow rate: 123.4 m³/s"));

    rerender(<InspectorSidebar {...baseProps("lakeInspector")} selectedBasinKind="ocean" />);
    assert.ok(screen.getByText("That's open ocean."));
  });
});
