// Lesson: how do a snowline and a glacier's end answer a warmer or cooler climate? (#1218, #1249)

import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { ChoiceList, LessonSlider, TimeControl } from "../Control";
import { Restartable, type EndReason } from "../Ended";
import { formatNumber, t } from "../i18n";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { LengthTimeChart, ValleyProfileChart } from "./GlacierChart";
import {
  heightAxis, lagYears, lengthChangeKm, PREDICTIONS, TEMP_MAX_C, TEMP_MIN_C, TEMP_STEP_C, WARM_TARGET_C,
  type GlacierRun, type PredictionId,
} from "./glacierModel";
import { Intro } from "./Intro";
import { glacierApi, useGlacierRun, type GlacierApi, type GlacierView } from "./useGlacierRun";

const GlacierMesh = lazy(() => import("./GlacierMesh"));

const PLAY_MS = 350;
const WARM_STEP = 2;
const WATCH_STEP = 3;
const RESULT_STEP = 4;
const FREE_STEP = 5;

function TempSlider({ glacier }: { glacier: GlacierView }) {
  return (
    <LessonSlider
      label={t("glacier.slider.label")}
      unit="°C"
      value={glacier.tempOffsetC}
      min={TEMP_MIN_C}
      max={TEMP_MAX_C}
      step={TEMP_STEP_C}
      onChange={glacier.setTemp}
      tip={t("glacier.slider.tip")}
    />
  );
}

function GlacierTime({
  stepYears, frame, setFrame, last,
}: { stepYears: number; frame: number; setFrame: (k: number) => void; last: number }) {
  return (
    <TimeControl
      frame={frame}
      last={last}
      playMs={PLAY_MS}
      label={t("glacier.units.modelYears", { n: formatNumber(frame * stepYears) })}
      setFrame={setFrame}
    />
  );
}

function StagePanels({
  shown, k, lengthNow, showTimeChart, markedYear, onMarkYear, customBed, customRun, onDrawBed, onDrawEnd,
}: {
  shown: GlacierRun;
  k: number;
  lengthNow: number;
  showTimeChart: boolean;
  markedYear: number | null;
  onMarkYear?: (year: number) => void;
  customBed: number[] | null;
  customRun: GlacierRun | null;
  onDrawBed?: (bedM: number[]) => void;
  onDrawEnd?: (bedM: number[]) => void;
}) {
  const drawing = Boolean(onDrawBed);
  const bedShown = drawing && customBed ? customBed : shown.bedM;
  const iceShown = drawing && customBed && !customRun ? bedShown.map(() => 0) : shown.iceFrames[k];
  const mapFigure = (
    <figure>
      <div className="lesson-mapwrap">
        <Suspense fallback={<p className="lesson-note" role="status">{t("app.loading")}</p>}>
          <GlacierMesh
            cropN={shown.cropN}
            elevationM={shown.cropZ}
            rainM={shown.cropRain}
            iceM={shown.cropIceFrames[k]}
            alt={t("glacier.stage.mapAlt", { temp: formatSigned(shown.tempOffsetC), length: lengthNow })}
          />
        </Suspense>
      </div>
      <figcaption>{t("glacier.stage.mapCaption")}</figcaption>
    </figure>
  );
  return (
    <div className="lesson-pair">
      {drawing ? (
        <figure>
          <ValleyProfileChart
            distanceKm={shown.distanceKm}
            bedM={bedShown}
            iceM={iceShown}
            snowlineM={shown.snowlineM}
            baselineSnowlineM={shown.baselineSnowlineM}
            tempOffsetC={shown.tempOffsetC}
            yMin={0}
            yMax={5000}
            onDrawBed={onDrawBed}
            onDrawEnd={onDrawEnd}
          />
          <figcaption>{t("glacier.stage.customProfileCaption")}</figcaption>
        </figure>
      ) : mapFigure}
      {drawing ? mapFigure : (
        <figure>
          {showTimeChart ? (
            <LengthTimeChart
              lengthKm={shown.lengthKm}
              stepYears={shown.stepYears}
              frame={k}
              markedYear={markedYear}
              onMarkYear={onMarkYear}
            />
          ) : (
            <ValleyProfileChart
              distanceKm={shown.distanceKm}
              bedM={shown.bedM}
              iceM={shown.iceFrames[k]}
              snowlineM={shown.snowlineM}
              baselineSnowlineM={shown.baselineSnowlineM}
              tempOffsetC={shown.tempOffsetC}
              {...heightAxis(shown.bedM, shown.iceFrames)}
            />
          )}
          <figcaption>{showTimeChart ? t("glacier.stage.timeCaption") : t("glacier.stage.profileCaption")}</figcaption>
        </figure>
      )}
    </div>
  );
}

