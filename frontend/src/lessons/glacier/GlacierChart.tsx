// Side-profile valley chart for the glacier lesson (#1218, #1249).

import { t } from "../i18n";

const SIZE = 480;
const PAD = { left: 54, right: 16, top: 18, bottom: 46 };
const GROUND = "rgb(117 133 69)";
const ICE = "rgb(225 240 248)";
const ICE_STROKE = "rgb(120 175 210)";
const SNOWLINE = "rgb(242 184 38)";
const BASE_SNOWLINE = "rgba(242, 184, 38, 0.45)";

export interface ValleyProfileChartProps {
  distanceKm: number[];
  bedM: number[];
  iceM: number[];
  snowlineM: number;
  baselineSnowlineM: number;
  tempOffsetC: number;
  yMin: number;
  yMax: number;
}

export function ValleyProfileChart({
  distanceKm, bedM, iceM, snowlineM, baselineSnowlineM, tempOffsetC, yMin, yMax,
}: ValleyProfileChartProps) {
  const xMax = distanceKm[distanceKm.length - 1] || 1;
  const x = (d: number) => PAD.left + (d / xMax) * (SIZE - PAD.left - PAD.right);
  const y = (v: number) => SIZE - PAD.bottom - ((v - yMin) / (yMax - yMin)) * (SIZE - PAD.top - PAD.bottom);
  const floor = SIZE - PAD.bottom;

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
      aria-label={t("glacier.chart.profileAria", { snowline: snowlineM })}>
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
