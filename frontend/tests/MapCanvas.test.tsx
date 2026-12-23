import { resetDom } from "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";
import { cleanup, render } from "@testing-library/react";
import MapCanvas from "../src/MapCanvas";
import { IDENTITY_ROTATION } from "../src/rotation";

const BASE = {
  width: 8, height: 4, displayWidth: 8, displayHeight: 4, projection: "eckert4" as const,
  rotation: IDENTITY_ROTATION, onRotationPreview: () => {}, onRotationCommitted: () => {},
};

class FakeImage {
  onload: (() => void) | null = null;
  src = "";
}

describe("MapCanvas (#1295)", () => {
  const realImage = globalThis.Image;
  const realGetContext = HTMLCanvasElement.prototype.getContext;
  let images: FakeImage[] = [];

  beforeEach(() => {
    resetDom();
    images = [];
    (globalThis as unknown as { Image: unknown }).Image = class extends FakeImage {
      constructor() {
        super();
        images.push(this);
      }
    };
    (HTMLCanvasElement.prototype as unknown as { getContext: unknown }).getContext = () => ({ fillRect() {}, drawImage() {}, clearRect() {} });
  });
  afterEach(() => {
    cleanup();
    (globalThis as unknown as { Image: unknown }).Image = realImage;
    HTMLCanvasElement.prototype.getContext = realGetContext;
  });

  it("detaches a frame still decoding when the image is cleared", () => {
    const { rerender } = render(<MapCanvas {...BASE} imageBase64="old" />);
    assert.equal(images.length, 1);
    assert.equal(typeof images[0].onload, "function");
    rerender(<MapCanvas {...BASE} imageBase64={null} />);
    assert.equal(images[0].onload, null);
  });

  it("detaches it on unmount too", () => {
    const { unmount } = render(<MapCanvas {...BASE} imageBase64="old" />);
    unmount();
    assert.equal(images[0].onload, null);
  });
});
