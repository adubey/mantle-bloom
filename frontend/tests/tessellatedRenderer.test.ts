import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { createLinePass } from "../src/globeLinePass";
import { createShadingPass } from "../src/globeShadingPass";
import { disposeGlobeScene, type GlobeScene } from "../src/tessellatedRenderer";

function makeFakeGlobe() {
  const calls: string[] = [];
  const globe = {
    renderer: {
      dispose() { calls.push("renderer.dispose"); },
      forceContextLoss() { calls.push("renderer.forceContextLoss"); },
    },
    mesh: null,
    textures: [],
    flat: null,
    blur: null,
    linePass: createLinePass(),
    shading: createShadingPass(),
  } as unknown as GlobeScene;
  return { globe, calls };
}

describe("disposeGlobeScene", () => {
  it("force-loses the WebGL context by default for disposable offscreen canvases", () => {
    const { globe, calls } = makeFakeGlobe();
    disposeGlobeScene(globe);
    assert.ok(calls.includes("renderer.dispose"));
    assert.ok(calls.includes("renderer.forceContextLoss"));
  });

  it("keeps the WebGL context intact when releaseContext is false (#1520)", () => {
    const { globe, calls } = makeFakeGlobe();
    disposeGlobeScene(globe, { releaseContext: false });
    assert.ok(calls.includes("renderer.dispose"));
    assert.ok(!calls.includes("renderer.forceContextLoss"));
  });
});
