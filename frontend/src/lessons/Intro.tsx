// The opening screen every lesson shares (#1225, #1229): the background, a reading list and a Start
// button that is never held back. The lesson requests its data as soon as this shows, so the
// server's cold start passes while the student reads. Its words come from the lesson's message keys.

import type { ReactNode } from "react";
import { t, type MessageKey } from "./i18n";
import { Rich } from "./Rich";

export interface IntroProps {
  title: MessageKey;
  paragraphs: MessageKey[];
  reading: MessageKey[];
  // The sentence shown (with a retry button) when the lesson's first request failed.
  loadError: MessageKey | null;
  onRetry: () => void;
  onStart: () => void;
  // Anything the lesson asks before it starts (the water lesson's choice of planet), shown above the Start button.
  children?: ReactNode;
}

export function IntroScreen({ title, paragraphs, reading, loadError, onRetry, onStart, children }: IntroProps) {
  return (
    <main className="lesson-index lesson-intro">
      <a className="lesson-home" href="/lessons">{t("nav.allLessons")}</a>
      <h1>{t(title)}</h1>
      {paragraphs.map((key) => <p key={key}><Rich id={key} /></p>)}
      <section className="lesson-readmore" aria-labelledby="lesson-readmore-title">
        <h2 id="lesson-readmore-title">{t("common.readMore")}</h2>
        <ul>
          {reading.map((key) => <li key={key}><Rich id={key} /></li>)}
        </ul>
      </section>
      {children}
      {loadError && (
        <p className="lesson-note" data-tone="warn" role="alert">
          {t(loadError)} <button type="button" className="lesson-btn" data-variant="quiet" onClick={onRetry}>{t("common.tryAgain")}</button>
        </p>
      )}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onStart}>{t("nav.start")}</button>
      </div>
    </main>
  );
}
