// The rain across the range, drawn to match the map beside it (#1221): the rain curve coloured with the
// map's own ramp, the ground under it in grey and the crest a white line as on the map. The picture is the
// same for both winds; a small arrow shows which way the wind blows. Before the student has seen the rain, only the ground is drawn.

import { formatNumber, t } from "../i18n";
import {
  BAND_FAR_KM, BAND_NEAR_KM, BAND_WORDS, bandGuess, bandRole, rainColor, windAngle, type PredictionId, type RainRun,
} from "./rainShadowModel";

const W = 480;
const PAD = { left: 56, right: 14, top: 40, bottom: 50 };
const GAP = 26;
const RAIN_SHARE = 0.58;
// The ground axis is fixed so turning the wind never changes the scale.
const GROUND_MAX_M = 5000;
const GROUND = "rgb(150 150 150)";

export interface RainChartProps {
  run: RainRun;
  // False before the rain is shown (steps 1 and 2): the ground only.
  showRain: boolean;
  // The rain axis (mm a year), fixed over both winds.
  rainMax: number;
  // The student's guess, marked on the two bands either side of the crest.
  choice: PredictionId | null;
}

export function RainChart({ run, showRain, rainMax, choice }: RainChartProps) {
  const { distanceKm, rainMm, heightM, ramp } = run;
  const reach = Math.max(...distanceKm.map(Math.abs)) || 1;
  const plotW = W - PAD.left - PAD.right;
  const x = (d: number) => PAD.left + ((d + reach) / (2 * reach)) * plotW;
  const bottom = showRain ? 430 : 330;
  const plotH = bottom - PAD.top - PAD.bottom;
  const rainH = showRain ? plotH * RAIN_SHARE : 0;
  const groundTop = PAD.top + (showRain ? rainH + GAP : 0);
  const groundBottom = bottom - PAD.bottom;
  const yRain = (mm: number) => PAD.top + rainH - (Math.min(mm, rainMax) / rainMax) * rainH;
  const yGround = (m: number) => groundBottom - (Math.min(Math.max(m, 0), GROUND_MAX_M) / GROUND_MAX_M) * (groundBottom - groundTop);
  const groundPath = `M${x(distanceKm[0]).toFixed(1)},${groundBottom} `
    + distanceKm.map((d, i) => `L${x(d).toFixed(1)},${yGround(heightM[i]).toFixed(1)}`).join(" ")
    + ` L${x(distanceKm[distanceKm.length - 1]).toFixed(1)},${groundBottom} Z`;
  // The two bands, one each side of the crest. Which is upwind depends on the arrows, so a guess is marked by role.
  const band = (side: "left" | "right") => {
    const from = side === "left" ? -BAND_FAR_KM : BAND_NEAR_KM;
    const guess = bandGuess(choice, bandRole(run, side));
    return (
      <g key={side}>
        <rect x={x(from)} y={PAD.top} width={x(from + BAND_FAR_KM - BAND_NEAR_KM) - x(from)} height={rainH} className="lesson-band" />
        {guess && (
          <text x={(x(from) + x(from + BAND_FAR_KM - BAND_NEAR_KM)) / 2} y={PAD.top - 6} textAnchor="middle" className="lesson-tick lesson-band-label">
            {t(BAND_WORDS[guess])}
          </text>
        )}
      </g>
    );
  };
  const description = showRain
    ? t("rain.chart.altRain", { upwind: formatNumber(run.upwindMm), lee: formatNumber(run.leeMm) })
    : t("rain.chart.altGround");
  return (
    <svg className="lesson-chart" viewBox={`0 0 ${W} ${bottom}`} role="img" aria-label={description}>
      {showRain && (
        <>
          {band("left")}
          {band("right")}
          <line x1={PAD.left} x2={PAD.left} y1={PAD.top} y2={PAD.top + rainH} className="lesson-axis" />
          <line x1={PAD.left} x2={W - PAD.right} y1={PAD.top + rainH} y2={PAD.top + rainH} className="lesson-axis" />
          {rainMm.slice(1).map((mm, j) => (
            <path key={j} d={`M${x(distanceKm[j]).toFixed(1)},${yRain(rainMm[j]).toFixed(1)} L${x(distanceKm[j + 1]).toFixed(1)},${yRain(mm).toFixed(1)}`}
              className="lesson-line" data-line="rain" stroke={rainColor(ramp, (mm + rainMm[j]) / 2)} />
          ))}
          <text x={PAD.left - 8} y={PAD.top + 4} textAnchor="end" className="lesson-tick">{formatNumber(rainMax)}</text>
          <text x={PAD.left - 8} y={PAD.top + rainH + 4} textAnchor="end" className="lesson-tick">0</text>
          <text transform={`translate(13 ${PAD.top + rainH / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">{t("rain.chart.rainAxis")}</text>
        </>
      )}
      <path d={groundPath} fill={GROUND} />
      <line x1={PAD.left} x2={PAD.left} y1={groundTop} y2={groundBottom} className="lesson-axis" />
      <line x1={PAD.left} x2={W - PAD.right} y1={groundBottom} y2={groundBottom} className="lesson-axis" />
      <text x={PAD.left - 8} y={groundTop + 4} textAnchor="end" className="lesson-tick">{formatNumber(GROUND_MAX_M)}</text>
      <text x={PAD.left - 8} y={groundBottom + 4} textAnchor="end" className="lesson-tick">0</text>
      <text transform={`translate(13 ${(groundTop + groundBottom) / 2}) rotate(-90)`} textAnchor="middle" className="lesson-tick">{t("rain.chart.groundAxis")}</text>
      <line x1={x(0)} x2={x(0)} y1={showRain ? PAD.top : groundTop} y2={groundBottom} className="lesson-crest" data-part="edge" />
      <line x1={x(0)} x2={x(0)} y1={showRain ? PAD.top : groundTop} y2={groundBottom} className="lesson-crest" data-part="line" />
      <g transform={`translate(${PAD.left + 4} 10) rotate(${windAngle(run)} 22 0)`} aria-hidden="true">
        <path d="M0 0H40M32 -6L40 0L32 6" className="lesson-wind-mark" />
      </g>
      <text x={PAD.left} y={bottom - 28} textAnchor="start" className="lesson-tick">{t("rain.chart.leftEnd", { km: Math.round(reach) })}</text>
      <text x={x(0)} y={bottom - 28} textAnchor="middle" className="lesson-tick">{t("rain.chart.crest")}</text>
      <text x={W - PAD.right} y={bottom - 28} textAnchor="end" className="lesson-tick">{t("rain.chart.rightEnd", { km: Math.round(reach) })}</text>
      <text x={(PAD.left + W - PAD.right) / 2} y={bottom - 8} textAnchor="middle" className="lesson-tick">{t("rain.chart.xAxis")}</text>
    </svg>
  );
}
