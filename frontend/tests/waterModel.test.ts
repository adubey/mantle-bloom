import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { describe, it } from "node:test";
import {
  DAYS_PER_YEAR, RANGE_IDS, RESERVOIR_IDS, availability, buildComparison, compareDisplayed,
  displayResidence, estimateIds, flowKm3PerYear, stockKm3, estimateYears, formatResidence, formatSig, judgeRange, nearestStop, parseWaterBody, percentChange, picksMade, predictionOutcome, sizeOfChange, timeChangePercent, rangeOf, rangeOfYears, residenceOf, roundSig,
  sameDataset, sharesOf, shownChangePercent, type RangeId, type ReservoirId, type ReservoirRow, type RowStatus, type WaterRun,
} from "../src/lessons/water/waterModel";

const DATASET = JSON.parse(readFileSync(new URL("../../backend/app/data/water_lesson.json", import.meta.url), "utf8"));

// The server's own answer for a stop, built the way `WaterLesson._build` builds it, from the committed dataset.
function serverBody(stop: number) {
  return {
    dataset: {
      id: DATASET.id, schema_version: DATASET.schema_version, engine_revision: DATASET.engine_revision,
      prepared: DATASET.prepared, fingerprint: DATASET.fingerprints.content,
    },
    planet: DATASET.planet, control: DATASET.control, interval: DATASET.interval, sunlight: stop,
    reservoirs: RESERVOIR_IDS.map((key) => DATASET.scenarios[String(stop)].rows[key]),
    not_modelled: ["groundwater", "soil_water", "biological_water", "sea_ice", "seasonal_snow"],
  };
}
const real = (stop: number): WaterRun => parseWaterBody(serverBody(stop));

function row(id: ReservoirId, status: RowStatus, stockKm3: number | null, flowKm3: number | null): ReservoirRow {
  return {
    id, status, reason: "test", components: {},
    stockM3: stockKm3 === null ? null : stockKm3 * 1e9, annualOutflowM3: flowKm3 === null ? null : flowKm3 * 1e9,
  };
}

// A run whose rows are the given ones, the rest ordinary qualified rows.
function runWith(sunlight: number, rows: Partial<Record<ReservoirId, ReservoirRow>>): WaterRun {
  const base = real(0);
  return { ...base, sunlight, rows: { ...base.rows, ...rows } };
}

describe("parsing the server's answer", () => {
  it("reads every reservoir from the real dataset at every stop", () => {
    for (const stop of DATASET.control.allowed) {
      const run = real(stop);
      assert.equal(run.sunlight, stop);
      assert.deepEqual(Object.keys(run.rows).sort(), [...RESERVOIR_IDS].sort());
      assert.deepEqual(run.stops, [-4, -2, 0, 2, 4]);
      assert.equal(run.guidedStop, 4);
      assert.equal(run.hydrologyYears, 1);
    }
  });

  it("refuses an answer that lacks something the page needs", () => {
    const good = serverBody(0);
    const broken: unknown[] = [
      null, [], {}, { ...good, dataset: null }, { ...good, control: undefined }, { ...good, interval: { hydrology_years: 0 } },
      { ...good, sunlight: "0" }, { ...good, reservoirs: good.reservoirs.slice(1) },
      { ...good, reservoirs: [...good.reservoirs.slice(1), good.reservoirs[1]] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], status: "guessing" }, ...good.reservoirs.slice(1)] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], stock_m3: -1 }, ...good.reservoirs.slice(1)] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], stock_m3: "7" }, ...good.reservoirs.slice(1)] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], components_m3_per_year: { a: -1 } }, ...good.reservoirs.slice(1)] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], key: "groundwater" }, ...good.reservoirs.slice(1)] },
      { ...good, reservoirs: [{ ...good.reservoirs[0], reason: "" }, ...good.reservoirs.slice(1)] },
      { ...good, dataset: { ...good.dataset, fingerprint: "" } },
      { ...good, control: { ...good.control, allowed: ["a"] } },
      { ...good, reservoirs: [{ ...good.reservoirs[0], components_m3_per_year: { evaporation: 1 } }, ...good.reservoirs.slice(1)] },
      { ...good, control: { ...good.control, allowed: [] } },
      { ...good, control: { ...good.control, default: 99 } },
      { ...good, control: { ...good.control, guided_target: 99 } },
      { ...good, control: { ...good.control, allowed: [-4, -4, 0, 4] } },
      { ...good, sunlight: 3 },
      { ...good, not_modelled: ["groundwater", 42] },
      { ...good, planet: "mars" }, { ...good, planet: undefined }, { ...good, planet: 7 },
    ];
    for (const body of broken) assert.throws(() => parseWaterBody(body), /incomplete/);
  });

  it("tells whether two answers came from one dataset", () => {
    const a = real(0).dataset;
    assert.ok(sameDataset(a, real(4).dataset));
    assert.ok(!sameDataset(a, { ...a, fingerprint: "other" }));
    assert.ok(!sameDataset(a, { ...a, schemaVersion: a.schemaVersion + 1 }));
    assert.ok(!sameDataset(a, { ...a, id: "other" }));
  });
});

