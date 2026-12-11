// Lesson: what does a river do when the height it drains to moves? (#1217, on the #1225 shell.)
// The student predicts, drops the outlet on the real mountain-range engine, and watches the cut
// travel upstream.

import { useEffect, useState } from "react";
import { LessonSlider } from "../Control";
import { Ended, type EndReason } from "../Ended";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { Legend } from "./Legend";
import { ProfileChart } from "./ProfileChart";
import {
  CHANGE_MAX_M, CHANGE_MIN_M, CHANGE_STEP_M, cutMask, cutReachKm, formatYears, heightAxis, DROP_TARGET_M, predictionProfile, PREDICTIONS,
  type PredictionId,
} from "./riverModel";
import { riverApi, useRiverRun, type RiverApi, type RiverView } from "./useRiverRun";

const PLAY_MS = 500;

// The steps, by position.
const SINK = 3;
const WATCH = 4;
const FOUND = 5;

// Free, open textbooks on rivers and base level (see #1188).
const READINGS = [
  { label: "Earle, Physical Geology, 13.2 Drainage basins (base level and a dam)", href: "https://opentextbc.ca/physicalgeology2ed/chapter/13-2-drainage-basins/" },
  { label: "Earle, Physical Geology, 13.3 Stream erosion and deposition", href: "https://opentextbc.ca/physicalgeology2ed/chapter/13-3-stream-erosion-and-deposition/" },
  { label: "Ritter, The Physical Environment, ch. 18 Fluvial systems", href: "https://geo.libretexts.org/Bookshelves/Geography_%28Physical%29/The_Physical_Environment_%28Ritter%29/18%3A_Fluvial_Systems" },
];

function OutletSlider({ river, min = CHANGE_MIN_M, max = 0 }: { river: RiverView; min?: number; max?: number }) {
  return (
    <LessonSlider
      label={max > 0 ? "Sink or raise the land at the outlet" : "Land sinks at the outlet"} unit="m" value={river.changeM} min={min} max={max} step={CHANGE_STEP_M}
      onChange={river.setChange}
      tip="How far the ground sinks at the middle of a round bowl around the river's outlet. The slope is gentle and the bowl is 250 km wide, so part of it is off the map. Where it falls below sea level, the sea comes in. Each value is a real run of the model."
    />
  );
}

