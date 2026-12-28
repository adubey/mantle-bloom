import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import FloatingCrustLesson from "../src/lessons/floatingCrust/FloatingCrustLesson";
import { axes, coastZoom, measurements, shoreText, validGuess, type Coast } from "../src/lessons/floatingCrust/floatingCrustModel";
import { LESSONS } from "../src/lessons/lessonCatalog";

afterEach(cleanup);

// Deliberately different from the real summit rise. The card must read the response.
const coast: Coast = {
  distance_km: [-48, 0, 40, 52, 72, 96], marker_km: 52,
  frames: [0, 250, 500, 750, 1000].map((removed, i) => ({
    removed_m: removed, surface_m: [20, 1050 - i * 230, 42, -5 + i * 10, -50, -130],
    base_rise_m: [0, i * 20, 0, i * 10, 0, 0], shore_km: i ? [60, 64] : [48, 52],
  })),
};
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const click = (name: string) => fireEvent.click(button(name));
const enter = (value: string) => fireEvent.change(screen.getByRole("textbox"), { target: { value } });
const remove = (value: string) => fireEvent.change(screen.getByRole("slider"), { target: { value } });

it("uses the original summit position, bounds the zoom and handles an absent shore", () => {
  assert.ok(LESSONS.some((lesson) => lesson.slug === "floating-crust"));
  assert.deepEqual(measurements(coast, coast.frames[4]), { height: 130, drop: 920, rise: 80, markerHeight: 35 });
  const { x, y, line } = axes(coastZoom, 320);
  assert.equal(x(52), 120);
  assert.ok(y(30) < y(0));
  assert.equal(line(coast.distance_km, coast.frames[0].surface_m).split(" ").length, 3);
  assert.equal(shoreText({ ...coast.frames[0], shore_km: null }), "No shore in view");
  for (const invalid of ["", " ", "-2", "1.2", "1e3", "NaN"]) assert.equal(validGuess(invalid), false);
  assert.equal(validGuess("0"), true);
});

it("loads on the introduction and offers a retry before or after Start", async () => {
  let calls = 0;
  render(<FloatingCrustLesson load={async () => {
    if (++calls < 3) throw new Error("offline");
    return coast;
  }} />);
  await screen.findByRole("alert");
  click("Try again");
  await screen.findByRole("alert");
  click("Start");
  click("Try again");
  await screen.findByText("Find the coast");
  assert.equal(calls, 3);
});

it("allows Start while loading and stops waiting when the page closes", () => {
  let signal: AbortSignal | undefined;
  const view = render(<FloatingCrustLesson load={(s) => { signal = s; return new Promise(() => {}); }} />);
  click("Start");
  assert.equal(screen.getByRole("status").textContent, "Loading…");
  view.unmount();
  assert.ok(signal?.aborted);
});

it("locks the prediction, gates the trial and keeps exploration separate across Back and restart", async () => {
  let calls = 0;
  render(<FloatingCrustLesson load={async () => { calls++; return coast; }} />);
  click("Start");
  await screen.findByText("Find the coast");
  assert.ok(button("Next").disabled);
  click("On dry land");
  assert.match(screen.getByRole("status").textContent!, /5 m below/);
  click("Next");
  enter("-3");
  assert.ok(button("Next").disabled);
  enter("0");
  click("Next");
  remove("500");
  assert.ok(button("Next").disabled);
  click("Back");
  assert.ok((screen.getByRole("textbox") as HTMLInputElement).readOnly);
  click("Next");
  assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "500");
  remove("1000");
  click("Next");
  assert.ok(screen.getByText(/summit fell 920 m\. The shoreline moved farther out to sea/));
  enter("   ");
  assert.ok(button("Next").disabled);
  enter("Less weight lets the crust rise.");
  click("Next");
  remove("250");
  assert.ok(screen.getByText("80 m"));
  assert.ok(screen.getByText(/Up 20 m/));
  assert.ok(screen.getByText("Less weight lets the crust rise."));
  click("Back");
  assert.equal((screen.getByRole("textbox") as HTMLTextAreaElement).value, "Less weight lets the crust rise.");
  click("Next");
  assert.equal((screen.getByRole("slider") as HTMLInputElement).value, "250");
  assert.equal(calls, 1);
  click("Done");
  click("Start again");
  await screen.findByText("Find the coast");
  assert.ok(button("Next").disabled);
});
