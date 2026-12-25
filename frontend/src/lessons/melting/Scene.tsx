// The cross-section (from the model) and the melting chart (from the textbook), drawn in one picture so that the same
// depth is at the same height in both (#1219). One drawing unit is one kilometre, sideways and down.

import { useId } from "react";
import { formatNumber, t } from "../i18n";
import { dryMeltC, wetMeltC, risingTempC, type RisingKind } from "./meltingCurve";
import { atAxis, slabDepthAt, type Site, type Slab } from "./meltingModel";

const DEPTH_KM = 200;
const TOP = 46;
const LEFT = 40;
const SECTION_KM = 600;
const CHART_LEFT = LEFT + SECTION_KM + 56;
const CHART_W = 240;
const T_MIN = 800;
const T_MAX = 1800;

export interface Rock {
  xKm: number;
  depthKm: number;
  melting: boolean;
  // The mark on the melting chart, or null for the sinking plate, whose curves are not these.
  tempC: number | null;
}

export interface SceneProps {
  site: Site;
  rock?: Rock | null;
  // Draws the rising rock's path on the chart: which rock, and the temperature change.
  rise?: { kind: RisingKind; fromKm: number; offsetC: number } | null;
  wet?: boolean;
  marker?: { xKm: number; label: string } | null;
  showPlate?: boolean;
  // One half of the picture, for a screen too narrow to show them side by side.
  part?: "section" | "chart";
}

// The stretch of the drawing each half shows, as [left, width].
const PARTS = {
  section: [0, LEFT + SECTION_KM + 8],
  chart: [CHART_LEFT - LEFT, CHART_W + LEFT + 14],
} as const;

const y = (depth: number) => TOP + depth;
const tx = (c: number) => CHART_LEFT + ((Math.min(T_MAX, Math.max(T_MIN, c)) - T_MIN) / (T_MAX - T_MIN)) * CHART_W;

function line(points: [number, number][]): string {
  return points.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join(" ");
}

// A band between two depth profiles.
function band(xs: number[], upper: number[], lower: number[], x: (km: number) => number): string {
  const top = xs.map((km, i): [number, number] => [x(km), y(upper[i])]);
  const bottom = xs.map((km, i): [number, number] => [x(km), y(lower[i])]).reverse();
  return `${line([...top, ...bottom])} Z`;
}

// The sinking plate: its top surface from the model, and the underside one thickness away, measured across it.
function slabPath(slab: Slab, x: (km: number) => number): string {
  const pts = slab.distance_km.map((km, i) => [km, slab.top_depth_km[i]] as const);
  const bottom = pts.map(([km, depth], i): [number, number] => {
    const a = pts[Math.max(0, i - 1)];
    const b = pts[Math.min(pts.length - 1, i + 1)];
    const length = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
    return [x(km - (slab.thickness_km * (b[1] - a[1])) / length), y(depth + (slab.thickness_km * (b[0] - a[0])) / length)];
  });
  const top = pts.map(([km, depth]): [number, number] => [x(km), y(depth)]);
  return `${line([...top, ...bottom.reverse()])} Z`;
}