function Stage({
  glacier, frame, showTimeChart, markedYear, onMarkYear, customRun, customBed, customBusy, customError, onDrawBed, onDrawEnd,
}: {
  glacier: GlacierView;
  frame: number;
  showTimeChart: boolean;
  markedYear: number | null;
  onMarkYear?: (year: number) => void;
  customRun: GlacierRun | null;
  customBed: number[] | null;
  customBusy: boolean;
  customError: string | null;
  onDrawBed?: (bedM: number[]) => void;
  onDrawEnd?: (bedM: number[]) => void;
}) {
  const shown = onDrawBed ? (customRun ?? glacier.shown) : glacier.shown;
  if (!shown) {
    return (
      <p className="lesson-note" role={glacier.error ? "alert" : "status"} data-tone={glacier.error ? "warn" : undefined}>
        {glacier.error ? t("common.modelNoAnswerWith", { error: glacier.error }) : t("glacier.stage.building")}{" "}
        {glacier.error && (
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={glacier.retry}>{t("common.tryAgain")}</button>
        )}
      </p>
    );
  }
  const k = Math.min(frame, shown.iceFrames.length - 1);
  const lengthNow = shown.lengthKm[k] ?? 0;
  const stageError = onDrawBed ? (customError ?? glacier.error) : glacier.error;
  return (
    <>
      <StagePanels
        shown={shown}
        k={k}
        lengthNow={lengthNow}
        showTimeChart={showTimeChart}
        markedYear={markedYear}
        onMarkYear={onMarkYear}
        customBed={customBed}
        customRun={customRun}
        onDrawBed={onDrawBed}
        onDrawEnd={onDrawEnd}
      />
      <div className="lesson-readout">
        <span>{t("glacier.stage.snowline")}<br /><strong>{formatNumber(shown.snowlineM)} m</strong></span>
        <span>{t("glacier.stage.length")}<br /><strong>{lengthNow.toFixed(1)} km</strong></span>
        <span>{t("common.time")}<br /><strong>{t("glacier.units.modelYears", { n: formatNumber(k * shown.stepYears) })}</strong></span>
        {(glacier.busy || customBusy) && <span role="status">{t("glacier.stage.running", { temp: formatSigned(glacier.tempOffsetC) })}</span>}
      </div>
      {stageError && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("common.modelNoAnswerWith", { error: stageError })}{" "}
          {glacier.error && (
            <button type="button" className="lesson-btn" data-variant="quiet" onClick={glacier.retry}>{t("common.tryAgain")}</button>
          )}
        </p>
      )}
    </>
  );
}

function Result({
  glacier, choice, markedYear,
}: { glacier: GlacierView; choice: PredictionId | null; markedYear: number | null }) {
  const { shown: run } = glacier;
  if (!run) return null;
  const mine = PREDICTIONS.find((p) => p.id === choice);
  const lag = lagYears(run.lengthKm, run.stepYears);
  const deltaLen = lengthChangeKm(run.lengthKm, run.lengthKm.length - 1);
  const snowShift = run.snowlineM - run.baselineSnowlineM;
  return (
    <>
      <div className="lesson-compare">
        <div>
          {t("glacier.result.yours")}
          <strong>{mine ? t(mine.short) : t("common.dash")}</strong>
          {markedYear !== null && (
            <span>{t("glacier.result.markedLag", { years: formatNumber(markedYear) })}</span>
          )}
        </div>
        <div>
          {t("glacier.result.model")}
          <strong>{t("glacier.prediction.lagsShort")}</strong>
          <span>
            {t("glacier.result.modelSummary", {
              snowShift: formatSigned(snowShift),
              lengthChange: formatSigned(deltaLen),
              lag: formatNumber(lag),
            })}
          </span>
        </div>
      </div>
      <p className="lesson-note">{t("glacier.result.robson")}</p>
    </>
  );
}