function Stage({ river, frame, predicted, showCut }: { river: RiverView; frame: number; predicted?: number[]; showCut: boolean }) {
  const { shown, still } = river;
  if (!still || !shown) {
    return (
      <p className="lesson-note" role={river.error ? "alert" : "status"} data-tone={river.error ? "warn" : undefined}>
        {river.error ? `The model did not answer. ${river.error}` : "Building the river…"}{" "}
        {river.error && <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>Try again</button>}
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
              alt={`Map of a mountain range with one river in yellow flowing down to its outlet at the bottom, ${Math.round(now[0])} metres high.`} />
            {showCut && <img className="lesson-map-overlay" src={shown.cutOverlayUrls[k]} alt="" />}
          </div>
          <figcaption>Map, seen from above</figcaption>
        </figure>
        <figure>
          <ProfileChart distanceKm={shown.distanceKm} start={still.frames[0]} now={now} cut={cutMask(shown, still, k)} water={shown.lakeAlong[k]}
            {...heightAxis(still.frames[0])}
            prediction={predicted} />
          <figcaption>The yellow river from the side (drawn smoothed, and never uphill)</figcaption>
        </figure>
      </div>
      <div className="lesson-readout">
        <span>Outlet height above sea<br /><strong>{Math.round(now[0])} m</strong></span>
        <span>Time<br /><strong>{formatYears(k * shown.stepYears)}</strong></span>
        {shown.changeM < 0 && k > 0 && cutReachKm(shown, still, k) > 0 && (
          <span>River cut as far as<br /><strong>{Math.round(cutReachKm(shown, still, k))} km from the outlet</strong></span>
        )}
        {shown.lakeDepthM[k] > 0 && <span>Standing water on the river<br /><strong>{Math.round(shown.lakeDepthM[k])} m deep</strong></span>}
        {river.busy && <span role="status">Running the model for {formatSigned(river.changeM)} m…</span>}
      </div>
      {river.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          The model did not answer. {river.error}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>Try again</button>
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
        <label htmlFor="river-time">Time</label>
      </span>
      <output htmlFor="river-time">{formatYears(frame * step)}</output>
      <input id="river-time" type="range" min={0} max={last} step={1} value={frame}
        onChange={(event) => { setPlaying(false); setFrame(Number(event.target.value)); }} />
      <button type="button" className="lesson-btn" onClick={() => { if (frame >= last) setFrame(0); setPlaying(!playing); }}>
        {playing ? "Pause" : "Play"}
      </button>
    </div>
  );
}

function Result({ river, choice }: { river: RiverView; choice: PredictionId | null }) {
  const { run, still } = river;
  const dropped = run && still && run.changeM < 0;
  if (!run || !still || !dropped) return <p className="lesson-note">Drop the outlet to see the comparison.</p>;
  const last = run.frames.length - 1;
  const mine = PREDICTIONS.find((p) => p.id === choice);
  return (
    <>
      <div className="lesson-compare">
        <div>Your prediction<strong>{mine ? mine.id === "wave" ? "A wave" : mine.id === "all" ? "All at once" : "Near the outlet" : "—"}</strong></div>
        <div>The model<strong>A wave</strong>cut {Math.round(cutReachKm(run, still, last))} km from the outlet after {formatYears(last * run.stepYears)}</div>
      </div>
      <p>
        The land around the outlet sank into a bowl, up to {Math.abs(run.changeM)} m in the middle, and the sea came in. The
        river then ran steeper toward the sea. Water can only cut a bed as fast as it flows over it, so each stretch has to
        wait for the one below it to lower: the cut moves upstream like a wave, past the edge of the bowl, and the head of
        the river has hardly felt it yet.
      </p>
    </>
  );
}

function Lesson({ onEnd, api }: { onEnd: (reason: EndReason) => void; api: RiverApi }) {
  const river = useRiverRun(api);
  const [index, setIndex] = useState(0);
  const [choice, setChoice] = useState<PredictionId | null>(null);
  const [frame, setFrame] = useState(0);
  const [watched, setWatched] = useState(false);
  // Other land cut lower is drawn orange over the map. It hides the land below, so it starts off.
  const [showCut, setShowCut] = useState(false);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));
  const last = (river.shown?.frames.length ?? 1) - 1;
  // The play timer asks for "the next frame" with -1, so it never needs the current value.
  const move = (k: number) => setFrame((f) => (k < 0 ? Math.min(f + 1, last) : Math.min(k, last)));
  useEffect(() => {
    if (index === WATCH && frame >= last && last > 0 && river.changeM < 0) setWatched(true);
  }, [index, frame, last, river.changeM]);

  const goTo = (i: number) => {
    // The sinking step shows the moment after the change, and the watching step starts from the same
    // picture, so the view stays where the student left it; Play runs on from there.
    if (i === SINK || i === WATCH) setFrame(1);
    setIndex(i);
  };
  const dropped = river.run !== null && river.changeM < 0;
  const final = river.run && river.still ? predictionProfile(choice ?? "wave", river.still.frames[0], river.still.distanceKm, river.changeM) : undefined;

  const ready = river.still !== null && river.visited.has(0) && river.warmed >= 2;
  const steps: WizardStep[] = [
    {
      title: "Before we start",
      prompt: "A river can only cut its bed as fast as water flows over it, and it cannot cut below the level it flows into, its base level, usually the sea. If that level drops, the river gets steeper near its mouth and starts to cut, and the change travels upstream. The model is warming up so the sliders will answer quickly.",
      canContinue: ready,
      body: (
        <>
          <p className="lesson-note" role="status">
            {river.error ? "The model did not answer." : ready && river.warmed >= river.warmTotal ? "The model is ready."
              : `Warming up the model: ${river.warmed} of ${river.warmTotal} runs ready…`}
          </p>
          <progress className="lesson-progress" max={river.warmTotal} value={river.warmed} aria-label="Model warm-up" />
          <div className="lesson-note">
            Free, open textbooks to read more:
            <ul className="lesson-readings">
              {READINGS.map((r) => <li key={r.href}><a href={r.href} target="_blank" rel="noopener noreferrer">{r.label}</a></li>)}
            </ul>
          </div>
        </>
      ),
    },
    {
      title: "Meet the river",
      prompt: "This is a mountain range the model built, seen from above, with its side view next to it. Rivers run downhill. We will follow the yellow one down the map to its outlet, the white dot at the bottom edge, where it leaves the land.",
    },
    {
      title: "Make a prediction",
      prompt: "The river leaves the land 400 metres above the sea, across a flat plain. Suppose the ground around its mouth sinks into a wide, gentle bowl, up to 500 metres in the middle, and the sea floods the centre. What will happen to the river upstream?",
      canContinue: choice !== null,
      body: (
        <div className="lesson-choices">
          {PREDICTIONS.map((p) => (
            <button key={p.id} type="button" className="lesson-choice" aria-pressed={choice === p.id} onClick={() => setChoice(p.id)}>
              {p.label}
            </button>
          ))}
        </div>
      ),
    },
    {
      title: "Sink the land",
      prompt: `Move the slider to ${DROP_TARGET_M} m. The land sinks into a bowl around the outlet, and the sea comes into the middle. Look at the rings on the map and at the rest of the river.`,
      canContinue: river.visited.has(DROP_TARGET_M),
      body: <OutletSlider river={river} />,
    },
    {
      title: "Watch the cut travel",
      prompt: `Press Play. Each tick is ${(river.shown?.stepYears ?? 50_000).toLocaleString("en-US")} years of model time and the whole run is a million years, far slower than a human lifetime. Where is the river cutting down, and where is it still unchanged?`,
      canContinue: watched,
      body: <TimeControl river={river} frame={frame} setFrame={move} last={last} />,
    },
    {
      title: "What you found",
      prompt: "Here is your prediction beside the model's river. Then try raising the land at the outlet instead.",
      body: (
        <>
          <Result river={river} choice={choice} />
          <OutletSlider river={river} min={CHANGE_MIN_M} max={CHANGE_MAX_M} />
          <TimeControl river={river} frame={frame} setFrame={move} last={last} />
          <p className="lesson-note">
            The model is a mountain range with rivers and sediment, not a real one: its rates are not calibrated, it has no waves, tides or
            delta, no meanders, and it cannot tell sand from gravel. The bowl appears at once, as if by magic; the real ground
            would sink or the sea would fall over thousands of years. A raised dome is not a dam, either. {dropped ? `Land at the outlet ${formatSigned(river.changeM)} m.` : ""}
          </p>
        </>
      ),
    },
  ];

  const predicted = index === FOUND && dropped ? final : undefined;
  return (
    <Wizard title="Rivers and base level" steps={steps} index={index} onIndex={goTo} stage={<Stage river={river} frame={index === WATCH || index === FOUND ? frame : index === SINK ? 1 : 0} predicted={predicted} showCut={showCut} />}
      aside={<Legend showCut={showCut} onShowCut={setShowCut} showPrediction={predicted !== undefined} />}
      finish={{ label: "Done", onClick: () => onEnd("done") }} />
  );
}

export default function RiverLesson({ api = riverApi }: { api?: RiverApi }) {
  const [ended, setEnded] = useState<EndReason | null>(null);
  if (ended) return <Ended reason={ended} onRestart={() => setEnded(null)} />;
  return <Lesson onEnd={setEnded} api={api} />;
}
