// Pure segment batch builders for the tessellated views' WebGL line overlays (#1159).
// No three.js, so every geometry/filter rule can be unit-tested in Node.

import type { MapRiverSegments, PlateSummary, RiverSummary, Segment } from "./api";
import { isVisibleRiver } from "./riverVisibility";
import { getGraticule, type Vec3 } from "./rotation";

// Split segments longer than ~1.43 deg along great circles so they hug the unit sphere and
// curve cleanly across flat map projections.
export const MAX_ARC_ANGLE_RAD = 0.025;

// Matches map_overlays._stroke_runs: skip long hole-stitching bridge chords in plate outlines.
const PLATE_BRIDGE_FACTOR = 6;
const PLATE_BRIDGE_MIN_RAD = 0.08;

// Visual constants synced with backend render_image.py and map_overlays.py.
export const RIVER_COLOR_RGB: [number, number, number] = [77 / 255, 216 / 255, 230 / 255];
export const RIVER_LINE_WIDTH_PX = 1.0;
export const RIVER_LINE_WIDTH_MAX_MULT = 2.0;
export const RIVER_CORE_WIDTH_FRACTION = 0.5;
export const RIVER_HALO_FILL_FRACTION = 0.55;
export const RIVER_CANYON_SHADE = 0.15;
const RIVER_VISIBLE_MIN_FLOW_M3_S = 10_000;

export const COASTLINE_COLOR_RGB: [number, number, number] = [235 / 255, 235 / 255, 235 / 255];
export const COASTLINE_HALO_RGB: [number, number, number] = [15 / 255, 15 / 255, 15 / 255];
export const COASTLINE_LINE_WIDTH_PX = 1.1;
export const COASTLINE_HALO_WIDTH_PX = 2.6;

export const PLATE_BOUNDARY_RGB: [number, number, number] = [255 / 255, 92 / 255, 196 / 255];
export const PLATE_BOUNDARY_HALO_RGB: [number, number, number] = [8 / 255, 12 / 255, 26 / 255];
export const PLATE_BOUNDARY_WIDTH_PX = 1.3;
export const PLATE_BOUNDARY_HALO_WIDTH_PX = 3.3; // PLATE_BOUNDARY_WIDTH_PX + 2 * 1.0
export const PLATE_BOUNDARY_HALO_ALPHA = 0.75;

export const GRATICULE_RGB: [number, number, number] = [235 / 255, 238 / 255, 245 / 255];
export const GRATICULE_ALPHA = 0.28;
export const GRATICULE_WIDTH_PX = 0.85;

export interface LineSegmentBatch {
  count: number;
  starts: Float32Array;
  ends: Float32Array;
  widths: Float32Array;
  alphas: Float32Array;
}

export interface RiverLineBatches {
  canyon: LineSegmentBatch;
  halo: LineSegmentBatch;
  water: LineSegmentBatch;
}

class BatchCollector {
  private starts: number[] = [];
  private ends: number[] = [];
  private widths: number[] = [];
  private alphas: number[] = [];

  push(a: Vec3, b: Vec3, width: number, alpha: number) {
    this.starts.push(a[0], a[1], a[2]);
    this.ends.push(b[0], b[1], b[2]);
    this.widths.push(width);
    this.alphas.push(alpha);
  }

  finish(): LineSegmentBatch {
    return {
      count: this.widths.length,
      starts: new Float32Array(this.starts),
      ends: new Float32Array(this.ends),
      widths: new Float32Array(this.widths),
      alphas: new Float32Array(this.alphas),
    };
  }
}

function unitVec(v: Vec3): Vec3 {
  const len = Math.hypot(v[0], v[1], v[2]);
  return len > 1e-12 ? [v[0] / len, v[1] / len, v[2] / len] : [1, 0, 0];
}

function arcAngleRad(a: Vec3, b: Vec3): number {
  const dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  return Math.acos(Math.min(1, Math.max(-1, dot)));
}

