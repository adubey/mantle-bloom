import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { OverlayPicker, TessellatedLinePicker } from "../src/OverlayControls";
import type { MapOverlay } from "../src/mapOverlays";
import type { TessellatedLines } from "../src/tessellatedLines";

function Harness({ initial = [] as MapOverlay[], seen }: { initial?: MapOverlay[]; seen: MapOverlay[][] }) {
  const [overlays, setOverlays] = useState<MapOverlay[]>(initial);
  return (
    <>
      <OverlayPicker
        overlays={overlays}
        onChange={(next) => {
          seen.push(next);
          setOverlays(next);
        }}
      />
      <button type="button">elsewhere</button>
    </>
  );
}

describe("OverlayPicker (full app Map View, #1132)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  it("picks one shading from a select, keeping the lines and arrows", () => {
    const seen: MapOverlay[][] = [];
    render(<Harness initial={["wind"]} seen={seen} />);
    const shading = screen.getByLabelText("Shading") as HTMLSelectElement;
    assert.equal(shading.value, "");
    assert.equal(shading.selectedOptions[0].textContent, "Orbital view");

    fireEvent.change(shading, { target: { value: "temperature" } });
    fireEvent.change(shading, { target: { value: "precipitation" } });
    assert.deepEqual(seen.at(-1)?.slice().sort(), ["precipitation", "wind"]);

    fireEvent.change(shading, { target: { value: "" } });
    assert.deepEqual(seen.at(-1), ["wind"]);
  });

  it("stacks lines and arrows from a dropdown that closes on an outside click", () => {
    const seen: MapOverlay[][] = [];
    render(<Harness seen={seen} />);
    const toggle = screen.getByRole("button", { name: /Overlays: none/ });
    assert.equal(screen.queryByRole("group", { name: "Overlays" }), null);

    fireEvent.click(toggle);
    assert.equal(toggle.getAttribute("aria-expanded"), "true");
    fireEvent.click(screen.getByLabelText("Wind"));
    fireEvent.click(screen.getByLabelText("Plate boundaries"));
    assert.deepEqual(seen.at(-1)?.slice().sort(), ["plateBoundaries", "wind"]);
    assert.ok(screen.getByRole("button", { name: /Overlays: 2 on/ }));

    fireEvent.pointerDown(screen.getByRole("button", { name: "elsewhere" }));
    assert.equal(screen.queryByRole("group", { name: "Overlays" }), null);
  });
});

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

describe("OverlayPicker without a current climate (GitHub #1295)", () => {
  beforeEach(() => resetDom());
  afterEach(() => cleanup());

  const MESSAGE = "Climate and biomes are off. Enable them in Controls → Climate, then advance one step.";

  it("disables the climate shadings and arrows with the reason, but not plate boundaries", () => {
    render(<OverlayPicker overlays={[]} onChange={() => {}} climateMessage={MESSAGE} />);
    const shading = screen.getByLabelText("Shading") as HTMLSelectElement;
    for (const option of Array.from(shading.options).filter((o) => o.value !== "")) {
      assert.equal(option.disabled, true, option.value);
      assert.equal(option.title, MESSAGE);
    }
    fireEvent.click(screen.getByText("Overlays: none"));
    assert.equal((screen.getByLabelText("Wind") as HTMLInputElement).disabled, true);
    assert.equal((screen.getByLabelText("Ocean currents") as HTMLInputElement).disabled, true);
    assert.equal((screen.getByLabelText("Plate boundaries") as HTMLInputElement).disabled, false);
  });

  it("offers everything when climate is available", () => {
    render(<OverlayPicker overlays={[]} onChange={() => {}} climateMessage={null} />);
    const shading = screen.getByLabelText("Shading") as HTMLSelectElement;
    assert.equal(Array.from(shading.options).some((o) => o.disabled), false);
  });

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
