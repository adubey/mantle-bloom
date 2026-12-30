// Renders the two still pictures of the water lesson's planets (#1220) that the opening screen shows beside the choice of planet:
// the committed dataset's map, painted by the lesson's own paintGlobe at the view the lesson opens on, written as PNG files into
// frontend/public/water-lesson/. Rerun it whenever a dataset is rebuilt:
//
//   cd frontend && node --import tsx ../bin/debug/render_water_planets.ts
//
// (the pictures are checked in, so the page loads them as ordinary files and the lesson needs no extra request to a server).

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { parseArgs } from "node:util";
import { pathToFileURL } from "node:url";
import { deflateSync } from "node:zlib";
import { rotationForCenter } from "../../frontend/src/rotation";
import { bestViewCentre, paintGlobe, parseMapBody } from "../../frontend/src/lessons/water/mapModel";

const SIZE = 280;
const { values } = parseArgs({ options: {
  planet: { type: "string" }, "data-dir": { type: "string" }, "out-dir": { type: "string" },
} });
const directory = (path: string | undefined, fallback: string) =>
  path ? pathToFileURL(resolve(path) + "/") : new URL(fallback, import.meta.url);
const OUT = directory(values["out-dir"], "../../frontend/public/water-lesson/");
const DATA = directory(values["data-dir"], "../../backend/app/data/");
const FILES = { earth: "water_lesson.json", made_up: "water_lesson_made_up.json" } as const;

const crcTable = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});
function crc32(bytes: Uint8Array): number {
  let c = 0xffffffff;
  for (const b of bytes) c = crcTable[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}
function chunk(type: string, data: Uint8Array): Buffer {
  const body = Buffer.concat([Buffer.from(type, "ascii"), data]);
  const out = Buffer.alloc(8 + data.length + 4);
  out.writeUInt32BE(data.length, 0);
  body.copy(out, 4);
  out.writeUInt32BE(crc32(body), 4 + body.length);
  return out;
}
function png(rgba: Uint8ClampedArray, size: number): Buffer {
  const header = Buffer.alloc(13);
  header.writeUInt32BE(size, 0);
  header.writeUInt32BE(size, 4);
  header.set([8, 6, 0, 0, 0], 8); // 8 bits, RGBA, no interlace
  const rows = Buffer.alloc((size * 4 + 1) * size);
  for (let y = 0; y < size; y++) {
    rows[y * (size * 4 + 1)] = 0; // filter: none
    Buffer.from(rgba.buffer, rgba.byteOffset + y * size * 4, size * 4).copy(rows, y * (size * 4 + 1) + 1);
  }
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", header), chunk("IDAT", deflateSync(rows, { level: 9 })), chunk("IEND", Buffer.alloc(0))]);
}

if (values.planet && !Object.hasOwn(FILES, values.planet)) throw new Error("Unknown water planet");
mkdirSync(OUT, { recursive: true });
for (const [planet, file] of Object.entries(FILES)) {
  if (values.planet && planet !== values.planet) continue;
  const data = JSON.parse(readFileSync(new URL(file, DATA), "utf8"));
  if (data.planet !== planet) throw new Error(`${file}: wrong planet`);
  const map = parseMapBody({ dataset: { fingerprint: data.fingerprints.content }, planet: data.planet, map: data.map });
  if (!map) throw new Error(`${file}: the committed map does not parse`);
  const [lat, lon] = bestViewCentre(map);
  const pixels = paintGlobe(map, { size: SIZE, projection: "globe", rotation: rotationForCenter((lat * Math.PI) / 180, (lon * Math.PI) / 180), selected: null });
  const bytes = png(pixels, SIZE);
  writeFileSync(new URL(`planet-${planet.replace("_", "-")}.png`, OUT), bytes);
  console.log(`${planet}: ${bytes.length} bytes, centred on ${lat}, ${lon}`);
}
