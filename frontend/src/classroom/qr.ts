// QR code geometry for the join link (#1236), kept apart from the component that draws it.
import qrcode from "qrcode-generator";

const QUIET_ZONE = 4;

/** The QR code for `text` as SVG path data (one unit per module), or null if it is too long. */
export function qrPath(text: string): { path: string; size: number } | null {
  const qr = qrcode(0, "M");
  qr.addData(text);
  try {
    qr.make();
  } catch {
    return null;
  }
  const count = qr.getModuleCount();
  let path = "";
  for (let row = 0; row < count; row++) {
    for (let col = 0; col < count; col++) {
      if (qr.isDark(row, col)) path += `M${col + QUIET_ZONE},${row + QUIET_ZONE}h1v1h-1z`;
    }
  }
  return { path, size: count + 2 * QUIET_ZONE };
}

/** A standalone SVG file's text, for download and printing. */
export function qrSvgFile(text: string): string | null {
  const qr = qrPath(text);
  if (qr === null) return null;
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${qr.size} ${qr.size}" width="480" height="480" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/><path d="${qr.path}" fill="#000"/></svg>`;
}

/** The QR code as base64 PNG data (no `data:` prefix), drawn in the browser, or null if it is too long. */
export async function qrPngBase64(text: string): Promise<string | null> {
  const svg = qrSvgFile(text);
  if (svg === null) return null;
  const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 480;
    canvas.getContext("2d")?.drawImage(image, 0, 0, 480, 480);
    return canvas.toDataURL("image/png").split(",")[1] ?? null;
  } finally {
    URL.revokeObjectURL(url);
  }
}
