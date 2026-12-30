// PNG encoding for the tessellated animation recorder.
//
// Firefox can drop a canvas.toBlob() completion (observed under memory pressure): the callback
// is never invoked and the returned promise-like wait never settles, so the recorder stalls on
// that frame forever and the server waits for an upload that never comes. A synchronous
// toDataURL() fallback on the same canvas can block the main thread for minutes (or itself
// never return) while toBlob's encoder is still holding the canvas, which then trips the
// stream's idle watchdog once the main thread comes back. Encode the frame's pixels ourselves
// instead: getImageData() reads the backing 2D canvas directly, and CompressionStream deflates
// the PNG scanlines asynchronously off the same canvas encoder.

export const TO_BLOB_TIMEOUT_MS = 10 * 1000;

const PNG_SIGNATURE = Uint8Array.from([137, 80, 78, 71, 13, 10, 26, 10]);

let crcTable: Uint32Array | null = null;

function crc32Table(): Uint32Array {
  if (crcTable) return crcTable;
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  crcTable = table;
  return table;
}

function crc32(bytes: Uint8Array): number {
  const table = crc32Table();
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) crc = table[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
  return (crc ^ 0xffffffff) >>> 0;
}

function pngChunk(type: string, data: Uint8Array): Uint8Array {
  const out = new Uint8Array(12 + data.length);
  const view = new DataView(out.buffer);
  view.setUint32(0, data.length, false);
  for (let i = 0; i < 4; i++) out[4 + i] = type.charCodeAt(i);
  out.set(data, 8);
  const crcInput = out.subarray(4, 8 + data.length);
  view.setUint32(8 + data.length, crc32(crcInput), false);
  return out;
}

// PNG scanlines with filter 1 (Sub): each byte minus the byte one pixel (4 bytes) to its left.
function filteredScanlines(rgba: Uint8ClampedArray | Uint8Array, width: number, height: number): Uint8Array {
  const stride = width * 4;
  const filtered = new Uint8Array((stride + 1) * height);
  for (let y = 0; y < height; y++) {
    const rowStart = y * stride;
    const outStart = y * (stride + 1);
    filtered[outStart] = 1;
    for (let x = 0; x < stride; x++) {
      const left = x >= 4 ? rgba[rowStart + x - 4] : 0;
      filtered[outStart + 1 + x] = (rgba[rowStart + x] - left) & 0xff;
    }
  }
  return filtered;
}

export async function encodeRgbaPng(
  rgba: Uint8ClampedArray | Uint8Array,
  width: number,
  height: number,
): Promise<Blob> {
  if (width < 1 || height < 1 || rgba.length !== width * height * 4) {
    throw new Error("couldn't encode the frame as PNG: bad pixel buffer dimensions");
  }
  const ihdr = new Uint8Array(13);
  const header = new DataView(ihdr.buffer);
  header.setUint32(0, width, false);
  header.setUint32(4, height, false);
  ihdr[8] = 8; // bit depth
  ihdr[9] = 6; // RGBA
  ihdr[10] = 0; // deflate
  ihdr[11] = 0; // adaptive filtering (we emit filter type per row)
  ihdr[12] = 0; // no interlace

  const raw = filteredScanlines(rgba, width, height);
  if (typeof CompressionStream !== "function") {
    throw new Error("couldn't encode the frame as PNG: CompressionStream is unavailable");
  }
  const compressed = await new Response(
    new Blob([raw as BlobPart]).stream().pipeThrough(new CompressionStream("deflate")),
  ).arrayBuffer();
  const parts: BlobPart[] = [
    PNG_SIGNATURE as BlobPart,
    pngChunk("IHDR", ihdr) as BlobPart,
    pngChunk("IDAT", new Uint8Array(compressed)) as BlobPart,
    pngChunk("IEND", new Uint8Array(0)) as BlobPart,
  ];
  return new Blob(parts, { type: "image/png" });
}

async function canvasPixelsPngBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  const context = canvas.getContext("2d");
  if (!context) throw new Error("couldn't encode the frame as PNG: no 2D canvas context");
  const { width, height } = canvas;
  const image = context.getImageData(0, 0, width, height);
  return encodeRgbaPng(image.data, image.width, image.height);
}

export function canvasPngBlob(canvas: HTMLCanvasElement, timeoutMs = TO_BLOB_TIMEOUT_MS): Promise<Blob> {
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const fallback = () => {
      if (settled) return;
      settled = true;
      if (timer !== undefined) clearTimeout(timer);
      canvasPixelsPngBlob(canvas).then(resolve, reject);
    };

    timer = setTimeout(fallback, timeoutMs);
    try {
      canvas.toBlob((blob) => {
        if (settled) return;
        if (blob) {
          settled = true;
          clearTimeout(timer);
          resolve(blob);
        } else {
          fallback();
        }
      }, "image/png");
    } catch {
      fallback();
    }
  });
}
