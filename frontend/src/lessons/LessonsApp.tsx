// The lessons front end (#1225): an index and one page per lesson, all in the lesson design
// system. Mounted at /lessons by main.tsx and, as its own small bundle, by lessons.html.

import { lazy, Suspense } from "react";
import { LESSONS, lessonSlug } from "./lessonCatalog";
import "./lessons.css";

const SeaLevelLesson = lazy(() => import("./seaLevel/SeaLevelLesson"));
const RiverLesson = lazy(() => import("./river/RiverLesson"));

function Index() {
  return (
    <main className="lesson-index">
      <h1>Lessons</h1>
      <p>Pick one. Each takes a few minutes and moves one step at a time.</p>
      <ul className="lesson-list">
        {LESSONS.map((lesson) => (
          <li key={lesson.slug}>
            <a href={`/lessons/${lesson.slug}`}>
              {lesson.title}
              <span>{lesson.blurb}</span>
            </a>
          </li>
        ))}
      </ul>
    </main>
  );
}

export default function LessonsApp({ pathname = window.location.pathname }: { pathname?: string }) {
  const slug = lessonSlug(pathname);
  return (
    <div className="lesson-app">
      <Suspense fallback={<p className="lesson-index" role="status">Loading…</p>}>
        {slug === "sea-level" ? <SeaLevelLesson /> : slug === "river" ? <RiverLesson /> : slug === null ? <Index /> : (
          <main className="lesson-index"><p>There is no lesson called "{slug}".</p><a href="/lessons">All lessons</a></main>
        )}
      </Suspense>
    </div>
  );
}