describe("the student's arithmetic", () => {
  it("is stock over outflow from the unrounded numbers, and matches the dataset's own quotient", () => {
    for (const stop of DATASET.control.allowed) {
      for (const id of ["atmosphere", "ocean", "rivers"] as const) {
        assert.ok(Math.abs(estimateYears(real(stop).rows[id])! / DATASET.scenarios[String(stop)].rows[id].residence_years - 1) < 1e-9);
      }
    }
  });

  it("uses the model year of 365.25 days, the dataset's convention", () => {
    assert.equal(DAYS_PER_YEAR, 365.25);
    const atmosphere = real(0).rows.atmosphere;
    assert.ok(Math.abs(estimateYears(atmosphere)! * DAYS_PER_YEAR - 3.893) < 0.01);
  });

  it("gives a time only for a qualified row with finite positive numbers", () => {
    assert.equal(estimateYears(row("lakes", "still_filling", 25000, 3000)), null);
    assert.equal(estimateYears(row("ocean", "qualified", 100, 0)), null);
    assert.equal(estimateYears(row("ocean", "qualified", 0, 5)), null);
    assert.equal(estimateYears(row("ocean", "qualified", null, 5)), null);
    assert.equal(estimateYears(row("ocean", "qualified", 100, null)), null);
    assert.equal(estimateYears(row("ocean", "qualified", Number.POSITIVE_INFINITY, 5)), null);
    assert.equal(estimateYears(row("ocean", "qualified", 100, 50)), 2);
  });

  it("never shows a real quotient as zero days", () => {
    assert.deepEqual(displayResidence(1e-9), { value: 3.7e-7, unit: "days" });
    assert.equal(formatResidence(displayResidence(0.01 / DAYS_PER_YEAR)), "0.010");
    assert.equal(formatResidence(displayResidence(0.5 / DAYS_PER_YEAR)), "0.5");
  });

  it("keeps a very small positive volume instead of calling it zero", () => {
    const years = estimateYears(row("rivers", "qualified", 1e-6, 4e-4));
    assert.ok(years !== null && Math.abs(years - 0.0025) < 1e-12);
    assert.equal(displayResidence(years!).unit, "days");
  });

  it("separates the reasons a row has no time, and never trusts a qualified row with no numbers", () => {
    const kinds: [RowStatus, string][] = [
      ["still_filling", "filling"], ["still_draining", "draining"], ["interval_sensitive", "interval"], ["empty", "empty"],
      ["no_outflow", "no_outflow"], ["unavailable", "unavailable"],
    ];
    for (const [status, kind] of kinds) assert.equal(availability(row("lakes", status, 1, 1)), kind);
    assert.equal(availability(row("ocean", "qualified", 100, 50)), "estimate");
    assert.equal(availability(row("ocean", "qualified", 100, 0)), "unavailable");
    assert.equal(new Set(kinds.map(([, kind]) => kind)).size, kinds.length, "every kind is different");
  });

  it("shows days to a tenth under a year and three figures of years above, and rounds the way the tests promise", () => {
    assert.deepEqual(displayResidence(6.07 / DAYS_PER_YEAR), { value: 6.1, unit: "days" });
    assert.deepEqual(displayResidence(3.81 / DAYS_PER_YEAR), { value: 3.8, unit: "days" });
    assert.deepEqual(displayResidence(2730.1), { value: 2730, unit: "years" });
    assert.deepEqual(displayResidence(2288.5), { value: 2290, unit: "years" });
    assert.deepEqual(displayResidence(1), { value: 1, unit: "years" });
    assert.equal(formatResidence({ value: 6.1, unit: "days" }), "6.1");
    assert.equal(formatResidence({ value: 2730, unit: "years" }), "2,730");
    assert.equal(formatResidence({ value: 0.5, unit: "days" }), "0.5");
  });

  it("rounds to significant figures and writes them in the reader's format", () => {
    assert.equal(roundSig(1338590257.9, 3), 1340000000);
    assert.equal(roundSig(0.0012345, 3), 0.00123);
    assert.equal(roundSig(0, 3), 0);
    assert.equal(formatSig(1.3386e9), "1,340,000,000");
    assert.equal(formatSig(377.66), "378");
    assert.equal(formatSig(0.5), "0.500");
    assert.equal(formatSig(0), "0");
  });
});

