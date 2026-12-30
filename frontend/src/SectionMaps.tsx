import { mapControls, type Move } from "./sectionInteraction";
import { showPath, rocks } from "./sectionLesson";
import type { Point, SectionProfile, Setting, TraceKind } from "./crossSectionApi";

const colors = { divergent: "#50e5da", convergent: "#ff8873", transform: "#d5afff", fault: "#ffe486" };
const dark = "#102038";
const gold = "#ffc754";

// The world map wraps at 180°. A contact across the seam must never draw a
// line through the entire planet. Local y is already positive down.
function Trace({ points, kind, world, teeth }: {
  points: Point[]; kind: TraceKind; world?: boolean; teeth?: boolean;
}) {
  const d = points.map(([x, y], i) => {
    const move = i === 0 || (world && Math.abs(x - points[i - 1][0]) > 180);
    return (move ? "M" : "L") + x + " " + (world ? -y : y);
  }).join("");
  const width = world ? 0.85 : 8;
  return <g fill="none" strokeLinecap="round" strokeLinejoin="round"
    strokeDasharray={kind === "fault" ? [width * 2, width * 2].join(" ") : undefined}>
    <path d={d} stroke={dark} strokeWidth={width * 1.6}/>
    <path d={d} stroke={colors[kind]} strokeWidth={width}/>
    {kind === "divergent" && <path d={d} stroke={dark} strokeWidth={width * .36}/>}
    {teeth && points.map(([x, y], i) => {
      if (i % Math.max(1, Math.ceil(points.length / 9))) return null;
      const [a, b] = points[i - 1] ?? points[i], [c, d] = points[i + 1] ?? points[i];
      const angle = Math.atan2(c - a, b - d) * 180 / Math.PI;
      return <path key={i} transform={"translate(" + x + " " + y + ") rotate(" + angle + ")"}
        d="M0 -13L27 0L0 13Z" fill={colors.convergent}/>;
    })}
  </g>;
}

function Ring({ point: [x, y], r }: { point: Point; r: number }) {
  return <g fill="none" transform={"translate(" + x + " " + y + ")"}>
    <circle r={r} stroke={dark} strokeWidth={r * .52}/>
    <circle r={r} stroke="white" strokeWidth={r * .24}/>
  </g>;
}

function SettingMark({ kind }: { kind: Setting }) {
  if (kind === "tail") return <circle r="2" fill={gold}/>;
  return <path d={kind === "divergent" ? "M-3 2L-1 -2V2ZM3 2L1 -2V2Z" : "M-3 2L0 -2.5L3 2Z"}
    fill={colors[kind]}/>;
}

export function WorldMap({ data, mini, lesson, move }: { data: SectionProfile; move: Move; mini?: boolean; lesson: boolean }) {
  const [x, y] = data.position;
  return <svg {...mapControls(data, move, true)} aria-label="World map · click or use arrow keys to move the cut" viewBox="-180 -90 360 180">
    {/* Both JPEG grids include the endpoints. Centre the outer pixels on the map edges. */}
    <image x={-180 - 180 / 399} y={-90 - 90 / 199} width={360 + 360 / 399} height={180 + 180 / 199}
      preserveAspectRatio="none" href={"data:image/jpeg;base64," + data.world_map}/>
    {!mini && <>
      {data.lines.map((line, i) => <Trace key={i} {...line} world/>)}
      {data.plumes.map(p => <circle key={p.id} cx={p.position[0]} cy={-p.position[1]} r="1.75"
        fill={p.kind === "head" ? dark : gold} stroke={p.kind === "head" ? gold : dark} strokeWidth=".7"/>)}
      {lesson && data.settings.map(s => <g key={s.kind} transform={"translate(" + s.position[0] + " " + -s.position[1] + ")"}>
        <circle r="4" fill={dark}/><SettingMark kind={s.kind}/>
      </g>)}
    </>}
    <Ring point={[x, -y]} r={mini ? 13 : 6}/>
  </svg>;
}

