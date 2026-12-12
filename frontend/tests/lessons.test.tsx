import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, describe, it, mock } from "node:test";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { useState } from "react";
import { LessonSlider } from "../src/lessons/Control";
import { lessonSlug, LESSONS } from "../src/lessons/lessonCatalog";
import { formatSigned, nextIndex, previousIndex } from "../src/lessons/stepMath";
import { landGainPercent, landLossPercent, millionKm2 } from "../src/lessons/seaLevel/seaLevelModel";
import { LESSON_IDLE_MS, useIdleTimeout } from "../src/lessons/useIdleTimeout";
import { Intro } from "../src/lessons/seaLevel/Intro";
import SeaLevelLesson from "../src/lessons/seaLevel/SeaLevelLesson";
import { makeLessonApi, useSeaLevel, type SeaLevelApi, type SeaLevelView } from "../src/lessons/seaLevel/useSeaLevel";
import { Wizard, type WizardStep } from "../src/lessons/Wizard";

afterEach(cleanup);

describe("lesson helpers", () => {
  it("clamps step movement", () => {
    assert.equal(nextIndex(2, 3), 2);
    assert.equal(nextIndex(0, 3), 1);
    assert.equal(previousIndex(0), 0);
    assert.equal(previousIndex(2), 1);
  });

  it("writes the sign of a sea level", () => {
    assert.equal(formatSigned(100), "+100");
    assert.equal(formatSigned(0), "0");
    assert.equal(formatSigned(-120), "-120");
  });

  it("reads the lesson from the path", () => {
    assert.equal(lessonSlug("/lessons"), null);
    assert.equal(lessonSlug("/lessons/"), null);
    assert.equal(lessonSlug("/lessons/sea-level"), "sea-level");
    assert.equal(lessonSlug("/lessons/sea-level/"), "sea-level");
    // A deeper path and a malformed escape reach the "no such lesson" page; neither throws.
    assert.equal(lessonSlug("/lessons/foo/bar"), "foo/bar");
    assert.equal(lessonSlug("/lessons/%E0%A4%A"), "%E0%A4%A");
    assert.ok(LESSONS.some((l) => l.slug === "sea-level"));
  });

  it("gives land lost as a share of today's land", () => {
    assert.equal(Math.round(landLossPercent(140.9e6, 118.9e6)), 16);
    assert.ok(landLossPercent(140.9e6, 163.4e6) < 0);
    assert.equal(landLossPercent(0, 5), 0);
    // Measured against today's land, not the larger lowered-sea total.
    assert.equal(Math.round(landGainPercent(140.9e6, 163.4e6)), 16);
    assert.equal(millionKm2(140.91e6), "140.9");
  });
});

describe("Wizard", () => {
  function Harness({ canContinue }: { canContinue: boolean }) {
    const [index, setIndex] = useState(0);
    const steps: WizardStep[] = [
      { title: "First", prompt: "Do the first thing.", canContinue },
      { title: "Second", prompt: "Do the second thing." },
    ];
    return <Wizard title="Test lesson" steps={steps} index={index} onIndex={setIndex} stage={<p>the stage</p>} />;
  }

  it("shows one step at a time and moves with Next and Back", () => {
    render(<Harness canContinue />);
    assert.ok(screen.getByText("Do the first thing."));
    assert.equal(screen.queryByText("Do the second thing."), null);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    assert.ok(screen.getByText("Do the second thing."));
    assert.equal(screen.queryByRole("button", { name: "Next" }), null);
    fireEvent.click(screen.getByRole("button", { name: "Back" }));
    assert.ok(screen.getByText("Do the first thing."));
  });

  it("holds Next until the step's task is done", () => {
    render(<Harness canContinue={false} />);
    assert.equal((screen.getByRole("button", { name: "Next" }) as HTMLButtonElement).disabled, true);
  });
});

