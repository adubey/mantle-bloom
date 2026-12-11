import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { LESSONS } from "../src/lessons/lessonCatalog";
import RiverLesson from "../src/lessons/river/RiverLesson";
import { cutMask, cutReachKm, predictionProfile, smooth, type RiverRun } from "../src/lessons/river/riverModel";
import { useRiverRun, type RiverApi } from "../src/lessons/river/useRiverRun";

afterEach(cleanup);

const DIST = Array.from({ length: 11 }, (_, i) => i * 10);
const START = DIST.map((d) => 200 + d * 2);

// A river whose cut reaches 20 km further upstream each step after a fall.
function fakeRun(changeM: number): RiverRun {
  const frames = [START];
  for (let k = 1; k <= 4; k++) {
    frames.push(START.map((h, i) => (changeM < 0 && DIST[i] <= k * 20 ? h + changeM : h)));
  }
  return { changeM, stepYears: 20000, distanceKm: DIST, frames, lakeDepthM: [0, 0, 0, 0, 0], carveAlong: DIST.map((d) => (changeM < 0 && d <= 20 ? changeM : 0)), lakeAlong: frames.map((f) => f.map(() => 0)), imageUrls: frames.map((_, k) => `data:image/jpeg;base64,${k}`), cutOverlayUrls: frames.map((_, k) => `data:image/png;base64,${k}`) };
}

const api: RiverApi = { run: async (c) => fakeRun(c) };

describe("river model helpers", () => {
  it("smooths the middle and keeps the outlet exact", () => {
    const out = smooth([0, 0, 100, 0, 0, 0, 7]);
    assert.equal(out[0], 0);
    assert.equal(out[6], 7);
    assert.ok(out[3] > 0 && out[2] < 100);
  });

  it("draws each prediction at the final moment", () => {
    assert.deepEqual(predictionProfile("all", [10, 20], [0, 50], -5), [5, 15]);
    assert.deepEqual(predictionProfile("wave", [10, 20], [0, 50], -5), [10, 20]);
    const mouth = predictionProfile("mouth", [10, 20, 30], [0, 10, 40], -10);
    assert.deepEqual(mouth, [0, 15, 30]);
  });

  it("measures how far upstream the cut has reached", () => {
    const fall = fakeRun(-500);
    const still = fakeRun(0);
    assert.equal(cutReachKm(fall, still, 0), 0);
    assert.ok(cutReachKm(fall, still, 4) > cutReachKm(fall, still, 1));
    assert.equal(cutMask(fall, still, 0).some(Boolean), false);
    assert.equal(cutMask(fall, still, 4)[0], false, "the bowl's own sinking is not counted as a cut");
    assert.equal(cutMask(fall, still, 4)[4], true, "upstream of the bowl the river has cut");
  });
});

describe("useRiverRun", () => {
  it("fetches the unchanged river and the slider's run, and remembers visits", async () => {
    const { result } = renderHook(() => useRiverRun(api));
    await waitFor(() => assert.ok(result.current.still));
    assert.equal(result.current.run?.changeM, 0);
    act(() => result.current.setChange(-300));
    await waitFor(() => assert.equal(result.current.run?.changeM, -300));
    assert.ok(result.current.visited.has(-300));
  });

  it("reports a failure and recovers on retry", async () => {
    let fail = true;
    const flaky: RiverApi = { run: async (c) => { if (fail) throw new Error("down"); return fakeRun(c); } };
    const { result } = renderHook(() => useRiverRun(flaky));
    await waitFor(() => assert.match(result.current.error ?? "", /down/));
    fail = false;
    act(() => result.current.retry());
    await waitFor(() => assert.ok(result.current.still));
    assert.equal(result.current.error, null);
  });
});

describe("RiverLesson", () => {
  it("is listed in the catalog", () => {
    assert.ok(LESSONS.some((l) => l.slug === "river"));
  });

  it("holds Next until the prediction is made, then walks through to the result", async () => {
    render(<RiverLesson api={api} />);
    await waitFor(() => assert.ok(screen.getByRole("img", { name: /Map of a mountain range/ })));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, true);
    fireEvent.click(screen.getByRole("button", { name: /moves upstream/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 3: held until the outlet has been dropped to -500 m.
    assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, true);
    fireEvent.change(screen.getByRole("slider"), { target: { value: "-500" } });
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, false));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 4: held until the time slider reaches the end.
    assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, true);
    fireEvent.change(screen.getByRole("slider"), { target: { value: "4" } });
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, false));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText("What you found"));
    assert.ok(screen.getByRole("img", { name: /Side view of the river/ }), "the side view is beside the map");
    assert.ok(screen.getAllByText("A wave").length >= 2);
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    assert.ok(screen.getByText("All done"));
  });

  it("keeps a legend under the step box and shows the orange cut land only when asked", async () => {
    const { container } = render(<RiverLesson api={api} />);
    await waitFor(() => assert.ok(screen.getByRole("img", { name: /Map of a mountain range/ })));
    assert.ok(screen.getByText("What the colours mean"));
    const box = screen.getByRole("checkbox", { name: /Show other land cut lower/ }) as HTMLInputElement;
    assert.equal(box.checked, false, "the orange land starts hidden");
    assert.equal(container.querySelector(".lesson-map-overlay"), null);
    fireEvent.click(box);
    assert.ok(container.querySelector(".lesson-map-overlay"));
    fireEvent.click(box);
    assert.equal(container.querySelector(".lesson-map-overlay"), null);
    const side = container.querySelector(".lesson-side")!;
    assert.ok(side.querySelector(".lesson-panel") && side.querySelector(".lesson-aside"), "the legend is under the step box");
  });

  it("says so when the model does not answer", async () => {
    render(<RiverLesson api={{ run: async () => { throw new Error("offline"); } }} />);
    await waitFor(() => assert.match(screen.getByRole("alert").textContent ?? "", /offline/));
  });
});
