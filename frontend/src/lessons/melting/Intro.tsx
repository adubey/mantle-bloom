// The melting lesson's opening screen (#1219).

import { IntroScreen } from "../Intro";
import type { MeltingView } from "./useMelting";

export function Intro({ melting, onStart }: { melting: MeltingView; onStart: () => void }) {
  return (
    <IntroScreen title="melting.intro.title" paragraphs={["melting.intro.p1", "melting.intro.p2"]}
      reading={["melting.intro.read1", "melting.intro.read2", "melting.intro.read3"]}
      loadError={melting.failed ? "common.modelNoAnswer" : null} onRetry={melting.retry} onStart={onStart} />
  );
}
