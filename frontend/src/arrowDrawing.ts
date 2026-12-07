// Draws flow and plate-motion arrows and swell rings on a 2D canvas over a tessellated view
// (#1179). The geometry mirrors backend render_image's super arrows (_split_at_seams,
// _arrow_polygons, _tapered_body), so they read the same as on the 2D maps. A 2D canvas, not
// WebGL: a few hundred polygons redraw well within a drag frame.

import type { ArrowData, ArrowLayerData } from "./mapLayers";
import { REFERENCE_WIDTH_PX } from "./globeCamera";
import type { Vec3 } from "./rotation";
import type { Pixel } from "./screenProjector";

// backend render_image.FLOW_ARROW_* and SWELL_MARKER_RADIUS_PX.
const BODY_MIN_PX = 1.6;
const BODY_MAX_PX = 4.6;
const TAIL_WIDTH_FRACTION = 0.25;
const TAPER_FRACTION = 0.6;
const HEAD_LENGTH_RATIO = 3.0;
const HEAD_HALF_WIDTH_RATIO = 1.5;
const HEAD_MIN_LENGTH_PX = 7.0;
const HEAD_MAX_FRACTION = 0.35;
const HALO_PX = 1.2;
const HALO_STYLE = "rgba(6, 10, 24, 0.67)";
const SWELL_RADIUS_PX = 4.0;

const distance = (a: Pixel, b: Pixel) => Math.hypot(b[0] - a[0], b[1] - a[1]);

// Cuts a projected polyline where it leaves the visible globe or jumps across the flat map's
// seam, keeping the pieces that can be stroked.
export function splitAtSeams(points: Pixel[], widthPx: number): Pixel[][] {
  const steps = points.slice(1).map((p, i) => distance(points[i], p)).filter(Number.isFinite).sort((a, b) => a - b);
  const threshold = Math.max(20 * (steps[Math.floor(steps.length / 2)] ?? 0), 0.1 * widthPx);
  const pieces: Pixel[][] = [];
  let piece: Pixel[] = [];
  const close = () => {
    if (piece.length >= 2) pieces.push(piece);
    piece = [];
  };
  for (const p of points) {
    if (!Number.isFinite(p[0])) {
      close();
      continue;
    }
    if (piece.length > 0 && distance(piece[piece.length - 1], p) > threshold) close();
    piece.push(p);
  }
  close();
  return pieces;
}

function unit(from: Pixel, to: Pixel): Pixel {
  const length = Math.max(distance(from, to), 1e-9);
  return [(to[0] - from[0]) / length, (to[1] - from[1]) / length];
}

// The part of `piece` (starting `startS` px along the arrow) before `endS`, tapered from the tail.
function taperedBody(piece: Pixel[], startS: number, endS: number, totalS: number, bodyPx: number, padPx: number): Pixel[] {
  const s = [startS];
  for (let i = 1; i < piece.length; i++) s.push(s[i - 1] + distance(piece[i - 1], piece[i]));
  const kept = piece.filter((_, i) => s[i] <= endS);
  if (kept.length < 2) return [];
  const left: Pixel[] = [];
  const right: Pixel[] = [];
  kept.forEach((p, i) => {
    const [tx, ty] = unit(kept[Math.max(i - 1, 0)], kept[Math.min(i + 1, kept.length - 1)]);
    const ramp = Math.min(Math.max(s[i] / Math.max(TAPER_FRACTION * totalS, 1e-9), 0), 1);
    const eased = ramp * ramp * (3 - 2 * ramp);
    const half = 0.5 * bodyPx * (TAIL_WIDTH_FRACTION + (1 - TAIL_WIDTH_FRACTION) * eased) + padPx;
    left.push([p[0] - ty * half, p[1] + tx * half]);
    right.push([p[0] + ty * half, p[1] - tx * half]);
  });
  return [...left, ...right.reverse()];
}

// The point `back` px before the tip of `piece`.
function beforeTip(piece: Pixel[], back: number): Pixel {
  let remaining = back;
  for (let i = piece.length - 1; i > 0; i--) {
    const step = distance(piece[i - 1], piece[i]);
    if (step >= remaining && step > 0) {
      const t = remaining / step;
      return [piece[i][0] + (piece[i - 1][0] - piece[i][0]) * t, piece[i][1] + (piece[i - 1][1] - piece[i][1]) * t];
    }
    remaining -= step;
  }
  return piece[0];
}

