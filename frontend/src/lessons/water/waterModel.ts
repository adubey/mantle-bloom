// Pure helpers for the water lesson, "Where the water is" (#1220): the typed answer from the server, the
// residence time (stored volume / annual outward flow), the ranges a student estimates it in, what a row may show, and the
// comparison between today's sunlight and the guided one. No React, no fetch, no words (those live in en.json).

import { formatNumber, t } from "../i18n";

export const RESERVOIR_IDS = ["atmosphere", "ocean", "rivers", "lakes", "ice"] as const;
export type ReservoirId = (typeof RESERVOIR_IDS)[number];

// The model year is 365.25 days, the same convention the server's dataset was built with.
export const DAYS_PER_YEAR = 365.25;
export const M3_PER_KM3 = 1e9;

export type RowStatus =
  | "qualified" | "still_filling" | "still_draining" | "interval_sensitive" | "empty" | "no_outflow" | "unavailable";
const STATUSES: readonly RowStatus[] = [
  "qualified", "still_filling", "still_draining", "interval_sensitive", "empty", "no_outflow", "unavailable",
];

// What a row may show the student. Only "estimate" has a residence time; every other kind says why not, in words
// (never only by colour), and each is a different thing: a store that is still changing is not an empty one.
export type Availability = "estimate" | "filling" | "draining" | "interval" | "empty" | "no_outflow" | "unavailable";

export interface ReservoirRow {
  id: ReservoirId;
  stockM3: number | null;
  annualOutflowM3: number | null;
  // Where the outflow goes (m3/yr by path), for the breakdown step.
  components: Record<string, number>;
  status: RowStatus;
  // The server's machine-readable reason for the status.
  reason: string;
}

export interface DatasetId {
  id: string;
  schemaVersion: number;
  engineRevision: string;
  preparedDate: string;
  fingerprint: string;
}

// The planets the lesson has prepared answers for (the server's `lesson_params.WATER_PLANETS`). The first is the default.
export const WATER_PLANETS = ["earth", "made_up"] as const;
export type WaterPlanet = (typeof WATER_PLANETS)[number];
export const DEFAULT_PLANET: WaterPlanet = WATER_PLANETS[0];
const isPlanet = (value: unknown): value is WaterPlanet => WATER_PLANETS.some((planet) => planet === value);

