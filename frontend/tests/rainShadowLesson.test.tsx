import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { LESSONS } from "../src/lessons/lessonCatalog";
import RainShadowLesson from "../src/lessons/rainShadow/RainShadowLesson";
import {
  bandGuess, leePercent, rainAxisMax, rainColor, wetterSide, WIND_NORTH, WIND_SOUTH, type RainRun, type RampStop, type WindFrom,
} from "../src/lessons/rainShadow/rainShadowModel";
import { rainApi, useRainShadow, type RainApi } from "../src/lessons/rainShadow/useRainShadow";

afterEach(cleanup);

const RAMP: RampStop[] = [
  { mmPerYr: 0, rgb: [245, 236, 208] }, { mmPerYr: 1000, rgb: [123, 182, 220] }, { mmPerYr: 3000, rgb: [18, 56, 143] },
];
const DIST = Array.from({ length: 11 }, (_, i) => (i - 5) * 40);

// A range whose rain is 2,900 mm a year before the crest and 500 after it.
function fakeRun(windFrom: WindFrom): RainRun {
  return {
    windFrom, distanceKm: DIST, heightM: DIST.map((d) => 4000 - Math.abs(d) * 15), rainMm: DIST.map((d) => (d < 0 ? 2900 : 500)),
    upwindMm: 2900, leeMm: 500, ramp: RAMP, mapUrl: `data:image/jpeg;base64,map${windFrom}`, reliefUrl: `data:image/jpeg;base64,relief${windFrom}`,
  };
}
const api: RainApi = { run: async (w) => fakeRun(w) };

describe("rain shadow helpers", () => {
  it("says which side the model shows as wetter, and calls close bands the same", () => {
    assert.equal(wetterSide({ upwindMm: 2900, leeMm: 500 }), "upwind");
    assert.equal(wetterSide({ upwindMm: 500, leeMm: 2900 }), "lee");
    assert.equal(wetterSide({ upwindMm: 1000, leeMm: 950 }), "same");
    assert.equal(wetterSide({ upwindMm: 0, leeMm: 0 }), "same");
  });

  it("reads the far side as a share of the wind's side", () => {
    assert.equal(leePercent({ upwindMm: 2900, leeMm: 580 }), 20);
    assert.equal(leePercent({ upwindMm: 0, leeMm: 5 }), 0);
  });

  it("marks each band by what the student expected of it", () => {
    assert.equal(bandGuess(null, "lee"), null);
    assert.equal(bandGuess("upwind", "upwind"), "wetter");
    assert.equal(bandGuess("upwind", "lee"), "drier");
    assert.equal(bandGuess("lee", "lee"), "wetter");
    assert.equal(bandGuess("same", "lee"), "same");
  });

  it("colours rain from the server's ramp: its stops exactly, blends between, the end colour beyond", () => {
    assert.equal(rainColor(RAMP, 0), "rgb(245 236 208)");
    assert.equal(rainColor(RAMP, 1000), "rgb(123 182 220)");
    assert.equal(rainColor(RAMP, 99999), "rgb(18 56 143)");
    assert.equal(rainColor(RAMP, 500), "rgb(184 209 214)");
  });

  it("keeps one rain axis for both winds, never below 3,000", () => {
    assert.equal(rainAxisMax([]), 3000);
    assert.equal(rainAxisMax([{ ...fakeRun(WIND_SOUTH), rainMm: [100, 3120] }]), 3500);
  });
});

describe("useRainShadow", () => {
  it("fetches both winds, the south first, and remembers which the student has looked at", async () => {
    const asked: WindFrom[] = [];
    const counting: RainApi = { run: async (w) => { asked.push(w); return fakeRun(w); } };
    const { result } = renderHook(() => useRainShadow(counting));
    await waitFor(() => assert.equal(result.current.runs.length, 2));
    assert.deepEqual(asked, [WIND_SOUTH, WIND_NORTH], "each wind is asked for once");
    assert.deepEqual([...result.current.visited], [WIND_SOUTH]);
    act(() => result.current.setWind(WIND_NORTH));
    await waitFor(() => assert.equal(result.current.run?.windFrom, WIND_NORTH));
    assert.ok(result.current.visited.has(WIND_NORTH));
  });

  it("keeps drawing the last answer while a new one is on its way", async () => {
    let release!: (run: RainRun) => void;
    const slow: RainApi = { run: (w) => (w === WIND_NORTH ? new Promise((r) => { release = r; }) : Promise.resolve(fakeRun(w))) };
    const { result } = renderHook(() => useRainShadow(slow));
    await waitFor(() => assert.equal(result.current.run?.windFrom, WIND_SOUTH));
    act(() => result.current.setWind(WIND_NORTH));
    assert.equal(result.current.run, null);
    assert.equal(result.current.shown?.windFrom, WIND_SOUTH, "still the last picture");
    assert.equal(result.current.busy, true);
    await act(async () => { release(fakeRun(WIND_NORTH)); });
    await waitFor(() => assert.equal(result.current.shown?.windFrom, WIND_NORTH));
  });

  it("reports a failure and recovers on retry", async () => {
    let fail = true;
    const flaky: RainApi = { run: async (w) => { if (fail) throw new Error("down"); return fakeRun(w); } };
    const { result } = renderHook(() => useRainShadow(flaky));
    await waitFor(() => assert.match(result.current.error ?? "", /down/));
    fail = false;
    act(() => result.current.retry());
    await waitFor(() => assert.equal(result.current.runs.length, 2));
    assert.equal(result.current.error, null);
  });
});