export function Scene({ site, rock, rise, wet, marker, showPlate = true, part }: SceneProps) {
  const [left, width] = part ? PARTS[part] : [0, CHART_LEFT + CHART_W + 14];
  // Alone on a narrow screen, the scale bar drops below the depth label instead of running into it.
  const scaleY = y(DEPTH_KM) + (part === "section" ? 36 : 14);
  const clip = useId();
  const chartClip = useId();
  const slabClip = useId();
  const { profile } = site;
  const start = profile.distance_km[0];
  const x = (km: number) => LEFT + (km - start);
  const water = atAxis(site, "surface_depth_km");
  const zeros = profile.distance_km.map(() => 0);
  const curve = (at: (d: number) => number | null, from: number, to: number) => {
    const points: [number, number][] = [];
    for (let d = from; d <= to; d += 2) {
      const c = at(d);
      if (c !== null) points.push([tx(c), y(d)]);
    }
    return line(points);
  };
  return (
    <svg className="melting-scene" data-part={part} viewBox={`${left} 0 ${width} ${TOP + DEPTH_KM + (part === "section" ? 46 : 30)}`} role="img"
      aria-label={t("melting.scene.alt")}>
      <clipPath id={clip}><rect x={LEFT} y={0} width={SECTION_KM} height={TOP + DEPTH_KM} /></clipPath>
      {/* The sinking plate is drawn from the trench on; before it, the slice already shows that plate, flat. */}
      <clipPath id={slabClip}><rect x={x(0)} y={TOP} width={Math.max(0, LEFT + SECTION_KM - x(0))} height={DEPTH_KM} /></clipPath>
      <clipPath id={chartClip}><rect x={CHART_LEFT} y={TOP} width={CHART_W} height={DEPTH_KM} /></clipPath>
      <g clipPath={`url(#${clip})`}>
        <rect className="melting-mantle" x={LEFT} y={TOP} width={SECTION_KM} height={DEPTH_KM} />
        <path className="melting-sea" d={band(profile.distance_km, zeros, profile.surface_depth_km, x)} />
        {showPlate && <path className="melting-lid" d={band(profile.distance_km, profile.crust_base_depth_km, profile.plate_base_depth_km, x)} />}
        {showPlate && <path className="melting-crust" d={band(profile.distance_km, profile.surface_depth_km, profile.crust_base_depth_km, x)} />}
        {site.slab && <path className="melting-slab" clipPath={`url(#${slabClip})`} d={slabPath(site.slab, x)} />}
        {site.kind === "hotspot" && (
          <g className="melting-drawn">
            <path d={`M${x(-22)} ${y(water)} L${x(-4)} ${y(water) - 18} L${x(4)} ${y(water) - 18} L${x(22)} ${y(water)}`} />
            <text x={x(0)} y={y(water) - 22} textAnchor="middle">{t("melting.scene.sketch")}</text>
          </g>
        )}
        {marker && (
          <g className="melting-marker">
            <path d={`M${x(marker.xKm) - 8} ${TOP - 2} L${x(marker.xKm)} ${TOP - 18} L${x(marker.xKm) + 8} ${TOP - 2} Z`} />
            <text x={x(marker.xKm)} y={TOP - 22} textAnchor="middle">{marker.label}</text>
            <line x1={x(marker.xKm)} x2={x(marker.xKm)} y1={TOP} y2={site.slab ? y(slabDepthAt(site.slab, marker.xKm)) : y(DEPTH_KM)} />
          </g>
        )}
        {rock && <circle className="melting-rock" data-melting={rock.melting || undefined} cx={x(rock.xKm)} cy={y(rock.depthKm)} r={8} />}
      </g>
      {[0, 50, 100, 150, 200].map((d) => (
        <g key={d} className="melting-axis">
          <line x1={LEFT - 4} x2={LEFT} y1={y(d)} y2={y(d)} />
          <line x1={CHART_LEFT} x2={CHART_LEFT + CHART_W} y1={y(d)} y2={y(d)} data-grid />
          <text x={LEFT - 7} y={y(d) + 4} textAnchor="end">{formatNumber(d)}</text>
          <text x={CHART_LEFT - 7} y={y(d) + 4} textAnchor="end">{formatNumber(d)}</text>
        </g>
      ))}
      <g className="melting-axis">
        <text x={LEFT} y={12}>{t("melting.scene.sectionTitle")}</text>
        <text x={CHART_LEFT} y={12}>{t("melting.scene.chartTitle")}</text>
        <text x={LEFT} y={y(DEPTH_KM) + 20}>{t("melting.scene.depthAxis")}</text>
        <line x1={LEFT + SECTION_KM - 110} x2={LEFT + SECTION_KM - 10} y1={scaleY} y2={scaleY} data-scale />
        <text x={LEFT + SECTION_KM - 115} y={scaleY + 4} textAnchor="end">{t("melting.scene.scale")}</text>
        {[800, 1200, 1600].map((c) => (
          <text key={c} x={tx(c)} y={y(DEPTH_KM) + 14} textAnchor={c === T_MIN ? "start" : "middle"}>{formatNumber(c)}</text>
        ))}
        <text x={CHART_LEFT + CHART_W} y={y(DEPTH_KM) + 28} textAnchor="end">{t("melting.scene.tempAxis")}</text>
      </g>
      <g clipPath={`url(#${chartClip})`}>
        <path className="melting-dry" d={curve((d) => dryMeltC(d, water), 0, DEPTH_KM)} />
        {wet && <path className="melting-wet" d={curve((d) => wetMeltC(d, water), 10, DEPTH_KM)} />}
        {rise && <path className="melting-rise" d={curve((d) => risingTempC(rise.kind, d, rise.offsetC), atAxis(site, "plate_base_depth_km"), rise.fromKm)} />}
        {rock && rock.tempC !== null && <circle className="melting-rock" data-melting={rock.melting || undefined} cx={tx(rock.tempC)} cy={y(rock.depthKm)} r={8} />}
      </g>
    </svg>
  );
}

type Swatch = { swatch: string; label: Parameters<typeof t>[0]; shown: (scene: SceneProps) => boolean };
const always = () => true;
const hasRock = (scene: SceneProps) => !!scene.rock;
// Only what is on screen is named.
const KEY: Swatch[] = [
  { swatch: "sea", label: "melting.key.sea", shown: always },
  { swatch: "crust", label: "melting.key.crust", shown: always },
  { swatch: "lid", label: "melting.key.lid", shown: always },
  { swatch: "slab", label: "melting.key.slab", shown: (scene) => !!scene.site.slab },
  { swatch: "mantle", label: "melting.key.mantle", shown: always },
  { swatch: "solid", label: "melting.key.solidRock", shown: hasRock },
  { swatch: "melt", label: "melting.key.meltingRock", shown: hasRock },
  { swatch: "dry", label: "melting.key.dry", shown: always },
  { swatch: "wet", label: "melting.key.wet", shown: (scene) => !!scene.wet },
  { swatch: "rise", label: "melting.key.rise", shown: (scene) => !!scene.rise },
];

export function SceneKey({ scene }: { scene: SceneProps }) {
  return (
    <>
      <ul className="melting-key">
        {KEY.filter((entry) => entry.shown(scene)).map((entry) => (
          <li key={entry.swatch}><span className="melting-swatch" data-swatch={entry.swatch} />{t(entry.label)}</li>
        ))}
      </ul>
      <p className="lesson-note">{t("melting.scene.sources")}</p>
    </>
  );
}