export function subdivideArcSegment(
  a: Vec3, b: Vec3, maxAngleRad: number, width: number, alpha: number, out: BatchCollector,
): void {
  const ua = unitVec(a);
  const ub = unitVec(b);
  const angle = arcAngleRad(ua, ub);
  const steps = Math.max(1, Math.ceil(angle / maxAngleRad));
  if (steps === 1) {
    out.push(ua, ub, width, alpha);
    return;
  }
  let prev = ua;
  for (let i = 1; i <= steps; i++) {
    const t = i / steps;
    const next = i === steps
      ? ub
      : unitVec([ua[0] + (ub[0] - ua[0]) * t, ua[1] + (ub[1] - ua[1]) * t, ua[2] + (ub[2] - ua[2]) * t]);
    out.push(prev, next, width, alpha);
    prev = next;
  }
}

export function buildRiverBatches(
  mapRivers: MapRiverSegments | null | undefined, fallbackRivers: RiverSummary[],
): RiverLineBatches {
  const canyon = new BatchCollector();
  const halo = new BatchCollector();
  const water = new BatchCollector();
  if (mapRivers) {
    const { segments, water_alpha, canyon_alpha, width_frac } = mapRivers;
    for (let i = 0; i < segments.length; i++) {
      const [a, b] = segments[i];
      const ca = canyon_alpha[i] ?? 0;
      const wa = water_alpha[i] ?? 0;
      const wf = width_frac[i] ?? 0;
      if (ca > 0) subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, RIVER_LINE_WIDTH_PX, ca, canyon);
      if (wa > 0) {
        const w = RIVER_LINE_WIDTH_PX * (1 + (RIVER_LINE_WIDTH_MAX_MULT - 1) * wf);
        if (wf > 0) {
          subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, w, wa * RIVER_HALO_FILL_FRACTION, halo);
          subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, Math.max(w * RIVER_CORE_WIDTH_FRACTION, 1), wa, water);
        } else {
          subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, RIVER_LINE_WIDTH_PX, wa, water);
        }
      }
    }
  } else {
    const drawn = fallbackRivers.filter((r) => isVisibleRiver(r) && r.flow_rate > RIVER_VISIBLE_MIN_FLOW_M3_S);
    const maxFlow = drawn.reduce((acc, r) => Math.max(acc, r.flow_rate), 0);
    for (const river of drawn) {
      const frac = maxFlow > 0 ? river.flow_rate / maxFlow : 0;
      const w = RIVER_LINE_WIDTH_PX * (1 + (RIVER_LINE_WIDTH_MAX_MULT - 1) * frac);
      for (const [a, b] of river.segments) {
        subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, w, 0.55, water);
      }
    }
  }
  return { canyon: canyon.finish(), halo: halo.finish(), water: water.finish() };
}

export function buildCoastlineBatch(segments: Segment[]): LineSegmentBatch {
  const out = new BatchCollector();
  for (const [a, b] of segments) {
    subdivideArcSegment(a, b, MAX_ARC_ANGLE_RAD, 1, 1, out);
  }
  return out.finish();
}

export function buildPlateBoundaryBatch(plates: PlateSummary[]): LineSegmentBatch {
  const out = new BatchCollector();
  for (const plate of plates) {
    const outline = plate.outline;
    if (outline.length < 2) continue;
    const unitOutline = outline.map(unitVec);
    const angles: number[] = [];
    for (let i = 0; i < unitOutline.length; i++) {
      const next = unitOutline[(i + 1) % unitOutline.length];
      angles.push(arcAngleRad(unitOutline[i], next));
    }
    const sorted = [...angles].sort((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)] || 0;
    const cutoff = Math.max(median * PLATE_BRIDGE_FACTOR, PLATE_BRIDGE_MIN_RAD);
    for (let i = 0; i < unitOutline.length; i++) {
      if (angles[i] > cutoff) continue;
      const next = unitOutline[(i + 1) % unitOutline.length];
      subdivideArcSegment(unitOutline[i], next, MAX_ARC_ANGLE_RAD, 1, 1, out);
    }
  }
  return out.finish();
}

let cachedGraticuleBatch: LineSegmentBatch | null = null;

export function buildGraticuleBatch(): LineSegmentBatch {
  if (cachedGraticuleBatch) return cachedGraticuleBatch;
  const out = new BatchCollector();
  for (const line of getGraticule()) {
    for (let i = 0; i < line.points.length - 1; i++) {
      subdivideArcSegment(line.points[i], line.points[i + 1], MAX_ARC_ANGLE_RAD, 1, 1, out);
    }
  }
  cachedGraticuleBatch = out.finish();
  return cachedGraticuleBatch;
}
