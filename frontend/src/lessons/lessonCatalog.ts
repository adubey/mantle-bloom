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
];

// The lesson slug in a page path, or null for the index. `/lessons` and `/lessons/` are the index.
export function lessonSlug(pathname: string): string | null {
  const match = /^\/lessons\/([^/]+)\/?$/.exec(pathname);
  return match ? decodeURIComponent(match[1]) : null;
}
