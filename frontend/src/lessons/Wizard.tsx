// The wizard frame every lesson uses: one step at a time, a stage for the visual and a panel
// with the step's words, its controls and Back / Next (#1225). The lesson owns the step index
// so it can react when a step changes.

import type { ReactNode } from "react";
import { t } from "./i18n";
import { nextIndex, previousIndex } from "./stepMath";

export interface WizardStep {
  title: string;
  // One or two sentences: what to do or notice in this step.
  prompt: string;
  // The step's controls or results, shown under the prompt.
  body?: ReactNode;
  // False holds the Next button until the student has done the step's one thing.
  canContinue?: boolean;
}

export interface WizardProps {
  title: string;
  steps: WizardStep[];
  index: number;
  onIndex: (index: number) => void;
  // The visual that stays on screen across steps (a map, a section, a chart).
  stage: ReactNode;
  // Something under the step box on the right, such as a legend or a table.
  aside?: ReactNode;
  // A wider right-hand column, for an aside that is a table (the step box stays above it, so Back and Next never scroll away).
  wideSide?: boolean;
  homeHref?: string;
  // A button on the last step that ends the lesson .
  finish?: { label: string; onClick: () => void };
}

export function Wizard({ title, steps, index, onIndex, stage, aside, wideSide, homeHref = "/lessons", finish }: WizardProps) {
  if (steps.length === 0) throw new Error("A lesson needs at least one step.");
  // A lesson that shrinks its steps must not leave the wizard pointing past the end.
  const at = Math.min(Math.max(index, 0), steps.length - 1);
  const step = steps[at];
  const last = at === steps.length - 1;
  return (
    <>
      <header className="lesson-header">
        <a className="lesson-home" href={homeHref}>{t("nav.allLessons")}</a>
        <h1>{title}</h1>
        <div className="lesson-dots" role="img" aria-label={t("nav.stepOf", { n: at + 1, total: steps.length })}>
          {steps.map((s, i) => (
            <span key={s.title} className="lesson-dot" data-state={i < at ? "done" : i === at ? "current" : "todo"} />
          ))}
        </div>
      </header>
      <div className="lesson-body" data-wide={wideSide || undefined}>
        <section className="lesson-stage" aria-label={t("nav.simulation")}>{stage}</section>
        <div className="lesson-side">
        <section className="lesson-panel">
          <div className="lesson-words" aria-live="polite">
            <span className="lesson-step-label">{t("nav.stepOf", { n: at + 1, total: steps.length })}</span>
            <h2>{step.title}</h2>
            <p>{step.prompt}</p>
          </div>
          {step.body}
          <div className="lesson-nav">
            <button type="button" className="lesson-btn" data-variant="quiet"
              disabled={at === 0} onClick={() => onIndex(previousIndex(at))}>{t("nav.back")}</button>
            {last && finish && (
              <button type="button" className="lesson-btn" onClick={finish.onClick}>{finish.label}</button>
            )}
            {!last && (
              <button type="button" className="lesson-btn"
                disabled={step.canContinue === false} onClick={() => onIndex(nextIndex(at, steps.length))}>{t("nav.next")}</button>
            )}
          </div>
        </section>
        {aside && <aside className="lesson-aside">{aside}</aside>}
        </div>
      </div>
    </>
  );
}
