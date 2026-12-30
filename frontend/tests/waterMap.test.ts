import assert from "node:assert/strict";
import { afterEach, describe, it } from "node:test";
import { rotationForCenter } from "../src/rotation";
import {
  COAST_RGB, ICE_RGB, bestViewCentre, KEYBOARD_LAKES, KEYBOARD_RIVERS, LAKE_RGB, LAND_RGB, OCEAN_RGB, classAt, defaultFeature, featureOrder, parseMapBody,
  DIM, CLASS_FIRST_LAKE, LIT_LAKE_RGB, classGrid, OUTSIDE, paintGlobe, pickFeature, reservoirOf, riverFlow, riverWeights, sameFeature, stepFeature, type Feature, type WaterMapData,
} from "../src/lessons/water/mapModel";
import { waterMapApi } from "../src/lessons/water/useWaterMap";
import { DATASETS, DATASET, mapBody } from "./waterFixtures";

// A planet of 8 x 4 cells of 45 degrees: ice on the top row, then ocean (west), land and two lakes (east) on the second, all
// ocean on the third, all land on the bottom. One river runs over the land and one over the first lake.
const LAKE_CELL = { kind: "lake", index: 0 } as const;
function tinyBody() {
  return {
    dataset: { fingerprint: "f" }, planet: "earth",
    map: {
      version: 1, cols: 8, row_count: 4,
      rows: [[2, 8], [0, 4, 1, 2, 3, 1, 4, 1], [0, 8], [1, 8]],
      lakes: [
        { lat: 22.5, lon: 112.5, area_km2: 100, volume_km3: 50, max_depth_m: 30 },
        { lat: 22.5, lon: 157.5, area_km2: 10, volume_km3: 5, max_depth_m: 8 },
      ],
      other_lakes_km3: 1, ice: { area_km2: 1e6, mean_thickness_m: 900, max_thickness_m: 3000, water_km3: 8e5 }, ocean: { area_km2: 3e8 },
      rivers: [
        { length_km: 400, mouth: "ocean", segments: [[300, 225, 330, 225]] },
        { length_km: 90, mouth: "lake", segments: [[1100, 225, 1130, 225]] },
      ],
      river_flow_m3_s: { "0": [10, 3], "4": [40, 3] },
    },
  };
}
function tiny(): WaterMapData {
  const parsed = parseMapBody(tinyBody());
  assert.ok(parsed);
  return parsed;
}

describe("reading the server's map", () => {
  it("reads the committed map: a full raster, the lakes, the rivers on the unit sphere and each stop's flows", () => {
    const map = parseMapBody(mapBody());
    assert.ok(map);
    assert.equal(map.classes.length, 720 * 360);
    assert.equal(map.lakes.length, DATASET.map.lakes.length);
    assert.equal(map.rivers.length, DATASET.map.rivers.length);
    for (const river of map.rivers) {
      for (const [a, b] of river.segments) for (const p of [a, b]) assert.ok(Math.abs(Math.hypot(...p) - 1) < 1e-9);
    }
    assert.deepEqual(Object.keys(map.flows).map(Number).sort((a, b) => a - b), DATASET.control.allowed);
    assert.equal(map.fingerprint, DATASET.fingerprints.content);
  });

  it("refuses a map that is missing or damaged anywhere it is read, rather than drawing part of one", () => {
    const edits: [string, (b: ReturnType<typeof tinyBody>) => void][] = [
      ["another version", (b) => { b.map.version = 2; }],
      ["a raster row that stops short", (b) => { b.map.rows[1] = [0, 4, 1, 2, 3, 1]; }],
      ["a raster row that runs past the edge", (b) => { b.map.rows[0] = [2, 9]; }],
      ["a lake class no lake has", (b) => { b.map.rows[0] = [9, 8]; }],
      ["a run of nothing", (b) => { b.map.rows[0] = [2, 0, 1, 8]; }],
      ["a missing raster row", (b) => { b.map.rows.pop(); }],
      ["a lake off the globe", (b) => { b.map.lakes[0].lat = 99; }],
      ["a lake without a volume", (b) => { (b.map.lakes[0] as Record<string, unknown>).volume_km3 = "50"; }],
      ["a river without segments", (b) => { b.map.rivers[0].segments = []; }],
      ["a river segment that is not four whole numbers", (b) => { (b.map.rivers[0].segments[0] as number[])[0] = 1.5; }],
      ["an unknown kind of mouth", (b) => { (b.map.rivers[0] as Record<string, unknown>).mouth = "sea"; }],
      ["flows of the wrong length", (b) => { b.map.river_flow_m3_s["0"] = [1]; }],
      ["a negative flow", (b) => { b.map.river_flow_m3_s["0"] = [-1, 3]; }],
      ["no flows", (b) => { (b.map as Record<string, unknown>).river_flow_m3_s = {}; }],
      ["no ice figures", (b) => { (b.map as Record<string, unknown>).ice = null; }],
      ["no fingerprint", (b) => { (b.dataset as Record<string, unknown>).fingerprint = 5; }],
    ];
    for (const [name, edit] of edits) {
      const body = tinyBody();
      edit(body);
      assert.equal(parseMapBody(body), null, name);
    }
    assert.equal(parseMapBody(null), null);
    assert.equal(parseMapBody({}), null);
    assert.ok(parseMapBody(tinyBody()), "the unedited map reads");
  });
});

