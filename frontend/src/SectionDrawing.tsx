import { setting } from "./crossSectionApi";
import { useId } from "react";
import type { Point, SectionProfile, Setting } from "./crossSectionApi";

type Slab = SectionProfile["slabs"][number];
type View = { data: SectionProfile; lesson: boolean };

function band(top: Point[], base: Point[]) {
  return top.concat([...base].reverse()).join(" ");
}

function SlabBand({ slab, hatch }: { slab: Slab; hatch: string }) {
  const { top, base, crust_fraction } = slab;
  const crust = top.map(([x, z], i): Point => [
    x + (base[i][0] - x) * crust_fraction, z + (base[i][1] - z) * crust_fraction,
  ]);
  const body = band(top, base);
  const clip = useId();
  const [left, right] = slab.window;
  return <g clipPath={"url(#" + clip + ")"}>
    <defs><clipPath id={clip}><rect x={left} y="-25" width={right - left} height="325"/></clipPath></defs>
    <polygon points={body} fill="#396686" stroke="#223b58" strokeWidth="1.4"/>
    <polygon points={body} fill={"url(#" + hatch + ")"}/>
    <polygon points={band(top, crust)} fill="#9be5e7"/>
    <polyline points={top.join(" ")} fill="none" stroke="#d8fffe" strokeWidth="1.5"/>
  </g>;
}

function sides(data: SectionProfile) {
  const [a, b] = data.pair ?? [data.owners[40], data.owners[80]];
  const [left, right] = data.lower === b ? [b, a] : [a, b];
  return [data.owners[40] === left ? left : null, data.owners[80] === right ? right : null];
}

function Layers({ data }: { data: SectionProfile }) {
  const points = (depth: number[]) => depth.map((z, i): Point => [i * 5 - 300, z]);
  const surface = points(data.surface), crust = points(data.crust), base = points(data.base);
  const sinking = new Set(data.slabs.map(s => s.source));
  // The smoothed front and nearest-node ownership can differ by a sample
  // spacing. End the arriving colour at the trench, where the ribbon starts.
  const supported = !sides(data).includes(null);
  const arriving = (i: number) => {
    const owner = data.owners[i];
    if (supported && data.lower !== null && data.pair?.includes(owner) && sinking.has(data.lower)) return i < 60;
    return sinking.has(owner);
  };
  // Keep the arriving and descending portions of the same plate recognisable.
  const bands = [];
  for (let start = 0; start < surface.length - 1;) {
    const cold = arriving(start);
    let end = start + 1;
    while (end < surface.length - 1 && arriving(end) === cold) end++;
    const cut = (p: Point[]) => p.slice(start, end + 1);
    bands.push(<g key={start}>
      <polygon points={band(cut(crust), cut(base))} fill={cold ? "#396686" : "#5b5969"}/>
      <polygon points={band(cut(surface), cut(crust))} fill={cold ? "#9be5e7" : "#d2af8b"}/>
    </g>);
    start = end;
  }
  return <>
    {bands}
    <polyline points={base.join(" ")} fill="none" stroke="#312239" strokeWidth="1.4"/>
    <polyline points={crust.join(" ")} fill="none" stroke="#292b36"/>
    <polygon points={band(surface, points(data.surface.map(z => Math.min(z, 0))))} fill="#56badc"/>
    <polyline points={surface.join(" ")} fill="none" stroke="#f1e3d2"/>
  </>;
}

function roofAt(top: Point[], x: number) {
  for (let i = 1; i < top.length; i++) {
    const [a, z] = top[i - 1], [b, end] = top[i];
    if (a !== b && (x - a) * (x - b) <= 0) return z + (end - z) * (x - a) / (b - a);
  }
  return undefined;
}

function ArcMelt({ data }: { data: SectionProfile }) {
  // Fit the entire sketch in the mantle wedge. A thick lid or short slab may
  // leave no space at all, in which case only the separate illustration applies.
  const slab = data.slabs.find(s => s.front === (data.kind === "volcano" ? data.context_id : data.id));
  if (!slab) return null;
  const candidates = [];
  for (let i = 4; i < data.base.length - 4; i++) {
    const x = i * 5 - 300;
    if (x - 15 < slab.window[0] || x + 15 > slab.window[1]) continue;
    const left = roofAt(slab.top, x - 15), right = roofAt(slab.top, x + 15);
    if (left === undefined || right === undefined) continue;
    const floor = Math.min(left, right, 280);
    const lid = Math.max(...data.base.slice(i - 3, i + 4));
    if (floor - lid >= 22 && floor < 210) candidates.push({ x, z: floor - 11 });
  }
  const best = candidates.sort((a, b) => Math.abs(a.z - 100) - Math.abs(b.z - 100))[0];
  if (!best) return null;
  return <g transform={"translate(" + best.x + " " + best.z + ")"} stroke="#ffdb6c" strokeDasharray="5 4">
    <ellipse rx="14" ry="7" fill="#ffb649"/>
    <path d={"M0 -7V" + (10 - best.z) + "m-6 9l6 -9l6 9"} fill="none" strokeWidth="3"/>
  </g>;
}

