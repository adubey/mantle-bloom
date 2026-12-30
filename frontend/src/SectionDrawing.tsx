import { usePan, type Move } from "./sectionInteraction";
import { rocks, arcPocket, setting, showPath } from "./sectionLesson";
import { useId } from "react";
import type { Point, SectionProfile, Setting } from "./crossSectionApi";

type Slab = SectionProfile["slabs"][number];
type View = { data: SectionProfile; lesson: boolean };

function band(top: Point[], base: Point[]) {
  return top.concat([...base].reverse()).join(" ");
}

// The smoothed trench can fall between ownership samples (#1427). Only
// mask the incoming side, so the contact with the upper plate stays visible.
function outsideSource({ owners, surface, base }: SectionProfile, slab: Slab) {
  const trench = slab.top[0][0];
  const incomingLeft = slab.base[0][0] < trench;
  let path = "M-300 -25H300V300H-300Z";
  for (let start = 0; start < owners.length;) {
    let end = start + 1;
    while (end < owners.length && owners[end] === owners[start]) end++;
    // Split the space between neighbouring samples at its midpoint.
    const left = Math.max(incomingLeft ? -300 : trench, (start - .5) * 5 - 300);
    const right = Math.min(incomingLeft ? trench : 300, (end - .5) * 5 - 300);
    if (owners[start] === slab.source && left < right) {
      path += "M" + band(edge(surface, left, right), edge(base, left, right)) + "Z";
    }
    start = end;
  }
  return path;
}

function edge(depth: number[], left: number, right: number) {
  const at = (x: number): Point => {
    const i = (x + 300) / 5, lo = Math.floor(i);
    return [x, depth[lo] + (i - lo) * (depth[Math.ceil(i)] - depth[lo])];
  };
  const points = [at(left)];
  for (let x = (Math.floor(left / 5) + 1) * 5; x < right; x += 5) points.push(at(x));
  return [...points, at(right)];
}

function SlabBand({ slab, data }: { slab: Slab; data: SectionProfile }) {
  const { top, base, crust_fraction } = slab;
  const crust = top.map(([x, z], i): Point => [
    x + (base[i][0] - x) * crust_fraction, z + (base[i][1] - z) * crust_fraction,
  ]);
  const body = band(top, base);
  const clip = useId(), outline = useId();
  const [left, right] = slab.window;
  return <g clipPath={"url(#" + clip + ")"}>
    <defs>
      <clipPath id={clip}><rect x={left} y="-25" width={right - left} height="325"/></clipPath>
      <clipPath id={outline}><path clipRule="evenodd" d={outsideSource(data, slab)}/></clipPath>
    </defs>
    <polygon points={body} fill={rocks["Plate mantle"]}/>
    <polygon points={band(top, crust)} fill={rocks.Crust}/>
    <polygon points={body} fill="none" stroke="#000" strokeWidth="1.4" clipPath={"url(#" + outline + ")"}/>
  </g>;
}

function sides(data: SectionProfile) {
  const [a, b] = data.pair ?? [data.owners[40], data.owners[80]];
  const [left, right] = data.lower === b ? [b, a] : [a, b];
  return [data.owners[40] === left ? left : null, data.owners[80] === right ? right : null];
}

function Layers({ data }: { data: SectionProfile }) {
  const points = (depth: number[]) => edge(depth, -300, 300);
  const surface = points(data.surface), crust = points(data.crust), base = points(data.base);
  return <>
    <polygon points={band(crust, base)} fill={rocks["Plate mantle"]}/>
    <polygon points={band(surface, crust)} fill={rocks.Crust}/>
    <polyline points={base.join(" ")} fill="none" stroke="#312239" strokeWidth="1.4"/>
    <polyline points={crust.join(" ")} fill="none" stroke="#292b36"/>
    <polygon points={band(surface, points(data.surface.map(z => Math.min(z, 0))))} fill={rocks.Ocean}/>
    <polyline points={surface.join(" ")} fill="none" stroke="#f1e3d2"/>
  </>;
}

