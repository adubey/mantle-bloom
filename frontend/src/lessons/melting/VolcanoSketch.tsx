// Three drawings of volcano shapes (#1219). They are textbook sketches, not anything the model made.

import { t, type MessageKey } from "../i18n";

export type VolcanoShape = "fissure" | "shield" | "composite";

const SHAPES: Record<VolcanoShape, { d: string; alt: MessageKey }> = {
  fissure: { d: "M0 40 L44 34 L48 46 L52 34 L100 40 L100 50 L0 50 Z", alt: "melting.sketch.fissure" },
  shield: { d: "M0 50 C25 46 35 26 50 26 C65 26 75 46 100 50 Z", alt: "melting.sketch.shield" },
  composite: { d: "M10 50 C35 42 42 22 46 8 L54 8 C58 22 65 42 90 50 Z", alt: "melting.sketch.composite" },
};

export function VolcanoSketch({ shape }: { shape: VolcanoShape }) {
  return (
    <figure className="melting-sketch">
      <svg viewBox="0 0 100 54" role="img" aria-label={t(SHAPES[shape].alt)}>
        <path d={SHAPES[shape].d} />
      </svg>
      <figcaption>{t("melting.sketch.caption")}</figcaption>
    </figure>
  );
}
