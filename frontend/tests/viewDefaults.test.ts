import assert from "node:assert/strict";
import test from "node:test";
import { DEFAULT_MAP_VIEW, mapViewForMenu, mapViewGroups, migratedMapView, VIEW_COOKIE_VERSION } from "../src/viewDefaults";

test("Maps includes Plates & Faults and Rivers with or without debug access", () => {
  for (const debug of [false, true]) {
    const groups = mapViewGroups(debug);
    assert.deepEqual(groups.map(g => g.label), debug ? ["Maps", "Debug >"] : ["Maps"]);
    const maps = new Map(groups[0].options);
    assert.equal(maps.get("platesAndFaults"), "Plates & Faults");
    assert.equal(maps.get("riverInspector"), "Rivers");
    assert.equal(mapViewForMenu("platesAndFaults", debug), "platesAndFaults");
    assert.equal(mapViewForMenu("riverInspector", debug), "riverInspector");
    const values = groups.flatMap(group => group.options.map(([value]) => value));
    assert.equal(new Set(values).size, values.length);
  }
});

test("resource maps restore only with debug access and retired views always fall back", () => {
  const debug = new Map(mapViewGroups(true)[1].options);
  assert.equal(debug.get("resources"), "Resources");
  assert.equal(debug.get("soilQuality"), "Soil Quality");
  for (const view of ["resources", "soilQuality"]) {
    const saved = migratedMapView(view, VIEW_COOKIE_VERSION);
    assert.equal(mapViewForMenu(saved, false), DEFAULT_MAP_VIEW);
    assert.equal(mapViewForMenu(saved, true), view);
  }
  for (const view of ["hc", "hm"]) {
    assert.equal(migratedMapView(view, VIEW_COOKIE_VERSION), DEFAULT_MAP_VIEW);
  }
});
