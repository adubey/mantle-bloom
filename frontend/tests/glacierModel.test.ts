import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { lessonSlug } from "../src/lessons/lessonCatalog";
import { heightAxis, lagYears, lengthChangeKm } from "../src/lessons/glacier/glacierModel";

describe("glacierModel", () => {
  it("computes 500 m padded elevation bounds across bed and ice", () => {
    const axis = heightAxis([2400, 1800, 1200], [[0, 10, 0], [100, 200, 0]]);
    assert.deepEqual(axis, { yMin: 1000, yMax: 3000 });
  });

  it("finds the model year when glacier length reaches its final steady value", () => {
    assert.equal(lagYears([12.3, 12.3, 9.8, 7.4, 7.4], 25), 75);
    assert.equal(lagYears([12.3, 12.3, 12.3], 25), 0);
  });

  it("computes rounded length change from frame 0", () => {
    assert.equal(lengthChangeKm([12.3, 9.8, 7.4], 2), -4.9);
    assert.equal(lengthChangeKm([12.3, 14.8, 17.2], 2), 4.9);
  });

  it("resolves the glacier lesson slug", () => {
    assert.equal(lessonSlug("/lessons/glacier"), "glacier");
  });
});
