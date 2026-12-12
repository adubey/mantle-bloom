import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { LESSONS } from "../src/lessons/lessonCatalog";
import RiverLesson from "../src/lessons/river/RiverLesson";
import { cutMask, cutReachKm, formatYears, predictionProfile, riverZones, smooth, type RiverRun } from "../src/lessons/river/riverModel";
import { riverApi, useRiverRun, type RiverApi } from "../src/lessons/river/useRiverRun";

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

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

describe("river model helpers", () => {
  it("writes model time in thousands of years, then millions", () => {
    assert.equal(formatYears(0), "0 thousand years");
    assert.equal(formatYears(50_000), "50 thousand years");
    assert.equal(formatYears(950_000), "950 thousand years");
    assert.equal(formatYears(1_000_000), "1 million years");
    assert.equal(formatYears(1_500_000), "1.5 million years");
  });

  it("smooths the middle and keeps the outlet exact", () => {
    const out = smooth([0, 0, 100, 0, 0, 0, 7]);
    assert.equal(out[0], 0);
    assert.equal(out[6], 7);
    assert.ok(out[3] > 0 && out[2] < 100);
  });

  it("draws each prediction at the final moment", () => {
    assert.deepEqual(predictionProfile("all", [10, 20], [0, 50], -5), [5, 15]);
    assert.deepEqual(predictionProfile("upstream", [10, 20], [0, 50], -5), [10, 20]);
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

describe("riverZones", () => {
  it("colours the river once: sea at the mouth (bridging a bump), red above it, yellow beyond", () => {
    const cells = 8;
    const make = (frames: number[][]): RiverRun => ({
      ...fakeRun(0), distanceKm: Array.from({ length: cells }, (_, i) => i * 10), frames, carveAlong: Array(cells).fill(0),
    });
    const heights = [-50, -40, 20, -30, 300, 300, 300, 300];
    const still = make([Array(cells).fill(500), heights]);
    const noCut = make([Array(cells).fill(500), heights]);
    const z = riverZones(noCut, still, 1);
    assert.equal(z.mouth, 4, "the bump at cell 2 sits inside the sea run");
    assert.equal(z.red, 4);
    assert.deepEqual(riverZones(noCut, still, 0), { mouth: 0, red: 0 });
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

describe("riverApi", () => {
  const complete = {
    change_m: 0, step_years: 20000, distance_km: [0, 1], frames: [[1, 2]], lake_depth_m: [0], carve_along: [0, 0],
    lake_along: [[0, 0]], images: ["a"], cut_overlays: ["b"],
  };
  const realFetch = globalThis.fetch;
  afterEach(() => { globalThis.fetch = realFetch; });

  it("asks again past the cache when the answer it got lacks a field", async () => {
    const seen: (string | undefined)[] = [];
    globalThis.fetch = (async (_url: unknown, init?: RequestInit) => {
      seen.push(init?.cache);
      const { cut_overlays: _drop, ...old } = complete;
      return new Response(JSON.stringify(seen.length === 1 ? old : complete));
    }) as typeof fetch;
    const run = await riverApi.run(0);
    assert.deepEqual(seen, ["default", "reload"]);
    assert.equal(run.cutOverlayUrls[0], "data:image/png;base64,b");
  });

  it("gives up with a clear message when the answer stays incomplete", async () => {
    globalThis.fetch = (async () => new Response(JSON.stringify({ frames: [] }))) as typeof fetch;
    await assert.rejects(riverApi.run(0), /incomplete/);
  });
});

describe("warm-up and the picture while a run loads", () => {
  it("warms the first runs in the background and counts them", async () => {
    const asked: number[] = [];
    const counting: RiverApi = { run: async (c) => { asked.push(c); return fakeRun(c); } };
    const { result } = renderHook(() => useRiverRun(counting, [0, -500, -100]));
    await waitFor(() => assert.equal(result.current.warmed, 3));
    assert.deepEqual(asked, [0, -500, -100], "each run is asked for once, in order");
    assert.equal(result.current.warmTotal, 3);
  });

  it("keeps drawing the last run, not the unchanged river, while a new one is on its way", async () => {
    const gate = deferred<RiverRun>();
    const slow: RiverApi = { run: (c) => (c === -300 ? gate.promise : Promise.resolve(fakeRun(c))) };
    const { result } = renderHook(() => useRiverRun(slow, [0, -500]));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    act(() => result.current.setChange(-500));
    await waitFor(() => assert.equal(result.current.shown?.changeM, -500));
    act(() => result.current.setChange(-300));
    assert.equal(result.current.run, null);
    assert.equal(result.current.shown?.changeM, -500, "still the last picture, not 0 m");
    assert.equal(result.current.busy, true);
    await act(async () => { gate.resolve(fakeRun(-300)); });
    await waitFor(() => assert.equal(result.current.shown?.changeM, -300));
  });

  it("asks only once when the warm-up and the slider want the same run", async () => {
    let calls = 0;
    const once: RiverApi = { run: async (c) => { calls++; await new Promise((r) => setTimeout(r, 5)); return fakeRun(c); } };
    const { result } = renderHook(() => useRiverRun(once, [0, -500]));
    act(() => result.current.setChange(-500));
    await waitFor(() => assert.equal(result.current.warmed, 2));
    assert.equal(calls, 2);
  });
});

describe("RiverLesson", () => {
  it("is listed in the catalog", () => {
    assert.ok(LESSONS.some((l) => l.slug === "river"));
  });

  it("holds Next until the prediction is made, then walks through to the result", async () => {
    render(<RiverLesson api={api} />);
    // The opening screen is its own page, with pointers to open textbooks; Start is never held back.
    assert.ok(screen.getByRole("heading", { name: /What does a river do/ }));
    assert.equal(screen.queryByRole("img", { name: /Map of a mountain range/ }), null);
    assert.ok(screen.getByRole("link", { name: "Drainage Basins" }));
    assert.equal((screen.getByRole("button", { name: "Start" }) as HTMLButtonElement).disabled, false);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => assert.ok(screen.getByRole("img", { name: /Map of a mountain range/ })));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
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
    // The watching step starts from the picture the student left, not from the unchanged river.
    assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "1");
    fireEvent.change(screen.getByRole("slider"), { target: { value: "4" } });
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, false));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText("What you found"));
    assert.ok(screen.getByRole("img", { name: /Side view of the river/ }), "the side view is beside the map");
    assert.ok(screen.getAllByText("Spreads upstream").length >= 2);
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    assert.ok(screen.getByText("All done"));
  });

  it("keeps a legend under the step box and shows the orange cut land only when asked", async () => {
    const { container } = render(<RiverLesson api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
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
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => assert.match(screen.getByRole("alert").textContent ?? "", /offline/));
  });
});
