---
name: lesson-creation
description: Create or revise a Mantle-Bloom student lesson (a wizard page under /lessons that drives the engine). Use when asked to add, write, translate, review or change a lesson, its introduction, its text or its warm-up.
---

# Create a Mantle-Bloom lesson

A lesson is a standalone, high-school-level wizard page on the real engine. What every lesson
must be is in [docs/lessons.md](../../../docs/lessons.md#what-every-lesson-is); this skill is the
procedure and the rules for writing one. The shell is `frontend/src/lessons/`; the two existing
lessons (`seaLevel/`, `river/`) are the worked examples.

## 1. Start the work

- A lesson usually has its own GitHub issue.
- Write down the one idea the lesson teaches and the one prediction the student makes.
- Keep it cheap to host. The lesson's data is read-only and per-student state is a number in the browser, so
  the hosted worker can sleep. End the lesson with a Done button and after ten idle minutes
  (`useIdleTimeout`, `Ended`).
- Pick the engine access: a read-only route on a shared lesson world
  ([hosting.md](../../../docs/hosting.md#lesson-worlds)), so no per-student state is kept on the
  server (#1229). A lesson that loads a save, rather than building its world from a fixed seed as `river` does,
  adds the step of putting that save on the volume by hand; saves never go in git.
- Backend: a route in `backend/app/lesson_routes.py` with snapped, clamped parameters
  (`lesson_params.py`, which must not import numpy or the simulation), a world loader in
  `lesson_store.py`, and tests in `backend/unit_tests/`. Railway's front process proxies only the lesson
  routes it lists, so also register the route in `backend/app/hosted.py` (`/public/lessons/<slug>`, and
  `/classroom/lessons/<slug>` if only joined classes may use it), validated through `lesson_params` and
  rate-limited like the existing ones. Access rules are in [hosting.md](../../../docs/hosting.md#classroom-access).
- Frontend: a folder `frontend/src/lessons/<slug>/` with `<Slug>Lesson.tsx`, `<slug>Model.ts` (pure
  numbers and shapes, unit-tested), a `use<Slug>` data hook, and an `Intro.tsx` wrapper over the
  shared `IntroScreen`. Register it in `lessonCatalog.ts` and in `LessonsApp`'s switch.

## 2. Write the introduction page

The introduction is the first screen and is static: it needs no simulation result to show.

- **A brief overview of the earth science.** One or two short paragraphs on the principle the lesson
  is about and why it matters, then one broad sentence on what the student will look at today ("we're going to drop the land at a
  river's mouth and watch how the river answers"). Give background and, if one fits, a teaser. Do not
  list the steps or give away the result, and do not force a teaser in. The
  project owner writes or approves this text, so draft it in the issue first.
- **Further reading.** A short list of free, open sources, each a real link checked to load, in the
  messages `<slug>.intro.read1…`. Prefer open textbooks (Earle, *Physical Geology*; Ritter, *The Physical
  Environment*; Neser, *Introduction to Earth Science*). Say the chapter and section.
- **Start loading the moment it shows.** The data hook is created by the run, above the intro, so the engine
  wakes (about 4 s cold on Railway) while the student reads.
- **Never hold Start back.** A student who clicks at once sees the lesson's own loading line on the
  stage, not a locked button.
- **A failed first request shows on the intro with Try again** while the intro is open. A student who
  pressed Start before it settled sees the failure on the stage, with Try again there too.

## 3. Write the words for a high-school student

All text lives in `frontend/src/lessons/locales/en.json`. Write the English there first, then the
component. See [Where the words live](../../../docs/lessons.md#where-the-words-live) for the key,
placeholder, number and markup rules.

- **Write for a 15-year-old who has not met the idea.** Short sentences. Everyday words first; a
  technical term the first time it is needed, with its meaning beside it (for example "base level, the
  height the river flows into"). No term the lesson does not use.
- **One idea per step.** The `title` is a short label. The `prompt` is one or two sentences saying what to do
  or notice.
- **Use a size a student can picture.** "About as high as a 30-storey building" beats a bare number.
  Give units, and say "model years" when the time is the model's.
- **Say plainly what the model leaves out** and when a slider stands in for something slower or
  different (ice melting, ground sinking over thousands of years). The result card is the place.
- **No jargon in controls.** A short name, an optional icon, and a tooltip in plain words.
- **Whole sentences as messages**, never fragments joined in code, so a translator can reorder.

### Nothing on the page may confuse a student

Before the lesson is done, read every message and look at every image as a student would, at
the size the page shows them, and fix or remove anything that:

- uses a word, symbol or unit the lesson has not explained, or a word with another everyday meaning
  in this setting ("wave" for a change that spreads along a river, when the lesson also has water;
  "tick" for a model step);
- describes something that is not on screen (a label, ring, colour or control that was
  changed or removed; check every prompt against the current page);
- is a schematic where a rendered image of the real model would be recognizable. Prefer the engine's
  own renders, as `/range` provides, and put a chart next to the map with the same colours for the same things;
- has a colour, legend entry or axis that is not explained next to the picture, or two things with the same colour;
- draws one thing in different colours along its length, or draws it differently on the map and the chart
  (a river that is yellow, then red, then blue, then red again; red on the chart where the map shows sea);
- makes the physics look wrong: a river that seems to flow uphill, a profile that changes with no cause.
  Show the real thing and explain it (for example sediment settling) or fix it;
- shows a layer that hides what the student needs to see. Make it a legend toggle, off by default;
- starts from a state that hides the idea. Choose a world and start where the effect is easiest to
  see (land high enough that lowering the sea cuts a waterfall, a river that starts on the mountain,
  no lake sitting on the river you follow);
- jumps back: the slider value or the picture resets to the baseline when the student moves it, goes
  Next or goes Back. Keep the last value the student set;
- labels a time or scale that does not match the data (an axis that says 240,000 years when the run is a million);
- shows a number that looks like a measurement when it is a model value (say it is the model's);
- is a map or chart whose axes, direction (north up, downhill left to right) or scale are unclear;
- hides what the student should do next, or lets Next go on before the step's task is done;
- disagrees with another message (a prompt saying "400 metres" where the stage shows another number).

Have at least one real reader try the lesson without instruction when it can be arranged, and
note what they stumbled on in the PR.

## 4. Warm up and prerender while the student steps

Requirement 9 in [docs/lessons.md](../../../docs/lessons.md#what-every-lesson-is). Prerender as much as
possible, so a step never waits for the model.

- **Warm in the order the student will need things.** List the first step's values before the later
  ones, and the baseline, which every comparison uses, first (`WARM_CHANGES` in `useRiverRun`).
- **Warm what the next step needs while the student reads this one.** The warm-up belongs to the lesson
  run, not to the introduction, so it keeps going through the steps. Request the inputs of a slow
  step (a time series, a run per slider stop) one or two steps ahead.
- **One request per value, whoever asks.** The warm-up and the control share one cache and one
  in-flight map (`load` in `useRiverRun`), so a student who moves a slider to a value that is being
  warmed waits for that request instead of starting another.
- **Warm one at a time.** The hosted engine has one worker. Queue the warm-up so it never floods the worker.
  The student's own request is sent at once, not queued behind it.
- **Never gate Next on warming.** Background warming never blocks Next. `canContinue` depends on what the student did, and a step
  that asks the student to look at a result may wait for that result to arrive, so Next never moves on
  while the stage still shows the previous one. If a result is not ready, the stage shows its loading
  state and the page stays usable.
- **Never replace the picture with a blank while a result loads.** Keep the last drawn result on the
  stage, marked as updating.
- **Warming is reads of a shared, read-only world**, so a warm-up the student never uses costs only a
  request. Stop it when the lesson unmounts and stop at the first error.
- **Bound it.** Warm a fixed, small list. Do not warm values nobody is asked to visit.

## 5. Steps, controls and result

- Use the wizard in `Wizard.tsx`: one step at a time, Back and Next, Next held until the step's task is done.
- A few controls per step, through `LessonSlider` (short name, optional icon, tooltip that also opens on
  keyboard focus). Do not add a panel of everything.
- Predict, experiment, observe, explain. Ask for a guess, let the student move the real model, then
  show the guess beside the model's answer. A lesson decides whether to score the guess.
- **Free exploration at the end.** After the comparison, give the student a free-exploration step
  (or open the controls on the final step) where they can try their own inputs—such as drawing
  their own mountain-range profile and changing temperature themselves—backed by the real engine.
- Put the lesson's numbers and shapes in `<slug>Model.ts` with unit tests; the component is for layout and words.
- A question box (#1226) is planned; the shell has no slot for it yet beyond the side `aside` area.

## Lessons that store a world

A lesson may load a save, or ship numbers and pictures made from one (the sea-level and water lessons do). Anything
stored like that must be rebuilt by one command, so it cannot be left behind when the Earth ETOPO map changes:

```bash
python3 bin/compute_budget.py check --run sim --gb 3
backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --new-etopo   # after changing the ETOPO URLs
```

- Add a new lesson's stored world, dataset and pictures to
  [`regenerate_lesson_worlds.py`](../../../bin/debug/regenerate_lesson_worlds.py) in the same pull request, with its
  generation settings written there; never depend on a save only your machine has.
- Prefer building a lesson's world in memory from a fixed seed (the river, glacier and rain lessons do). Then there
  is nothing to rebuild.
- A stepped world is pinned by seed, step count and save checksum, and the sites a person approved are committed
  (the melting lesson's `analysis/issue1219/approved_sites.json`), so a rebuild that drifts installs nothing.
- A stepped world is pinned by seed, step count and save checksum, and the sites a person approved are committed
  (the melting lesson's `analysis/issue1219/approved_sites.json`), so a rebuild that drifts installs nothing.
- After rebuilding, run the lesson's tests and reread its text: numbers quoted in words may have moved.

## 6. Check it

- `cd frontend && npm test` (the catalog tests fail on a message the code does not use, or on a language
  that differs from English in keys or placeholders), `npm run lint`, `npm run build`, `npx knip`.
- Run the page against a local backend with the lesson's save, go through every step, and read the whole
  page once as the student (section 3).
- Follow [`pre-push-check`](../pre-push-check/SKILL.md), then open the PR. Update
  [hosting.md](../../../docs/hosting.md#lesson-worlds) if the lesson needs a save,
  [api-reference.md](../../../docs/api-reference.md#lesson-routes) for the new route, and
  [docs/lessons.md](../../../docs/lessons.md) if it changes what every lesson is.
