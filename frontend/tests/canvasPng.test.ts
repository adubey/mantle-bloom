import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { inflateSync } from "node:zlib";
import { canvasPngBlob, encodeRgbaPng } from "../src/canvasPng.js";

const PIXELS = Uint8ClampedArray.from([
  255, 0, 0, 255, 0, 255, 0, 255,
  0, 0, 255, 255, 255, 255, 255, 128,
]);

function fakeCanvas(options: {
  toBlob?: (callback: (blob: Blob | null) => void, type?: string) => void;
  pixels?: Uint8ClampedArray;
  width?: number;
  height?: number;
}): HTMLCanvasElement {
  const width = options.width ?? 2;
  const height = options.height ?? 2;
  const pixels = options.pixels ?? PIXELS;
  return {
    width,
    height,
    toBlob: options.toBlob ?? (() => {}),
    getContext: (kind: string) => {
      assert.equal(kind, "2d");
      return { getImageData: () => ({ data: pixels, width, height }) };
    },
  } as unknown as HTMLCanvasElement;
}

function pngChunks(bytes: Uint8Array): Array<{ type: string; data: Uint8Array }> {
  assert.deepEqual(Array.from(bytes.subarray(0, 8)), [137, 80, 78, 71, 13, 10, 26, 10]);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const chunks: Array<{ type: string; data: Uint8Array }> = [];
  let offset = 8;
  while (offset < bytes.length) {
    const length = view.getUint32(offset, false);
    const type = String.fromCharCode(...bytes.subarray(offset + 4, offset + 8));
    chunks.push({ type, data: bytes.subarray(offset + 8, offset + 8 + length) });
    offset += 12 + length;
  }
  return chunks;
}

describe("canvasPngBlob", () => {
  it("uses toBlob when the callback fires", async () => {
    const expected = new Blob(["from-toBlob"], { type: "image/png" });
    const canvas = fakeCanvas({
      toBlob: (callback, type) => {
        assert.equal(type, "image/png");
        callback(expected);
      },
    });
    const blob = await canvasPngBlob(canvas, 50);
    assert.equal(blob, expected);
  });

  it("falls back to a pixel-encoded PNG when Firefox never invokes the toBlob callback", async () => {
    const canvas = fakeCanvas({ toBlob: () => {} });
    const blob = await canvasPngBlob(canvas, 5);
    const chunks = pngChunks(new Uint8Array(await blob.arrayBuffer()));
    assert.equal(blob.type, "image/png");
    assert.deepEqual(chunks.map((c) => c.type), ["IHDR", "IDAT", "IEND"]);
    const ihdr = new DataView(chunks[0].data.buffer, chunks[0].data.byteOffset, chunks[0].data.byteLength);
    assert.equal(ihdr.getUint32(0, false), 2);
    assert.equal(ihdr.getUint32(4, false), 2);
    assert.equal(chunks[0].data[8], 8); // 8-bit channels
    assert.equal(chunks[0].data[9], 6); // RGBA
    const raw = inflateSync(chunks[1].data);
    // Sub filter: row 0 is raw - 0, row 1 is raw - the pixel above.
    assert.deepEqual(Array.from(raw), [
      1, 255, 0, 0, 255, 1, 255, 0, 0,
      1, 0, 0, 255, 255, 255, 255, 0, 129,
    ]);
  });

  it("falls back when toBlob reports a null blob", async () => {
    const canvas = fakeCanvas({ toBlob: (callback) => callback(null) });
    const chunks = pngChunks(new Uint8Array(await (await canvasPngBlob(canvas, 50)).arrayBuffer()));
    assert.deepEqual(chunks.map((c) => c.type), ["IHDR", "IDAT", "IEND"]);
  });

  it("falls back when toBlob throws synchronously", async () => {
    const canvas = fakeCanvas({ toBlob: () => { throw new Error("SecurityError"); } });
    const chunks = pngChunks(new Uint8Array(await (await canvasPngBlob(canvas, 50)).arrayBuffer()));
    assert.deepEqual(chunks.map((c) => c.type), ["IHDR", "IDAT", "IEND"]);
  });

  it("rejects when the pixel fallback cannot get a 2D context", async () => {
    const canvas = {
      width: 2,
      height: 2,
      toBlob: () => {},
      getContext: () => null,
    } as unknown as HTMLCanvasElement;
    await assert.rejects(() => canvasPngBlob(canvas, 5), /no 2D canvas context/);
  });

  it("rejects a pixel buffer whose dimensions do not match", async () => {
    await assert.rejects(() => encodeRgbaPng(PIXELS, 3, 2), /bad pixel buffer dimensions/);
  });
});
