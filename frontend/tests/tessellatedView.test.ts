import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { isTessellatedView, tessellatedField } from "../src/api.js";

describe("tessellated views", () => {
  it("map each tessellated view to its mesh field and every other view to none", () => {
    assert.equal(tessellatedField("combinedTessellated"), "combined");
    assert.equal(tessellatedField("elevationTessellated"), "elevation");
    assert.equal(tessellatedField("biomeTessellated"), "biome");
    assert.equal(isTessellatedView("combinedTessellated"), true);
    for (const view of ["elevation", "biome", "combined", "crossSection", "globe3d", "toString", ""]) {
      assert.equal(tessellatedField(view), null, view);
      assert.equal(isTessellatedView(view), false, view);
    }
  });
});
