// Lesson: where is the water, and how long does it stay? (#1220, on the #1225 shell.) The student reads how much water
// five reservoirs of a model planet hold and how much leaves them in a year, estimates how long water stays in each (a range,
// not a calculation), predicts what a sunnier planet does to the ocean's time, and compares their work with the model's. The numbers are prepared model
// runs the server hands out (nothing is simulated while the student waits).

import { useMemo, useState } from "react";
import { Choices } from "../Choices";
import { LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { t } from "../i18n";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Intro } from "./Intro";
import { ReservoirTable, type TableColumns } from "./ReservoirTable";
import { useWater, waterApi, type WaterApi, type WaterView } from "./useWater";
import { useWaterMap, waterMapApi, type WaterMapApi, type WaterMapView } from "./useWaterMap";
import { reservoirOf, type Feature } from "./mapModel";
import { WaterMap } from "./WaterMap";
import {
  availability, buildComparison, formatSig, nearestStop, picksMade, residenceOf, timeChangePercent, RESERVOIR_IDS, stockKm3, flowKm3PerYear,
  DEFAULT_PLANET, type Direction, type RangeId, type ReservoirId, type SizeId, type WaterPlanet, type WaterRun,
} from "./waterModel";
import { notModelledText, PREDICTIONS, RESERVOIR_NAME, RESERVOIR_WHAT, SIZES, timeText } from "./waterText";
import { WaterResult } from "./WaterResult";

// The steps, by position.
const SEE = 0;
const READ = 1;
const CALC = 2;
const CHANGE = 3;
const FOUND = 4;
const EXPLORE = 5;

const nameOf = (id: ReservoirId) => t(RESERVOIR_NAME[id]);

// The row the lesson works through for the student, showing its stored water, its yearly outflow and the time they give: a river,
// ocean, lake or ice row that has an estimate. The air is left for the student to estimate on their own.
function workedExample(run: WaterRun | null): ReservoirId | undefined {
  if (!run) return undefined;
  return (["rivers", "ocean", "lakes", "ice"] as const).find((id) => availability(run.rows[id]) === "estimate");
}

// A row counts as "opened" when its breakdown has water leaving it: a row with nothing to show does not.
const hasFlow = (run: WaterRun, id: ReservoirId): boolean =>
  availability(run.rows[id]) !== "unavailable" && Object.values(run.rows[id].components).some((value) => value > 0);

// Everything the student has done, kept above the steps so Back and Next never lose it.
function useWorkbook(water: WaterView) {
  const [index, setIndex] = useState(0);
  // One choice of reservoir, shared by the planet and the table: what is lit on the planet, which row's breakdown is open,
  // and (after a click on the planet) which row the table is turned to.
  const [selected, setSelected] = useState<ReservoirId | null>(null);
  const [opened, setOpened] = useState<ReservoirId | null>(null);
  const [picked, setPicked] = useState<Feature | null>(null);
  const [topRow, setTopRow] = useState<ReservoirId | null>(null);
  // Set by the student opening a breakdown that has something in it, never by anything the page does.
  const [inspected, setInspected] = useState(false);
  const [answers, setAnswers] = useState<Partial<Record<ReservoirId, RangeId>>>({});
  const [prediction, setPrediction] = useState<Direction | null>(null);
  const [guidedPicked, setGuidedPicked] = useState(false);
  // Set the first time the sunlight leaves today's setting after a prediction: from then on the student has seen a changed
  // result, so the prediction can no longer be changed.
  const [locked, setLocked] = useState(false);
  const [size, setSize] = useState<SizeId | null>(null);

  // The first step's table has no breakdowns, so choosing there only selects.
  const show = (id: ReservoirId) => {
    setSelected(id);
    setPicked(null);
    if (index === SEE) return;
    setOpened(id);
    if (water.baseline && hasFlow(water.baseline, id)) setInspected(true);
  };
  // "Where does it go?" on the open row closes it again.
  const toggle = (id: ReservoirId) => { if (opened === id) setOpened(null); else show(id); };
  // A click on the planet, under it or on it, also turns the table to the row. `feature` is one lake or river; none
  // means the whole reservoir.
  const showFromPlanet = (id: ReservoirId) => { show(id); setTopRow(id); };
  const pick = (feature: Feature) => { showFromPlanet(reservoirOf(feature)); setPicked(feature); };
  const choose = (value: number) => {
    water.setSunlight(value);
    const base = water.baseline;
    if (prediction === null || !base) return;
    const stop = nearestStop(value, base.stops);
    if (stop !== base.defaultStop) setLocked(true);
    if (stop === base.guidedStop) setGuidedPicked(true);
  };
  return {
    index, setIndex, selected, opened, picked, topRow, show, toggle, showFromPlanet, pick, inspected,
    answers, answer: (id: ReservoirId, range: RangeId) => setAnswers((prev) => ({ ...prev, [id]: range })),
    prediction, size,
    // Once a changed result has been seen the prediction is no longer a prediction. The size is read from that result,
    // so it stays open.
    predict: (value: Direction) => { if (!locked) setPrediction(value); },
    chooseSize: setSize,
    locked, guidedPicked, choose,
  };
}
type Workbook = ReturnType<typeof useWorkbook>;

