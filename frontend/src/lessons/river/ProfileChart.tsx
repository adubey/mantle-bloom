// The river's long profile: height of the bed against distance upstream from the outlet (#1217).

import { extentOf, smooth } from "./riverModel";

const W = 800;
const H = 340;
const PAD = { left: 56, right: 16, top: 16, bottom: 44 };

export interface ProfileChartProps {
  distanceKm: number[];
  // Where the river started: drawn grey for every step after the first.
  start: number[];
  // The river now.
  now: number[];
  // The student's expectation, drawn dashed.
  prediction?: number[];
  // Water standing over the river's cells (m); drawn as a note.
  lakeDepthM?: number;
  outletM: number;
}

function path(values: number[], xs: number[], x: (v: number) => number, y: (v: number) => number): string {
  return values.map((v, i) => `${i === 0 ? "M" : "L"}${x(xs[i]).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
}

export function ProfileChart({ distanceKm, start, now, prediction, lakeDepthM = 0, outletM }: ProfileChartProps) {
  const s = smooth(start);
  const n = smooth(now);
  const p = prediction ? smooth(prediction) : undefined;
  const { xMax, yMin, yMax } = extentOf(p ? [s, n, p] : [s, n], distanceKm);
  const x = (v: number) => PAD.left + (v / xMax) * (W - PAD.left - PAD.right);
  const y = (v: number) => H - PAD.bottom - ((v - yMin) / (yMax - yMin)) * (H - PAD.top - PAD.bottom);
  const description = `Profile of a river from its outlet on the left to its head ${Math.round(xMax)} kilometres upstream. ` +
    `The outlet is ${Math.round(outletM)} metres above sea level.`;
  return (
    <svg className="lesson-chart" viewBox={`0 0 ${W} ${H}`} role="img" aria-label={description}>
      <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={H - PAD.bottom} className="lesson-axis" />
      <line x1={PAD.left} x2={W - PAD.right} y1={H - PAD.bottom} y2={H - PAD.bottom} className="lesson-axis" />
      <text x={PAD.left - 8} y={y(yMax) + 4} textAnchor="end" className="lesson-tick">{Math.round(yMax)}</text>
      <text x={PAD.left - 8} y={y(yMin)} textAnchor="end" className="lesson-tick">{Math.round(yMin)}</text>
      <text x={PAD.left} y={H - PAD.bottom + 16} textAnchor="middle" className="lesson-tick">0</text>
      <text x={W - PAD.right} y={H - PAD.bottom + 16} textAnchor="end" className="lesson-tick">{Math.round(xMax)}</text>
      <text x={(W + PAD.left) / 2} y={H - 6} textAnchor="middle" className="lesson-tick">Distance upstream from the outlet (km)</text>
      <text transform={`translate(14 ${H / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">Height of the river bed (m)</text>
      <path d={path(s, distanceKm, x, y)} className="lesson-line" data-line="start" />
      {p && <path d={path(p, distanceKm, x, y)} className="lesson-line" data-line="prediction" />}
      <path d={path(n, distanceKm, x, y)} className="lesson-line" data-line="now" />
      <circle cx={x(0)} cy={y(n[0])} r={5} className="lesson-outlet" />
      {lakeDepthM > 0 && (
        <text x={x(0) + 10} y={y(n[0]) - 10} className="lesson-tick" data-tone="warn">
          Water stands up to {Math.round(lakeDepthM)} m deep behind the outlet
        </text>
      )}
    </svg>
  );
}
