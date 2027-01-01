import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import DetailLevelModal from "../src/DetailLevelModal";
import { CLIMATE_DENSITY_CHOICES, OCEAN_NSIDE_CHOICES } from "../src/uiDefaults";

const DETAIL_CHOICES = [
  { value: 6, label: "High" },
  { value: 4, label: "Standard" },
  { value: 2, label: "Medium" },
  { value: 1, label: "Low" },
  { value: 0.5, label: "Very Low" },
];

describe("DetailLevelModal", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("lets the user pick detail, climate solver resolution, and ocean solver resolution", () => {
    const calls: string[] = [];
    render(
      <DetailLevelModal
        detail={4}
        climateDensity={4}
        oceanNside={16}
        detailChoices={DETAIL_CHOICES}
        climateChoices={CLIMATE_DENSITY_CHOICES}
        oceanChoices={OCEAN_NSIDE_CHOICES}
        onDetailChange={(v) => calls.push(`detail:${v}`)}
        onClimateDensityChange={(v) => calls.push(`climate:${v}`)}
        onOceanNsideChange={(v) => calls.push(`ocean:${v}`)}
        onClose={() => calls.push("close")}
      />,
    );

    fireEvent.change(screen.getByLabelText(/Detail \(terrain/i), { target: { value: "6" } });
    fireEvent.change(screen.getByLabelText(/Climate solver resolution/i), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText(/Ocean solver resolution/i), { target: { value: "32" } });
    fireEvent.click(screen.getByRole("button", { name: "Done" }));

    assert.deepEqual(calls, ["detail:6", "climate:2", "ocean:32", "close"]);
  });
});
