import "./domSetup";
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it, mock } from "node:test";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { linkToken, spacedCode } from "../src/classroom/classApi";
import JoinApp from "../src/classroom/JoinApp";
import { qrPath, qrSvgFile } from "../src/classroom/qr";
import TeacherApp from "../src/classroom/TeacherApp";

afterEach(() => { cleanup(); mock.restoreAll(); });

const CLASS = {
  id: "c1", name: "Period 3", seat_cap: 30, seats_used: 2, short_code: "ABCDEF",
  code_expires_at: "2030-01-01T00:00:00+00:00", joining_open: true, expires_at: "2031-01-01T00:00:00+00:00",
  join_url: "https://bloom.example/join?c=tok", expired: false,
};

function serve(session: object, routes: Record<string, unknown> = {}) {
  const calls: string[] = [];
  const fake = async (input: RequestInfo | URL, init?: RequestInit) => {
    const path = new URL(String(input), "http://x").pathname;
    const key = `${init?.method ?? "GET"} ${path}`;
    calls.push(key);
    const body = key.includes("/auth/session") ? session : routes[key];
    if (body instanceof Error) throw body;
    if (body instanceof Response || body instanceof Promise) return body;
    if (body === undefined) return new Response(JSON.stringify({ detail: "A teacher account is required" }), { status: 403 });
    return new Response(JSON.stringify(body), { status: 200 });
  };
  mock.method(globalThis, "fetch", fake);
  return calls;
}

describe("teacher page", () => {
  beforeEach(() => { Object.defineProperty(navigator, "clipboard", { value: { writeText: async () => {} }, configurable: true }); });

  it("spaces a code for reading off a board", () => {
    assert.equal(spacedCode("ABCDEF"), "ABC DEF");
    assert.equal(spacedCode("AB"), "AB");
  });

  it("asks a signed-out visitor to sign in with Google", async () => {
    serve({ admin: false, local: false, login: null, login_available: true, user: null });
    render(<TeacherApp />);
    const link = await screen.findByRole("link", { name: "Sign in with Google" });
    assert.match(link.getAttribute("href") ?? "", /\/auth\/google\?next=\/teacher$/);
  });

  it("shows a teacher's class with its code, seats and link", async () => {
    serve(
      { admin: false, local: false, login: null, login_available: true, user: { name: "Ada", provider: "google" } },
      { "GET /classes": { classes: [CLASS] } },
    );
    render(<TeacherApp />);
    assert.ok(await screen.findByText("ABC DEF"));
    assert.ok(screen.getByText("2 of 30 seats"));
    assert.equal((screen.getByLabelText("Join link") as HTMLInputElement).value, CLASS.join_url);
  });

  async function openQr(available: boolean, response?: Response | Promise<Response> | Error) {
    const calls = serve(
      { email_available: available, user: { name: "Ada", provider: "google" } },
      { "GET /classes": { classes: [CLASS] }, "POST /classes/c1/email-qr": response },
    );
    render(<TeacherApp />);
    fireEvent.click(await screen.findByRole("button", { name: "Show QR code" }));
    return calls;
  }

  it("keeps print and download without a mail service", async () => {
    await openQr(false);
    assert.ok(screen.getByText("Print"));
    assert.ok(screen.getByText("Download QR code"));
    assert.equal(screen.queryByText("Email me the QR"), null);
  });

  it("disables duplicate sends and reports submission", async () => {
    let finish!: (response: Response) => void;
    const calls = await openQr(true, new Promise<Response>((resolve) => { finish = resolve; }));
    fireEvent.click(screen.getByText("Email me the QR"));
    const pending = await screen.findByText("Sending…");
    assert.ok((pending as HTMLButtonElement).disabled);
    fireEvent.click(screen.getByText("Hide QR code"));
    fireEvent.click(screen.getByText("Show QR code"));
    assert.ok((screen.getByText("Sending…") as HTMLButtonElement).disabled);
    fireEvent.click(screen.getByText("Sending…"));
    finish(new Response(JSON.stringify({ status: "submitted" }), { status: 202 }));
    assert.ok(await screen.findByText(/Email submitted/));
    assert.equal(calls.filter((key) => key === "POST /classes/c1/email-qr").length, 1);
  });

  it("suggests checking the inbox if the connection drops", async () => {
    await openQr(true, new TypeError("network error"));
    fireEvent.click(screen.getByText("Email me the QR"));
    assert.match((await screen.findByRole("alert")).textContent ?? "", /Check your inbox/);
  });

  it("warns about possible delivery after a gateway timeout", async () => {
    await openQr(true, new Response("Gateway Timeout", { status: 504 }));
    fireEvent.click(screen.getByText("Email me the QR"));
    assert.match((await screen.findByRole("alert")).textContent ?? "", /Check your inbox/);
  });

  for (const status of [401, 403]) it("offers a fresh Google login for status " + status, async () => {
    await openQr(true, new Response(JSON.stringify({
      code: status === 403 ? "google_sign_in_required" : undefined, detail: "Please sign in again.",
    }), { status }));
    fireEvent.click(screen.getByText("Email me the QR"));
    const link = await screen.findByRole("link", { name: "Sign in with Google" });
    assert.match(link.getAttribute("href") ?? "", /\/auth\/google\?next=\/teacher$/);
  });

  it("reports uncertain delivery without losing the QR actions", async () => {
    await openQr(true, new Response(JSON.stringify({ code: "email_service", detail: "Check your inbox before retrying." }), { status: 502 }));
    fireEvent.click(screen.getByText("Email me the QR"));
    assert.match((await screen.findByRole("alert")).textContent ?? "", /Check your inbox/);
    assert.ok(screen.getByText("Email me the QR"));
    assert.ok(screen.getByText("Download QR code"));
  });

  it("says when the short code has expired", async () => {
    serve(
      { admin: false, local: false, login: null, login_available: true, user: { name: "Ada", provider: "google" } },
      { "GET /classes": { classes: [{ ...CLASS, code_expires_at: "2020-01-01T00:00:00+00:00" }] } },
    );
    render(<TeacherApp />);
    assert.ok(await screen.findByText("Code expired"));
    assert.equal(screen.queryByText("ABC DEF"), null);
  });

  it("marks an ended class and offers only to close it", async () => {
    serve(
      { admin: false, local: false, login: null, login_available: true, user: { name: "Ada", provider: "google" } },
      { "GET /classes": { classes: [{ ...CLASS, expired: true }] } },
    );
    render(<TeacherApp />);
    assert.ok(await screen.findByText("Class ended"));
    assert.equal(screen.queryByRole("button", { name: "New code" }), null);
    assert.equal(screen.queryByLabelText("Join link"), null);
    assert.ok(screen.getByRole("button", { name: "Close class" }));
  });

  it("rotates the code and reloads the list", async () => {
    const calls = serve(
      { admin: false, local: false, login: null, login_available: true, user: { name: "Ada", provider: "google" } },
      { "GET /classes": { classes: [CLASS] }, "POST /classes/c1/rotate-code": CLASS },
    );
    render(<TeacherApp />);
    fireEvent.click(await screen.findByRole("button", { name: "New code" }));
    await waitFor(() => assert.ok(calls.includes("POST /classes/c1/rotate-code")));
    await waitFor(() => assert.equal(calls.filter((c) => c === "GET /classes").length, 2));
  });

  it("shows the server's message when a request is refused", async () => {
    serve({ admin: true, local: false, login: "owner", login_available: true, user: { name: "Owner", provider: "github" } });
    render(<TeacherApp />);
    assert.equal((await screen.findByRole("alert")).textContent, "A teacher account is required");
  });
});

