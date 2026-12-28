import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { canvasPngBlob } from "../src/canvasPng.js";

const BYTES = Uint8Array.from([137, 80, 78, 71, 13, 10, 26, 10]);
const DATA_URL = `data:image/png;base64,${Buffer.from(BYTES).toString("base64")}`;

function fakeCanvas(options: {
  toBlob?: (callback: (blob: Blob | null) => void, type?: string) => void;
  toDataURL?: (type?: string) => string;
}): HTMLCanvasElement {
  return {
    toBlob: options.toBlob ?? (() => {}),
    toDataURL: options.toDataURL ?? (() => DATA_URL),
  } as unknown as HTMLCanvasElement;
}

async function bytes(blob: Blob): Promise<number[]> {
  return Array.from(new Uint8Array(await blob.arrayBuffer()));
}

describe("canvasPngBlob", () => {
  it("uses toBlob when the callback fires", async () => {
    const expected = new Blob(["from-toBlob"], { type: "image/png" });
    const canvas = fakeCanvas({
      toBlob: (callback, type) => {
        assert.equal(type, "image/png");
        callback(expected);
      },
      toDataURL: () => assert.fail("fallback should not run"),
    });
    const blob = await canvasPngBlob(canvas, 50);
    assert.equal(blob, expected);
  });

  it("falls back to toDataURL when Firefox never invokes the toBlob callback", async () => {
    const canvas = fakeCanvas({ toBlob: () => {} });
    assert.deepEqual(await bytes(await canvasPngBlob(canvas, 5)), Array.from(BYTES));
  });

  it("falls back when toBlob reports a null blob", async () => {
    const canvas = fakeCanvas({ toBlob: (callback) => callback(null) });
    assert.deepEqual(await bytes(await canvasPngBlob(canvas, 50)), Array.from(BYTES));
  });

  it("falls back when toBlob throws synchronously", async () => {
    const canvas = fakeCanvas({ toBlob: () => { throw new Error("SecurityError"); } });
    assert.deepEqual(await bytes(await canvasPngBlob(canvas, 50)), Array.from(BYTES));
  });

  it("rejects when the fallback encoder returns no PNG", async () => {
    const canvas = fakeCanvas({ toBlob: () => {}, toDataURL: () => "data:," });
    await assert.rejects(() => canvasPngBlob(canvas, 5), /encode the frame as PNG/);
  });
});
