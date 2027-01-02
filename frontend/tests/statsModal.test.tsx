import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import StatsModal from "../src/StatsModal";
import type { WorldStats } from "../src/api";

// Only the fields the Biome tab reads; the rest of WorldStats is irrelevant to it.
function row(landFraction: number | null, elapsed = 0): WorldStats {
  return {
    elapsed_years: elapsed,
    land_fraction: landFraction,
    biome_land_fraction: {},
    biome_ocean_fraction: {},
  } as unknown as WorldStats;
}

function openBiomeTable(stats: WorldStats) {
  render(<StatsModal stats={stats} history={[stats]} onClose={() => {}} />);
  fireEvent.click(screen.getByText("Biome"));
  fireEvent.click(screen.getByText("Table"));
}

describe("StatsModal biome table (GitHub #1295)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("says the classes are unavailable, not empty, when a climate-off row has no climate grid", () => {
    openBiomeTable(row(null));
    assert.ok(screen.getByText(/unavailable for this step because climate is off/));
    assert.equal(screen.queryByText("No land cells."), null);
    assert.equal(screen.queryByText("No ocean cells."), null);
  });

  it("still reports a measured empty domain, such as an all-ocean world, as no cells", () => {
    openBiomeTable(row(0));
    assert.ok(screen.getByText("No land cells."));
    assert.equal(screen.queryByText(/unavailable for this step/), null);
  });
});

describe("StatsModal ledgers tab", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("shows continental material and mobile cover ledgers and toggles units", () => {
    const stats = {
      ...row(0.3),
      continental_material_ledger: {
        initial_continental_m3: 2e18,
        surface_continental_derived_m3: 2e18,
        balance_error_m3: 0,
      },
      mobile_cover_ledger: {
        initial_m3: 5e14,
        surface_m3: 5e14,
        balance_error_m3: 0,
      },
      craton_ledger_km3: {
        initial_m3: 1000,
      },
    } as unknown as WorldStats;

    render(<StatsModal stats={stats} history={[stats]} onClose={() => {}} />);
    fireEvent.click(screen.getByText("Ledgers"));

    assert.ok(screen.getByText("Continental material"));
    assert.ok(screen.getByText("Mobile cover"));
    assert.ok(screen.getByText("Cratons"));
    assert.ok(screen.getAllByText(/2\.000e\+9 km³/).length >= 1);

    fireEvent.click(screen.getByText("m³"));
    assert.ok(screen.getAllByText(/2\.000e\+18 m³/).length >= 1);
  });

  it("shows a fallback message when a snapshot has no ledger data", () => {
    render(<StatsModal stats={row(0.3)} history={[row(0.3)]} onClose={() => {}} />);
    fireEvent.click(screen.getByText("Ledgers"));
    assert.ok(screen.getByText("No ledger data recorded for this snapshot."));
  });
});