describe("student join page", () => {
  const joined = { class: "Period 3", nickname: "Sam" };

  it("reads the class token from the link", () => {
    assert.equal(linkToken("?c=abc_-1"), "abc_-1");
    assert.equal(linkToken(""), null);
    assert.equal(linkToken("?c="), null);
  });

  it("joins with a typed code and a nickname, then says so", async () => {
    const sent: unknown[] = [];
    mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = new URL(String(input), "http://x").pathname;
      if (path === "/class/session") return new Response("{}", { status: 401 });
      sent.push(JSON.parse(String(init?.body)));
      return new Response(JSON.stringify(joined), { status: 200 });
    });
    render(<JoinApp search="" />);
    fireEvent.change(await screen.findByLabelText("Class code"), { target: { value: "abc def" } });
    fireEvent.change(screen.getByLabelText(/nickname/), { target: { value: "Sam" } });
    fireEvent.click(screen.getByRole("button", { name: "Join" }));
    assert.ok(await screen.findByText("You're in Period 3"));
    assert.deepEqual(sent, [{ credential: "abc def", nickname: "Sam" }]);
  });

  it("uses the link's token and asks for no code", async () => {
    const sent: unknown[] = [];
    mock.method(globalThis, "fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      if (new URL(String(input), "http://x").pathname === "/class/session") return new Response("{}", { status: 401 });
      sent.push(JSON.parse(String(init?.body)));
      return new Response(JSON.stringify(joined), { status: 200 });
    });
    render(<JoinApp search="?c=tok123" />);
    assert.equal(screen.queryByLabelText("Class code"), null);
    fireEvent.click(await screen.findByRole("button", { name: "Join" }));
    await screen.findByText("You're in Period 3");
    assert.deepEqual(sent, [{ credential: "tok123", nickname: null }]);
  });

  it("shows the server's refusal", async () => {
    mock.method(globalThis, "fetch", async (input: RequestInfo | URL) => {
      if (new URL(String(input), "http://x").pathname === "/class/session") return new Response("{}", { status: 401 });
      return new Response(JSON.stringify({ detail: "this class is full (30 seats); ask your teacher" }), { status: 409 });
    });
    render(<JoinApp search="?c=tok" />);
    fireEvent.click(await screen.findByRole("button", { name: "Join" }));
    assert.match((await screen.findByRole("alert")).textContent ?? "", /class is full/);
  });

  it("lets a device that already joined use another class's link", async () => {
    mock.method(globalThis, "fetch", async () => new Response(JSON.stringify(joined), { status: 200 }));
    render(<JoinApp search="?c=other-class" />);
    assert.ok(await screen.findByRole("button", { name: "Join" }));
    assert.equal(screen.queryByText("You're in Period 3"), null);
  });

  it("does not ask a device that already joined", async () => {
    mock.method(globalThis, "fetch", async () => new Response(JSON.stringify(joined), { status: 200 }));
    render(<JoinApp search="" />);
    assert.ok(await screen.findByText("You're in Period 3"));
    assert.equal(screen.queryByRole("button", { name: "Join" }), null);
  });
});

describe("QR code", () => {
  it("encodes a join link as square path data inside a quiet zone", () => {
    const qr = qrPath("https://bloom.example/join?c=abcdefghijklmnopqrstuvwxyz0123456789");
    assert.ok(qr);
    assert.ok(qr.path.startsWith("M"));
    assert.ok(qr.size >= 21 + 8);
    assert.match(qrSvgFile("https://bloom.example/join?c=x") ?? "", /^<svg [^>]*viewBox="0 0 \d+ \d+"/);
  });

  it("refuses text too long for any QR code", () => {
    assert.equal(qrPath("x".repeat(5000)), null);
  });
});