function ArcMelt({ data }: { data: SectionProfile }) {
  const best = arcPocket(data);
  if (!best) return null;
  return <g transform={"translate(" + best.x + " " + best.z + ")"} stroke="#ffdb6c" strokeDasharray="5 4">
    <ellipse rx="14" ry="7" fill="#ffb649"/>
    <path d={"M0 -7V" + (10 - best.z) + "m-6 9l6 -9l6 9"} fill="none" strokeWidth="3"/>
  </g>;
}

function Upwelling({ data, gradient }: { data: SectionProfile; gradient: string }) {
  const kind = data.kind;
  if (kind !== "divergent" && kind !== "tail" && kind !== "convergent") return null;
  if (kind === "convergent") return <ArcMelt data={data}/>;
  const top = data.base[60], half = kind === "tail" ? 38 : 78;
  return <g transform={"translate(0 " + top + ")"}>
    <path d={"M-" + half + " 320 Q-16 40 -94 0 Q0 -36 94 0 Q16 40 " + half + " 320Z"}
      fill={"url(#" + gradient + ")"} stroke="#ffdf84" strokeWidth="2" strokeDasharray="6 5"/>
    {[35, 94, 153, 212].map(y => <path key={y} transform={"translate(0 " + y + ")"}
      d="M0 33V0M-8 10L0 0L8 10" fill="none" stroke="#8c342a" strokeWidth="3"/>)}
  </g>;
}

function SurfaceMarks({ data }: { data: SectionProfile }) {
  const z = data.surface[60];
  if (data.kind === "volcano") return <path transform={"translate(0 " + z + ")"}
    d="M-15 0L0 -24L15 0Z" fill="#ff8873" stroke="white" strokeWidth="2"/>;
  if (data.kind === "fault") return <circle cy={z} r="7" fill="#ffe486" stroke="#271a18" strokeWidth="2"/>;
  if (data.kind === "tail" || data.kind === "head") return <circle cy={z} r="7" fill="#ffc754" stroke="#fff" strokeWidth="2"/>;
  if (!data.pair) return null;
  if (data.kind === "transform") return <>
    <circle cy={z} r="5" fill="#d5afff"/>
    {data.slip !== 0 && [-1, 1].map(side => <g key={side} transform={"translate(" + side * 56 + " -22)"}
      fill="#d5afff" stroke="#d5afff" strokeWidth="2.5">
      <circle r="13" fill="none"/>
      {side * data.slip < 0 ? <path d="M-8 -8L8 8M8 -8L-8 8"/> : <circle r="3"/>}
    </g>)}
  </>;
  const apart = data.kind === "divergent";
  return <g fill={apart ? "#50e5da" : "#ff8873"}>
    <circle cy={z} r="5"/>
    {[-1, 1].map(side => <path key={side}
      transform={"translate(" + side * 55 + " -22) scale(" + (apart ? side : -side) + " 1)"}
      d="M-30 -3H12V-10L30 0L12 10V3H-30Z"/>)}
  </g>;
}

export function SectionDrawing({ data, lesson, move }: View & { move: Move }) {
  const { shift, handlers } = usePan(data, move);
  const id = useId();
  const mantle = id + "mantle", gold = id + "gold";
  return <svg {...handlers} role="group" aria-label="Section A to B · drag or use left and right arrows to pan"
    viewBox="-356 -53 672 397" className="section-drawing">
    <defs>
      <linearGradient id={mantle} x2="0" y2="1">
        <stop stopColor="#471f32"/><stop offset=".6" stopColor="#a43c2c"/><stop offset="1" stopColor="#dc5d31"/>
      </linearGradient>
      <linearGradient id={gold}>
        <stop stopColor="#ee692b"/><stop offset=".5" stopColor="#ffe584"/><stop offset="1" stopColor="#ee692b"/>
      </linearGradient>
      <clipPath id={id}><rect x="-300" y="-25" width="600" height="325"/></clipPath>
    </defs>
    <g clipPath={"url(#" + id + ")"}>
      <g transform={"translate(" + shift + " 0)"}>
        <rect x="-300" width="600" height="300" fill={"url(#" + mantle + ")"}/>
        {lesson && data.kind !== "convergent" && <Upwelling data={data} gradient={gold}/>}
        <Layers data={data}/>
        {data.slabs.map(slab => <SlabBand key={slab.front} slab={slab} data={data}/>)}
        {data.kind === "head" && data.footprint_km !== null && <path d={"M-" + data.footprint_km + " " + data.base[60] + "H" + data.footprint_km}
          stroke="#ffc754" strokeWidth="6"/>}
        {data.kind === "tail" && !lesson && <path d="M0 0V300" stroke="#ffc754" strokeWidth="3" strokeDasharray="2 6"/>}
        {lesson && data.kind === "convergent" && <Upwelling data={data} gradient={gold}/>}
      </g>
      {[100, 200, 300].map(z => <path key={z} d={"M-300 " + z + "H300"} stroke="#fff8" strokeDasharray="3 5"/>)}
    </g>
    {!shift && <SurfaceMarks data={data}/>}
    <g fill="#bdcde1" textAnchor="end">
      <text x="-309" y="-22">km</text>
      {[0, 100, 200, 300].map(z => <text key={z} x="-309" y={z + 6}>{z}</text>)}
    </g>
    <g textAnchor="middle" fill="white" fontWeight="600">
      {shift ? <text y="-17">Pan {Math.round(Math.abs(shift))} km toward {shift > 0 ? "A" : "B"}</text>
        : [20, 100].map(i => <text key={i} x={i * 5 - 300} y="-17">Plate {data.owners[i]}</text>)}
      <text x="-290" y="329">A</text><text x="0" y="329">Depth below sea level</text><text x="290" y="329">B</text>
    </g>
  </svg>;
}

