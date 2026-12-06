// The painter's drawn plates (#1161): plates are the regions between the boundary lines
// drawn on the paint grid, and each plate's settings come from marks placed on the map.
// Pure helpers for PlanetPainter.tsx, kept apart so the frontend test suite can cover them.
// The backend reads the result as a plate label map (painted_world.parse_plate_image).

// A region smaller than this share of the sphere's surface (about 500,000 km2) is not a
// plate: its pixels join the plates around it. The backend keeps a plate only if it covers
// enough of its node lattice (painted_world.drawn_partition), which this comfortably clears.
export const MIN_PLATE_SHARE = 0.001;
// The backend's painted_world.MAX_PAINTED_PLATES and the plate solver's speed cap.
export const MAX_PLATES = 64;
export const MAX_PLATE_SPEED_CM_PER_YR = 15;
// A motion arrow is this many map pixels long per cm/yr.
export const ARROW_PX_PER_CM_PER_YR = 12;
// A drag shorter than this (cm/yr) is a click: it clears the plate's motion.
const MIN_ARROW_CM_PER_YR = 0.25;

export type PlateCrust = "auto" | "continental" | "oceanic";

// A mark placed on the map: it applies to whichever plate holds its point (x, y) when the
// plates are read, so it survives edits to the boundaries.
export type PlateMark =
  | { kind: "motion"; x: number; y: number; east: number; north: number }
  | { kind: "still"; x: number; y: number }
  | { kind: "crust"; x: number; y: number; crust: PlateCrust }
  | { kind: "clearMotions" };

export interface PlateMotion {
  east: number;
  north: number;
  // Where the arrow starts (a map pixel).
  x: number;
  y: number;
}

export interface PlateSettings {
  crust: PlateCrust;
  motion: PlateMotion | null;
}

// What the painter hands back (#1161): the painted land and plate boundaries as PNG data
// URLs (no boundaries: null), the plate marks, and the plates in the generate request's shape
// (null when no plates are drawn, so generation lays them out).
export interface PaintedPlanet {
  land: string;
  boundaries: string | null;
  marks: PlateMark[];
  plates: { labelsBase64: string; settings: ReturnType<typeof plateRequest> } | null;
}

export interface PlateLabels {
  // Each pixel's plate (0..count-1); all -1 when nothing is drawn.
  labels: Int32Array;
  count: number;
  // A pixel inside each plate, near its middle, for its caption.
  anchors: { x: number; y: number }[];
}

function rowWeight(row: number, height: number): number {
  return Math.cos(((row + 0.5) / height - 0.5) * Math.PI);
}

// The pixels 4-adjacent to pixel `i`, wrapping across the left and right edges (the same
// meridian), passed to `visit`.
function forEachNeighbour(i: number, width: number, height: number, visit: (j: number) => void): void {
  const row = (i / width) | 0;
  const col = i - row * width;
  visit(col === width - 1 ? i - width + 1 : i + 1);
  visit(col === 0 ? i + width - 1 : i - 1);
  if (row > 0) visit(i - width);
  if (row < height - 1) visit(i + width);
}

// The connected regions of non-line pixels, numbered in scan order; -1 on the lines.
function fillRegions(line: Uint8Array, width: number, height: number): { region: Int32Array; count: number } {
  const region = new Int32Array(width * height).fill(-1);
  const stack = new Int32Array(width * height);
  let count = 0;
  for (let start = 0; start < region.length; start++) {
    if (line[start] || region[start] >= 0) continue;
    let top = 0;
    stack[top++] = start;
    region[start] = count;
    const visit = (j: number) => {
      if (!line[j] && region[j] < 0) {
        region[j] = count;
        stack[top++] = j;
      }
    };
    while (top > 0) forEachNeighbour(stack[--top], width, height, visit);
    count++;
  }
  return { region, count };
}

// Give every -1 pixel the label of a labelled neighbour, growing breadth first from the
// labelled pixels (so each line pixel joins the nearest plate).
function growIntoGaps(labels: Int32Array, width: number, height: number): void {
  let frontier: number[] = [];
  for (let i = 0; i < labels.length; i++) if (labels[i] >= 0) frontier.push(i);
  while (frontier.length) {
    const next: number[] = [];
    for (const i of frontier) {
      forEachNeighbour(i, width, height, (j) => {
        if (labels[j] < 0) {
          labels[j] = labels[i];
          next.push(j);
        }
      });
    }
    frontier = next;
  }
}

// For each plate, the pixel nearest its centroid (a circular mean across the wrapped
// longitude).
function plateAnchors(labels: Int32Array, count: number, width: number, height: number): { x: number; y: number }[] {
  const sx = new Float64Array(count);
  const sy = new Float64Array(count);
  const sr = new Float64Array(count);
  const w = new Float64Array(count);
  for (let i = 0; i < labels.length; i++) {
    const p = labels[i];
    const row = (i / width) | 0;
    const angle = (((i - row * width) + 0.5) / width) * 2 * Math.PI;
    const weight = rowWeight(row, height);
    sx[p] += Math.cos(angle) * weight;
    sy[p] += Math.sin(angle) * weight;
    sr[p] += row * weight;
    w[p] += weight;
  }
  const best = new Float64Array(count).fill(Infinity);
  const anchors = Array.from({ length: count }, () => ({ x: 0, y: 0 }));
  const cx = Array.from({ length: count }, (_, p) => ((Math.atan2(sy[p], sx[p]) / (2 * Math.PI) + 1) % 1) * width);
  const cy = Array.from({ length: count }, (_, p) => sr[p] / Math.max(w[p], 1e-12));
  for (let i = 0; i < labels.length; i++) {
    const p = labels[i];
    const row = (i / width) | 0;
    const col = i - row * width;
    const dxRaw = Math.abs(col - cx[p]);
    const dx = Math.min(dxRaw, width - dxRaw);
    const d = dx * dx + (row - cy[p]) ** 2;
    if (d < best[p]) {
      best[p] = d;
      anchors[p] = { x: col, y: row };
    }
  }
  return anchors;
}