// Body and head polygons for one arrow, grown by `padPx` for the halo.
export function arrowPolygons(pieces: Pixel[][], bodyPx: number, padPx: number, minHeadPx: number): Pixel[][] {
  let lengths = pieces.map((piece) => piece.slice(1).reduce((sum, p, i) => sum + distance(piece[i], p), 0));
  const sum = () => lengths.reduce((a, b) => a + b, 0);
  const headLength = () => Math.min(Math.max(HEAD_LENGTH_RATIO * bodyPx, minHeadPx), HEAD_MAX_FRACTION * sum());
  if (sum() <= 0) return [];
  let drawn = pieces;
  // A last piece too short to hold the head is dropped, so the arrow keeps its direction.
  while (drawn.length > 1 && lengths[lengths.length - 1] < headLength()) {
    drawn = drawn.slice(0, -1);
    lengths = lengths.slice(0, -1);
  }
  const total = sum();
  const head = headLength();
  const polygons: Pixel[][] = [];
  let start = 0;
  drawn.forEach((piece, i) => {
    const body = taperedBody(piece, start, total - 0.7 * head, total, bodyPx, padPx);
    if (body.length > 0) polygons.push(body);
    start += lengths[i];
  });
  const last = drawn[drawn.length - 1];
  if (lengths[lengths.length - 1] < head) return polygons;
  const end = last[last.length - 1];
  const neck = beforeTip(last, head);
  const [dx, dy] = unit(neck, end);
  const halfW = HEAD_HALF_WIDTH_RATIO * Math.max(bodyPx, head / HEAD_LENGTH_RATIO) + padPx;
  const base: Pixel = [neck[0] - dx * padPx, neck[1] - dy * padPx];
  polygons.push([
    [end[0] + dx * 2 * padPx, end[1] + dy * 2 * padPx],
    [base[0] - dy * halfW, base[1] + dx * halfW],
    [base[0] + dy * halfW, base[1] - dx * halfW],
  ]);
  return polygons;
}

function fillPolygons(ctx: CanvasRenderingContext2D, polygons: Pixel[][], style: string) {
  ctx.fillStyle = style;
  for (const polygon of polygons) {
    ctx.beginPath();
    polygon.forEach(([x, y], i) => (i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y)));
    ctx.closePath();
    ctx.fill();
  }
}

function drawArrows(
  ctx: CanvasRenderingContext2D, arrows: ArrowData[], project: (p: Vec3) => Pixel, width: number,
) {
  const scale = width / REFERENCE_WIDTH_PX;
  const shapes = arrows.map((arrow) => {
    const pieces = splitAtSeams(arrow.points.map(project), width);
    const body = (BODY_MIN_PX + (BODY_MAX_PX - BODY_MIN_PX) * arrow.width_frac) * scale;
    const minHead = HEAD_MIN_LENGTH_PX * scale;
    return {
      halo: arrowPolygons(pieces, body, HALO_PX * scale, minHead),
      fill: arrowPolygons(pieces, body, 0, minHead),
      color: `rgb(${arrow.color.join(",")})`,
    };
  });
  // Every halo first, so no arrow's halo cuts another's body.
  for (const shape of shapes) fillPolygons(ctx, shape.halo, HALO_STYLE);
  for (const shape of shapes) fillPolygons(ctx, shape.fill, shape.color);
}

function drawSwells(ctx: CanvasRenderingContext2D, swells: Vec3[], project: (p: Vec3) => Pixel, width: number) {
  const scale = width / REFERENCE_WIDTH_PX;
  const line = Math.max(Math.round(scale), 1);
  for (const [style, lineWidth] of [[HALO_STYLE, 3 * line], ["#ffffff", line]] as const) {
    ctx.strokeStyle = style;
    ctx.lineWidth = lineWidth;
    for (const swell of swells) {
      const [x, y] = project(swell);
      if (!Number.isFinite(x)) continue;
      ctx.beginPath();
      ctx.arc(x, y, SWELL_RADIUS_PX * scale, 0, 2 * Math.PI);
      ctx.stroke();
    }
  }
}

// `width` is the canvas width in the pixels `project` returns.
export function drawArrowLayers(
  ctx: CanvasRenderingContext2D, layers: ArrowLayerData[], project: (p: Vec3) => Pixel, width: number,
) {
  for (const layer of layers) {
    drawArrows(ctx, layer.arrows, project, width);
    drawSwells(ctx, layer.swells, project, width);
  }
}