describe("LessonSlider", () => {
  it("names the control, explains it and reports changes", () => {
    const seen: number[] = [];
    render(
      <LessonSlider label="Sea level" icon="wave" unit="m" tip="How high the ocean sits." value={100}
        min={-150} max={250} step={10} onChange={(v) => seen.push(v)} />,
    );
    assert.ok(screen.getByText("Sea level"));
    assert.ok(screen.getByRole("tooltip").textContent?.includes("How high the ocean sits."));
    assert.ok(screen.getByText("+100 m"));
    fireEvent.change(screen.getByRole("slider"), { target: { value: "30" } });
    assert.deepEqual(seen, [30]);
  });

  it("keeps the tooltip button out of the slider's label", () => {
    render(<LessonSlider label="Sea level" unit="m" tip="Help." value={0} min={-10} max={10} step={1} onChange={() => {}} />);
    const label = screen.getByText("Sea level");
    assert.equal(label.tagName, "LABEL");
    assert.equal(label.querySelector("button"), null);
    assert.equal(screen.getByRole("slider").getAttribute("id"), label.getAttribute("for"));
  });
});

describe("Wizard bounds", () => {
  it("clamps an index past the last step instead of throwing", () => {
    const steps: WizardStep[] = [{ title: "Only", prompt: "The only step." }];
    render(<Wizard title="T" steps={steps} index={5} onIndex={() => {}} stage={null} />);
    assert.ok(screen.getByText("The only step."));
  });
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe("useSeaLevel", () => {
  const answer = (levelM: number) => ({ levelM, imageUrl: `map-${levelM}`, landKm2: 1000 - levelM });

  it("serializes requests and only asks for the latest level", async () => {
    const calls: number[] = [];
    const gate = deferred<{ levelM: number; imageUrl: string; landKm2: number }>();
    const api: SeaLevelApi = {
      apply: (level) => {
        calls.push(level);
        return calls.length === 1 ? gate.promise : Promise.resolve(answer(level));
      },
    };
    const { result } = renderHook(() => useSeaLevel(api));
    act(() => { result.current.setLevel(10); result.current.setLevel(20); result.current.setLevel(30); });
    assert.deepEqual(calls, [0]);
    await act(async () => { gate.resolve(answer(0)); });
    await waitFor(() => assert.equal(result.current.shown?.levelM, 30));
    assert.deepEqual(calls, [0, 30]);
    assert.equal(result.current.landByLevel[30], 970);
  });

  it("reports a failure and recovers when asked again", async () => {
    let failNext = true;
    const api: SeaLevelApi = {
      apply: async (level) => {
        if (failNext) {
          failNext = false;
          throw new Error("engine down");
        }
        return answer(level);
      },
    };
    const { result } = renderHook(() => useSeaLevel(api));
    await waitFor(() => assert.match(result.current.error ?? "", /engine down/));
    assert.equal(result.current.landByLevel[0], undefined);
    act(() => result.current.retry());
    await waitFor(() => assert.equal(result.current.landByLevel[0], 1000));
    assert.equal(result.current.error, null);
  });

  it("fetches today's land quietly when the first request failed", async () => {
    let failFirst = true;
    const calls: number[] = [];
    const api: SeaLevelApi = {
      apply: async (level) => {
        calls.push(level);
        if (failFirst) {
          failFirst = false;
          throw new Error("down");
        }
        return answer(level);
      },
    };
    const { result } = renderHook(() => useSeaLevel(api));
    await waitFor(() => assert.match(result.current.error ?? "", /down/));
    act(() => result.current.setLevel(100));
    await waitFor(() => assert.equal(result.current.landByLevel[0], 1000));
    assert.equal(result.current.shown?.levelM, 100);
    assert.equal(result.current.landByLevel[100], 900);
  });

  it("does not drop a slider move that arrives during the quiet baseline fetch", async () => {
    let failFirst = true;
    const gate = deferred<{ levelM: number; imageUrl: string; landKm2: number }>();
    let baselineAsked = false;
    const api: SeaLevelApi = {
      apply: (level) => {
        if (failFirst) {
          failFirst = false;
          return Promise.reject(new Error("down"));
        }
        if (level === 0 && !baselineAsked) {
          baselineAsked = true;
          return gate.promise;
        }
        return Promise.resolve(answer(level));
      },
    };
    const { result } = renderHook(() => useSeaLevel(api));
    await waitFor(() => assert.match(result.current.error ?? "", /down/));
    act(() => result.current.setLevel(100));
    await waitFor(() => assert.equal(baselineAsked, true));
    assert.equal(result.current.shown?.levelM, 100);
    act(() => result.current.setLevel(40));
    await act(async () => { gate.resolve(answer(0)); });
    await waitFor(() => assert.equal(result.current.shown?.levelM, 40));
  });

  it("keys the map and land by the level the server drew", async () => {
    const api: SeaLevelApi = { apply: async (level) => answer(Math.min(level, 250)) };
    const { result } = renderHook(() => useSeaLevel(api));
    await waitFor(() => assert.equal(result.current.shown?.levelM, 0));
    act(() => result.current.setLevel(999));
    await waitFor(() => assert.equal(result.current.shown?.levelM, 250));
    assert.equal(result.current.landByLevel[999], undefined);
  });
});

describe("Wizard finish button", () => {
  const steps: WizardStep[] = [{ title: "One", prompt: "First." }, { title: "Two", prompt: "Last." }];

  it("offers Done only on the last step", () => {
    let done = 0;
    function Harness() {
      const [index, setIndex] = useState(0);
      return <Wizard title="T" steps={steps} index={index} onIndex={setIndex} stage={null} finish={{ label: "Done", onClick: () => { done++; } }} />;
    }
    render(<Harness />);
    assert.equal(screen.queryByRole("button", { name: "Done" }), null);
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    assert.equal(done, 1);
  });
});

describe("useIdleTimeout", () => {
  afterEach(() => mock.timers.reset());

  it("fires once after the idle time and restarts on activity", () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    let idle = 0;
    renderHook(() => useIdleTimeout(LESSON_IDLE_MS, () => { idle++; }));
    mock.timers.tick(LESSON_IDLE_MS - 1000);
    window.dispatchEvent(new window.Event("pointerdown"));
    mock.timers.tick(LESSON_IDLE_MS - 1000);
    assert.equal(idle, 0, "activity restarted the clock");
    mock.timers.tick(1000);
    assert.equal(idle, 1);
    mock.timers.tick(LESSON_IDLE_MS * 2);
    assert.equal(idle, 1, "does not repeat");
  });

  it("does nothing while disabled and stops on unmount", () => {
    mock.timers.enable({ apis: ["setTimeout"] });
    let idle = 0;
    renderHook(() => useIdleTimeout(1000, () => { idle++; }, false));
    const { unmount } = renderHook(() => useIdleTimeout(1000, () => { idle++; }));
    unmount();
    mock.timers.tick(5000);
    assert.equal(idle, 0);
  });

  it("is ten minutes", () => {
    assert.equal(LESSON_IDLE_MS, 600000);
  });
});

describe("sea-level lesson intro", () => {
  const view = (over: Partial<SeaLevelView>): SeaLevelView => ({
    levelM: 0, setLevel: () => {}, retry: () => {}, shown: null, landByLevel: {}, busy: false, error: null, ...over,
  });

  it("says what the lesson is and never holds Start back", () => {
    let started = 0;
    render(<Intro sea={view({ busy: true })} onStart={() => { started++; }} />);
    assert.ok(screen.getByText(/A coastline looks permanent/));
    assert.ok(screen.getByText(/how a change in sea level changes what the Earth looks like/));
    assert.equal(screen.queryByText(/ready/i), null);
    const start = screen.getByRole("button", { name: "Start" }) as HTMLButtonElement;
    assert.equal(start.disabled, false);
    fireEvent.click(start);
    assert.equal(started, 1);
  });

  it("points to the three open textbooks, each link opening in a new tab", () => {
    render(<Intro sea={view({})} onStart={() => {}} />);
    const hrefs = screen.getAllByRole("link").map((a) => a.getAttribute("href"));
    for (const part of ["opentextbc.ca/physicalgeology2ed", "geo.libretexts.org", "pressbooks.lib.vt.edu/introearthscience2e"]) {
      assert.ok(hrefs.some((h) => h?.includes(part)), part);
    }
    for (const link of screen.getAllByRole("link").filter((a) => a.getAttribute("href")?.startsWith("https://"))) {
      assert.equal(link.getAttribute("target"), "_blank");
      assert.match(link.getAttribute("rel") ?? "", /noopener/);
    }
  });

  it("offers a retry when the map did not load", () => {
    let retried = 0;
    render(<Intro sea={view({ error: "down", retry: () => { retried++; } })} onStart={() => {}} />);
    assert.ok(screen.getByText(/The map did not load/));
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    assert.equal(retried, 1);
  });
});

describe("sea-level lesson run", () => {
  afterEach(() => mock.restoreAll());

  it("requests Earth from the intro, so the first step opens on a drawn map", async () => {
    const urls: string[] = [];
    mock.method(globalThis, "fetch", async (url: string) => {
      urls.push(String(url));
      // Not in a class: the classroom route refuses, so the page asks the public one.
      if (String(url).includes("/classroom/")) return new Response("{}", { status: 401 });
      return new Response(JSON.stringify({ sea_level_m: 0, image_base64: "AAAA", land_area_km2: 1.5e8 }), { status: 200 });
    });
    render(<SeaLevelLesson />);
    assert.ok(screen.getByRole("heading", { name: "How does sea level move the shoreline?" }));
    assert.equal(screen.queryByText("Earth today"), null);
    await waitFor(() => assert.equal(urls.length, 2));
    assert.match(urls[0], /\/classroom\/lessons\/sea-level\?level=0$/);
    assert.match(urls[1], /\/public\/lessons\/sea-level\?level=0$/);
    // Let the answer land, as it would while the student reads.
    await act(async () => { await Promise.resolve(); });
    fireEvent.click(screen.getByRole("button", { name: "Start" }));
    assert.ok(screen.getByText("Earth today"));
    assert.ok(screen.getByRole("img", { name: /Map of Earth/ }));
    assert.equal(screen.queryByText("Loading Earth…"), null);
    assert.equal(urls.length, 2);
  });
});

describe("lesson API in a class", () => {
  afterEach(() => mock.restoreAll());
  const answer = () => new Response(JSON.stringify({ sea_level_m: 10, image_base64: "AAAA", land_area_km2: 1 }), { status: 200 });

  it("stays on the classroom route while the class session holds", async () => {
    const urls: string[] = [];
    mock.method(globalThis, "fetch", async (url: string) => { urls.push(String(url)); return answer(); });
    const api = makeLessonApi();
    await api.apply(10);
    await api.apply(20);
    assert.deepEqual(urls.map((u) => u.replace(/^.*\/(classroom|public)\//, "$1/")), ["classroom/lessons/sea-level?level=10", "classroom/lessons/sea-level?level=20"]);
  });

  it("falls back to the public lesson once, when the class session ends", async () => {
    const urls: string[] = [];
    let ended = false;
    mock.method(globalThis, "fetch", async (url: string) => {
      urls.push(String(url));
      return String(url).includes("/classroom/") && ended ? new Response("{}", { status: 401 }) : answer();
    });
    const api = makeLessonApi();
    await api.apply(10);
    ended = true;
    await api.apply(20);
    await api.apply(30);
    assert.deepEqual(urls.map((u) => (u.includes("/classroom/") ? "c" : "p")), ["c", "c", "p", "p"]);
  });
});
