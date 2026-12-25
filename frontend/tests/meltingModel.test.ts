import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, it } from "node:test";
import { dryMeltC, HOT_ROCK_C, meltStart, pressureGPa, wetMeltC, WET_MAX_DEPTH_KM } from "../src/lessons/melting/meltingCurve";
import { atAxis, guidedSite, parseMelting, slabDepthAt, slabDistanceAt } from "../src/lessons/melting/meltingModel";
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

  it("says when rock never melts, or is already melting", () => {
    assert.equal(meltStart("ridge", 4, 30, 180, -200).kind, "solid");
    assert.equal(meltStart("hotspot", 4, 60, 180, 100).kind, "already");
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
  });
});