// One prepared answer: every reservoir at one sunlight change.
export interface WaterRun {
  // The planet this answer is for: an answer for any other planet than the one asked for is refused.
  planet: WaterPlanet;
  sunlight: number;
  dataset: DatasetId;
  stops: number[];
  defaultStop: number;
  guidedStop: number;
  hydrologyYears: number;
  rows: Record<ReservoirId, ReservoirRow>;
  notModelled: string[];
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
const isNumber = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const isNonNegative = (value: unknown): value is number => isNumber(value) && value >= 0;
const isText = (value: unknown): value is string => typeof value === "string" && value.length > 0;

function incomplete(): Error {
  return new Error(t("error.incomplete"));
}

function parseRow(raw: unknown): ReservoirRow {
  if (!isObject(raw) || !RESERVOIR_IDS.includes(raw.key as ReservoirId)) throw incomplete();
  const { stock_m3: stock, annual_outflow_m3: outflow, components_m3_per_year: components, status, reason } = raw;
  if (!(stock === null || isNonNegative(stock)) || !(outflow === null || isNonNegative(outflow))) throw incomplete();
  if (!isObject(components) || !Object.values(components).every(isNonNegative)) throw incomplete();
  // The breakdown must add up to the outflow it is a breakdown of (the server checks this too; a stale cached answer might not).
  const total = Object.values(components as Record<string, number>).reduce((sum, v) => sum + v, 0);
  if (outflow !== null && Math.abs(total - (outflow as number)) > 1e-6 * Math.max(total, outflow as number, 1)) throw incomplete();
  if (!STATUSES.includes(status as RowStatus) || !isText(reason)) throw incomplete();
  return {
    id: raw.key as ReservoirId, stockM3: stock, annualOutflowM3: outflow,
    components: components as Record<string, number>, status: status as RowStatus, reason,
  };
}

function parseDataset(raw: Record<string, unknown>): DatasetId {
  const prepared = raw.prepared;
  if (
    !isText(raw.id) || !isNumber(raw.schema_version) || !isText(raw.engine_revision) || !isText(raw.fingerprint) ||
    !isObject(prepared) || !isText(prepared.date)
  ) throw incomplete();
  return {
    id: raw.id, schemaVersion: raw.schema_version, engineRevision: raw.engine_revision, preparedDate: prepared.date,
    fingerprint: raw.fingerprint,
  };
}

function parseRows(raw: unknown[]): Record<ReservoirId, ReservoirRow> {
  const rows = {} as Record<ReservoirId, ReservoirRow>;
  for (const item of raw) {
    const row = parseRow(item);
    if (rows[row.id] !== undefined) throw incomplete();
    rows[row.id] = row;
  }
  if (!RESERVOIR_IDS.every((id) => rows[id] !== undefined)) throw incomplete();
  return rows;
}

// A server answer, or an Error with the lesson's "incomplete" message. A cached or older answer may lack a field
// the page needs, so nothing is assumed.
export function parseWaterBody(body: unknown): WaterRun {
  if (!isObject(body) || !isObject(body.dataset) || !isObject(body.control) || !isObject(body.interval)) throw incomplete();
  const { control, interval } = body;
  if (
    !Array.isArray(control.allowed) || !control.allowed.every(isNumber) || !isNumber(control.default) ||
    !isNumber(control.guided_target) || !isNumber(interval.hydrology_years) || interval.hydrology_years <= 0 ||
    !isNumber(body.sunlight) || !Array.isArray(body.reservoirs) || !Array.isArray(body.not_modelled)
  ) throw incomplete();
  const stops: number[] = control.allowed;
  if (!isPlanet(body.planet) || !usableStops(stops, control.default, control.guided_target, body.sunlight) || !body.not_modelled.every(isText)) throw incomplete();
  return {
    planet: body.planet, sunlight: body.sunlight, dataset: parseDataset(body.dataset), stops: [...stops],
    defaultStop: control.default, guidedStop: control.guided_target, hydrologyYears: interval.hydrology_years,
    rows: parseRows(body.reservoirs), notModelled: [...body.not_modelled],
  };
}

// The stops are a set the selector and the comparison rely on: non-empty, no repeats, and the two the lesson names
// (today's and the guided one) are among them, as is the setting an answer is for.
function usableStops(stops: number[], today: number, guided: number, sunlight: number): boolean {
  return stops.length > 0 && new Set(stops).size === stops.length && stops.includes(today) && stops.includes(guided) && stops.includes(sunlight);
}

// Two answers belong to one run only if they came from the same dataset; a deploy in the middle of a lesson can
// swap it, and mixing the two would put numbers from different models in one table.
// The prepared stop nearest `value`, a tie going to the stop nearer today's sunlight (the smaller magnitude), as the
// server snaps. The page and the hook use it to know which answer a raw slider value will get.
export function nearestStop(value: number, stops: readonly number[]): number {
  return stops.reduce((best, stop) => {
    const gap = Math.abs(stop - value) - Math.abs(best - value);
    return gap < 0 || (gap === 0 && Math.abs(stop) < Math.abs(best)) ? stop : best;
  });
}

export function sameDataset(a: DatasetId, b: DatasetId): boolean {
  return a.id === b.id && a.schemaVersion === b.schemaVersion && a.fingerprint === b.fingerprint;
}

// --- arithmetic ---------------------------------------------------------------------------------------------

export function availability(row: ReservoirRow): Availability {
  switch (row.status) {
    case "qualified":
      // Defence in depth: a row that claims an estimate must carry numbers that can make one.
      return estimateYears(row) === null ? "unavailable" : "estimate";
    case "still_filling": return "filling";
    case "still_draining": return "draining";
    case "interval_sensitive": return "interval";
    case "empty": return "empty";
    case "no_outflow": return "no_outflow";
    default: return "unavailable";
  }
}

// The true residence time in years from the unrounded stock and outflow, or null where a quotient is not
// allowed. Only a qualified row has one, and only from finite, positive numbers.
export function estimateYears(row: ReservoirRow): number | null {
  if (row.status !== "qualified") return null;
  const { stockM3: stock, annualOutflowM3: outflow } = row;
  if (stock === null || outflow === null || !(stock > 0) || !(outflow > 0)) return null;
  const years = stock / outflow;
  return Number.isFinite(years) && years > 0 ? years : null;
}

// Keep `sig` significant figures. A residence time or a volume is a model result, and showing eight digits of it
// would claim more than the model knows.
export function roundSig(value: number, sig = 3): number {
  if (value === 0 || !Number.isFinite(value)) return value;
  const digits = sig - 1 - Math.floor(Math.log10(Math.abs(value)));
  const scale = 10 ** digits;
  return Math.round(value * scale) / scale;
}

export function formatSig(value: number, sig = 3): string {
  if (value === 0) return formatNumber(0);
  const shown = roundSig(value, sig);
  const decimals = Math.max(0, sig - 1 - Math.floor(Math.log10(Math.abs(shown))));
  return formatNumber(shown, decimals);
}

export const stockKm3 = (row: ReservoirRow): number | null => (row.stockM3 === null ? null : row.stockM3 / M3_PER_KM3);
export const flowKm3PerYear = (row: ReservoirRow): number | null =>
  row.annualOutflowM3 === null ? null : row.annualOutflowM3 / M3_PER_KM3;

export type TimeUnit = "days" | "years";
export interface Residence {
  value: number;
  unit: TimeUnit;
}

// How a time is shown: days to a tenth when it is under a year (the atmosphere's time is a few days, and a tenth
// of a day is the precision the dataset's convergence rules were written for), else years to three figures.
export function displayResidence(years: number): Residence {
  if (years < 1) {
    const days = years * DAYS_PER_YEAR;
    // A time under a twentieth of a day keeps two figures, so a real quotient is never shown as zero.
    return { value: days < 0.05 ? roundSig(days, 2) : Math.round(days * 10) / 10, unit: "days" };
  }
  return { value: roundSig(years, 3), unit: "years" };
}

const inYears = (r: Residence): number => (r.unit === "days" ? r.value / DAYS_PER_YEAR : r.value);

export function formatResidence(r: Residence): string {
  if (r.unit === "years") return formatSig(r.value, 3);
  return r.value >= 0.1 ? formatNumber(r.value, 1, 1) : formatSig(r.value, 2);
}

// The row's displayed time, or null where there is none.
export function residenceOf(row: ReservoirRow): Residence | null {
  const years = estimateYears(row);
  return years === null ? null : displayResidence(years);
}

// The paths a reservoir's water leaves by, biggest first, each with its share of the total. Like every percentage on the
// page, the shares are worked from the amounts as shown (three figures), so a student who does the sum gets the same answer.
export function sharesOf(components: Record<string, number>): { key: string; value: number; share: number }[] {
  // Ordered by the unrounded amounts, so two paths that show the same figure still come biggest first.
  const parts = Object.entries(components).filter(([, value]) => value > 0).sort(([, a], [, b]) => b - a)
    .map(([key, value]) => ({ key, value: roundSig(value) }));
  const total = parts.reduce((sum, part) => sum + part.value, 0);
  return parts.map((part) => ({ ...part, share: part.value / total }));
}

export type Direction = "longer" | "shorter" | "same";

// Which way the time moved, at the precision the student sees. A change smaller than the display's last digit is
// "same", whatever the unrounded numbers say, so the page never tells a student a difference they cannot see.
export function compareDisplayed(before: Residence, after: Residence): Direction {
  if (before.unit === after.unit && before.value === after.value) return "same";
  const a = inYears(before);
  const b = inYears(after);
  return b > a ? "longer" : b < a ? "shorter" : "same";
}

// --- the student's estimate of how long water stays: one of five ranges, not a number ---------------------------------
// A student who has to divide and convert units is practising arithmetic, not Earth science (and a box that wants a number
// in days for one reservoir and in years for the next is easy to get stuck on), so the estimate is a range of times.

export const RANGE_IDS = ["days", "years", "decades", "centuries", "millennia"] as const;
export type RangeId = (typeof RANGE_IDS)[number];

// Where each range ends, in years; the last has no end. A time exactly on a limit belongs to the longer range.
const RANGE_END_YEARS: Record<Exclude<RangeId, "millennia">, number> = { days: 0.1, years: 10, decades: 100, centuries: 1000 };

export function rangeOfYears(years: number): RangeId {
  return RANGE_IDS.find((id) => id !== "millennia" && years < RANGE_END_YEARS[id]) ?? "millennia";
}

// The range the model's time for a row falls in, as shown, or null where the row has no time.
export function rangeOf(row: ReservoirRow): RangeId | null {
  const shown = residenceOf(row);
  return shown === null ? null : rangeOfYears(inYears(shown));
}

// How a picked range compares with the model's: the same range, the next one either side, or further off. Feedback only:
// the lesson never makes a right pick a condition of going on. Null where the row has no time to compare with.
export type RangeMatch = "right" | "near" | "far";
export function judgeRange(picked: RangeId, row: ReservoirRow): RangeMatch | null {
  const truth = rangeOf(row);
  if (truth === null) return null;
  const gap = Math.abs(RANGE_IDS.indexOf(picked) - RANGE_IDS.indexOf(truth));
  return gap === 0 ? "right" : gap === 1 ? "near" : "far";
}

export const isRange = (value: unknown): value is RangeId => RANGE_IDS.some((id) => id === value);

// How much `after` differs from `before`, in percent, or null where that is not defined (no number, or nothing to
// measure against).
export function percentChange(before: number | null, after: number | null): number | null {
  if (before === null || after === null || !(before > 0)) return null;
  return (100 * (after - before)) / before;
}

// --- how big the change is ----------------------------------------------------------------------------------

// The sizes a student can predict for the change in the ocean's time, smallest first. A size starts at its lower bound:
// exactly 10% is "10% to 25%".
export const SIZE_IDS = ["under5", "from5", "from10", "over25"] as const;
export type SizeId = (typeof SIZE_IDS)[number];
const SIZE_LOWER_PERCENT: Record<SizeId, number> = { under5: 0, from5: 5, from10: 10, over25: 25 };

// Judged at the one decimal the page shows, so a change printed as "5.0%" is never called less than 5%.
export const sizeOfChange = (percent: number): SizeId => {
  const shown = Math.round(Math.abs(percent) * 10) / 10;
  return [...SIZE_IDS].reverse().find((id) => shown >= SIZE_LOWER_PERCENT[id]) ?? "under5";
};

// The percent by which a row's time differs between two settings, worked from the two times as shown (2,610 to 2,180
// years is 16.5% shorter, whatever the unrounded quotients say); null where either has no time.
export function timeChangePercent(before: WaterRun, after: WaterRun, id: ReservoirId): number | null {
  const a = residenceOf(before.rows[id]);
  const b = residenceOf(after.rows[id]);
  return a && b ? percentChange(inYears(a), inYears(b)) : null;
}

// The same for two amounts shown to three figures (stored water, water leaving each year).
export const shownChangePercent = (before: number | null, after: number | null): number | null =>
  percentChange(before === null ? null : roundSig(before), after === null ? null : roundSig(after));

// --- gates and the comparison -------------------------------------------------------------------------------

export function estimateIds(run: WaterRun): ReservoirId[] {
  return RESERVOIR_IDS.filter((id) => availability(run.rows[id]) === "estimate");
}

// True when every row that has an estimate has a range picked, except the worked example, which the lesson works for the
// student. The pick need not be right (the page shows the model's beside it), so a student who guesses wrong can still go
// on and see the difference. A pick for a row with no estimate is ignored.
export function picksMade(run: WaterRun, picks: Partial<Record<ReservoirId, RangeId>>, exampleId?: ReservoirId): boolean {
  const required = estimateIds(run).filter((id) => id !== exampleId);
  return required.length > 0 && required.every((id) => isRange(picks[id]));
}

export interface ComparisonRow {
  id: ReservoirId;
  baseline: Residence | null;
  guided: Residence | null;
  // Null unless both settings have an estimate.
  direction: Direction | null;
  baselineStatus: RowStatus;
  guidedStatus: RowStatus;
}

// The guided comparison as plain values, so it does not change when the student later explores another setting.
export function buildComparison(baseline: WaterRun, guided: WaterRun): ComparisonRow[] {
  return RESERVOIR_IDS.map((id) => {
    const before = residenceOf(baseline.rows[id]);
    const after = residenceOf(guided.rows[id]);
    return {
      id, baseline: before, guided: after, direction: before && after ? compareDisplayed(before, after) : null,
      baselineStatus: baseline.rows[id].status, guidedStatus: guided.rows[id].status,
    };
  });
}

// The guided prediction is about one reservoir (the ocean): did the student call the direction the model shows?
// Null while that reservoir has no estimate at both settings.
export function predictionOutcome(predicted: Direction, comparison: ComparisonRow[], id: ReservoirId = "ocean"): boolean | null {
  const row = comparison.find((r) => r.id === id);
  return row?.direction ? row.direction === predicted : null;
}
