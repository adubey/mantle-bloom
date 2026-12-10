import assert from "node:assert/strict";
import { test } from "node:test";
import { channelWidthM, decodeRangeFrame, readCell } from "../src/range/rangeFrame";

// A 2 x 2 grid with a 1 x 1 rainfall grid, laid out as range_api.encode_frame writes it.
const STATE = '{"years":40000}   '.slice(0, 16);
const GRIDS = 16 + STATE.length;

function frameBytes(): ArrayBuffer {
  const buffer = new ArrayBuffer(GRIDS + 7 * 4 + 2);
  const view = new DataView(buffer);
  new Uint8Array(buffer).set([..."MBR2"].map((c) => c.charCodeAt(0)));
  view.setUint32(4, 2, true);
  view.setUint32(8, 1, true);
  view.setUint32(12, STATE.length, true);
  new Uint8Array(buffer).set([...STATE].map((c) => c.charCodeAt(0)), 16);
  [16000, 20000, 24000, 28000].forEach((v, i) => view.setUint16(GRIDS + 2 * i, v, true)); // elevation
  view.setUint16(GRIDS + 8, 505, true); // ice, decimetres
  view.setUint16(GRIDS + 16, 1500, true); // rain, mm/yr
  new Uint8Array(buffer, GRIDS + 18).set([0, 80, 0, 0, 8, 0, 8, 8, 0, 12, 0, 0]); // discharge, direction, lake
  return buffer;
}

test("decodes elevation, ice, rain and the packed surface fields", () => {
  const frame = decodeRangeFrame(frameBytes());

  assert.equal(frame.state.years, 40000);
  assert.deepEqual([...frame.elevationM], [0, 1000, 2000, 3000]);
  assert.equal(frame.iceM[0], 50.5);
  assert.equal(frame.rainM[0], 1.5);
  assert.deepEqual([...frame.surface.slice(4, 8)], [80, 0, 12, 0]);
});

test("the pixel arrays are hidden from enumeration, so React's dev build cannot walk them", () => {
  const frame = decodeRangeFrame(frameBytes());

  assert.deepEqual(Object.keys(frame).sort(), ["coarseN", "n", "state"]);
  assert.deepEqual(JSON.parse(JSON.stringify(frame)).state.years, 40000);
  assert.equal(frame.elevationM.length, 4); // still readable by name
});

test("rejects a truncated frame", () => {
  assert.throws(() => decodeRangeFrame(frameBytes().slice(0, GRIDS + 18)), /expected/);
});

test("a reading reports the river beside the pointer", () => {
  const reading = readCell(decodeRangeFrame(frameBytes()), 100, 100)!;

  assert.equal(reading.elevationM, 0);
  assert.ok(Math.abs(reading.dischargeM3s - 99) < 1e-9); // code 80 = 10^2 - 1
  assert.equal(readCell(decodeRangeFrame(frameBytes()), 1000, 0), null);
});

test("channel width grows with the square root of discharge", () => {
  assert.equal(channelWidthM(400), 2 * channelWidthM(100));
});


test("same-sized frames overwrite borrowed pixels but publish new state wrappers", () => {
  const first = decodeRangeFrame(frameBytes());
  const bytes = frameBytes();
  new DataView(bytes).setUint16(GRIDS, 32000, true);
  new DataView(bytes).setUint16(GRIDS + 8, 100, true);
  new DataView(bytes).setUint16(GRIDS + 16, 2500, true);
  new Uint8Array(bytes)[GRIDS + 18] = 40;
  const next = decodeRangeFrame(bytes, first);
  assert.notEqual(next, first);
  assert.notEqual(next.state, first.state);
  for (const field of ["elevationM", "iceM", "rainM", "surface"] as const) {
    assert.equal(next[field], first[field]);
  }
  assert.equal(next.elevationM[0], 4000);
  assert.equal(next.iceM[0], 10);
  assert.equal(next.rainM[0], 2.5);
  assert.equal(next.surface[0], 40);
});

test("a resolution change replaces only incompatible grids", () => {
  const first = decodeRangeFrame(frameBytes());
  const buffer = new ArrayBuffer(GRIDS + 7 * 16 + 2);
  new Uint8Array(buffer).set(new Uint8Array(frameBytes(), 0, GRIDS));
  new DataView(buffer).setUint32(4, 4, true);
  const next = decodeRangeFrame(buffer, first);
  assert.equal(next.n, 4);
  assert.equal(next.elevationM.length, 16);
  assert.equal(next.iceM.length, 16);
  assert.equal(next.surface.length, 64);
  assert.notEqual(next.elevationM, first.elevationM);
  assert.notEqual(next.iceM, first.iceM);
  assert.notEqual(next.surface, first.surface);
  assert.equal(next.rainM, first.rainM);
});

test("rainfall resolution can change independently of the terrain grid", () => {
  const first = decodeRangeFrame(frameBytes());
  const buffer = new ArrayBuffer(GRIDS + 7 * 4 + 2 * 4);
  new Uint8Array(buffer).set(new Uint8Array(frameBytes(), 0, GRIDS));
  new DataView(buffer).setUint32(8, 2, true);
  const next = decodeRangeFrame(buffer, first);
  assert.equal(next.rainM.length, 4);
  assert.notEqual(next.rainM, first.rainM);
  assert.equal(next.elevationM, first.elevationM);
});

test("a rejected frame leaves borrowed pixels intact", () => {
  const first = decodeRangeFrame(frameBytes());
  const pixels = {
    elevationM: first.elevationM.slice(),
    iceM: first.iceM.slice(),
    rainM: first.rainM.slice(),
    surface: first.surface.slice(),
  };
  assert.throws(() => decodeRangeFrame(frameBytes().slice(0, GRIDS + 18), first), /expected/);
  const badState = frameBytes();
  new Uint8Array(badState)[16] = 0;
  assert.throws(() => decodeRangeFrame(badState, first), SyntaxError);
  assert.deepEqual(first.elevationM, pixels.elevationM);
  assert.deepEqual(first.iceM, pixels.iceM);
  assert.deepEqual(first.rainM, pixels.rainM);
  assert.deepEqual(first.surface, pixels.surface);
});
