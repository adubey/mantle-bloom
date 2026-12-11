// The screen a lesson shows when the student is done or has been away; the server holds nothing for them (#1225).

export type EndReason = "done" | "idle";

export function Ended({ reason, onRestart }: { reason: EndReason; onRestart: () => void }) {
  return (
    <main className="lesson-index lesson-ended">
      <h1>{reason === "done" ? "All done" : "Still there?"}</h1>
      {reason === "idle" && <p>You were away for a while, so the lesson ended.</p>}
      <div className="lesson-nav">
        <button type="button" className="lesson-btn" onClick={onRestart}>Start again</button>
        <a className="lesson-btn" data-variant="quiet" href="/lessons">All lessons</a>
      </div>
    </main>
  );
}
