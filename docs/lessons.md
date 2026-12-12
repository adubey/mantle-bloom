# Lessons: what they are, how they are built, and principles for new ones

The lessons at `/lessons` (`frontend/src/lessons/`, shell in #1225, set of lessons in #1188) are
standalone web pages that let a high-school student explore one idea by driving the real
Mantle-Bloom engine. The rest of this page says what every lesson must be, then how the words,
the warm-up and the prerendering are done. Hosting and the lesson API are in
[hosting.md](hosting.md#lesson-worlds).

## What every lesson must be

The requirements from #1225, which all lessons share one shell to meet:

1. **A standalone page on the engine.** A lesson is its own page (not a panel of the planet app) and
   shows the model's own results, not a drawing of them. The hosted app serves lessons from a small
   read-only lesson API on shared worlds (#1229), so a class does not need a live engine each.
2. **High-school accessible and wizard-like.** One thing at a time: a clear current step, Back and
   Next, and a short prompt per step. Next waits until the student has done the step's one thing.
3. **Understandable controls, not an overwhelming panel.** A few controls per step, each with a short
   name, an optional icon and a plain-words tooltip.
4. **Consistent, minimal and beautiful.** One design system across lessons: type, colour,
   spacing, chart style and map rendering come from the shell (`lessons.css`, `Wizard`, `Control`),
   not from each lesson.
5. **A shared learner output.** The pattern is predict, experiment, observe, explain, ending in a
   result card that shows the student's prediction beside the model's result. A lesson decides whether
   it scores the guess or only shows it side by side. Export (image, PDF, teacher collection) is out
   of scope for now.
6. **A place for the question box.** Tracked separately (#1226). The shell reserves room for it.

Three more requirements were added by the owner, and they shape how a lesson is written:

7. **Text is separate from the implementation.** What the student reads lives in
   language files, not in components, so a lesson can be translated or reworded without touching
   code (see [Where the words live](#where-the-words-live)).
8. **An introduction page where the simulation warms up.** The first screen is static: background
   reading, a reading list and a Start button. It needs no simulation result to show, so the engine
   (cold start about 4 s on Railway) wakes and the first results are fetched while the student reads
   (see [The introduction page](#the-introduction-page)).
9. **Prerender as much as possible, while the student steps.** Anything a later step will need is
   computed and drawn ahead of time, during earlier steps, so moving on never makes the student wait
   for the model (see [Warming up and prerendering](#warming-up-and-prerendering-while-the-student-steps)).

Where the code stands: requirements 1 to 5, 7 and 8 are met by the two lessons (sea level, river).
Requirement 6 waits on #1226. Requirement 9 is met by the river lesson, which keeps fetching its
six runs through the steps, and is a principle, not yet a shared helper, for the rest.

## Where the words live

Every sentence a student reads is in `frontend/src/lessons/locales/<language>.json`, one flat
`"key": "message"` file per language. Components call `t("river.step1.title")`, never a string
literal. `t` fills `{placeholders}` (`t("nav.stepOf", { n: 2, total: 5 })`), and a key that a
language lacks falls back to English, so a half-finished translation still runs.

Message rules:

- **A message is a whole sentence or phrase.** Never build a sentence from pieces in code,
  because word order differs between languages. Give a number or value its own `{placeholder}` and
  let the translator move it.
- **Numbers go through `formatNumber`**, so `50,000` becomes `50.000` where that is the habit.
  Signed heights such as `+100 m` are still formatted by `formatSigned`.
- **Light markup only:** `[text](https://…)` is a link that opens in a new tab, and `*Title*` is a
  book title in italics. Reading lists are messages (`seaLevel.intro.read1`), so a translated
  lesson can point to local textbooks. Anything else, HTML included, shows as plain text. Only
  `https` links work.
- **Data carries keys, not words.** A predicted-answer list holds `{ id, label: "river.prediction.mouth" }`.
  The lesson catalog holds `title` and `blurb` keys.
- **No words in pictures.** The server-drawn maps carry no text. A caption goes in a message or in the
  SVG chart through `t`.
- Error messages the student can see (`error.*`) are messages too.

Tests (`frontend/tests/lessonText.test.tsx`) enforce that every message is used by the code, that
every other language has exactly English's keys and placeholders, and that no message contains HTML.

### Adding a language

1. Copy `locales/en.json` to `locales/<tag>.json` (for example `es.json`) and translate the values.
   Keep every `{placeholder}` and every URL.
2. Import it in `i18n.ts` and add it to `CATALOGS`.
3. Open any lesson with `?lang=es`. Without the parameter the browser's language list decides, and
   `fr-CA` uses `fr` if only `fr` exists.

Not done yet: a language picker in the page, right-to-left layout, and the lessons' server-side
text (the lesson API sends none). The worked example data, such as the "400 metres" in the river
prompt, is inside the message, so a translator who changes the world must change it there too.

## Principles for a new lesson

These turn requirements 7 to 9 into rules for writing a lesson.

### Words
1. **Text is data.** Write the English into `en.json` first and the component second. If you
   catch yourself typing a sentence into a `.tsx` file, it belongs in the catalog.
2. **One idea per step, in the student's words.** The step's `title` is a short label and its
   `prompt` is one or two sentences saying what to do or notice.

### The introduction page
3. **Start loading the moment the introduction shows.** The lesson hook is created by the
   run, above the intro, so the engine wakes (about 4 s cold on Railway) while the student reads.
4. **Never hold Start back.** A student who clicks at once gets the lesson's own loading line
   ("Building the river…") on the stage, not a locked button. Reading time is a bonus, not a gate.
5. **The introduction gives background, not instructions.** One or two paragraphs on why the
   question matters, one sentence on what we do today, then a reading list.
6. **A failed warm-up shows on the intro with Try again.** It must not wait for the first step to surface it.
7. **A restart skips the introduction.** The server is awake and the student has read it.

### Warming up and prerendering while the student steps
Today the river lesson warms six runs behind its introduction and they keep arriving during the steps. The
sea-level lesson has one baseline request and no list. Warming the next step's inputs while the student reads
the current one (9) is the rule for new lessons, not yet a shared helper.

8. **Warm in the order the student will need things.** `WARM_CHANGES` lists the first step's values
   before the later ones. Put the baseline, which every comparison uses, first.
9. **Warm what the *next* step needs while the student reads *this* one.** The warm-up belongs to
   the lesson run, not to the intro, so it keeps going through the steps. A step that is
   slow to compute (a time series, a run per slider stop) should have its inputs requested one or
   two steps ahead.
10. **One request per value, whoever asks.** The warm-up and the slider share one cache and one
    in-flight map (`load` in `useRiverRun`), so a student who moves the slider to a value being warmed
    waits for that same request instead of starting another.
11. **Warm one at a time.** The hosted engine has one worker. Fetch the warm-up list in a queue so
    it never floods the worker. The student's own slider request is sent at once, not queued behind it.
12. **Never gate Next on warming.** `canContinue` depends on what the student *did*, not on what has
    arrived. If a result is not ready, the stage shows its loading state and the page stays usable.
13. **Never replace the picture with a blank while a result loads.** Keep the last drawn result
    on the stage, marked as updating, so it does not jump back.
14. **Warming is reads of a shared, read-only world.** It costs the same for every student and
    keeps no per-student server state (#1229), so a warm-up that is wasted, because the student left, costs nothing but a
    request. Stop it when the lesson unmounts (`alive`) and stop at the first error.
15. **Bound it.** Warm a fixed, small list (the river lesson has six runs). Do not warm values
    nobody is asked to visit, such as the raised-dome runs, which are fetched only if asked for.

### Controls and results
16. **A few controls per step**, each with a short name, an optional icon, and a plain-words
    tooltip that also opens on keyboard focus (`LessonSlider`).
17. **Predict, experiment, observe, explain.** Ask for a guess, let the student move the real
    model, then show the guess beside the model's answer. Say what the model leaves out.
18. **Say when a slider stands in for something slower or different** (ice melting, sinking over
    thousands of years). The result card is the place for it.
19. **Test the pure parts.** Put the numbers and shapes of a lesson in a `*Model.ts` file with
    unit tests, and keep the component for layout and words.
