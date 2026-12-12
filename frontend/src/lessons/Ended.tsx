import { useState, type ReactNode } from "react";
import { t } from "./i18n";

// The screen a lesson shows when the student is done or has been away; the server holds nothing for them (#1225).

export type EndReason = "done" | "idle";

export function Ended({ reason, onRestart }: { reason: EndReason; onRestart: () => void }) {
  return (
    <main className="lesson-index lesson-ended">
      <h1>{reason === "done" ? t("ended.doneTitle") : t("ended.idleTitle")}</h1>
      {reason === "idle" && <p>{t("ended.idleBody")}</p>}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onRestart}>{t("ended.restart")}</button>
        <a className="lesson-btn" data-variant="quiet" href="/lessons">{t("nav.allLessons")}</a>
      </div>
    </main>
  );
}

// Runs a lesson and, once it ends, shows the end screen. A restart is a new run, so the slider and
// the visited steps start fresh; `skipIntro` is true after the first run, since the server is awake.
export function Restartable({ children }: { children: (skipIntro: boolean, onEnd: (reason: EndReason) => void) => ReactNode }) {
  const [ended, setEnded] = useState<EndReason | null>(null);
  const [run, setRun] = useState(0);
  if (ended) return <Ended reason={ended} onRestart={() => { setEnded(null); setRun((n) => n + 1); }} />;
  return <div key={run} style={{ display: "contents" }}>{children(run > 0, setEnded)}</div>;
}
