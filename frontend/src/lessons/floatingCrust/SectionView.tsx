import { formatNumber, t } from "../i18n";
import { axes, shoreText, base, coastZoom, measurements, mountain, type Coast, type Plot, type Section } from "./floatingCrustModel";

const WIDTH = 576;

interface ViewProps {
  coast: Coast;
  frame: Section;
}

function Profile({ coast, frame, plot, label }: ViewProps & { plot: Plot; label: string }) {
  const { x, y, line } = axes(plot, WIDTH);
  const km = coast.distance_km;
  const isBase = plot === base;
  const zoom = plot === coastZoom;
  const values = isBase ? frame.base_rise_m : frame.surface_m;
  const points = line(km, values);
  const at = zoom ? coast.marker_km : 0;
  const mark = y(values[km.indexOf(at)]);
  const h = plot.height;
  return <svg className="crust-plot" viewBox={`-76 -14 676 ${h + 48}`} role="img" aria-label={label}>
    <rect width={WIDTH} height={h} fill="var(--crust-sky)" />
    {!isBase && <rect y={y(0)} width={WIDTH} height={h - y(0)} fill="var(--crust-water)" />}
    <polygon points={`0,${h} ${points} ${WIDTH},${h}`} fill={isBase ? "var(--accent-soft)" : "var(--crust-rock)"} />
    {plot === mountain && <rect x={x(coastZoom.left)} width={x(coastZoom.right) - x(coastZoom.left)}
      y={y(coastZoom.max)} height={y(coastZoom.min) - y(coastZoom.max)} fill="none" stroke="var(--accent)" strokeWidth={2} />}
    {plot.heights.map((m) => <g key={m} transform={`translate(0 ${y(m)})`}>
      <line x2={WIDTH} stroke={m === 0 ? "var(--accent)" : "var(--muted)"} opacity={m === 0 ? 0.85 : 0.22} />
      <text x={-9} dy="0.34em" textAnchor="end">{m === 0 ? t("crust.chart.zero") : formatNumber(m)}</text>
    </g>)}
    {plot.ticks.map((d) => <g key={d} transform={`translate(${x(d)} ${h})`}>
      <path d="M0 0v5" stroke="currentColor" />
      <text y={24} textAnchor="middle">{formatNumber(d)}</text>
    </g>)}
    <text x={WIDTH + 14} y={h + 24} textAnchor="end">{t("crust.chart.km")}</text>
    {!isBase && frame.removed_m > 0 &&
      <polyline points={line(km, coast.frames[0].surface_m)} className="crust-original" />}
    <polyline points={points} className="lesson-line" stroke={isBase ? "var(--accent)" : "var(--crust-line)"} />
    <line x1={x(at)} x2={x(at)} y2={h} stroke="var(--ink)" strokeDasharray="3 4" />
    <circle cx={x(at)} cy={mark} r={zoom ? 7 : 5} fill={zoom ? "var(--crust-dot)" : "var(--ink)"} stroke="white" strokeWidth={2} />
  </svg>;
}

export function SectionView({ coast, frame }: ViewProps) {
  const { height, markerHeight, rise } = measurements(coast, frame);
  const summit = t("crust.chart.summit", { height: formatNumber(height) });
  const marker = t("crust.chart.marker", { distance: formatNumber(coast.marker_km) });
  const water = t(markerHeight > 0 ? "crust.chart.above" : "crust.chart.below", { height: formatNumber(Math.abs(markerHeight)) });
  const uplift = rise === 0 ? t("crust.chart.still") : t("crust.chart.rise", { rise: formatNumber(rise) });
  return <div className="crust-section">
    <div className="crust-legend">
      <span data-key="rock">{t("crust.chart.land")}</span>
      <span data-key="sea">{t("crust.chart.water")}</span>
      {frame.removed_m > 0 && <span data-key="start">{t("crust.chart.original")}</span>}
    </div>
    <div className="crust-caption"><strong>{t("crust.chart.mountain")}</strong><span>{summit}</span></div>
    <Profile coast={coast} frame={frame} plot={mountain} label={summit} />
    <div className="crust-caption"><strong>{t("crust.chart.coast")}</strong><span>{t("crust.chart.shore", { range: shoreText(frame) })}</span></div>
    <Profile coast={coast} frame={frame} plot={coastZoom} label={t("crust.chart.markerAlt", { distance: formatNumber(coast.marker_km), position: water })} />
    <div className="crust-marker" aria-live="polite"><strong>{marker}</strong> <span>{water}</span></div>
    <div className="crust-caption"><strong>{t("crust.chart.base")}</strong><span>{uplift}</span></div>
    <Profile coast={coast} frame={frame} plot={base} label={uplift} />
    <p className="lesson-note">{t("crust.chart.axes")} {t("crust.chart.change")}</p>
  </div>;
}