describe("what is at a place on the planet", () => {
  it("reads the class of the cell under a point, wrapping longitude and holding the poles", () => {
    const map = tiny();
    assert.equal(classAt(map, 80, 0), 2);
    assert.equal(classAt(map, 22.5, -135), 0);
    assert.equal(classAt(map, 22.5, 20), 1);
    assert.equal(classAt(map, 22.5, 112.5), 3);
    assert.equal(classAt(map, 22.5, 157.5), 4);
    assert.equal(classAt(map, 22.5, 112.5 - 360), 3, "a longitude a turn away is the same place");
    assert.equal(classAt(map, 22.5, 112.5 + 720), 3);
    assert.equal(classAt(map, 90, 0), 2);
    assert.equal(classAt(map, -90, 0), 1);
    assert.equal(classAt(map, 22.5, 180), classAt(map, 22.5, -180), "the antimeridian is one line");
  });

  it("picks the ocean, a lake, the ice, and nothing on bare land", () => {
    const map = tiny();
    assert.deepEqual(pickFeature(map, 22.5, -135), { kind: "ocean" });
    assert.deepEqual(pickFeature(map, -20, 10), { kind: "ocean" });
    assert.deepEqual(pickFeature(map, 22.5, 157.5), { kind: "lake", index: 1 });
    assert.deepEqual(pickFeature(map, 70, 100), { kind: "ice" });
    assert.equal(pickFeature(map, 22.5, 20), null, "bare land is not a reservoir");
    assert.equal(pickFeature(map, -70, 100), null);
  });

  it("picks a river on or beside its course, and the river wins over the land or the lake it crosses", () => {
    const map = tiny();
    assert.deepEqual(pickFeature(map, 22.5, 31.5), { kind: "river", index: 0 });
    assert.deepEqual(pickFeature(map, 22.5 + 1.2, 31.5), { kind: "river", index: 0 }, "a click a little off the line still picks it");
    assert.equal(pickFeature(map, 22.5 + 3, 31.5), null, "well off the line it is bare land again");
    assert.deepEqual(pickFeature(map, 22.5, 111.5), { kind: "river", index: 1 }, "over the lake the river is the thing clicked");
    assert.deepEqual(pickFeature(map, 22.5, 125), LAKE_CELL, "beside it, the lake");
    assert.equal(pickFeature(map, 22.5 + 1.2, 31.5, 0), null, "a zero tolerance picks only the course itself");
  });

  it("finds the same features on the real planet: a lake's centre is not the ocean, and every river has a course to click", () => {
    const map = parseMapBody(mapBody());
    assert.ok(map);
    for (const lake of map.lakes.slice(0, 10)) assert.notEqual(classAt(map, lake.lat, lake.lon), 0);
    map.rivers.forEach((river, index) => {
      const [a, b] = river.segments[0];
      const mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2];
      const norm = Math.hypot(mid[0], mid[1], mid[2]);
      const lat = (Math.asin(mid[2] / norm) * 180) / Math.PI;
      const lon = (Math.atan2(mid[1], mid[0]) * 180) / Math.PI;
      const got = pickFeature(map, lat, lon);
      assert.equal(got?.kind, "river", `river ${index}`);
    });
  });
});

