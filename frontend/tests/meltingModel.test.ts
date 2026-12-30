import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { dryMeltC, HOT_ROCK_C, meltStart, pressureGPa, risingTempC, wetMeltC, WET_MAX_DEPTH_KM } from "../src/lessons/melting/meltingCurve";
import { atAxis, guidedSite, lowerFace, parseMelting, slabDepthAt, slabDistanceAt, waterAboveRockKm } from "../src/lessons/melting/meltingModel";
import { meltingBody, meltingData } from "./meltingFixtures";

describe("textbook curves", () => {
  it("adds the water above to the rock below", () => {
    assert.ok(Math.abs(pressureGPa(80, 5) - 2.478) < 0.001);
  });

  it("melts the hot rock at 80 km only with water", () => {
    assert.ok(HOT_ROCK_C < dryMeltC(80, 5));
    assert.ok(HOT_ROCK_C > wetMeltC(80, 5)!);
    assert.ok(Math.abs(dryMeltC(80, 5) - 1384) < 1);
    assert.ok(Math.abs(wetMeltC(80, 5)! - 930) < 2);
  });

  it("draws no curve with water below 110 km", () => {
    assert.equal(wetMeltC(WET_MAX_DEPTH_KM + 0.1, 4), null);
    assert.notEqual(wetMeltC(WET_MAX_DEPTH_KM, 4), null);
  });

  it("starts to melt the rising rock at textbook depths for any likely water depth", () => {
    for (const water of [3, 4.5]) {
      const ridge = meltStart("ridge", water, 30, 180);
      const hot = meltStart("hotspot", water, 60, 180);
      assert.equal(ridge.kind, "crosses");
      assert.equal(hot.kind, "crosses");
      assert.ok(ridge.kind === "crosses" && ridge.depthKm >= 75 && ridge.depthKm <= 85);
      assert.ok(hot.kind === "crosses" && hot.depthKm >= 130 && hot.depthKm <= 140);
    }
  });

  it("quotes a depth the slider can stop on, where the rock is melting and one stop lower is not", () => {
    for (const water of [3, 3.96, 4.5]) {
      const found = meltStart("ridge", water, 30, 180);
      assert.ok(found.kind === "crosses" && Number.isInteger(found.depthKm));
      assert.ok(risingTempC("ridge", found.depthKm) >= dryMeltC(found.depthKm, water));
      assert.ok(risingTempC("ridge", found.depthKm + 1) < dryMeltC(found.depthKm + 1, water));
    }
  });

  it("says when rock never melts, or is already melting", () => {
    assert.equal(meltStart("ridge", 4, 30, 180, -200).kind, "solid");
    assert.equal(meltStart("hotspot", 4, 60, 180, 100).kind, "already");
  });
});

describe("the sinking plate's underside", () => {
  it("is one thickness across the plate on both sides of a sharp bend", () => {
    const slab = { distance_km: [0, 100, 140], top_depth_km: [0, 100, 250], thickness_km: 50 };
    const under = lowerFace(slab);
    for (const stretch of [0, 1]) {
      const [x0, z0] = [slab.distance_km[stretch], slab.top_depth_km[stretch]];
      const [x1, z1] = [slab.distance_km[stretch + 1], slab.top_depth_km[stretch + 1]];
      const length = Math.hypot(x1 - x0, z1 - z0);
      for (const [x, z] of under.slice(stretch, stretch + 2)) {
        const across = Math.abs((x1 - x0) * (z - z0) - (z1 - z0) * (x - x0)) / length;
        assert.ok(Math.abs(across - 50) < 1e-9, `stretch ${stretch}: ${across}`);
      }
    }
  });

  it("takes the water above a trench's hot rock from over that rock, not from the trench axis", () => {
    const data = meltingData();
    for (const site of data.sites.filter((s) => s.kind === "trench")) {
      const i = site.profile.distance_km.findIndex((km) => km >= site.target_x_km!);
      const near = [site.profile.surface_depth_km[i - 1], site.profile.surface_depth_km[i]];
      const water = waterAboveRockKm(site);
      assert.ok(water >= Math.min(...near) && water <= Math.max(...near), site.id);
    }
  });
});

describe("the committed dataset", () => {
  it("has a rising crossing strictly inside the slider for both rising places", () => {
    const data = meltingData();
    for (const kind of ["ridge", "hotspot"] as const) {
      const site = guidedSite(data, kind);
      const top = atAxis(site, "plate_base_depth_km");
      const found = meltStart(kind, atAxis(site, "surface_depth_km"), top, data.guide.rise_start_depth_km);
      assert.ok(found.kind === "crosses" && found.depthKm > top && found.depthKm < data.guide.rise_start_depth_km, kind);
    }
  });

  it("puts the sinking plate 100 km down where it says, and reads it back", () => {
    const data = meltingData();
    const trench = guidedSite(data, "trench");
    const slab = trench.slab!;
    assert.ok(Math.abs(slabDepthAt(slab, trench.target_x_km!) - data.guide.target_slab_depth_km) < 1);
    assert.ok(Math.abs(slabDistanceAt(slab, data.guide.target_slab_depth_km) - trench.target_x_km!) < 1);
    assert.ok(slabDepthAt(slab, Math.floor(trench.marker_max_km!)) <= data.guide.marker_max_depth_km);
  });

  it("reads the sinking plate's depth at every stop of the marker slider", () => {
    for (const site of meltingData().sites.filter((s) => s.kind === "trench")) {
      const { distance_km: xs, top_depth_km: zs } = site.slab!;
      for (let km = 0; km <= Math.floor(site.marker_max_km!); km++) {
        const i = Math.max(1, xs.findIndex((x) => x >= km));
        const expected = zs[i - 1] + ((zs[i] - zs[i - 1]) * (km - xs[i - 1])) / (xs[i] - xs[i - 1]);
        assert.ok(Math.abs(slabDepthAt(site.slab!, km) - expected) < 1, `${site.id} at ${km} km`);
      }
    }
  });

  it("names a picture that exists and matches its checksum", () => {
    const picture = JSON.parse(meltingBody()).picture as { file: string; sha256: string };
    const bytes = readFileSync(join(import.meta.dirname, "../public/melting-lesson", picture.file));
    assert.equal(createHash("sha256").update(bytes).digest("hex"), picture.sha256);
  });

  it("is refused when incomplete", () => {
    assert.throws(() => parseMelting({}));
    const body = JSON.parse(meltingBody()) as { sites: { kind: string; slab?: unknown }[] };
    delete body.sites.find((s) => s.kind === "trench")!.slab;
    assert.throws(() => parseMelting(body));
    const empty = JSON.parse(meltingBody()) as { sites: { kind: string; slab?: { distance_km: number[]; top_depth_km: number[] } }[] };
    Object.assign(empty.sites.find((s) => s.kind === "trench")!.slab!, { distance_km: [], top_depth_km: [] });
    assert.throws(() => parseMelting(empty));
  });
});
