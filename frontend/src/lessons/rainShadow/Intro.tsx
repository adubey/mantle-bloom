// The rain-shadow lesson's opening screen (#1221). Both winds' answers start loading as soon as it shows, so
// the lesson is ready when the student starts. Start is never held back.

import { IntroScreen } from "../Intro";
import type { RainView } from "./useRainShadow";

export function Intro({ rain, onStart }: { rain: RainView; onStart: () => void }) {
  return (
    <IntroScreen title="rain.intro.title" paragraphs={["rain.intro.p1", "rain.intro.p2"]}
      reading={["rain.intro.read1", "rain.intro.read2"]}
      loadError={rain.error ? "common.modelNoAnswer" : null} onRetry={rain.retry} onStart={onStart} />
  );
}
