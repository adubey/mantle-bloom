// Lesson: how does sea level move the shoreline? (#1224, prototype under #1225.) The student
// guesses, then moves the real engine's sea level and compares.

import { useState } from "react";
import { LessonSlider } from "../Control";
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
          alt={`Map of Earth's land and sea with the sea ${formatSigned(sea.shown.levelM)} metres from today's level`} />
      ) : (
        <p className="lesson-note" role="status">{sea.error ? "Earth did not load." : "Loading Earth…"}</p>
      )}
      <div className="lesson-readout">
        <span>Map drawn at<br /><strong>{drawn === undefined ? "…" : `${formatSigned(drawn)} m`}</strong></span>
        <span>Land area<br /><strong>{land === undefined ? "…" : `${millionKm2(land)} million km²`}</strong></span>
        {stale && !sea.error && <span role="status">Updating…</span>}
      </div>
      {sea.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          The model did not answer. {sea.error}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={sea.retry}>Try again</button>
        </p>
      )}
    </>
  );
}

function SeaSlider({ sea }: { sea: SeaLevelView }) {
  return (
    <LessonSlider
      label="Sea level" icon="wave" unit="m" value={sea.levelM}
      min={SEA_MIN_M} max={SEA_MAX_M} step={SEA_STEP_M} onChange={sea.setLevel}
      tip="How high the ocean's surface sits compared with today. Zero is today. The map redraws from the real model each time you move it."
    />
  );
}

function Result({ sea, guess }: { sea: SeaLevelView; guess: Guess | null }) {
  const base = sea.landByLevel[0];
  const risen = sea.landByLevel[RISE_TARGET_M];
  const fallen = sea.landByLevel[FALL_TARGET_M];
  if (base === undefined || risen === undefined || fallen === undefined) {
    return <p className="lesson-note">Visit +{RISE_TARGET_M} m and {FALL_TARGET_M} m to see the comparison.</p>;
  }
  return (
    <>
      <div className="lesson-compare">
        <div>Your guess<strong>{guess ? `${guess.percent}%` : "—"}</strong>of today's land under water at +{RISE_TARGET_M} m</div>
        <div>The model<strong>{landLossPercent(base, risen).toFixed(0)}%</strong>of today's land under water</div>
      </div>
      <p>At {FALL_TARGET_M} m, roughly an ice-age low, the model has {landGainPercent(base, fallen).toFixed(0)}% more land than today.</p>
      <p className="lesson-note">
        The slider sets sea level directly. In the real world it moves when ice melts or grows, over thousands of years.
        This model leaves out waves, tides and coastal erosion, and the land does not rise or sink as the water changes.
        It is a good picture of where the shoreline would be, not a forecast.
      </p>
    </>
  );
}

function Lesson({ sea, onEnd }: { sea: SeaLevelView; onEnd: (reason: EndReason) => void }) {
  const [index, setIndex] = useState(0);
  const [guess, setGuess] = useState<Guess | null>(null);
  useIdleTimeout(LESSON_IDLE_MS, () => onEnd("idle"));

  const steps: WizardStep[] = [
    {
      title: "Earth today",
      prompt: "This is Earth with its real land heights. The coastline is where the land meets the sea. What happens to it if the sea moves?",
    },
    {
      title: "Make a guess",
      prompt: `If the sea rose ${RISE_TARGET_M} metres, about as high as a 30-storey building, how much of today's land would go under water?`,
      canContinue: guess !== null,
      body: (
        <div className="lesson-choices">
          {GUESSES.map((g) => (
            <button key={g.label} type="button" className="lesson-choice" aria-pressed={guess === g} onClick={() => setGuess(g)}>
              {g.label}
            </button>
          ))}
        </div>
      ),
    },
    {
      title: "Raise the sea",
      prompt: `Move the slider to +${RISE_TARGET_M} m. Watch the low, flat coasts first.`,
      canContinue: sea.landByLevel[RISE_TARGET_M] !== undefined,
      body: <SeaSlider sea={sea} />,
    },
    {
      title: "Lower the sea",
      prompt: `Now go the other way, to ${FALL_TARGET_M} m. During the last ice age the sea was about this low. What appears?`,
      canContinue: sea.landByLevel[FALL_TARGET_M] !== undefined,
      body: <SeaSlider sea={sea} />,
    },
    {
      title: "What you found",
      prompt: "Here is your guess next to what the model did. Then explore any level you like.",
      body: (
        <>
          <Result sea={sea} guess={guess} />
          <SeaSlider sea={sea} />
        </>
      ),
    },
  ];

  return <Wizard title="How does sea level move the shoreline?" steps={steps} index={index} onIndex={setIndex} stage={<Stage sea={sea} />}
    finish={{ label: "Done", onClick: () => onEnd("done") }} />;
}

type EndReason = "done" | "idle";

// Shown when the student is done or has been away; the server holds nothing for them.
function Ended({ reason, onRestart }: { reason: EndReason; onRestart: () => void }) {
  return (
    <main className="lesson-index lesson-ended">
      <h1>{reason === "done" ? "All done" : "Still there?"}</h1>
      {reason === "idle" && <p>You were away for a while, so the lesson ended.</p>}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onRestart}>Start again</button>
        <a className="lesson-btn" data-variant="quiet" href="/lessons">All lessons</a>
      </div>
    </main>
  );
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
  const [ended, setEnded] = useState<EndReason | null>(null);
  // Each run starts from a fresh slider and nothing visited, so a restart is a new Run.
  const [run, setRun] = useState(0);
  if (ended) return <Ended reason={ended} onRestart={() => { setEnded(null); setRun((n) => n + 1); }} />;
  return <Run key={run} skipIntro={run > 0} onEnd={setEnded} />;
}