function recordedSources({ provenance }: SectionProfile) {
  if (!provenance) return " The flag records no cause.";
  const names = {
    continental_arc: "continental arc", hotspot_tail: "hotspot tail",
    decompression_melting: "decompression melting", early_rift: "early rift ignition",
    magmatic_opening: "opening of a mostly magmatic cell", unknown: "unknown",
  };
  const { marker, vent } = provenance;
  return (marker.length ? " Marker source: " + marker.map(s => names[s]).join(", ") + "." : "")
    + (vent.length ? " Vent source: " + vent.map(s => names[s]).join(", ") + "." : "");
}

const settings = {
  convergent: ["Volcanic arc", "Water released by a sinking slab helps the mantle above it melt. Melt can feed a chain of steep volcanoes."],
  divergent: ["Spreading ridge", "As plates separate, mantle rises between them and pressure falls. Melt can erupt through cracks along the ridge."],
  tail: ["Hotspot", "Rising hot rock can melt as pressure falls. Repeated eruptions can build a broad shield on the seafloor."],
};

function VolcanoSketch({ kind }: { kind: Setting }) {
  const shapes = {
    convergent: "M0 70L46 62L83 16L95 16L132 60L180 70",
    divergent: "M0 70L47 58L80 34L87 53L94 53L102 34L135 58L180 70",
    tail: "M0 70Q38 65 67 45Q90 35 113 45Q142 65 180 70",
  };
  return <svg role="img" aria-label={settings[kind][0] + " illustration"} viewBox="0 0 180 96">
    <rect width="180" height="96" fill="#123152"/>
    <path d={shapes[kind] + "V96H0Z"} fill="#97634e" stroke="#e8bc8d" strokeWidth="2"/>
    <path d={"M90 95V" + (kind === "convergent" ? 16 : kind === "tail" ? 40 : 53)} stroke="#ffbc4c" strokeWidth="5" strokeDasharray="6 4"/>
    <path d="M77 93Q90 73 103 93Z" fill="#ffc754"/>
  </svg>;
}

function slabText(slab: Slab) {
  const points = slab.top;
  const angle = (i: number) => {
    const [x, z] = points[i], [prevX, prevZ] = points[i - 1];
    return Math.round(Math.atan2(z - prevZ, Math.abs(x - prevX)) * 180 / Math.PI);
  };
  const first = angle(1), last = angle(points.length - 1);
  return " The slab dips " + first + "°" + (first === last ? "" : " near the surface and " + last + "° at depth")
    + ". Its tip reaches " + Math.round(points[points.length - 1][1]) + " km below sea level.";
}

function faultText(data: SectionProfile) {
  return "This " + data.context?.replaceAll("_", " ") + " fault dips " + data.dip?.toFixed(0)
    + "°. The dot marks its surface crossing. Its underground path is unresolved.";
}

