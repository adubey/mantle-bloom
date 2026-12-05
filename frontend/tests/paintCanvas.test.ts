import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  EMPTY_HISTORY,
  PAINT_COLORS,
  isWaterPixel,
  landShare,
  pushAction,
  redo,
  undo,
  wrapOffsets,
  type PaintAction,
} from "../src/paintCanvas";

function rgb(hex: string): [number, number, number] {
  return [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
}

function image(width: number, height: number, isLand: (row: number, col: number) => boolean): Uint8ClampedArray {
  const data = new Uint8ClampedArray(width * height * 4);
  for (let row = 0; row < height; row++) {
    for (let col = 0; col < width; col++) {
      const [r, g, b] = rgb(isLand(row, col) ? PAINT_COLORS.land : PAINT_COLORS.water);
      data.set([r, g, b, 255], (row * width + col) * 4);
    }
  }
  return data;
}

const stroke = (x: number): PaintAction => ({ kind: "stroke", tool: "land", size: 10, points: [{ x, y: 5 }] });

describe("paint colors", () => {
  it("classify as the backend does: water blue, land and mountains not", () => {
    assert.equal(isWaterPixel(...rgb(PAINT_COLORS.water)), true);
    assert.equal(isWaterPixel(...rgb(PAINT_COLORS.land)), false);
    assert.equal(isWaterPixel(...rgb(PAINT_COLORS.mountain)), false);
  });
});

describe("landShare", () => {
  it("is 0 for all water and 1 for all land", () => {
    assert.equal(landShare(image(8, 4, () => false), 8, 4), 0);
    assert.equal(landShare(image(8, 4, () => true), 8, 4), 1);
  });

  it("weights rows by area, so polar land counts for less than equatorial land", () => {
    const polar = landShare(image(8, 8, (row) => row === 0), 8, 8);
    const equatorial = landShare(image(8, 8, (row) => row === 4), 8, 8);
    assert.ok(polar < equatorial / 5);
  });

  it("counts half the columns as half the surface", () => {
    assert.ok(Math.abs(landShare(image(8, 4, (_row, col) => col < 4), 8, 4) - 0.5) < 1e-12);
  });
});

describe("paint history", () => {
  it("undoes and redoes in order", () => {
    let h = pushAction(pushAction(EMPTY_HISTORY, stroke(1)), stroke(2));
    h = undo(h);
    assert.deepEqual(h.done, [stroke(1)]);
    assert.deepEqual(h.undone, [stroke(2)]);
    h = redo(h);
    assert.deepEqual(h.done, [stroke(1), stroke(2)]);
    assert.deepEqual(h.undone, []);
  });

  it("drops the redo stack on a new edit", () => {
    const h = pushAction(undo(pushAction(EMPTY_HISTORY, stroke(1))), stroke(3));
    assert.deepEqual(h.done, [stroke(3)]);
    assert.deepEqual(h.undone, []);
  });

  it("leaves an empty history alone", () => {
    assert.equal(undo(EMPTY_HISTORY), EMPTY_HISTORY);
    assert.equal(redo(EMPTY_HISTORY), EMPTY_HISTORY);
  });
});

describe("wrapOffsets", () => {
  it("draws a stroke away from the edges once", () => {
    assert.deepEqual(wrapOffsets([{ x: 500, y: 10 }], 40, 1440), [0]);
  });

  it("repeats a stroke across the antimeridian on whichever side it overhangs", () => {
    assert.deepEqual(wrapOffsets([{ x: 10, y: 10 }], 40, 1440), [0, 1440]);
    assert.deepEqual(wrapOffsets([{ x: 1430, y: 10 }], 40, 1440), [0, -1440]);
  });
});
