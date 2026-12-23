// The water lesson's opening screen (#1220). The wording is a draft pending the owner's approval; Start is never held
// back, and the first two answers are asked for as soon as this shows.

import { IntroScreen } from "../Intro";
import type { WaterView } from "./useWater";

export function Intro({ water, onStart }: { water: WaterView; onStart: () => void }) {
  return (
    <IntroScreen title="water.intro.title" paragraphs={["water.intro.p1", "water.intro.p2"]}
      reading={["water.intro.read1", "water.intro.read2"]}
      loadError={water.incompatible ? "water.error.incompatible" : water.error ? "common.modelNoAnswer" : null}
      onRetry={water.incompatible ? water.reload : water.retry} onStart={onStart} />
  );
}
