// The river lesson's opening screen, like the sea-level lesson's (#1229). It gives the background,
// not the steps. The warm-up runs start as soon as it shows, so the sliders answer quickly once the
// student starts. Start is never held back: a student who clicks at once sees "Building the river…".

import type { ReactNode } from "react";
import type { RiverView } from "./useRiverRun";

// Free, open textbooks on rivers and base level (see #1188).
const EARLE_BASIN = "https://opentextbc.ca/physicalgeology2ed/chapter/13-2-drainage-basins/";
const EARLE_EROSION = "https://opentextbc.ca/physicalgeology2ed/chapter/13-3-stream-erosion-and-deposition/";
const RITTER = "https://geo.libretexts.org/Bookshelves/Geography_%28Physical%29/The_Physical_Environment_%28Ritter%29/18%3A_Fluvial_Systems";

function Ext({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
}

export function Intro({ river, onStart }: { river: RiverView; onStart: () => void }) {
  return (
    <main className="lesson-index lesson-intro">
      <a className="lesson-home" href="/lessons">All lessons</a>
      <h1>What does a river do when its sea level drops?</h1>
      <p>
        A river can only cut its bed as fast as water flows over it, and it cannot cut below the level it flows
        into, its base level, usually the sea. If that level drops, the river gets steeper near its mouth and starts
        to cut, and the change travels upstream.
      </p>
      <p>Today, we're going to drop the land at a river's mouth and watch how the river answers.</p>
      <section className="lesson-readmore" aria-labelledby="lesson-readmore-title">
        <h2 id="lesson-readmore-title">Read more</h2>
        <ul>
          <li>Earle, <cite>Physical Geology</cite>, §13.2 <Ext href={EARLE_BASIN}>Drainage Basins</Ext></li>
          <li>Earle, <cite>Physical Geology</cite>, §13.3 <Ext href={EARLE_EROSION}>Stream Erosion and Deposition</Ext></li>
          <li>Ritter, <cite>The Physical Environment</cite>, ch. 18 <Ext href={RITTER}>Fluvial Systems</Ext></li>
        </ul>
      </section>
      {river.error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          The model did not answer. <button type="button" className="lesson-btn" data-variant="quiet" onClick={river.retry}>Try again</button>
        </p>
      )}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onStart}>Start</button>
      </div>
    </main>
  );
}
