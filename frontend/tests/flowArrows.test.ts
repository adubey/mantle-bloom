import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { rotationForCenter } from "../src/rotation";
import { findAnchors, flowArrows, type Anchors } from "../src/lessons/water/flowArrows";
import { classGrid } from "../src/lessons/water/mapModel";
import { RESERVOIR_IDS, WATER_PLANETS } from "../src/lessons/water/waterModel";
import { fake, fakeMap } from "./waterFixtures";

// A picture 400 across: the planet's middle at (200, 200), its radius 180.
const ANCHORS: Anchors = {
  ocean: [120, 220], land: [260, 200], ice: [200, 60], lakes: [250, 150], rivers: [230, 260], centre: [200, 200], radius: 180,
};

describe("the arrows for a reservoir's open breakdown", () => {
  it("draws one arrow from the rivers to each place their water goes, the bigger path first and its share on it", () => {
    const arrows = flowArrows("rivers", { evaporation: 10, land_settlement: 30, ocean_export: 60 }, ANCHORS);
    assert.deepEqual(arrows.map((a) => a.key), ["ocean_export", "land_settlement", "evaporation"]);
    assert.deepEqual(arrows.map((a) => Math.round(a.share * 100)), [60, 30, 10]);
    const to = (key: string) => arrows.find((a) => a.key === key)!.to;
    assert.deepEqual(to("ocean_export"), ANCHORS.ocean);
    assert.deepEqual(to("land_settlement"), ANCHORS.land);
    assert.ok(to("evaporation")[1] < ANCHORS.rivers![1], "evaporation rises, up the picture");
  });

  it("fans arrows that leave one place sideways, so none lies on another", () => {
    const arrows = flowArrows("rivers", { evaporation: 10, land_settlement: 30, ocean_export: 60 }, ANCHORS);
    const starts = arrows.map((a) => a.from[0]);
    assert.equal(new Set(starts).size, 3);
    assert.deepEqual(arrows.map((a) => a.from[1]), [260, 260, 260], "only sideways");
  });

  it("sends the lakes' spill to the rivers and what feeds a glacier to the ice, and the ocean's evaporation up", () => {
    const lakes = flowArrows("lakes", { evaporation: 5, overflow: 10, to_glacier: 1, sublimation: 2 }, ANCHORS);
    const where = Object.fromEntries(lakes.map((a) => [a.key, a.to]));
    assert.deepEqual(where.overflow, ANCHORS.rivers);
    assert.deepEqual(where.to_glacier, ANCHORS.ice);
    assert.ok(where.evaporation[1] < ANCHORS.lakes![1] && where.sublimation[1] < ANCHORS.lakes![1]);
    const ocean = flowArrows("ocean", { evaporation: 100 }, ANCHORS);
    assert.equal(ocean.length, 1);
    assert.equal(ocean[0].share, 1);
    assert.ok(ocean[0].to[1] < ocean[0].from[1]);
  });

  it("sends the ice's melt to the rivers and its calving to the ocean", () => {
    const where = Object.fromEntries(flowArrows("ice", { surface_melt: 90, basal_melt: 4, calving: 6, overflow: 0 }, ANCHORS).map((a) => [a.key, a.to]));
    assert.deepEqual(where.surface_melt, ANCHORS.rivers);
    assert.deepEqual(where.basal_melt, ANCHORS.rivers);
    assert.deepEqual(where.calving, ANCHORS.ocean);
    assert.equal("overflow" in where, false, "a path with no water has no arrow");
  });

  it("lets the air's rain and snow fall from the top of the planet onto it", () => {
    const [rain] = flowArrows("atmosphere", { effective_precipitation: 5e14 }, ANCHORS);
    assert.ok(rain.from[1] < rain.to[1], "it falls");
    assert.ok(rain.from[1] < ANCHORS.centre[1] - 0.5 * ANCHORS.radius, "from near the top");
  });

  it("draws nothing for a path it has no place for, a place that is not in view, or a row with no water", () => {
    assert.deepEqual(flowArrows("rivers", { mystery: 5 }, ANCHORS), []);
    assert.deepEqual(flowArrows("rivers", { ocean_export: 5 }, { ...ANCHORS, rivers: null }), [], "no river in view to start from");
    assert.deepEqual(flowArrows("rivers", { ocean_export: 5 }, { ...ANCHORS, ocean: null }), [], "no ocean in view to end in");
    assert.deepEqual(flowArrows("rivers", {}, ANCHORS), []);
    assert.deepEqual(flowArrows("rivers", { ocean_export: 0 }, ANCHORS), []);
    assert.deepEqual(flowArrows("rivers", { ocean_export: 5 }, { ...ANCHORS, ocean: [231, 261] }), [], "too short to see");
  });

  it("keeps the share of the paths that are drawn out of everything that leaves, drawn or not", () => {
    const [arrow] = flowArrows("rivers", { ocean_export: 50, mystery: 50 }, ANCHORS);
    assert.equal(arrow.share, 0.5);
  });

  it("has a destination or a reason for every path the model gives each reservoir at every prepared setting", () => {
    // A key the page has no place for would silently lose its arrow, so every key in the committed runs must be known.
    for (const planet of WATER_PLANETS) {
      for (const stop of [-4, -2, 0, 2, 4]) {
        const run = fake(stop, undefined, planet);
        for (const id of RESERVOIR_IDS) {
          const sample = flowArrows(id, Object.fromEntries(Object.keys(run.rows[id].components).map((k) => [k, 1])), ANCHORS);
          const expected = Object.keys(run.rows[id].components).length;
          assert.equal(sample.length, expected, `${planet}, ${id} at ${stop}%: every path has an arrow when every place is in view`);
        }
      }
    }
  });
});

describe("finding where each kind of place is in the picture", () => {
  const SIZE = 120;
  const map = fakeMap();
  const view = (lat: number, lon: number) => rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180);

  it("finds the middle of the ocean, land and ice in view, on the planet and on the kind it names", () => {
    const rotation = view(20, -150); // the Pacific
    const cells = classGrid(map, SIZE, "globe", rotation);
    const anchors = findAnchors(map, cells, SIZE, rotation);
    assert.ok(anchors.ocean, "the Pacific has ocean");
    const at = (p: [number, number]) => cells[p[1] * SIZE + p[0]];
    assert.equal(at(anchors.ocean!), 0, "the ocean's anchor is on ocean");
    assert.equal(anchors.radius > 0 && anchors.radius < SIZE, true);
    assert.deepEqual(anchors.centre, [SIZE / 2, SIZE / 2]);
    if (anchors.land) assert.equal(at(anchors.land), 1, "the land's anchor is on land");
  });

  it("finds the ice at the pole, on ice, and a river and a lake from somewhere on the planet", () => {
    const north = view(85, 0);
    const iceCells = classGrid(map, SIZE, "globe", north);
    const polar = findAnchors(map, iceCells, SIZE, north);
    assert.ok(polar.ice, "the pole has ice");
    assert.equal(iceCells[polar.ice![1] * SIZE + polar.ice![0]], 2, "the ice anchor is on ice");
    // Somewhere on the planet a river and a lake are in view.
    const seen = [view(40, -100), view(50, 20), view(-20, 120), view(0, -60)].map((r) => findAnchors(map, classGrid(map, SIZE, "globe", r), SIZE, r));
    assert.ok(seen.some((a) => a.rivers), "a river is in view from somewhere");
    assert.ok(seen.some((a) => a.lakes), "a lake is in view from somewhere");
  });
});
