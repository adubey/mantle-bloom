// The sea-level lesson's opening screen (#1229). The map is requested as soon as it shows, so the
// first step opens on a map that is already drawn. Start is never held back: a student who clicks at
// once gets the lesson's own "Loading Earth…" until the map arrives.

import { IntroScreen } from "../Intro";
import type { SeaLevelView } from "./useSeaLevel";

export function Intro({ sea, onStart }: { sea: SeaLevelView; onStart: () => void }) {
  return (
    <IntroScreen title="lesson.seaLevel.title" paragraphs={["seaLevel.intro.p1", "seaLevel.intro.p2"]}
      reading={["seaLevel.intro.read1", "seaLevel.intro.read2", "seaLevel.intro.read3"]}
      loadError={sea.error ? "seaLevel.intro.loadError" : null} onRetry={sea.retry} onStart={onStart} />
  );
}