function Lesson({ api, glacier, onEnd }: { api: GlacierApi; glacier: GlacierView; onEnd: (reason: EndReason) => void }) {
  const [index, setIndex] = useState(0);
  const [choice, setChoice] = useState<PredictionId | null>(null);
  const [frame, setFrame] = useState(0);
  const [watched, setWatched] = useState(false);
  const [markedYear, setMarkedYear] = useState<number | null>(null);
  const [customBed, setCustomBed] = useState<number[] | null>(null);
  const customBedRef = useRef<number[] | null>(null);
  const customReqId = useRef(0);
  const [customRun, setCustomRun] = useState<GlacierRun | null>(null);
  const [customBusy, setCustomBusy] = useState(false);
  const [customError, setCustomError] = useState<string | null>(null);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));

  const activeRun = index === FREE_STEP ? (customRun ?? glacier.shown) : glacier.shown;
  const last = (activeRun?.iceFrames.length ?? 1) - 1;
  const move = useCallback((k: number) => setFrame((f) => (k < 0 ? Math.min(f + 1, last) : Math.min(k, last))), [last]);

  const solveCustom = useCallback((bed: number[], tempC: number) => {
    const reqId = ++customReqId.current;
    setCustomBusy(true);
    setCustomError(null);
    void api.runCustom(bed, tempC).then((got) => {
      if (reqId !== customReqId.current) return;
      setCustomRun(got);
      setCustomBusy(false);
    }).catch((err: unknown) => {
      if (reqId !== customReqId.current) return;
      setCustomBusy(false);
      setCustomError(err instanceof Error ? err.message : t("error.incomplete"));
    });
  }, [api]);

  useEffect(() => {
    if (index === FREE_STEP && customBedRef.current !== null) {
      solveCustom(customBedRef.current, glacier.tempOffsetC);
    }
  }, [index, glacier.tempOffsetC, solveCustom]);

  useEffect(() => {
    if (index === WATCH_STEP && frame >= last && last > 0 && glacier.tempOffsetC !== 0) {
      setWatched(true);
    }
  }, [index, frame, last, glacier.tempOffsetC]);

  const goTo = (i: number) => {
    if (i === WARM_STEP) setFrame(0);
    setIndex(i);
  };

  const steps: WizardStep[] = [
    {
      title: t("glacier.step1.title"),
      prompt: t("glacier.step1.prompt"),
    },
    {
      title: t("glacier.step2.title"),
      prompt: t("glacier.step2.prompt", { target: formatSigned(WARM_TARGET_C) }),
      canContinue: choice !== null,
      body: <ChoiceList options={PREDICTIONS} selected={choice} onSelect={setChoice} />,
    },
    {
      title: t("glacier.step3.title"),
      prompt: t("glacier.step3.prompt", { target: formatSigned(WARM_TARGET_C) }),
      canContinue: glacier.visited.has(WARM_TARGET_C),
      body: <TempSlider glacier={glacier} />,
    },
    {
      title: t("glacier.step4.title"),
      prompt: t("glacier.step4.prompt"),
      canContinue: watched,
      body: (
        <GlacierTime
          stepYears={glacier.shown?.stepYears ?? 25}
          frame={frame}
          setFrame={move}
          last={last}
        />
      ),
    },
    {
      title: t("glacier.step5.title"),
      prompt: t("glacier.step5.prompt"),
      body: (
        <>
          <Result glacier={glacier} choice={choice} markedYear={markedYear} />
          <TempSlider glacier={glacier} />
          <GlacierTime
            stepYears={glacier.shown?.stepYears ?? 25}
            frame={frame}
            setFrame={move}
            last={last}
          />
          <p className="lesson-note">{t("glacier.result.caveat")}</p>
        </>
      ),
    },
    {
      title: t("glacier.step6.title"),
      prompt: t("glacier.step6.prompt"),
      body: (
        <>
          <TempSlider glacier={glacier} />
          <GlacierTime
            stepYears={activeRun?.stepYears ?? 25}
            frame={frame}
            setFrame={move}
            last={last}
          />
          <button
            type="button"
            className="lesson-btn"
            data-variant="quiet"
            onClick={() => {
              customReqId.current += 1;
              customBedRef.current = null;
              setCustomBed(null);
              setCustomRun(null);
              setCustomBusy(false);
              setCustomError(null);
            }}
          >
            {t("glacier.free.reset")}
          </button>
        </>
      ),
    },
  ];

  return (
    <Wizard
      title={t("glacier.title")}
      steps={steps}
      index={index}
      onIndex={goTo}
      stage={
        <Stage
          glacier={glacier}
          frame={index === WATCH_STEP || index === RESULT_STEP || index === FREE_STEP ? frame : 0}
          showTimeChart={index === RESULT_STEP}
          markedYear={markedYear}
          onMarkYear={index === RESULT_STEP ? setMarkedYear : undefined}
          customRun={customRun}
          customBed={customBed}
          customBusy={customBusy}
          customError={customError}
          onDrawBed={index === FREE_STEP ? (bed) => {
            customBedRef.current = bed;
            setCustomBed(bed);
            setCustomRun(null);
            setCustomError(null);
          } : undefined}
          onDrawEnd={index === FREE_STEP ? (bed) => {
            customBedRef.current = bed;
            solveCustom(bed, glacier.tempOffsetC);
          } : undefined}
        />
      }
      finish={{ label: t("nav.done"), onClick: () => onEnd("done") }}
    />
  );
}

function Run({ api, skipIntro, onEnd }: { api: GlacierApi; skipIntro: boolean; onEnd: (reason: EndReason) => void }) {
  const glacier = useGlacierRun(api);
  const [started, setStarted] = useState(skipIntro);
  return started ? <Lesson api={api} glacier={glacier} onEnd={onEnd} /> : <Intro glacier={glacier} onStart={() => setStarted(true)} />;
}

export default function GlacierLesson({ api = glacierApi }: { api?: GlacierApi }) {
  return <Restartable>{(skipIntro, onEnd) => <Run api={api} skipIntro={skipIntro} onEnd={onEnd} />}</Restartable>;
}
