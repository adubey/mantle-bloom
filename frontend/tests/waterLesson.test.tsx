import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it, mock } from "node:test";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { readFileSync } from "node:fs";
import { lessonSlug, LESSONS } from "../src/lessons/lessonCatalog";
import type { WaterApi } from "../src/lessons/water/useWater";
import type { WaterMapApi } from "../src/lessons/water/useWaterMap";
import { LESSON_IDLE_MS } from "../src/lessons/useIdleTimeout";
import WaterLesson from "../src/lessons/water/WaterLesson";
import { formatSig, type ReservoirId, type RowStatus, type WaterPlanet, type WaterRun } from "../src/lessons/water/waterModel";
import { DATASET, DATASETS, body, deferred, fake, fakeMap, mapBody } from "./waterFixtures";

afterEach(() => {
  cleanup();
  mock.timers.reset();
});

// React's development build records every component render as a performance measure and copies the component's props into
// it. The map is a big prop (a 260 KB raster), so left alone the timeline keeps about 50 MB per test and this file reaches
// 2 GB. Nothing here reads the timeline.
performance.measure = (() => undefined) as unknown as typeof performance.measure;

const api: WaterApi = { run: async (stop) => fake(stop) };
const mapApi: WaterMapApi = { map: async () => fakeMap() };

// A prepared answer with one row's status changed, for the steps that must cope with a row that stops qualifying.
function patched(stop: number, id: ReservoirId, status: RowStatus): WaterRun {
  const run = fake(stop);
  return { ...run, rows: { ...run.rows, [id]: { ...run.rows[id], status } } };
}

