import { useEffect, useState } from "react";
import { fetchSectionProfile } from "./api";
import type { Category, SectionProfile, SectionTarget as Target } from "./crossSectionApi";
import type { Move } from "./sectionInteraction";
import { SectionDrawing, SiteDescription } from "./SectionDrawing";
import { LocalMap, WorldMap, SectionLegend } from "./SectionMaps";

const categories: Record<Category, string> = {
  slab: "Falling slab", volcano: "Volcano", plume: "Mantle Plume", boundary: "Plate Boundary", fault: "Fault",
};
const titles = {
  convergent: "Converging plates", divergent: "Spreading ridge", transform: "Sliding plates",
  head: "Plume head", tail: "Plume tail", fault: "Fault within a plate", volcano: "Volcano", free: "Equatorial cut", custom: "Custom section",
};

interface Props {
  worldId: string;
  worldRevision: number;
}

type Result = { worldId: string; target: string; revision: number; data?: SectionProfile; error?: string };

function useProfile(worldId: string, revision: number, selection: Target) {
  const [result, setResult] = useState<Result>();
  const [attempt, setAttempt] = useState(0);
  // Each response supplies both maps and the cut, even if the server ignores abort.
  const target = JSON.stringify([worldId, selection, attempt]);
  useEffect(() => {
    if (!worldId) return;
    const controller = new AbortController();
    const signal = controller.signal;
    fetchSectionProfile(worldId, selection, signal).then(
      data => { if (!signal.aborted) setResult({ worldId, target, revision, data }); },
      error => { if (!signal.aborted) setResult({ worldId, target, revision, error: String(error) }); },
    );
    return () => controller.abort();
  }, [target, revision, worldId, selection]);
  // Keep a complete, dimmed snapshot in place during a step or a jump within
  // the same list. Never inherit a cut from another world or category.
  const same = result?.target === target ? result : undefined;
  const pending = !same && result?.worldId === worldId && result.data?.category === selection.category;
  return { data: pending ? result.data : same?.data, pending, updating: !!same?.data && same.revision !== revision,
    error: same?.revision === revision ? same.error : undefined, retry: () => setAttempt(n => n + 1) };
}

function Navigator({ selection, data, navigate, pending }: {
  selection: Target; data?: SectionProfile; pending: boolean; navigate: (target: Target) => void;
}) {
  const category = data?.category ?? (selection.category === "auto" ? "slab" : selection.category);
  const count = data?.counts[category] ?? 0;
  const index = data?.index ?? 0;
  const disabled = count < (data?.kind === "custom" ? 1 : 2);
  const step = (delta: number) => {
    if (!pending && !disabled) navigate({ category, index: (index + delta + count) % count });
  };
  const counter = count ? (index + 1) + " of " + count : "None";
  const availability = { disabled, "aria-disabled": pending || disabled };
  return <div className="section-nav">
    <select aria-label="Feature" value={category}
      onChange={e => navigate({ category: e.target.value as Category, index: 0 })}>
      {Object.entries(categories).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
    </select>
    <button {...availability} onClick={() => step(-1)}>◀ Previous</button>
    <span aria-live="polite">{!data ? "…" : data.kind === "custom" ? "Custom" : counter}</span>
    <button {...availability} onClick={() => step(1)}>Next ▶</button>
  </div>;
}

function coordinate(degrees: number, positive: string, negative: string) {
  return Math.abs(degrees).toFixed(2) + "° " + (degrees < 0 ? negative : positive);
}

function Focus({ data, lesson, wide, toggle, move }: {
  data: SectionProfile; lesson: boolean; wide: boolean; toggle: () => void; move: Move;
}) {
  const [lon, lat] = data.position;
  return <>
    {data.kind === "free" && <p role="status">No {categories[data.category].toLowerCase()} sites at this time.
      Showing a reference cut at the equator. Choose another feature or click either map.</p>}
    <div className="section-heading">
      <div>
        <h2>{data.category === "slab" && data.lower !== null ? "Sinking plate " + data.lower : titles[data.kind]}</h2>
        <span>{coordinate(lat, "N", "S")} · {coordinate(lon, "E", "W")} · {(data.elapsed_years / 1e6).toLocaleString()} Myr</span>
      </div>
      <button aria-expanded={wide} onClick={toggle}>{wide ? "Back to cut" : "World map"}</button>
    </div>
    {wide ? <WorldMap move={move} data={data} lesson={lesson} /> :
      <div className="section-stage">
        <div>
          <div className="section-caption"><b>Section A–B</b><span>600 km wide · true scale · drag to pan</span></div>
          <SectionDrawing move={move} data={data} lesson={lesson}/>
        </div>
        <div>
          <div className="section-caption"><b>Local map</b><span>A → B · {Math.round(data.bearing)}°</span></div>
          <LocalMap move={move} data={data}/>
          <div className="section-location">
            <WorldMap move={move} data={data} mini lesson={false} />
            <span>Click either map<br/>to move the cut</span>
          </div>
        </div>
      </div>}
    <SectionLegend data={data} wide={wide} lesson={lesson}/>
    <SiteDescription data={data} lesson={lesson} wide={wide}/>
  </>;
}

export default function SectionExplorer({ worldId, worldRevision }: Props) {
  const [lesson, setLesson] = useState(false);
  const [wide, setWide] = useState(false);
  const [target, setTarget] = useState<Target>({ category: "auto", index: 0 });
  const { data, error, retry, updating, pending } = useProfile(worldId, worldRevision, target);
  const move: Move = (cut, keepMapOpen) => {
    if (!data || pending || updating) return;
    setTarget({ category: data.category, index: data.index, cut });
    if (!keepMapOpen) setWide(false);
  };
  return <section className="section-explorer" aria-label="Mantle cross-section">
    <div className="section-toolbar">
      <div role="group" aria-label="Cross-section view">
        <button aria-pressed={!lesson} onClick={() => setLesson(false)}>Model</button>
        <button aria-pressed={lesson} onClick={() => setLesson(true)}>Learn</button>
      </div>
      <Navigator pending={pending} selection={target} data={data} navigate={setTarget}/>
    </div>
    {!worldId ? <p>Open a world to explore its plates.</p>
      : error ? <p role="alert">{error} <button onClick={retry}>Retry</button></p>
      : data ? <>
        {updating && <span role="status" className="section-updating">Updating · showing previous step</span>}
        {pending && <span role="status" className="section-updating">Loading · showing previous site</span>}
        <div className="section-snapshot" aria-busy={updating || pending}>
          <Focus move={move} data={data} lesson={lesson} wide={wide} toggle={() => setWide(!wide)}/>
        </div>
        <small>During Play, sites can change order. The counter follows the list position.</small>
      </>
      : <p role="status">Sampling the section…</p>}
  </section>;
}