describe("the prepared stops", () => {
  const stops = [-4, -2, 0, 2, 4];
  it("snaps a raw value to the nearest stop the way the server does, a tie going toward today's sunlight", () => {
    assert.deepEqual([-9, -3, -2.4, -1, 0.4, 1, 1.2, 3, 3.1, 9].map((v) => nearestStop(v, stops)), [-4, -2, -2, 0, 0, 0, 2, 2, 4, 4]);
  });
});

describe("ranges and gates", () => {
  const run = real(0);

  it("puts a time in the range it belongs to, a time on a limit going to the longer range", () => {
    const cases: [number, RangeId][] = [
      [3 / DAYS_PER_YEAR, "days"], [0.099, "days"], [0.1, "years"], [1.45, "years"], [9.99, "years"], [10, "decades"], [55.5, "decades"],
      [99.9, "decades"], [100, "centuries"], [999, "centuries"], [1000, "millennia"], [1049, "millennia"], [2710, "millennia"], [1e6, "millennia"],
    ];
    for (const [years, range] of cases) assert.equal(rangeOfYears(years), range, `${years} years`);
    assert.deepEqual([...RANGE_IDS], ["days", "years", "decades", "centuries", "millennia"], "shortest to longest");
  });

  it("gives each settled-planet row the range its model time falls in", () => {
    assert.deepEqual(
      Object.fromEntries(RESERVOIR_IDS.map((id) => [id, rangeOf(run.rows[id])])),
      { atmosphere: "days", ocean: "millennia", rivers: "days", lakes: "decades", ice: "centuries" },
    );
    assert.equal(rangeOf(real(4).rows.ice), null, "the ice has no time at +4%");
  });

  it("classifies the time as shown, so 999.6 years, printed as 1,000, is in the thousands", () => {
    const shown = row("ice", "qualified", 999.6, 1);
    assert.equal(formatResidence(residenceOf(shown)!), "1,000");
    assert.equal(rangeOf(shown), "millennia");
    assert.equal(judgeRange("millennia", shown), "right");
  });

  it("judges a pick: the same range is right, the next one either side is near, anything else is far", () => {
    const ocean = run.rows.ocean; // thousands of years
    assert.equal(judgeRange("millennia", ocean), "right");
    assert.equal(judgeRange("centuries", ocean), "near");
    assert.equal(judgeRange("decades", ocean), "far");
    assert.equal(judgeRange("days", ocean), "far");
    const lakes = run.rows.lakes; // decades: near on both sides
    assert.deepEqual((["years", "centuries"] as const).map((r) => judgeRange(r, lakes)), ["near", "near"]);
    assert.equal(judgeRange("years", real(4).rows.ice), null, "a row with no time cannot be judged");
  });

  it("is right about ice shown as 830 years: centuries is right and millennia is one range off", () => {
    assert.equal(judgeRange("centuries", run.rows.ice), "right");
    assert.equal(judgeRange("millennia", run.rows.ice), "near");
  });

  it("needs a pick, right or not, for every row that has an estimate except the worked example", () => {
    assert.deepEqual(estimateIds(run), ["atmosphere", "ocean", "rivers", "lakes", "ice"]);
    const wrong: Partial<Record<ReservoirId, RangeId>> = { atmosphere: "millennia", ocean: "days", rivers: "days", lakes: "days", ice: "days" };
    assert.ok(picksMade(run, wrong), "a wrong pick does not stop the student going on");
    const guided = real(4); // the ice has no time at +4%
    assert.deepEqual(estimateIds(guided), ["atmosphere", "ocean", "rivers", "lakes"]);
    assert.ok(picksMade(guided, { atmosphere: "days", ocean: "days", rivers: "days", lakes: "days" }), "a row without an estimate is not asked for");
    assert.ok(picksMade(run, { atmosphere: "days", ocean: "days", lakes: "days", ice: "days" }, "rivers"), "the worked example needs no pick from the student");
    assert.ok(!picksMade(run, { ocean: "days" }, "rivers"));
    for (const id of estimateIds(run)) {
      const rest = { ...wrong };
      delete rest[id];
      assert.ok(!picksMade(run, rest), `${id} is still needed`);
      assert.ok(!picksMade(run, { ...wrong, [id]: "soon" as RangeId }), `${id} must be one of the ranges`);
    }
    assert.ok(!picksMade(run, {}));
  });

  it("asks for nothing when no row has an estimate (it cannot be completed)", () => {
    const none = runWith(0, Object.fromEntries(RESERVOIR_IDS.map((id) => [id, row(id, "unavailable", 1, 1)])));
    assert.deepEqual(estimateIds(none), []);
    assert.ok(!picksMade(none, {}));
  });
});

