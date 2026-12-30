import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, it } from "node:test";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { localCut } from "../src/sectionInteraction";
import SectionExplorer from "../src/SectionExplorer";
import type { SectionProfile } from "../src/crossSectionApi";

const original = globalThis.fetch;
afterEach(() => { cleanup(); globalThis.fetch = original; });

function profile(overrides: Partial<SectionProfile> = {}): SectionProfile {
  return {
    revision: "example", radius_km: 6371, elapsed_years: 120e6, position: [10, 20], bearing: 30,
    category: "plume", counts: { slab: 0, boundary: 0, plume: 3, volcano: 0, fault: 0 },
    kind: "tail", id: 28, index: 0, context: null, context_id: null, lower: null, pair: null,
    dip: null, slip: 0, active: false, footprint_km: null,
    surface: Array(121).fill(3), base: Array(121).fill(80), crust: Array(121).fill(10),
    owners: Array(121).fill(21), slabs: [], terrain: "", world_map: "",
    plumes: [{ kind: "tail", id: 28, position: [10, 20] }], lines: [], local: [],
    settings: [{ kind: "tail", position: [10, 20] }], ...overrides,
  };
}

const view = (revision = 0) => <SectionExplorer worldId="a/b" worldRevision={revision}/>;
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
  click("Learn");
  screen.getByText(/Hotspot · sketch/);
  click("World map");
  screen.getByText("Hotspot setting");
  assert.equal(urls.length, 3);
  assert.equal(screen.queryByRole("button", { name: "Overview" }), null);
  assert.equal(screen.queryByRole("button", { name: "Lesson" }), null);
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
  click("Learn");
  screen.getByText(/Volcanic arc · sketch/);
  screen.getByText(/triangle marks a volcano/);
  assert.equal(screen.queryByText(/Follow the slab/), null);
  assert.equal(screen.queryByText(/Dashed gold/), null);
  click("Model");
  assert.equal(screen.queryByText(/Dashed gold/), null);
});

it("keeps the selected marker and vent history separate from nearby settings", async () => {
  globalThis.fetch = async () => Response.json(profile({
    kind: "volcano", category: "volcano", context: "divergent", active: true,
    provenance: { marker: ["continental_arc", "hotspot_tail"], vent: ["early_rift", "unknown"] },
    counts: { slab: 0, volcano: 1, plume: 0, fault: 0, boundary: 0 },
  }));
  render(view());
  await screen.findByText(/Within 150 km of a ridge.*Marker source: continental arc, hotspot tail.*Vent source: early rift ignition, unknown/);
});

it("puts a shallow-dip arc sketch above the slab and omits it when there is no wedge", async () => {
  const slab = profile({
    kind: "convergent", category: "slab", lower: 21, pair: [21, 29],
    slabs: [{ front: 28, source: 21, top: [[0, 5], [300, 161]], base: [[-35, 67], [265, 223]], window: [-45, 289], incoming_crust_km: 7, crust_fraction: .1 }],
  });
  globalThis.fetch = async () => Response.json(slab);
  const { container, rerender } = render(view());
  await screen.findByText(/plate 29 toward B/);
  screen.getByText(/Unclear side/);
  assert.ok(container.querySelector('clipPath rect[x="-45"][width="334"]'));
  assert.equal(container.querySelector("pattern"), null);
  for (const fill of ["#5b5969", "#d2af8b"]) {
    assert.equal(container.querySelectorAll('polygon[fill="' + fill + '"]').length, 2);
  }
  click("Learn");
  screen.getByText(/Dashed gold/);
  const transform = container.querySelector("ellipse")?.parentElement?.getAttribute("transform");
  assert.ok(transform);
  const [x, z] = transform.slice("translate(".length, -1).split(" ").map(Number);
  assert.ok(z - 7 > 80 && z + 7 < 5 + (x - 14) * .52);
  slab.base.fill(180);
  slab.elapsed_years = 125e6;
  rerender(view(1));
  await screen.findByText(/125 Myr/);
  assert.equal(container.querySelector("ellipse"), null);
  assert.equal(screen.queryByText(/Dashed gold/), null);
  assert.equal(screen.queryByText(/Gold shows/), null);
});

it("marks the old snapshot during Play and hides slide arrows at zero slip", async () => {
  const sliding = profile({ kind: "transform", category: "boundary", pair: [1, 2], slip: 0 });
  globalThis.fetch = async () => Response.json(sliding);
  const { container, rerender } = render(view());
  await screen.findByText("No sliding motion is resolved.");
  assert.equal(screen.queryByText(/Away/), null);
  assert.equal(container.querySelector('[transform="scale(1 0)"]'), null);
  let finish!: (response: Response) => void;
  globalThis.fetch = () => new Promise(resolve => { finish = resolve; });
  rerender(view(1));
  screen.getByText(/showing previous step/);
  screen.getByText(/120 Myr/);
  await act(async () => finish(Response.json({ ...sliding, elapsed_years: 121e6 })));
  screen.getByText(/121 Myr/);
  assert.equal(screen.queryByText(/showing previous step/), null);
});

