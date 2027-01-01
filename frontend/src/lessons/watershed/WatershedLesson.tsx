// Standalone watershed wizard lesson (#1223): "Where does water go in a watershed?"
// Steps: 1 pick outlet, 2 trace upstream, 3 sort & read budget, 4 predict & double rainfall,
// 5 compare with model & limits, 6 free exploration on any drawn river.

import { useCallback, useEffect, useState } from "react";
import { Choices } from "../Choices";
import { LessonSlider } from "../Control";
import { Ended } from "../Ended";
import { t, type MessageKey } from "../i18n";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { BudgetTable } from "./BudgetTable";
import { Explore } from "./Explore";
import { Intro } from "./Intro";
import { LandMap, type MapMode } from "./LandMap";
import { type WatershedApi, useWatershed } from "./useWatershed";
import {
  BASE_RAIN,
  BUDGET_TERMS,
  type BudgetBucket,
  type BudgetTermId,
  DOUBLE_RAIN,
  type DropTrace,
  type FlowGuessId,
  type GlacierGuessId,
  type GuidedOutletEntry,
  type GuidedOutletId,
  type RainStop,
  TERM_ANSWER,
  coordToRowCol,
  findDemoDrop,
  traceDrop,
} from "./watershedModel";
import { WatershedResult } from "./WatershedResult";

const OUTLET_NAME: Record<GuidedOutletId, MessageKey> = {
  icy: "watershed.outlet.icy",
  lakes: "watershed.outlet.lakes",
  dry: "watershed.outlet.dry",
};

const TERM_LABEL: Record<BudgetTermId, MessageKey> = {
  rain: "watershed.term.rain",
  snow: "watershed.term.snow",
  evap: "watershed.term.evap",
  river: "watershed.term.river",
  lakes: "watershed.term.lakes",
  glaciers: "watershed.term.glaciers",
};

const BUCKET_LABEL: Record<BudgetBucket, MessageKey> = {
  in: "watershed.bucket.in",
  out: "watershed.bucket.out",
  stay: "watershed.bucket.stay",
};

const BUCKETS: readonly BudgetBucket[] = ["in", "out", "stay"];

const STAGE_NOTE: Record<BudgetTermId, MessageKey> = {
  rain: "watershed.stage.rain",
  river: "watershed.stage.river",
  lakes: "watershed.stage.lakes",
  evap: "watershed.stage.evap",
  snow: "watershed.stage.snow",
  glaciers: "watershed.stage.glaciers",
};

function ProgressiveBuilder({
  revealed,
  wrongHint,
  onPickBucket,
  budget,
  rainPct,
  riverScale,
}: {
  revealed: number;
  wrongHint: BudgetBucket | null;
  onPickBucket: (bucket: BudgetBucket) => void;
  budget: NonNullable<GuidedOutletEntry["basin"]["budgets"]>[string] | null;
  rainPct: RainStop;
  riverScale: number;
}) {
  const currentTerm = revealed < BUDGET_TERMS.length ? BUDGET_TERMS[revealed] : null;
  const lastTerm = revealed > 0 ? BUDGET_TERMS[revealed - 1] : null;
  return (
    <div className="watershed-builder">
      {budget && (
        <BudgetTable
          budget={budget}
          rainPct={rainPct}
          areaKm2={budget.areaKm2}
          revealed={revealed}
          riverScale={riverScale}
        />
      )}
      {lastTerm && (
        <p className="lesson-note watershed-stage-note" role="status" aria-live="polite">
          {t(STAGE_NOTE[lastTerm])}
        </p>
      )}
      {currentTerm && (
        <div className="watershed-sort-row">
          <span className="watershed-sort-name">{t(TERM_LABEL[currentTerm])}</span>
          <div className="watershed-sort-buttons">
            {BUCKETS.map((bucket) => (
              <button
                key={bucket}
                type="button"
                className="lesson-choice"
                onClick={() => onPickBucket(bucket)}
              >
                {t(BUCKET_LABEL[bucket])}
              </button>
            ))}
          </div>
          {wrongHint && (
            <span className="watershed-sort-feedback" role="status">
              {t("watershed.sort.check", { bucket: t(BUCKET_LABEL[TERM_ANSWER[currentTerm]]) })}
            </span>
          )}
        </div>
      )}
      {!currentTerm && (
        <p className="watershed-sort-feedback" data-ok="true" role="status">
          {t("watershed.stage.complete")}
        </p>
      )}
    </div>
  );
}

