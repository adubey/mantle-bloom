// Annual flow vs stored water tables (#1223). Keeps flows (km^3/yr) separate from stored water
// (km^3) so students never add rates and volumes together. In Step 3, terms appear one at a time
// starting from dry land (0 in, 0 out, 0 stored), with optional flood-outflow scaling.

import { formatNumber, t } from "../i18n";
import { type RainStop, type WatershedBudget, roundedBudget } from "./watershedModel";

export function BudgetTable({
  budget,
  rainPct,
  areaKm2,
  revealed = 6,
  riverScale = 1,
}: {
  budget: WatershedBudget;
  rainPct: RainStop;
  areaKm2: number;
  revealed?: number;
  riverScale?: number;
}) {
  const r = roundedBudget(budget);
  const fmt = (v: number) => formatNumber(v, 1, 1);
  // Step 3 order: 1 rain, 2 river, 3 lakes, 4 evap, 5 snow, 6 glaciers.
  const hasRain = revealed >= 1;
  const hasRiver = revealed >= 2;
  const hasLakes = revealed >= 3;
  const hasEvap = revealed >= 4;
  const hasSnow = revealed >= 5;
  const hasGlaciers = revealed >= 6;

  const rainVal = hasRain ? r.rain : 0;
  const snowVal = hasSnow ? r.snow : 0;
  const totalIn = rainVal + snowVal;
  const riverVal = hasRiver ? Math.round(r.river * riverScale * 10) / 10 : 0;
  const evapVal = hasEvap ? r.evap : 0;
  const totalOut = hasGlaciers && hasSnow && hasEvap && hasRiver && riverScale === 1
    ? r.precip
    : Math.round((riverVal + evapVal) * 10) / 10;
  const lakeVal = hasLakes ? r.lakes : 0;
  const glacierVal = hasGlaciers ? r.glaciers : 0;

  return (
    <div className="watershed-tables">
      <p className="lesson-note">
        {t("watershed.budget.meta", { area: formatNumber(Math.round(areaKm2)), rain: rainPct })}
      </p>
      <table className="watershed-table">
        <caption>{t("watershed.budget.flowsCaption")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("watershed.budget.colTerm")}</th>
            <th scope="col">{t("watershed.budget.colRole")}</th>
            <th scope="col" className="num">{t("watershed.budget.colAmount")}</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>{t("watershed.term.rain")}</td>
            <td>{t("watershed.bucket.in")}</td>
            <td className="num">{fmt(rainVal)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.snow")}</td>
            <td>{t("watershed.bucket.in")}</td>
            <td className="num">{fmt(snowVal)}</td>
          </tr>
          <tr className="watershed-total">
            <td>{t("watershed.budget.totalIn")}</td>
            <td>{t("watershed.bucket.in")}</td>
            <td className="num">{fmt(totalIn)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.evap")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(evapVal)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.river")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(riverVal)}</td>
          </tr>
          <tr className="watershed-total">
            <td>{t("watershed.budget.totalOut")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(totalOut)}</td>
          </tr>
        </tbody>
      </table>
      <table className="watershed-table">
        <caption>{t("watershed.budget.storageCaption")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("watershed.budget.colTerm")}</th>
            <th scope="col" className="num">{t("watershed.budget.colVolume")}</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td>{t("watershed.term.lakes")}</td>
            <td className="num">{fmt(lakeVal)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.glaciers")}</td>
            <td className="num">{fmt(glacierVal)}</td>
          </tr>
        </tbody>
      </table>
      {hasRiver && (
        <p className="lesson-note">
          {t("watershed.budget.riverRate", { rate: formatNumber(Math.round(budget.riverM3S * riverScale)) })}
        </p>
      )}
    </div>
  );
}
