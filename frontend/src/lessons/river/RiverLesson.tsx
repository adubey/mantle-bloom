// Lesson: what does a river do when the height it drains to moves? (#1217, on the #1225 shell.)
// The student predicts, drops the outlet on the real mountain-range engine, and watches the cut
// travel upstream.

import { useEffect, useState } from "react";
import { LessonSlider } from "../Control";
import { Ended, type EndReason } from "../Ended";
import { formatSigned } from "../stepMath";
import { LESSON_IDLE_MS, useIdleTimeout } from "../useIdleTimeout";
import { Wizard, type WizardStep } from "../Wizard";
import { ProfileChart } from "./ProfileChart";
import {
  CHANGE_MAX_M, CHANGE_MIN_M, CHANGE_STEP_M, cutMask, cutReachKm, heightAxis, DROP_TARGET_M, predictionProfile, PREDICTIONS,
  type PredictionId,
} from "./riverModel";
import { riverApi, useRiverRun, type RiverApi, type RiverView } from "./useRiverRun";

const PLAY_MS = 500;

function OutletSlider({ river, min = CHANGE_MIN_M, max = 0 }: { river: RiverView; min?: number; max?: number }) {
  return (
    <LessonSlider
      label="Outlet height change" unit="m" value={river.changeM} min={min} max={max} step={CHANGE_STEP_M}
      onChange={river.setChange}
      tip="How far the place where the river meets the sea or lowland moves, compared with where it started. Negative is a fall. Each value is a real run of the model."
    />
  );
}

