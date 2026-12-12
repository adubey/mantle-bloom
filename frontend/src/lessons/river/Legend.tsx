// What the colours on the map and the side view mean (#1217). Under the step box, beside the map.

import { useId } from "react";
import { t } from "../i18n";

export interface LegendProps {
  showCut: boolean;
  onShowCut: (show: boolean) => void;
  // Whether the side view is showing the student's prediction.
  showPrediction: boolean;
}

export function Legend({ showCut, onShowCut, showPrediction }: LegendProps) {
  const cutId = useId();
  return (
    <>
      <h3>{t("river.legend.title")}</h3>
      <ul className="lesson-key">
        <li><span className="lesson-swatch" data-swatch="river" />{t("river.legend.river")}</li>
        <li><span className="lesson-swatch" data-swatch="cut" />{t("river.legend.cut")}</li>
        <li>
          <span className="lesson-swatch" data-swatch="land" />
          <label htmlFor={cutId}>
            <input id={cutId} type="checkbox" checked={showCut} onChange={(event) => onShowCut(event.target.checked)} />
            {t("river.legend.showCut")}
          </label>
        </li>
        <li><span className="lesson-swatch" data-swatch="water" />{t("river.legend.water")}</li>
        <li><span className="lesson-swatch" data-swatch="sea" />{t("river.legend.sea")}</li>
        <li><span className="lesson-swatch" data-swatch="before" />{t("river.legend.before")}</li>
        {showPrediction && <li><span className="lesson-swatch" data-swatch="prediction" />{t("river.legend.prediction")}</li>}
      </ul>
    </>
  );
}
