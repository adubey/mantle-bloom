import { formatNumber, t } from "../i18n";

export const worlds = ["400", "800"] as const;
export type World = typeof worlds[number];
export const interval = 100;
export const lastYear = 1000;

interface Point {
  year: number;
  map: string;
  level_m: number;
  ice_km3: number;
  other_km3: number;
  ocean_km3: number;
}

interface Run {
  mean_c: number;
  points: Point[];
}

export interface Pair {
  revision: string;
  prepared: string;
  node_density: number;
  map_change_m: number;
  runs: Record<World, Run>;
}

const fields = ["level_m", "ice_km3", "other_km3", "ocean_km3"] as const;
type Field = typeof fields[number];
export type Metric = "level_m" | "ice_km3";

// Match the offline builder. Each byte stores a surface with an optional change and a run of 1 to 16 cells.
export function decodeGlobe(encoded: string, year: number, highlight = true) {
  const cols = 720, rows = 360;
  const classes = new Uint8Array(cols * rows);
  if (typeof encoded !== "string" || encoded.length > 4 * classes.length / 3) throw new Error("Invalid globe");
  const bytes = atob(encoded);
  let offset = 0;
  for (let i = 0; i < bytes.length; i++) {
    const code = bytes.charCodeAt(i);
    const end = offset + (code & 15) + 1;
    const kind = code >> 4;
    if (kind > (year === 0 ? 4 : 14) || end > classes.length) throw new Error("Invalid globe cell");
    // Groups of five retain ocean, land, ice, lake or river under each highlight.
    const surface = kind % 5;
    const change = Math.floor(kind / 5);
    classes.fill(highlight && change ? 4 + change : surface, offset, end);
    offset = end;
  }
  if (offset !== classes.length) throw new Error("Incomplete globe");
  return { cols, rows, classes };
}

function validRun(run: Run) {
  return Number.isFinite(run?.mean_c) && Array.isArray(run.points) && run.points.length === lastYear / interval + 1 &&
    run.points.every((point, i) => point?.year === i * interval && fields.every((key) =>
      Number.isFinite(point[key]) && (key === "level_m" || point[key] >= 0)));
}

export function parsePair(value: unknown): Pair {
  const pair = value as Pair;
  if (typeof pair?.revision !== "string" || !/^[a-f0-9]{40}$/.test(pair.revision) ||
      typeof pair.prepared !== "string" || !/^\d{4}-\d\d-\d\d$/.test(pair.prepared) || pair.node_density !== 4 ||
      !Number.isFinite(pair.map_change_m) || pair.map_change_m <= 0 ||
      !pair.runs || Object.keys(pair.runs).length !== 2 || !worlds.every((id) => validRun(pair.runs[id]))) {
    throw new Error("Incomplete ice and sea dataset");
  }
  const a = pair.runs["400"], b = pair.runs["800"];
  if (a.points[0].map !== b.points[0].map || fields.some((key) => a.points[0][key] !== b.points[0][key]) || b.mean_c <= a.mean_c ||
      gap(pair, lastYear).level_m < 0.1 || gap(pair, lastYear).ice_km3 >= 0) {
    throw new Error("Incompatible worlds");
  }
  for (const run of [a, b]) {
    for (const point of run.points) decodeGlobe(point.map, point.year);
  }
  return pair;
}

function difference(b: Point, a: Point) {
  return {
    level_m: b.level_m - a.level_m,
    ice_km3: b.ice_km3 - a.ice_km3,
    other_km3: b.other_km3 - a.other_km3,
    ocean_km3: b.ocean_km3 - a.ocean_km3,
  };
}

export function at(run: Run, year: number) {
  const point = run.points[year / interval];
  if (!point || point.year !== year) throw new Error("Missing model year");
  return point;
}

// Compare solved levels at matching times before rounding. The reference drifts too (#1436).
export function gap(pair: Pair, year: number) {
  return difference(at(pair.runs["800"], year), at(pair.runs["400"], year));
}

export function change(run: Run, year: number) {
  return difference(at(run, year), at(run, 0));
}

export function measurement(field: Field, value: number, signed = true) {
  const places = field === "level_m" ? 2 : 0;
  const magnitude = formatNumber(Math.abs(value), places);
  const sign = !signed || magnitude === formatNumber(0, places) ? "" : value < 0 ? "−" : "+";
  return t(field === "level_m" ? "iceSea.levelUnit" : "iceSea.volumeUnit", { n: sign + magnitude });
}

// Keep the same vertical range for both worlds even while scrubbing or showing just one.
export function chartScale(pair: Pair, metric: Metric) {
  const values = worlds.flatMap((id) => {
    const run = pair.runs[id];
    return run.points.map((p) => Math.abs(p[metric] - run.points[0][metric]));
  });
  const peak = Math.max(...values);
  const step = 10 ** (Math.floor(Math.log10(peak)) - 1);
  return Math.ceil(peak / step) * step;
}