describe("where the planet first opens", () => {
  it("turns the tiny planet to the hemisphere that has its land, lakes and ice, not to the ocean", () => {
    const [, lon] = bestViewCentre(tiny());
    // The ocean is the western half of the middle rows; the land, lakes and ice cover the rest (and all the top and bottom rows).
    const share = (centreLon: number) => {
      let n = 0;
      let all = 0;
      for (let lat = -87; lat <= 87; lat += 6) {
        for (let l = -177; l <= 177; l += 6) {
          if (Math.cos(((l - centreLon) * Math.PI) / 180) * Math.cos((lat * Math.PI) / 180) <= 0) continue;
          all++;
          n += classAt(tiny(), lat, l) !== 0 ? 1 : 0;
        }
      }
      return n / all;
    };
    assert.ok(share(lon) > share(-135), "more dry land in view than looking at the western ocean");
  });

  it("has the most not-ocean in view of any lattice centre, for both prepared planets", () => {
    for (const data of Object.values(DATASETS)) {
      const map = parseMapBody(mapBody(undefined, data.planet));
      assert.ok(map);
      const [lat, lon] = bestViewCentre(map);
      const dry = (centreLat: number, centreLon: number) => {
        let n = 0;
        for (let la = -87; la <= 87; la += 6) {
          for (let lo = -177; lo <= 177; lo += 6) {
            const dot = Math.sin((la * Math.PI) / 180) * Math.sin((centreLat * Math.PI) / 180) +
              Math.cos((la * Math.PI) / 180) * Math.cos((centreLat * Math.PI) / 180) * Math.cos(((lo - centreLon) * Math.PI) / 180);
            if (dot > 0 && classAt(map, la, lo) !== 0) n += Math.cos((la * Math.PI) / 180);
          }
        }
        return n;
      };
      assert.ok(dry(lat, lon) > dry(-lat, lon + 180), `${data.planet}: the opening view has more land than the far side`);
      for (let la = -60; la <= 60; la += 30) {
        for (let lo = -180; lo < 180; lo += 30) {
          assert.ok(dry(lat, lon) >= dry(la, lo) - 1e-9, `${data.planet}: no lattice centre (${la}, ${lo}) shows more land than the chosen (${lat}, ${lon})`);
        }
      }
    }
  });
});

