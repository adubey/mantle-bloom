import type { MessageKey } from "./i18n";

// The lessons the /lessons index offers (#1225). Add a lesson here and in LessonsApp's switch.

// `title` and `blurb` are message keys (locales/*.json), not text.
export interface LessonEntry {
  slug: string;
  title: MessageKey;
  blurb: MessageKey;
}

export const LESSONS: LessonEntry[] = [
  {
    slug: "sea-level",
    title: "lesson.seaLevel.title",
    blurb: "lesson.seaLevel.blurb",
  },
  {
    slug: "ice-sea",
    title: "lesson.iceSea.title",
    blurb: "lesson.iceSea.blurb",
  },
  {
    slug: "river",
    title: "lesson.river.title",
    blurb: "lesson.river.blurb",
  },
  {
    slug: "rain-shadow",
    title: "lesson.rain.title",
    blurb: "lesson.rain.blurb",
  },
  {
    slug: "glacier",
    title: "lesson.glacier.title",
    blurb: "lesson.glacier.blurb",
  },
  {
    slug: "water",
    title: "lesson.water.title",
    blurb: "lesson.water.blurb",
  },
  {
    slug: "watershed",
    title: "lesson.watershed.title",
    blurb: "lesson.watershed.blurb",
  },
  {
    slug: "melting",
    title: "lesson.melting.title",
    blurb: "lesson.melting.blurb",
  },
  {
    slug: "floating-crust",
    title: "lesson.crust.title",
    blurb: "lesson.crust.blurb",
  },
];

// The lesson slug in a page path, or null for the index. `/lessons` and `/lessons/` are the index.
// Anything else after `/lessons/` is returned as written (decoded when it can be), so a deeper
// path or a malformed escape reaches the "no such lesson" page instead of throwing.
export function lessonSlug(pathname: string): string | null {
  const rest = pathname.replace(/^\/lessons\/?/, "").replace(/\/+$/, "");
  if (rest === "") return null;
  try {
    return decodeURIComponent(rest);
  } catch {
    return rest;
  }
}
