// The water lesson's planet (#1220): the prepared map the server hands out, and the pure functions that read and paint it.
// The map is a class raster plus a few features (see backend/app/lesson_water_map_format.py). Nothing here draws to a
// canvas or touches the page, so every rule can be tested in the node runner; WaterMap.tsx is the thin layer over it.

import type { Projection } from "../../api";
import { getRenderTransform, latLonToXyz, matApply, matTranspose, unproject, type Mat3, type Vec3 } from "../../rotation";
import type { ReservoirId } from "./waterModel";

export const CLASS_OCEAN = 0;
export const CLASS_LAND = 1;
export const CLASS_ICE = 2;
export const CLASS_FIRST_LAKE = 3;
export const OUTSIDE = 255; // a pixel off the globe's silhouette
const RIVER_UNIT_DEG = 0.1;
const DEG = Math.PI / 180;

// How near a click must be to a river's course to pick it, on the sphere. A river is a thin line, so the target is wider.
export const RIVER_PICK_RAD = 0.03;
// How many of the largest lakes and rivers the keyboard steps through; the rest are reachable by clicking.
export const KEYBOARD_LAKES = 10;
export const KEYBOARD_RIVERS = 20;

export type MouthKind = "ocean" | "lake" | "other";

export interface MapLake { lat: number; lon: number; areaKm2: number; volumeKm3: number; maxDepthM: number }
export interface MapRiver { lengthKm: number; mouth: MouthKind; segments: [Vec3, Vec3][] }

export interface WaterMapData {
  fingerprint: string;
  planet: string;
  cols: number;
  rows: number;
  classes: Uint8Array;
  lakes: MapLake[];
  otherLakesKm3: number;
  ice: { areaKm2: number; meanThicknessM: number; maxThicknessM: number; waterKm3: number };
  oceanAreaKm2: number;
  rivers: MapRiver[];
  // Each river's mouth discharge (m3/s) at every prepared stop, in the order of `rivers`.
  flows: Record<number, number[]>;
}

export type Feature =
  | { kind: "ocean" }
  | { kind: "ice" }
  | { kind: "lake"; index: number }
  | { kind: "river"; index: number };

// The ice and sea lesson shares the projection without the water lesson's inspector metadata.
export type GlobeRaster = Pick<WaterMapData, "cols" | "rows" | "classes">;

type Raw = Record<string, unknown>;
const isObject = (v: unknown): v is Raw => typeof v === "object" && v !== null && !Array.isArray(v);
const isNumber = (v: unknown): v is number => typeof v === "number" && Number.isFinite(v);
const isNonNegative = (v: unknown): v is number => isNumber(v) && v >= 0;
const isWhole = (v: unknown): v is number => Number.isInteger(v);

// A tenth of a degree pair to a point on the unit sphere.
const tenthsToXyz = (lon: number, lat: number): Vec3 => latLonToXyz(lat * RIVER_UNIT_DEG * DEG, lon * RIVER_UNIT_DEG * DEG);

function decodeRaster(raw: unknown, cols: number, rows: number, lakeCount: number): Uint8Array | null {
  if (!Array.isArray(raw) || raw.length !== rows) return null;
  const out = new Uint8Array(cols * rows);
  const highest = Math.max(CLASS_ICE, CLASS_FIRST_LAKE + lakeCount - 1);
  for (let row = 0; row < rows; row++) {
    const runs: unknown = raw[row];
    if (!Array.isArray(runs) || runs.length === 0 || runs.length % 2 !== 0) return null;
    let col = 0;
    for (let i = 0; i < runs.length; i += 2) {
      const value: unknown = runs[i];
      const length: unknown = runs[i + 1];
      if (!isWhole(value) || (value as number) < 0 || (value as number) > highest || !isWhole(length) || (length as number) <= 0) return null;
      if (col + (length as number) > cols) return null;
      out.fill(value as number, row * cols + col, row * cols + col + (length as number));
      col += length as number;
    }
    if (col !== cols) return null;
  }
  return out;
}

