// The reservoir table of the water lesson (#1220): the stage of every step. Its columns appear as the lesson reaches
// them, so the model's answers are not on screen while the student is still working them out. Every row says in words
// what it shows (never only by colour), and each row's header is a button so the table works from the keyboard.

import { useId } from "react";
import { formatNumber, t } from "../i18n";
import {
  answerMatches, availability, compareDisplayed, estimateUnit, flowKm3PerYear, formatSig, parseTyped, residenceOf, RESERVOIR_IDS, stockKm3,
  type ReservoirId, type ReservoirRow, type WaterRun,
} from "./waterModel";
import { DIRECTION_TEXT, flowText, RESERVOIR_NAME, STATUS_TEXT, timeText } from "./waterText";

export interface TableColumns {
  flow?: boolean;
  // The student's estimates: boxes to fill in when `onAnswer` is given, else what they typed.
  estimate?: boolean;
  model?: boolean;
  change?: boolean;
  // The model's time at today's sunlight, for a step whose table shows another setting.
  today?: boolean;
}

export interface ReservoirTableProps {
  run: WaterRun;
  // Today's sunlight: what the "compared with" column and the "today" notes are measured against.
  against?: WaterRun | null;
  columns: TableColumns;
  selected?: ReservoirId | null;
  onSelect?: (id: ReservoirId) => void;
  opened: ReadonlySet<ReservoirId>;
  onToggle?: (id: ReservoirId) => void;
  answers?: Partial<Record<ReservoirId, string>>;
  onAnswer?: (id: ReservoirId, text: string) => void;
  // The row whose answer is worked for the student.
  exampleId?: ReservoirId;
}

const nameOf = (id: ReservoirId) => t(RESERVOIR_NAME[id]);

function statusOf(row: ReservoirRow): string {
  const kind = availability(row);
  return kind === "estimate" ? "" : t(STATUS_TEXT[kind]);
}

// The same number at today's sunlight, under the one shown, so a change can be read off.
function Was({ value }: { value: number | null }) {
  return value === null ? null : <small className="lesson-was">{t("water.col.was", { value: formatSig(value, 3) })}</small>;
}

