// Pure types, geometry, drop tracing, rounding, and prediction logic for the watershed lesson (#1223).

export type GuidedOutletId = "icy" | "lakes" | "dry";
export type RainStop = 50 | 100 | 150 | 200;
export type BudgetBucket = "in" | "out" | "stay";
export type BudgetTermId = "rain" | "snow" | "evap" | "river" | "lakes" | "glaciers";
export type FlowGuessId = "all_double" | "flows_double_lakes_same" | "lakes_absorb";
export type GlacierGuessId = "more" | "same" | "less";
export type BasinNullReason = "no_river" | "ice";

export const BASE_RAIN: RainStop = 100;
export const DOUBLE_RAIN: RainStop = 200;
export const WORLD_SIZE_KM = 1000;

export interface WatershedBudget {
  areaKm2: number;
  rainKm3Yr: number;
  snowKm3Yr: number;
  precipKm3Yr: number;
  evapKm3Yr: number;
  riverKm3Yr: number;
  riverM3S: number;
  lakeKm3: number;
  glacierWaterKm3: number;
  residualRel: number;
}

export interface WatershedOutlet {
  row: number;
  col: number;
  eastKm: number;
  northKm: number;
  guidedId: GuidedOutletId | null;
}

export interface WatershedBasin {
  outlet: WatershedOutlet | null;
  reason: BasinNullReason | null;
  overlayUrl: string | null;
  budgets: Record<string, WatershedBudget> | null;
}

export interface GuidedOutletEntry {
  id: GuidedOutletId;
  row: number;
  col: number;
  eastKm: number;
  northKm: number;
  basin: WatershedBasin;
}

export interface WatershedStageMaps {
  dry: string;
  rain: string;
  lakes: string;
  snow: string;
}

export interface WatershedLand {
  n: number;
  dxKm: number;
  rainStops: number[];
  maps: Record<string, string>;
  stageMaps: WatershedStageMaps;
  flowDir: Uint8Array;
  guidedOutlets: GuidedOutletEntry[];
}

export interface DropTrace {
  startRow: number;
  startCol: number;
  path: Array<[number, number]>;
  reachesOutlet: boolean;
}

// D8 receiver offsets matching range_model.FLOW_OFFSETS: (dRow, dCol).
export const FLOW_OFFSETS: readonly (readonly [number, number])[] = [
  [0, 1], [1, 1], [1, 0], [1, -1], [0, -1], [-1, -1], [-1, 0], [-1, 1],
];

export const TERM_ANSWER: Record<BudgetTermId, BudgetBucket> = {
  rain: "in",
  snow: "in",
  evap: "out",
  river: "out",
  lakes: "stay",
  glaciers: "stay",
};

// Order the student builds the water budget in Step 3 (#1223):
// Rain -> River outflow -> Lakes -> Evaporation -> Snow -> Glacier.
export const BUDGET_TERMS: readonly BudgetTermId[] = ["rain", "river", "lakes", "evap", "snow", "glaciers"];

export function coordToRowCol(eastKm: number, northKm: number, n: number, dxKm: number): [number, number] {
  const col = Math.min(Math.max(Math.floor(eastKm / dxKm), 0), n - 1);
  const row = Math.min(Math.max(Math.floor(northKm / dxKm), 0), n - 1);
  return [row, col];
}

// Map image is north-up (row 0 is south = bottom edge of image), so convert between image fractions and grid rows.
export function fracToCoord(fx: number, fy: number): [number, number] {
  const clampedX = Math.min(Math.max(fx, 0), 1);
  const clampedY = Math.min(Math.max(fy, 0), 1);
  return [clampedX * WORLD_SIZE_KM, (1 - clampedY) * WORLD_SIZE_KM];
}

export function rowColToSvg(row: number, col: number, n: number): [number, number] {
  return [(col + 0.5) / n * 100, (n - 0.5 - row) / n * 100];
}

export function traceDrop(
  flowDir: Uint8Array,
  n: number,
  startRow: number,
  startCol: number,
  outletRow: number,
  outletCol: number,
): DropTrace {
  const path: Array<[number, number]> = [[startRow, startCol]];
  let r = startRow;
  let c = startCol;
  const maxSteps = n * n;
  for (let step = 0; step < maxSteps; step++) {
    if (r === outletRow && c === outletCol) {
      return { startRow, startCol, path, reachesOutlet: true };
    }
    const d = flowDir[r * n + c];
    if (d >= 8) break;
    const [dr, dc] = FLOW_OFFSETS[d];
    const nr = r + dr;
    const nc = c + dc;
    if (nr < 0 || nr >= n || nc < 0 || nc >= n) break;
    r = nr;
    c = nc;
    path.push([r, c]);
  }
  return { startRow, startCol, path, reachesOutlet: false };
}

