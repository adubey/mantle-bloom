// The teacher's class page (#1236): make a class, show its join code and link, watch the seats,
// rotate the code, pause joining and remove a student's device. Needs a signed-in account.

import { useCallback, useEffect, useState } from "react";
import { API_BASE } from "../api";
import { useSession } from "../session";
import { QrCode } from "./QrCode";
import { qrPngBase64, qrSvgFile } from "./qr";
import {
  classDetail, closeClass, createClass, emailQr, listClasses, removeStudent, rotateCode, setJoining, spacedCode,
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

type MakePng = (text: string) => Promise<string | null>;

function ClassCard({ summary, onChanged, makePng }: { summary: ClassSummary; onChanged: () => void; makePng: MakePng }) {
  const [emailed, setEmailed] = useState(false);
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

  const email = () => {
    setError(null);
    setEmailed(false);
    makePng(summary.join_url)
      .then((png) => (png === null ? Promise.reject(new Error("This link is too long for a QR code.")) : emailQr(summary.id, png)))
      .then(() => setEmailed(true))
      .catch((e) => setError(messageOf(e)));
  };

  return (
    <section className="class-card" aria-label={summary.name}>
      <header className="class-head">
        <h2>{summary.name}</h2>
        <span className="class-seats">{used} of {summary.seat_cap} seats</span>
      </header>
      <p className="class-code" aria-label="Join code">
        {summary.expired ? "Class ended" : summary.joining_open ? spacedCode(summary.short_code) : "Joining paused"}
      </p>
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
      {showQr && !summary.expired && (
        <>
          <QrCode text={summary.join_url} />
          <div className="class-actions">
            <button type="button" onClick={downloadQr}>Download QR code</button>
            <button type="button" onClick={() => window.print()}>Print</button>
            {summary.can_email && <button type="button" onClick={email}>Email it to me</button>}
          </div>
        </>
      )}
      {emailed && <p role="status" className="class-hint">Sent to your Google account's email address.</p>}
      {!summary.expired && <p className="class-hint">A new code leaves students who already joined signed in.</p>}
      {showStudents && (
        <ul className="class-students">
          {detail === null ? <li>Loading…</li> : detail.sessions.length === 0 ? <li>No one has joined yet.</li> : detail.sessions.map((s) => (
            <li key={s.id}>
              <span>{s.nickname ?? "No nickname"} <small>joined {new Date(s.joined_at).toLocaleTimeString()}</small></span>
              <button type="button" onClick={() => act(removeStudent(summary.id, s.id))}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="class-error">{error}</p>}
    </section>
  );
}

function Classes({ makePng }: { makePng: MakePng }) {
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
      {classes.map((c) => <ClassCard key={c.id} summary={c} onChanged={load} makePng={makePng} />)}
      {classes.length === 0 && <p>You have no classes yet. Make one to get a code for your students.</p>}
      <NewClassForm onCreated={load} />
    </>
  );
}

export default function TeacherApp({ makePng = qrPngBase64 }: { makePng?: MakePng }) {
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
            <Classes makePng={makePng} />
          </>
        )}
      </main>
    </div>
  );
}
