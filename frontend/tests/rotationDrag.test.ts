import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { getPixelsPerRadian } from "../src/rotation.js";
import { dragPixelsPerRadian, pressMoveAction } from "../src/rotationDrag.js";

describe("rotationDrag", () => {
  it("waits out small movements whatever the long press", () => {
    assert.equal(pressMoveAction(350, 3), "wait");
    assert.equal(pressMoveAction(0, 3), "wait");
  });

  it("cancels a pending long press on movement, but rotates at once without one", () => {
    assert.equal(pressMoveAction(350, 20), "cancel");
    assert.equal(pressMoveAction(0, 20), "rotate");
  });

  it("uses the override calibration when given", () => {
    assert.deepEqual(dragPixelsPerRadian("globe", 1100, 611, { x: 7, y: 9 }), { x: 7, y: 9 });
    assert.deepEqual(dragPixelsPerRadian("globe", 1100, 611), getPixelsPerRadian("globe", 1100, 611));
  });
});