function buildSteps(ctx: {
  selectedId: GuidedOutletId;
  guidedOutlets: GuidedOutletEntry[];
  onPickGuided: (id: GuidedOutletId) => void;
  resetNotice: boolean;
  drops: DropTrace[];
  onDemoDrop: () => void;
  hasInDrop: boolean;
  hasOutDrop: boolean;
  dropCount: number;
  lastDropInside: boolean | null;
  revealed: number;
  wrongHint: BudgetBucket | null;
  onPickBucket: (bucket: BudgetBucket) => void;
  riverScale: number;
  allSorted: boolean;
  flowGuess: FlowGuessId | null;
  onFlowGuess: (g: FlowGuessId) => void;
  glacierGuess: GlacierGuessId | null;
  onGlacierGuess: (g: GlacierGuessId) => void;
  guessesLocked: boolean;
  rainPct: RainStop;
  onRainChange: (pct: RainStop) => void;
  baseBudget: NonNullable<GuidedOutletEntry["basin"]["budgets"]>[string] | null;
  dblBudget: NonNullable<GuidedOutletEntry["basin"]["budgets"]>[string] | null;
  exploreRain: RainStop;
  onExploreRain: (pct: RainStop) => void;
  exploreBusy: boolean;
  exploreNullReason: "no_river" | "ice" | null;
  exploreError: string | null;
  exploreBasin: GuidedOutletEntry["basin"] | null;
  onRetryExplore: () => void;
}): WizardStep[] {
  const step1: WizardStep = {
    title: t("watershed.step1.title"),
    prompt: t("watershed.step1.prompt"),
    body: (
      <fieldset className="watershed-radios">
        <legend className="visually-hidden">{t("watershed.step1.legend")}</legend>
        {ctx.guidedOutlets.map((entry) => (
          <label key={entry.id} className="watershed-radio">
            <input
              type="radio"
              name="watershed-outlet"
              checked={ctx.selectedId === entry.id}
              onChange={() => ctx.onPickGuided(entry.id)}
            />
            <span>{t(OUTLET_NAME[entry.id])}</span>
          </label>
        ))}
        {ctx.resetNotice && <p className="lesson-note" role="status">{t("watershed.step1.resetNotice")}</p>}
      </fieldset>
    ),
  };

  const step2: WizardStep = {
    title: t("watershed.step2.title"),
    prompt: t("watershed.step2.prompt"),
    canContinue: ctx.hasInDrop && ctx.hasOutDrop,
    body: (
      <div className="watershed-step2">
        <p className="lesson-note" role="status" aria-live="polite">
          {t("watershed.step2.status", {
            inside: ctx.hasInDrop ? t("watershed.step2.done") : t("watershed.step2.need"),
            outside: ctx.hasOutDrop ? t("watershed.step2.done") : t("watershed.step2.need"),
          })}
          {ctx.lastDropInside !== null && (
            <>
              {" "}
              {t(ctx.lastDropInside ? "watershed.step2.lastIn" : "watershed.step2.lastOut", {
                count: ctx.dropCount,
              })}
            </>
          )}
        </p>
        <button type="button" className="lesson-btn" data-variant="quiet" onClick={ctx.onDemoDrop}>
          {t("watershed.step2.demoButton")}
        </button>
      </div>
    ),
  };

  const step3: WizardStep = {
    title: t("watershed.step3.title"),
    prompt: t("watershed.step3.prompt"),
    canContinue: ctx.allSorted,
    body: (
      <ProgressiveBuilder
        revealed={ctx.revealed}
        wrongHint={ctx.wrongHint}
        onPickBucket={ctx.onPickBucket}
        budget={ctx.baseBudget}
        rainPct={BASE_RAIN}
        riverScale={ctx.riverScale}
      />
    ),
  };

  const step4: WizardStep = {
    title: t("watershed.step4.title"),
    prompt: t("watershed.step4.prompt"),
    canContinue: ctx.flowGuess !== null && ctx.glacierGuess !== null && ctx.rainPct === DOUBLE_RAIN,
    body: (
      <div className="watershed-step4">
        <p className="watershed-sublabel">{t("watershed.step4.flowQuestion")}</p>
        <Choices
          options={[
            { id: "all_double", label: "watershed.guess.allDouble" },
            { id: "flows_double_lakes_same", label: "watershed.guess.flowsDoubleLakesSame" },
            { id: "lakes_absorb", label: "watershed.guess.lakesAbsorb" },
          ]}
          value={ctx.flowGuess}
          onChange={ctx.onFlowGuess}
          disabled={ctx.guessesLocked}
        />
        <p className="watershed-sublabel">{t("watershed.step4.glacierQuestion")}</p>
        <Choices
          options={[
            { id: "more", label: "watershed.glacierGuess.more" },
            { id: "same", label: "watershed.glacierGuess.same" },
            { id: "less", label: "watershed.glacierGuess.less" },
          ]}
          value={ctx.glacierGuess}
          onChange={ctx.onGlacierGuess}
          disabled={ctx.guessesLocked}
        />
        {ctx.guessesLocked && <p className="lesson-note">{t("watershed.step4.locked")}</p>}
        {(ctx.flowGuess === null || ctx.glacierGuess === null) && (
          <p className="lesson-note">{t("watershed.step4.needGuesses")}</p>
        )}
        <LessonSlider
          label={t("watershed.rain.label")}
          tip={t("watershed.rain.tip")}
          value={ctx.rainPct}
          min={50}
          max={200}
          step={50}
          unit="%"
          signed={false}
          disabled={ctx.flowGuess === null || ctx.glacierGuess === null}
          onChange={(v) => ctx.onRainChange(v as RainStop)}
        />
      </div>
    ),
  };

  const step5: WizardStep = {
    title: t("watershed.step5.title"),
    prompt: t("watershed.step5.prompt"),
    body: ctx.baseBudget && ctx.dblBudget && ctx.flowGuess && ctx.glacierGuess ? (
      <WatershedResult
        base={ctx.baseBudget}
        dbl={ctx.dblBudget}
        flowGuess={ctx.flowGuess}
        glacierGuess={ctx.glacierGuess}
      />
    ) : null,
  };

  const step6: WizardStep = {
    title: t("watershed.step6.title"),
    prompt: t("watershed.step6.prompt"),
    body: (
      <Explore
        rainPct={ctx.exploreRain}
        onRainChange={ctx.onExploreRain}
        busy={ctx.exploreBusy}
        nullReason={ctx.exploreNullReason}
        error={ctx.exploreError}
        onRetry={ctx.onRetryExplore}
        selectedBasin={ctx.exploreBasin}
      />
    ),
  };

  return [step1, step2, step3, step4, step5, step6];
}

