# Lessons: what they are and how their text is kept

The lessons at `/lessons` (`frontend/src/lessons/`, shell in #1225, set of lessons in #1188) are
standalone web pages that let a high-school student explore one idea by driving the real
Mantle-Bloom engine. The rest of this page says what every lesson must be, then how the words
are kept and translated. The steps and rules for writing a lesson, including its introduction, warm-up and
prerendering, are in the [`lesson-creation` skill](../.agents/skills/lesson-creation/SKILL.md). Hosting and the lesson API are in
[hosting.md](hosting.md#lesson-worlds).

## What every lesson is

Every lesson meets these requirements (#1225), and the shared shell is what makes that cheap:

1. **A standalone page on the engine.** A lesson is its own page, not a panel of the planet app, and it
   shows the model's own results, not a drawing of them. The hosted app serves lessons from a
   read-only lesson API on shared worlds (#1229), so a class does not need a live engine each.
2. **High-school accessible and wizard-like.** Every word and image is written for a high-school student, and nothing on the page can confuse one. One thing at a time: a clear current step, Back and
   Next, and a short prompt per step. Next waits until the student has done the step's one thing.
3. **Understandable controls.** A few controls per step, each with a short name, an optional icon and a
   plain-words tooltip.
4. **One design system.** Type, colour, spacing, chart style and map rendering come from the shell
   (`lessons.css`, `Wizard`, `Control`), not from each lesson.
5. **A shared learner output.** Predict, experiment, observe, explain, ending in a result card that
   shows the student's prediction beside the model's result. Each lesson decides whether it scores
   the guess or only shows it side by side. Export (image, PDF, teacher collection) is out of scope.
6. **A question box** (#1226) where students can ask about the simulation. It is planned; the shell has no slot for it yet beyond the side `aside` area.
7. **Text separate from implementation.** What the student reads lives in language files, not in
   components, so a lesson can be translated or reworded without touching code
   ([Where the words live](#where-the-words-live)).
8. **An introduction page where the simulation warms up.** The first screen is static: a brief overview of the
   earth science behind the lesson, a reading list for going further, and a Start button. It needs no simulation result to show, so the engine (about 4 s
   to start cold on Railway) wakes and the first results are fetched while the student reads
   ([the lesson-creation skill](../.agents/skills/lesson-creation/SKILL.md#2-write-the-introduction-page)).
9. **Prerendering as much as possible while the student steps.** What a later step needs is
   computed and drawn during earlier steps, so moving on does not make the student wait for the model
   ([the lesson-creation skill](../.agents/skills/lesson-creation/SKILL.md#4-warm-up-and-prerender-while-the-student-steps)).
10. **A free exploration step.** After the result card, let the student test their own ideas on the
    real engine without the guided target—for example, sketching their own mountain-range profile
    and adjusting temperature or other controls themselves.

## Prepared engine scenarios

Most lessons ask the engine for each answer. A lesson may instead serve **prepared engine scenarios**: a fixed
set of settings the engine ran offline, whose results are committed to the repository and read back without a
simulation. The water lesson ("Where the water is", #1220) is the first. It needs a world that has been
climate-balanced for each setting, which takes about twenty seconds and a gigabyte of memory per setting on
the real Earth, so it is not run per request.

The package workflow regenerates prepared lesson data and runs the lesson tests before building a release.
Routine pull request and scheduled test runs skip lesson tests and data checks. To perform the release check
locally, run `./bin/release_lesson_check.sh`; it uses temporary save and cache directories, regenerates the
datasets and pictures in the checkout, then runs the backend and frontend lesson suites. The read-only
`python3 bin/check_lesson_data.py` command remains available as a quick local diagnostic.

A prepared lesson is still the model's own result, and it keeps these limits:

- **The settings are the prepared stops.** The slider snaps to a stop (`lesson_params.snap_water_sunlight`: five
  sunlight changes, -4 to +4 percent) and nothing between two stops is interpolated or invented. Free exploration
  is exploration of those stops, and the last step says so.
- **The planet is settled before it is measured.** The lesson's source save has had its lakes and ice run to a
  steady state (`hydroclimate/settle.py`, `bin/debug/settle_water_world.py`), so a reservoir that still reads
  "filling" or "draining" is the model's answer to the changed sunlight, not a world that never reached rest.
  The bed is held fixed, so this is Earth as the model settles it. The settled save is kept in B2 under a pinned name and SHA-256.
- **Every number carries its provenance.** The dataset (`backend/app/data/water_lesson.json`) records the engine
  Git revision, the preparation date, the source save's name and SHA-256, the settings, and how many climate
  passes each stop needed. The result card shows the revision and date. The revision is the commit the dataset was
  built at, which for a dataset built on a pull request's branch is a branch commit that a squash merge drops; the
  engine-input fingerprint, not the revision, is what says whether the dataset is current.
- **Quotients are only calculated where the model supports them.** Each reservoir row has a status; a row
  that is still filling or draining, empty or without an outflow shows the reason and no time. The page never
  fills a gap with a textbook figure.
- **It is produced, verified and refreshed offline.** `bin/debug/build_water_lesson.py --build` writes the dataset
  from a clean checkout and refuses to write one that missed its fixed rules. `--verify` rebuilds it and compares
  numbers to a relative tolerance of 1e-9; that proves the file reproduces, not that the physics is right (the
  ledger-closure and atmosphere-budget tests in `test_reservoirs.py` and `test_reservoir_run.py` do that).
- **One command refreshes every stored lesson world.** [Versioned Earth inputs](#versioned-earth-inputs)
  keep water, ice and sea-level independent. The same command generates and settles the made-up
  planet and rebuilds the melting lesson against its approved sites.
- **Release checks the engine inputs.** Each water dataset tracks the files in `lesson_water.FINGERPRINT_MANIFEST`.
  A changed fingerprint requires independent verification or a rebuild for each affected planet.
  This fingerprint covers the scenario engine. It excludes the preparation command
  `settle_water_world.py`. If that script changes, explicitly rebuild `--only made_up`
  to apply the new preparation. The Earth pin retains its historical settlement.
  The manifest is held to the files a scenario run executes and the ones the hydroclimate modules import. It does
  not watch a constant that no scenario calls in a module only the world-loading files import, nor library or
  toolchain versions: `--verify` is a manual check (run it after a numpy, scipy or Rust toolchain upgrade), and it
  compares numbers to 1e-9 but formatted text in the notes exactly. The staleness test profiles a small generated
  world, so a branch only the real Earth save takes while loading (a legacy-save migration, say) is covered by
  `--verify` alone.
- **It is read with the standard library.** `lesson_water.py` and `lesson_params.py` import no numpy, so the
  hosted public process answers without waking the worker.
- **The planet is drawn from a prepared map.** The same dataset file carries a `map` block, written by
  `lesson_water_map.py` from the settled world's own hydrology result (builder only: it needs numpy and scipy) and
  checked by `lesson_water_map_format.py` (standard library). It is a half-degree class raster (ocean, land, ice, one
  class per lake, in alternating class and run-length pairs per row), a table of the 250 largest lakes and the ice and
  ocean totals, and the 30 largest rivers as edge lists in tenths of a degree. The coastline is not stored: the page
  draws it where the raster passes from ocean to land. The map is about 84 KB (27 KB gzip), against a budget of 400 KB.
  `GET /public/lessons/water/map?planet=` serves it from both entry points, with the numbers route's limiter and
  headers. The only thing that changes across the five stops is each river's discharge (`river_flow_m3_s`): the stops
  run two years from one settled world, so lake and ice extents do not change between them, and the page says so.
  Lakes and ice reconcile with the baseline rows within 2% (`lesson_water_map.reconcile`, checked at build time and by
  a test). The dataset has one file per planet (`lesson_water.PLANET_FILES`); `planet=` defaults to `earth` (the other prepared
  planet is `made_up`, `water_lesson_made_up.json`) and any other name is a 400. Every prepared planet must pass the same
  gates (`test_every_prepared_planet_is_complete_converged_and_current`): converged stops, a current fingerprint, a guided
  ocean change of at least 5%, and a map that reconciles with its own rows.

### The water lesson's page

`frontend/src/lessons/water/` is the page; `waterModel.ts` holds the arithmetic, `useWater.ts` asks for the prepared
answers, and `WaterLesson.tsx` is the wizard. The rules that keep it honest are worth keeping if it is changed:

- **The model's times are the unrounded quotient** (stored volume divided by annual outflow, a 365.25-day year) shown to
  the precision the dataset was validated at, so a difference the student cannot see is called "about the same" and
  not a direction. The student is not asked to divide: dividing and converting between days and years is arithmetic,
  not Earth science, and a number box that wanted a different unit for each reservoir was easy to get stuck on.
- **The student estimates a range, not a number.** Step 3 gives each reservoir a choice of five ranges (days or weeks,
  months to a few years, decades, centuries, thousands of years; `RANGE_IDS` and `rangeOfYears` in `waterModel.ts`).
  The model's times stay off screen until the student has picked; the pick is then answered in words ("Right range",
  "One range away", "Further off") with the model's time. Nothing is scored and a wrong pick never holds the student
  back. A reservoir with no calculated time has no choice and says why in words.
- **A prediction is made before the changed result is seen**, and is locked the first time the sunlight leaves today's
  setting. **The size of the change is asked afterwards:** once the guided setting's numbers are on screen the student
  picks a range for how much the ocean's time changed, read from the table. The guided comparison is built from the
  two fixed answers (today's and the guided stop), so exploring other stops cannot change it.
- **One set of numbers.** Percentages, shares, the size of a change and the range a time falls in are all worked from
  the values as the page shows them (three figures), never from the unrounded ones, so a student who does the sum gets
  the page's answer (2,710 to 2,280 years is 15.9%, not the 16.2% of the unrounded quotients).
- **A dataset that changes mid-lesson restarts the lesson** (the hook refuses to mix answers from two datasets, and a
  reload clears what the student did against the old one).
- **The table sits under the step box.** The wizard's `wideSide` option widens the right-hand column and the lesson
  puts the table in its `aside`, so Back and Next stay on a laptop screen with the table directly below them. The
  planet is the stage, and it is shown at every step.
- **The student chooses the planet on the opening screen.** Earth is chosen and already loading; the other is "A made-up
  planet", a generated world that is said not to be a real place (the table carries a note saying so). The choice is fixed
  once the lesson starts, and Restart returns to the opening screen with Earth chosen. Each planet has its own session
  (a `key`), so what the first planet's requests were still waiting for is aborted with it, and a hook also refuses an
  answer or a map whose `planet` is not the one it asked for: the two planets' numbers are never mixed.
- **The planet is a prepared picture, never a live run.** `WaterMap.tsx` draws the dataset's map block as a globe on a
  canvas (`mapModel.ts` holds the pure parts: parsing, picking, painting). The student drags it to turn it and clicks an
  ocean, a lake, a river or an ice sheet; the same selection drives the table's highlighted row and the paragraph that
  says where the water leaving that place goes. Selecting a reservoir's row lights the whole reservoir in its own colour
  (every lake, spread a little so small ones show, every river, all the ice or ocean) and dims everything else; picking one feature on the planet
  lights that feature alone. Only the rivers' thickness follows the sunlight; lakes and ice are drawn as the settled
  planet because they take centuries to change, and a note says so. Once the student has moved the sunlight, choosing
  the rivers also explains why one river can shrink while the rivers together carry more: a lake on its way can start
  or stop spilling.
- **"Where does it go?" draws arrows on the planet** (`flowArrows.ts`, pure geometry with tests): one arrow per path the
  row's water leaves by, from where that kind of place is in view to where the water goes, thicker for a bigger share
  and named with its share. Only the row opened last is drawn, in the step that reads the flows and in Explore (where the
  shares change with the sunlight). The arrows are schematic (they join kinds of place, not particular rivers), a path
  to the far side of the planet is not drawn, and the page says both. A path the model gives that the page has no place
  for would silently lose its arrow, so a test checks every path in the committed runs has one.
- **The opening screen shows each planet.** The two choices are buttons with a still picture of the planet above its
  name. The pictures are checked in under `frontend/public/water-lesson/` and are the committed datasets' maps painted
  by the lesson's own code; rerun `cd frontend && node --import tsx ../bin/debug/render_water_planets.ts` after a dataset
  is rebuilt (a test fails until you do).
- **The map is keyboard-usable without a trap.** The canvas takes focus; the left and right arrow keys step from one
  feature to the next (ten lakes and twenty rivers at most) and Enter picks the one shown. Tab is not used for this,
  so a keyboard user can always leave the canvas, and the legend buttons give the same choices by name.
- **The map is fail-safe.** If it cannot be fetched or its dataset fingerprint does not match the numbers, the lesson
  shows a short note with a Try again button and carries on with the table alone.

## The melting lesson

"Three ways to melt rock" (`/lessons/melting`, #1219) visits a spreading ridge, a trench where ocean floor sinks under
ocean floor, and an undersea hotspot volcano on one made-up planet, stepped with plates only.

- **The model and the textbook are kept apart.** The model supplies the places, the plates, the sinking plate and the
  plume. It has no mantle temperature, water or melting, so the melting curves, rock temperatures, the effect of water
  and the volcano shapes are textbook values (`frontend/src/lessons/melting/meltingCurve.ts`, after Katz and others,
  2003, simplified) and the page labels them. The guided volcano is a gentle bulge in the model, so the page draws it
  as a sketch, labelled as one.
- **One depth datum.** Every depth is kilometres below the model's sea level, positive downward.
- **Prepared, not run per request.** `bin/debug/build_melting_lesson.py` steps the planet, picks sites by written rules
  (`lesson_melting_sections.py`) and writes `backend/app/data/melting_lesson.json` and the map picture.
  `bin/debug/regenerate_lesson_worlds.py --only melting` does all of it, and installs only if the sites the owner
  approved (`analysis/issue1219/approved_sites.json`) are still there.
- **Freshness.** The dataset records the save's checksum and a fingerprint of the files that could change its numbers
  (`lesson_melting.FINGERPRINT_MANIFEST`). Verify changed inputs or re-extract the dataset from the pinned save.
  The model version the page shows is the commit checked out at extraction, which after a squash merge is not a
  commit on `main`.
- **It needs no worker.** `GET /public/lessons/melting` reads the committed file with the standard library.

## Ice and sea level

`/lessons/ice-sea` compares two copies of a settled model Earth. The question is
which ocean is higher at the same model year. Both can move relative to year zero.
The [builder](../bin/debug/build_ice_sea_lesson.py) reloads identical settled bytes
for each concentration and interval. It sets composition mode to 400 or 800 ppm
with Earth's background pressure and solves climate once. The temperature is a
latitude-weighted annual mean of the model's air field, which uses surface water
temperature over the ocean. The land stays fixed. Hydrology carries lake, glacier
and river stores and basal heat forward. The solver recomputes the ocean level,
including partial fills, at the opening and after each step.

The [reader](../backend/app/lesson_ice_sea.py) checks both 100- and 250-year runs
through 1,000 model years. Only the 100-year pair goes to the browser. Both pairs
must end with higher temperature, less glacier water and at least 0.10 m higher
sea level at 800 ppm. Each interval must finish its glacier march, with no unresolved
glacier drainage or ice lost at the depth guard. Check the lake budget before
routing and the land budget after routing. No exported overflow may be stranded.
The relative ice residual may
reach 10⁻⁶. Total inventory stays fixed and the water error may reach 0.01 m
over 360 million km². This area is for checking error only. The lesson compares
solved levels, since lake and river stores and ice occupying ocean space also matter.

The 100-year checkpoints include maps for the [linked globes](../frontend/src/lessons/iceSea/Globes.tsx).
At each half-degree cell centre the builder samples the nearest model node. It maps the liquid
ocean at the chart's solved level, including partially filled basins, and takes
visible lakes and rivers from the current hydrology state. Turning off **Highlight
ice changes** shows both worlds' surfaces at the selected year. Students can see
where ice remains after thinning and where it has melted away. The highlights
measure the change in the local water-equivalent ice column since year zero. The
10 m threshold affects only the colours. The charts use the full area-weighted
quantities, so counting coloured map cells cannot reproduce the volumes. Read sea
level on the chart. A sub-metre change can be invisible at this map scale.

### Refresh and verify the pair

Run setup from a clean checkout to refresh the Rust extension. The
[versioned input](#versioned-earth-inputs) supplies the same settled save to
both scenarios. The builder produces their maps and numbers together.

```sh
./bin/setup.sh
SAVES="$HOME/Documents/Mantle-Bloom Saves"
python3 bin/compute_budget.py check --run sim --gb 3
backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only ice-sea --saves-dir "$SAVES"
python3 bin/compute_budget.py check --run sim --gb 1.5
ID=$(python3 -c 'import json; print(json.load(open("bin/lesson_earth_inputs.json"))["pins"]["ice-sea"])')
backend/.venv/bin/python bin/debug/verify_lesson_data.py ice-sea --save "$SAVES/ice-sea/$ID/earth-etopo2022-settled.bloom"
python3 bin/check_lesson_data.py
```

Check the printed control drifts and the change in the gap between intervals.
A difference in size limits what students can conclude about rates and magnitudes.
The verifier checks the pinned save and compares every value at both intervals
to 10⁻⁹ relative or absolute tolerance and each encoded globe exactly. Ice verification is read-only.
When the scenario fingerprint changes, rebuild both experiments and their maps
from the pinned Earth with `--only ice-sea`. The verifier rejects `--record`. Commit the resulting
`backend/app/data/ice_sea_lesson.json` only after the checks pass.

## Versioned Earth inputs

[The registry](../bin/lesson_earth_inputs.json) pins three independent consumers.
`earth` builds the water lesson, `ice-sea` builds both CO₂ experiments and
`sea-level` supplies the raw save for [manual deployment](hosting.md#lesson-worlds).
Each ID is the first 16 hexadecimal digits of the SHA-256 of the complete, sorted,
compact JSON entry, prefixed with `etopo-`. It covers generation and settlement
revisions, NOAA grids, object names, full checksums and the settlement record.
A new settlement of the same raw Earth gets a new ID. Never edit an existing entry.

### Refresh a lesson

Run setup in a clean checkout. Check the [compute budget](../.agents/skills/compute-budget/SKILL.md)
before each simulation. With an empty cache, configure a private bucket as in
[b2-saves](../.agents/skills/b2-saves/SKILL.md) using a read-only key with
`listBuckets`, `listFiles` and `readFiles`. Only the build machine needs access.

```sh
./bin/setup.sh
PY=backend/.venv/bin/python
REGEN=bin/debug/regenerate_lesson_worlds.py
"$PY" "$REGEN" --dry-run
"$PY" "$REGEN" --fetch-only
python3 bin/compute_budget.py check --run sim --gb 3
"$PY" "$REGEN" --only earth
```

Repeat `--only` to select several targets. Omit it to rebuild everything.
`--fetch-only` is optional. It fills `~/Documents/Mantle-Bloom Saves/lesson-cache`
or the supplied `--cache-dir` before going offline. Use the same cache for the build.
Each object is stored under its B2 name. On a cache miss the
[resolver](../bin/debug/lesson_earth_inputs.py) fetches that exact object into a
temporary directory. Missing credentials, an absent object or a checksum mismatch
stop the build. Move a corrupt cached file aside before retrying. A new NOAA download
cannot recover the bytes of a missing save because the archive includes timestamps.

A build checks each selected save's SHA-256 and grid before loading it. Water
and ice require the raw and settled checksums in the full history, the recorded
settlement rule, every 100-year measurement, inventory closure, no ice clipping
and a settled final window. Each version is staged once. Matching versions share
their inputs and distinct settlements can reuse a raw save. The current engine
runs the scenarios and builds their maps. The offline preflight compares each
dataset with its own pin separately from its scenario code fingerprint.
The server needs only the prepared data.

This registry accepts v5 saves and histories compatible with the current
settlement rule and measurement fields. When adding fields or save formats,
keep validation for older records and test each rollback version before release.
Do not rewrite a historical trajectory to match a new schema.

The command stages selected pictures and datasets before replacing files. A failed
build or copy leaves the previous lesson usable. Earth saves land under
`<saves-dir>/<target>/<ID>/`. The raw file for sea-level is `earth-etopo2022.bloom`.
The two water pictures are independent. Keep a selected dataset and its picture in
the same commit.

### Add, test and restore a version

1. To generate a fresh Earth, use `"$PY" "$REGEN" --new-etopo --out-dir "$NEW"`
   with an unused directory outside Git. This downloads NOAA grids, builds and
   settles a world, and writes proposed object names and a `registration.json`.
   Review the grid sources, checksums, revisions and trajectory. The command
   never publishes or uploads a candidate.
2. Copy the history to `bin/lesson_earth_history/<first 12 digits of settled SHA-256>.json`.
   Add the registration entry to `versions` without changing `pins`. Commit those
   small files on the issue branch. Keep the proposed saves in a separate cache
   under their object names. Check the candidate from the clean commit.

   ```sh
   "$PY" "$REGEN" --only earth --candidate "$ID" --cache-dir "$NEW" --out-dir "$TRIAL"
   ```

   Use a new directory for `TRIAL`. Review its `data/`, `public/` and `saves/`.
   Run each intended consumer separately. Passing water does not establish that
   the ice experiments pass. Stay on the old pin if any required check fails.
3. With upload approval, run `bin/b2_saves.py push "$FILE" --note "Retain lesson Earth $ID"`
   for each missing object. Check the name and note in `bin/b2_saves.py list`.
   A duplicate upload can return a different existing name. If names change,
   update the proposed entry, recompute its ID with `lesson_earth_inputs.version_id`
   and retest. Verify a fresh download by name and SHA-256 before promotion.
   Never overwrite an object. Keep every released or rollback version in the
   registry, even without a current pin. Remote pruning and named deletion check
   all registered object names. Nonempty notes also protect them from older
   pruning scripts. Keep the bucket lifecycle from expiring these objects.
4. Change just the chosen pin. Copy its tested dataset and picture from the
   trial into `backend/app/data/` and `frontend/public/water-lesson/` as applicable.
   Run `python3 bin/check_lesson_data.py`, the lesson tests and the read-only
   replay below. Commit the pin and matching files together. To roll back,
   revert that commit and repeat the checks. If scenario code has changed,
   build a trial with the old ID on the new checkout before restoring the pin.
   Sea-level also needs the [manual provisioning step](hosting.md#lesson-worlds).

For made-up water and melting, keep the generated saves for later verification.
After approval, archive them under distinct names with `bin/b2_saves.py push`.
Match the full SHA-256 before replaying an archive, even when the filename matches.

## Verify or rebuild a prepared lesson

The [shared fingerprint code](../backend/app/lesson_dataset.py) checks manifest paths and file contents.
It normalizes CRLF and skips ordinary standalone Python `# ` comments between statements, using Python's
tokenizer to distinguish strings. For Rust it skips ordinary trailing `// ` lines after the last code line.
Inline comments, Rust documentation comments, strings, encoding declarations, known tool directives and
uncertain edits still count. So can unrelated code in a watched file. The preflight never runs the engine.

When a dataset is stale, use its `source.save_name` and `source.sha256` to locate the pinned save. Run
one comparison at a time after checking the compute budget. From the repository root, choose `earth`,
`made_up` or `melting` and set `SAVE` to the corresponding file.

```sh
python3 bin/compute_budget.py check --run sim --gb 3
backend/.venv/bin/python bin/debug/verify_lesson_data.py earth --save "$SAVE" --record
python3 bin/check_lesson_data.py
```

Omit `--record` for a read-only comparison. The verifier checks the save checksum before loading it and
builds the native extension from this checkout. Water reruns the recorded settings and compares every
stop, row and map using the water builder's comparison rules. Melting repeats site selection, compares
the profiles and guide, checks the approved sites and requires both the committed and newly rendered
picture to match the recorded checksum. A failed comparison leaves the lesson file untouched.

After a match, `--record` updates only the selected stale dataset. Commit its `fingerprints.verified`
record with the engine change. The record ties the checked engine fingerprint to the original build
fingerprint, content checksum and save checksum. The original revision, preparation date and results
stay intact. The preflight accepts the original build or that verified combination. Repeat for each
remaining stale file. A changed result needs investigation and, if intended, a rebuild with
`bin/debug/build_water_lesson.py --build` or `bin/debug/build_melting_lesson.py --build` from the
appropriate save. Never copy a fingerprint across files.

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

Not built: a language picker in the page, right-to-left layout, and the lessons' server-side
text (the lesson API sends none). The worked example data, such as the "400 metres" in the river
prompt, is inside the message, so a translator who changes the world must change it there too.
