import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  ARROW_PX_PER_CM_PER_YR,
  MAX_PLATE_SPEED_CM_PER_YR,
  labelPlates,
  motionMark,
  nextCrust,
  pixelLatLon,
  plateRequest,
  resolveSettings,
  type PlateMark,
} from "../src/plateLabels";

const W = 72;
const H = 36;

// Lines at the given columns, top to bottom.
function meridians(...cols: number[]): Uint8Array {
  const line = new Uint8Array(W * H);
  for (let row = 0; row < H; row++) for (const col of cols) line[row * W + col] = 1;
  return line;
}

const at = (labels: Int32Array, x: number, y: number) => labels[y * W + x];

describe("labelPlates", () => {
  it("splits the map into the regions between closed lines", () => {
    const plates = labelPlates(meridians(10, 40), W, H);
    assert.equal(plates.count, 2);
    assert.notEqual(at(plates.labels, 20, 18), at(plates.labels, 50, 18));
    // Left of the first line and right of the second are one plate across the antimeridian.
    assert.equal(at(plates.labels, 2, 18), at(plates.labels, 70, 18));
    // Line pixels join a neighbouring plate: every pixel is labelled.
    assert.ok(plates.labels.every((p) => p >= 0 && p < 2));
  });

  it("finds no plates when one line closes nothing off", () => {
    const plates = labelPlates(meridians(10), W, H);
    assert.equal(plates.count, 0);
    assert.ok(plates.labels.every((p) => p === -1));
  });

  it("lets a region too small to be a plate join its neighbours", () => {
    const line = meridians(10, 40);
    // A ring closing off one pixel at the equator: about 0.06% of the surface.
    for (let y = 16; y <= 18; y++) for (let x = 20; x <= 22; x++) if (x !== 21 || y !== 17) line[y * W + x] = 1;
    const plates = labelPlates(line, W, H);
    assert.equal(plates.count, 2);
    assert.equal(at(plates.labels, 21, 17), at(plates.labels, 25, 17));
  });

  it("puts each plate's anchor inside it", () => {
    const plates = labelPlates(meridians(10, 40), W, H);
    plates.anchors.forEach((a, p) => assert.equal(at(plates.labels, a.x, a.y), p));
  });
});

describe("plate settings", () => {
  const plates = labelPlates(meridians(10, 40), W, H);
  const east = at(plates.labels, 20, 18);

  it("take the latest mark on each plate", () => {
    const marks: PlateMark[] = [
      { kind: "motion", x: 20, y: 18, east: 2, north: 0 },
      { kind: "motion", x: 30, y: 10, east: 0, north: 3 },
      { kind: "crust", x: 25, y: 5, crust: "oceanic" },
      { kind: "crust", x: 60, y: 5, crust: "continental" },
    ];
    const settings = resolveSettings(plates, marks, W, H);
    assert.deepEqual(settings[east], { crust: "oceanic", motion: { east: 0, north: 3, x: 30, y: 10 } });
    assert.deepEqual(settings[1 - east], { crust: "continental", motion: null });
  });

  it("clear a motion with a still mark or clear them all", () => {
    const moving: PlateMark = { kind: "motion", x: 20, y: 18, east: 2, north: 0 };
    assert.equal(resolveSettings(plates, [moving, { kind: "still", x: 22, y: 3 }], W, H)[east].motion, null);
    assert.equal(resolveSettings(plates, [moving, { kind: "clearMotions" }], W, H)[east].motion, null);
  });

  it("convert to the backend's request with each arrow's latitude and longitude", () => {
    const settings = resolveSettings(plates, [{ kind: "motion", x: 18, y: 9, east: 1, north: -2 }], W, H);
    const request = plateRequest(settings, W, H);
    assert.deepEqual(request[east].motion, { lat_deg: 45, lon_deg: -90, east_cm_per_yr: 1, north_cm_per_yr: -2 });
    assert.deepEqual(request[1 - east], { crust: "auto", motion: null });
  });
});

describe("motionMark", () => {
  it("reads a drag as east and north cm/yr", () => {
    const mark = motionMark(100, 100, 100 + 3 * ARROW_PX_PER_CM_PER_YR, 100 - 4 * ARROW_PX_PER_CM_PER_YR);
    assert.deepEqual(mark, { kind: "motion", x: 100, y: 100, east: 3, north: 4 });
  });

  it("caps the speed and reads a click as still", () => {
    const fast = motionMark(0, 0, 1000 * ARROW_PX_PER_CM_PER_YR, 0);
    assert.ok(fast.kind === "motion" && Math.abs(fast.east - MAX_PLATE_SPEED_CM_PER_YR) < 1e-9);
    assert.deepEqual(motionMark(5, 6, 6, 6), { kind: "still", x: 5, y: 6 });
  });
});

describe("crust and coordinates", () => {
  it("cycle auto, continental, oceanic", () => {
    assert.equal(nextCrust("auto"), "continental");
    assert.equal(nextCrust("continental"), "oceanic");
    assert.equal(nextCrust("oceanic"), "auto");
  });

  it("put the map's corners at the poles and the antimeridian", () => {
    assert.deepEqual(pixelLatLon(0, 0, W, H), { lat: 90, lon: -180 });
    assert.deepEqual(pixelLatLon(W / 2, H / 2, W, H), { lat: 0, lon: 0 });
    assert.deepEqual(pixelLatLon(W + 18, H, W, H), { lat: -90, lon: -90 });
  });
});
