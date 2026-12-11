// The sea-level lesson's opening screen (#1229). It gives the background, not the steps. The map
// is requested as soon as it shows, so the server's cold start (about 4 s on Railway, when no
// worker is running) passes while the student reads, and the first step opens on a map that is
// already drawn. Start is never held back: a student who clicks at once gets the lesson's own
// "Loading Earth…" until the map arrives.

import type { ReactNode } from "react";
import type { SeaLevelView } from "./useSeaLevel";

// Open textbooks from #1188, scenario 12. Each is free online.
const EARLE = "https://opentextbc.ca/physicalgeology2ed/chapter/17-4-sea-level-change/";
const RITTER = "https://geo.libretexts.org/Bookshelves/Geography_%28Physical%29/The_Physical_Environment_%28Ritter%29/21%3A_Ocean_and_Coastal_Systems";
const NESER_COASTS = "https://pressbooks.lib.vt.edu/introearthscience2e/chapter/earths-coastlines-and-oceans/";
const NESER_REBOUND = "https://pressbooks.lib.vt.edu/introearthscience2e/chapter/deserts/";

function Ext({ href, children }: { href: string; children: ReactNode }) {
  return <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>;
}

export function Intro({ sea, onStart }: { sea: SeaLevelView; onStart: () => void }) {
  return (
    <main className="lesson-index lesson-intro">
      <a className="lesson-home" href="/lessons">All lessons</a>
      <h1>How does sea level move the shoreline?</h1>
      <p>
        A coastline looks permanent, but it is only the line where today's sea meets today's land. About 20,000
        years ago, at the peak of the last ice age, so much water was locked up in ice sheets that the sea stood
        roughly 120 metres lower than it does now. You could have walked from Britain to France, and from Siberia
        to Alaska.
      </p>
      <p>Today, we're going to look at how a change in sea level changes what the Earth looks like.</p>
      <section className="lesson-readmore" aria-labelledby="lesson-readmore-title">
        <h2 id="lesson-readmore-title">Read more</h2>
        <ul>
          <li>Earle, <cite>Physical Geology</cite>, §17.4 <Ext href={EARLE}>Sea-Level Change</Ext></li>
          <li>Ritter, <cite>The Physical Environment</cite>, ch. 21 <Ext href={RITTER}>Ocean and Coastal Systems</Ext></li>
          <li>
            Neser, <cite>Introduction to Earth Science</cite>, ch. 12 §12.2.3 <Ext href={NESER_COASTS}>Emergent and Submergent
            Coasts</Ext>, and ch. 13 §13.7.2 <Ext href={NESER_REBOUND}>Sea-Level Change and Isostatic Rebound</Ext>
          </li>
        </ul>
      </section>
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