function Breakdown({ row }: { row: ReservoirRow }) {
  const parts = Object.entries(row.components).filter(([, value]) => value > 0).sort((a, b) => b[1] - a[1]);
  const total = parts.reduce((sum, [, value]) => sum + value, 0);
  return (
    <div className="lesson-breakdown">
      <strong>{t("water.breakdown.title", { name: nameOf(row.id) })}</strong>
      {parts.length === 0 ? <p>{t("water.breakdown.none")}</p> : (
        <ul>
          {parts.map(([key, value]) => (
            <li key={key}>
              {t("water.breakdown.item", { label: t(flowText(key)), value: formatSig(value / 1e9, 3), share: formatNumber((100 * value) / total, 1) })}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function Estimate({ row, text, example, onAnswer }: { row: ReservoirRow; text: string; example: boolean; onAnswer?: (text: string) => void }) {
  const kind = availability(row);
  if (kind !== "estimate") return <span>{statusOf(row)}</span>;
  const unit = t(estimateUnit(row) === "days" ? "water.unit.days" : "water.unit.years");
  const model = residenceOf(row);
  if (example && model) return <span>{t("water.estimate.example", { time: timeText(model) })}</span>;
  const typed = parseTyped(text);
  if (!onAnswer) return <span>{typed === undefined ? t("common.dash") : `${formatNumber(typed, 3, 0)} ${unit}`}</span>;
  return (
    <>
      <label className="lesson-answer">
        <span className="lesson-visually-hidden">{t("water.estimate.input", { name: nameOf(row.id), unit })}</span>
        <input type="number" inputMode="decimal" min="0" step="any" value={text} onChange={(event) => onAnswer(event.target.value)} />
        <span aria-hidden="true">{unit}</span>
      </label>
      {typed !== undefined && typed > 0 && model && (
        <small className="lesson-feedback" role="status">{t(answerMatches(typed, row) ? "water.feedback.close" : "water.feedback.check", { time: timeText(model) })}</small>
      )}
    </>
  );
}

// The model's time for the row at today's sunlight, or why there is none.
function TodayCell({ row }: { row?: ReservoirRow }) {
  const time = row ? residenceOf(row) : null;
  return <td>{time ? timeText(time) : row ? statusOf(row) : t("common.dash")}</td>;
}

interface RowProps extends ReservoirTableProps {
  id: ReservoirId;
  span: number;
}

// A number with, under it, the same number at today's sunlight when the table shows another setting.
function Figure({ value, before, other }: { value: number | null; before: number | null; other: boolean }) {
  return (
    <>
      {value === null ? t("common.dash") : formatSig(value, 3)}
      {other && <Was value={before} />}
    </>
  );
}

function RowHeader({ id, selected, onSelect }: { id: ReservoirId; selected?: ReservoirId | null; onSelect?: (id: ReservoirId) => void }) {
  return (
    <th scope="row">
      {onSelect
        ? <button type="button" className="lesson-rowbutton" aria-pressed={selected === id} onClick={() => onSelect(id)}>{nameOf(id)}</button>
        : nameOf(id)}
    </th>
  );
}

function FlowCell({ id, row, before, other, open, onToggle }: {
  id: ReservoirId; row: ReservoirRow; before?: ReservoirRow; other: boolean; open: boolean; onToggle?: (id: ReservoirId) => void;
}) {
  const flow = flowKm3PerYear(row);
  return (
    <td>
      <Figure value={flow} before={before ? flowKm3PerYear(before) : null} other={other} />
      {flow !== null && onToggle && (
        <button type="button" className="lesson-btn" data-variant="quiet" aria-expanded={open} onClick={() => onToggle(id)}>
          {t("water.table.where")}
        </button>
      )}
    </td>
  );
}

// The model's time (or why there is none) and how it compares with today's sunlight.
function ModelCells({ columns, row, before }: { columns: TableColumns; row: ReservoirRow; before?: ReservoirRow }) {
  const shown = residenceOf(row);
  const was = before ? residenceOf(before) : null;
  return (
    <>
      {columns.model && <td>{shown ? timeText(shown) : statusOf(row)}</td>}
      {columns.change && <td>{shown && was ? t(DIRECTION_TEXT[compareDisplayed(was, shown)]) : t("common.dash")}</td>}
    </>
  );
}

function TableRow(props: RowProps) {
  const { id, span, run, against, columns, selected, onSelect, opened, onToggle, answers = {}, onAnswer, exampleId } = props;
  const row = run.rows[id];
  const before = against?.rows[id];
  // Another setting is on show: say what today's numbers were, and compare the times.
  const other = !!before && against?.sunlight !== run.sunlight;
  return (
    <>
      <tr data-selected={(onSelect && selected === id) || undefined}>
        <RowHeader id={id} selected={selected} onSelect={onSelect} />
        <td><Figure value={stockKm3(row)} before={before ? stockKm3(before) : null} other={other} /></td>
        {columns.flow && <FlowCell id={id} row={row} before={before} other={other} open={opened.has(id)} onToggle={onToggle} />}
        {columns.estimate && (
          <td><Estimate row={row} text={answers[id] ?? ""} example={id === exampleId} onAnswer={onAnswer && ((text) => onAnswer(id, text))} /></td>
        )}
        {columns.today && <TodayCell row={before} />}
        <ModelCells columns={columns} row={row} before={other ? before : undefined} />
      </tr>
      {opened.has(id) && columns.flow && <tr><td colSpan={span}><Breakdown row={row} /></td></tr>}
    </>
  );
}

export function ReservoirTable(props: ReservoirTableProps) {
  const { run, columns } = props;
  const captionId = useId();
  const span = 2 + Number(!!columns.flow) + Number(!!columns.estimate) + Number(!!columns.today) + Number(!!columns.model) + Number(!!columns.change);
  return (
    <div className="lesson-tablewrap" role="region" aria-labelledby={captionId} tabIndex={0}>
      <table className="lesson-table">
        <caption id={captionId}>{t("water.table.caption")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("water.col.reservoir")}</th>
            <th scope="col">{t("water.col.stock")}</th>
            {columns.flow && <th scope="col">{t("water.col.flow")}</th>}
            {columns.estimate && <th scope="col">{t("water.col.estimate")}</th>}
            {columns.today && <th scope="col">{t("water.col.today")}</th>}
            {columns.model && <th scope="col">{t("water.col.model")}</th>}
            {columns.change && <th scope="col">{t("water.col.change")}</th>}
          </tr>
        </thead>
        <tbody>
          {RESERVOIR_IDS.map((id) => <TableRow key={id} {...props} id={id} span={span} run={run} />)}
        </tbody>
      </table>
    </div>
  );
}
