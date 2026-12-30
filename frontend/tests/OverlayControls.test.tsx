import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { TessellatedLinePicker } from "../src/OverlayControls";
import type { TessellatedLines } from "../src/tessellatedLines";

function TessellatedHarness({ initial, seen }: { initial: TessellatedLines; seen: TessellatedLines[] }) {
  const [lines, setLines] = useState<TessellatedLines>(initial);
  return (
    <TessellatedLinePicker
      lines={lines}
      onChange={(next) => {
        seen.push(next);
        setLines(next);
      }}
    />
  );
}

describe("TessellatedLinePicker (#1159)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("toggles rivers, plate boundaries, coastline, and graticule checkboxes", () => {
    const seen: TessellatedLines[] = [];
    render(
      <TessellatedHarness
        initial={{
          rivers: true, plateBoundaries: false, coastline: false, graticule: false,
          wind: false, oceanCurrents: false, plateMotion: false, shading: null,
        }}
        seen={seen}
      />,
    );
    const toggle = screen.getByRole("button", { name: /Overlays: Rivers/ });
    fireEvent.click(toggle);
    fireEvent.click(screen.getByLabelText("Plate boundaries"));
    fireEvent.click(screen.getByLabelText("Coastline"));
    fireEvent.click(screen.getByLabelText("Graticule"));
    assert.deepEqual(seen.at(-1), {
      rivers: true,
      plateBoundaries: true,
      coastline: true,
      graticule: true,
      wind: false,
      oceanCurrents: false,
      plateMotion: false,
      shading: null,
    });
    assert.ok(screen.getByRole("button", { name: /Overlays: 4 on/ }));
  });
});

describe("TessellatedLinePicker without a current climate (GitHub #1295)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  const MESSAGE = "Climate and biomes are off. Enable them in Controls → Climate, then advance one step.";

  it("disables the same layers in the tessellated picker, leaving plate motion and rivers", () => {
    const lines = {
      wind: false, oceanCurrents: false, plateBoundaries: false, plateMotion: false, rivers: true,
      coastline: false, graticule: false, shading: null,
    } as const;
    render(<TessellatedLinePicker lines={lines} onChange={() => {}} climateMessage={MESSAGE} />);
    fireEvent.click(screen.getByText("Overlays: Rivers"));
    assert.equal((screen.getByLabelText("Wind") as HTMLInputElement).disabled, true);
    assert.equal((screen.getByLabelText("Ocean currents") as HTMLInputElement).disabled, true);
    for (const label of ["Plate boundaries", "Plate motion", "Rivers", "Coastline", "Graticule"]) {
      assert.equal((screen.getByLabelText(label) as HTMLInputElement).disabled, false, label);
    }
  });
});