describe("rainApi", () => {
  const complete = {
    wind_from_deg: 180, distance_km: [0, 4], height_m: [1, 2], rain_mm_per_yr: [3, 4], upwind_mm_per_yr: 3, lee_mm_per_yr: 1,
    rain_ramp: [{ mm_per_yr: 0, rgb: [1, 2, 3] }], image_base64: "a", relief_base64: "b",
  };
  const realFetch = globalThis.fetch;
  afterEach(() => { globalThis.fetch = realFetch; });

  it("asks again past the cache when the answer it got lacks a field", async () => {
    const seen: (string | undefined)[] = [];
    globalThis.fetch = (async (_url: unknown, init?: RequestInit) => {
      seen.push(init?.cache);
      const { relief_base64: _drop, ...old } = complete;
      return new Response(JSON.stringify(seen.length === 1 ? old : complete));
    }) as typeof fetch;
    const run = await rainApi.run(WIND_SOUTH);
    assert.deepEqual(seen, ["default", "reload"]);
    assert.equal(run.reliefUrl, "data:image/jpeg;base64,b");
    assert.deepEqual(run.ramp, [{ mmPerYr: 0, rgb: [1, 2, 3] }]);
  });

  it("gives up with a clear message when the answer stays incomplete", async () => {
    globalThis.fetch = (async () => new Response(JSON.stringify({ distance_km: [] }))) as typeof fetch;
    await assert.rejects(rainApi.run(WIND_SOUTH), /incomplete/);
  });
});

describe("RainShadowLesson", () => {
  it("is listed in the catalog", () => {
    assert.ok(LESSONS.some((l) => l.slug === "rain-shadow"));
  });

  const nextDisabled = () => (screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled;

  it("holds Next until each step's task is done, shows no rain before the guess, then compares", async () => {
    render(<RainShadowLesson api={api} />);
    assert.ok(screen.getByRole("heading", { name: /Why is one side of a mountain range wetter/ }));
    assert.ok(screen.getByRole("link", { name: "Clouds and Precipitation" }));
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    // Steps 1 and 2: the ground only. The rain map must not give the answer away before the guess.
    await waitFor(() => assert.ok(screen.getByRole("img", { name: /painted|in grey/ })));
    assert.equal(screen.queryByRole("img", { name: /painted by the rain/ }), null);
    assert.equal((screen.getByRole("img", { name: /in grey/ }) as HTMLImageElement).src, "data:image/jpeg;base64,relief180");
    assert.equal(nextDisabled(), false);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.equal(nextDisabled(), true, "a guess is needed first");
    fireEvent.click(screen.getByRole("button", { name: /On the far side/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 3: the rain, with the guess marked on the chart.
    await waitFor(() => assert.equal((screen.getByRole("img", { name: /painted by the rain/ }) as HTMLImageElement).src, "data:image/jpeg;base64,map180"));
    assert.ok(screen.getAllByText("you: wetter").length >= 1 && screen.getAllByText("you: drier").length >= 1);
    assert.ok(screen.getByText("2,900 mm a year"));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 4: held until the wind has been turned.
    assert.equal(nextDisabled(), true);
    fireEvent.click(screen.getByRole("button", { name: "Wind from the north" }));
    await waitFor(() => assert.equal(nextDisabled(), false));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText("What you found"));
    assert.equal(screen.getAllByText("Far side wetter").length, 1, "your prediction, once");
    assert.equal(screen.getAllByText("Wind's side wetter").length, 1, "the model's answer, once");
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    assert.ok(screen.getByText("All done"));
  });

  it("goes back to the south wind when the student steps back to the rain", async () => {
    render(<RainShadowLesson api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => assert.ok(screen.getByRole("img", { name: /in grey/ })));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: /About the same/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => assert.equal(nextDisabled(), false));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Wind from the north" }));
    await waitFor(() => assert.equal(nextDisabled(), false));
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    await waitFor(() => assert.equal((screen.getByRole("img", { name: /painted by the rain/ }) as HTMLImageElement).src, "data:image/jpeg;base64,map180"));
  });
});