it("labels the owners at the actual label positions and leaves unknown head radii out", async () => {
  const owners = Array(121).fill(45);
  owners.fill(7, 0, 25);
  owners.fill(9, 96);
  globalThis.fetch = async () => Response.json(profile({ kind: "head", owners }));
  render(view());
  const a = await screen.findByText("Plate 7");
  assert.equal(a.getAttribute("x"), "-200");
  assert.equal(screen.getByText("Plate 9").getAttribute("x"), "200");
  screen.getByText(/emplacement radius are unknown/);
  screen.getByText(/plume head position/);
});

it("points teeth toward the upper plate, dashes faults and splits traces at the map seam", async () => {
  globalThis.fetch = async () => Response.json(profile({
    category: "boundary", kind: "convergent", pair: [1, 2], lower: 1,
    local: [
      { kind: "convergent", id: 3, selected: true, points: [[0, 40], [0, 0], [0, -40]] },
      { kind: "fault", id: 8, selected: false, points: [[30, 60], [80, 0]] },
    ],
    lines: [{ kind: "convergent", points: [[178, 5], [179, 6], [-179, 7], [-178, 8]] }],
  }));
  const { container } = render(view());
  await screen.findByText(/Teeth on upper plate/);
  assert.ok(container.querySelector('path[transform="translate(0 0) rotate(0)"][d^="M0 -13L27 0"]'));
  assert.ok(container.querySelector('[stroke-dasharray] path[d="M30 60L80 0"]'));
  click("World map");
  assert.ok(container.querySelector('path[d="M178 -5L179 -6M-179 -7L-178 -8"]'));
});

for (const slip of [1, -1]) {
  it("aligns sliding arrows and section marks for slip " + slip, async () => {
    globalThis.fetch = async () => Response.json(profile({
      category: "boundary", kind: "transform", pair: [1, 2], slip,
      local: [{ kind: "transform", id: 7, selected: true, points: [[0, -20], [0, 50]] }],
    }));
    const { container } = render(view());
    await screen.findByText(/Away ·/);
    const away = -56 * slip;
    assert.ok(container.querySelector('[transform="translate(' + away + ' -22)"] path[d^="M-8 -8L8 8"]'));
    assert.ok(container.querySelector('[transform="translate(' + -away + ' -22)"] circle[r="3"]'));
    assert.ok(container.querySelector('[transform="scale(1 ' + slip + ')"] path[d^="M-80 -180"]'));
  });
}

it("keeps keyboard focus and prevents repeat jumps while a selection loads", async () => {
  globalThis.fetch = async () => Response.json(profile());
  render(view());
  await screen.findByText("1 of 3");
  let finish!: (response: Response) => void;
  let requests = 0;
  globalThis.fetch = () => new Promise(resolve => { requests++; finish = resolve; });
  const next = button("Next ▶");
  next.focus();
  fireEvent.click(next);
  screen.getByText(/showing previous site/);
  assert.equal(next.disabled, false);
  assert.equal(next.getAttribute("aria-disabled"), "true");
  fireEvent.click(next);
  assert.equal(requests, 1);
  await act(async () => finish(Response.json(profile({ index: 1 }))));
  screen.getByText("2 of 3");
  assert.ok(document.activeElement === next);
});

it("transports the section across a seam and a pole using the world's radius", () => {
  const radius_km = 1800 / Math.PI; // 10 km per degree
  const data = profile({ radius_km, position: [179, 0], bearing: 90 });
  const moved = localCut(data, 20, 30);
  assert.ok(Math.abs(moved.lon + 179) < 1e-8);
  assert.ok(Math.abs(moved.lat + 3) < 1e-8);
  assert.equal(moved.bearing, 90);
  const polar = localCut(profile({ radius_km, position: [0, 89], bearing: 0 }), 20, 0);
  assert.ok(Math.abs(polar.lat - 89) < 1e-8);
  assert.equal(polar.bearing, 180);
});

// Stand in for SVG layout in happy-dom. The simulated view has a 2x scale.
function drawing(name: RegExp) {
  const svg = screen.getByRole("group", { name });
  return Object.assign(svg, {
    setPointerCapture() {},
    getScreenCTM: () => ({ inverse: () => 0.5 }),
    createSVGPoint: () => ({ x: 0, y: 0, matrixTransform(scale: number) {
      return { x: this.x * scale, y: this.y * scale };
    } }),
  });
}

function recordCuts() {
  const requests: URLSearchParams[] = [];
  globalThis.fetch = async input => {
    const params = new URL(String(input), "https://example.test").searchParams;
    requests.push(params);
    const custom = params.has("lon");
    return Response.json(profile({
      kind: custom ? "custom" : "tail", bearing: 90, radius_km: 1800 / Math.PI,
      lines: [{ kind: "fault", points: [[0, 0], [2, 3]] }],
      position: [Number(params.get("lon")), Number(params.get("lat"))],
      counts: { slab: 0, volcano: 0, boundary: 0, fault: 0, plume: 1 },
    }));
  };
  return requests;
}

