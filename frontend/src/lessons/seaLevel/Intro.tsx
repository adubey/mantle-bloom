// The sea-level lesson's opening screen (#1229). It says what the student will do. The map is
// requested as soon as it shows, so the server's cold start (about 4 s on Railway, when no worker
// is running) passes while the student reads, and the first step opens on a map that is already
// drawn. Start is never held back: a student who clicks at once gets the lesson's own
// "Loading Earth…" until the map arrives.

import type { SeaLevelView } from "./useSeaLevel";
import { FALL_TARGET_M, RISE_TARGET_M } from "./seaLevelModel";

export function Intro({ sea, onStart }: { sea: SeaLevelView; onStart: () => void }) {
  return (
    <main className="lesson-index lesson-intro">
      <a className="lesson-home" href="/lessons">All lessons</a>
      <h1>How does sea level move the shoreline?</h1>
      <p>
        The sea has not always stood where it does today. About 20,000 years ago, at the height of the last
        ice age, it was roughly {-FALL_TARGET_M} metres lower, because so much water was locked up in ice.
        Coastlines were in very different places, and some of today's islands were joined to the mainland.
      </p>
      <p>In this lesson you will:</p>
      <ol className="lesson-intro-steps">
        <li>Guess how much of today's land would go under water if the sea rose {RISE_TARGET_M} metres.</li>
        <li>Raise and lower the sea on a map built from Earth's real land heights, and watch the shoreline move.</li>
        <li>Compare your guess with what the model finds.</li>
      </ol>
      <p className="lesson-note">It takes a few minutes. Nothing you do here is saved or sent anywhere.</p>
      {sea.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          The map did not load. <button type="button" className="lesson-btn" data-variant="quiet" onClick={sea.retry}>Try again</button>
        </p>
      )}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onStart}>Start</button>
      </div>
    </main>
  );
}