function parseLakes(raw: unknown): MapLake[] | null {
  if (!Array.isArray(raw)) return null;
  const lakes: MapLake[] = [];
  for (const item of raw) {
    if (!isObject(item) || !isNonNegative(item.area_km2) || !isNonNegative(item.volume_km3) || !isNonNegative(item.max_depth_m)) return null;
    if (!isNumber(item.lat) || !isNumber(item.lon) || Math.abs(item.lat) > 90 || Math.abs(item.lon) > 180) return null;
    lakes.push({ lat: item.lat, lon: item.lon, areaKm2: item.area_km2, volumeKm3: item.volume_km3, maxDepthM: item.max_depth_m });
  }
  return lakes;
}

function parseRivers(raw: unknown): MapRiver[] | null {
  if (!Array.isArray(raw)) return null;
  const rivers: MapRiver[] = [];
  for (const item of raw) {
    if (!isObject(item) || !isNonNegative(item.length_km) || !Array.isArray(item.segments) || item.segments.length === 0) return null;
    if (item.mouth !== "ocean" && item.mouth !== "lake" && item.mouth !== "other") return null;
    const segments: [Vec3, Vec3][] = [];
    for (const segment of item.segments) {
      if (!Array.isArray(segment) || segment.length !== 4 || !segment.every(isWhole)) return null;
      segments.push([tenthsToXyz(segment[0], segment[1]), tenthsToXyz(segment[2], segment[3])]);
    }
    rivers.push({ lengthKm: item.length_km, mouth: item.mouth, segments });
  }
  return rivers;
}

function parseIce(raw: unknown): WaterMapData["ice"] | null {
  if (!isObject(raw) || !isNonNegative(raw.area_km2) || !isNonNegative(raw.mean_thickness_m) || !isNonNegative(raw.max_thickness_m) || !isNonNegative(raw.water_km3)) return null;
  return { areaKm2: raw.area_km2, meanThicknessM: raw.mean_thickness_m, maxThicknessM: raw.max_thickness_m, waterKm3: raw.water_km3 };
}

function parseFlows(raw: unknown, riverCount: number): Record<number, number[]> | null {
  if (!isObject(raw)) return null;
  const flows: Record<number, number[]> = {};
  for (const [stop, values] of Object.entries(raw)) {
    if (!Number.isInteger(Number(stop)) || !Array.isArray(values) || values.length !== riverCount || !values.every(isNonNegative)) return null;
    flows[Number(stop)] = values;
  }
  return Object.keys(flows).length > 0 ? flows : null;
}

// The map from the server's answer, or null when it is missing anything the page draws or says. A null map is a map the
// page does without; it never shows part of one.
export function parseMapBody(body: unknown): WaterMapData | null {
  if (!isObject(body) || !isObject(body.dataset) || !isObject(body.map) || typeof body.planet !== "string") return null;
  const fingerprint = body.dataset.fingerprint;
  const map = body.map;
  const lakes = parseLakes(map.lakes);
  const rivers = parseRivers(map.rivers);
  if (typeof fingerprint !== "string" || !lakes || !rivers || map.version !== 1 || !isWhole(map.cols) || !isWhole(map.row_count)) return null;
  const classes = decodeRaster(map.rows, map.cols, map.row_count, lakes.length);
  const flows = parseFlows(map.river_flow_m3_s, rivers.length);
  const ice = parseIce(map.ice);
  const ocean = map.ocean;
  if (!classes || !flows || !ice || !isNonNegative(map.other_lakes_km3) || !isObject(ocean) || !isNonNegative(ocean.area_km2)) return null;
  return {
    fingerprint, planet: body.planet, cols: map.cols, rows: map.row_count, classes, lakes, otherLakesKm3: map.other_lakes_km3,
    ice, oceanAreaKm2: ocean.area_km2, rivers, flows,
  };
}

// --- reading the raster ---------------------------------------------------------------------------------------------

// The class of the cell holding a point on the sphere (latitude and longitude in degrees, longitude wrapping).
export function classAt(map: GlobeRaster, latDeg: number, lonDeg: number): number {
  const row = Math.min(map.rows - 1, Math.max(0, Math.floor((90 - latDeg) / (180 / map.rows))));
  const wrapped = ((((lonDeg + 180) % 360) + 360) % 360);
  const col = Math.min(map.cols - 1, Math.floor(wrapped / (360 / map.cols)));
  return map.classes[row * map.cols + col];
}

