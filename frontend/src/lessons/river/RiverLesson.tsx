// Lesson: what does a river do when the height it drains to moves? (#1217, on the #1225 shell.)
// The student predicts, drops the outlet on the real mountain-range engine, and watches the cut
// travel upstream.

import { useCallback, useEffect, useState } from "react";
import { LessonSlider } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t } from "../i18n";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Intro } from "./Intro";
import { Legend } from "./Legend";
import { ProfileChart } from "./ProfileChart";
import {
  CHANGE_MAX_M, CHANGE_MIN_M, CHANGE_STEP_M, cutReachKm, formatYears, riverZones, heightAxis, DROP_TARGET_M, predictionProfile, PREDICTIONS,
  type PredictionId,
} from "./riverModel";
import { riverApi, useRiverRun, type RiverApi, type RiverView } from "./useRiverRun";

const PLAY_MS = 500;

// The steps, by position.
const SINK = 2;
const WATCH = 3;
const FOUND = 4;

function OutletSlider({ river, min = CHANGE_MIN_M, max = 0 }: { river: RiverView; min?: number; max?: number }) {
  return (
    <LessonSlider
      label={max > 0 ? t("river.slider.labelBoth") : t("river.slider.labelSink")} unit="m" value={river.changeM} min={min} max={max} step={CHANGE_STEP_M}
      onChange={river.setChange}
      tip={t("river.slider.tip")}
    />
  );
}

function Stage({ river, frame, predicted, showCut }: { river: RiverView; frame: number; predicted?: number[]; showCut: boolean }) {
  const { shown, still } = river;
  if (!still || !shown) {
    return (
      <p className="lesson-note" role={river.error ? "alert" : "status"} data-tone={river.error ? "warn" : undefined}>
        {river.error ? t("common.modelNoAnswerWith", { error: river.error }) : t("river.stage.building")}{" "}
        {river.error && <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>{t("common.tryAgain")}</button>}
      </p>
    );
  }
  const k = Math.min(frame, shown.frames.length - 1);
  const now = shown.frames[k];
  return (
    <>
      <div className="lesson-pair">
        <figure>
          <div className="lesson-mapwrap">
            <img className="lesson-map" data-shape="square" src={shown.imageUrls[k]}
              alt={t("river.stage.mapAlt", { height: Math.round(now[0]) })} />
            {showCut && <img className="lesson-map-overlay" src={shown.cutOverlayUrls[k]} alt="" />}
          </div>
          <figcaption>{t("river.stage.mapCaption")}</figcaption>
        </figure>
        <figure>
          <ProfileChart distanceKm={shown.distanceKm} start={still.frames[0]} now={now} zones={riverZones(shown, still, k)} water={shown.lakeAlong[k]}
            {...heightAxis(still.frames[0])}
            prediction={predicted} />
          <figcaption>{t("river.stage.profileCaption")}</figcaption>
        </figure>
      </div>
      <div className="lesson-readout">
        <span>{t("river.stage.outletHeight")}<br /><strong>{Math.round(now[0])} m</strong></span>
        <span>{t("common.time")}<br /><strong>{formatYears(k * shown.stepYears)}</strong></span>
        {shown.changeM < 0 && k > 0 && cutReachKm(shown, still, k) > 0 && (
          <span>{t("river.stage.cutReach")}<br /><strong>{t("river.stage.cutReachValue", { km: Math.round(cutReachKm(shown, still, k)) })}</strong></span>
        )}
        {shown.lakeDepthM[k] > 0 && <span>{t("river.stage.standingWater")}<br /><strong>{t("river.stage.standingWaterValue", { m: Math.round(shown.lakeDepthM[k]) })}</strong></span>}
        {river.busy && <span role="status">{t("river.stage.running", { change: formatSigned(river.changeM) })}</span>}
      </div>
      {river.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("common.modelNoAnswerWith", { error: river.error })}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>{t("common.tryAgain")}</button>
        </p>
      )}
    </>
  );
}

function TimeControl({ river, frame, setFrame, last }: { river: RiverView; frame: number; setFrame: (k: number) => void; last: number }) {
  const [playing, setPlaying] = useState(false);
  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => setFrame(-1), PLAY_MS);
    return () => clearInterval(timer);
  }, [playing, setFrame]);
  useEffect(() => {
    if (playing && frame >= last) setPlaying(false);
  }, [playing, frame, last]);
  const step = river.shown?.stepYears ?? 50_000;
  return (
    <div className="lesson-slider">
      <span className="lesson-slider-label">
        <label htmlFor="river-time">{t("common.time")}</label>
      </span>
      <output htmlFor="river-time">{formatYears(frame * step)}</output>
      <input id="river-time" type="range" min={0} max={last} step={1} value={frame}
        onChange={(event) => { setPlaying(false); setFrame(Number(event.target.value)); }} />
      <button type="button" className="lesson-btn" onClick={() => { if (frame >= last) setFrame(0); setPlaying(!playing); }}>
        {playing ? t("common.pause") : t("common.play")}
      </button>
    </div>
  );
}

