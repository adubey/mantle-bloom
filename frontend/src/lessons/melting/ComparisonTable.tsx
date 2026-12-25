// The table the student fills in and the one that shows how it compares (#1219).

import { t } from "../i18n";
import { ANSWERS, CAUSE_LABEL, KIND_NAME, SHAPE_LABEL, type Cause, type Picks } from "./answers";
import type { SiteKind } from "./meltingModel";
import { VolcanoSketch, type VolcanoShape } from "./VolcanoSketch";

const ROWS: SiteKind[] = ["ridge", "trench", "hotspot"];
const CAUSES = Object.keys(CAUSE_LABEL) as Cause[];
const SHAPES = Object.keys(SHAPE_LABEL) as VolcanoShape[];

export function PickTable({ picks, onPick }: { picks: Picks; onPick: (kind: SiteKind, field: "cause" | "shape", value: string) => void }) {
  return (
    <div className="melting-picks">
      {ROWS.map((kind) => (
        <fieldset key={kind}>
          <legend>{t(KIND_NAME[kind])}</legend>
          <label>
            {t("melting.table.cause")}
            <select value={picks[kind].cause} onChange={(e) => onPick(kind, "cause", e.target.value)}>
              <option value="">{t("melting.table.choose")}</option>
              {CAUSES.map((id) => <option key={id} value={id}>{t(CAUSE_LABEL[id])}</option>)}
            </select>
          </label>
          <label>
            {t("melting.table.volcano")}
            <select value={picks[kind].shape} onChange={(e) => onPick(kind, "shape", e.target.value)}>
              <option value="">{t("melting.table.choose")}</option>
              {SHAPES.map((id) => <option key={id} value={id}>{t(SHAPE_LABEL[id])}</option>)}
            </select>
          </label>
        </fieldset>
      ))}
    </div>
  );
}

export function SketchRow() {
  return (
    <div className="melting-sketches">
      {SHAPES.map((shape) => (
        <div key={shape}><VolcanoSketch shape={shape} /><p className="lesson-note">{t(SHAPE_LABEL[shape])}</p></div>
      ))}
    </div>
  );
}

export function ComparisonTable({ picks }: { picks: Picks }) {
  // The student's own choice stays on screen beside the textbook's.
  const cell = (chosen: string, answer: string) =>
    chosen === answer
      ? <td>{t("melting.result.matches")}<br />{answer}</td>
      : <td>{t("melting.result.differs", { choice: chosen })}<br />{t("melting.result.answer", { answer })}</td>;
  return (
    <div className="lesson-tablewrap">
      <table className="lesson-table">
        <thead>
          <tr><th>{t("melting.table.place")}</th><th>{t("melting.table.cause")}</th><th>{t("melting.table.volcano")}</th></tr>
        </thead>
        <tbody>
          {ROWS.map((kind) => (
            <tr key={kind}>
              <th scope="row">{t(KIND_NAME[kind])}<VolcanoSketch shape={ANSWERS[kind].shape} /></th>
              {cell(picks[kind].cause ? t(CAUSE_LABEL[picks[kind].cause]) : t("common.dash"), t(CAUSE_LABEL[ANSWERS[kind].cause]))}
              {cell(picks[kind].shape ? t(SHAPE_LABEL[picks[kind].shape]) : t("common.dash"), t(SHAPE_LABEL[ANSWERS[kind].shape]))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