function SunlightSlider({ water, work, run }: { water: WaterView; work: Workbook; run: WaterRun }) {
  const stops = [...run.stops].sort((a, b) => a - b);
  const gaps = stops.slice(1).map((stop, i) => stop - stops[i]);
  return (
    <LessonSlider label={t("water.slider.label")} unit={t("water.slider.unit")} value={water.sunlight} min={stops[0]} max={stops[stops.length - 1]}
      step={gaps.length ? Math.min(...gaps) : 1} onChange={work.choose} tip={t("water.slider.tip")} />
  );
}

function Hint({ show, children }: { show: boolean; children: string }) {
  return show ? <p className="lesson-note">{children}</p> : null;
}

function SeeBody({ work }: { work: Workbook }) {
  return (
    <>
      {work.selected && <p><strong>{nameOf(work.selected)}.</strong> {t(RESERVOIR_WHAT[work.selected])}</p>}
      <Hint show={work.selected === null}>{t("water.hint.select")}</Hint>
    </>
  );
}

function ReadBody({ work }: { work: Workbook }) {
  return (
    <>
      <p>{t("water.step2.units")}</p>
      <Hint show={!work.inspected}>{t("water.hint.open")}</Hint>
    </>
  );
}

function WorkedExample({ run, id }: { run: WaterRun; id: ReservoirId }) {
  const row = run.rows[id];
  const shown = residenceOf(row);
  const stock = stockKm3(row);
  const flow = flowKm3PerYear(row);
  if (!shown || stock === null || flow === null) return null;
  return <p>{t("water.example", { name: nameOf(id), stock: formatSig(stock, 3), flow: formatSig(flow, 3), time: timeText(shown) })}</p>;
}

function CalcBody({ water, work, example }: { water: WaterView; work: Workbook; example?: ReservoirId }) {
  const base = water.baseline;
  const skipped = base ? RESERVOIR_IDS.some((id) => availability(base.rows[id]) !== "estimate") : false;
  return (
    <>
      {base && example && <WorkedExample run={base} id={example} />}
      {skipped && <p>{t("water.step3.unavailable")}</p>}
      <Hint show={!entered(water, work, example)}>{t("water.hint.estimates")}</Hint>
    </>
  );
}

// The step-3 gate: every row with an estimate, bar the worked one, has a range picked. It does not have to be right.
// A baseline with no such row (only the worked one) has nothing to wait for.
function entered(water: WaterView, work: Workbook, example?: ReservoirId): boolean {
  const base = water.baseline;
  if (!base) return false;
  if (RESERVOIR_IDS.every((id) => id === example || availability(base.rows[id]) !== "estimate")) return true;
  return picksMade(base, work.answers, example);
}

function ChangeBody({ water, work }: { water: WaterView; work: Workbook }) {
  const base = water.baseline;
  const target = base ? formatSigned(base.guidedStop) : "";
  // What the student is asked to move from: the ocean's time at today's sunlight.
  const todayOcean = base ? residenceOf(base.rows.ocean) : null;
  const predicted = work.prediction !== null;
  // The student has raised the sunlight as asked and its numbers are on screen, so there is a change to measure.
  const changed = seenChange(water, work);
  const newOcean = changed && water.guided ? residenceOf(water.guided.rows.ocean) : null;
  return (
    <>
      <p>{t("water.step4.question")}</p>
      {todayOcean && <p>{t("water.step4.today", { time: timeText(todayOcean) })}</p>}
      <Choices options={PREDICTIONS} value={work.prediction} onChange={work.predict} disabled={work.locked} />
      {!predicted && <p className="lesson-note">{t("water.step4.locked")}</p>}
      {predicted && base && (
        <>
          <p>{t("water.step4.target", { target })}</p>
          {work.locked && <p className="lesson-note">{t("water.step4.lockedIn")}</p>}
          <SunlightSlider water={water} work={work} run={base} />
          {todayOcean && newOcean && (
            <>
              <p>{t("water.result.beforeAfter", { name: t(RESERVOIR_NAME.ocean), before: timeText(todayOcean), after: timeText(newOcean), target })}</p>
              <p>{t("water.step4.size")}</p>
              <Choices options={SIZES} value={work.size} onChange={work.chooseSize} />
            </>
          )}
        </>
      )}
      <Hint show={!changeDone(water, work)}>{!predicted ? t("water.hint.prediction") : !changed ? t("water.hint.target", { target }) : t("water.hint.size")}</Hint>
    </>
  );
}