function Result({ river, choice }: { river: RiverView; choice: PredictionId | null }) {
  // The map and the numbers stay on the last drawn run while a new slider value loads.
  const { shown: run, still } = river;
  const dropped = run && still && run.changeM < 0;
  if (!run || !still || !dropped) return <p className="lesson-note">{t("river.result.needDrop")}</p>;
  const last = run.frames.length - 1;
  const mine = PREDICTIONS.find((p) => p.id === choice);
  return (
    <>
      <div className="lesson-compare">
        <div>{t("river.result.yours")}<strong>{mine ? t(mine.short) : t("common.dash")}</strong></div>
        <div>{t("river.result.model")}<strong>{t("river.prediction.upstreamShort")}</strong>{t("river.result.modelCut", { km: Math.round(cutReachKm(run, still, last)), time: formatYears(last * run.stepYears) })}</div>
      </div>
      <p>{t("river.result.explain", { depth: Math.abs(run.changeM) })}</p>
    </>
  );
}

function Lesson({ river, onEnd }: { river: RiverView; onEnd: (reason: EndReason) => void }) {
  const [index, setIndex] = useState(0);
  const [choice, setChoice] = useState<PredictionId | null>(null);
  const [frame, setFrame] = useState(0);
  const [watched, setWatched] = useState(false);
  // Other land cut lower is drawn orange over the map. It hides the land below, so it starts off.
  const [showCut, setShowCut] = useState(false);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));
  const last = (river.shown?.frames.length ?? 1) - 1;
  // The play timer asks for "the next frame" with -1, so it never needs the current value.
  const move = useCallback((k: number) => setFrame((f) => (k < 0 ? Math.min(f + 1, last) : Math.min(k, last))), [last]);
  useEffect(() => {
    if (index === WATCH && frame >= last && last > 0 && river.changeM < 0) setWatched(true);
  }, [index, frame, last, river.changeM]);

  const goTo = (i: number) => {
    // The sinking step shows the moment after the change, and the watching step starts from the same
    // picture, so the view stays where the student left it; Play runs on from there.
    if (i === SINK || i === WATCH) setFrame(1);
    setIndex(i);
  };
  const dropped = river.shown !== null && river.shown.changeM < 0;
  // "Spreads upstream" has no curve of its own: the model run is that spread, so only the other guesses are drawn.
  const final = river.shown && river.still && choice !== "upstream" ? predictionProfile(choice ?? "mouth", river.still.frames[0], river.still.distanceKm, river.shown.changeM) : undefined;

  const steps: WizardStep[] = [
    {
      title: t("river.step1.title"),
      prompt: t("river.step1.prompt"),
    },
    {
      title: t("river.step2.title"),
      prompt: t("river.step2.prompt"),
      canContinue: choice !== null,
      body: (
        <div className="lesson-choices">
          {PREDICTIONS.map((p) => (
            <button key={p.id} type="button" className="lesson-choice" aria-pressed={choice === p.id} onClick={() => setChoice(p.id)}>
              {t(p.label)}
            </button>
          ))}
        </div>
      ),
    },
    {
      title: t("river.step3.title"),
      prompt: t("river.step3.prompt", { drop: DROP_TARGET_M }),
      canContinue: river.visited.has(DROP_TARGET_M),
      body: <OutletSlider river={river} />,
    },
    {
      title: t("river.step4.title"),
      prompt: t("river.step4.prompt", { stepYears: formatNumber(river.shown?.stepYears ?? 50_000) }),
      canContinue: watched,
      body: <TimeControl river={river} frame={frame} setFrame={move} last={last} />,
    },
    {
      title: t("river.step5.title"),
      prompt: t("river.step5.prompt"),
      body: (
        <>
          <Result river={river} choice={choice} />
          <OutletSlider river={river} min={CHANGE_MIN_M} max={CHANGE_MAX_M} />
          <TimeControl river={river} frame={frame} setFrame={move} last={last} />
          <p className="lesson-note">
            {t("river.result.caveat")} {dropped ? t("river.result.landAt", { change: formatSigned(river.changeM) }) : ""}
          </p>
        </>
      ),
    },
  ];

  const predicted = index === FOUND && dropped ? final : undefined;
  return (
    <Wizard title={t("river.title")} steps={steps} index={index} onIndex={goTo} stage={<Stage river={river} frame={index === WATCH || index === FOUND ? frame : index === SINK ? 1 : 0} predicted={predicted} showCut={showCut} />}
      aside={<Legend showCut={showCut} onShowCut={setShowCut} showPrediction={predicted !== undefined} />}
      finish={{ label: t("nav.done"), onClick: () => onEnd("done") }} />
  );
}

// One run of the lesson: the opening screen, then the steps. The six warm-up runs start from the
// opening screen, so the sliders answer quickly. A restart skips the opening; the server is awake.
function Run({ api, skipIntro, onEnd }: { api: RiverApi; skipIntro: boolean; onEnd: (reason: EndReason) => void }) {
  const river = useRiverRun(api);
  const [started, setStarted] = useState(skipIntro);
  return started ? <Lesson river={river} onEnd={onEnd} /> : <Intro river={river} onStart={() => setStarted(true)} />;
}

export default function RiverLesson({ api = riverApi }: { api?: RiverApi }) {
  return <Restartable>{(skipIntro, onEnd) => <Run api={api} skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
