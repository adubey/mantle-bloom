import "./domSetup";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, it, mock } from "node:test";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import IceSeaLesson from "../src/lessons/iceSea/IceSeaLesson";
import { change, gap, measurement, parsePair, worlds } from "../src/lessons/iceSea/iceSeaModel";
import { LESSONS } from "../src/lessons/lessonCatalog";
import { LESSON_IDLE_MS } from "../src/lessons/useIdleTimeout";

function example() {
  const data = JSON.parse(readFileSync(new URL("../../backend/app/data/ice_sea_lesson.json", import.meta.url), "utf8"));
  return parsePair({ prepared: data.prepared, revision: data.engine_revision, node_density: data.source.node_density,
    runs: data.pairs["100"] });
}

afterEach(() => {
  cleanup();
  mock.timers.reset();
});

const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const press = (name: string) => fireEvent.click(button(name));
const slide = (year: number) => fireEvent.change(screen.getByRole("slider"), { target: { value: String(year) } });

it("requires both complete, aligned experiments and the same initial stores", () => {
  assert.ok(LESSONS.some((lesson) => lesson.slug === "ice-sea"));
  for (const id of worlds) {
    const pair = example();
    const points = pair.runs[id].points;
    points[2].year = 201;
    assert.throws(() => gap(pair, 200));
    assert.throws(() => parsePair(pair));
    points[2].year = 200;
    points[0].other_km3 += 1;
    assert.throws(() => parsePair(pair));
    points[0].other_km3 -= 1;
    const level = points[2].level_m;
    points[2].level_m = Number.NaN;
    assert.throws(() => parsePair(pair));
    points[2].level_m = level;
    points.pop();
    assert.throws(() => parsePair(pair));
  }
  assert.throws(() => gap(example(), 150));
  assert.throws(() => parsePair(null));
});

it("subtracts matching solved levels before rounding, including a moving reference", () => {
  const pair = example();
  const first = pair.runs["400"].points[0].level_m;
  pair.runs["400"].points[5].level_m = first + 0.124;
  pair.runs["800"].points[5].level_m = first + 0.356;
  assert.equal(measurement("level_m", gap(pair, 500).level_m), "+0.23 m");
  assert.equal(measurement("level_m", -0.004), "0.00 m");
  assert.equal(measurement("ice_km3", -3456.6), "−3,457 km³");
  // Release regeneration must still support the explanation on the result card (#1436).
  assert.ok(gap(pair, 1000).ocean_km3 > 0, "Revisit the claim that the warmer ocean holds more water");
  assert.ok(gap(pair, 1000).ice_km3 < 0);
  assert.ok(gap(pair, 1000).level_m >= 0.10);
});

it("warms once, preserves a prediction, and explores every recorded year of either run independently", async () => {
  const pair = example();
  let calls = 0;
  render(<IceSeaLesson load={async () => { calls++; return pair; }} />);
  assert.equal(calls, 1);
  press("Start");
  await screen.findByText("Two worlds at model year 0");
  assert.ok(button("Next").disabled);
  assert.equal(document.querySelectorAll("polyline").length, 0);
  press("Lower");
  press("Next");
  slide(600);
  const lines = document.querySelectorAll("polyline");
  assert.equal(lines.length, 4);
  for (const line of lines) {
    const points = line.getAttribute("points")!.split(" ");
    assert.equal(points[0], "0,50");
    assert.deepEqual(points.map((p) => Number(p.split(",")[0])), [0, 10, 20, 30, 40, 50, 60]);
  }
  assert.ok(button("Next").disabled);
  press("Back");
  assert.ok(screen.getByText("Lower"));
  press("Next");
  assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "600");
  slide(1000);
  assert.equal(document.querySelectorAll("polyline").length, 4);
  press("Next");
  assert.ok(screen.getByText(/may not add up to exactly zero/));
  const answer = measurement("level_m", gap(pair, 1000).level_m, false);
  assert.ok(screen.getByText("Lower"));
  assert.ok(document.body.textContent?.includes(answer + " higher"));
  press("Next");
  for (const id of worlds) {
    press(id + " ppm");
    assert.equal(document.querySelectorAll("polyline").length, 2);
    for (const { year } of pair.runs[id].points) {
      slide(year);
      const delta = change(pair.runs[id], year);
      for (const key of ["level_m", "ice_km3", "ocean_km3", "other_km3"] as const) {
        assert.ok(document.body.textContent?.includes(measurement(key, delta[key])));
      }
    }
  }
  slide(300);
  press("Back");
  assert.ok(screen.getByText("Lower"));
  assert.ok(document.body.textContent?.includes(answer + " higher"));
  press("Next");
  assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "300");
  assert.equal(calls, 1);
  press("Done");
  assert.ok(screen.getByText("All done"));
  press("Start again");
  await screen.findByText("Two worlds at model year 0");
  assert.ok(button("Next").disabled);
});

it("retries on the intro and the stage, with Start available even during a failed request", async () => {
  let attempts = 0;
  render(<IceSeaLesson load={async (_signal, fresh) => {
    assert.equal(fresh, attempts > 0);
    if (++attempts < 3) throw new Error("busy");
    return example();
  }} />);
  await screen.findByRole("alert");
  press("Try again");
  await screen.findByRole("alert");
  press("Start");
  press("About the same");
  assert.ok(button("Next").disabled);
  press("Try again");
  await screen.findByText("Two worlds at model year 0");
  assert.equal(button("Next").disabled, false);
});

it("ends an idle run and cancels a request still in flight", () => {
  mock.timers.enable({ apis: ["setTimeout"] });
  const signals: AbortSignal[] = [];
  render(<IceSeaLesson load={(signal) => { signals.push(signal); return new Promise(() => {}); }} />);
  press("Start");
  assert.ok(screen.getByRole("status"));
  act(() => mock.timers.tick(LESSON_IDLE_MS));
  assert.ok(screen.getByText("Still there?"));
  assert.equal(signals[0].aborted, true);
});