// The guided setting's own answer is the one on screen.
const onGuided = (water: WaterView): boolean => !!water.baseline && water.run?.sunlight === water.baseline.guidedStop;

const seenChange = (water: WaterView, work: Workbook): boolean => work.prediction !== null && work.guidedPicked && water.guided !== null && onGuided(water);

// There is a size to pick only where the ocean has a time at both settings.
const measurable = (water: WaterView): boolean => !!water.baseline && !!water.guided && timeChangePercent(water.baseline, water.guided, "ocean") !== null;

const changeDone = (water: WaterView, work: Workbook): boolean => seenChange(water, work) && (work.size !== null || !measurable(water));

function FoundBody({ water, work }: { water: WaterView; work: Workbook }) {
  const { baseline, guided } = water;
  const comparison = useMemo(() => (baseline && guided ? buildComparison(baseline, guided) : null), [baseline, guided]);
  if (!baseline || !guided || !comparison) return <p className="lesson-note" role="status">{t("water.loading")}</p>;
  return <WaterResult baseline={baseline} guided={guided} comparison={comparison} prediction={work.prediction} size={work.size} />;
}

function ExploreBody({ water, work }: { water: WaterView; work: Workbook }) {
  return (
    <>
      {water.baseline && <SunlightSlider water={water} work={work} run={water.baseline} />}
    </>
  );
}

function NotModelled({ ids }: { ids: string[] }) {
  if (ids.length === 0) return null;
  return (
    <section className="lesson-absent" aria-labelledby="water-absent">
      <h3 id="water-absent">{t("water.notModelled.title")}</h3>
      <ul>{ids.map((id) => <li key={id}>{t(notModelledText(id))}</li>)}</ul>
      <p className="lesson-note">{t("water.notModelled.note")}</p>
    </section>
  );
}

function Problem({ water }: { water: WaterView }) {
  if (!water.error) return null;
  return (
    <p className="lesson-note" data-tone="warn" role="alert">
      {water.incompatible ? t("water.error.incompatible") : t("common.modelNoAnswerWith", { error: water.error })}{" "}
      <button type="button" className="lesson-btn" data-variant="quiet" onClick={water.incompatible ? water.reload : water.retry}>
        {water.incompatible ? t("water.reload") : t("common.tryAgain")}
      </button>
    </p>
  );
}

// What each step shows in the table: the model's time stays hidden until the student has made their own. Once they have
// raised the sunlight as step 4 asks, its new times are there to compare with today's.
function stageFor(index: number, changed: boolean): TableColumns {
  switch (index) {
    case SEE: return {};
    case READ: return { flow: true };
    case CALC: return { flow: true, estimate: true };
    case CHANGE: return { flow: true, today: true, model: changed };
    case FOUND: return { flow: true, estimate: true, model: true };
    default: return { flow: true, model: true, change: true };
  }
}

// The planet, where the step shows it: while it loads a short note, and if it cannot be had (it failed, or it came from another
// version of the data than the numbers) a note that the lesson goes on without it.
function MapSlot({ view, run, work }: { view: WaterMapView; run: WaterRun; work: Workbook }) {
  if (view.map && view.map.fingerprint === run.dataset.fingerprint) {
    return <WaterMap map={view.map} run={run} selected={work.selected} picked={work.picked} onSelect={work.showFromPlanet} onPick={work.pick} flow={work.index === SEE ? null : work.opened}
      riverNote={work.selected === "rivers" && (work.index === EXPLORE || (work.index === CHANGE && work.locked))} />;
  }
  if (view.map || view.failed) {
    return (
      <p className="lesson-note" data-tone="warn" role="status">
        {t("water.map.failed")}{" "}
        <button type="button" className="lesson-btn" data-variant="quiet" onClick={view.retry}>{t("common.tryAgain")}</button>
      </p>
    );
  }
  return <p className="lesson-note" role="status">{t("water.map.loading")}</p>;
}

// What the student works from, split in two so the table sits under the step box and Back and Next stay on screen: the planet
// is the stage, the table and what goes with it the aside.
function Stage({ water, work, mapView }: { water: WaterView; work: Workbook; mapView: WaterMapView }) {
  const { baseline, shown } = water;
  if (!baseline || !shown) {
    return water.error ? <Problem water={water} /> : <p className="lesson-note" role="status">{t("water.loading")}</p>;
  }
  const run = whichRun(water, work);
  return (
    <>
      {run.planet === "made_up" && <p className="lesson-note" role="note">{t("water.planet.madeUpNote")}</p>}
      <MapSlot view={mapView} run={run} work={work} />
    </>
  );
}