const button = (name: string | RegExp) => screen.getByRole("button", { name }) as HTMLButtonElement;
const click = (name: string | RegExp) => fireEvent.click(button(name));
const next = () => click("Next");
const enter = (label: RegExp, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const slider = () => screen.getByRole("slider") as HTMLInputElement;
const heading = (name: string) => screen.getByRole("heading", { name });

async function start(use: WaterApi = api) {
  render(<WaterLesson api={use} mapApi={mapApi} />);
  click("Start");
  await screen.findByRole("table");
}

// Each step's one task, so a test can stand at any step.
function doSee() { click("Atmosphere"); next(); }
function doRead() { fireEvent.click(screen.getAllByRole("button", { name: "Where does it go?" })[0]); next(); }
function doCalculate() {
  enter(/Your estimate for Atmosphere/, "days");
  enter(/Your estimate for Liquid ocean/, "millennia");
  enter(/Your estimate for Lakes/, "decades");
  enter(/Your estimate for Glaciers/, "millennia");
  next();
}
// Raise the sunlight as the step asks, then say how much the ocean's time changed, which is only asked afterwards.
async function measure(size = "10% to 25%") {
  fireEvent.change(slider(), { target: { value: "4" } });
  fireEvent.click(await screen.findByRole("button", { name: size }));
  await arrived();
}
// The changed setting's numbers have arrived when the step lets the student go on.
const arrived = () => waitFor(() => assert.ok(!button("Next").disabled));
async function doChange(prediction = "Shorter") {
  click(prediction);
  await measure();
  next();
}
async function reach(step: 1 | 2 | 3 | 4 | 5 | 6) {
  await start();
  const tasks = [doSee, doRead, doCalculate, doChange, () => next()];
  for (let i = 0; i < step - 1; i++) await tasks[i]();
}

describe("catalog and routing", () => {
  const realFetch = globalThis.fetch;
  afterEach(() => { globalThis.fetch = realFetch; });

  it("is listed in the catalog and routed from its address", () => {
    const entry = LESSONS.find((lesson) => lesson.slug === "water");
    assert.ok(entry);
    assert.equal(lessonSlug("/lessons/water"), "water");
    // LessonsApp pulls in the stylesheet, which the test runner cannot load, so its routing is read from the source.
    const app = readFileSync(new URL("../src/lessons/LessonsApp.tsx", import.meta.url), "utf8");
    assert.match(app, /import\("\.\/water\/WaterLesson"\)/);
    assert.match(app, /slug === "water" \? <WaterLesson \/>/);
  });

  it("asks the server for today's answers, then the guided ones, when opened from its address", async () => {
    const asked: string[] = [];
    globalThis.fetch = (async (url: unknown) => {
      asked.push(String(url));
      if (String(url).includes("/water/map")) return new Response(JSON.stringify(mapBody()));
      return new Response(JSON.stringify(body(Number(new URL(String(url), "http://x").searchParams.get("sunlight")))));
    }) as typeof fetch;
    render(<WaterLesson />);
    await screen.findByRole("heading", { name: "Where does water stay the longest?" });
    await waitFor(() => assert.equal(asked.length, 3));
    const numbers = asked.filter((url) => !url.includes("/water/map"));
    assert.match(numbers[0], /\/public\/lessons\/water\?planet=earth&sunlight=0/);
    assert.match(numbers[1], /sunlight=4/);
    assert.equal(asked.filter((url) => /\/public\/lessons\/water\/map\?planet=earth/.test(url)).length, 1, "the map is asked for once, from the opening screen");
  });
});

describe("the opening screen and loading", () => {
  it("lets the student start at once and shows the table when the baseline arrives", async () => {
    const gate = deferred<void>();
    const slow: WaterApi = { run: async (stop) => { await gate.promise; return fake(stop); } };
    render(<WaterLesson api={slow} mapApi={mapApi} />);
    click("Start");
    assert.ok(screen.getByRole("status").textContent?.includes("Loading the model planet"));
    assert.equal(screen.queryByRole("table"), null);
    gate.resolve();
    await screen.findByRole("table");
    assert.equal(screen.queryByText(/Loading the model planet/), null);
  });

  it("offers Try again on the opening screen, and the lesson goes on once the answer comes", async () => {
    let up = false;
    const flaky: WaterApi = { run: async (stop) => { if (!up) throw new Error("down"); return fake(stop); } };
    render(<WaterLesson api={flaky} mapApi={mapApi} />);
    await screen.findByText("The model did not answer.");
    up = true;
    click("Try again");
    await waitFor(() => assert.equal(screen.queryByText("The model did not answer."), null));
    click("Start");
    await screen.findByRole("table");
  });

  it("offers Try again on the stage too", async () => {
    let up = false;
    const flaky: WaterApi = { run: async (stop) => { if (!up) throw new Error("down"); return fake(stop); } };
    render(<WaterLesson api={flaky} mapApi={mapApi} />);
    await screen.findByText("The model did not answer.");
    click("Start");
    const alert = await screen.findByText(/The model did not answer\. down/);
    assert.match(alert.textContent ?? "", /down/);
    up = true;
    click("Try again");
    await screen.findByRole("table");
  });

  it("says the data changed, and starts clean when the student reloads", async () => {
    let swapped = true;
    const changing: WaterApi = { run: async (stop) => fake(stop, swapped && stop === 4 ? "e".repeat(64) : undefined) };
    await start(changing);
    const alert = await screen.findByRole("alert");
    assert.match(alert.textContent ?? "", /data changed/);
    swapped = false;
    click("Reload the lesson");
    await waitFor(() => assert.equal(screen.queryByRole("alert"), null));
    assert.ok(screen.getByRole("table"));
  });
});

describe("a dataset change in the middle of the lesson", () => {
  it("starts the lesson again from the first step, with none of the old work", async () => {
    let swapped = false;
    const changing: WaterApi = { run: async (stop) => fake(stop, swapped && stop === 2 ? "e".repeat(64) : undefined) };
    await start(changing);
    doSee(); doRead(); doCalculate();
    click("Longer");
    swapped = true;
    fireEvent.change(slider(), { target: { value: "2" } });
    await screen.findByText(/data changed/);
    swapped = false;
    click("Reload the lesson");
    await waitFor(() => assert.ok(heading("See the reservoirs")));
    assert.equal(button("Next").disabled, true, "the row selected before is forgotten");
    await screen.findByRole("table");
    assert.equal(button("Atmosphere").getAttribute("aria-pressed"), "false");
    doSee(); doRead();
    assert.equal((screen.getByLabelText(/Your estimate for Atmosphere/) as HTMLSelectElement).value, "", "so are the picked ranges");
    doCalculate();
    assert.ok(heading("Change the climate"));
    assert.equal(screen.queryAllByText(/\d at today's sunlight/).length, 0, "the +2% numbers (and the notes of what they were) are not shown before the prediction");
    click("Longer");
    assert.equal(slider().value, "0", "the control is back at today's sunlight");
    assert.equal(screen.queryByText("You have changed the sunlight, so your prediction is locked in."), null);
  });
});

describe("steps 1 and 2: the reservoirs and what leaves them", () => {
  it("holds Next until the student has selected a reservoir, and shows what is not modelled", async () => {
    await start();
    assert.ok(heading("See the reservoirs"));
    assert.equal(button("Next").disabled, true);
    assert.match(screen.getByText(/Select a reservoir in the table/).textContent ?? "", /continue/);
    assert.ok(screen.getByText("Groundwater"), "an absent reservoir is named");
    assert.equal(screen.queryByText(/Water leaving in a year/), null, "the flow column waits for step 2");
    click("Rivers");
    assert.equal(button("Rivers").getAttribute("aria-pressed"), "true");
    assert.ok(screen.getByText(/The water flowing in river channels/));
    assert.equal(button("Next").disabled, false);
  });

  it("explains the planet's arrows only while a breakdown is open", async () => {
    await reach(2);
    assert.equal(screen.queryByText(/Gold arrows show where the water/), null, "no arrows, so no note about them");
    const toggle = screen.getAllByRole("button", { name: "Where does it go?" })[1]; // the ocean
    fireEvent.click(toggle);
    assert.ok(screen.getByText(/Gold arrows show where the water of the row you opened last goes/));
    assert.ok(screen.getByText(/join kinds of place.*not particular lakes or rivers/), "they are schematic, and the page says so");
    const rivers = screen.getAllByRole("button", { name: "Where does it go?" })[2];
    fireEvent.click(rivers);
    assert.equal(toggle.getAttribute("aria-expanded"), "false", "one breakdown is open at a time, the one the planet shows");
    assert.equal(rivers.getAttribute("aria-expanded"), "true");
    fireEvent.click(rivers);
    assert.equal(screen.queryByText(/Gold arrows show where the water/), null);
  });

  it("draws the arrows of the open breakdown at every step that has one", async () => {
    await reach(2);
    fireEvent.click(screen.getAllByRole("button", { name: "Where does it go?" })[1]);
    assert.ok(screen.getByText(/Gold arrows show where the water/), "step 2");
    next();
    doCalculate();
    assert.ok(heading("Change the climate"));
    assert.ok(screen.getByText(/Gold arrows show where the water/), "it is still open, so the planet still shows it");
  });

  it("does the same thing from the button under the planet as from Where does it go?", async () => {
    await reach(2);
    const rivers = () => within(screen.getByRole("table")).getByRole("button", { name: "Rivers" }).closest("tr")!;
    const state = () => ({
      expanded: within(rivers()).getByRole("button", { name: "Where does it go?" }).getAttribute("aria-expanded"),
      lit: button("Rivers on the planet").getAttribute("aria-pressed"),
      words: (document.querySelector(".lesson-planet-info")?.textContent ?? "").slice(0, 30),
      arrows: screen.queryByText(/Gold arrows show where the water/) !== null,
    });
    click("Rivers on the planet");
    const fromPlanet = state();
    assert.equal(fromPlanet.expanded, "true");
    assert.equal(fromPlanet.lit, "true");
    click("Ocean on the planet");
    fireEvent.click(within(rivers()).getByRole("button", { name: "Where does it go?" }));
    assert.deepEqual(state(), fromPlanet);
  });

  it("turns the table to the row chosen on the planet, and leaves it alone for a choice made in the table", async () => {
    await start();
    const order = () => Array.from(document.querySelectorAll("tbody th")).map((th) => th.textContent);
    const usual = order();
    click("Rivers on the planet");
    assert.deepEqual(order(), [...usual.slice(2), ...usual.slice(0, 2)], "rivers first, the rest following round");
    click("Atmosphere");
    assert.equal(order()[0], "Rivers", "a row clicked in the table stays where it is");
    click("Ocean on the planet");
    assert.equal(order()[0], "Liquid ocean");
  });

  it("holds Next until a breakdown with water leaving it has been opened by the student", async () => {
    const lakesGone: WaterApi = { run: async (stop) => (stop === 0 ? patched(0, "rivers", "unavailable") : fake(stop)) };
    await start(lakesGone);
    click("Atmosphere");
    next();
    assert.ok(heading("Read the volumes and flows"));
    assert.equal(button("Next").disabled, true, "nothing opens by itself");
    const toggles = screen.getAllByRole("button", { name: "Where does it go?" });
    assert.equal(toggles.length, 5);
    fireEvent.click(toggles[2]); // rivers: marked unavailable in this answer
    assert.equal(toggles[2].getAttribute("aria-expanded"), "true");
    assert.equal(button("Next").disabled, true, "an unavailable row does not count");
    fireEvent.click(toggles[1]);
    assert.equal(button("Next").disabled, false);
    assert.ok(screen.getByText(/Evaporates: .* km³ per year \(100\.0%\)/), "the breakdown lists where the ocean's water goes");
    fireEvent.click(toggles[1]);
    assert.equal(toggles[1].getAttribute("aria-expanded"), "false");
    assert.equal(button("Next").disabled, false, "closing it again does not undo the step");
  });
});

describe("step 3: estimating", () => {
  it("works one row for the student and holds Next until every other estimate has a range picked", async () => {
    await reach(3);
    assert.ok(heading("Estimate how long water stays"));
    assert.ok(screen.getByText(/^Worked example, Rivers: it holds .* km³ and .* km³ leave it each year, so water stays about 3\.0 days\.$/));
    assert.equal(screen.queryByLabelText(/Your estimate for Rivers/), null, "the worked row has no choice");
    assert.equal(button("Next").disabled, true);
    enter(/Your estimate for Atmosphere/, "days");
    assert.equal(button("Next").disabled, true, "the ocean's choice is still empty");
    enter(/Your estimate for Liquid ocean/, "years");
    assert.equal(button("Next").disabled, true, "the lakes' and the glaciers' choices are still empty");
    enter(/Your estimate for Lakes/, "years");
    assert.equal(button("Next").disabled, true, "the glaciers' choice is still empty");
    enter(/Your estimate for Glaciers/, "days");
    assert.equal(button("Next").disabled, false, "a wrong pick does not hold the student back");
    assert.equal(screen.getAllByText(/^Further off\. The model gets /).length, 2, "the ocean's and the glaciers' picks are far off");
    assert.ok(screen.getByText(/^One range away\. The model gets 55\.5 years\.$/), "years for 55.5 years is the range next to decades");
    assert.ok(screen.getByText(/^Further off\. The model gets 2,?710 years\.$/), "the model's value is given beside the choice that was wrong");
    assert.ok(screen.getByText(/^Right range\. The model gets 6\.1 days\.$/));
    enter(/Your estimate for Liquid ocean/, "centuries");
    assert.ok(screen.getByText(/^One range away\. The model gets 2,?710 years\.$/));
    enter(/Your estimate for Liquid ocean/, "millennia");
    assert.ok(screen.getByText(/^Right range\. The model gets 2,?710 years\.$/));
  });

  it("offers the five ranges, shortest first, in plain words and no units to convert", async () => {
    await reach(3);
    const choice = screen.getByLabelText(/Your estimate for Atmosphere/) as HTMLSelectElement;
    assert.equal(choice.tagName, "SELECT");
    assert.deepEqual(
      [...choice.options].map((o) => o.textContent),
      ["Choose a range", "Days or weeks", "Months to a few years", "Decades", "Centuries", "Thousands of years"],
    );
    assert.equal(screen.queryByText(/divide|365\.25|÷/i), null, "the step does not ask for arithmetic");
  });

  it("has nothing to wait for when the worked row is the only one with an estimate", async () => {
    const only: WaterApi = {
      run: async (stop) => {
        const run = fake(stop);
        const gone = Object.fromEntries((["atmosphere", "ocean", "lakes", "ice"] as const).map((id) => [id, { ...run.rows[id], status: "unavailable" as const }]));
        return { ...run, rows: { ...run.rows, ...gone } };
      },
    };
    await start(only);
    doSee();
    fireEvent.click(screen.getAllByRole("button", { name: "Where does it go?" })[2]); // rivers: the only row with water to show
    next();
    assert.ok(heading("Estimate how long water stays"));
    assert.equal(button("Next").disabled, false);
  });

  it("gives a store that is still filling or draining no choice, and says why in words", async () => {
    const settling: WaterApi = {
      run: async (stop) => {
        const run = fake(stop);
        return { ...run, rows: { ...run.rows, lakes: { ...run.rows.lakes, status: "still_filling" }, ice: { ...run.rows.ice, status: "still_draining" } } };
      },
    };
    await start(settling);
    doSee(); doRead();
    assert.equal(screen.queryByLabelText(/Your estimate for Lakes/), null);
    assert.equal(screen.queryByLabelText(/Your estimate for Glaciers/), null);
    assert.equal(screen.getAllByText("Still filling, so no replacement time").length, 1);
    assert.equal(screen.getAllByText("Still draining, so no replacement time").length, 1);
    assert.ok(screen.getByText(/has no choice to make/));
  });

  it("does not show the model's times while the student is working them out", async () => {
    await reach(3);
    assert.equal(screen.queryByText(/The model's time/), null);
    assert.equal(screen.queryByText(/2,?710/), null);
    assert.equal(screen.queryByText(/6\.1 days/), null);
  });
});

describe("step 4: change the climate", () => {
  it("gives the years at today's sunlight to guess from, in the table and beside the question", async () => {
    await reach(4);
    assert.ok(screen.getByText(/At today's sunlight the model gives 2,?710 years for the liquid ocean\./));
    assert.ok(screen.getByRole("columnheader", { name: "The model's time at today's sunlight" }));
    assert.ok(screen.getAllByText("6.1 days").length > 0, "the air's time is in the new column");
    click("Longer");
    await measure();
    assert.ok(screen.getByText(/At today's sunlight the model gives 2,?710 years/), "it stays while the table shows the new setting");
  });

  it("asks for a direction before the control exists, and how much only once the sunlight has been raised", async () => {
    await reach(4);
    assert.ok(heading("Change the climate"));
    assert.equal(screen.queryByRole("slider"), null);
    assert.ok(screen.getByText("Answer to unlock the sunlight control."));
    assert.ok(button("Next").disabled);
    click("Longer");
    assert.ok(slider());
    assert.equal(screen.queryByRole("button", { name: "10% to 25%" }), null, "there is no change to measure yet");
    assert.equal(screen.queryByRole("columnheader", { name: "The model's time" }), null);
    assert.equal(screen.queryAllByRole("textbox").length, 0, "there is no number to type");
    fireEvent.change(slider(), { target: { value: "2" } });
    assert.equal(screen.queryByRole("button", { name: "10% to 25%" }), null, "a setting other than the guided one is not the experiment");
    fireEvent.change(slider(), { target: { value: "4" } });
    fireEvent.click(await screen.findByRole("button", { name: "5% to 10%" }));
    await arrived();
    click("About the same");
    assert.equal(button("Longer").getAttribute("aria-pressed"), "true", "the prediction is locked in");
    click("25% or more");
    assert.equal(button("25% or more").getAttribute("aria-pressed"), "true", "the size is read from the result, so it can be corrected");
    assert.equal(button("5% to 10%").getAttribute("aria-pressed"), "false");
    assert.ok(screen.getByRole("columnheader", { name: "The model's time" }), "the new times are there to compare with today's");
    assert.match(screen.getByRole("table").textContent ?? "", /2,?280 years/);
    assert.ok(screen.getByText(/Liquid ocean: 2,?710 years at today's sunlight, 2,?280 years at \+4%\./), "both times are beside the question");
  });

  it("asks how much even of a student who said the time would stay the same", async () => {
    await reach(4);
    click("About the same");
    fireEvent.change(slider(), { target: { value: "4" } });
    await screen.findByRole("button", { name: "Less than 5%" });
    assert.ok(button("Next").disabled);
    assert.ok(screen.getByText("Choose how much the time changed to continue."));
    await measure("Less than 5%");
  });

  it("locks the prediction the first time the sunlight leaves today's setting, not only at the guided one", async () => {
    await reach(4);
    click("Longer");
    fireEvent.change(slider(), { target: { value: "-2" } });
    assert.ok(screen.getByText("You have changed the sunlight, so your prediction is locked in."));
    assert.equal(button("Shorter").disabled, true, "a locked answer says so to the keyboard and screen readers, not only by ignoring clicks");
    click("Shorter");
    assert.equal(button("Longer").getAttribute("aria-pressed"), "true");
    assert.equal(button("Shorter").getAttribute("aria-pressed"), "false");
    fireEvent.change(slider(), { target: { value: "0" } });
    click("About the same");
    assert.equal(button("Longer").getAttribute("aria-pressed"), "true", "going back to today's sunlight does not unlock it");
  });

  it("explains uneven rivers only once a changed sunlight can be seen, and only for the rivers", async () => {
    await reach(4);
    const note = () => screen.queryByText(/^Not every river grows when the sunlight does/);
    click("Rivers on the planet");
    assert.equal(note(), null, "before the prediction it would hint at the answer");
    click("Longer");
    assert.equal(note(), null, "the sunlight has not moved yet");
    await measure();
    assert.ok(note());
    click("Lakes on the planet");
    assert.equal(note(), null);
    click("Rivers on the planet");
    next();
    assert.equal(note(), null, "the result step has no sunlight control");
    next();
    assert.ok(note(), "Explore moves the sunlight again");
  });

  it("holds Next while another setting than the guided one is on screen", async () => {
    await reach(4);
    click("Longer");
    await measure();
    fireEvent.change(slider(), { target: { value: "2" } });
    await waitFor(() => assert.ok(button("Next").disabled));
    fireEvent.change(slider(), { target: { value: "4" } });
    await arrived();
  });

  it("still goes on when the ocean has no calculated time at the guided setting", async () => {
    const lost: WaterApi = { run: async (stop) => (stop === 4 ? patched(4, "ocean", "interval_sensitive") : fake(stop)) };
    await start(lost);
    doSee(); doRead(); doCalculate();
    click("Shorter");
    fireEvent.change(slider(), { target: { value: "4" } });
    await arrived();
    assert.equal(screen.queryByRole("button", { name: "Less than 5%" }), null, "there is no change to put a size on");
    next();
    assert.ok(screen.getByText(/cannot be compared/));
    assert.equal(screen.queryByText(/size of the change/), null);
  });
});

describe("step 5: what you found", () => {
  it("shows the student's work beside the model's, with the limits and where the numbers came from", async () => {
    await reach(5);
    assert.ok(heading("What you found"));
    assert.ok(screen.getByText("The model agrees with your prediction."));
    assert.ok(screen.getByText(/Liquid ocean: 2,710 years at today's sunlight, 2,280 years at \+4%\./));
    assert.ok(screen.getByText("changed by 15.9%"), "the change between the two times as shown");
    assert.ok(screen.getByText("You read the size of the change as “10% to 25%”. That is right."));
    assert.ok(screen.getByText(/Atmosphere: 6\.1 days at today's sunlight, 6\.1 days at \+4%\./));
    assert.equal(screen.getAllByText(/Time is stored water divided by the water leaving each year/).length, 3, "ocean, rivers and air");
    assert.ok(screen.getByText(/Rivers: 3\.0 days at today's sunlight, 2\.\d days at \+4%\./), "the rivers are shown beside the ocean");
    assert.match(screen.getByRole("table").textContent ?? "", /Worked example: 3\.0 days/);
    assert.ok(screen.getByRole("columnheader", { name: "The model's time" }));
    assert.ok(screen.getByText(`Model revision ${DATASET.engine_revision.slice(0, 10)}, prepared ${DATASET.prepared.date}.`));
    const limits = screen.getByRole("heading", { name: "What to keep in mind" }).closest("section")!;
    assert.equal(within(limits).getAllByRole("listitem").length, 4);
    assert.ok(within(limits).getByText(/holds the ocean's volume fixed/));
  });

  it("says when the size is outside the range the student picked", async () => {
    await start();
    doSee(); doRead(); doCalculate();
    click("Shorter");
    await measure("Less than 5%");
    next();
    assert.ok(screen.getByText("You read the size of the change as “Less than 5%”. The model's change is outside that range."));
    assert.ok(screen.getByText("The model agrees with your prediction."), "the direction is judged on its own");
  });

  it("says when the model disagrees, without scoring the student", async () => {
    await start();
    doSee(); doRead(); doCalculate();
    await doChange("Longer");
    assert.ok(screen.getByText("The model shows something different from your prediction."));
    assert.doesNotMatch(document.body.textContent ?? "", /correct|wrong|you scored|points/i);
  });
});

describe("step 5: the words match", () => {
  it("writes the student's prediction and the model's answer in the same words", async () => {
    await reach(5);
    const box = document.querySelector(".lesson-compare") as HTMLElement;
    const [mine, model] = Array.from(box.querySelectorAll("strong")).map((node) => node.textContent);
    assert.equal(mine, "Shorter");
    assert.equal(model, mine, "a matching prediction reads as the same answer");
    assert.match(document.body.textContent ?? "", /so the time is shorter/);
  });
});

describe("the planet", () => {
  const frame = () => screen.getByRole("group", { name: /^The model planet\./ });
  const info = () => document.querySelector(".lesson-planet-info")?.textContent ?? "";
  const selectedRows = () => Array.from(document.querySelectorAll("tr[data-selected]")).map((row) => row.querySelector("th")?.textContent);

  it("shows the planet on the first step, with every kind of feature named in words and a text description", async () => {
    await start();
    assert.match(frame().getAttribute("aria-label") ?? "", /A globe of the model planet: \d+(\.\d)? million square kilometres of ocean, its 250 largest lakes, its 30 largest rivers/);
    for (const kind of ["Ocean", "Lakes", "Rivers", "Glaciers and ice sheets"]) assert.ok(button(`${kind} on the planet`), kind);
    assert.ok(screen.getByText("Land"));
    assert.match(info(), /Nothing is picked/);
    assert.ok(screen.getByText(/Lakes and ice are shown as the planet settled/));
  });

  it("selects the table's row when a feature is chosen, and says what it is and where its water goes", async () => {
    await start();
    click("Lakes on the planet");
    assert.deepEqual(selectedRows(), ["Lakes and lake ice"]);
    assert.equal(button("Lakes on the planet").getAttribute("aria-pressed"), "true");
    assert.equal(button("Next").disabled, false, "choosing a feature on the planet counts as selecting a reservoir");
    assert.match(info(), /^Lakes: the \d+ largest are lit/, "the button lights every lake, not the largest one");
    assert.match(info(), /Where the water leaving it goes: Spills over \(\d+%\); Evaporates \(\d+%\)/);
    click("Glaciers and ice sheets on the planet");
    assert.deepEqual(selectedRows(), ["Glaciers and ice sheets"]);
    assert.match(info(), /^Glaciers and ice sheets: [\d.]+ million km², [\d,]+ m thick on average and up to [\d,]+ m\./);
    click("Ocean on the planet");
    assert.match(info(), /^Ocean: [\d.]+ million km² of the planet\./);
    assert.match(info(), /Evaporates \(100%\)/);
  });

  it("shows the planet's feature for a row the student selects in the table", async () => {
    await start();
    click("Rivers");
    assert.match(info(), /^Rivers: the 30 largest are lit on the planet, thicker where they carry more water\./, "the whole reservoir is lit, so the words are about all of it");
    click("Lakes and lake ice");
    assert.match(info(), /^Lakes: the \d+ largest are lit on the planet\. Together with the smaller ones they hold about [\d,]+ km³ of water\./);
    click("Rivers");
    fireEvent.keyDown(frame(), { key: "ArrowRight" });
    assert.match(info(), /^River 2 of the 30 largest: about [\d,]+ km long\. At this sunlight it carries [\d,]+ m³ of water a second to (the ocean|a lake|a dry basin with no way out to the sea)\./, "a feature the student picks is described on its own");
    click("Rivers on the planet");
    assert.match(info(), /^Rivers: the 30 largest/, "the button lights all of them again");
    fireEvent.keyDown(frame(), { key: "ArrowRight" });
    click("Lakes and lake ice");
    assert.match(info(), /^Lakes: the \d+ largest are lit/);
    click("Rivers");
    assert.match(info(), /^Rivers: the 30 largest/, "coming back to a row lights its whole reservoir again, not the river picked before");
    click("Atmosphere");
    assert.match(info(), /Nothing is picked/, "the air has no place on the map");
  });

  it("is reached from the keyboard without trapping it: the arrow keys step through the features and Tab still leaves", async () => {
    await start();
    const keys = (key: string) => fireEvent.keyDown(frame(), { key });
    keys("ArrowRight");
    assert.match(info(), /^Ocean:/);
    assert.deepEqual(selectedRows(), ["Liquid ocean"]);
    keys("ArrowRight");
    assert.match(info(), /^Glaciers and ice sheets:/);
    keys("ArrowRight");
    assert.match(info(), /^Lake 1 of/);
    keys("ArrowLeft");
    assert.match(info(), /^Glaciers and ice sheets:/);
    keys("ArrowLeft");
    keys("ArrowLeft");
    assert.match(info(), /^River 20 of the 30 largest/, "before the first is the last the keyboard reaches");
    const tab = new window.KeyboardEvent("keydown", { key: "Tab", bubbles: true, cancelable: true });
    frame().dispatchEvent(tab);
    assert.equal(tab.defaultPrevented, false, "Tab is left alone, so the keyboard can move on");
    const selectedBefore = selectedRows();
    keys("a");
    assert.deepEqual(selectedRows(), selectedBefore);
  });

  it("stays on screen at every step, beside the step box, with the table under Back and Next", async () => {
    await start();
    assert.ok(frame());
    const table = () => screen.getByRole("table");
    const under = () => {
      // The table is in the column with the step box (after its Back and Next), not in the stage with the planet.
      const panel = document.querySelector(".lesson-panel")!;
      return !!(panel.compareDocumentPosition(table()) & 4) && !table().closest(".lesson-stage");
    };
    assert.ok(under(), "step 1");
    doSee();
    assert.ok(frame() && under(), "step 2");
    doRead();
    assert.ok(frame() && under(), "step 3, where the student works the ranges out");
    doCalculate();
    assert.ok(frame() && under(), "step 4");
    await doChange();
    assert.ok(frame() && under(), "step 5");
    next();
    assert.ok(frame() && under(), "and Explore");
  });

  it("shows the rivers at the sunlight on screen, so moving the sun changes what the planet says", async () => {
    await reach(4);
    click("Longer");
    click("Rivers on the planet");
    fireEvent.keyDown(frame(), { key: "ArrowRight" });
    fireEvent.keyDown(frame(), { key: "ArrowLeft" });
    assert.match(info(), /^River 1 of/);
    const today = info();
    fireEvent.change(slider(), { target: { value: "4" } });
    await waitFor(() => assert.notEqual(info(), today), { timeout: 2000 });
    const flow = (text: string) => Number((/carries ([\d,]+) m³/.exec(text) ?? [])[1]?.replace(/,/g, ""));
    assert.ok(flow(info()) > flow(today), "a sunnier world has more water running in its biggest river");
  });

  it("goes on without the planet when it cannot be had, and offers to ask again", async () => {
    let up = false;
    const flaky: WaterMapApi = { map: async () => { if (!up) throw new Error("no map"); return fakeMap(); } };
    render(<WaterLesson api={api} mapApi={flaky} />);
    click("Start");
    await screen.findByRole("table");
    await screen.findByText(/The map did not load\. The table and the steps work without it\./);
    click("Rivers");
    assert.equal(button("Next").disabled, false, "the lesson is the same without the map");
    up = true;
    click("Try again");
    await screen.findByRole("group", { name: /^The model planet\./ });
    assert.equal(screen.queryByText(/The map did not load/), null);
  });

  it("does not show a planet from another version of the data than the numbers", async () => {
    const other: WaterMapApi = { map: async () => fakeMap("e".repeat(64)) };
    render(<WaterLesson api={api} mapApi={other} />);
    click("Start");
    await screen.findByRole("table");
    await screen.findByText(/The map did not load/);
    assert.equal(screen.queryByRole("group", { name: /^The model planet\./ }), null);
  });

  it("asks past the browser's cache when it tries again, so a stale cached map is replaced", async () => {
    const asked: (boolean | undefined)[] = [];
    const stale: WaterMapApi = { map: async (_signal, fresh) => { asked.push(fresh); return fakeMap(fresh ? undefined : "e".repeat(64)); } };
    render(<WaterLesson api={api} mapApi={stale} />);
    click("Start");
    await screen.findByText(/The map did not load/);
    click("Try again");
    await screen.findByRole("group", { name: /^The model planet\./ });
    assert.deepEqual(asked.map(Boolean), [false, true]);
  });

  it("says the map is loading until it arrives", async () => {
    const gate = deferred<void>();
    const slow: WaterMapApi = { map: async () => { await gate.promise; return fakeMap(); } };
    render(<WaterLesson api={api} mapApi={slow} />);
    click("Start");
    await screen.findByRole("table");
    assert.ok(screen.getByText("Loading the map."));
    gate.resolve();
    await screen.findByRole("group", { name: /^The model planet\./ });
    assert.equal(screen.queryByText("Loading the map."), null);
  });
});

// The planets (milestone 11): an API that answers for whichever planet it is asked about, and records the asking.
function planetApis() {
  const asked: { numbers: (string | undefined)[]; maps: (string | undefined)[] } = { numbers: [], maps: [] };
  const numbers: WaterApi = { run: async (stop, _signal, _fresh, planet) => { asked.numbers.push(planet); return fake(stop, undefined, planet); } };
  const maps: WaterMapApi = { map: async (_signal, _fresh, planet) => { asked.maps.push(planet); return fakeMap(undefined, planet); } };
  return { asked, numbers, maps };
}
// The atmosphere's stored water, to three figures, tells the planets apart. Read from the datasets, so a rebuild keeps it.
const airOf = (planet: WaterPlanet) => formatSig(DATASETS[planet].scenarios["0"].rows.atmosphere.stock_m3 / 1e9, 3);
const EARTH_AIR = airOf("earth");
const MADE_UP_AIR = airOf("made_up");

describe("choosing a planet", () => {
  it("offers Earth, already chosen, and a made-up planet that is said not to be a real place", () => {
    render(<WaterLesson api={api} mapApi={mapApi} />);
    // Each planet is shown as a still picture on its own choice, before the student chooses (the names label them, so the pictures are decorative).
    const pictures = [...document.querySelectorAll<HTMLImageElement>(".lesson-planet-choice button img")];
    assert.deepEqual(pictures.map((img) => img.getAttribute("src")), ["/water-lesson/planet-earth.png", "/water-lesson/planet-made-up.png"]);
    assert.ok(pictures.every((img) => img.getAttribute("alt") === ""));
    assert.equal(button("Earth").querySelector("img")?.getAttribute("src"), "/water-lesson/planet-earth.png", "the picture is on the button that chooses that planet");
    assert.equal(button("Earth").getAttribute("aria-pressed"), "true");
    assert.equal(button("A made-up planet").getAttribute("aria-pressed"), "false");
    assert.ok(screen.getByText(/Earth as the model draws it/));
    click("A made-up planet");
    assert.equal(button("A made-up planet").getAttribute("aria-pressed"), "true");
    assert.equal(button("Earth").getAttribute("aria-pressed"), "false");
    assert.ok(screen.getByText(/It is not a real place/));
    assert.equal(screen.queryByText(/Earth as the model draws it/), null);
  });

  it("loads the chosen planet's numbers and map, says it is made up, and never asks for the other planet's afterwards", async () => {
    const { asked, numbers, maps } = planetApis();
    render(<WaterLesson api={numbers} mapApi={maps} />);
    click("A made-up planet");
    click("Start");
    await screen.findByRole("table");
    await screen.findByRole("group", { name: /^The model planet\./ });
    assert.ok(screen.getByText(/This is a made-up planet, not a real place/));
    assert.ok(screen.getByText(MADE_UP_AIR));
    assert.equal(screen.queryByText(EARTH_AIR), null);
    assert.ok(asked.numbers.includes("made_up") && asked.maps.includes("made_up"));
    // What was asked for Earth while it was still the choice is not shown, and nothing is asked for it again.
    const earlier = asked.numbers.filter((p) => p === "earth").length;
    next();
    assert.equal(asked.numbers.filter((p) => p === "earth").length, earlier);
  });

  it("says nothing about a made-up planet on Earth", async () => {
    const { numbers, maps } = planetApis();
    render(<WaterLesson api={numbers} mapApi={maps} />);
    click("Start");
    await screen.findByRole("table");
    assert.equal(screen.queryByText(/made-up planet/), null);
    assert.ok(screen.getByText(EARTH_AIR));
  });

  it("ignores what Earth was still answering once another planet is chosen", async () => {
    const gate = deferred<void>();
    const asked: (string | undefined)[] = [];
    const slowEarth: WaterApi = {
      run: async (stop, _signal, _fresh, planet) => {
        asked.push(planet);
        if (planet !== "made_up") await gate.promise;
        return fake(stop, undefined, planet);
      },
    };
    const slowMap: WaterMapApi = { map: async (_signal, _fresh, planet) => { if (planet !== "made_up") await gate.promise; return fakeMap(undefined, planet); } };
    render(<WaterLesson api={slowEarth} mapApi={slowMap} />);
    click("A made-up planet");
    click("Start");
    await screen.findByText(MADE_UP_AIR);
    gate.resolve();
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 50)); });
    assert.equal(screen.queryByText(EARTH_AIR), null, "Earth's late answer did not reach the made-up planet's table");
    assert.ok(screen.getByText(MADE_UP_AIR));
    assert.ok(screen.getByText(/This is a made-up planet/));
  });

  it("refuses an answer for a different planet than the one asked for", async () => {
    const wrong: WaterApi = { run: async (stop) => fake(stop, undefined, "earth") };
    render(<WaterLesson api={wrong} mapApi={mapApi} />);
    click("A made-up planet");
    await screen.findByRole("alert");
    click("Start");
    assert.equal(screen.queryByRole("table"), null, "numbers from the wrong planet are not shown");
  });

  it("does not show a map of the other planet", async () => {
    const wrongMap: WaterMapApi = { map: async () => fakeMap(undefined, "made_up") };
    render(<WaterLesson api={api} mapApi={wrongMap} />);
    click("Start");
    await screen.findByRole("table");
    await screen.findByText(/The map did not load/);
    assert.equal(screen.queryByRole("group", { name: /^The model planet\./ }), null);
  });

  it("keeps the keyboard on the button that was pressed when the choice restarts the screen", () => {
    render(<WaterLesson api={api} mapApi={mapApi} />);
    const choice = button("A made-up planet");
    choice.focus();
    fireEvent.click(choice);
    assert.equal((document.activeElement as HTMLElement).textContent, "A made-up planet", "focus is not lost to the page");
    assert.equal((document.activeElement as HTMLElement).getAttribute("aria-pressed"), "true");
  });

  it("takes the made-up planet through every step, reading each row's own status: its ice has no time, so it has no choice to make", async () => {
    const { numbers, maps } = planetApis();
    render(<WaterLesson api={numbers} mapApi={maps} />);
    click("A made-up planet");
    click("Start");
    await screen.findByRole("table");
    doSee();
    doRead();
    assert.ok(heading("Estimate how long water stays"));
    // The made-up planet's ice is still draining, so it has no choice of range; the lakes do.
    assert.equal(screen.queryByLabelText(/Your estimate for Glaciers/), null);
    enter(/Your estimate for Atmosphere/, "days");
    enter(/Your estimate for Liquid ocean/, "millennia");
    enter(/Your estimate for Lakes/, "decades");
    next();
    await doChange();
    assert.ok(heading("What you found"));
    const compared = screen.getAllByText(/at today's sunlight, .* at \+4%\./).map((node) => node.textContent ?? "");
    assert.equal(compared.length, 3, "the air, the ocean and the rivers have a time at both settings");
    next();
    assert.ok(heading("Explore"));
  });

  it("comes back to the choice, with Earth chosen, after the lesson ends", async () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    const { numbers, maps } = planetApis();
    render(<WaterLesson api={numbers} mapApi={maps} />);
    click("A made-up planet");
    click("Start");
    await act(async () => { await new Promise((resolve) => setImmediate(resolve)); });
    assert.ok(screen.getByRole("table"));
    act(() => mock.timers.tick(LESSON_IDLE_MS));
    assert.ok(heading("Still there?"));
    click("Start again");
    assert.ok(heading("Where does water stay the longest?"));
    assert.equal(button("Earth").getAttribute("aria-pressed"), "true");
    assert.equal(button("A made-up planet").getAttribute("aria-pressed"), "false");
  });
});

describe("step 6, going back and finishing", () => {
  it("keeps the guided comparison as it was while the student explores", async () => {
    await reach(6);
    assert.ok(heading("Explore"));
    assert.ok(screen.getByRole("columnheader", { name: "Compared with today's sunlight" }));
    fireEvent.change(slider(), { target: { value: "-4" } });
    await waitFor(() => assert.ok(screen.getAllByText("Longer").length > 0), { timeout: 2000 });
    click("Back");
    const found = screen.getByText(/Liquid ocean: 2,710 years at today's sunlight/).textContent;
    assert.match(found ?? "", /2,280 years at \+4%/);
    next();
    fireEvent.change(slider(), { target: { value: "2" } });
    click("Back");
    assert.equal(screen.getByText(/Liquid ocean: 2,710 years at today's sunlight/).textContent, found);
  });

  it("keeps what was done when going Back and forward", async () => {
    await reach(4);
    click("Back");
    assert.equal((screen.getByLabelText(/Your estimate for Atmosphere/) as HTMLSelectElement).value, "days");
    assert.equal((screen.getByLabelText(/Your estimate for Liquid ocean/) as HTMLSelectElement).value, "millennia");
    click("Back");
    click("Back");
    assert.equal(button("Atmosphere").getAttribute("aria-pressed"), "true");
    assert.equal(button("Next").disabled, false);
    next();
    assert.equal(button("Next").disabled, false, "the opened breakdown still counts");
  });

  it("keeps the chosen row marked from step to step", async () => {
    await start();
    click("Atmosphere");
    assert.equal(document.querySelectorAll("tr[data-selected]").length, 1);
    next();
    fireEvent.click(screen.getAllByRole("button", { name: "Where does it go?" })[1]);
    next();
    assert.equal(document.querySelectorAll("tr[data-selected]").length, 1);
  });

  it("shows today's numbers in the early steps even after the sunlight was changed", async () => {
    await reach(5);
    click("Back");
    click("Back");
    assert.ok(heading("Estimate how long water stays"));
    assert.equal(screen.queryAllByText(/at today's sunlight/).length, 0);
  });

  it("ends with Done, and a restart comes back to the opening screen, where the planet is chosen again", async () => {
    await reach(6);
    click("Done");
    assert.ok(heading("All done"));
    click("Start again");
    assert.ok(heading("Where does water stay the longest?"));
    assert.equal(button("Earth").getAttribute("aria-pressed"), "true");
    click("Start");
    await screen.findByRole("table");
    assert.ok(heading("See the reservoirs"));
    assert.equal(button("Next").disabled, true);
  });

  it("ends the lesson after ten minutes without the student touching the page", async () => {
    // The clock is mocked before the page exists, so the lesson's own ten-minute timer is the mocked one and nothing real
    // is left running after the test.
    mock.timers.enable({ apis: ["setTimeout"] });
    render(<WaterLesson api={api} mapApi={mapApi} />);
    click("Start");
    // The testing library's own waits use setTimeout, so let the answers arrive on the real event loop instead.
    await act(async () => { await new Promise((resolve) => setImmediate(resolve)); });
    assert.ok(screen.getByRole("table"));
    act(() => mock.timers.tick(LESSON_IDLE_MS - 1000));
    assert.ok(heading("See the reservoirs"));
    act(() => mock.timers.tick(1000));
    assert.ok(heading("Still there?"));
  });
});

describe("reading and keyboard use", () => {
  it("uses real buttons and inputs, labelled tables and written-out statuses", async () => {
    await reach(3);
    assert.equal(screen.getByRole("table").querySelectorAll("th[scope='col']").length, 4);
    assert.equal(screen.getByRole("table").querySelectorAll("th[scope='row']").length, 5);
    assert.equal(screen.getByLabelText(/Your estimate for Atmosphere/).tagName, "SELECT");
    assert.ok(screen.getAllByRole("button", { name: "Where does it go?" }).every((b) => b.tagName === "BUTTON" && b.hasAttribute("aria-expanded")));
  });
});
