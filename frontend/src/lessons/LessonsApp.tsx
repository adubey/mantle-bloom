// The lessons front end (#1225): an index and one page per lesson, all in the lesson design
// system. Mounted at /lessons by main.tsx and, as its own small bundle, by lessons.html.

import { lazy, Suspense } from "react";
import { t } from "./i18n";
import { LESSONS, lessonSlug } from "./lessonCatalog";
import "./lessons.css";

const SeaLevelLesson = lazy(() => import("./seaLevel/SeaLevelLesson"));
const IceSeaLesson = lazy(() => import("./iceSea/IceSeaLesson"));
const RiverLesson = lazy(() => import("./river/RiverLesson"));
const RainShadowLesson = lazy(() => import("./rainShadow/RainShadowLesson"));
const GlacierLesson = lazy(() => import("./glacier/GlacierLesson"));
const WaterLesson = lazy(() => import("./water/WaterLesson"));
const WatershedLesson = lazy(() => import("./watershed/WatershedLesson"));
const FloatingCrustLesson = lazy(() => import("./floatingCrust/FloatingCrustLesson"));
const MeltingLesson = lazy(() => import("./melting/MeltingLesson"));

function Index() {
  return (
    <main className="lesson-index">
      <h1>{t("index.title")}</h1>
      <p>{t("index.intro")}</p>
      <ul className="lesson-list">
        {LESSONS.map((lesson) => (
          <li key={lesson.slug}>
            <a href={`/lessons/${lesson.slug}`}>
              {t(lesson.title)}
              <span>{t(lesson.blurb)}</span>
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
      <Suspense fallback={<p className="lesson-index" role="status">{t("app.loading")}</p>}>
        {slug === "sea-level" ? <SeaLevelLesson /> :
          slug === "ice-sea" ? <IceSeaLesson /> :
          slug === "river" ? <RiverLesson /> :
          slug === "rain-shadow" ? <RainShadowLesson /> :
          slug === "glacier" ? <GlacierLesson /> :
          slug === "water" ? <WaterLesson /> :
          slug === "watershed" ? <WatershedLesson /> :
          slug === "melting" ? <MeltingLesson /> :
          slug === "floating-crust" ? <FloatingCrustLesson /> :
          slug === null ? <Index /> : (
          <main className="lesson-index"><p>{t("app.noSuchLesson", { slug })}</p><a href="/lessons">{t("nav.allLessons")}</a></main>
        )}
      </Suspense>
    </div>
  );
}
