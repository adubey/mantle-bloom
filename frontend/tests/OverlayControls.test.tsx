import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { OverlayPicker } from "../src/OverlayControls";
import type { MapOverlay } from "../src/mapOverlays";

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

    fireEvent.change(shading, { target: { value: "temperature" } });
    fireEvent.change(shading, { target: { value: "precipitation" } });
    assert.deepEqual(seen.at(-1)?.slice().sort(), ["precipitation", "wind"]);

    fireEvent.change(shading, { target: { value: "" } });
    assert.deepEqual(seen.at(-1), ["wind"]);
  });

  it("stacks lines and arrows from a dropdown that closes on an outside click", () => {
    const seen: MapOverlay[][] = [];
    render(<Harness seen={seen} />);
    const toggle = screen.getByRole("button", { name: /Lines & arrows: none/ });
    assert.equal(screen.queryByRole("group", { name: "Lines and arrows" }), null);

    fireEvent.click(toggle);
    assert.equal(toggle.getAttribute("aria-expanded"), "true");
    fireEvent.click(screen.getByLabelText("Wind"));
    fireEvent.click(screen.getByLabelText("Plate boundaries"));
    assert.deepEqual(seen.at(-1)?.slice().sort(), ["plateBoundaries", "wind"]);
    assert.ok(screen.getByRole("button", { name: /Lines & arrows: 2 on/ }));

    fireEvent.pointerDown(screen.getByRole("button", { name: "elsewhere" }));
    assert.equal(screen.queryByRole("group", { name: "Lines and arrows" }), null);
  });
});
