import { PAINT_HEIGHT, PAINT_WIDTH } from "./paintCanvas";
import { ARROW_PX_PER_CM_PER_YR, type PlateCrust, type PlateLabels, type PlateMotion, type PlateSettings } from "./plateLabels";

// The painter's Motion and Crust steps draw over the map in its own pixel coordinates: an
// arrow per moving plate, or a caption per plate naming its crust type (#1161).

const CRUST_LABELS: Record<PlateCrust, string> = { auto: "Auto", continental: "Continental", oceanic: "Oceanic" };

// Each arrow is drawn again one map width to either side, so one crossing the left or right
// edge (the same meridian) shows on both.
const WRAP_OFFSETS = [-PAINT_WIDTH, 0, PAINT_WIDTH];

function Arrow({ motion, dim }: { motion: PlateMotion; dim?: boolean }) {
  const x1 = motion.x + motion.east * ARROW_PX_PER_CM_PER_YR;
  const y1 = motion.y - motion.north * ARROW_PX_PER_CM_PER_YR;
  const speed = Math.hypot(motion.east, motion.north);
  return (
    <g opacity={dim ? 0.6 : 1}>
      {WRAP_OFFSETS.map((dx) => (
        <g key={dx} transform={`translate(${dx} 0)`}>
          <line x1={motion.x} y1={motion.y} x2={x1} y2={y1} stroke="#000" strokeWidth={9} strokeLinecap="round" opacity={0.45} />
          <line x1={motion.x} y1={motion.y} x2={x1} y2={y1} stroke="#ffd34d" strokeWidth={5} strokeLinecap="round" markerEnd="url(#plate-arrow-head)" />
          <circle cx={motion.x} cy={motion.y} r={6} fill="#ffd34d" stroke="#000" strokeWidth={2} />
          <text x={x1 + 8} y={y1 - 8} fill="#fff" stroke="#000" strokeWidth={4} paintOrder="stroke" fontSize={22} fontWeight={600}>
            {speed.toFixed(1)} cm/yr
          </text>
        </g>
      ))}
    </g>
  );
}

interface Props {
  step: "motion" | "crust";
  plates: PlateLabels;
  settings: PlateSettings[];
  // The arrow being dragged, before it's committed.
  dragArrow: PlateMotion | null;
  // Which crust "auto" resolves to on each plate (it has painted land).
  hasLand: boolean[];
}

export default function PlateMarksOverlay({ step, plates, settings, dragArrow, hasLand }: Props) {
  return (
    <svg viewBox={`0 0 ${PAINT_WIDTH} ${PAINT_HEIGHT}`} preserveAspectRatio="none" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
      <defs>
        <marker id="plate-arrow-head" viewBox="0 0 10 10" refX={5} refY={5} markerWidth={3.2} markerHeight={3.2} orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill="#ffd34d" stroke="#000" strokeWidth={1} />
        </marker>
      </defs>
      {step === "motion" && settings.map((s, p) => s.motion && <Arrow key={p} motion={s.motion} dim={dragArrow !== null} />)}
      {step === "motion" && dragArrow && <Arrow motion={dragArrow} />}
      {step === "crust" &&
        plates.anchors.map((a, p) => {
          const crust = settings[p]?.crust ?? "auto";
          const label = crust === "auto" ? `Auto (${hasLand[p] ? "continental" : "oceanic"})` : CRUST_LABELS[crust];
          return (
            <text key={p} x={a.x} y={a.y} textAnchor="middle" dominantBaseline="middle" fill="#fff" stroke="#000" strokeWidth={5} paintOrder="stroke" fontSize={24} fontWeight={600}>
              {label}
            </text>
          );
        })}
    </svg>
  );
}
