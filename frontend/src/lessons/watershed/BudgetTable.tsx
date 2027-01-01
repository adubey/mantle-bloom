// Annual flow vs stored water tables (#1223). Keeps flows (km^3/yr) separate from stored water
// (km^3) so students never add rates and volumes together.

import { formatNumber, t } from "../i18n";
import { type RainStop, type WatershedBudget, roundedBudget } from "./watershedModel";

export function BudgetTable({
  budget,
  rainPct,
  areaKm2,
}: {
  budget: WatershedBudget;
  rainPct: RainStop;
  areaKm2: number;
}) {
  const r = roundedBudget(budget);
  const fmt = (v: number) => formatNumber(v, 1, 1);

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
            <td className="num">{fmt(r.rain)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.snow")}</td>
            <td>{t("watershed.bucket.in")}</td>
            <td className="num">{fmt(r.snow)}</td>
          </tr>
          <tr className="watershed-total">
            <td>{t("watershed.budget.totalIn")}</td>
            <td>{t("watershed.bucket.in")}</td>
            <td className="num">{fmt(r.precip)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.evap")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(r.evap)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.river")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(r.river)}</td>
          </tr>
          <tr className="watershed-total">
            <td>{t("watershed.budget.totalOut")}</td>
            <td>{t("watershed.bucket.out")}</td>
            <td className="num">{fmt(r.precip)}</td>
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
            <td className="num">{fmt(r.lakes)}</td>
          </tr>
          <tr>
            <td>{t("watershed.term.glaciers")}</td>
            <td className="num">{fmt(r.glaciers)}</td>
          </tr>
        </tbody>
      </table>
      <p className="lesson-note">{t("watershed.budget.riverRate", { rate: formatNumber(Math.round(budget.riverM3S)) })}</p>
    </div>
  );
}