function Stage({ river, frame, predicted }: { river: RiverView; frame: number; predicted?: number[] }) {
  const { run, still } = river;
  if (!still) {
    return (
      <p className="lesson-note" role={river.error ? "alert" : "status"} data-tone={river.error ? "warn" : undefined}>
        {river.error ? `The model did not answer. ${river.error}` : "Building the river…"}{" "}
        {river.error && <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>Try again</button>}
      </p>
    );
  }
  const shown = run ?? still;
  const k = Math.min(frame, shown.frames.length - 1);
  const now = shown.frames[k];
  return (
    <>
      <div className="lesson-pair">
        <figure>
          <img className="lesson-map" data-shape="square" src={shown.imageUrls[k]}
            alt={`Map of a mountain range with one river in yellow flowing down to its outlet at the bottom, ${Math.round(now[0])} metres high.`} />
          <figcaption>Map, seen from above</figcaption>
        </figure>
        <figure>
          <ProfileChart distanceKm={shown.distanceKm} start={still.frames[0]} now={now} cut={cutMask(shown, still, k)} water={shown.lakeAlong[k]}
            {...heightAxis(still.frames[0])}
            prediction={predicted} />
          <figcaption>The yellow river from the side</figcaption>
        </figure>
      </div>
      <p className="lesson-legend">
        <span data-key="river">Yellow</span> the river we follow. <span data-key="cut">Pink</span> where it has been cut lower than it
        would have been. <span data-key="land">Orange</span> other land cut lower. <span data-key="water">Blue</span> other
        rivers and lakes. White dot: the outlet. Grey line: the river before.{predicted ? " Dashed purple: your prediction." : ""} The side view is drawn smoothed.
      </p>
      <div className="lesson-readout">
        <span>Outlet height above sea<br /><strong>{Math.round(now[0])} m</strong></span>
        <span>Time<br /><strong>{k * shown.stepYears / 1000} thousand years</strong></span>
        {run && river.changeM < 0 && k > 0 && (
          <span>Cut has reached<br /><strong>{Math.round(cutReachKm(run, still, k))} km up the river</strong></span>
        )}
        {shown.lakeDepthM[k] > 0 && <span>Water behind the outlet<br /><strong>{Math.round(shown.lakeDepthM[k])} m deep</strong></span>}
        {river.busy && <span role="status">Running the model…</span>}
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
  const step = river.run?.stepYears ?? 20_000;
  return (
    <div className="lesson-slider">
      <span className="lesson-slider-label">
        <label htmlFor="river-time">Time</label>
      </span>
      <output htmlFor="river-time">{(frame * step / 1000)} thousand years</output>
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
        <div>The model<strong>A wave</strong>{Math.round(cutReachKm(run, still, last))} km upstream after {(last * run.stepYears / 1000)} thousand years</div>
      </div>
      <p>
        The outlet fell {Math.abs(run.changeM)} m at once. Water can only cut a bed as fast as it flows over it, so each
        stretch has to wait for the one below it to lower. The change moves upstream like a wave, and the head of the
        river has hardly felt it yet.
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
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));
  const last = (river.run?.frames.length ?? 1) - 1;
  // The play timer asks for "the next frame" with -1, so it never needs the current value.
  const move = (k: number) => setFrame((f) => (k < 0 ? Math.min(f + 1, last) : Math.min(k, last)));
  useEffect(() => {
    if (index === 3 && frame >= last && last > 0 && river.changeM < 0) setWatched(true);
  }, [index, frame, last, river.changeM]);

  const goTo = (i: number) => {
    // The first step after the drop shows the moment of the change; the watching step starts at it.
    if (i === 2) setFrame(1);
    if (i === 3) setFrame(0);
    setIndex(i);
  };
  const dropped = river.run !== null && river.changeM < 0;
  const final = river.run && river.still ? predictionProfile(choice ?? "wave", river.still.frames[0], river.still.distanceKm, river.changeM) : undefined;

  const steps: WizardStep[] = [
    {
      title: "Meet the river",
      prompt: "This is a mountain range the model built, seen from above, with its side view next to it. Rivers run downhill. We will follow the yellow one down the map to its outlet, the white dot at the bottom edge, where it leaves the land.",
    },
    {
      title: "Make a prediction",
      prompt: "The river's outlet is 500 metres above the sea. Suppose it suddenly drops all the way to sea level, as if the river found a much lower valley. What will happen to the river upstream?",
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
      title: "Drop the outlet",
      prompt: `Move the slider to ${DROP_TARGET_M} m, down to sea level. The outlet drops straight away. Look at the rest of the river.`,
      canContinue: river.visited.has(DROP_TARGET_M),
      body: <OutletSlider river={river} />,
    },
    {
      title: "Watch the cut travel",
      prompt: "Press Play. Each tick is 20,000 years of model time, far slower than a human lifetime. Where is the river cutting down, and where is it still unchanged?",
      canContinue: watched,
      body: <TimeControl river={river} frame={frame} setFrame={move} last={last} />,
    },
    {
      title: "What you found",
      prompt: "Here is your prediction beside the model's river. Then try raising the outlet instead.",
      body: (
        <>
          <Result river={river} choice={choice} />
          <OutletSlider river={river} min={CHANGE_MIN_M} max={CHANGE_MAX_M} />
          <TimeControl river={river} frame={frame} setFrame={move} last={last} />
          <p className="lesson-note">
            The model is a mountain range with rivers and sediment, not a real one: its rates are not calibrated, it has no sea or
            delta, no meanders, and it cannot tell sand from gravel. A raised outlet floods a whole strip at once, so it is
            a lake, not a dam. {dropped ? `Outlet now ${formatSigned(river.changeM)} m.` : ""}
          </p>
        </>
      ),
    },
  ];

  const predicted = index === 4 && dropped ? final : undefined;
  return (
    <Wizard title="Rivers and base level" steps={steps} index={index} onIndex={goTo} stage={<Stage river={river} frame={index === 4 || index === 3 ? frame : index === 2 ? 1 : 0} predicted={predicted} />}
      finish={{ label: "Done", onClick: () => onEnd("done") }} />
  );
}

export default function RiverLesson({ api = riverApi }: { api?: RiverApi }) {
  const [ended, setEnded] = useState<EndReason | null>(null);
  if (ended) return <Ended reason={ended} onRestart={() => setEnded(null)} />;
  return <Lesson onEnd={setEnded} api={api} />;
}