describe("which feature the table and the keyboard stand for", () => {
  it("maps each feature to its reservoir and each reservoir to a feature, the air to none", () => {
    const map = tiny();
    assert.deepEqual(["ocean", "ice"].map((kind) => reservoirOf({ kind } as Feature)), ["ocean", "ice"]);
    assert.equal(reservoirOf({ kind: "lake", index: 1 }), "lakes");
    assert.equal(reservoirOf({ kind: "river", index: 0 }), "rivers");
    assert.deepEqual(defaultFeature(map, "lakes"), { kind: "lake", index: 0 });
    assert.deepEqual(defaultFeature(map, "rivers"), { kind: "river", index: 0 });
    assert.deepEqual(defaultFeature(map, "ocean"), { kind: "ocean" });
    assert.equal(defaultFeature(map, "atmosphere"), null);
    assert.equal(defaultFeature(map, null), null);
    assert.equal(defaultFeature({ ...map, lakes: [] }, "lakes"), null, "a planet with no lakes has none to show");
  });

  it("offers no ice on a planet that has none: no default feature and no stop in the keyboard order", () => {
    const map = tiny();
    const iceless = { ...map, ice: { ...map.ice, areaKm2: 0 } };
    assert.equal(defaultFeature(iceless, "ice"), null);
    assert.ok(!featureOrder(iceless).some((f) => f.kind === "ice"));
    assert.deepEqual(stepFeature(iceless, { kind: "ocean" }, false), { kind: "lake", index: 0 });
  });

  it("steps the keyboard through the ocean, the ice, the biggest lakes and then the biggest rivers, and wraps", () => {
    const map = parseMapBody(mapBody());
    assert.ok(map);
    const order = featureOrder(map);
    assert.equal(order.length, 2 + KEYBOARD_LAKES + KEYBOARD_RIVERS);
    assert.deepEqual(order.slice(0, 3), [{ kind: "ocean" }, { kind: "ice" }, { kind: "lake", index: 0 }]);
    assert.deepEqual(order[order.length - 1], { kind: "river", index: KEYBOARD_RIVERS - 1 });
    assert.deepEqual(stepFeature(map, null, false), order[0]);
    assert.deepEqual(stepFeature(map, null, true), order[order.length - 1]);
    assert.deepEqual(stepFeature(map, order[order.length - 1], false), order[0], "past the last is the first");
    assert.deepEqual(stepFeature(map, order[0], true), order[order.length - 1], "before the first is the last");
    assert.deepEqual(stepFeature(map, { kind: "ice" }, false), { kind: "lake", index: 0 });
    assert.deepEqual(stepFeature(map, { kind: "lake", index: 100 }, false), order[0], "a lake the keyboard does not reach starts over");
    let seen: Feature | null = null;
    for (let i = 0; i < order.length; i++) seen = stepFeature(map, seen, false);
    assert.ok(sameFeature(seen, order[order.length - 1]), "a full turn visits every feature once");
  });

  it("compares features by kind and number", () => {
    assert.ok(sameFeature({ kind: "ocean" }, { kind: "ocean" }));
    assert.ok(sameFeature({ kind: "lake", index: 2 }, { kind: "lake", index: 2 }));
    assert.ok(!sameFeature({ kind: "lake", index: 2 }, { kind: "lake", index: 3 }));
    assert.ok(!sameFeature({ kind: "lake", index: 0 }, { kind: "river", index: 0 }));
    assert.ok(!sameFeature(null, { kind: "ice" }));
    assert.ok(sameFeature(null, null));
  });
});