function describe(data: SectionProfile, context: Setting | null) {
  const slab = data.slabs.find(s => s.front === data.id);
  const depth = data.surface[60];
  const relief = Math.abs(depth).toFixed(1) + " km " + (depth > 0 ? "below" : "above") + " sea level.";
  const attached = data.pair && slab ? " Plate " + slab.source + " remains attached." + slabText(slab) : "";
  switch (data.kind) {
    case "convergent":
      return data.lower === null ? "The plates converge here. The lower plate is unresolved."
        : "Plate " + data.lower + " passes beneath plate " + data.pair?.find(n => n !== data.lower)
          + " toward B." + (slab ? slabText(slab) : " No attached slab is resolved in this cut.");
    case "divergent": return "The plates move apart. The surface lies " + relief + attached;
    case "transform": return (data.slip === 0 ? "No sliding motion is resolved."
      : "The plates slide along the boundary. The section shows motion into and out of the page.") + attached;
    case "fault": return faultText(data);
    case "tail": return "Plume " + data.id + " lies beneath plate " + data.owners[60] + ". The surface is " + relief
      + " The model records the tail position. The conduit shape is unknown.";
    case "head": return data.footprint_km === null
      ? "Plume " + data.id + " has a live head. Its original host and emplacement radius are unknown."
      : "Plume " + data.id + " has a head emplacement radius of " + data.footprint_km.toFixed(0)
        + " km. The radius describes how the material spreads. Its tail is not active yet.";
    case "volcano": return (data.active ? "Active" : "Inactive") + " volcano flag " + relief
      + (context ? " Within 150 km of " + ({ convergent: "a sinking plate", divergent: "a ridge", tail: "a plume tail" })[context] + "." : "")
      + recordedSources(data) + " Stops group nearby flags.";
    case "custom": return "At the centre of this cut, plate " + data.owners[60] + " lies " + relief;
    case "free": return "The cut shows sampled terrain, crust and plate mantle.";
  }
}

function guide(data: SectionProfile) {
  if (data.kind === "divergent") return "Follow the arrows away from the ridge.";
  if (data.kind === "convergent" && setting(data)) return "Follow the slab under the plate on the right.";
  if (data.kind === "tail") return "Look for the gold plume beneath the plate.";
  if (data.kind === "fault") return "Find the yellow dot on the surface. The dashed line on the local map shows where that fault crosses the plate.";
  if (data.kind === "transform" && data.slip !== 0) return "Follow the arrows along the boundary. A cross points away from you, a dot toward you.";
  if (data.kind === "head" && data.footprint_km !== null) return "The gold line under the plate marks how far the plume head spread sideways.";
  if (data.kind === "volcano") return "The triangle marks a volcano. Compare the crust beneath it with the crust toward A and B.";
  const thickness = (data.crust[60] - data.surface[60]).toFixed(1);
  return "At the centre, the tan crust is " + thickness + " km thick. "
    + (data.slabs.length ? "Trace the grey plate as it sinks into the red mantle."
      : "Follow its lower edge toward A and B. Where does the crust get thicker?");
}

export function SiteDescription({ data, lesson, wide }: View & { wide: boolean }) {
  const context = setting(data);
  const sketch = !wide && context;
  const mapGuide = data.lines.some(line => line.kind !== "fault")
    ? "The white ring marks the centre of your cut. Pick a point along a coloured boundary to compare the crust on either side."
    : "The white ring marks the centre of your cut. Click a different part of the world to compare crust thickness.";
  return <div className="section-note">
    <div><b>Model</b><p>{describe(data, context)}</p>
      {data.pair && sides(data).includes(null) && <p>Unclear side · the sampled plate 100 km from the crossing differs from the recorded contact.</p>}
      {data.slabs.some(s => s.incoming_crust_km === null) && <p>Where incoming crust is unknown, only the slab mantle is drawn.</p>}
    </div>
    {lesson && sketch && <div className="section-sketch">
      <VolcanoSketch kind={context}/>
      <div><b>{settings[context][0]} · sketch, not to scale</b>
        <p>{guide(data)} {settings[context][1]}{showPath(data) && " Gold shows a possible path, without assuming a vent here."}</p></div>
    </div>}
    {lesson && !sketch && <div><b>Learn</b><p>{wide ? mapGuide : guide(data)}</p></div>}
  </div>;
}