export function findDemoDrop(
  flowDir: Uint8Array,
  n: number,
  outletRow: number,
  outletCol: number,
  wantInside: boolean,
): DropTrace {
  if (wantInside) {
    // Walk upstream from the outlet a few dozen cells so the drop visibly travels down the river.
    const candidates: Array<[number, number]> = [[outletRow, outletCol]];
    const seen = new Set<number>([outletRow * n + outletCol]);
    let head = 0;
    let best: [number, number] = [outletRow, outletCol];
    while (head < candidates.length && head < 4000) {
      const [r, c] = candidates[head++];
      best = [r, c];
      for (const [dr, dc] of FLOW_OFFSETS) {
        const nr = r + dr;
        const nc = c + dc;
        if (nr < 0 || nr >= n || nc < 0 || nc >= n) continue;
        const idx = nr * n + nc;
        if (seen.has(idx)) continue;
        const d = flowDir[idx];
        if (d < 8 && nr + FLOW_OFFSETS[d][0] === r && nc + FLOW_OFFSETS[d][1] === c) {
          seen.add(idx);
          candidates.push([nr, nc]);
        }
      }
    }
    return traceDrop(flowDir, n, best[0], best[1], outletRow, outletCol);
  }
  // Pick a cell far from the outlet that drains elsewhere.
  const farRow = outletRow < n / 2 ? Math.floor(n * 0.8) : Math.floor(n * 0.2);
  const farCol = outletCol < n / 2 ? Math.floor(n * 0.8) : Math.floor(n * 0.2);
  for (let offset = 0; offset < 60; offset++) {
    const r = Math.min(Math.max(farRow + offset, 1), n - 2);
    const c = Math.min(Math.max(farCol - offset, 1), n - 2);
    const trace = traceDrop(flowDir, n, r, c, outletRow, outletCol);
    if (!trace.reachesOutlet && trace.path.length > 5) return trace;
  }
  return traceDrop(flowDir, n, 0, 0, outletRow, outletCol);
}

// Round a pair of parts to `decimals` places so they sum exactly to the rounded `total` (largest remainder).
export function roundPairToTotal(
  total: number,
  a: number,
  b: number,
  decimals = 1,
): { total: number; a: number; b: number } {
  const factor = 10 ** decimals;
  const roundedTotal = Math.round(total * factor);
  const rawA = a * factor;
  const rawB = b * factor;
  const sum = rawA + rawB;
  if (sum === 0) return { total: roundedTotal / factor, a: 0, b: 0 };
  const scaledA = (rawA / sum) * roundedTotal;
  const scaledB = (rawB / sum) * roundedTotal;
  let intA = Math.floor(scaledA);
  let intB = Math.floor(scaledB);
  const diff = roundedTotal - (intA + intB);
  if (diff === 1) {
    if (scaledA - intA >= scaledB - intB) intA += 1;
    else intB += 1;
  } else if (diff > 1) {
    intA += diff;
  }
  return { total: roundedTotal / factor, a: intA / factor, b: intB / factor };
}

export function roundedBudget(b: WatershedBudget): {
  precip: number;
  rain: number;
  snow: number;
  evap: number;
  river: number;
  lakes: number;
  glaciers: number;
} {
  const inputs = roundPairToTotal(b.precipKm3Yr, b.rainKm3Yr, b.snowKm3Yr, 1);
  const outputs = roundPairToTotal(inputs.total, b.evapKm3Yr, b.riverKm3Yr, 1);
  return {
    precip: inputs.total,
    rain: inputs.a,
    snow: inputs.b,
    evap: outputs.a,
    river: outputs.b,
    lakes: Math.round(b.lakeKm3 * 10) / 10,
    glaciers: Math.round(b.glacierWaterKm3 * 10) / 10,
  };
}

export function glacierOutcome(base: WatershedBudget, dbl: WatershedBudget): GlacierGuessId {
  if (base.glacierWaterKm3 < 0.05 && dbl.glacierWaterKm3 < 0.05) return "same";
  if (dbl.glacierWaterKm3 > base.glacierWaterKm3 * 1.05) return "more";
  if (dbl.glacierWaterKm3 < base.glacierWaterKm3 * 0.95) return "less";
  return "same";
}

export function flowOutcome(): FlowGuessId {
  return "flows_double_lakes_same";
}
