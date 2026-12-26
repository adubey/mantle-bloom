import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { lessonSlug, LESSONS } from "../src/lessons/lessonCatalog";
import MeltingLesson from "../src/lessons/melting/MeltingLesson";
import { guidedSite } from "../src/lessons/melting/meltingModel";
import { PlaceMap } from "../src/lessons/melting/PlaceMap";
import { Scene } from "../src/lessons/melting/Scene";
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

  it("keeps Try again visible when the map fails as it mounts", () => {
    const { picture, sites } = meltingData();
    // A cached failure can arrive before passive effects run. Dispatch during commit
    // so this case does not depend on how fast the test runner loads the lesson.
    render(
      <div ref={(node) => { node?.querySelector("img")?.dispatchEvent(new Event("error")); }}>
        <PlaceMap {...picture} sites={sites} selected={null} onSelect={() => {}} onReload={() => {}} />
      </div>,
    );
    assert.equal(button("Try again").disabled, false);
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

  it("never unlocks the prediction, even with the sinking plate slid back to its start", async () => {
    await start();
    toStep3();
    press("The plates rub together and the heat melts them.");
    const plate = screen.getByLabelText("Depth of the sinking plate") as HTMLInputElement;
    const lowest = Number(plate.min);
    slide("Depth of the sinking plate", 50);
    slide("Depth of the sinking plate", lowest);
    assert.equal(button("The plates rub together and the heat melts them.").disabled, true);
    assert.equal(screen.queryByRole("button", { name: "Water from the sinking plate helps the hot rock above it melt." }) === null, true);
    slide("Depth of the sinking plate", 100);
    assert.equal(screen.queryByLabelText("Depth of the sinking plate") === null, true);
  });

  it("says what the rising rock is doing now, and still remembers that it melted", async () => {
    await start();
    for (const place of ["Spreading ridge", "Trench", "Hotspot"]) press(place);
    press("Next");
    slide("Depth of the rock", 60);
    assert.equal(shows(/has started to melt/), true);
    slide("Depth of the rock", 180);
    assert.equal(shows(/still solid/), true);
    press("Hotspot");
    slide("Depth of the rock", 100);
    assert.equal(nextHeld(), false);
  });

  it("keeps a place chosen in Explore out of the guided steps", async () => {
    await start();
    toStep4();
    press("Check");
    press("Next");
    for (let place = 0; place < 3; place++) {
      choose(place, 0, "drop");
      choose(place, 1, "shield");
    }
    press("Next");
    assert.equal(shows(/Prepared with model version [0-9a-f]{8} on/), true);
    press("Next");
    press("Trench 2");
    for (let back = 0; back < 6; back++) press("Back");
    assert.equal(button("Hotspot").getAttribute("aria-pressed"), "true");
    assert.equal(screen.queryByRole("button", { name: "Trench 2" }) === null, true);
    assert.equal(shows(/plume of extra-hot rock/), true);
  });

  it("keeps the Explore place and its rock depth when step 1 changes", async () => {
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
    const slider = () => (screen.getByLabelText(/Depth of the rock/) as HTMLInputElement).value;
    const pressed = button("Hotspot").getAttribute("aria-pressed") === "true" ? "Hotspot" : "Spreading ridge";
    const other = pressed === "Hotspot" ? "Spreading ridge" : "Hotspot";
    slide("Depth of the rock", 70);
    for (let back = 0; back < 6; back++) press("Back");
    press(other);
    for (let next = 0; next < 6; next++) press("Next");
    assert.equal(button(pressed).getAttribute("aria-pressed"), "true");
    assert.equal(slider(), "70");
  });

  it("survives a reloaded dataset whose places have new names", async () => {
    let loads = 0;
    const renamed: MeltingApi = {
      load: async () => {
        const data = meltingData();
        if (++loads > 1) {
          data.picture.file = "planet-000000000000.jpg";
          data.sites.forEach((site) => (site.id = `${site.id}-again`));
          data.fingerprints.content = "newer";
        }
        return data;
      },
    };
    render(<MeltingLesson api={renamed} />);
    press("Start");
    await screen.findByRole("heading", { name: "Three places" });
    fireEvent.error(screen.getByRole("img", { name: /map of a made-up planet/ }));
    press("Spreading ridge");
    press("Try again");
    // The old picture can still be on screen for a moment: wait for the new planet's.
    await waitFor(() => assert.equal(
      /planet-000000000000/.test(screen.getByRole("img", { name: /map of a made-up planet/ }).getAttribute("src") ?? ""), true));
    for (const place of ["Trench", "Hotspot"]) press(place);
    // The ridge opened on the old planet does not count on the new one.
    assert.equal(nextHeld(), true);
    press("Spreading ridge");
    assert.equal(nextHeld(), false);
  });

  it("labels where each picture comes from", async () => {
    await start();
    assert.equal(shows(/from the model/), true);
    assert.equal(shows(/textbook/), true);
  });

  it("holds step 5 until all six answers are picked, then shows the student's own beside the textbook's", async () => {
    await start();
    toStep3();
    press("The plates rub together and the heat melts them.");
    slide("Depth of the sinking plate", 100);
    fireEvent.click(screen.getByLabelText("Add water to the hot rock"));
    press("Next");
    press("Check");
    press("Next");
    for (let place = 0; place < 3; place++) {
      choose(place, 0, "slabMelts");
      choose(place, 1, "shield");
    }
    choose(2, 1, "");
    assert.equal(nextHeld(), true);
    choose(2, 1, "shield");
    assert.equal(nextHeld(), false);
    press("Next");
    assert.equal(shows(/Your guess: The plates rub together/), true);
    assert.equal(shows(/You chose: The sinking plate heats up/), true);
  });

  it("offers Try again on the stage when the request fails after Start", async () => {
    let fail: () => void = () => {};
    let calls = 0;
    const late: MeltingApi = {
      load: () => (++calls === 1 ? new Promise((_resolve, reject) => { fail = () => reject(new Error("down")); }) : Promise.resolve(meltingData())),
    };
    render(<MeltingLesson api={late} />);
    press("Start");
    fail();
    await screen.findByRole("button", { name: "Try again" });
    press("Try again");
    await screen.findByRole("heading", { name: "Three places" });
  });

  it("draws the followed rock at one height in the slice and the chart, with one scale sideways and down", () => {
    const site = guidedSite(meltingData(), "ridge");
    const { container } = render(<Scene site={site} rock={{ xKm: 0, depthKm: 90, melting: false, tempC: 1390 }} />);
    const dots = [...container.querySelectorAll("circle.melting-rock")].map((dot) => Number(dot.getAttribute("cy")));
    assert.equal(dots.length, 2);
    assert.equal(dots[0], dots[1]);
    // One drawing unit per kilometre: the 100 km scale bar is 100 units, and so is 100 km of depth.
    const bar = container.querySelector("line[data-scale]")!;
    assert.equal(Number(bar.getAttribute("x2")) - Number(bar.getAttribute("x1")), 100);
    const depths = [...container.querySelectorAll(".melting-axis line[data-grid]")].map((line) => Number(line.getAttribute("y1")));
    assert.equal(depths[2] - depths[0], 100);
  });

  it("keeps the whole volcano sketch under its water", () => {
    const { container } = render(<Scene site={guidedSite(meltingData(), "hotspot")} />);
    const water = container.querySelector(".melting-drawn rect")!;
    const surface = Number(water.getAttribute("y"));
    const heights = [...container.querySelector("path[data-dome]")!.getAttribute("d")!.matchAll(/-?[\d.]+ (-?[\d.]+)/g)].map((m) => Number(m[1]));
    assert.ok(heights.length > 3 && Math.min(...heights) > surface);
    assert.ok(Math.max(...heights) <= surface + Number(water.getAttribute("height")));
  });
});
