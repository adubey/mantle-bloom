import { useState } from "react";
import { ChoiceList, LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t } from "../i18n";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Charts } from "./Charts";
import { WorldLabel } from "./WorldLabel";
import { Globes } from "./Globes";
import { Intro } from "./Intro";
import { change, gap, interval, lastYear, measurement, worlds, type Pair, type World } from "./iceSeaModel";
import { useIceSea, type LoadPair } from "./useIceSea";

const choices = [
  { id: "400", label: "iceSea.reference" },
  { id: "800", label: "iceSea.double" },
] as const;

const predictions = [
  { id: "higher", label: "iceSea.higher" },
  { id: "lower", label: "iceSea.lower" },
  { id: "same", label: "iceSea.same" },
] as const;
type Guess = typeof predictions[number]["id"];

function Opening() {
  return (
    <>
      <table className="lesson-table ice-start">
        <thead><tr>
          <th scope="col">{t("iceSea.air")}</th>
          {worlds.map((id) => <th scope="col" key={id}><WorldLabel id={id} /></th>)}
        </tr></thead>
        <tbody>
          <tr><th scope="row">{t("iceSea.sea")}</th>{worlds.map((id) => <td key={id}>{measurement("level_m", 0)}</td>)}</tr>
          <tr><th scope="row">{t("iceSea.ice")}</th>{worlds.map((id) => <td key={id}>{measurement("ice_km3", 0)}</td>)}</tr>
        </tbody>
      </table>
      <div>{t("iceSea.ppm")}</div>
      <div className="lesson-note">{t("iceSea.iceNote")}</div>
    </>
  );
}

function Prediction({ guess }: { guess: Guess }) {
  const option = predictions.find((p) => p.id === guess)!;
  return <div className="ice-guess"><span>{t("iceSea.guess")}</span><strong>{t(option.label)}</strong></div>;
}

function Time({ year, set }: { year: number; set: (year: number) => void }) {
  return <LessonSlider label={t("iceSea.time")} tip={t("iceSea.timeTip")} unit={t("iceSea.years")}
    value={year} min={0} max={lastYear} step={interval} signed={false} onChange={set} />;
}

function Stores({ values, title }: { values: ReturnType<typeof change>; title: string }) {
  return (
    <div className="ice-stores">
      <strong>{title}</strong>
      <dl>
        <dt>{t("iceSea.glaciers")}</dt><dd>{measurement("ice_km3", values.ice_km3)}</dd>
        <dt>{t("iceSea.other")}</dt><dd>{measurement("other_km3", values.other_km3)}</dd>
        <dt>{t("iceSea.ocean")}</dt><dd>{measurement("ocean_km3", values.ocean_km3)}</dd>
      </dl>
      <p className="lesson-note">{t("iceSea.approximate")}</p>
    </div>
  );
}

function Result({ pair, guess }: { pair: Pair; guess: Guess }) {
  const values = gap(pair, lastYear);
  return (
    <>
      <Prediction guess={guess} />
      <p>{t("iceSea.result", { gap: measurement("level_m", values.level_m, false) })}</p>
      <Stores values={values} title={t("iceSea.difference")} />
      <p>{t("iceSea.cause")}</p>
    </>
  );
}

function Limits({ pair }: { pair: Pair }) {
  return (
    <>
      <div className="ice-limits">
        <strong>{t("iceSea.limitsTitle")}</strong>
        <p>{t("iceSea.limits")}</p>
        <p>{t("iceSea.caution")}</p>
      </div>
      <p className="lesson-note">{t("iceSea.source", {
        density: formatNumber(pair.node_density), date: pair.prepared, revision: pair.revision.slice(0, 8),
      })}</p>
    </>
  );
}

interface Props { load?: LoadPair }

function Session({ load, skipIntro, onEnd }: Props & { skipIntro: boolean; onEnd: (reason: EndReason) => void }) {
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));
  const { data: pair, failed, retry } = useIceSea(load);
  const [started, setStarted] = useState(skipIntro);
  const [guess, setGuess] = useState<Guess | null>(null);
  const [locked, setLocked] = useState(false);
  const [index, setIndex] = useState(0);
  const [year, setYear] = useState(interval);
  const [focus, setFocus] = useState<World>("800");
  const [exploreYear, setExploreYear] = useState(lastYear);
  if (!started) return <Intro failed={failed} onRetry={retry} onStart={() => setStarted(true)} />;
  const steps: WizardStep[] = [
    {
      title: t("iceSea.predict"), prompt: t("iceSea.question"), canContinue: !!guess && !!pair,
      body: locked && guess ? <Prediction guess={guess} /> :
        <ChoiceList options={predictions} selected={guess} onSelect={setGuess} />,
    },
    {
      title: t("iceSea.watch"), prompt: t("iceSea.slide"), canContinue: year === lastYear,
      body: pair && <>
        <Time year={year} set={setYear} />
        <p>{t("iceSea.temperature", {
          reference: t("iceSea.degrees", { n: formatNumber(pair.runs["400"].mean_c, 2) }),
          warm: t("iceSea.degrees", { n: formatNumber(pair.runs["800"].mean_c, 2) }),
        })}</p>
      </>,
    },
    {
      title: t("iceSea.compare"), prompt: t("iceSea.comparePrompt"),
      body: pair && guess && <Result pair={pair} guess={guess} />,
    },
    {
      title: t("iceSea.explore"), prompt: t("iceSea.scrub"),
      body: pair && <>
        <ChoiceList options={choices} selected={focus} onSelect={setFocus} />
        <Time year={exploreYear} set={setExploreYear} />
        <Stores title={t("iceSea.changes")} values={change(pair.runs[focus], exploreYear)} />
      </>,
    },
  ];
  function navigate(next: number) {
    setLocked(true);
    setIndex(next);
  }
  let stage;
  if (failed) {
    stage = <div role="alert">{t("iceSea.failed")} <button type="button" className="lesson-btn" onClick={retry}>{t("common.tryAgain")}</button></div>;
  } else if (!pair) {
    stage = <p role="status">{t("iceSea.loading")}</p>;
  } else {
    const opening = index === 0;
    const view = { pair, year: opening ? 0 : index === 3 ? exploreYear : year, focus: index === 3 ? focus : undefined };
    // Keep the globes mounted so Back, Next and Explore preserve the student's chosen location.
    stage = <>
      <h2>{opening ? t("iceSea.start") : t("iceSea.at", { year: formatNumber(view.year) })}</h2>
      {opening && <div>{t("iceSea.copies")}</div>}
      <Globes {...view} opening={opening} />
      {opening ? <Opening /> : <Charts {...view} />}
    </>;
  }
  return <Wizard title={t("lesson.iceSea.title")} steps={steps} index={index} onIndex={navigate}
    stage={stage} aside={index === 2 && pair && <Limits pair={pair} />}
    finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />;
}

export default function IceSeaLesson({ load }: Props) {
  return <Restartable>{(skipIntro, onEnd) => <Session load={load} skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
