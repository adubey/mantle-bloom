// PNG encoding for the tessellated animation recorder.
//
// Firefox can drop a canvas.toBlob() completion (observed under memory pressure): the callback
// is never invoked and the returned promise-like wait never settles, so the recorder stalls on
// that frame forever and the server waits for an upload that never comes. Fall back to the
// synchronous toDataURL() encoder after a short timeout, or if toBlob reports null / throws.

export const TO_BLOB_TIMEOUT_MS = 4000;

function dataUrlToBlob(canvas: HTMLCanvasElement): Blob {
  const dataUrl = canvas.toDataURL("image/png");
  const comma = dataUrl.indexOf(",");
  if (comma < 0 || !dataUrl.startsWith("data:image/png")) {
    throw new Error("couldn't encode the frame as PNG");
  }
  const binary = atob(dataUrl.slice(comma + 1));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: "image/png" });
}

export function canvasPngBlob(canvas: HTMLCanvasElement, timeoutMs = TO_BLOB_TIMEOUT_MS): Promise<Blob> {
  return new Promise((resolve, reject) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const fallback = () => {
      if (settled) return;
      settled = true;
      if (timer !== undefined) clearTimeout(timer);
      try {
        resolve(dataUrlToBlob(canvas));
      } catch (error) {
        reject(error);
      }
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