describe("painting the planet", () => {
  const SIZE = 64;
  const centred = (lat: number, lon: number) => rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180);
  // A colour darkened the way the canvas rounds it (halves go to the even number), which is not Math.round.
  const dimmed = (rgb: readonly number[]) => Array.from(Uint8ClampedArray.from(rgb.map((v) => v * DIM)));
  const pixel = (pixels: Uint8ClampedArray, x: number, y: number) => Array.from(pixels.slice((y * SIZE + x) * 4, (y * SIZE + x) * 4 + 4));
  const paint = (lat: number, lon: number, selected: Feature | null = null) =>
    paintGlobe(tiny(), { size: SIZE, projection: "globe", rotation: centred(lat, lon), selected });

  it("shows under the middle of the picture the class of the place the planet is turned to", () => {
    const middle = SIZE / 2;
    assert.deepEqual(pixel(paint(22.5, -135), middle, middle), [...OCEAN_RGB, 255]);
    assert.deepEqual(pixel(paint(80, 0), middle, middle), [...ICE_RGB, 255]);
    assert.deepEqual(pixel(paint(-80, 0), middle, middle), [...LAND_RGB, 255]);
    assert.deepEqual(pixel(paint(22.5, 112.5), middle, middle), [...LAKE_RGB, 255]);
  });

  it("does not call the picture's bottom edge a coast: there is nothing below it to be land", () => {
    // At 4 pixels the bottom row's middle pixels are on the globe, in open ocean with ocean above them.
    const pixels = paintGlobe(tiny(), { size: 4, projection: "globe", rotation: centred(22.5, -135), selected: null });
    const at = (x: number, y: number) => Array.from(pixels.slice((y * 4 + x) * 4, (y * 4 + x) * 4 + 4));
    assert.deepEqual(at(1, 3), [...OCEAN_RGB, 255]);
    assert.deepEqual(at(2, 3), [...OCEAN_RGB, 255]);
  });

  it("leaves what is off the globe transparent and draws a coast where the ocean meets something else", () => {
    const pixels = paint(22.5, 20);
    assert.equal(pixel(pixels, 0, 0)[3], 0, "a corner is off the planet");
    assert.equal(pixel(pixels, SIZE - 1, SIZE - 1)[3], 0);
    let coast = 0;
    for (let i = 0; i < SIZE * SIZE; i++) {
      if (pixels[i * 4] === COAST_RGB[0] && pixels[i * 4 + 1] === COAST_RGB[1] && pixels[i * 4 + 2] === COAST_RGB[2]) coast++;
    }
    assert.ok(coast > 10, "a coast is drawn where the western ocean meets the land");
    const southPole = paint(-80, 0); // looking at land from above: the only ocean in view is the far band below the equator
    const coastOf = (pixels: Uint8ClampedArray) => Array.from({ length: SIZE * SIZE }, (_, i) => i).filter((i) =>
      pixels[i * 4] === COAST_RGB[0] && pixels[i * 4 + 1] === COAST_RGB[1] && pixels[i * 4 + 2] === COAST_RGB[2]).length;
    assert.ok(coastOf(southPole) > 10 && coastOf(southPole) !== coastOf(pixels), "a different view draws a different coast");
  });

  it("brightens the selected feature and dims everything else, and turning the planet moves what is under the middle", () => {
    const picked = paint(22.5, -135, { kind: "ocean" });
    assert.deepEqual(pixel(picked, SIZE / 2, SIZE / 2).slice(0, 3), OCEAN_RGB.map((v) => Math.min(255, v + 70)));
    const other = paint(22.5, -135, { kind: "lake", index: 0 });
    assert.deepEqual(pixel(other, SIZE / 2, SIZE / 2).slice(0, 3), dimmed(OCEAN_RGB), "another feature's selection dims the ocean");
    assert.deepEqual(pixel(paint(22.5, -135), SIZE / 2, SIZE / 2).slice(0, 3), [...OCEAN_RGB], "with nothing selected nothing is dimmed");
    assert.notDeepEqual(pixel(paint(22.5, -135), SIZE / 2, SIZE / 2), pixel(paint(80, 0), SIZE / 2, SIZE / 2));
    assert.deepEqual(pixel(paint(22.5, 112.5, { kind: "lake", index: 0 }), SIZE / 2, SIZE / 2).slice(0, 3), LAKE_RGB.map((v) => Math.min(255, v + 70)));
  });

  it("lights every lake when the whole reservoir is selected, but only the one when a single lake is", () => {
    const second = (selected: Feature, whole: boolean) =>
      pixel(paintGlobe(tiny(), { size: SIZE, projection: "globe", rotation: centred(22.5, 157.5), selected, whole }), SIZE / 2, SIZE / 2).slice(0, 3);
    assert.deepEqual(second({ kind: "lake", index: 0 }, true), LAKE_RGB.map((v) => Math.min(255, v + 70)), "the second lake is lit with the first");
    assert.deepEqual(second({ kind: "lake", index: 0 }, false), dimmed(LAKE_RGB), "and is dimmed when only the first is selected");
  });

  it("spreads a lit lake a little past its own cells, so that a small one shows, and nothing else", () => {
    const lit = (selected: Feature | null) => {
      const pixels = paintGlobe(tiny(), { size: SIZE, projection: "globe", rotation: centred(22.5, 112.5), selected });
      return Array.from({ length: SIZE * SIZE }, (_, i) => i).filter((i) => LIT_LAKE_RGB.every((v, c) => pixels[i * 4 + c] === v)).length;
    };
    const cells = classGrid(tiny(), SIZE, "globe", centred(22.5, 112.5)).filter((cell) => cell === CLASS_FIRST_LAKE).length;
    assert.ok(cells > 0 && lit({ kind: "lake", index: 0 }) > cells);
    assert.equal(lit(null), 0);
    // Off the globe is a class code higher than any lake's: it must not be spread inwards as if it were one.
    const whole = paintGlobe(tiny(), { size: SIZE, projection: "globe", rotation: centred(22.5, 112.5), selected: { kind: "lake", index: 0 }, whole: true });
    const under = classGrid(tiny(), SIZE, "globe", centred(22.5, 112.5));
    const lake = (x: number, y: number) => x >= 0 && x < SIZE && y >= 0 && y < SIZE && under[y * SIZE + x] >= CLASS_FIRST_LAKE && under[y * SIZE + x] !== OUTSIDE;
    for (let i = 0; i < SIZE * SIZE; i++) {
      if (!LIT_LAKE_RGB.every((v, c) => whole[i * 4 + c] === v)) continue;
      const [x, y] = [i % SIZE, Math.floor(i / SIZE)];
      assert.ok([-1, 0, 1].some((dy) => [-1, 0, 1].some((dx) => lake(x + dx, y + dy))), `pixel ${x},${y} is lit with no lake beside it`);
    }
    assert.equal(lit({ kind: "ocean" }), 0);
  });

  it("makes the ice stand out by dimming what is round it, because white ice cannot be made brighter", () => {
    const ice = paint(80, 0, { kind: "ice" });
    assert.deepEqual(pixel(ice, SIZE / 2, SIZE / 2).slice(0, 3), ICE_RGB.map((v) => Math.min(255, v + 70)));
    const land = pixel(paint(-80, 0, { kind: "ice" }), SIZE / 2, SIZE / 2).slice(0, 3);
    assert.deepEqual(land, dimmed(LAND_RGB));
  });

  it("dims the whole planet while a river is selected, since the river is a stroke drawn over it", () => {
    const middle = pixel(paint(22.5, -135, { kind: "river", index: 0 }), SIZE / 2, SIZE / 2).slice(0, 3);
    assert.deepEqual(middle, dimmed(OCEAN_RGB));
  });
});

