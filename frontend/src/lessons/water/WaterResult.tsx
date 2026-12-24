// "What you found" (#1220): the student's prediction and estimates beside what the model calculated, then what the
// calculation leaves out. Nothing here is scored. It is built from the guided comparison, which is plain values taken
// when both settings had arrived, so exploring other settings afterwards cannot change it.

import { formatNumber, t } from "../i18n";
import { formatSigned } from "../stepMath";
import {
  flowKm3PerYear, percentChange, predictionOutcome, sizeOfChange, stockKm3, timeChangePercent,
  type ComparisonRow, type Direction, type ReservoirId, type SizeId, type WaterRun,
} from "./waterModel";
import { DIRECTION_TEXT, EXPLAIN_TEXT, PREDICTIONS, RESERVOIR_NAME, SIZE_TEXT, timeText } from "./waterText";

// The reservoirs the lesson explains from their measured numbers: the one it asks about, the rivers beside it, and the air.
const EXPLAINED: ReservoirId[] = ["ocean", "rivers", "atmosphere"];

// Rounded first, then signed, so a change too small to show reads "0.0%" and not "-0.0%".
const signedPercent = (value: number): string => {
  const shown = Math.round(value * 10) / 10;
  return `${shown > 0 ? "+" : shown < 0 ? "-" : ""}${formatNumber(Math.abs(shown), 1)}%`;
};

export interface WaterResultProps {
  baseline: WaterRun;
  guided: WaterRun;
  comparison: ComparisonRow[];
  prediction: Direction | null;
  // How big the student said the change in the ocean's time would be; null if they said it would stay the same.
  size: SizeId | null;
}

function Prediction({ comparison, prediction, size, change, target }: {
  comparison: ComparisonRow[]; prediction: Direction | null; size: SizeId | null; change: number | null; target: string;
}) {
  const ocean = comparison.find((row) => row.id === "ocean");
  const measured = ocean?.direction ?? null;
  const outcome = prediction === null ? null : predictionOutcome(prediction, comparison);
  const mine = PREDICTIONS.find((choice) => choice.id === prediction);
  return (
    <>
      <div className="lesson-compare">
        <div>{t("water.result.mine")}<strong>{mine ? t(mine.label) : t("common.dash")}</strong>{size && <span>{t(SIZE_TEXT[size])}</span>}</div>
        <div>
          {t("water.result.model")}<strong>{measured ? t(DIRECTION_TEXT[measured]) : t("common.dash")}</strong>
          {change !== null && <span>{t("water.result.changedBy", { percent: formatNumber(Math.abs(change), 1) })}</span>}
        </div>
      </div>
      {ocean?.baseline && ocean.guided && (
        <p>{t("water.result.beforeAfter", { name: t(RESERVOIR_NAME.ocean), before: timeText(ocean.baseline), after: timeText(ocean.guided), target })}</p>
      )}
      <p>{outcome === null ? t("water.result.noOcean") : outcome ? t("water.result.matched") : t("water.result.differed")}</p>
      {size && change !== null && <p>{sizeOfChange(change) === size ? t("water.result.sizeRight") : t("water.result.sizeWrong")}</p>}
    </>
  );
}

function Explained({ id, baseline, guided, comparison, target }: { id: ReservoirId; baseline: WaterRun; guided: WaterRun; comparison: ComparisonRow[]; target: string }) {
  const row = comparison.find((r) => r.id === id);
  if (!row?.baseline || !row.guided || !row.direction) return null;
  const stock = percentChange(stockKm3(baseline.rows[id]), stockKm3(guided.rows[id]));
  const flow = percentChange(flowKm3PerYear(baseline.rows[id]), flowKm3PerYear(guided.rows[id]));
  return (
    <li>
      {id !== "ocean" && <p>{t("water.result.beforeAfter", { name: t(RESERVOIR_NAME[id]), before: timeText(row.baseline), after: timeText(row.guided), target })}</p>}
      {stock !== null && flow !== null && (
        <p>{t("water.result.parts", { name: t(RESERVOIR_NAME[id]), stock: signedPercent(stock), flow: signedPercent(flow) })}</p>
      )}
      <p>{t(EXPLAIN_TEXT[row.direction])}</p>
    </li>
  );
}

export function WaterResult({ baseline, guided, comparison, prediction, size }: WaterResultProps) {
  const target = formatSigned(guided.sunlight);
  return (
    <>
      <Prediction comparison={comparison} prediction={prediction} size={size} change={timeChangePercent(baseline, guided, "ocean")} target={target} />
      <ul className="lesson-explained">
        {EXPLAINED.map((id) => <Explained key={id} id={id} baseline={baseline} guided={guided} comparison={comparison} target={target} />)}
      </ul>
      <section aria-labelledby="water-limits">
        <h3 id="water-limits">{t("water.limit.title")}</h3>
        <ul>
          {(["water.limit.average", "water.limit.rows", "water.limit.parts", "water.limit.runs"] as const).map((key) => <li key={key}>{t(key)}</li>)}
        </ul>
      </section>
      <p className="lesson-note">
        {t("water.provenance", { revision: baseline.dataset.engineRevision.slice(0, 10), date: baseline.dataset.preparedDate })}
      </p>
    </>
  );
}
