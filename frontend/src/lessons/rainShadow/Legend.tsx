// What the colours on the map and the chart mean (#1221). The rain colours come from the server's own ramp,
// the one the map is painted with, so a swatch here is exactly the colour on the map.

import { formatNumber, t } from "../i18n";
import type { RampStop } from "./rainShadowModel";

export interface LegendProps {
  // Null before the rain is shown: the map is grey ground only.
  ramp: RampStop[] | null;
  // Whether the chart marks the student's guess on the two bands.
  showBands: boolean;
  // Whether the crest line is on the picture (the lesson's own range has one; a range the student draws does not).
  showCrest?: boolean;
}

export function Legend({ ramp, showBands, showCrest = true }: LegendProps) {
  return (
    <>
      <h3>{t("rain.legend.title")}</h3>
      <ul className="lesson-key">
        {ramp && ramp.map((stop, i) => (
          <li key={stop.mmPerYr}>
            <span className="lesson-swatch" style={{ background: `rgb(${stop.rgb.join(" ")})` }} />
            {t(i === ramp.length - 1 ? "rain.legend.rainOrMore" : "rain.legend.rain", { mm: formatNumber(stop.mmPerYr) })}
          </li>
        ))}
        <li><span className="lesson-swatch" data-swatch="ground" />{t("rain.legend.ground")}</li>
        {showCrest && <li><span className="lesson-swatch" data-swatch="crest" />{t("rain.legend.crest")}</li>}
        {showBands && <li><span className="lesson-swatch" data-swatch="band" />{t("rain.legend.bands")}</li>}
      </ul>
    </>
  );
}
