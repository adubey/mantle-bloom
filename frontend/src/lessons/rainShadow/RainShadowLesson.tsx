// Lesson: why is one side of a mountain range wetter? (#1221, on the #1225 shell.) The student predicts which
// side the rain falls on, watches the model's rain on a real mountain-range run, reverses the wind and sees
// the rain shadow move to the other side, then paints a range of their own and tries winds on it. The wind is
// shown by arrows, and the picture is never turned.

import { useState } from "react";
import { Choices } from "../Choices";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t } from "../i18n";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Intro } from "./Intro";
import { Legend } from "./Legend";
import { RainChart } from "./RainChart";
import {
  leePercent, PREDICTIONS, rainAxisMax, wetterSide, windAngle, WIND_NORTH, WIND_SOUTH, type PredictionId,
} from "./rainShadowModel";
import { SandboxControls, SandboxLegend, SandboxStage } from "./Sandbox";
import { rainApi, useRainShadow, type RainApi, type RainView } from "./useRainShadow";
import { sandboxApi, useSandbox, type SandboxApi } from "./useSandbox";
import { WindArrows, WindButton } from "./WindArrows";

// The steps, by position.
const RAIN = 2;
const DRAW = 5;

function WindChoice({ rain }: { rain: RainView }) {
  // Two arrows: press the one that points the way the wind should blow.
  return (
    <div className="lesson-wind-choice" role="group" aria-label={t("rain.wind.label")}>
      <WindButton angleDeg={180} label={t("rain.wind.toLeft")} pressed={rain.windFrom === WIND_NORTH} onClick={() => rain.setWind(WIND_NORTH)} />
      <WindButton angleDeg={0} label={t("rain.wind.toRight")} pressed={rain.windFrom === WIND_SOUTH} onClick={() => rain.setWind(WIND_SOUTH)} />
    </div>
  );
}

function Stage({ rain, showRain, choice }: { rain: RainView; showRain: boolean; choice: PredictionId | null }) {
  const { shown } = rain;
  if (!shown) {
    return (
      <p className="lesson-note" role={rain.error ? "alert" : "status"} data-tone={rain.error ? "warn" : undefined}>
        {rain.error ? t("common.modelNoAnswerWith", { error: rain.error }) : t("rain.stage.building")}{" "}
        {rain.error && <button type="button" className="lesson-btn" data-variant="quiet" onClick={rain.retry}>{t("common.tryAgain")}</button>}
      </p>
    );
  }
  return (
    <>
      <div className="lesson-pair">
        <figure>
          <div className="lesson-mapwrap">
            <img className="lesson-map" data-shape="square" src={showRain ? shown.mapUrl : shown.reliefUrl}
              alt={t(showRain ? "rain.stage.mapAltRain" : "rain.stage.mapAltGround")} />
            <WindArrows angleDeg={windAngle(shown)} />
          </div>
          <figcaption>{t("rain.stage.mapCaption")}</figcaption>
        </figure>
        <figure>
          <RainChart run={shown} showRain={showRain} rainMax={rainAxisMax(rain.runs)} choice={choice} />
          <figcaption>{t(showRain ? "rain.stage.chartCaptionRain" : "rain.stage.chartCaptionGround")}</figcaption>
        </figure>
      </div>
      <div className="lesson-readout">
        {showRain && <span>{t("rain.stage.upwindRain")}<br /><strong>{t("rain.stage.mmPerYear", { mm: formatNumber(shown.upwindMm) })}</strong></span>}
        {showRain && <span>{t("rain.stage.leeRain")}<br /><strong>{t("rain.stage.mmPerYear", { mm: formatNumber(shown.leeMm) })}</strong></span>}
        {rain.busy && <span role="status">{t("rain.stage.running")}</span>}
      </div>
      {rain.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("common.modelNoAnswerWith", { error: rain.error })}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={rain.retry}>{t("common.tryAgain")}</button>
        </p>
      )}
    </>
  );
}