// Where the planet first opens: the centre, on a coarse lattice of candidates, of the hemisphere with the most dry land,
// lake and ice (area-weighted), so every planet opens on its own continents and not on its widest ocean. Ties keep the
// first candidate, so the answer is the same every time.
export function bestViewCentre(map: WaterMapData): [number, number] {
  const samples: { xyz: Vec3; weight: number }[] = [];
  for (let lat = -87; lat <= 87; lat += 6) {
    for (let lon = -177; lon <= 177; lon += 6) {
      if (classAt(map, lat, lon) !== CLASS_OCEAN) samples.push({ xyz: latLonToXyz(lat * DEG, lon * DEG), weight: Math.cos(lat * DEG) });
    }
  }
  let best: [number, number] = [0, 0];
  let bestScore = -1;
  for (let lat = -60; lat <= 60; lat += 30) {
    for (let lon = -180; lon < 180; lon += 30) {
      const centre = latLonToXyz(lat * DEG, lon * DEG);
      let score = 0;
      for (const { xyz, weight } of samples) {
        if (centre[0] * xyz[0] + centre[1] * xyz[1] + centre[2] * xyz[2] > 0) score += weight;
      }
      if (score > bestScore) { bestScore = score; best = [lat, lon]; }
    }
  }
  return best;
}

function classAtXyz(map: GlobeRaster, [x, y, z]: Vec3): number {
  return classAt(map, Math.asin(Math.min(1, Math.max(-1, z))) / DEG, Math.atan2(y, x) / DEG);
}

export function featureOfClass(map: WaterMapData, cell: number): Feature | null {
  if (cell === CLASS_OCEAN) return { kind: "ocean" };
  if (cell === CLASS_ICE) return { kind: "ice" };
  if (cell >= CLASS_FIRST_LAKE && cell - CLASS_FIRST_LAKE < map.lakes.length) return { kind: "lake", index: cell - CLASS_FIRST_LAKE };
  return null;
}

export const reservoirOf = (feature: Feature): ReservoirId =>
  feature.kind === "ocean" ? "ocean" : feature.kind === "ice" ? "ice" : feature.kind === "lake" ? "lakes" : "rivers";

// The feature a reservoir's table row stands for when the student selects the row: the biggest lake or river, else the one
// body of ocean or ice. The air has no place on the map.
export function defaultFeature(map: WaterMapData, reservoir: ReservoirId | null): Feature | null {
  switch (reservoir) {
    case "ocean": return { kind: "ocean" };
    case "ice": return map.ice.areaKm2 > 0 ? { kind: "ice" } : null;
    case "lakes": return map.lakes.length > 0 ? { kind: "lake", index: 0 } : null;
    case "rivers": return map.rivers.length > 0 ? { kind: "river", index: 0 } : null;
    default: return null;
  }
}

// The order the keyboard steps through: the ocean and the ice (if the planet has any), then the biggest lakes, then the biggest rivers.
export function featureOrder(map: WaterMapData): Feature[] {
  const order: Feature[] = [{ kind: "ocean" }];
  if (map.ice.areaKm2 > 0) order.push({ kind: "ice" });
  for (let i = 0; i < Math.min(KEYBOARD_LAKES, map.lakes.length); i++) order.push({ kind: "lake", index: i });
  for (let i = 0; i < Math.min(KEYBOARD_RIVERS, map.rivers.length); i++) order.push({ kind: "river", index: i });
  return order;
}

export const sameFeature = (a: Feature | null, b: Feature | null): boolean =>
  a === b || (a !== null && b !== null && a.kind === b.kind && (a.kind === "lake" || a.kind === "river" ? a.index === (b as typeof a).index : true));

// The feature after (or before) `current` in the keyboard order, wrapping; the first (or last) when nothing is selected or the
// selection is not in the order (a lake further down the list than the keyboard goes).
export function stepFeature(map: WaterMapData, current: Feature | null, backwards: boolean): Feature {
  const order = featureOrder(map);
  const at = order.findIndex((f) => sameFeature(f, current));
  const next = at === -1 ? (backwards ? order.length - 1 : 0) : (at + (backwards ? -1 : 1) + order.length) % order.length;
  return order[next];
}