it("places cuts from either world map and the local map, then resumes a single-site tour", async () => {
  const requests = recordCuts();
  render(view());
  await screen.findByText("1 of 1");
  click("Learn");
  click("World map");
  fireEvent.click(drawing(/^World map/), { clientX: 40, clientY: -20 });
  await screen.findByText("Custom section");
  screen.getByText(/tan crust is 7.0 km/);
  assert.equal(screen.queryByText(/Hotspot · sketch/), null);
  assert.equal(requests[1].get("lon"), "20");
  assert.equal(requests[1].get("lat"), "10");
  assert.equal(requests[1].get("bearing"), "90");
  fireEvent.click(drawing(/^World map/), { clientX: 0, clientY: 0 });
  await screen.findByText(/0.00° N · 0.00° E/);
  fireEvent.click(drawing(/^Local map/), { clientX: -40, clientY: 60 });
  await screen.findByText(/3.00° S · 2.00° W/);
  assert.equal(button("◀ Previous").disabled, false);
  click("Next ▶");
  await screen.findByText("1 of 1");
  assert.equal(requests[4].toString(), "category=plume&index=0");
});

it("previews drags, cancels on interruption or a new snapshot, and samples only on release", async () => {
  const requests = recordCuts();
  const { rerender } = render(view());
  await screen.findByText("1 of 1");
  const svg = drawing(/^Section A to B/);
  const start = { button: 0, pointerId: 7, clientX: 40 };
  const end = { ...start, clientX: 140 };
  fireEvent.pointerDown(svg, start);
  fireEvent.pointerMove(svg, end);
  screen.getByText("Pan 50 km toward A");
  fireEvent.pointerCancel(svg, end);
  fireEvent.pointerUp(svg, end);
  assert.equal(requests.length, 1);
  fireEvent.pointerDown(svg, start);
  await act(async () => rerender(view(1)));
  fireEvent.pointerUp(svg, end);
  assert.equal(requests.length, 2);
  fireEvent.pointerDown(svg, start);
  fireEvent.pointerUp(svg, end);
  await screen.findByText(/5.00° W/);
  assert.equal(requests.length, 3);
  fireEvent.keyDown(svg, { key: "ArrowRight" });
  await screen.findByText(/0.00° E/);
  assert.equal(requests.length, 4);
});

it("keeps focus for repeated arrow moves on the expanded world map", async () => {
  const requests = recordCuts();
  render(view());
  await screen.findByText("1 of 1");
  click("Learn");
  click("World map");
  screen.getByText(/Click a different part of the world/);
  const svg = drawing(/^World map/);
  svg.focus();
  for (const longitude of [5, 10]) {
    fireEvent.keyDown(svg, { key: "ArrowRight" });
    await screen.findByText(new RegExp(longitude + "[.]00° E"));
    assert.ok(document.activeElement === svg);
    assert.equal(requests.at(-1)?.get("lon"), String(longitude));
  }
  click("Back to cut");
  screen.getByText("Custom section");
});

it("joins a slab to its own plate while keeping the outline below it and against the other plate", async () => {
  const data = profile({ kind: "custom" });
  // Plate 8 spans the trench sample. Its base slopes across the join.
  data.owners.fill(8, 59, 62);
  data.base[60] = 60;
  data.slabs = [{
    front: 92, source: 8, top: [[0, 3], [200, 203]], base: [[-30, 33], [170, 233]],
    window: [-300, 300], incoming_crust_km: 7, crust_fraction: .15,
  }];
  globalThis.fetch = async () => Response.json(data);
  const { container, rerender } = render(view());
  await screen.findByText("Custom section");
  const outline = () => {
    const stroke = container.querySelector('polygon[fill="none"][stroke="#000"]');
    assert.ok(stroke);
    const clip = container.querySelector('clipPath path[clip-rule="evenodd"]');
    assert.ok(clip);
    assert.equal(stroke.getAttribute("clip-path"), "url(#" + clip.parentElement?.id + ")");
    return clip.getAttribute("d");
  };
  const frame = "M-300 -25H300V300H-300Z";
  assert.equal(outline(), frame + "M-7.5,3 -5,3 0,3 0,60 -5,80 -7.5,80Z");
  // Looking along the cut from the other end reverses the incoming side.
  data.slabs[0].base = [[30, 33], [-170, 233]];
  data.slabs[0].top[1][0] = -200;
  await act(async () => rerender(view(1)));
  assert.equal(outline(), frame + "M0,3 5,3 7.5,3 7.5,80 5,80 0,60Z");
  data.owners.fill(43);
  await act(async () => rerender(view(2)));
  assert.equal(outline(), frame);
});
