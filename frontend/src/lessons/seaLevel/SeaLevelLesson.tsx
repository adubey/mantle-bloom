// Lesson: how does sea level move the shoreline? (#1224, prototype under #1225.) The student
// guesses, then moves the real engine's sea level and compares.

import { useState } from "react";
import { LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { t } from "../i18n";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import {
  FALL_TARGET_M, GUESSES, landGainPercent, landLossPercent, millionKm2, RISE_TARGET_M, SEA_MAX_M, SEA_MIN_M, SEA_STEP_M,
  type Guess,
} from "./seaLevelModel";
import { Intro } from "./Intro";
import { useSeaLevel, type SeaLevelView } from "./useSeaLevel";

function Stage({ sea }: { sea: SeaLevelView }) {
  // The readout is for the map beside it, not for the slider, which may be a request ahead.
  const drawn = sea.shown?.levelM;
  const land = drawn === undefined ? undefined : sea.landByLevel[drawn];
  const stale = sea.busy || drawn !== sea.levelM;
  return (
    <>
      {sea.shown ? (
        <img className="lesson-map" data-stale={stale && !sea.error} src={sea.shown.imageUrl}
          alt={t("seaLevel.stage.alt", { level: formatSigned(sea.shown.levelM) })} />
      ) : (
        <p className="lesson-note" role="status">{sea.error ? t("seaLevel.stage.loadFailed") : t("seaLevel.stage.loading")}</p>
      )}
      <div className="lesson-readout">
        <span>{t("seaLevel.stage.drawnAt")}<br /><strong>{drawn === undefined ? t("common.loadingValue") : `${formatSigned(drawn)} m`}</strong></span>
        <span>{t("seaLevel.stage.landArea")}<br /><strong>{land === undefined ? t("common.loadingValue") : t("units.millionKm2", { n: millionKm2(land) })}</strong></span>
        {stale && !sea.error && <span role="status">{t("seaLevel.stage.updating")}</span>}
      </div>
      {sea.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("common.modelNoAnswerWith", { error: sea.error })}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={sea.retry}>{t("common.tryAgain")}</button>
        </p>
      )}
    </>
  );
}

function SeaSlider({ sea }: { sea: SeaLevelView }) {
  return (
    <LessonSlider
      label={t("seaLevel.slider.label")} icon="wave" unit="m" value={sea.levelM}
      min={SEA_MIN_M} max={SEA_MAX_M} step={SEA_STEP_M} onChange={sea.setLevel}
      tip={t("seaLevel.slider.tip")}
    />
  );
}

function Result({ sea, guess }: { sea: SeaLevelView; guess: Guess | null }) {
  const base = sea.landByLevel[0];
  const risen = sea.landByLevel[RISE_TARGET_M];
  const fallen = sea.landByLevel[FALL_TARGET_M];
  if (base === undefined || risen === undefined || fallen === undefined) {
    return <p className="lesson-note">{t("seaLevel.result.needVisits", { rise: RISE_TARGET_M, fall: FALL_TARGET_M })}</p>;
  }
  return (
    <>
      <div className="lesson-compare">
        <div>{t("seaLevel.result.yourGuess")}<strong>{guess ? `${guess.percent}%` : t("common.dash")}</strong>{t("seaLevel.result.guessUnder", { rise: RISE_TARGET_M })}</div>
        <div>{t("seaLevel.result.theModel")}<strong>{landLossPercent(base, risen).toFixed(0)}%</strong>{t("seaLevel.result.modelUnder")}</div>
      </div>
      <p>{t("seaLevel.result.fallLine", { fall: FALL_TARGET_M, gain: landGainPercent(base, fallen).toFixed(0) })}</p>
      <p className="lesson-note">{t("seaLevel.result.caveat")}</p>
    </>
  );
}

function Lesson({ sea, onEnd }: { sea: SeaLevelView; onEnd: (reason: EndReason) => void }) {
  const [index, setIndex] = useState(0);
  const [guess, setGuess] = useState<Guess | null>(null);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));

  const steps: WizardStep[] = [
    {
      title: t("seaLevel.step1.title"),
      prompt: t("seaLevel.step1.prompt"),
    },
    {
      title: t("seaLevel.step2.title"),
      prompt: t("seaLevel.step2.prompt", { rise: RISE_TARGET_M }),
      canContinue: guess !== null,
      body: (
        <div className="lesson-choices">
          {GUESSES.map((g) => (
            <button key={g.label} type="button" className="lesson-choice" aria-pressed={guess === g} onClick={() => setGuess(g)}>
              {t(g.label)}
            </button>
          ))}
        </div>
      ),
    },
    {
      title: t("seaLevel.step3.title"),
      prompt: t("seaLevel.step3.prompt", { rise: RISE_TARGET_M }),
      canContinue: sea.landByLevel[RISE_TARGET_M] !== undefined,
      body: <SeaSlider sea={sea} />,
    },
    {
      title: t("seaLevel.step4.title"),
      prompt: t("seaLevel.step4.prompt", { fall: FALL_TARGET_M }),
      canContinue: sea.landByLevel[FALL_TARGET_M] !== undefined,
      body: <SeaSlider sea={sea} />,
    },
    {
      title: t("seaLevel.step5.title"),
      prompt: t("seaLevel.step5.prompt"),
      body: (
        <>
          <Result sea={sea} guess={guess} />
          <SeaSlider sea={sea} />
        </>
      ),
    },
  ];

  return <Wizard title={t("lesson.seaLevel.title")} steps={steps} index={index} onIndex={setIndex} stage={<Stage sea={sea} />}
    finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />;
}

// One run of the lesson: the opening screen, then the steps. The map is requested from the
// opening screen on, so it is drawn by the time the student starts (#1229). A restart skips the
// opening, since the server is already awake.
function Run({ skipIntro, onEnd }: { skipIntro: boolean; onEnd: (reason: EndReason) => void }) {
  const sea = useSeaLevel();
  const [started, setStarted] = useState(skipIntro);
  return started ? <Lesson sea={sea} onEnd={onEnd} /> : <Intro sea={sea} onStart={() => setStarted(true)} />;
}

export default function SeaLevelLesson() {
  return <Restartable>{(skipIntro, onEnd) => <Run skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
