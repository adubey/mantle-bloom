// The sea-level lesson's opening screen (#1229). The map is requested as soon as it shows, so
// the server's cold start (about 4 s on Railway, when no worker is running) passes while the
// student reads, and the first step opens on a map that is already drawn. Start is never held
// back: a student who clicks at once gets the lesson's own "Loading Earth…" until it arrives.

import type { SeaLevelView } from "./useSeaLevel";

export function Intro({ sea, onStart }: { sea: SeaLevelView; onStart: () => void }) {
  const ready = sea.shown !== null;
  return (
    <main className="lesson-index lesson-intro">
      <a className="lesson-home" href="/lessons">All lessons</a>
      <h1>How does sea level move the shoreline?</h1>
      <p>
        You will guess how much of today's land a rising sea would cover, then raise and lower the sea
        on a real map of Earth to see how close you were. It takes a few minutes.
      </p>
      <p className="lesson-note" role="status" data-tone={sea.error ? "warn" : undefined}>
        {sea.error ? "Earth did not load." : ready ? "Earth is ready." : "Getting Earth ready…"}
      </p>
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onStart}>Start</button>
        {sea.error && (
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={sea.retry}>Try again</button>
        )}
      </div>
    </main>
  );
}
