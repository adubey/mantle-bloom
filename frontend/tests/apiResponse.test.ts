import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import { worldSummaryFrom } from "../src/api.js";
import { ApiError, asJson, expandColumnarStatsHistory, isClimateUnavailableError, type ColumnarStatsHistory } from "../src/apiResponse.js";

const RESPONSE_SIZE_BYTES = 15_000_000;

test("expands scalar columns and nested map columns into stats snapshots", () => {
  const payload: ColumnarStatsHistory = {
    format: "columnar-v1",
    length: 3,
    columns: {
      elapsed_years: [0, 10, 20],
      biome_land_fraction: {
        keys: ["forest", "desert"],
        columns: { forest: [0.8, null, 0.5], desert: [0.2, null, 0.5] },
        states: [2, 1, 2],
      },
      optional_map: {
        keys: [],
        columns: {},
        states: [0, 1, 0],
      },
    },
  };

  assert.deepEqual(expandColumnarStatsHistory(payload), [
    { elapsed_years: 0, biome_land_fraction: { forest: 0.8, desert: 0.2 }, optional_map: null },
    { elapsed_years: 10, biome_land_fraction: {}, optional_map: {} },
    { elapsed_years: 20, biome_land_fraction: { forest: 0.5, desert: 0.5 }, optional_map: null },
  ]);
});

test("parses and expands a 15 MB columnar JSON response", async (t) => {
  const rowCount = 150;
  const padding = "x".repeat(100_000);
  const payload: ColumnarStatsHistory = {
    format: "columnar-v1",
    length: rowCount,
    columns: {
      elapsed_years: Array.from({ length: rowCount }, (_, i) => i * 1_000_000),
      probe: Array(rowCount).fill(padding),
    },
  };
  const body = JSON.stringify(payload);
  const responseBytes = Buffer.byteLength(body);
  assert.ok(responseBytes >= RESPONSE_SIZE_BYTES);

  const startedAt = performance.now();
  const parsed = await asJson<ColumnarStatsHistory>(
    new Response(body, { status: 200, headers: { "Content-Type": "application/json" } }),
  );
  const history = expandColumnarStatsHistory(parsed);
  const elapsedMs = performance.now() - startedAt;

  assert.equal(history.length, rowCount);
  assert.equal(history[0].elapsed_years, 0);
  assert.equal((history.at(-1)?.probe as string).length, padding.length);
  t.diagnostic(`Parsed and expanded ${responseBytes.toLocaleString()} bytes in ${elapsedMs.toFixed(1)} ms`);
});

if (process.env.STATS_HISTORY_FIXTURE) {
  test("expands a captured stats-history response", async (t) => {
    const body = await readFile(process.env.STATS_HISTORY_FIXTURE!, "utf8");
    const parsed = await asJson<ColumnarStatsHistory>(
      new Response(body, { status: 200, headers: { "Content-Type": "application/json" } }),
    );
    const startedAt = performance.now();
    const history = expandColumnarStatsHistory(parsed);
    const elapsedMs = performance.now() - startedAt;

    assert.equal(history.length, parsed.length);
    assert.equal(history[0].elapsed_years, 0);
    assert.equal(history.at(-1)?.elapsed_years, 246_400_000);
    assert.ok(Object.keys(history[0].biome_land_fraction as object).length > 0);
    t.diagnostic(
      `Expanded captured ${Buffer.byteLength(body).toLocaleString()}-byte response with ${history.length.toLocaleString()} records in ${elapsedMs.toFixed(1)} ms`,
    );
  });
}

test("a refused request keeps its status so a climate-unavailable 409 can be told from a transient failure (#1295)", async () => {
  const refused = await asJson(new Response('{"detail":{"code":"climate_unavailable","availability":"off"}}', { status: 409, statusText: "Conflict" })).catch((e) => e);
  assert.ok(refused instanceof ApiError);
  assert.equal(refused.status, 409);
  assert.match(refused.message, /^409 Conflict: .*climate_unavailable/);
  assert.equal(isClimateUnavailableError(refused), true);

  const down = await asJson(new Response("busy", { status: 503, statusText: "Unavailable" })).catch((e) => e);
  assert.equal(isClimateUnavailableError(down), false);
  assert.equal(isClimateUnavailableError(new Error("409 Conflict")), false);
  // Any other 409 (an in-flight edit, say) is an ordinary failure to retry.
  const other = await asJson(new Response('{"detail":"world is busy"}', { status: 409, statusText: "Conflict" })).catch((e) => e);
  assert.equal(isClimateUnavailableError(other), false);
});

test("a stream's done message keeps the climate availability it carries (#1295)", () => {
  const done = { world_id: "w", revision: "r", seed: 1, elapsed_years: 5, num_plates: 8, surface: "land", events: [], climate_availability: "pending" };
  assert.equal(worldSummaryFrom(done).climate_availability, "pending");
  const { climate_availability: _omitted, ...legacy } = done;
  assert.equal("climate_availability" in worldSummaryFrom(legacy), false);
});
