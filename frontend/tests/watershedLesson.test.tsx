import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  BUDGET_TERMS,
  TERM_ANSWER,
  type WatershedBasin,
  type WatershedBudget,
  type WatershedLand,
  coordToRowCol,
  fracToCoord,
  glacierOutcome,
  roundPairToTotal,
  roundedBudget,
  rowColToSvg,
  traceDrop,
} from "../src/lessons/watershed/watershedModel";
import { type WatershedApi, watershedApi } from "../src/lessons/watershed/useWatershed";
import WatershedLesson from "../src/lessons/watershed/WatershedLesson";

afterEach(cleanup);

function makeBudget(rain: number, snow: number, evap: number, river: number, lakes: number, glacier: number, areaKm2 = 70000): WatershedBudget {
  return {
    areaKm2,
    rainKm3Yr: rain,
    snowKm3Yr: snow,
    precipKm3Yr: rain + snow,
    evapKm3Yr: evap,
    riverKm3Yr: river,
    riverM3S: river * 31.68,
    lakeKm3: lakes,
    glacierWaterKm3: glacier,
    residualRel: 1e-8,
  };
}

function makeFixtureLand(): WatershedLand {
  // 10x10 grid: every cell flows south (dir 6 = (-1, 0)) toward row 0.
  const n = 10;
  const flowDir = new Uint8Array(n * n);
  for (let r = 0; r < n; r++) {
    for (let c = 0; c < n; c++) {
      flowDir[r * n + c] = r === 0 ? 8 : 6;
    }
  }
  const makeBasin = (id: "icy" | "lakes" | "dry", row: number, col: number, lakes: number, g1: number, g2: number): WatershedBasin => ({
    outlet: { row, col, eastKm: (col + 0.5) * 100, northKm: (row + 0.5) * 100, guidedId: id },
    reason: null,
    overlayUrl: "data:image/png;base64,iVBORw0KGgo=",
    budgets: {
      "50": makeBudget(50, 20, 17.5, 52.5, lakes, g1 * 0.4),
      "100": makeBudget(100, 41.6, 42.9, 98.7, lakes, g1),
      "150": makeBudget(150, 62, 64, 148, lakes, g2 * 0.7),
      "200": makeBudget(200, 83.2, 85.8, 197.4, lakes, g2),
    },
  });
  return {
    n,
    dxKm: 100,
    rainStops: [50, 100, 150, 200],
    maps: {
      "50": "data:image/jpeg;base64,/9j/",
      "100": "data:image/jpeg;base64,/9j/",
      "150": "data:image/jpeg;base64,/9j/",
      "200": "data:image/jpeg;base64,/9j/",
    },
    flowDir,
    guidedOutlets: [
      { id: "icy", row: 2, col: 2, eastKm: 250, northKm: 250, basin: makeBasin("icy", 2, 2, 3.1, 270, 679) },
      { id: "lakes", row: 2, col: 7, eastKm: 750, northKm: 250, basin: makeBasin("lakes", 2, 7, 134.2, 91, 338) },
      { id: "dry", row: 6, col: 1, eastKm: 150, northKm: 650, basin: makeBasin("dry", 6, 1, 0.9, 0, 0) },
    ],
  };
}