// Until the student changes the sunlight, and again whenever the step is about today's numbers, the table is today's.
function whichRun(water: WaterView, work: Workbook): WaterRun {
  const live = work.index === CHANGE || work.index === EXPLORE;
  return live ? water.shown! : water.baseline!;
}

function TableAside({ water, work, example }: { water: WaterView; work: Workbook; example?: ReservoirId }) {
  const { baseline, shown } = water;
  if (!baseline || !shown) return null;
  const live = work.index === CHANGE || work.index === EXPLORE;
  const answering = work.index === CALC;
  return (
    <>
      <ReservoirTable run={whichRun(water, work)} against={baseline} columns={stageFor(work.index, seenChange(water, work))} selected={work.selected} onSelect={work.show} topRow={work.topRow}
        opened={work.opened} onToggle={work.index >= READ ? work.toggle : undefined} answers={work.answers}
        onAnswer={answering ? work.answer : undefined} exampleId={example} />
      {water.busy && live && <p className="lesson-note" role="status">{t("water.updating")}</p>}
      <Problem water={water} />
      <NotModelled ids={baseline.notModelled} />
    </>
  );
}

function Lesson({ water, mapView, onEnd }: { water: WaterView; mapView: WaterMapView; onEnd: (reason: EndReason) => void }) {
  const work = useWorkbook(water);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));
  const example = workedExample(water.baseline);
  const steps: WizardStep[] = [
    { title: t("water.step1.title"), prompt: t("water.step1.prompt"), canContinue: water.baseline !== null && work.selected !== null, body: <SeeBody work={work} /> },
    { title: t("water.step2.title"), prompt: t("water.step2.prompt"), canContinue: work.inspected, body: <ReadBody work={work} /> },
    { title: t("water.step3.title"), prompt: t("water.step3.prompt"), canContinue: entered(water, work, example), body: <CalcBody water={water} work={work} example={example} /> },
    { title: t("water.step4.title"), prompt: t("water.step4.prompt"), canContinue: changeDone(water, work), body: <ChangeBody water={water} work={work} /> },
    { title: t("water.step5.title"), prompt: t("water.step5.prompt"), canContinue: water.baseline !== null && water.guided !== null, body: <FoundBody water={water} work={work} /> },
    { title: t("water.step6.title"), prompt: t("water.step6.prompt"), body: <ExploreBody water={water} work={work} /> },
  ];
  return (
    <Wizard title={t("water.title")} steps={steps} index={work.index} onIndex={work.setIndex} wideSide
      stage={<Stage water={water} work={work} mapView={mapView} />} aside={water.baseline && water.shown ? <TableAside water={water} work={work} example={example} /> : undefined}
      finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />
  );
}

// One planet's session: the opening screen, then the steps. The two warm-up answers and the map start from the opening
// screen. A planet has its own session (a `key`), so choosing the other planet aborts the first one's requests with it
// and nothing it was still waiting for can reach the planet that was chosen.
function Session({ api, mapApi, planet, refocus, onPlanet, onEnd }: { api: WaterApi; mapApi: WaterMapApi; planet: WaterPlanet; refocus: boolean; onPlanet: (planet: WaterPlanet) => void; onEnd: (reason: EndReason) => void }) {
  const loaded = useWater(api, undefined, planet);
  const mapView = useWaterMap(mapApi, planet);
  const [started, setStarted] = useState(false);
  // A reload forgets every answer from the old dataset, so what the student did against it goes too: the lesson starts
  // again at its first step instead of putting their estimates beside numbers from a different model.
  const [epoch, setEpoch] = useState(0);
  const water: WaterView = { ...loaded, reload: () => { loaded.reload(); setEpoch((n) => n + 1); } };
  return started ? <Lesson key={epoch} water={water} mapView={mapView} onEnd={onEnd} /> : <Intro water={water} planet={planet} onPlanet={onPlanet} refocus={refocus} onStart={() => setStarted(true)} />;
}

// One run of the lesson. A restart is a new run, so it comes back to the opening screen and the choice of planet.
function Run({ api, mapApi, onEnd }: { api: WaterApi; mapApi: WaterMapApi; onEnd: (reason: EndReason) => void }) {
  const [planet, setPlanet] = useState<WaterPlanet>(DEFAULT_PLANET);
  const [chose, setChose] = useState(false);
  return <Session key={planet} api={api} mapApi={mapApi} planet={planet} refocus={chose} onPlanet={(next) => { setChose(true); setPlanet(next); }} onEnd={onEnd} />;
}

export default function WaterLesson({ api = waterApi, mapApi = waterMapApi }: { api?: WaterApi; mapApi?: WaterMapApi }) {
  return <Restartable>{(_skipIntro, onEnd) => <Run api={api} mapApi={mapApi} onEnd={onEnd} />}</Restartable>;
}
