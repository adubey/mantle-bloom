import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { lessonSlug, LESSONS } from "../src/lessons/lessonCatalog";
import MeltingLesson from "../src/lessons/melting/MeltingLesson";
import type { MeltingApi } from "../src/lessons/melting/useMelting";
import { meltingData } from "./meltingFixtures";

afterEach(cleanup);

const api: MeltingApi = { load: async () => meltingData() };

// A failing assertion on a DOM node stalls these tests, so each helper answers with a string or a boolean.
const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const nextHeld = () => button("Next").disabled;
const press = (name: string | RegExp) => fireEvent.click(button(name));
const slide = (label: string, value: number) => fireEvent.change(screen.getByLabelText(label), { target: { value: String(value) } });
const shows = (text: RegExp) => screen.queryAllByText(text).length > 0;

async function start() {
  render(<MeltingLesson api={api} />);
  press("Start");
  await screen.findByRole("heading", { name: "Three places" });
}

function toStep3() {
  for (const place of ["Spreading ridge", "Trench", "Hotspot"]) press(place);
  press("Next");
  slide("Depth of the rock", 60);
  press("Hotspot");
  slide("Depth of the rock", 100);
  press("Next");
}

function toStep4() {
  toStep3();
  press("Water from the sinking plate helps the hot rock above it melt.");
  slide("Depth of the sinking plate", 100);
  fireEvent.click(screen.getByLabelText("Add water to the hot rock"));
  press("Next");
}

function choose(place: number, field: number, value: string) {
  const selects = screen.getAllByRole("combobox");
  fireEvent.change(selects[place * 2 + field], { target: { value } });
}

describe("the melting lesson", () => {
  it("is listed", () => {
    assert.ok(LESSONS.some((l) => l.slug === "melting"));
    assert.equal(lessonSlug("/lessons/melting"), "melting");
  });

  it("holds Next until each step's task is done", async () => {
    await start();
    assert.equal(nextHeld(), true);
    press("Spreading ridge");
    press("Trench");
    assert.equal(nextHeld(), true);
    press("Hotspot");
    assert.equal(nextHeld(), false);
    press("Next");
    assert.equal(nextHeld(), true);
    slide("Depth of the rock", 60);
    assert.equal(nextHeld(), true);
    press("Hotspot");
    slide("Depth of the rock", 100);
    assert.equal(nextHeld(), false);
  });

  it("locks the prediction once the plate moves and shows the water switch only after it is followed", async () => {
    await start();
    toStep3();
    assert.equal(screen.queryByLabelText("Depth of the sinking plate") === null, true);
    press("The plates rub together and the heat melts them.");
    slide("Depth of the sinking plate", 50);
    assert.equal(button("The plates rub together and the heat melts them.").disabled, true);
    assert.equal(screen.queryByLabelText("Add water to the hot rock") === null, true);
    slide("Depth of the sinking plate", 100);
    assert.equal(nextHeld(), true);
    assert.equal(shows(/hot rock is solid/), true);
    fireEvent.click(screen.getByLabelText("Add water to the hot rock"));
    assert.equal(shows(/hot rock is partly melted/), true);
    assert.equal(nextHeld(), false);
  });

  it("keeps the first checked marker through later moves, Explore and Back", async () => {
    await start();
    toStep4();
    assert.equal(shows(/below your volcano/), false);
    assert.equal(nextHeld(), true);
    slide("Volcano's distance from the trench", 30);
    press("Check");
    slide("Volcano's distance from the trench", 150);
    press("Check");
    press("Next");
    for (let place = 0; place < 3; place++) {
      choose(place, 0, "drop");
      choose(place, 1, "shield");
    }
    press("Next");
    assert.equal(shows(/You put the volcano 30 km from the trench/), true);
    assert.equal(shows(/Your guess matches/), true);
    press("Next");
    assert.equal(shows(/Choose any place on the map/), true);
    press("Back");
    assert.equal(shows(/You put the volcano 30 km from the trench/), true);
  });

  it("explores every stored place with its own controls", async () => {
    await start();
    toStep4();
    press("Check");
    press("Next");
    for (let place = 0; place < 3; place++) {
      choose(place, 0, "water");
      choose(place, 1, "composite");
    }
    press("Next");
    press("Next");
    press("Trench 2");
    assert.equal(screen.queryByLabelText("Add water to the hot rock") !== null, true);
    press("Spreading ridge 2");
    assert.equal(screen.queryByLabelText("Add water to the hot rock") === null, true);
    slide("Temperature change", -200);
    assert.equal(shows(/It stays solid all the way up/), true);
  });

  it("offers Try again when the first request fails", async () => {
    let calls = 0;
    const flaky: MeltingApi = { load: async () => { if (++calls === 1) throw new Error("down"); return meltingData(); } };
    render(<MeltingLesson api={flaky} />);
    await screen.findByRole("button", { name: "Try again" });
    press("Try again");
    press("Start");
    await screen.findByRole("heading", { name: "Three places" });
    assert.equal(calls, 2);
  });

  it("starts a new run clean after Done", async () => {
    await start();
    toStep4();
    press("Check");
    press("Next");
    for (let place = 0; place < 3; place++) {
      choose(place, 0, "drop");
      choose(place, 1, "shield");
    }
    press("Next");
    press("Next");
    press("Done");
    press("Start again");
    await screen.findByRole("heading", { name: "Three places" });
    assert.equal(nextHeld(), true);
  });

  it("keeps every place usable when the picture is gone, and reloads past the cache", async () => {
    const asked: (boolean | undefined)[] = [];
    const watching: MeltingApi = { load: async (_signal, fresh) => { asked.push(fresh); return meltingData(); } };
    render(<MeltingLesson api={watching} />);
    press("Start");
    await screen.findByRole("heading", { name: "Three places" });
    fireEvent.error(screen.getByRole("img", { name: /map of a made-up planet/ }));
    for (const place of ["Spreading ridge", "Trench", "Hotspot"]) press(place);
    assert.equal(nextHeld(), false);
    press("Try again");
    await screen.findByRole("img", { name: /map of a made-up planet/ });
    assert.deepEqual(asked, [false, true]);
  });
});
