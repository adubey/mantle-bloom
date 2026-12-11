// The lessons the /lessons index offers (#1225). Add a lesson here and in LessonsApp's switch.

export interface LessonEntry {
  slug: string;
  title: string;
  blurb: string;
}

export const LESSONS: LessonEntry[] = [
  {
    slug: "sea-level",
    title: "How does sea level move the shoreline?",
    blurb: "Raise and lower the sea on a real map of Earth and watch the coasts change.",
  },
  {
    slug: "river",
    title: "What does a river do when its outlet drops?",
    blurb: "Lower the height a river drains to and watch the cut travel upstream, over thousands of years.",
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