function mapModeForStep(stepIndex: number): MapMode {
  if (stepIndex === 0) return "pick";
  if (stepIndex === 1) return "drop";
  return stepIndex === 5 ? "explore" : "view";
}

function LoadingScreen({ error, onRetry }: { error: string | null; onRetry: () => void }) {
  if (!error) return <main className="lesson-index"><p role="status">{t("watershed.loading")}</p></main>;
  return (
    <main className="lesson-index">
      <p className="lesson-note" data-tone="warn" role="alert">
        {t("common.modelNoAnswer")}{" "}
        <button type="button" className="lesson-btn" data-variant="quiet" onClick={onRetry}>
          {t("common.tryAgain")}
        </button>
      </p>
    </main>
  );
}

function activeState(
  land: {
    guidedOutlets: GuidedOutletEntry[];
    maps: Record<string, string>;
    stageMaps: { dry: string; rain: string; lakes: string; snow: string };
  },
  selectedId: GuidedOutletId,
  stepIndex: number,
  exploreBasin: GuidedOutletEntry["basin"] | null,
  exploreRain: RainStop,
  rainPct: RainStop,
  revealed: number,
) {
  const guidedEntry = land.guidedOutlets.find((g) => g.id === selectedId) ?? land.guidedOutlets[0];
  const inExplore = stepIndex === 5;
  const activeBasin = inExplore && exploreBasin ? exploreBasin : guidedEntry.basin;
  const shownRain = inExplore ? exploreRain : rainPct;
  const fullMap = land.maps[String(shownRain)] ?? land.maps[String(BASE_RAIN)];
  let mapUrl = fullMap;
  if (stepIndex === 2) {
    if (revealed === 0) mapUrl = land.stageMaps.dry;
    else if (revealed <= 2) mapUrl = land.stageMaps.rain;
    else if (revealed <= 4) mapUrl = land.stageMaps.lakes;
    else if (revealed === 5) mapUrl = land.stageMaps.snow;
    else mapUrl = land.maps[String(BASE_RAIN)] ?? fullMap;
  }
  return {
    guidedEntry,
    inExplore,
    activeBasin,
    shownRain,
    activeOutlet: activeBasin.outlet,
    baseBudget: guidedEntry.basin.budgets?.[String(BASE_RAIN)] ?? null,
    dblBudget: guidedEntry.basin.budgets?.[String(DOUBLE_RAIN)] ?? null,
    shownBudget: activeBasin.budgets?.[String(shownRain)] ?? null,
    mapUrl,
  };
}

