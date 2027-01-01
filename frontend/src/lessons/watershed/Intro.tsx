// Opening screen for the watershed lesson (#1223). Starts loading the land response immediately
// while the student reads; Start is never held back.

import { IntroScreen } from "../Intro";
import type { WatershedView } from "./useWatershed";

export function Intro({ view, onStart }: { view: WatershedView; onStart: () => void }) {
  return (
    <IntroScreen
      title="watershed.intro.title"
      paragraphs={["watershed.intro.p1", "watershed.intro.p2"]}
      reading={["watershed.intro.read1", "watershed.intro.read2", "watershed.intro.read3"]}
      loadError={view.error ? "common.modelNoAnswer" : null}
      onRetry={view.retry}
      onStart={onStart}
    />
  );
}
