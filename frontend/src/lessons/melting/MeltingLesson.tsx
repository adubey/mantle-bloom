// Lesson: three ways to melt rock (#1219). The places, plates, sinking plate and plume come from the model; the melting
// curves, rock temperatures, water and volcano shapes come from the textbook, and the page says which is which.

import { useState } from "react";
import { Choices } from "../Choices";
import { LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t, type MessageKey } from "../i18n";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { GUESS_OPTIONS, KIND_NAME, NO_PICKS, type Guess, type Picks } from "./answers";
import { ComparisonTable, PickTable, SketchRow } from "./ComparisonTable";
import { ExploreControls } from "./Explore";
import { exploreScene, useExplore } from "./exploreModel";
import { Intro } from "./Intro";
import { dryMeltC, HOT_ROCK_C, meltStart, risingTempC, wetMeltC, type RisingKind } from "./meltingCurve";
import { atAxis, guidedSite, slabDepthAt, slabDistanceAt, waterAboveRockKm, type MeltingData, type Site, type SiteKind } from "./meltingModel";
import { MeltingResult, ResultNotes, type Checked } from "./MeltingResult";
import { PlaceMap } from "./PlaceMap";
import { Scene, SceneKey, type SceneProps } from "./Scene";
import { meltingApi, useMelting, type MeltingApi, type MeltingView } from "./useMelting";

const PLACE_ABOUT: Record<SiteKind, MessageKey> = {
  ridge: "melting.about.ridge", trench: "melting.about.trench", hotspot: "melting.about.hotspot",
};
const RISE_CHOICES: { id: RisingKind; label: MessageKey }[] = [
  { id: "ridge", label: "melting.kind.ridge" }, { id: "hotspot", label: "melting.kind.hotspot" },
];
// The deepest the sinking plate is slid to, below the 100 km the step asks for.
const PLATE_SLIDER_MAX_KM = 110;

function about(site: Site): string {
  const rate = site.opening_cm_per_yr ?? site.closing_cm_per_yr ?? site.lava_km3_per_yr!;
  return t(PLACE_ABOUT[site.kind], { rate: formatNumber(rate, site.kind === "hotspot" ? 3 : 1) });
}

function SinkingControls({ guess, onGuess, locked, plate, plateStart, followed, onPlate, wet, onWet, melting, depthKm }: {
  guess: Guess | null; onGuess: (guess: Guess) => void; locked: boolean; plate: number; plateStart: number; followed: boolean;
  onPlate: (depthKm: number) => void; wet: boolean; onWet: (on: boolean) => void; melting: boolean; depthKm: number;
}) {
  return (
    <>
      <p>{t("melting.step3.question")}</p>
      {/* Once the plate has moved the guess is fixed, and the other answers make room for the next controls. */}
      <Choices options={locked ? GUESS_OPTIONS.filter((o) => o.id === guess) : GUESS_OPTIONS} value={guess} onChange={onGuess} disabled={locked} />
      {/* The slider goes once the plate has been followed: the hot rock and its water are the only controls then. */}
      {guess !== null && !followed && (
        <LessonSlider label={t("melting.slider.plate")} tip={t("melting.slider.plateTip")} unit="km" signed={false}
          min={plateStart} max={PLATE_SLIDER_MAX_KM} step={1} value={plate} onChange={onPlate} />
      )}
      {followed && (
        <>
          <p role="status">{t("melting.step3.plateSolid")}</p>
          <p>{t("melting.step3.hotRock")}</p>
          <label className="melting-switch">
            <input type="checkbox" checked={wet} onChange={(e) => onWet(e.target.checked)} />
            {t("melting.water.label")}
          </label>
          <p role="status">{t(melting ? "melting.hot.melts" : "melting.hot.solid", { depth: formatNumber(depthKm) })}</p>
        </>
      )}
    </>
  );
}

// The picture beside the step: the map on the steps that choose a place, then the slice, or the answers.
function Stage({ step, data, scene, mapSites, selected, picks, onSelect, onReload }: {
  step: number; data: MeltingData; scene: SceneProps; mapSites: Site[]; selected: string | null; picks: Picks;
  onSelect: (id: string) => void; onReload: () => void;
}) {
  // The answers, then the trench with the student's marker on the model's sinking plate.
  if (step === 5) {
    return (
      <>
        <ComparisonTable picks={picks} />
        <div className="melting-wide"><Scene {...scene} part="section" /></div>
        <div className="melting-narrow"><Scene {...scene} part="section" /></div>
        <ResultNotes />
      </>
    );
  }
  return (
    <>
      {(step === 0 || step === 6) && (
        // Reset only for a new picture. A mount effect can erase a fast image error (PR #1328).
        <PlaceMap key={data.picture.file} file={data.picture.file} width={data.picture.width} height={data.picture.height}
          sites={mapSites} selected={selected} onReload={onReload} onSelect={onSelect} />
      )}
      {step === 4 ? <SketchRow /> : (
        <>
          <p className="melting-placename">{t(KIND_NAME[scene.site.kind])}</p>
          <div className="melting-wide"><Scene {...scene} /></div>
          <div className="melting-narrow"><Scene {...scene} part="section" /><Scene {...scene} part="chart" /></div>
          <SceneKey scene={scene} />
        </>
      )}
    </>
  );
}

