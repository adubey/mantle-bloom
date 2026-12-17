// Pure helpers for the draw-your-own-range step (#1221): the painted height map and the wind choices.

import type { MessageKey } from "../i18n";

// The painted square, in cells. The server expects exactly this many digits (lesson_params.SANDBOX_CELLS).
export const CELLS = 40;
export const MAX_LEVEL = 9;
// How much one brush sample adds at the centre of a stroke, and how wide the brush is (cells).
const STROKE_STRENGTH = 1.5;
export const BRUSH_RADIUS = 2.6;

// A new, flat map.
export function blankLevels(): Float32Array {
  return new Float32Array(CELLS * CELLS);
}

// One brush sample at (x, y) in cells: raises the ground (or lowers it, for a negative `direction`), most at the
// centre and fading to nothing at the rim. Levels stay between 0 and MAX_LEVEL.
export function paint(levels: Float32Array, x: number, y: number, direction: 1 | -1, radius = BRUSH_RADIUS): void {
  const x0 = Math.max(0, Math.floor(x - radius));
  const x1 = Math.min(CELLS - 1, Math.ceil(x + radius));
  const y0 = Math.max(0, Math.floor(y - radius));
  const y1 = Math.min(CELLS - 1, Math.ceil(y + radius));
  for (let row = y0; row <= y1; row++) {
    for (let col = x0; col <= x1; col++) {
      const d = Math.hypot(col + 0.5 - x, row + 0.5 - y) / radius;
      if (d >= 1) continue;
      const at = row * CELLS + col;
      levels[at] = Math.min(MAX_LEVEL, Math.max(0, levels[at] + direction * STROKE_STRENGTH * (1 - d * d)));
    }
  }
}

// What the server is sent: one digit per cell, top row of the picture first.
export function toTerrain(levels: Float32Array): string {
  let out = "";
  for (const v of levels) out += String(Math.min(MAX_LEVEL, Math.max(0, Math.round(v))));
  return out;
}

// Whether anything has been painted.
export function isBlank(levels: Float32Array): boolean {
  return levels.every((v) => Math.round(v) === 0);
}

// A ridge running down the middle of the picture, to start from.
export function ridge(): Float32Array {
  const levels = blankLevels();
  for (let row = 0; row < CELLS; row++) {
    const middle = CELLS / 2 + 3 * Math.sin(row / 6);
    for (let col = 0; col < CELLS; col++) {
      const d = Math.abs(col + 0.5 - middle) / 3.5;
      if (d < 1) levels[row * CELLS + col] = MAX_LEVEL * 0.85 * (1 - d * d);
    }
  }
  return levels;
}

// The eight winds on offer. `from` is the compass bearing the wind blows from, which is what the server takes; `angle` is
// the direction the arrow points on the picture (0 toward the right, clockwise), with the top of the picture as north.
export interface SandboxWind {
  from: number;
  angle: number;
  label: MessageKey;
}

export const SANDBOX_WINDS: SandboxWind[] = [
  { from: 90, angle: 180, label: "rain.sandbox.wind.left" },
  { from: 135, angle: 225, label: "rain.sandbox.wind.upLeft" },
  { from: 180, angle: 270, label: "rain.sandbox.wind.up" },
  { from: 225, angle: 315, label: "rain.sandbox.wind.upRight" },
  { from: 270, angle: 0, label: "rain.sandbox.wind.right" },
  { from: 315, angle: 45, label: "rain.sandbox.wind.downRight" },
  { from: 0, angle: 90, label: "rain.sandbox.wind.down" },
  { from: 45, angle: 135, label: "rain.sandbox.wind.downLeft" },
];

export const DEFAULT_SANDBOX_WIND = 270;

export function sandboxAngle(from: number): number {
  return (SANDBOX_WINDS.find((w) => w.from === from) ?? SANDBOX_WINDS[4]).angle;
}
