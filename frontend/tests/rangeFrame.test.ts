import assert from "node:assert/strict";
import { test } from "node:test";
import { channelWidthM, decodeRangeFrame, readCell } from "../src/range/rangeFrame";

// A 2 x 2 grid with a 1 x 1 rainfall grid, laid out as range_api.encode_frame writes it.
function frameBytes(): ArrayBuffer {
  const buffer = new ArrayBuffer(12 + 7 * 4 + 2);
  const view = new DataView(buffer);
  new Uint8Array(buffer).set([..."MBR1"].map((c) => c.charCodeAt(0)));
  view.setUint32(4, 2, true);
  view.setUint32(8, 1, true);
  [16000, 20000, 24000, 28000].forEach((v, i) => view.setUint16(12 + 2 * i, v, true)); // elevation
  view.setUint16(20, 505, true); // ice, decimetres
  view.setUint16(28, 1500, true); // rain, mm/yr
  new Uint8Array(buffer, 30).set([0, 80, 0, 0, 8, 0, 8, 8, 0, 12, 0, 0]); // discharge, direction, lake
  return buffer;
}

test("decodes elevation, ice, rain and the packed surface fields", () => {
  const frame = decodeRangeFrame(frameBytes());

  assert.deepEqual([...frame.elevationM], [0, 1000, 2000, 3000]);
  assert.equal(frame.iceM[0], 50.5);
  assert.equal(frame.rainM[0], 1.5);
  assert.deepEqual([...frame.surface.slice(4, 8)], [80, 0, 12, 0]);
});

test("rejects a truncated frame", () => {
  assert.throws(() => decodeRangeFrame(frameBytes().slice(0, 30)), /expected/);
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