function Lesson({ data, melting, onEnd }: { data: MeltingData; melting: MeltingView; onEnd: (reason: EndReason) => void }) {
  const { guide } = data;
  const ridge = guidedSite(data, "ridge");
  const trench = guidedSite(data, "trench");
  const hotspot = guidedSite(data, "hotspot");
  const slab = trench.slab!;
  const plateStart = Math.ceil(slab.top_depth_km[0]);

  const [index, setIndex] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [opened, setOpened] = useState<SiteKind[]>([]);
  const [exploreId, setExploreId] = useState<string | null>(null);
  const [riser, setRiser] = useState<RisingKind>("ridge");
  const [depth, setDepth] = useState<Record<RisingKind, number>>({ ridge: guide.rise_start_depth_km, hotspot: guide.rise_start_depth_km });
  const [crossed, setCrossed] = useState<RisingKind[]>([]);
  const [guess, setGuess] = useState<Guess | null>(null);
  const [plate, setPlate] = useState(plateStart);
  const [locked, setLocked] = useState(false);
  const [followed, setFollowed] = useState(false);
  const [wet, setWet] = useState(false);
  const [watered, setWatered] = useState(false);
  const [markerKm, setMarkerKm] = useState(0);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [first, setFirst] = useState<Checked | null>(null);
  const [picks, setPicks] = useState<Picks>(NO_PICKS);
  const [explore, setExplore] = useExplore(guide);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));

  // Places are remembered by kind, not by id: a reloaded dataset may name its sites differently.
  const open = (id: string) => {
    const kind = data.sites.find((s) => s.id === id)!.kind;
    setSelected(id);
    setOpened((o) => (o.includes(kind) ? o : [...o, kind]));
  };
  const moveRock = (kind: RisingKind, next: number) => {
    const site = kind === "ridge" ? ridge : hotspot;
    setDepth((d) => ({ ...d, [kind]: next }));
    const found = meltStart(kind, atAxis(site, "surface_depth_km"), atAxis(site, "plate_base_depth_km"), guide.rise_start_depth_km);
    if (found.kind !== "solid" && next <= found.depthKm) setCrossed((c) => (c.includes(kind) ? c : [...c, kind]));
  };

  const risingScene = (kind: RisingKind): SceneProps => {
    const site = kind === "ridge" ? ridge : hotspot;
    const at = Math.max(depth[kind], atAxis(site, "plate_base_depth_km"));
    const temp = risingTempC(kind, at);
    return {
      site, rise: { kind, fromKm: guide.rise_start_depth_km, offsetC: 0 },
      rock: { xKm: 0, depthKm: at, melting: temp >= dryMeltC(at, waterAboveRockKm(site)), tempC: temp },
    };
  };
  const hotRock = () => {
    const water = waterAboveRockKm(trench);
    const curve = wet ? wetMeltC(guide.hot_rock_depth_km, water)! : dryMeltC(guide.hot_rock_depth_km, water);
    return { xKm: trench.target_x_km!, depthKm: guide.hot_rock_depth_km, melting: HOT_ROCK_C >= curve, tempC: HOT_ROCK_C };
  };
  const trenchScene: SceneProps = followed
    ? { site: trench, wet, rock: hotRock() }
    : { site: trench, rock: { xKm: slabDistanceAt(slab, plate), depthKm: plate, melting: false, tempC: null } };

  const guidedSites = [ridge, trench, hotspot];
  // The place looked at in Explore is kept apart from the guided one, so going Back shows the lesson's own places.
  const guidedPick = guidedSites.find((s) => s.id === selected);
  const exploreSite = data.sites.find((s) => s.id === exploreId) ?? guidedPick ?? ridge;
  const explored = exploreScene(exploreSite, guide, explore);
  const scenes: SceneProps[] = [
    { site: guidedPick ?? ridge },
    risingScene(riser),
    trenchScene,
    { site: trench, marker: { xKm: markerKm, label: t("melting.scene.yourVolcano") } },
    { site: guidedPick ?? ridge },
    { site: trench, marker: first ? { xKm: first.distanceKm, label: t("melting.scene.yourVolcano") } : null },
    explored.scene,
  ];

  const steps: WizardStep[] = [
    {
      title: t("melting.step1.title"), prompt: t("melting.step1.prompt"),
      canContinue: guidedSites.every((s) => opened.includes(s.kind)),
      body: guidedPick ? <p role="status">{about(guidedPick)}</p> : null,
    },
    {
      title: t("melting.step2.title"), prompt: t("melting.step2.prompt"),
      canContinue: crossed.includes("ridge") && crossed.includes("hotspot"),
      body: (
        <>
          <Choices options={RISE_CHOICES} value={riser} onChange={setRiser} />
          <LessonSlider label={t("melting.slider.depth")} tip={t("melting.slider.depthTip")} unit="km" signed={false}
            min={Math.ceil(atAxis(riser === "ridge" ? ridge : hotspot, "plate_base_depth_km"))} max={guide.rise_start_depth_km} step={1}
            value={depth[riser]} onChange={(d) => moveRock(riser, d)} />
          {/* What the dot shows now; the Next button remembers that it got there. */}
          <p role="status">{t(risingScene(riser).rock!.melting ? "melting.step2.melted" : "melting.step2.solid")}</p>
        </>
      ),
    },
    {
      title: t("melting.step3.title"), prompt: t("melting.step3.prompt"),
      canContinue: guess !== null && followed && watered,
      body: (
        <SinkingControls guess={guess} onGuess={setGuess} locked={locked} plate={plate} plateStart={plateStart} followed={followed}
          onPlate={(d) => { setPlate(d); if (d !== plateStart) setLocked(true); if (d >= guide.target_slab_depth_km) setFollowed(true); }}
          wet={wet} onWet={(on) => { setWet(on); if (on) setWatered(true); }} melting={hotRock().melting} depthKm={guide.hot_rock_depth_km} />
      ),
    },
    {
      title: t("melting.step4.title"),
      prompt: t("melting.step4.prompt", { depth: formatNumber(guide.target_slab_depth_km) }),
      canContinue: first !== null,
      body: (
        <>
          <LessonSlider label={t("melting.slider.marker")} tip={t("melting.slider.markerTip")} unit="km" signed={false}
            min={0} max={Math.floor(trench.marker_max_km!)} step={1} value={markerKm}
            onChange={(km) => { setMarkerKm(km); setChecked(null); }} />
          <button type="button" className="lesson-btn" onClick={() => {
            const next = { distanceKm: markerKm, depthKm: slabDepthAt(slab, markerKm) };
            setChecked(next);
            setFirst((f) => f ?? next);
          }}>{t("melting.marker.check")}</button>
          {checked && <p role="status">{t("melting.marker.depth", { depth: formatNumber(checked.depthKm) })}</p>}
        </>
      ),
    },
    {
      title: t("melting.step5.title"), prompt: t("melting.step5.prompt"),
      canContinue: (Object.keys(picks) as SiteKind[]).every((k) => picks[k].cause !== "" && picks[k].shape !== ""),
      body: <PickTable picks={picks} onPick={(kind, field, value) => setPicks((p) => ({ ...p, [kind]: { ...p[kind], [field]: value } }))} />,
    },
    {
      title: t("melting.step6.title"), prompt: t("melting.step6.prompt"),
      body: <MeltingResult marker={first} targetKm={slabDistanceAt(slab, guide.target_slab_depth_km)}
        targetDepthKm={guide.target_slab_depth_km} guess={guess} revision={data.engine_revision} date={data.prepared.date} />,
    },
    {
      title: t("melting.step7.title"), prompt: t("melting.step7.prompt"),
      body: <ExploreControls site={exploreSite} guide={guide} state={explore} set={setExplore} message={explored.message} />,
    },
  ];

  const stage = (
    <Stage step={index} data={data} scene={scenes[index]} mapSites={index === 6 ? data.sites : guidedSites} selected={index === 6 ? exploreSite.id : selected}
      picks={picks} onReload={melting.reload}
      onSelect={(id) => {
        if (index !== 6) return open(id);
        if (id === exploreSite.id) return;
        setExploreId(id);
        setExplore({ depthKm: guide.rise_start_depth_km, markerKm: 0 });
      }} />
  );

  // Explore starts on the place chosen at step 1, then keeps its own: its depth and marker belong to that place.
  const goTo = (next: number) => {
    if (next === 6) setExploreId(exploreSite.id);
    setIndex(next);
  };

  return <Wizard title={t("lesson.melting.title")} steps={steps} index={index} onIndex={goTo} stage={stage}
    finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />;
}

function Run({ skipIntro, onEnd, api }: { skipIntro: boolean; onEnd: (reason: EndReason) => void; api: MeltingApi }) {
  const melting = useMelting(api);
  const [started, setStarted] = useState(skipIntro);
  if (!started) return <Intro melting={melting} onStart={() => setStarted(true)} />;
  if (!melting.data) {
    return (
      <main className="lesson-index">
        <p role="status">{t(melting.failed ? "common.modelNoAnswer" : "app.loading")}</p>
        {melting.failed && <button type="button" className="lesson-btn" onClick={melting.retry}>{t("common.tryAgain")}</button>}
      </main>
    );
  }
  // A retry can fetch a newer planet. Depths and markers taken on the old one must not carry over, so it starts afresh.
  return <Lesson key={melting.data.fingerprints.content} data={melting.data} melting={melting} onEnd={onEnd} />;
}

export default function MeltingLesson({ api = meltingApi }: { api?: MeltingApi }) {
  return <Restartable>{(skipIntro, onEnd) => <Run skipIntro={skipIntro} onEnd={onEnd} api={api} />}</Restartable>;
}
