import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, it } from "node:test";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import SectionExplorer from "../src/SectionExplorer";
import type { SectionProfile } from "../src/crossSectionApi";

const original = globalThis.fetch;
afterEach(() => { cleanup(); globalThis.fetch = original; });

function profile(overrides: Partial<SectionProfile> = {}): SectionProfile {
  return {
    revision: "example", elapsed_years: 120e6, position: [10, 20], bearing: 30,
    category: "plume", counts: { slab: 0, boundary: 0, plume: 3, volcano: 0, fault: 0 },
    kind: "tail", id: 28, index: 0, context: null, lower: null, pair: null,
    dip: null, slip: 0, active: false, footprint_km: null,
    surface: Array(121).fill(3), base: Array(121).fill(80), crust: Array(121).fill(10),
    owners: Array(121).fill(21), slabs: [], terrain: "", world_map: "",
    plumes: [{ kind: "tail", id: 28, position: [10, 20] }], lines: [], local: [],
    settings: [{ kind: "tail", position: [10, 20] }], ...overrides,
  };
}

const view = (revision = 0) => <SectionExplorer worldId="a/b" worldRevision={revision}>
  <span>Globe locator</span>
</SectionExplorer>;
const button = (name: string) => screen.getByRole("button", { name }) as HTMLButtonElement;
const click = (name: string) => fireEvent.click(button(name));

it("starts in Model, wraps in both directions and shares one response across map and lesson", async () => {
  const urls: URL[] = [];
  globalThis.fetch = async input => {
    const url = new URL(String(input), "https://example.test");
    urls.push(url);
    return Response.json(profile({ index: Number(url.searchParams.get("index")) }));
  };
  render(view());
  await screen.findByText("1 of 3");
  assert.equal(urls[0].pathname, "/worlds/a%2Fb/cross-section/profile");
  assert.equal(urls[0].searchParams.get("category"), "auto");
  assert.equal(button("Model").getAttribute("aria-pressed"), "true");
  assert.equal(screen.queryByText("Globe locator"), null);
  assert.equal(screen.queryByText(/sketch, not to scale/), null);
  click("◀ Previous");
  await screen.findByText("3 of 3");
  assert.equal(urls[1].search, "?category=plume&index=2");
  click("Next ▶");
  await screen.findByText("1 of 3");
  click("Lesson");
  screen.getByText(/Hotspot · sketch/);
  click("World map");
  screen.getByText("Hotspot setting");
  assert.equal(urls.length, 3);
  click("Overview");
  screen.getByText("Globe locator");
  assert.equal(screen.queryByRole("combobox"), null);
});

it("discards late responses from older revisions and handles an empty category", async () => {
  const pending: { finish: (r: Response) => void; signal?: AbortSignal | null }[] = [];
  globalThis.fetch = (_, init) => new Promise(resolve => pending.push({ finish: resolve, signal: init?.signal }));
  const { rerender } = render(view());
  rerender(view(1));
  fireEvent.change(screen.getByLabelText("Feature"), { target: { value: "fault" } });
  assert.ok(pending[0].signal?.aborted && pending[1].signal?.aborted);
  await act(async () => pending[2].finish(Response.json(profile({ kind: "free", category: "fault" }))));
  await act(async () => { for (const r of pending.slice(0, 2)) r.finish(Response.json(profile())); });
  screen.getByText(/No fault sites/);
  assert.ok(button("Next ▶").disabled && button("◀ Previous").disabled);
  assert.equal(screen.queryByText("Plume tail"), null);
});

it("identifies a recorded vent without asserting its origin and labels sketches separately", async () => {
  globalThis.fetch = async () => Response.json(profile({
    kind: "volcano", category: "volcano", context: "convergent", active: true,
    counts: { slab: 0, volcano: 1, plume: 0, fault: 0, boundary: 0 },
  }));
  render(view());
  await screen.findByText(/flag records no cause/);
  assert.ok(button("Next ▶").disabled);
  screen.getByText("▲ Volcano flag");
  click("Lesson");
  screen.getByText(/Volcanic arc · sketch/);
  screen.getByText(/Dashed gold/);
  click("Model");
  assert.equal(screen.queryByText(/Dashed gold/), null);
});
