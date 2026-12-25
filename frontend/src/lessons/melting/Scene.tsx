// The cross-section (from the model) and the melting chart (from the textbook), drawn in one picture so that the same
// depth is at the same height in both (#1219). One drawing unit is one kilometre, sideways and down.

import { useId } from "react";
import { formatNumber, t } from "../i18n";
import { dryMeltC, wetMeltC, risingTempC, type RisingKind } from "./meltingCurve";
import { atAxis, lowerFace, slabDepthAt, waterAboveRockKm, type Site, type Slab } from "./meltingModel";

const DEPTH_KM = 200;
const TOP = 62;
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
  const top = slab.distance_km.map((km, i): [number, number] => [x(km), y(slab.top_depth_km[i])]);
  const bottom = lowerFace(slab).map(([km, depth]): [number, number] => [x(km), y(depth)]).reverse();
  return `${line([...top, ...bottom])} Z`;
}

// The model's volcano is a low swelling under about 3 km of water, too slight to see at this scale. The sketch is an
// inset above the slice, not to scale, with its whole height under the water.
function UnderseaSketch({ x, floor }: { x: number; floor: number }) {
  const bed = TOP - 8;
  return (
    <g className="melting-drawn">
      <rect className="melting-sea" x={x - 48} y={bed - 26} width={96} height={26} />
      <path data-dome d={`M${x - 42} ${bed} C${x - 18} ${bed - 3} ${x - 14} ${bed - 18} ${x} ${bed - 18} C${x + 14} ${bed - 18} ${x + 18} ${bed - 3} ${x + 42} ${bed} Z`} />
      <line x1={x} x2={x} y1={bed} y2={floor} />
      <text x={x + 56} y={bed - 8}>{t("melting.scene.sketch")}</text>
    </g>
  );
}

export function Scene({ site, rock, rise, wet, marker, part }: SceneProps) {
  const [left, width] = part ? PARTS[part] : [0, CHART_LEFT + CHART_W + 14];
  // Alone on a narrow screen, the scale bar drops below the depth label instead of running into it.
  const scaleY = y(DEPTH_KM) + (part === "section" ? 36 : 14);
  const clip = useId();
  const chartClip = useId();
  const slabClip = useId();
  const { profile } = site;
  const start = profile.distance_km[0];
  const x = (km: number) => LEFT + (km - start);
  const water = waterAboveRockKm(site);
  const zeros = profile.distance_km.map(() => 0);
  const curve = (at: (d: number) => number | null, from: number, to: number) => {
    const points: [number, number][] = [];
    // Every 2 km, and the far end itself, so a line reaches the dot that stands there.
    for (let d = from; d < to + 2; d += 2) {
      const depth = Math.min(d, to);
      const c = at(depth);
      if (c !== null) points.push([tx(c), y(depth)]);
    }
    return line(points);
  };
  return (
    <svg className="melting-scene" data-part={part} viewBox={`${left} 0 ${width} ${TOP + DEPTH_KM + (part === "section" ? 46 : 36)}`} role="img"
      aria-label={t(part ? (part === "section" ? "melting.scene.altSlice" : "melting.scene.altChart") : "melting.scene.alt")}>
      <clipPath id={clip}><rect x={LEFT} y={0} width={SECTION_KM} height={TOP + DEPTH_KM} /></clipPath>
      {/* The sinking plate is drawn from the trench on; before it, the slice already shows that plate, flat. */}
      <clipPath id={slabClip}><rect x={x(0)} y={TOP} width={Math.max(0, LEFT + SECTION_KM - x(0))} height={DEPTH_KM} /></clipPath>
      <clipPath id={chartClip}><rect x={CHART_LEFT} y={TOP} width={CHART_W} height={DEPTH_KM} /></clipPath>
      <g clipPath={`url(#${clip})`}>
        <rect className="melting-mantle" x={LEFT} y={TOP} width={SECTION_KM} height={DEPTH_KM} />
        <path className="melting-sea" d={band(profile.distance_km, zeros, profile.surface_depth_km, x)} />
        <path className="melting-lid" d={band(profile.distance_km, profile.crust_base_depth_km, profile.plate_base_depth_km, x)} />
        <path className="melting-crust" d={band(profile.distance_km, profile.surface_depth_km, profile.crust_base_depth_km, x)} />
        {site.slab && <path className="melting-slab" clipPath={`url(#${slabClip})`} d={slabPath(site.slab, x)} />}
        {site.kind === "hotspot" && <UnderseaSketch x={x(0)} floor={y(water)} />}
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
        <text x={LEFT} y={18}>{t("melting.scene.sectionTitle")}</text>
        <text x={CHART_LEFT} y={18}>{t("melting.scene.chartTitle")}</text>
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