// --- picking --------------------------------------------------------------------------------------------------------

// The angle on the sphere from a point to the segment a-b: the point's angle to the nearest point of the chord, put back on
// the sphere. A segment is a short hop (about half a degree), so the chord is as good as the great circle.
function angleToSegment(p: Vec3, a: Vec3, b: Vec3): number {
  const d: Vec3 = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
  const length2 = d[0] * d[0] + d[1] * d[1] + d[2] * d[2];
  const t = length2 === 0 ? 0 : Math.min(1, Math.max(0, ((p[0] - a[0]) * d[0] + (p[1] - a[1]) * d[1] + (p[2] - a[2]) * d[2]) / length2));
  const q: Vec3 = [a[0] + t * d[0], a[1] + t * d[1], a[2] + t * d[2]];
  const norm = Math.hypot(q[0], q[1], q[2]) || 1;
  return Math.acos(Math.min(1, (p[0] * q[0] + p[1] * q[1] + p[2] * q[2]) / norm));
}

// What is at a point on the sphere (degrees): a river if the point is on or beside one (a river is drawn over the land and
// lakes it crosses, so it wins), else the ocean, a lake or the ice, else bare land, which is nothing the lesson counts.
export function pickFeature(map: WaterMapData, latDeg: number, lonDeg: number, toleranceRad: number = RIVER_PICK_RAD): Feature | null {
  const p = latLonToXyz(latDeg * DEG, lonDeg * DEG);
  let best = -1;
  let bestAngle = toleranceRad;
  map.rivers.forEach((river, index) => {
    for (const [a, b] of river.segments) {
      const angle = angleToSegment(p, a, b);
      if (angle <= bestAngle) { best = index; bestAngle = angle; }
    }
  });
  if (best >= 0) return { kind: "river", index: best };
  return featureOfClass(map, classAt(map, latDeg, lonDeg));
}

// --- painting -------------------------------------------------------------------------------------------------------

type Rgb = [number, number, number];
export const OCEAN_RGB: Rgb = [28, 78, 150];
export const LAND_RGB: Rgb = [92, 112, 74];
export const ICE_RGB: Rgb = [238, 243, 248];
export const LAKE_RGB: Rgb = [96, 214, 224];
export const COAST_RGB: Rgb = [222, 226, 214];
const BRIGHTEN = 70;
export const LIT_LAKE_RGB = LAKE_RGB.map((v) => Math.min(255, v + BRIGHTEN)) as Rgb;
// Lit lakes are drawn this many pixels wider than their cells: most are only a few pixels across. A single lake the student
// picked is spread further, or it could not be found.
const LAKE_GROW_PX = 1;
const PICKED_LAKE_GROW_PX = 3;
// What is not selected is darkened to this share of its colour while something is, so the selection stands out whatever its own colour is
// (brightening white ice, or a thin river, would show nothing).
export const DIM = 0.55;

// Whether a raster cell belongs to the selection: one feature, or with `whole` every feature of its kind (all the lakes). Rivers are
// strokes drawn over the raster, so no cell is a river's.
function cellMatches(cell: number, selected: Feature | null, whole: boolean): boolean {
  // OUTSIDE is a high code, so without this every pixel off the globe would count as a lake.
  if (selected === null || cell === OUTSIDE) return false;
  if (selected.kind === "ocean") return cell === CLASS_OCEAN;
  if (selected.kind === "ice") return cell === CLASS_ICE;
  if (selected.kind === "lake") return whole ? cell >= CLASS_FIRST_LAKE : cell === CLASS_FIRST_LAKE + selected.index;
  return false;
}

function colourOf(cell: number): Rgb {
  if (cell === CLASS_OCEAN) return OCEAN_RGB;
  if (cell === CLASS_ICE) return ICE_RGB;
  return cell === CLASS_LAND ? LAND_RGB : LAKE_RGB;
}

export interface PaintOptions {
  size: number;
  projection: Projection;
  rotation: Mat3;
  selected: Feature | null;
  // The selection is the whole reservoir (every lake, every river), not the one feature named by `selected`.
  whole?: boolean;
  // The class under every pixel, if the caller already has it (see classGrid); else it is worked out here.
  cells?: Uint8Array;
}

