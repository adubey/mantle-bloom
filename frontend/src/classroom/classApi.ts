// The teacher routes of backend/app/class_routes.py (#1236).

import { API_BASE } from "../api";

export interface ClassSummary {
  id: string;
  name: string;
  seat_cap: number;
  seats_used?: number;
  short_code: string;
  code_expires_at: string;
  joining_open: boolean;
  expires_at: string;
  expired: boolean;
  join_url: string;
  /** The server can mail this teacher their QR code (a provider key and a verified address exist). */
  can_email?: boolean;
}

export interface ClassStudent {
  id: string;
  nickname: string | null;
  joined_at: string;
}

export interface ClassDetail extends ClassSummary {
  sessions: ClassStudent[];
  audit: { at: string; event: string; detail: string | null }[];
}

/** The server's plain message for a refused request, not its JSON envelope. */
async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const resp = await fetch(`${API_BASE}${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!resp.ok) {
    let message = `${resp.status} ${resp.statusText}`;
    try {
      const detail = ((await resp.json()) as { detail?: unknown }).detail;
      if (typeof detail === "string") message = detail;
    } catch {
      // Keep the status line.
    }
    throw new Error(message);
  }
  return resp.json() as Promise<T>;
}

export const listClasses = () => request<{ classes: ClassSummary[] }>("/classes").then((r) => r.classes);
export const classDetail = (id: string) => request<ClassDetail>(`/classes/${id}`);
export const createClass = (name: string, seatCap: number) =>
  request<ClassSummary>("/classes", "POST", { name, seat_cap: seatCap });
export const rotateCode = (id: string) => request<ClassSummary>(`/classes/${id}/rotate-code`, "POST");
export const setJoining = (id: string, open: boolean) => request<ClassSummary>(`/classes/${id}/joining`, "POST", { open });
export const removeStudent = (id: string, sessionId: string) =>
  request<unknown>(`/classes/${id}/sessions/${sessionId}`, "DELETE");
export const emailQr = (id: string, pngBase64: string) =>
  request<{ sent: boolean }>(`/classes/${id}/email-qr`, "POST", { png_base64: pngBase64 });
export const closeClass = (id: string) => request<unknown>(`/classes/${id}`, "DELETE");

/** A short code as typed on a phone: "ABC DEF", so it is easier to read off a board. */
export function spacedCode(code: string): string {
  return code.length > 3 ? `${code.slice(0, 3)} ${code.slice(3)}` : code;
}

// Student side: no account, a device cookie set by the server.
export interface JoinedClass {
  class: string;
  nickname: string | null;
}

export const joinClass = (credential: string, nickname: string) =>
  request<JoinedClass>("/class/join", "POST", { credential, nickname: nickname.trim() || null });
export const currentClass = () => request<JoinedClass>("/class/session");

/** The class link's token, or null when the page was opened without one. */
export function linkToken(search: string): string | null {
  return new URLSearchParams(search).get("c") || null;
}