describe("watershedModel", () => {
  it("traces drops downstream and distinguishes inside vs outside", () => {
    const land = makeFixtureLand();
    const inside = traceDrop(land.flowDir, land.n, 5, 2, 2, 2);
    assert.equal(inside.reachesOutlet, true);
    assert.deepEqual(inside.path.at(-1), [2, 2]);
    const outside = traceDrop(land.flowDir, land.n, 5, 5, 2, 2);
    assert.equal(outside.reachesOutlet, false);
  });

  it("maps north-up coordinates consistently between image fractions and grid rows", () => {
    const [east, north] = fracToCoord(0.25, 0.75);
    assert.equal(east, 250);
    assert.equal(north, 250);
    const [row, col] = coordToRowCol(250, 250, 10, 100);
    assert.deepEqual([row, col], [2, 2]);
    const [sx, sy] = rowColToSvg(2, 2, 10);
    assert.equal(sx, 25);
    assert.equal(sy, 75);
  });

  it("rounds both input and output pairs to sum exactly to the rounded total", () => {
    const split = roundPairToTotal(141.6, 42.9, 98.8, 1);
    assert.equal(split.total, 141.6);
    assert.equal(Math.round((split.a + split.b) * 10) / 10, 141.6);
    const r = roundedBudget(makeBudget(100.04, 41.58, 42.86, 98.76, 134.2, 91));
    assert.equal(Math.round((r.rain + r.snow) * 10) / 10, r.precip);
    assert.equal(Math.round((r.evap + r.river) * 10) / 10, r.precip);
  });

  it("reports glacier outcome for icy vs dry basins", () => {
    assert.equal(glacierOutcome(makeBudget(100, 40, 35, 105, 3, 270), makeBudget(200, 80, 70, 210, 3, 679)), "more");
    assert.equal(glacierOutcome(makeBudget(40, 0, 14, 26, 1, 0), makeBudget(80, 0, 28, 52, 1, 0)), "same");
  });
});

