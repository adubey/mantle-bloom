// The reservoir table of the water lesson (#1220): the stage of every step. Its columns appear as the lesson reaches
// them, so the model's answers are not on screen while the student is still working them out. Every row says in words
// what it shows (never only by colour), and each row's header is a button so the table works from the keyboard.

import { useId, useLayoutEffect, useRef, type RefObject } from "react";
import { formatNumber, t } from "../i18n";
import {
  availability, compareDisplayed, flowKm3PerYear, formatSig, isRange, judgeRange, RANGE_IDS, residenceOf, RESERVOIR_IDS, stockKm3,
  type RangeId, type ReservoirId, type ReservoirRow, type WaterRun,
} from "./waterModel";
import { DIRECTION_TEXT, flowText, RANGE_FEEDBACK, RANGE_TEXT, RESERVOIR_NAME, STATUS_TEXT, timeText } from "./waterText";

export interface TableColumns {
  flow?: boolean;
  // The student's estimates: a choice of range per row when `onAnswer` is given, else the range they picked.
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
  // The one row whose breakdown is open.
  opened: ReservoirId | null;
  // The row the table is turned to: it is shown first and the others follow in their usual order, round to the start.
  topRow?: ReservoirId | null;
  onToggle?: (id: ReservoirId) => void;
  answers?: Partial<Record<ReservoirId, RangeId>>;
  onAnswer?: (id: ReservoirId, range: RangeId) => void;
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

function Estimate({ row, picked, example, onAnswer }: { row: ReservoirRow; picked?: RangeId; example: boolean; onAnswer?: (range: RangeId) => void }) {
  const kind = availability(row);
  if (kind !== "estimate") return <span>{statusOf(row)}</span>;
  const model = residenceOf(row);
  if (example && model) return <span>{t("water.estimate.example", { time: timeText(model) })}</span>;
  if (!onAnswer) return <span>{picked ? t(RANGE_TEXT[picked]) : t("common.dash")}</span>;
  const match = picked ? judgeRange(picked, row) : null;
  return (
    <>
      <label className="lesson-answer">
        <span className="lesson-visually-hidden">{t("water.estimate.input", { name: nameOf(row.id) })}</span>
        <select value={picked ?? ""} onChange={(event) => { if (isRange(event.target.value)) onAnswer(event.target.value); }}>
          <option value="" disabled>{t("water.estimate.choose")}</option>
          {RANGE_IDS.map((id) => <option key={id} value={id}>{t(RANGE_TEXT[id])}</option>)}
        </select>
      </label>
      {match && model && <small className="lesson-feedback" role="status">{t(RANGE_FEEDBACK[match], { time: timeText(model) })}</small>}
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
      <tr data-row={id} data-selected={(onSelect && selected === id) || undefined}>
        <RowHeader id={id} selected={selected} onSelect={onSelect} />
        <td><Figure value={stockKm3(row)} before={before ? stockKm3(before) : null} other={other} /></td>
        {columns.flow && <FlowCell id={id} row={row} before={before} other={other} open={opened === id} onToggle={onToggle} />}
        {columns.estimate && (
          <td><Estimate row={row} picked={answers[id]} example={id === exampleId} onAnswer={onAnswer && ((range) => onAnswer(id, range))} /></td>
        )}
        {columns.today && <TodayCell row={before} />}
        <ModelCells columns={columns} row={row} before={other ? before : undefined} />
      </tr>
      {opened === id && columns.flow && <tr data-row={id}><td colSpan={span}><Breakdown row={row} /></td></tr>}
    </>
  );
}

// The reservoirs in the order shown.
function rowOrder(top?: ReservoirId | null): readonly ReservoirId[] {
  const start = top ? RESERVOIR_IDS.indexOf(top) : 0;
  return [...RESERVOIR_IDS.slice(start), ...RESERVOIR_IDS.slice(0, start)];
}

const ROLL_MS = 450;

// When the table turns, each row slides from where it was to where it is now. Skipped for a reader who asks for less
// motion, and where the browser cannot animate.
function useRoll(body: RefObject<HTMLTableSectionElement | null>, top?: ReservoirId | null) {
  const places = useRef(new Map<string, number>());
  const lastTop = useRef(top);
  useLayoutEffect(() => {
    const rows = [...(body.current?.rows ?? [])];
    const turned = lastTop.current !== top;
    lastTop.current = top;
    const still = typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    for (const row of rows) {
      const key = `${row.dataset.row}-${row.cells.length}`;
      const before = places.current.get(key);
      places.current.set(key, row.offsetTop);
      if (turned && !still && before !== undefined && before !== row.offsetTop && typeof row.animate === "function") {
        row.animate([{ transform: `translateY(${before - row.offsetTop}px)` }, { transform: "none" }], { duration: ROLL_MS, easing: "ease-in-out" });
      }
    }
  });
}

export function ReservoirTable(props: ReservoirTableProps) {
  const { run, columns } = props;
  const captionId = useId();
  const body = useRef<HTMLTableSectionElement>(null);
  useRoll(body, props.topRow);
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
        <tbody ref={body}>
          {rowOrder(props.topRow).map((id) => <TableRow key={id} {...props} id={id} span={span} run={run} />)}
        </tbody>
      </table>
    </div>
  );
}
