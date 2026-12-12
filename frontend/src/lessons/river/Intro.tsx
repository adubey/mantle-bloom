// The river lesson's opening screen, like the sea-level lesson's (#1229). The warm-up runs start as
// soon as it shows, so the sliders answer quickly once the student starts. Start is never held back:
// a student who clicks at once sees "Building the river…".

import { IntroScreen } from "../Intro";
import type { RiverView } from "./useRiverRun";

export function Intro({ river, onStart }: { river: RiverView; onStart: () => void }) {
  return (
    <IntroScreen title="river.intro.title" paragraphs={["river.intro.p1", "river.intro.p2"]}
      reading={["river.intro.read1", "river.intro.read2", "river.intro.read3"]}
      loadError={river.error ? "common.modelNoAnswer" : null} onRetry={river.retry} onStart={onStart} />
  );
}