function WatershedRun({ api, onEnd }: { api?: WatershedApi; onEnd: (reason: "done" | "idle") => void }) {
  const view = useWatershed(api);
  const [started, setStarted] = useState(false);
  const [stepIndex, setStepIndex] = useState(0);
  const [selectedId, setSelectedId] = useState<GuidedOutletId>("icy");
  const [resetNotice, setResetNotice] = useState(false);
  const [drops, setDrops] = useState<DropTrace[]>([]);
  const [hasInDrop, setHasInDrop] = useState(false);
  const [hasOutDrop, setHasOutDrop] = useState(false);
  const [dropCount, setDropCount] = useState(0);
  const [lastDropInside, setLastDropInside] = useState<boolean | null>(null);
  const [demoNextInside, setDemoNextInside] = useState(true);
  const [revealed, setRevealed] = useState(0);
  const [wrongHint, setWrongHint] = useState<BudgetBucket | null>(null);
  const [riverScale, setRiverScale] = useState(1);
  const [flowGuess, setFlowGuess] = useState<FlowGuessId | null>(null);
  const [glacierGuess, setGlacierGuess] = useState<GlacierGuessId | null>(null);
  const [guessesLocked, setGuessesLocked] = useState(false);
  const [rainPct, setRainPct] = useState<RainStop>(BASE_RAIN);
  const [exploreRain, setExploreRain] = useState<RainStop>(BASE_RAIN);

  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"), started);

  // When River outflow (step 2 of the builder) is added, animate flood outflow easing to steady state.
  useEffect(() => {
    if (revealed !== 2 || typeof window === "undefined" || !window.requestAnimationFrame) {
      setRiverScale(1);
      return;
    }
    const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
    if (reduced) {
      setRiverScale(1);
      return;
    }
    const durationMs = 1800;
    const start = performance.now();
    let raf = 0;
    setRiverScale(1.35);
    const tick = (now: number) => {
      const p = Math.min((now - start) / durationMs, 1);
      setRiverScale(1 + 0.35 * (1 - p));
      if (p < 1) raf = window.requestAnimationFrame(tick);
    };
    raf = window.requestAnimationFrame(tick);
    return () => window.cancelAnimationFrame(raf);
  }, [revealed]);

  const handlePickBucket = useCallback((bucket: BudgetBucket) => {
    const term = BUDGET_TERMS[revealed];
    if (!term) return;
    if (bucket === TERM_ANSWER[term]) {
      setWrongHint(null);
      setRevealed((n) => n + 1);
    } else {
      setWrongHint(bucket);
    }
  }, [revealed]);

  const pickGuided = useCallback((id: GuidedOutletId) => {
    if (id === selectedId) return;
    const hadProgress = dropCount > 0 || flowGuess !== null || glacierGuess !== null || rainPct !== BASE_RAIN;
    setSelectedId(id);
    setDrops([]);
    setHasInDrop(false);
    setHasOutDrop(false);
    setDropCount(0);
    setLastDropInside(null);
    setDemoNextInside(true);
    setFlowGuess(null);
    setGlacierGuess(null);
    setGuessesLocked(false);
    setRainPct(BASE_RAIN);
    setResetNotice(hadProgress);
  }, [selectedId, dropCount, flowGuess, glacierGuess, rainPct]);

  const changeStep = useCallback((next: number) => {
    setStepIndex(next);
    if (next !== 0) setResetNotice(false);
  }, []);

  const recordDrop = useCallback((trace: DropTrace) => {
    setDrops((prev) => [...prev.slice(-7), trace]);
    if (trace.reachesOutlet) setHasInDrop(true);
    else setHasOutDrop(true);
    setDropCount((n) => n + 1);
    setLastDropInside(trace.reachesOutlet);
  }, []);

  const handleRainChange = useCallback((pct: RainStop) => {
    if (flowGuess === null || glacierGuess === null) return;
    setRainPct(pct);
    if (pct !== BASE_RAIN) setGuessesLocked(true);
  }, [flowGuess, glacierGuess]);

  if (!started) {
    return <Intro view={view} onStart={() => setStarted(true)} />;
  }

  const land = view.land;
  if (!land) {
    return <LoadingScreen error={view.error} onRetry={view.retry} />;
  }

  const {
    inExplore, activeBasin, shownRain, activeOutlet, baseBudget, dblBudget, shownBudget, mapUrl,
  } = activeState(land, selectedId, stepIndex, view.exploreBasin, exploreRain, rainPct, revealed);
  const allSorted = revealed >= BUDGET_TERMS.length;
  const mode = mapModeForStep(stepIndex);
  const showOverlay = inExplore || stepIndex >= 2 || (hasInDrop && hasOutDrop);

  const handlePointAction = (eastKm: number, northKm: number) => {
    if (inExplore) {
      view.lookupExplore(eastKm, northKm);
      return;
    }
    if (stepIndex !== 1 || !activeOutlet) return;
    const [r, c] = coordToRowCol(eastKm, northKm, land.n, land.dxKm);
    recordDrop(traceDrop(land.flowDir, land.n, r, c, activeOutlet.row, activeOutlet.col));
  };

  const handleDemoDrop = () => {
    if (!activeOutlet) return;
    recordDrop(findDemoDrop(land.flowDir, land.n, activeOutlet.row, activeOutlet.col, demoNextInside));
    setDemoNextInside(!demoNextInside);
  };

  const steps = buildSteps({
    selectedId,
    guidedOutlets: land.guidedOutlets,
    onPickGuided: pickGuided,
    resetNotice,
    drops,
    onDemoDrop: handleDemoDrop,
    hasInDrop,
    hasOutDrop,
    dropCount,
    lastDropInside,
    revealed,
    wrongHint,
    onPickBucket: handlePickBucket,
    riverScale,
    allSorted,
    flowGuess,
    onFlowGuess: setFlowGuess,
    glacierGuess,
    onGlacierGuess: setGlacierGuess,
    guessesLocked,
    rainPct,
    onRainChange: handleRainChange,
    baseBudget,
    dblBudget,
    exploreRain,
    onExploreRain: setExploreRain,
    exploreBusy: view.exploreBusy,
    exploreNullReason: view.exploreNullReason,
    exploreError: view.exploreError,
    exploreBasin: view.exploreBasin,
    onRetryExplore: view.retryExplore,
  });

  const stage = (
    <LandMap
      mapUrl={mapUrl}
      n={land.n}
      rainPct={shownRain}
      mode={mode}
      guidedOutlets={land.guidedOutlets}
      selectedGuidedId={selectedId}
      activeOutlet={activeOutlet}
      overlayUrl={activeBasin.overlayUrl}
      showOverlay={showOverlay}
      drops={stepIndex === 1 ? drops : []}
      floodPulse={stepIndex === 2 && riverScale > 1.02}
      onPickGuided={pickGuided}
      onPointAction={handlePointAction}
    />
  );

  const aside = (stepIndex >= 3 && allSorted && shownBudget) ? (
    <BudgetTable budget={shownBudget} rainPct={shownRain} areaKm2={shownBudget.areaKm2} />
  ) : undefined;

  return (
    <Wizard
      title={t("lesson.watershed.title")}
      steps={steps}
      index={stepIndex}
      onIndex={changeStep}
      stage={stage}
      aside={aside}
      wideSide={Boolean(aside)}
      finish={{ label: t("nav.done"), onClick: () => onEnd("done") }}
    />
  );
}

export default function WatershedLesson({ api }: { api?: WatershedApi }) {
  const [ended, setEnded] = useState<"done" | "idle" | null>(null);
  const [session, setSession] = useState(0);
  if (ended) {
    return (
      <Ended
        reason={ended}
        onRestart={() => {
          setEnded(null);
          setSession((s) => s + 1);
        }}
      />
    );
  }
  return <WatershedRun key={session} api={api} onEnd={setEnded} />;
}
