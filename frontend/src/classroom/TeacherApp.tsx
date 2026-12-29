// The teacher's class page (#1236): make a class, show its join code and link, watch the seats,
// rotate the code, pause joining and remove a student's device. Needs a signed-in account.

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../api";
import { useSession } from "../session";
import { QrCode } from "./QrCode";
import { qrSvgFile } from "./qr";
import {
  ClassRequestError, classDetail, closeClass, createClass, emailClassQr, listClasses, removeStudent, rotateCode, setJoining, spacedCode,
  type ClassDetail, type ClassSummary,
} from "./classApi";

const REFRESH_MS = 10_000;

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : "Something went wrong";
}

function NewClassForm({ onCreated }: { onCreated: () => void }) {
  const [name, setName] = useState("");
  const [seats, setSeats] = useState(30);
  const [error, setError] = useState<string | null>(null);
  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    createClass(name, seats).then(() => { setName(""); onCreated(); }).catch((e) => setError(messageOf(e)));
  };
  return (
    <form className="class-card class-new" onSubmit={submit}>
      <h2>New class</h2>
      <label>Name<input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} required placeholder="Period 3 Earth Science" /></label>
      <label>Seats<input type="number" min={1} max={500} value={seats} onChange={(e) => setSeats(Number(e.target.value))} required /></label>
      <button type="submit" className="class-primary">Create class</button>
      {error && <p role="alert" className="class-error">{error}</p>}
    </form>
  );
}

function codeLabel(summary: ClassSummary, codeExpired: boolean): string {
  if (summary.expired) return "Class ended";
  if (!summary.joining_open) return "Joining paused";
  return codeExpired ? "Code expired" : spacedCode(summary.short_code);
}

function EmailQrButton({ id, available }: { id: string; available: boolean }) {
  const [state, setState] = useState<"idle" | "pending" | "submitted" | ClassRequestError>("idle");
  if (!available) return null;

  async function send() {
    setState("pending");
    try {
      await emailClassQr(id);
      setState("submitted");
    } catch (error) {
      const known = error instanceof ClassRequestError &&
        (error.status < 500 || error.code === "email_disabled" || error.code === "email_service");
      setState(known ? error :
        new ClassRequestError("We couldn't confirm the email. Check your inbox before trying again."));
    }
  }

  return (
    <>
      <button type="button" disabled={state === "pending"} onClick={send}>
        {state === "pending" ? "Sending…" : "Email me the QR"}
      </button>
      {state === "submitted" && <span role="status">Email submitted. Check your Google account’s inbox.</span>}
      {state instanceof ClassRequestError && (
        <span role="alert" className="class-error">
          {state.message} {(state.status === 401 || state.code === "google_sign_in_required") &&
            <a href={`${API_BASE}/auth/google?next=/teacher`}>Sign in with Google</a>}
        </span>
      )}
    </>
  );
}