function Upwelling({ data, gradient }: { data: SectionProfile; gradient: string }) {
  const kind = setting(data);
  if (!kind) return null;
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

export function SectionDrawing({ data, lesson }: View) {
  const id = useId();
  const mantle = id + "mantle", gold = id + "gold", hatch = id + "hatch";
  const [a, b] = sides(data);
  return <svg role="img" aria-label="Section A to B, 300 kilometres below sea level, equal horizontal and vertical scale"
    viewBox="-356 -53 672 397" className="section-drawing">
    <defs>
      <linearGradient id={mantle} x2="0" y2="1">
        <stop stopColor="#471f32"/><stop offset=".6" stopColor="#a43c2c"/><stop offset="1" stopColor="#dc5d31"/>
      </linearGradient>
      <linearGradient id={gold}>
        <stop stopColor="#ee692b"/><stop offset=".5" stopColor="#ffe584"/><stop offset="1" stopColor="#ee692b"/>
      </linearGradient>
      <pattern id={hatch} patternUnits="userSpaceOnUse" width="9" height="9" patternTransform="rotate(38)">
        <path d="M0 0V9" stroke="#e8fcff" strokeWidth="1.5" opacity=".22"/>
      </pattern>
      <clipPath id={id}><rect x="-300" y="-25" width="600" height="325"/></clipPath>
    </defs>
    <g clipPath={"url(#" + id + ")"}>
      <rect x="-300" width="600" height="300" fill={"url(#" + mantle + ")"}/>
      {lesson && setting(data) !== "convergent" && <Upwelling data={data} gradient={gold}/>}
      <Layers data={data}/>
      {data.slabs.map(slab => <SlabBand key={slab.front} slab={slab} hatch={hatch}/>)}
      {data.kind === "head" && <path d={"M-" + data.footprint_km + " " + data.base[60] + "H" + data.footprint_km}
        stroke="#ffc754" strokeWidth="6"/>}
      {data.kind === "tail" && !lesson && <path d="M0 0V300" stroke="#ffc754" strokeWidth="3" strokeDasharray="2 6"/>}
      {lesson && setting(data) === "convergent" && <Upwelling data={data} gradient={gold}/>}
      {[100, 200, 300].map(z => <path key={z} d={"M-300 " + z + "H300"} stroke="#fff8" strokeDasharray="3 5"/>)}
    </g>
    <SurfaceMarks data={data}/>
    <g fill="#bdcde1" textAnchor="end">
      <text x="-309" y="-22">km</text>
      {[0, 100, 200, 300].map(z => <text key={z} x="-309" y={z + 6}>{z}</text>)}
    </g>
    <g textAnchor="middle" fill="white" fontWeight="600">
      <text x="-202" y="-17">{a === null ? "Unclear" : "Plate " + a}</text><text x="202" y="-17">{b === null ? "Unclear" : "Plate " + b}</text>
      <text x="-290" y="329">A</text><text x="0" y="329">Depth below sea level</text><text x="290" y="329">B</text>
    </g>
  </svg>;
}

const settings = {
  convergent: ["Volcanic arc", "Water released from a sinking plate helps rock melt above it. Melt can feed a chain of steep volcanoes."],
  divergent: ["Spreading ridge", "As plates separate, mantle rises and pressure falls. Melt can erupt through cracks along the ridge."],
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
    case "head": return "Plume " + data.id + " has a head footprint with a radius of " + data.footprint_km?.toFixed(0)
      + " km. Its tail is not active yet.";
    case "volcano": return (data.active ? "Active" : "Inactive") + " volcano flag " + relief
      + (context ? " Within 150 km of " + ({ convergent: "a sinking plate", divergent: "a ridge", tail: "a plume tail" })[context] + "." : "")
      + " The flag records no cause. Stops group nearby flags.";
    case "free": return "The cut shows sampled terrain, crust and plate mantle.";
  }
}

export function SiteDescription({ data, lesson }: View) {
  const context = setting(data);
  return <div className="section-note">
    <div><b>Model</b><p>{describe(data, context)}</p>
      {sides(data).includes(null) && <p>Unclear side · the sampled plate 100 km from the crossing differs from the recorded contact.</p>}
      {data.slabs.some(s => s.incoming_crust_km === null) && <p>Where incoming crust is unknown, only the slab mantle is drawn.</p>}
    </div>
    {lesson && context && <div className="section-sketch">
      <VolcanoSketch kind={context}/>
      <div><b>{settings[context][0]} · sketch, not to scale</b>
        <p>{settings[context][1]} Gold shows a possible path, without assuming a vent here.</p></div>
    </div>}
    {lesson && !context && <div><b>Lesson</b><p>{data.kind === "fault"
      ? "A fault can break the interior of a plate. Follow the dashed trace on the local map."
      : data.kind === "transform" && data.slip !== 0 ? "Follow the arrows along the boundary. A cross points away from you, a dot toward you."
      : "Choose an attached slab, a plume tail or a spreading ridge to see how rock can melt."}</p></div>}
  </div>;
}
