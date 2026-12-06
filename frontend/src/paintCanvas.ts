// The "Human-made" tab's painted map (#1161): land painted over water on a 2:1
// equirectangular canvas. Pure helpers for PlanetPainter.tsx, kept apart so the frontend
// test suite can cover them.

// The canvas is the backend's paint grid (painted_world.py PAINT_GRID_W/H): every pixel is a
// grid cell, so the map the user sees is the land mask generation reads.
export const PAINT_WIDTH = 1440;
export const PAINT_HEIGHT = 720;

// Must classify as backend painted_world.py's PAINT_*_COLOR do: water is blue leading red
// and green by more than WATER_BLUE_MARGIN, mountains brown, anything else land.
export const PAINT_COLORS = {
  land: "#4f9a3e",
  water: "#2b5d9e",
  mountain: "#8b5a2b",
} as const;
const WATER_BLUE_MARGIN = 8;

export type PaintTool = keyof typeof PAINT_COLORS;

export interface PaintPoint {
  x: number;
  y: number;
}

// One undoable edit: a brush stroke, or the whole map filled with one color.
export type PaintAction =
  | { kind: "stroke"; tool: PaintTool; size: number; points: PaintPoint[] }
  | { kind: "fill"; tool: PaintTool };

// An undo history of any kind of edit; the painter keeps one per wizard step.
export interface History<A> {
  done: A[];
  undone: A[];
}

export const EMPTY_HISTORY: History<never> = { done: [], undone: [] };

// A new edit clears the redo stack, as in any editor.
export function pushAction<A>(history: History<A>, action: A): History<A> {
  return { done: [...history.done, action], undone: [] };
}

export function undo<A>(history: History<A>): History<A> {
  if (!history.done.length) return history;
  const last = history.done[history.done.length - 1];
  return { done: history.done.slice(0, -1), undone: [...history.undone, last] };
}

export function redo<A>(history: History<A>): History<A> {
  if (!history.undone.length) return history;
  const next = history.undone[history.undone.length - 1];
  return { done: [...history.done, next], undone: history.undone.slice(0, -1) };
}

export function isWaterPixel(r: number, g: number, b: number): boolean {
  return b - Math.max(r, g) > WATER_BLUE_MARGIN;
}

// Share of the sphere's surface painted as land: each row's pixels weighted by cos(latitude),
// since an equirectangular row near a pole covers far less area than one at the equator.
export function landShare(rgba: Uint8ClampedArray, width: number, height: number): number {
  let land = 0;
  let total = 0;
  for (let row = 0; row < height; row++) {
    const weight = Math.cos(((row + 0.5) / height - 0.5) * Math.PI);
    let rowLand = 0;
    for (let col = 0; col < width; col++) {
      const i = (row * width + col) * 4;
      if (!isWaterPixel(rgba[i], rgba[i + 1], rgba[i + 2])) rowLand++;
    }
    land += rowLand * weight;
    total += width * weight;
  }
  return total > 0 ? land / total : 0;
}

// Horizontal offsets to draw a stroke at so it wraps across the antimeridian: the map's left
// and right edges are the same meridian. Always includes 0.
export function wrapOffsets(points: PaintPoint[], size: number, width: number): number[] {
  const radius = size / 2;
  const offsets = [0];
  if (points.some((p) => p.x - radius < 0)) offsets.push(width);
  if (points.some((p) => p.x + radius > width)) offsets.push(-width);
  return offsets;
}

// Paint one stroke segment list (one point draws a dot) in `color` at each wrap offset.
export function drawStroke(ctx: CanvasRenderingContext2D, color: string, size: number, points: PaintPoint[]): void {
  if (!points.length) return;
  ctx.save();
  ctx.fillStyle = color;
  ctx.strokeStyle = color;
  ctx.lineWidth = size;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (const dx of wrapOffsets(points, size, PAINT_WIDTH)) {
    if (points.length === 1) {
      ctx.beginPath();
      ctx.arc(points[0].x + dx, points[0].y, size / 2, 0, Math.PI * 2);
      ctx.fill();
      continue;
    }
    ctx.beginPath();
    ctx.moveTo(points[0].x + dx, points[0].y);
    for (const p of points.slice(1)) ctx.lineTo(p.x + dx, p.y);
    ctx.stroke();
  }
  ctx.restore();
}

export function drawAction(ctx: CanvasRenderingContext2D, action: PaintAction): void {
  if (action.kind === "fill") {
    ctx.fillStyle = PAINT_COLORS[action.tool];
    ctx.fillRect(0, 0, PAINT_WIDTH, PAINT_HEIGHT);
  } else {
    drawStroke(ctx, PAINT_COLORS[action.tool], action.size, action.points);
  }
}