describe("comparing today's sunlight with the guided one", () => {
  it("reproduces the settled planet: the ocean, rivers and lakes are shorter, the atmosphere about the same, the ice has no time at +4%", () => {
    const rows = Object.fromEntries(buildComparison(real(0), real(4)).map((r) => [r.id, r]));
    assert.equal(rows.ocean.direction, "shorter");
    assert.deepEqual(rows.ocean.baseline, { value: 2610, unit: "years" });
    assert.deepEqual(rows.ocean.guided, { value: 2180, unit: "years" });
    assert.equal(rows.atmosphere.direction, "same", "3.89 and 3.92 days are both 3.9 as shown");
    assert.equal(rows.rivers.direction, "shorter");
    assert.equal(rows.lakes.direction, "shorter");
    assert.equal(rows.ice.direction, null);
    assert.equal(rows.ice.baselineStatus, "qualified");
    assert.equal(rows.ice.guidedStatus, "still_draining");
  });

  it("calls a change smaller than the display's last digit the same, whatever the unrounded numbers say", () => {
    assert.equal(compareDisplayed({ value: 6.1, unit: "days" }, { value: 6.1, unit: "days" }), "same");
    assert.equal(compareDisplayed({ value: 6.1, unit: "days" }, { value: 6.2, unit: "days" }), "longer");
    assert.equal(compareDisplayed({ value: 2730, unit: "years" }, { value: 2290, unit: "years" }), "shorter");
    assert.equal(compareDisplayed({ value: 300, unit: "days" }, { value: 1.5, unit: "years" }), "longer", "units are compared as times");
    assert.equal(compareDisplayed({ value: 360, unit: "days" }, { value: 1, unit: "years" }), "longer", "a year is longer than 360 days");
  });

  it("handles a row that is numerical at one setting and still filling at the other, in both directions", () => {
    const filling = row("rivers", "still_filling", 380, 36000);
    const numeric = row("rivers", "qualified", 380, 36000);
    const forward = buildComparison(runWith(0, { rivers: numeric }), runWith(4, { rivers: filling })).find((r) => r.id === "rivers")!;
    assert.equal(forward.direction, null);
    assert.ok(forward.baseline !== null && forward.guided === null);
    const reverse = buildComparison(runWith(0, { rivers: filling }), runWith(4, { rivers: numeric })).find((r) => r.id === "rivers")!;
    assert.equal(reverse.direction, null);
    assert.ok(reverse.baseline === null && reverse.guided !== null);
    assert.equal(estimateIds(runWith(0, { rivers: filling })).includes("rivers"), false, "an unavailable row cannot be answered");
    assert.equal(estimateIds(runWith(4, { rivers: numeric })).includes("rivers"), true, "a newly eligible row is not blocked");
  });

  it("keeps the completed comparison as plain values, so exploring another setting cannot change it", () => {
    const baseline = real(0);
    const guided = real(4);
    const frozen = buildComparison(baseline, guided);
    const snapshot = JSON.parse(JSON.stringify(frozen));
    guided.rows.ocean.status = "still_filling"; // later state changes under the comparison
    guided.rows.ocean.annualOutflowM3 = 1;
    buildComparison(baseline, real(-4));
    assert.deepEqual(frozen, snapshot);
  });

  it("judges the student's prediction against the ocean, and withholds a verdict while the ocean has no time", () => {
    const comparison = buildComparison(real(0), real(4));
    assert.equal(predictionOutcome("shorter", comparison), true);
    assert.equal(predictionOutcome("longer", comparison), false);
    assert.equal(predictionOutcome("same", comparison), false);
    assert.equal(predictionOutcome("same", comparison, "atmosphere"), true);
    const ocean = row("ocean", "still_filling", 1e9, 5e5);
    assert.equal(predictionOutcome("shorter", buildComparison(runWith(0, { ocean }), real(4))), null);
  });

  it("gives the table's volumes in cubic kilometres and flows in cubic kilometres a year", () => {
    const ocean = real(0).rows.ocean;
    assert.ok(Math.abs(stockKm3(ocean)! / 1.3482e9 - 1) < 1e-3);
    assert.ok(Math.abs(flowKm3PerYear(ocean)! / 5.176e5 - 1) < 1e-3);
    assert.equal(stockKm3(row("ocean", "unavailable", null, null)), null);
    assert.equal(flowKm3PerYear(row("ocean", "unavailable", null, null)), null);
  });

  it("shows the residence time the table needs for any row", () => {
    assert.deepEqual(residenceOf(real(0).rows.ocean), { value: 2610, unit: "years" });
    assert.equal(residenceOf(real(4).rows.ice), null, "the ice has no time at +4%");
  });
});