function SlideArrows({ slip }: { slip: number }) {
  return <g fill="white" stroke={dark} strokeWidth="4" transform={"scale(1 " + Math.sign(slip) + ")"}>
    <path d="M-80 -180L-110 -128H-90V-50H-70V-128H-50Z"/>
    <path d="M80 180L110 128H90V50H70V128H50Z"/>
  </g>;
}

export function LocalMap({ data, move }: { data: SectionProfile; move: Move }) {
  return <svg {...mapControls(data, move, false)} aria-label="Local map · click or use arrow keys to move the cut" viewBox="-420 -280 840 560">
    <image x="-422.5" y="-282.5" width="845" height="565" preserveAspectRatio="none"
      href={"data:image/jpeg;base64," + data.terrain}/>
    {data.local.map(line => <Trace key={line.kind + line.id} {...line} teeth={line.selected && data.lower !== null && line.kind === "convergent"}/>)}
    <path d="M-300 0H300" stroke={dark} strokeWidth="12"/>
    <path d="M-300 0H300" stroke="white" strokeWidth="5"/>
    {[-300, 300].map(x => <g key={x}>
      <circle cx={x} r="31" fill={dark} stroke="white" strokeWidth="4"/>
      <text x={x} y="13" textAnchor="middle" fontSize="39" fill="white">{x < 0 ? "A" : "B"}</text>
    </g>)}
    {data.kind === "transform" && data.slip !== 0 && <SlideArrows slip={data.slip}/>}
    <Ring point={[0, 0]} r={32}/>
    {data.kind === "volcano" && <path d="M-17 12L0 -17L17 12Z" fill="#ff8873" stroke={dark} strokeWidth="4"/>}
    {(data.kind === "tail" || data.kind === "head") && <circle r="13" fill={gold} stroke={dark} strokeWidth="4"/>}
  </svg>;
}

const names = { convergent: "Converging", divergent: "Spreading", transform: "Sliding", fault: "Fault within plate" };

function MotionKey({ data }: { data: SectionProfile }) {
  if (!data.pair || (data.kind === "transform" && data.slip === 0)) return null;
  return <>
    {data.kind === "transform" && <span>⊗ Away · ⊙ Toward you</span>}
    {data.kind !== "convergent" && data.lower !== null && data.owners[40] === data.lower &&
      <span>A · attached plate {data.lower}</span>}
    <span>Arrows · relative motion</span>
  </>;
}

export function SectionLegend({ data, wide, lesson }: { data: SectionProfile; wide: boolean; lesson: boolean }) {
  const lines = new Set((wide ? data.lines : data.local).map(line => line.kind));
  return <div className="section-legend" aria-label="Legend">
    {!wide && Object.entries(rocks).map(([name, color]) =>
      <span key={name}><i className="rock" style={{ background: color }}/>{name}</span>)}
    {Array.from(lines).map(kind => <span key={kind}>
      <i style={{ borderTop: "3px " + (kind === "fault" ? "dashed" : kind === "divergent" ? "double" : "solid") + " " + colors[kind] }}/>
      {names[kind]}</span>)}
    {!data.counts.boundary && wide && <span>White lines · unclassified plate edges</span>}
    <span>○ Cut centre</span>
    {wide ? <>
      <span style={{ color: gold }}>● Tail · ○ Plume head</span>
      {lesson && data.settings.map(s => <span key={s.kind}>
        <svg width="21" height="18" viewBox="-4 -3 8 6"><SettingMark kind={s.kind}/></svg>
        {{ convergent: "Arc", tail: "Hotspot", divergent: "Ridge" }[s.kind]} setting
      </span>)}
    </> : <>
      {data.lower !== null && data.kind === "convergent" && <span>▶ Teeth on upper plate</span>}
      <MotionKey data={data}/>
      {data.kind === "volcano" && <span>▲ Volcano flag</span>}
      {data.kind === "fault" && <span>Yellow dot · fault crossing</span>}
      {data.kind === "tail" && <span>Gold · plume axis</span>}
      {data.kind === "head" && <span>Gold · {data.footprint_km === null ? "plume head position" : "plume head radius"}</span>}
      {lesson && showPath(data) && <span>Dashed gold · teaching sketch</span>}
    </>}
  </div>;
}