// The class of the raster cell under each pixel of a size x size picture of the planet (OUTSIDE off the globe).
export function classGrid(map: GlobeRaster, size: number, projection: Projection, rotation: Mat3): Uint8Array {
  const transform = getRenderTransform(projection, size, size);
  const inverse = matTranspose(rotation);
  const cells = new Uint8Array(size * size).fill(OUTSIDE);
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      const onGlobe = unproject(projection, (px + 0.5 - transform.offsetX) / transform.scale, -(py + 0.5 - transform.offsetY) / transform.scale);
      if (!onGlobe) continue;
      cells[py * size + px] = classAtXyz(map, matApply(inverse, latLonToXyz(onGlobe[0], onGlobe[1])));
    }
  }
  return cells;
}

// The planet as RGBA pixels (a size x size square): each pixel on the globe takes the class of the raster cell under it,
// the coast is a light line where ocean meets anything else, and the selection's cells are brightened while everything else is dimmed. Pixels off the
// globe stay transparent. The rivers are stroked over this by the page, because they are thinner than a cell.
export function paintGlobe(map: WaterMapData, { size, projection, rotation, selected, whole = false, cells = classGrid(map, size, projection, rotation) }: PaintOptions): Uint8ClampedArray<ArrayBuffer> {
  const pixels = new Uint8ClampedArray(size * size * 4);
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      const index = py * size + px;
      const cell = cells[index];
      if (cell === OUTSIDE) continue;
      const right = px + 1 < size ? cells[index + 1] : cell;
      const below = py + 1 < size ? cells[index + size] : cell;
      // `right` and `below` fall back to the pixel itself at the canvas edge, so the test never reads the next row or past the array.
      const ocean = cell === CLASS_OCEAN;
      const coast = (right !== OUTSIDE && (right === CLASS_OCEAN) !== ocean) || (below !== OUTSIDE && (below === CLASS_OCEAN) !== ocean);
      const colour = coast ? COAST_RGB : colourOf(cell);
      const matched = cellMatches(cell, selected, whole);
      const lift = matched ? BRIGHTEN : 0;
      const keep = selected === null || matched ? 1 : DIM;
      pixels.set([colour[0] * keep + lift, colour[1] * keep + lift, colour[2] * keep + lift, 255], index * 4);
    }
  }
  if (selected?.kind === "lake") growLakes(pixels, cells, size, selected, whole);
  return pixels;
}

// Spread each lit lake's colour over the pixels around it, staying on the globe.
function growLakes(pixels: Uint8ClampedArray, cells: Uint8Array, size: number, selected: Feature, whole: boolean): void {
  const grow = whole ? LAKE_GROW_PX : PICKED_LAKE_GROW_PX;
  for (let index = 0; index < cells.length; index++) {
    if (!cellMatches(cells[index], selected, whole)) continue;
    const px = index % size;
    const py = (index - px) / size;
    for (let y = Math.max(0, py - grow); y <= Math.min(size - 1, py + grow); y++) {
      for (let x = Math.max(0, px - grow); x <= Math.min(size - 1, px + grow); x++) {
        const near = y * size + x;
        if (cells[near] !== OUTSIDE) pixels.set([...LIT_LAKE_RGB, 255], near * 4);
      }
    }
  }
}

// A river's line width (as a multiple of the page's base line width) at one stop: the square root of its share of the biggest
// flow of any river at any stop, so one scale holds across rivers and as the sunlight changes and a dry stop reads thinner, never invisible.
export function riverWeights(map: WaterMapData, stop: number): number[] {
  const flows = map.flows[stop];
  if (!flows) return map.rivers.map(() => 1);
  const biggest = Math.max(1e-9, ...Object.values(map.flows).flat());
  return flows.map((flow) => 1 + 3 * Math.sqrt(Math.max(0, flow) / biggest));
}

// The mouth discharge of a river at a stop, or null if the map has no such stop.
export function riverFlow(map: WaterMapData, stop: number, index: number): number | null {
  const flows = map.flows[stop];
  return flows && index < flows.length ? flows[index] : null;
}

export function lakeCentre(lake: MapLake): Vec3 {
  return latLonToXyz(lake.lat * DEG, lake.lon * DEG);
}