describe("WatershedLesson", () => {
  it("runs steps 1-5 with one land call, gates Next, locks guesses, and resets on outlet change", async () => {
    let landCalls = 0;
    let basinCalls = 0;
    const api: WatershedApi = {
      async land() {
        landCalls++;
        return makeFixtureLand();
      },
      async basin(eastKm, northKm) {
        basinCalls++;
        if (eastKm > 900) return { outlet: null, reason: "no_river", overlayUrl: null, budgets: null };
        if (northKm > 900) return { outlet: null, reason: "ice", overlayUrl: null, budgets: null };
        return {
          outlet: { row: 3, col: 4, eastKm: 450, northKm: 350, guidedId: null },
          reason: null,
          overlayUrl: "data:image/png;base64,iVBORw0KGgo=",
          budgets: {
            "50": makeBudget(30, 0, 10.5, 19.5, 2, 0),
            "100": makeBudget(60, 0, 21, 39, 2, 0),
            "150": makeBudget(90, 0, 31.5, 58.5, 2, 0),
            "200": makeBudget(120, 0, 42, 78, 2, 0),
          },
        };
      },
    };

    render(<WatershedLesson api={api} />);
    const startBtn = screen.getByRole("button", { name: "Start" });
    assert.equal(startBtn.hasAttribute("disabled"), false);
    fireEvent.click(startBtn);

    await waitFor(() => screen.getByRole("radio", { name: /Icy river/ }));
    assert.equal(landCalls, 1);
    assert.equal(basinCalls, 0);

    // Step 1 -> Step 2.
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const next2 = screen.getByRole("button", { name: "Next" });
    assert.equal(next2.hasAttribute("disabled"), true);
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    // Live announcement for drop outcome.
    assert.ok(screen.getByRole("status").textContent?.includes("Drop 2:"));
    // Nine more outside drops must not evict the found-inside progress.
    const mapStep2 = screen.getByRole("application");
    for (let i = 0; i < 9; i++) fireEvent.keyDown(mapStep2, { key: "ArrowRight" });
    for (let i = 0; i < 9; i++) fireEvent.keyDown(mapStep2, { key: "Enter" });
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), false);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Step 3: sort every term.
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), true);
    const termLabels: Record<string, string> = {
      rain: "Rain", snow: "Snow", evap: "Evaporation", river: "River outflow", lakes: "Lakes", glaciers: "Glaciers",
    };
    const bucketLabels: Record<string, string> = { in: "Comes in", out: "Goes out", stay: "Stays here" };
    for (const term of BUDGET_TERMS) {
      const row = screen.getByText(termLabels[term]).closest(".watershed-sort-row") as HTMLElement;
      const btn = [...row.querySelectorAll("button")].find((b) => b.textContent === bucketLabels[TERM_ANSWER[term]]);
      assert.ok(btn);
      fireEvent.click(btn);
    }
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), false);
    assert.ok(screen.getByText(/Annual flows/));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Step 4: slider stays disabled until both guesses exist; moving it early cannot lock them.
    const sliderEarly = screen.getByRole("slider");
    assert.equal(sliderEarly.hasAttribute("disabled"), true);
    fireEvent.click(screen.getByRole("button", { name: /River and evaporation double/ }));
    assert.equal(screen.getByRole("slider").hasAttribute("disabled"), true);
    fireEvent.click(screen.getByRole("button", { name: /More water in glaciers/ }));
    assert.equal(screen.getByRole("slider").hasAttribute("disabled"), false);
    fireEvent.change(screen.getByRole("slider"), { target: { value: "200" } });
    assert.ok(screen.getByText("Your guesses are saved for comparison."));
    assert.equal(screen.getByRole("button", { name: /River and evaporation double/ }).hasAttribute("disabled"), true);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Step 5: result card shows glacier growth for Icy.
    assert.ok(screen.getByText(/More snow built bigger glaciers/));
    assert.equal(basinCalls, 0);

    // Go back to Step 1: clicking the already-selected Icy map pin preserves drops and locked guesses at 200%.
    for (let i = 0; i < 4; i++) fireEvent.click(screen.getByRole("button", { name: "Back" }));
    fireEvent.click(screen.getByRole("button", { name: /Icy river/ }));
    assert.equal(screen.queryByText(/drops and guesses were cleared/), null);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), false);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "200");
    assert.equal(screen.getByRole("button", { name: /River and evaporation double/ }).hasAttribute("disabled"), true);
    for (let i = 0; i < 3; i++) fireEvent.click(screen.getByRole("button", { name: "Back" }));

    // Switch to Dry: drops & guesses actually clear, sorting stays intact, Step 5 shows no glaciers.
    fireEvent.click(screen.getByRole("radio", { name: /Dry lee-side/ }));
    assert.ok(screen.getByText(/drops and guesses were cleared/));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), true);
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 3 sorting stayed intact so Next is already enabled.
    assert.equal(screen.getByRole("button", { name: "Next" }).hasAttribute("disabled"), false);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    // Step 4 reset rainfall to 100% and unlocked/cleared both guesses.
    assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "100");
    assert.equal(screen.getByRole("slider").hasAttribute("disabled"), true);
    assert.equal(screen.getByRole("button", { name: /River and evaporation double/ }).hasAttribute("disabled"), false);
    fireEvent.click(screen.getByRole("button", { name: /River and evaporation double/ }));
    fireEvent.click(screen.getByRole("button", { name: /About the same/ }));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "200" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText(/has no glaciers/));
  });

  it("retries failed initial land load and ignores stale Explore responses", async () => {
    let failLand = true;
    const resolvers: Array<(b: WatershedBasin) => void> = [];
    const api: WatershedApi = {
      async land() {
        if (failLand) {
          failLand = false;
          throw new Error("offline");
        }
        return makeFixtureLand();
      },
      basin() {
        return new Promise<WatershedBasin>((resolve) => {
          resolvers.push(resolve);
        });
      },
    };

    render(<WatershedLesson api={api} />);
    await waitFor(() => screen.getByText(/Try again/));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => screen.getByRole("radio", { name: /Icy river/ }));
    // First pick with no prior progress should not show the reset notice.
    fireEvent.click(screen.getByRole("radio", { name: /Dry lee-side/ }));
    assert.equal(screen.queryByText(/drops and guesses were cleared/), null);

    // Advance to Step 6.
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const termLabels: Record<string, string> = {
      rain: "Rain", snow: "Snow", evap: "Evaporation", river: "River outflow", lakes: "Lakes", glaciers: "Glaciers",
    };
    const bucketLabels: Record<string, string> = { in: "Comes in", out: "Goes out", stay: "Stays here" };
    for (const term of BUDGET_TERMS) {
      const row = screen.getByText(termLabels[term]).closest(".watershed-sort-row") as HTMLElement;
      const btn = [...row.querySelectorAll("button")].find((b) => b.textContent === bucketLabels[TERM_ANSWER[term]]);
      assert.ok(btn);
      fireEvent.click(btn);
    }
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: /River and evaporation double/ }));
    fireEvent.click(screen.getByRole("button", { name: /About the same/ }));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "200" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    const map = screen.getByRole("application");
    fireEvent.keyDown(map, { key: "Enter" }); // request A (slow)
    fireEvent.keyDown(map, { key: "ArrowRight" });
    fireEvent.keyDown(map, { key: "Enter" }); // request B (fast)
    assert.equal(resolvers.length, 2);

    // Resolve B first, then A; B must stay on screen.
    resolvers[1]({
      outlet: { row: 4, col: 5, eastKm: 550, northKm: 450, guidedId: null },
      reason: null,
      overlayUrl: "data:image/png;base64,iVBORw0KGgo=",
      budgets: { "100": makeBudget(60, 0, 21, 39, 2, 0, 60000), "200": makeBudget(120, 0, 42, 78, 2, 0, 60000) },
    });
    await waitFor(() => screen.getByText(/area 60,000 km²/));
    resolvers[0]({
      outlet: { row: 4, col: 4, eastKm: 450, northKm: 450, guidedId: null },
      reason: null,
      overlayUrl: "data:image/png;base64,iVBORw0KGgo=",
      budgets: { "100": makeBudget(40, 0, 14, 26, 2, 0, 40000), "200": makeBudget(80, 0, 28, 52, 2, 0, 40000) },
    });
    await waitFor(() => assert.ok(screen.getByText(/area 60,000 km²/)));
    assert.equal(screen.queryByText(/area 40,000 km²/), null);
  });

  it("maps pointer clicks against the inner image box inside a bordered container", async () => {
    const api: WatershedApi = {
      async land() {
        return makeFixtureLand();
      },
      async basin() {
        return { outlet: null, reason: "no_river", overlayUrl: null, budgets: null };
      },
    };
    render(<WatershedLesson api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => screen.getByRole("radio", { name: /Icy river/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    const map = screen.getByRole("application");
    const img = map.querySelector("img") as HTMLImageElement;
    map.getBoundingClientRect = () => ({ left: 0, top: 0, width: 500, height: 500, right: 500, bottom: 500, x: 0, y: 0, toJSON: () => ({}) });
    img.getBoundingClientRect = () => ({ left: 1, top: 1, width: 498, height: 498, right: 499, bottom: 499, x: 1, y: 1, toJSON: () => ({}) });

    // (100, 225) is inside col 1 relative to the 498x498 image at (1, 1) -> drains elsewhere.
    fireEvent.click(map, { clientX: 100, clientY: 225 });
    assert.ok(screen.getByRole("status").textContent?.includes("Drop 1: drains elsewhere."));
    // (101, 225) crosses into col 2 -> reaches Icy outlet at (2, 2).
    fireEvent.click(map, { clientX: 101, clientY: 225 });
    assert.ok(screen.getByRole("status").textContent?.includes("Drop 2: reaches the outlet."));
  });

  it("parses snake_case payloads in watershedApi for both endpoints", async () => {
    const origFetch = globalThis.fetch;
    globalThis.fetch = (async (input: RequestInfo | URL) => {
      const url = String(input);
      const body = url.includes("/basin")
        ? {
            outlet: { row: 4, col: 4, east_km: 450, north_km: 450, guided_id: null },
            reason: null,
            overlay_base64: "iVBORw0KGgo=",
            budgets: {
              "100": {
                area_km2: 50000, rain_km3_yr: 40, snow_km3_yr: 10, precip_km3_yr: 50,
                evap_km3_yr: 14, river_km3_yr: 36, river_m3_s: 1140, lake_km3: 1.5,
                glacier_water_km3: 0, residual_rel: 1e-8,
              },
            },
          }
        : {
            n: 2,
            dx_km: 500,
            rain_stops: [50, 100, 150, 200],
            maps: { "100": "/9j/" },
            flow_dir_b64: "CAgICA==",
            guided_outlets: [],
          };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }) as typeof fetch;

    try {
      const land = await watershedApi.land();
      assert.equal(land.n, 2);
      assert.equal(land.dxKm, 500);
      assert.equal(land.flowDir.length, 4);
      const basin = await watershedApi.basin(450, 450);
      assert.equal(basin.outlet?.eastKm, 450);
      assert.equal(basin.budgets?.["100"].riverKm3Yr, 36);
      assert.equal(basin.budgets?.["100"].areaKm2, 50000);
    } finally {
      globalThis.fetch = origFetch;
    }
  });

  it("handles Explore null reasons, retries, stale answers, and Done ending", async () => {
    let calls = 0;
    let failFirst = true;
    const api: WatershedApi = {
      async land() {
        return makeFixtureLand();
      },
      async basin(eastKm, northKm) {
        calls++;
        if (eastKm > 900) return { outlet: null, reason: "no_river", overlayUrl: null, budgets: null };
        if (northKm > 900) return { outlet: null, reason: "ice", overlayUrl: null, budgets: null };
        if (failFirst) {
          failFirst = false;
          throw new Error("429");
        }
        return {
          outlet: { row: 4, col: 4, eastKm: 450, northKm: 450, guidedId: null },
          reason: null,
          overlayUrl: "data:image/png;base64,iVBORw0KGgo=",
          budgets: {
            "50": makeBudget(30, 0, 10.5, 19.5, 2, 0, 55000),
            "100": makeBudget(60, 0, 21, 39, 2, 0, 55000),
            "150": makeBudget(90, 0, 31.5, 58.5, 2, 0, 55000),
            "200": makeBudget(120, 0, 42, 78, 2, 0, 55000),
          },
        };
      },
    };

    render(<WatershedLesson api={api} />);
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    await waitFor(() => screen.getByRole("radio", { name: /Icy river/ }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Drop one for me" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    const termLabels: Record<string, string> = {
      rain: "Rain", snow: "Snow", evap: "Evaporation", river: "River outflow", lakes: "Lakes", glaciers: "Glaciers",
    };
    const bucketLabels: Record<string, string> = { in: "Comes in", out: "Goes out", stay: "Stays here" };
    for (const term of BUDGET_TERMS) {
      const row = screen.getByText(termLabels[term]).closest(".watershed-sort-row") as HTMLElement;
      const btn = [...row.querySelectorAll("button")].find((b) => b.textContent === bucketLabels[TERM_ANSWER[term]]);
      assert.ok(btn);
      fireEvent.click(btn);
    }
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: /River and evaporation double/ }));
    fireEvent.click(screen.getByRole("button", { name: /More water in glaciers/ }));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "200" } });
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Step 6: retry must actually call api.basin again and update to distinct 55,000 km^2 basin.
    const map = screen.getByRole("application");
    fireEvent.keyDown(map, { key: "Enter" });
    await waitFor(() => screen.getByText(/Could not load that watershed/));
    assert.equal(calls, 1);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await waitFor(() => screen.getByText(/Selected outlet at 450 km east, 450 km north \(area 55,000 km²\)/));
    assert.equal(calls, 2);
    assert.ok(screen.getByText(/Watershed area: 55,000/));

    // Trigger no_river (> 900 km east) and ice (> 900 km north).
    for (let i = 0; i < 45; i++) fireEvent.keyDown(map, { key: "ArrowRight" });
    fireEvent.keyDown(map, { key: "Enter" });
    await waitFor(() => screen.getByText(/No major river within 10 km/));
    for (let i = 0; i < 10; i++) fireEvent.keyDown(map, { key: "ArrowLeft" });
    for (let i = 0; i < 45; i++) fireEvent.keyDown(map, { key: "ArrowUp" });
    fireEvent.keyDown(map, { key: "Enter" });
    await waitFor(() => screen.getByText(/Ice leaves this watershed directly/));

    // Back to Step 5 still shows guided Icy comparison, unaffected by Explore.
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    assert.ok(screen.getByText(/More snow built bigger glaciers/));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));

    // Done button ends the lesson.
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    assert.ok(screen.getByRole("button", { name: /Start again/i }));
  });
});