describe("how big the change is", () => {
  it("starts each size at its lower bound, whichever way the change goes", () => {
    assert.deepEqual([0, -4.9, -4.96, 5, -9.9, -10, 16.2, 24.9, -25, 300].map(sizeOfChange),
      ["under5", "under5", "from5", "from5", "from5", "from10", "from10", "from10", "over25", "over25"]);
  });

  it("measures a change in percent, and gives none where there is nothing to measure against", () => {
    assert.equal(percentChange(100, 120), 20);
    assert.equal(percentChange(200, 150), -25);
    assert.equal(percentChange(0, 5), null);
    assert.equal(percentChange(null, 5), null);
    assert.equal(percentChange(5, null), null);
  });

  it("works shares from the amounts as shown, biggest first even where two show the same figure", () => {
    // Shown as 100 and 200, so a third; the unrounded amounts would give 33.5%.
    assert.deepEqual(sharesOf({ small: 100.49, big: 199.51, none: 0 }),
      [{ key: "big", value: 200, share: 2 / 3 }, { key: "small", value: 100, share: 1 / 3 }]);
    assert.deepEqual(sharesOf({ second: 100.1, first: 100.4 }).map((part) => part.key), ["first", "second"]);
  });

  it("works the change in an amount from the two figures as shown", () => {
    // Shown as 1,000 and 1,100: 10%, where the unrounded amounts would give 9.5%.
    assert.equal(shownChangePercent(1004.9, 1100), 10);
    assert.equal(shownChangePercent(null, 1100), null);
    assert.equal(shownChangePercent(1100, null), null);
  });

  it("measures the change in a row's time, and gives none where either setting has no time", () => {
    const change = timeChangePercent(real(0), real(4), "ocean");
    // From the two times as the page shows them, not from the unrounded quotients (which give 16.2%).
    assert.equal(formatResidence(residenceOf(real(0).rows.ocean)!), "2,610");
    assert.equal(formatResidence(residenceOf(real(4).rows.ocean)!), "2,180");
    assert.ok(change !== null && Math.abs(change - (100 * (2180 - 2610)) / 2610) < 1e-9, String(change));
    const lost = real(4);
    const gone = { ...lost, rows: { ...lost.rows, ocean: { ...lost.rows.ocean, status: "unavailable" as const } } };
    assert.equal(timeChangePercent(real(0), gone, "ocean"), null);
  });
});
