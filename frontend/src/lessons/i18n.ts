// The words of the lessons live in locales/<language>.json, not in the components (#1225), so a
// translator edits one JSON file and never touches code. `t(key, params)` looks a message up by key
// and fills its {placeholders}. A language with a missing key falls back to English, so a half-done
// translation still works. See docs/lessons-text.md for how to add a language.

import en from "./locales/en.json";

export type MessageKey = keyof typeof en;
type Catalog = Record<string, string>;

// Add a language here (and its file in locales/). Keys are BCP 47 primary tags: "en", "es", "fr".
const CATALOGS: Record<string, Catalog> = { en };
const FALLBACK = "en";

// The language of this page: ?lang=xx, then the browser's, then English. A language we have no file for
// is skipped, so "fr-CA" with only "fr" shipped gives French.
export function pickLanguage(requested: readonly string[], available: readonly string[] = Object.keys(CATALOGS)): string {
  for (const tag of requested) {
    const primary = tag.toLowerCase().split("-")[0];
    if (available.includes(primary)) return primary;
  }
  return FALLBACK;
}

function detectLanguage(): string {
  if (typeof window === "undefined") return FALLBACK;
  const asked = new URLSearchParams(window.location.search).get("lang");
  return pickLanguage([...(asked ? [asked] : []), ...(window.navigator?.languages ?? [])]);
}

let language = detectLanguage();

// For tests and a future language picker. Unknown languages are ignored.
export function setLanguage(tag: string): void {
  language = pickLanguage([tag]);
  if (typeof document !== "undefined") document.documentElement.lang = language;
}

// Test hook: add or replace a language's messages.
export function registerLanguage(tag: string, catalog: Catalog): void {
  CATALOGS[tag] = catalog;
}

export function fill(message: string, params: Record<string, string | number> = {}): string {
  return message.replace(/\{(\w+)\}/g, (whole, name: string) => (name in params ? String(params[name]) : whole));
}

export function t(key: MessageKey, params?: Record<string, string | number>): string {
  const message = CATALOGS[language]?.[key] ?? CATALOGS[FALLBACK][key];
  return fill(message, params);
}

// Numbers in the reader's own format ("1,000" or "1.000" or "1 000").
export function formatNumber(value: number, fractionDigits = 0, minFractionDigits = fractionDigits): string {
  return value.toLocaleString(language, { minimumFractionDigits: minFractionDigits, maximumFractionDigits: fractionDigits });
}
