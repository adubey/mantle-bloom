// The glacier lesson's opening screen (#1218, #1249). Warming starts immediately while the student reads.

import { IntroScreen } from "../Intro";
import type { GlacierView } from "./useGlacierRun";

export function Intro({ glacier, onStart }: { glacier: GlacierView; onStart: () => void }) {
  return (
    <IntroScreen
      title="glacier.intro.title"
      paragraphs={["glacier.intro.p1", "glacier.intro.p2"]}
      reading={["glacier.intro.read1", "glacier.intro.read2", "glacier.intro.read3"]}
      loadError={glacier.error ? "common.modelNoAnswer" : null}
      onRetry={glacier.retry}
      onStart={onStart}
    />
  );
}
