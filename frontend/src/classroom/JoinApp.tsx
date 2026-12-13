// The student's join page (#1236): a link or a typed code, an optional nickname, one button.
// No account; the server answers with a device cookie.

import { useEffect, useState } from "react";
import { currentClass, joinClass, linkToken, type JoinedClass } from "./classApi";

export default function JoinApp({ search = window.location.search }: { search?: string }) {
  const token = linkToken(search);
  const [code, setCode] = useState("");
  const [nickname, setNickname] = useState("");
  const [joined, setJoined] = useState<JoinedClass | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  // A device that already joined is not asked again, unless it opened another class's link: that
  // link is a request to join that class, and the server keeps the device in the same class
  // without a second seat when the link is the one it already used.
  useEffect(() => {
    if (token === null) currentClass().then(setJoined).catch(() => undefined);
  }, [token]);

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    joinClass(token ?? code, nickname)
      .then(setJoined)
      .catch((e) => setError(e instanceof Error ? e.message : "Something went wrong"))
      .finally(() => setBusy(false));
  };

  return (
    <div className="lesson-app">
      <header className="lesson-header"><h1>Join your class</h1></header>
      <main className="class-page">
        {joined !== null ? (
          <section className="class-card">
            <h2>You're in {joined.class}</h2>
            <p>{joined.nickname ? `Welcome, ${joined.nickname}. ` : ""}You won't need the code again on this device.</p>
            <a className="class-primary" href="/lessons">Go to the lessons</a>
          </section>
        ) : (
          <form className="class-card" onSubmit={submit}>
            {token === null && (
              <label>Class code
                <input
                  className="class-code-input"
                  value={code}
                  onChange={(e) => setCode(e.target.value)}
                  autoCapitalize="characters" autoComplete="off" autoCorrect="off" spellCheck={false}
                  maxLength={12} required autoFocus
                />
              </label>
            )}
            <label>Your name or nickname (optional)
              <input value={nickname} onChange={(e) => setNickname(e.target.value)} maxLength={30} autoComplete="off" />
            </label>
            <button type="submit" className="class-primary" disabled={busy}>Join</button>
            {error && <p role="alert" className="class-error">{error}</p>}
            <p className="class-hint">No account needed. Please don't use your full name.</p>
          </form>
        )}
      </main>
    </div>
  );
}
