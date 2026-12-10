// The separate small lessons app (#1225): lessons.html loads this instead of the full app, so a
// lessons-only deployment ships none of the planet UI. The same LessonsApp mounts at /lessons
// inside the main bundle (main.tsx).

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import LessonsApp from "./LessonsApp";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LessonsApp />
  </StrictMode>,
);