describe("the rivers at each stop", () => {
  it("draws a river thicker the more water it carries, on one scale for every stop", () => {
    const map = tiny();
    assert.deepEqual(riverWeights(map, 0), [1 + 3 * Math.sqrt(10 / 40), 1 + 3 * Math.sqrt(3 / 40)]);
    assert.deepEqual(riverWeights(map, 4), [4, 1 + 3 * Math.sqrt(3 / 40)]);
    assert.deepEqual(riverWeights(map, 2), [1, 1], "a stop the map does not have draws every river alike");
    assert.equal(riverFlow(map, 4, 0), 40);
    assert.equal(riverFlow(map, 2, 0), null);
    assert.equal(riverFlow(map, 4, 9), null);
  });

  it("makes the largest real river thicker at +4% than at -4%, which is what the student sees change", () => {
    const map = parseMapBody(mapBody());
    assert.ok(map);
    assert.ok(riverWeights(map, 4)[0] > riverWeights(map, -4)[0]);
    assert.ok(riverWeights(map, -4).every((w) => w >= 1 && w <= 4));
  });
});

describe("the map request", () => {
  const realFetch = globalThis.fetch;
  const answer = (body: unknown) => { globalThis.fetch = (async () => new Response(JSON.stringify(body))) as typeof fetch; };
  afterEach(() => { globalThis.fetch = realFetch; });

  it("names the planet it wants, and reads the map of that planet", async () => {
    const urls: string[] = [];
    globalThis.fetch = (async (url: unknown) => { urls.push(String(url)); return new Response(JSON.stringify(mapBody(undefined, "made_up"))); }) as typeof fetch;
    const map = await waterMapApi.map(undefined, false, "made_up");
    assert.match(urls[0], /\/public\/lessons\/water\/map\?planet=made_up&v=\d+$/);
    assert.equal(map.planet, "made_up");
    globalThis.fetch = (async (url: unknown) => { urls.push(String(url)); return new Response(JSON.stringify(mapBody())); }) as typeof fetch;
    await waterMapApi.map();
    assert.match(urls[1], /planet=earth/, "Earth when no planet is named");
  });

  it("refuses a map of a different planet than the one asked for", async () => {
    answer(mapBody(undefined, "earth"));
    await assert.rejects(waterMapApi.map(undefined, false, "made_up"), /incomplete/);
    answer(mapBody(undefined, "made_up"));
    await assert.rejects(waterMapApi.map(undefined, false, "earth"), /incomplete/);
  });
});
