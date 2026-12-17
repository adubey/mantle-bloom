// Side-profile valley chart and length-vs-time lag chart for the glacier lesson (#1218, #1249).

import { useRef } from "react";
import { t } from "../i18n";

const SIZE = 480;
const PAD = { left: 54, right: 16, top: 18, bottom: 46 };
const GROUND = "rgb(117 133 69)";
const ICE = "rgb(225 240 248)";
const ICE_STROKE = "rgb(120 175 210)";
const SNOWLINE = "rgb(242 184 38)";
const BASE_SNOWLINE = "rgba(242, 184, 38, 0.45)";
const LENGTH_LINE = "rgb(38 115 178)";

export interface ValleyProfileChartProps {
  distanceKm: number[];
  bedM: number[];
  iceM: number[];
  snowlineM: number;
  baselineSnowlineM: number;
  tempOffsetC: number;
  yMin: number;
  yMax: number;
  onDrawBed?: (bedM: number[]) => void;
  onDrawEnd?: (bedM: number[]) => void;
}

export function ValleyProfileChart({
  distanceKm, bedM, iceM, snowlineM, baselineSnowlineM, tempOffsetC, yMin, yMax, onDrawBed, onDrawEnd,
}: ValleyProfileChartProps) {
  const dragging = useRef(false);
  const lastPainted = useRef<{ idx: number; elev: number } | null>(null);
  const draftBed = useRef<number[]>(bedM);
  const xMax = distanceKm[distanceKm.length - 1] || 1;
  const x = (d: number) => PAD.left + (d / xMax) * (SIZE - PAD.left - PAD.right);
  const y = (v: number) => SIZE - PAD.bottom - ((v - yMin) / (yMax - yMin)) * (SIZE - PAD.top - PAD.bottom);
  const floor = SIZE - PAD.bottom;

  const paintAt = (clientX: number, clientY: number, svg: SVGSVGElement) => {
    if (!onDrawBed) return;
    const rect = svg.getBoundingClientRect();
    const svgX = ((clientX - rect.left) / rect.width) * SIZE;
    const svgY = ((clientY - rect.top) / rect.height) * SIZE;
    const fracX = Math.min(Math.max((svgX - PAD.left) / (SIZE - PAD.left - PAD.right), 0), 1);
    const fracY = Math.min(Math.max((floor - svgY) / (SIZE - PAD.top - PAD.bottom), 0), 1);
    const targetKm = fracX * xMax;
    const elev = Math.round(yMin + fracY * (yMax - yMin));
    let best = 0;
    let bestDist = Infinity;
    for (let i = 0; i < distanceKm.length; i++) {
      const dist = Math.abs(distanceKm[i] - targetKm);
      if (dist < bestDist) {
        bestDist = dist;
        best = i;
      }
    }
    const next = [...draftBed.current];
    const prev = lastPainted.current;
    if (prev && prev.idx !== best) {
      const step = best > prev.idx ? 1 : -1;
      const span = Math.abs(best - prev.idx);
      for (let idx = prev.idx + step; idx !== best + step; idx += step) {
        const tFrac = Math.abs(idx - prev.idx) / span;
        next[idx] = Math.round(prev.elev + tFrac * (elev - prev.elev));
      }
    } else {
      next[best] = elev;
    }
    draftBed.current = next;
    lastPainted.current = { idx: best, elev };
    onDrawBed(next);
  };

  const bedPath = `M${x(distanceKm[0]).toFixed(1)},${floor} `
    + bedM.map((b, i) => `L${x(distanceKm[i]).toFixed(1)},${y(b).toFixed(1)}`).join(" ")
    + ` L${x(xMax).toFixed(1)},${floor} Z`;

  const topPts = bedM.map((b, i) => `${x(distanceKm[i]).toFixed(1)},${y(b + (iceM[i] ?? 0)).toFixed(1)}`);
  const botPts = [...bedM].reverse().map((b, j) => {
    const i = bedM.length - 1 - j;
    return `${x(distanceKm[i]).toFixed(1)},${y(b).toFixed(1)}`;
  });
  const icePath = `M${topPts[0]} L${topPts.join(" L")} L${botPts.join(" L")} Z`;

  return (
    <svg className="lesson-chart" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img"
      aria-label={t("glacier.chart.profileAria", { snowline: snowlineM })}
      style={onDrawBed ? { cursor: "crosshair", touchAction: "none" } : undefined}
      onPointerDown={onDrawBed ? (e) => {
        dragging.current = true;
        lastPainted.current = null;
        draftBed.current = [...bedM];
        e.currentTarget.setPointerCapture(e.pointerId);
        paintAt(e.clientX, e.clientY, e.currentTarget);
      } : undefined}
      onPointerMove={onDrawBed ? (e) => {
        if (dragging.current) paintAt(e.clientX, e.clientY, e.currentTarget);
      } : undefined}
      onPointerUp={onDrawBed ? () => {
        if (dragging.current) {
          dragging.current = false;
          lastPainted.current = null;
          onDrawEnd?.(draftBed.current);
        }
      } : undefined}
      onPointerCancel={onDrawBed ? () => {
        dragging.current = false;
        lastPainted.current = null;
      } : undefined}>
      <path d={bedPath} fill={GROUND} />
      <path d={icePath} fill={ICE} stroke={ICE_STROKE} strokeWidth={1.5} />
      {tempOffsetC !== 0 && (
        <line x1={PAD.left} x2={SIZE - PAD.right} y1={y(baselineSnowlineM)} y2={y(baselineSnowlineM)}
          stroke={BASE_SNOWLINE} strokeWidth={1.5} strokeDasharray="4 4" />
      )}
      <line x1={PAD.left} x2={SIZE - PAD.right} y1={y(snowlineM)} y2={y(snowlineM)}
        stroke={SNOWLINE} strokeWidth={2.5} strokeDasharray="7 4" />
      <text x={SIZE - PAD.right - 4} y={Math.max(y(snowlineM) - 6, PAD.top + 12)} textAnchor="end" className="lesson-tick">
        {t("glacier.chart.snowlineLabel", { m: snowlineM })}
      </text>
      <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={floor} className="lesson-axis" />
      <line x1={PAD.left} x2={SIZE - PAD.right} y1={floor} y2={floor} className="lesson-axis" />
      <text x={PAD.left - 8} y={y(yMax) + 4} textAnchor="end" className="lesson-tick">{Math.round(yMax)}</text>
      <text x={PAD.left - 8} y={y(yMin) + 4} textAnchor="end" className="lesson-tick">{Math.round(yMin)}</text>
      <text x={PAD.left} y={floor + 16} textAnchor="start" className="lesson-tick">{t("glacier.chart.headwall")}</text>
      <text x={SIZE - PAD.right} y={floor + 16} textAnchor="end" className="lesson-tick">{t("glacier.chart.valley")}</text>
      <text x={(SIZE + PAD.left) / 2} y={SIZE - 6} textAnchor="middle" className="lesson-tick">
        {t("glacier.chart.xAxis", { km: Math.round(xMax) })}
      </text>
      <text transform={`translate(14 ${SIZE / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">
        {t("glacier.chart.yAxis")}
      </text>
    </svg>
  );
}

export interface LengthTimeChartProps {
  lengthKm: number[];
  stepYears: number;
  frame: number;
  markedYear: number | null;
  onMarkYear?: (year: number) => void;
}

export function LengthTimeChart({ lengthKm, stepYears, frame, markedYear, onMarkYear }: LengthTimeChartProps) {
  const maxYear = Math.max((lengthKm.length - 1) * stepYears, 1);
  const maxLen = Math.max(25, Math.ceil(Math.max(...lengthKm, 1) / 5) * 5);
  const x = (yr: number) => PAD.left + (yr / maxYear) * (SIZE - PAD.left - PAD.right);
  const y = (len: number) => SIZE - PAD.bottom - (len / maxLen) * (SIZE - PAD.top - PAD.bottom);
  const floor = SIZE - PAD.bottom;

  const line = lengthKm.map((len, i) => `${i === 0 ? "M" : "L"}${x(i * stepYears).toFixed(1)},${y(len).toFixed(1)}`).join(" ");
  const curYear = frame * stepYears;
  const curLen = lengthKm[Math.min(frame, lengthKm.length - 1)] ?? 0;

  return (
    <svg className="lesson-chart" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img"
      aria-label={t("glacier.chart.timeAria")}
      style={onMarkYear ? { cursor: "crosshair" } : undefined}
      onClick={onMarkYear ? (e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        const svgX = ((e.clientX - rect.left) / rect.width) * SIZE;
        const frac = Math.min(Math.max((svgX - PAD.left) / (SIZE - PAD.left - PAD.right), 0), 1);
        const snapped = Math.round((frac * maxYear) / stepYears) * stepYears;
        onMarkYear(snapped);
      } : undefined}>
      <path d={line} fill="none" stroke={LENGTH_LINE} strokeWidth={2.5} />
      <circle cx={x(curYear)} cy={y(curLen)} r={5.5} fill={LENGTH_LINE} stroke="white" strokeWidth={1.5} />
      {markedYear !== null && (
        <line x1={x(markedYear)} x2={x(markedYear)} y1={PAD.top} y2={floor}
          stroke={SNOWLINE} strokeWidth={2} strokeDasharray="5 3" />
      )}
      <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={floor} className="lesson-axis" />
      <line x1={PAD.left} x2={SIZE - PAD.right} y1={floor} y2={floor} className="lesson-axis" />
      <text x={PAD.left - 8} y={y(maxLen) + 4} textAnchor="end" className="lesson-tick">{maxLen}</text>
      <text x={PAD.left - 8} y={floor + 4} textAnchor="end" className="lesson-tick">0</text>
      <text x={PAD.left} y={floor + 16} textAnchor="start" className="lesson-tick">0</text>
      <text x={SIZE - PAD.right} y={floor + 16} textAnchor="end" className="lesson-tick">{maxYear}</text>
      <text x={(SIZE + PAD.left) / 2} y={SIZE - 6} textAnchor="middle" className="lesson-tick">
        {t("glacier.chart.timeXAxis")}
      </text>
      <text transform={`translate(14 ${SIZE / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">
        {t("glacier.chart.timeYAxis")}
      </text>
    </svg>
  );
}
