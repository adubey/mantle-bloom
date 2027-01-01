// Step 5 side-by-side result card (#1223): compares the student's predictions against the model's
// 100% -> 200% rainfall comparison and lists what the model leaves out.

import { formatNumber, t, type MessageKey } from "../i18n";
import {
  type FlowGuessId,
  type GlacierGuessId,
  type WatershedBudget,
  flowOutcome,
  glacierOutcome,
  roundedBudget,
} from "./watershedModel";

const FLOW_LABEL: Record<FlowGuessId, MessageKey> = {
  all_double: "watershed.guess.allDouble",
  flows_double_lakes_same: "watershed.guess.flowsDoubleLakesSame",
  lakes_absorb: "watershed.guess.lakesAbsorb",
};

const GLACIER_LABEL: Record<GlacierGuessId, MessageKey> = {
  more: "watershed.glacierGuess.more",
  same: "watershed.glacierGuess.same",
  less: "watershed.glacierGuess.less",
};

export function WatershedResult({
  base,
  dbl,
  flowGuess,
  glacierGuess,
}: {
  base: WatershedBudget;
  dbl: WatershedBudget;
  flowGuess: FlowGuessId;
  glacierGuess: GlacierGuessId;
}) {
  const b1 = roundedBudget(base);
  const b2 = roundedBudget(dbl);
  const fmt = (v: number) => formatNumber(v, 1, 1);
  const actualGlacier = glacierOutcome(base, dbl);
  const glacierKey: MessageKey = actualGlacier === "more"
    ? "watershed.result.glacierMore"
    : "watershed.result.glacierNone";

  return (
    <div className="watershed-result">
      <div className="watershed-compare">
        <p><strong>{t("watershed.result.yourFlowGuess")}</strong> {t(FLOW_LABEL[flowGuess])}</p>
        <p><strong>{t("watershed.result.modelFlow")}</strong> {t(FLOW_LABEL[flowOutcome()])}</p>
        <p><strong>{t("watershed.result.yourGlacierGuess")}</strong> {t(GLACIER_LABEL[glacierGuess])}</p>
        <p><strong>{t("watershed.result.modelGlacier")}</strong> {t(GLACIER_LABEL[actualGlacier])}</p>
      </div>
      <p>
        {t("watershed.result.summary", {
          r1: fmt(b1.river),
          r2: fmt(b2.river),
          e1: fmt(b1.evap),
          e2: fmt(b2.evap),
          l1: fmt(b1.lakes),
          l2: fmt(b2.lakes),
        })}
      </p>
      <p>{t(glacierKey, { g1: fmt(b1.glaciers), g2: fmt(b2.glaciers) })}</p>
      <div className="watershed-limits">
        <h3>{t("watershed.limits.title")}</h3>
        <ul>
          <li>{t("watershed.limits.groundwater")}</li>
          <li>{t("watershed.limits.evap")}</li>
          <li>{t("watershed.limits.snowLakes")}</li>
          <li>{t("watershed.limits.glaciers")}</li>
        </ul>
      </div>
    </div>
  );
}
