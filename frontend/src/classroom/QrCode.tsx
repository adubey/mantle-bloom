import { qrPath } from "./qr";

export function QrCode({ text }: { text: string }) {
  const qr = qrPath(text);
  if (qr === null) return <p role="alert">This link is too long for a QR code.</p>;
  return (
    <svg className="class-qr" viewBox={`0 0 ${qr.size} ${qr.size}`} role="img" aria-label="QR code for the join link" shapeRendering="crispEdges">
      <rect width="100%" height="100%" fill="#fff" />
      <path d={qr.path} fill="#000" />
    </svg>
  );
}
