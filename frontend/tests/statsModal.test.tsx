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
