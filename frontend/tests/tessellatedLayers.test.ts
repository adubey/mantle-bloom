// The tessellated views' climate and motion layers, picking and default view (#1179).
import assert from "node:assert/strict";
import test from "node:test";
import { arrowPolygons, splitAtSeams } from "../src/arrowDrawing";
import { arrowLayers, wantedMapLayers } from "../src/mapLayers";
import { IDENTITY_ROTATION, rotationForCenter } from "../src/rotation";
import { tessellatedLinesFor, DEFAULT_PERSISTED_TESSELLATED_LINES } from "../src/tessellatedLines";
import { tessellatedProjector, trueLatLonAt } from "../src/tessellatedPicking";
import { migratedMapView, VIEW_COOKIE_VERSION } from "../src/viewDefaults";

test("a view cookie naming an old 2D map moves to its tessellated view", () => {
  assert.equal(migratedMapView("combined", undefined), "combinedTessellated");
  assert.equal(migratedMapView("elevation", undefined), "elevationTessellated");
  assert.equal(migratedMapView("biome", undefined), "biomeTessellated");
  assert.equal(migratedMapView("resources", undefined), "resources");
  assert.equal(migratedMapView("combined", VIEW_COOKIE_VERSION), "combinedTessellated");
});

test("only the enabled layers are requested and drawn", () => {
  const off = tessellatedLinesFor(DEFAULT_PERSISTED_TESSELLATED_LINES, []);
  assert.deepEqual(wantedMapLayers(off), []);
  const on = tessellatedLinesFor({ ...DEFAULT_PERSISTED_TESSELLATED_LINES, plateMotion: true }, ["humidity", "wind"]);
  assert.deepEqual(wantedMapLayers(on), ["humidityLayer", "windLayer", "plateMotion"]);
  const wind = { arrows: [], swells: [] };
  assert.deepEqual(arrowLayers({ windLayer: wind, oceanCurrentsLayer: wind }, on), [wind]);
});

for (const projection of ["globe", "behrmann", "eckert4"] as const) {
  test(`a probe lands on the point drawn under the cursor (${projection})`, () => {
    const camera = { projection, distance: 3.5, width: 1100, height: 611 };
    const rotation = rotationForCenter(0.4, -1.2);
    const lat = 0.3;
    const lon = -1.0;
    const [x, y] = tessellatedProjector(camera, rotation)(
      [Math.cos(lat) * Math.cos(lon), Math.cos(lat) * Math.sin(lon), Math.sin(lat)],
    );
    const found = trueLatLonAt(camera, rotation, x, y);
    assert.ok(found);
    assert.ok(Math.abs(found[0] - (lat * 180) / Math.PI) < 1e-3);
    assert.ok(Math.abs(found[1] - (lon * 180) / Math.PI) < 1e-3);
  });
}

test("the globe's far side is hidden and a click off the globe finds nothing", () => {
  const camera = { projection: "globe" as const, distance: 3.5, width: 1100, height: 611 };
  assert.ok(Number.isNaN(tessellatedProjector(camera, IDENTITY_ROTATION)([-1, 0, 0])[0]));
  assert.equal(trueLatLonAt(camera, IDENTITY_ROTATION, 2, 2), null);
});

test("an arrow is cut at the map seam and keeps a head pointing along it", () => {
  const pieces = splitAtSeams([[0, 0], [10, 0], [900, 0], [910, 0], [NaN, NaN], [920, 0]], 1000);
  assert.deepEqual(pieces, [[[0, 0], [10, 0]], [[900, 0], [910, 0]]]);
  const polygons = arrowPolygons([[[0, 0], [50, 0], [100, 0]]], 4, 0, 7);
  const head = polygons[polygons.length - 1];
  assert.equal(head.length, 3);
  assert.deepEqual(head[0], [100, 0]);
});