function ClassCard({ summary, onChanged, emailAvailable }: {
  summary: ClassSummary; onChanged: () => void; emailAvailable: boolean;
}) {
  const [detail, setDetail] = useState<ClassDetail | null>(null);
  const [showStudents, setShowStudents] = useState(false);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    if (showStudents) classDetail(summary.id).then(setDetail).catch((e) => setError(messageOf(e)));
  }, [showStudents, summary.id]);
  // Also when the seat count moves, so a student who joins appears without reopening the list.
  useEffect(refresh, [refresh, summary.seats_used]);

  const act = (work: Promise<unknown>) => {
    setError(null);
    work.then(() => { onChanged(); refresh(); }).catch((e) => setError(messageOf(e)));
  };
  const copy = () => {
    navigator.clipboard.writeText(summary.join_url).then(() => setCopied(true)).catch(() => setError("Copy failed; select the link and copy it."));
  };
  const used = summary.seats_used ?? 0;
  const [showQr, setShowQr] = useState(false);
  const codeExpired = Date.parse(summary.code_expires_at) <= Date.now();
  const downloadQr = () => {
    const svg = qrSvgFile(summary.join_url);
    if (svg === null) return setError("This link is too long for a QR code.");
    const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `join-${summary.name.replace(/[^a-z0-9]+/gi, "-").toLowerCase()}.svg`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="class-card" aria-label={summary.name}>
      <header className="class-head">
        <h2>{summary.name}</h2>
        <span className="class-seats">{used} of {summary.seat_cap} seats</span>
      </header>
      <p className="class-code" aria-label="Join code">
        {codeLabel(summary, codeExpired)}
      </p>
      {!summary.expired && summary.joining_open && codeExpired && <p className="class-hint">The code has expired. Press New code for a fresh one; the link and QR code below still work.</p>}
      {summary.expired ? <p className="class-hint">This class ended on {new Date(summary.expires_at).toLocaleDateString()}. Close it to remove it from this list.</p> : <p className="class-hint">
        Students go to <strong>{new URL(summary.join_url).host}/join</strong> and type the code, or open the link below.
        The code stops working at {new Date(summary.code_expires_at).toLocaleString()}.
      </p>}
      {!summary.expired && (
        <div className="class-link">
          <input readOnly value={summary.join_url} aria-label="Join link" onFocus={(e) => e.currentTarget.select()} />
          <button type="button" onClick={copy}>{copied ? "Copied" : "Copy link"}</button>
        </div>
      )}
      <div className="class-actions">
        {!summary.expired && (
          <>
            <button type="button" onClick={() => act(rotateCode(summary.id))}>New code</button>
            <button type="button" onClick={() => act(setJoining(summary.id, !summary.joining_open))}>
              {summary.joining_open ? "Pause joining" : "Reopen joining"}
            </button>
            <button type="button" onClick={() => setShowQr(!showQr)}>{showQr ? "Hide QR code" : "Show QR code"}</button>
          </>
        )}
        <button type="button" onClick={() => setShowStudents(!showStudents)}>{showStudents ? "Hide students" : "Show students"}</button>
        <button type="button" className="class-danger" onClick={() => { if (window.confirm(`Close "${summary.name}"? Every student is signed out.`)) act(closeClass(summary.id)); }}>
          Close class
        </button>
      </div>
      {!summary.expired && (
        <>
          {showQr && <QrCode text={summary.join_url} />}
          {/* Keep the pending send mounted when the teacher hides the QR (#1445). */}
          <div hidden={!showQr} className="class-actions">
            <button type="button" onClick={downloadQr}>Download QR code</button>
            <button type="button" onClick={() => window.print()}>Print</button>
            <EmailQrButton id={summary.id} available={emailAvailable} />
          </div>
        </>
      )}
      {!summary.expired && <p className="class-hint">A new code leaves students who already joined signed in.</p>}
      {showStudents && (
        <ul className="class-students">
          {detail === null ? <li>Loading…</li> : detail.sessions.length === 0 ? <li>No one has joined yet.</li> : detail.sessions.map((s) => (
            <li key={s.id}>
              <span>{s.nickname ?? "No nickname"} <small>joined {new Date(s.joined_at).toLocaleTimeString()}</small></span>
              {!summary.expired && <button type="button" onClick={() => act(removeStudent(summary.id, s.id))}>Remove</button>}
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="class-error">{error}</p>}
    </section>
  );
}

function Classes({ emailAvailable }: { emailAvailable: boolean }) {
  const [classes, setClasses] = useState<ClassSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    listClasses().then((list) => { setClasses(list); setError(null); }).catch((e) => setError(messageOf(e)));
  }, []);
  useEffect(() => {
    load();
    const timer = setInterval(load, REFRESH_MS);
    return () => clearInterval(timer);
  }, [load]);

  if (error !== null && classes === null) return <p role="alert" className="class-error">{error}</p>;
  if (classes === null) return <p role="status">Loading…</p>;
  return (
    <>
      {classes.map((c) => <ClassCard key={c.id} summary={c} onChanged={load} emailAvailable={emailAvailable} />)}
      {classes.length === 0 && <p>You have no classes yet. Make one to get a code for your students.</p>}
      <NewClassForm onCreated={load} />
    </>
  );
}

export default function TeacherApp() {
  const session = useSession();
  return (
    <div className="lesson-app">
      <header className="lesson-header"><h1>My classes</h1><a href="/lessons">Lessons</a></header>
      <main className="class-page">
        {session === null ? <p role="status">Loading…</p> : session.user === null ? (
          <section className="class-card">
            <h2>Sign in to manage classes</h2>
            <p>Teachers need an account. Students don't: they join with the code you give them.</p>
            {session.login_available
              ? <a className="class-primary" href={`${API_BASE}/auth/google?next=/teacher`}>Sign in with Google</a>
              : <p className="class-error">Sign-in isn't set up on this server.</p>}
          </section>
        ) : (
          <>
            <form method="post" action={`${API_BASE}/logout`} className="class-signout">
              {session.user.name ?? "Signed in"} · <button type="submit">Sign out</button>
            </form>
            <Classes emailAvailable={session.email_available === true} />
          </>
        )}
      </main>
    </div>
  );
}
