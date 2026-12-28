import { useState } from "react";
import { Choices } from "../Choices";
import { LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t } from "../i18n";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Intro } from "./Intro";
import { SectionView } from "./SectionView";
import { STEP, TARGET, shoreText, measurements, validGuess, type Coast } from "./floatingCrustModel";
import { fetchCoast, useFloatingCrust } from "./useFloatingCrust";

function Removal({ value, set }: { value: number; set: (m: number) => void }) {
  return <LessonSlider label={t("crust.remove.label")} tip={t("crust.remove.tip")} value={value}
    onChange={set} min={0} max={TARGET} step={STEP} unit={t("crust.metres")} signed={false} />;
}

function Comparison({ coast, guess }: { coast: Coast; guess: string }) {
  const final = coast.frames[TARGET / STEP];
  const { rise, drop } = measurements(coast, final);
  return <>
    <div className="lesson-compare">
      <div>{t("crust.compare.guess")}<strong>{t("crust.compare.value", { rise: formatNumber(Number(guess)) })}</strong></div>
      <div>{t("crust.compare.model")}<strong>{t("crust.compare.value", { rise: formatNumber(rise) })}</strong></div>
    </div>
    <p>{t("crust.compare.summary", {
      drop: formatNumber(drop), before: shoreText(coast.frames[0]), after: shoreText(final),
    })}</p>
  </>;
}

function Lesson({ coast, finish }: { coast: Coast; finish: () => void }) {
  const [index, setIndex] = useState(0);
  const [choice, setChoice] = useState<"wet" | "dry" | null>(null);
  const [guess, setGuess] = useState("");
  const [locked, setLocked] = useState(false);
  const [removed, setRemoved] = useState(0);
  const [explanation, setExplanation] = useState("");
  const [explore, setExplore] = useState(TARGET);
  const initial = measurements(coast, coast.frames[0]);
  const comparison = <Comparison coast={coast} guess={guess} />;
  const steps: WizardStep[] = [
    {
      title: t("crust.find.title"), prompt: t("crust.find.prompt", { distance: formatNumber(coast.marker_km) }),
      canContinue: choice !== null,
      body: <>
        <Choices options={[{ id: "wet", label: "crust.find.wet" }, { id: "dry", label: "crust.find.dry" }]}
          value={choice} onChange={setChoice} />
        {choice && <p role="status">{t("crust.find.answer", { depth: formatNumber(-initial.markerHeight) })}</p>}
      </>,
    },
    {
      title: t("crust.predict.title"), prompt: t("crust.predict.prompt"), canContinue: validGuess(guess),
      body: <>
        <label className="crust-field">{t("crust.predict.label")}
          <input inputMode="numeric" value={guess} readOnly={locked} onChange={(e) => setGuess(e.target.value)}
            aria-describedby="crust-help" />
        </label>
        <p id="crust-help" className="lesson-note">{t(locked ? "crust.predict.locked" : "crust.predict.help")}</p>
      </>,
    },
    {
      title: t("crust.remove.title"), prompt: t("crust.remove.prompt"), canContinue: removed === TARGET,
      body: <Removal value={removed} set={setRemoved} />,
    },
    {
      title: t("crust.compare.title"), prompt: t("crust.compare.prompt"), canContinue: explanation.trim().length > 0,
      body: <>
        {comparison}
        <label className="crust-field">{t("crust.compare.explain")}
          <textarea rows={3} value={explanation} onChange={(e) => setExplanation(e.target.value)} />
        </label>
        <p className="lesson-note">{t("crust.compare.limits")}</p>
      </>,
    },
    {
      title: t("crust.explore.title"), prompt: t("crust.explore.prompt"),
      body: <><Removal value={explore} set={setExplore} /><p>{t("crust.explore.why")}</p></>,
    },
  ];
  const current = index < 2 ? 0 : index === 4 ? explore : removed;
  const goTo = (next: number) => {
    if (next === 2) setLocked(true);
    setIndex(next);
  };
  const card = index === 4 && <div className="crust-card">
    <h3>{t("crust.explore.card")}</h3>{comparison}<blockquote>{explanation}</blockquote>
  </div>;
  return <Wizard title={t("lesson.crust.title")} steps={steps} index={index} onIndex={goTo}
    stage={<SectionView coast={coast} frame={coast.frames[current / STEP]} />} aside={card}
    finish={{ label: t("nav.done"), onClick: finish }} />;
}

interface RunProps {
  load: typeof fetchCoast;
  skipIntro: boolean;
  onEnd: (reason: EndReason) => void;
}

function Run({ load, skipIntro, onEnd }: RunProps) {
  const { coast, failed, retry } = useFloatingCrust(load);
  const [started, setStarted] = useState(skipIntro);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"), started);
  if (!started) return <Intro failed={failed} retry={retry} start={() => setStarted(true)} />;
  if (!coast) return <main className="lesson-index">
    <p role="status">{t(failed ? "common.modelNoAnswer" : "app.loading")}</p>
    {failed && <button className="lesson-btn" onClick={retry}>{t("common.tryAgain")}</button>}
  </main>;
  return <Lesson coast={coast} finish={() => onEnd("done")} />;
}

export default function FloatingCrustLesson({ load = fetchCoast }: { load?: typeof fetchCoast }) {
  return <Restartable>{(skipIntro, onEnd) => <Run load={load} skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