// The plates between the drawn lines: regions below MIN_PLATE_SHARE of the sphere's area
// join their neighbours, as do the lines themselves. A map with fewer than two plates has no
// drawn plates (count 0, every pixel -1): generation then lays the plates out itself.
export function labelPlates(line: Uint8Array, width: number, height: number): PlateLabels {
  const { region, count: regions } = fillRegions(line, width, height);
  const area = new Float64Array(regions);
  let total = 0;
  for (let row = 0; row < height; row++) {
    const weight = rowWeight(row, height);
    total += weight * width;
    for (let col = 0; col < width; col++) {
      const r = region[row * width + col];
      if (r >= 0) area[r] += weight;
    }
  }
  const renumber = new Int32Array(regions).fill(-1);
  let count = 0;
  for (let r = 0; r < regions; r++) if (area[r] >= MIN_PLATE_SHARE * total) renumber[r] = count++;
  const labels = new Int32Array(width * height).fill(-1);
  if (count < 2) return { labels, count: 0, anchors: [] };
  for (let i = 0; i < labels.length; i++) labels[i] = region[i] >= 0 ? renumber[region[i]] : -1;
  growIntoGaps(labels, width, height);
  return { labels, count, anchors: plateAnchors(labels, count, width, height) };
}

function labelAt(plates: PlateLabels, width: number, height: number, x: number, y: number): number {
  const col = ((Math.floor(x) % width) + width) % width;
  const row = Math.min(height - 1, Math.max(0, Math.floor(y)));
  return plates.labels[row * width + col];
}

// Each plate's settings from the marks, applied in order: a later mark on the same plate
// replaces an earlier one.
export function resolveSettings(plates: PlateLabels, marks: PlateMark[], width: number, height: number): PlateSettings[] {
  const settings: PlateSettings[] = Array.from({ length: plates.count }, () => ({ crust: "auto", motion: null }));
  for (const mark of marks) {
    if (mark.kind === "clearMotions") {
      for (const s of settings) s.motion = null;
      continue;
    }
    const p = labelAt(plates, width, height, mark.x, mark.y);
    if (p < 0) continue;
    if (mark.kind === "motion") settings[p].motion = { east: mark.east, north: mark.north, x: mark.x, y: mark.y };
    else if (mark.kind === "still") settings[p].motion = null;
    else settings[p].crust = mark.crust;
  }
  return settings;
}

// The motion mark for dragging from (x0, y0) to (x1, y1) on the map: east and north in
// cm/yr, ARROW_PX_PER_CM_PER_YR pixels each, capped at MAX_PLATE_SPEED_CM_PER_YR. A drag too
// short to read clears the plate's motion instead.
export function motionMark(x0: number, y0: number, x1: number, y1: number): PlateMark {
  let east = (x1 - x0) / ARROW_PX_PER_CM_PER_YR;
  let north = (y0 - y1) / ARROW_PX_PER_CM_PER_YR;
  const speed = Math.hypot(east, north);
  if (speed < MIN_ARROW_CM_PER_YR) return { kind: "still", x: x0, y: y0 };
  if (speed > MAX_PLATE_SPEED_CM_PER_YR) {
    east *= MAX_PLATE_SPEED_CM_PER_YR / speed;
    north *= MAX_PLATE_SPEED_CM_PER_YR / speed;
  }
  return { kind: "motion", x: x0, y: y0, east, north };
}

// The next crust type when a plate is clicked in the Crust step.
export function nextCrust(crust: PlateCrust): PlateCrust {
  return crust === "auto" ? "continental" : crust === "continental" ? "oceanic" : "auto";
}

// A map pixel's latitude and longitude (degrees), as the backend's paint grid reads them.
export function pixelLatLon(x: number, y: number, width: number, height: number): { lat: number; lon: number } {
  const col = ((x % width) + width) % width;
  return { lat: 90 - (Math.min(Math.max(y, 0), height) / height) * 180, lon: (col / width) * 360 - 180 };
}

// The settings in the backend's request shape (main.py PaintPlate).
export function plateRequest(settings: PlateSettings[], width: number, height: number) {
  return settings.map((s) => {
    if (!s.motion) return { crust: s.crust, motion: null };
    const { lat, lon } = pixelLatLon(s.motion.x, s.motion.y, width, height);
    return { crust: s.crust, motion: { lat_deg: lat, lon_deg: lon, east_cm_per_yr: s.motion.east, north_cm_per_yr: s.motion.north } };
  });
}
