// Step 6 free exploration controls (#1223): pick any drawn river on the map and move rainfall.

import { LessonSlider } from "../Control";
import { t } from "../i18n";
import type { BasinNullReason, RainStop } from "./watershedModel";

export function Explore({
  rainPct,
  onRainChange,
  busy,
  nullReason,
  error,
  onRetry,
}: {
  rainPct: RainStop;
  onRainChange: (pct: RainStop) => void;
  busy: boolean;
  nullReason: BasinNullReason | null;
  error: string | null;
  onRetry: () => void;
}) {
  return (
    <div className="watershed-explore">
      <LessonSlider
        label={t("watershed.rain.label")}
        tip={t("watershed.rain.tip")}
        value={rainPct}
        min={50}
        max={200}
        step={50}
        unit="%"
        signed={false}
        onChange={(v) => onRainChange(v as RainStop)}
      />
      {busy && <p className="lesson-note" role="status">{t("watershed.explore.loading")}</p>}
      {nullReason === "no_river" && (
        <p className="lesson-note" data-tone="warn" role="status">{t("watershed.explore.noRiver")}</p>
      )}
      {nullReason === "ice" && (
        <p className="lesson-note" data-tone="warn" role="status">{t("watershed.explore.ice")}</p>
      )}
      {error && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t("watershed.explore.error")}{" "}
          <button type="button" className="lesson-btn" data-variant="quiet" onClick={onRetry}>
            {t("common.tryAgain")}
          </button>
        </p>
      )}
    </div>
  );
}
