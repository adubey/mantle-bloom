// The river's side view, drawn to match the map beside it (#1217): the ground in the map's green,
// the river bed yellow down from the head and red from the first cut stretch down to the sea, as on the map, where the bed under the sea is the ground's green; water blue,
// and the outlet a white dot. The river runs downhill, left to right, as it does down the map.

import { t } from "../i18n";
import { smooth } from "./riverModel";

const SIZE = 480;
const PAD = { left: 52, right: 14, top: 14, bottom: 46 };

// The map's colours (lesson_river_render.py), as CSS.
const GROUND = "rgb(117 133 69)";
const WATER = "rgb(33 92 153)";
const SEA = "rgb(56 127 189)";
const CUT = "rgb(255 26 140)";
const RIVER = "rgb(255 217 26)";

export interface ProfileChartProps {
  // Distance upstream of the outlet for each point, as the server sends it (outlet first).
  distanceKm: number[];
  // Where the river started: drawn as a grey line.
  start: number[];
  // The river now.
  now: number[];
  // Cells from the outlet: the first `mouth` are under the sea (drawn as ground), the first `red` are red, the rest yellow.
  zones: { mouth: number; red: number };
  // Depth of standing water (m) on each cell of the river.
  water: number[];
  // The student's expectation, drawn dashed.
  prediction?: number[];
  // The height axis (m above sea level), fixed by the lesson.
  yMin: number;
  yMax: number;
}

export function ProfileChart({ distanceKm, start, now, zones, water, prediction, yMin, yMax }: ProfileChartProps) {
  const s = smooth(start);
  const n = smooth(now);
  const p = prediction ? smooth(prediction) : undefined;
  const xMax = distanceKm[distanceKm.length - 1] || 1;
  // Left is the river's head and right is the outlet.
  const x = (d: number) => PAD.left + ((xMax - d) / xMax) * (SIZE - PAD.left - PAD.right);
  const y = (v: number) => SIZE - PAD.bottom - ((v - yMin) / (yMax - yMin)) * (SIZE - PAD.top - PAD.bottom);
  const point = (i: number) => `${x(distanceKm[i]).toFixed(1)},${y(n[i]).toFixed(1)}`;
  const floor = SIZE - PAD.bottom;
  const sea = y(0);
  const ground = `M${x(0).toFixed(1)},${floor} ` + n.map((_, i) => `L${point(i)}`).join(" ")
    + ` L${x(xMax).toFixed(1)},${floor} Z`;
  const line = (values: number[]) => values.map((v, i) => `${i === 0 ? "M" : "L"}${x(distanceKm[i]).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
  const outlet = n[0];
  // Standing water, drawn from the model's own depth on each cell of the river.
  const lakePath = water.map((depth, i) => {
    if (i === 0 || depth <= 0 || water[i - 1] <= 0) return "";
    const at = (j: number) => `${x(distanceKm[j]).toFixed(1)},${y(n[j] + water[j]).toFixed(1)}`;
    return `M${point(i - 1)} L${at(i - 1)} L${at(i)} L${point(i)} Z`;
  }).join(" ");
  const description = `Side view of the river from its head on the left, ${Math.round(xMax)} kilometres upstream, ` +
    `to its outlet on the right, ${Math.round(outlet)} metres above sea level.`;
  return (
    <svg className="lesson-chart" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img" aria-label={description}>
      <rect x={PAD.left} y={sea} width={SIZE - PAD.left - PAD.right} height={floor - sea} fill={SEA} />
      <path d={ground} fill={GROUND} />
      <line x1={PAD.left} x2={SIZE - PAD.right} y1={sea} y2={sea} className="lesson-sea-line" />
      {lakePath && <path d={lakePath} fill={WATER} stroke={WATER} strokeWidth={1} />}
      <path d={line(s)} className="lesson-line" data-line="start" />
      {p && <path d={line(p)} className="lesson-line" data-line="prediction" />}
      {n.slice(1).map((_, j) => {
        const i = j + 1;
        return (
          <path key={i} d={`M${point(i - 1)} L${point(i)}`} className="lesson-line" data-line="now"
            stroke={i <= zones.mouth ? GROUND : i <= zones.red ? CUT : RIVER} />
        );
      })}
      <circle cx={x(0)} cy={y(outlet)} r={6} className="lesson-outlet" />
      <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={floor} className="lesson-axis" />
      <line x1={PAD.left} x2={SIZE - PAD.right} y1={floor} y2={floor} className="lesson-axis" />
      <text x={PAD.left - 8} y={y(yMax) + 4} textAnchor="end" className="lesson-tick">{Math.round(yMax)}</text>
      <text x={PAD.left - 8} y={sea + 4} textAnchor="end" className="lesson-tick">0</text>
      <text x={PAD.left + 6} y={sea + 16} className="lesson-tick">{t("river.chart.seaLevel")}</text>
      <text x={PAD.left} y={floor + 16} textAnchor="start" className="lesson-tick">{t("river.chart.head")}</text>
      <text x={SIZE - PAD.right} y={floor + 16} textAnchor="end" className="lesson-tick">{t("river.chart.outlet")}</text>
      <text x={(SIZE + PAD.left) / 2} y={SIZE - 6} textAnchor="middle" className="lesson-tick">{t("river.chart.xAxis", { km: Math.round(xMax) })}</text>
      <text transform={`translate(13 ${SIZE / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">{t("river.chart.yAxis")}</text>
    </svg>
  );
}