function Result({ rain, choice }: { rain: RainView; choice: PredictionId | null }) {
  // The numbers stay on the last drawn answer while a new wind loads.
  const run = rain.shown;
  if (!run) return <p className="lesson-note">{t("rain.result.needRain")}</p>;
  const mine = PREDICTIONS.find((p) => p.id === choice);
  const model = PREDICTIONS.find((p) => p.id === wetterSide(run));
  return (
    <>
      <div className="lesson-compare">
        <div>{t("rain.result.yours")}<strong>{mine ? t(mine.short) : t("common.dash")}</strong></div>
        <div>{t("rain.result.model")}<strong>{model ? t(model.short) : t("common.dash")}</strong>
          {t("rain.result.modelNumbers", { upwind: formatNumber(run.upwindMm), lee: formatNumber(run.leeMm), percent: leePercent(run) })}</div>
      </div>
      <p>{t("rain.result.explain")}</p>
    </>
  );
}

function Lesson({ rain, sandboxApi: api, onEnd }: { rain: RainView; sandboxApi: SandboxApi; onEnd: (reason: EndReason) => void }) {
  const [index, setIndex] = useState(0);
  const sandbox = useSandbox(api);
  const [choice, setChoice] = useState<PredictionId | null>(null);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));

  const goTo = (i: number) => {
    // The first steps and the rain step are all the south wind; the student turns it in the next step.
    if (i <= RAIN && rain.windFrom !== WIND_SOUTH) rain.setWind(WIND_SOUTH);
    setIndex(i);
  };
  const southReady = rain.run !== null && rain.windFrom === WIND_SOUTH;
  const steps: WizardStep[] = [
    { title: t("rain.step1.title"), prompt: t("rain.step1.prompt") },
    {
      title: t("rain.step2.title"),
      prompt: t("rain.step2.prompt"),
      canContinue: choice !== null,
      body: <Choices options={PREDICTIONS} value={choice} onChange={setChoice} />,
    },
    {
      title: t("rain.step3.title"),
      prompt: t("rain.step3.prompt"),
      // Next waits for the rain to be on the stage, never for the background warm-up.
      canContinue: southReady,
    },
    {
      title: t("rain.step4.title"),
      prompt: t("rain.step4.prompt"),
      canContinue: rain.visited.has(WIND_NORTH) && rain.windFrom === WIND_NORTH && rain.run !== null,
      body: <WindChoice rain={rain} />,
    },
    {
      title: t("rain.step5.title"),
      prompt: t("rain.step5.prompt"),
      body: (
        <>
          <Result rain={rain} choice={choice} />
          <WindChoice rain={rain} />
          <p className="lesson-note">{t("rain.result.caveat")}</p>
        </>
      ),
    },
    {
      title: t("rain.step6.title"),
      prompt: t("rain.step6.prompt"),
      body: <SandboxControls sandbox={sandbox} />,
    },
  ];

  const showRain = index >= RAIN;
  const drawing = index === DRAW;
  return (
    <Wizard title={t("rain.title")} steps={steps} index={index} onIndex={goTo}
      stage={drawing ? <SandboxStage sandbox={sandbox} /> : <Stage rain={rain} showRain={showRain} choice={choice} />}
      aside={drawing ? <SandboxLegend sandbox={sandbox} />
        : <Legend ramp={showRain ? rain.shown?.ramp ?? null : null} showBands={showRain && choice !== null} />}
      finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />
  );
}

// One run of the lesson: the opening screen, then the steps. Both winds' answers start loading from the
// opening screen. A restart skips the opening; the server is awake.
function Run({ api, sandboxApi: drawApi, skipIntro, onEnd }: { api: RainApi; sandboxApi: SandboxApi; skipIntro: boolean; onEnd: (reason: EndReason) => void }) {
  const rain = useRainShadow(api);
  const [started, setStarted] = useState(skipIntro);
  return started ? <Lesson rain={rain} sandboxApi={drawApi} onEnd={onEnd} /> : <Intro rain={rain} onStart={() => setStarted(true)} />;
}

export default function RainShadowLesson({ api = rainApi, drawApi = sandboxApi }: { api?: RainApi; drawApi?: SandboxApi }) {
  return <Restartable>{(skipIntro, onEnd) => <Run api={api} sandboxApi={drawApi} skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
