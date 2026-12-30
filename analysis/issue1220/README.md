# Issue 1220: where the water is (reservoirs and residence time)

Evidence for the lesson at `/lessons/water`. The numbers below come from `pilot.json`, made by

```bash
backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$HOME/Documents/Mantle-Bloom Saves/earth-etopo2022.bloom" \
    --pilot --candidate 4 --years 1 --sensitivity-years 5 --spinup-years 1 --max-passes 8 --out analysis/issue1220/pilot.json
```

Input: `earth-etopo2022.bloom`, SHA-256 `44ccb178a25fc5d8d40f6d5a162273e752d7b31fee5ed173d8c34fcd2f971ff6`, built with `bin/debug/build_earth_save.py`
(66 plates, 124,564 nodes; it is not in the B2 bucket and is not committed). Engine revision `68b82d2cf7` (`engine_dirty: false` in `pilot.json`). Later commits on `reservoir_run.py` (publishing the climate through `climate.publish_climate`, withholding quotients from an unconverged scenario, argument validation) do not change a converged run's numbers; both pilot scenarios converged.
The pilot took 42 s for both scenarios and peaked at 1.13 GB.

## Pilot table (baseline and +4% sunlight), before the planet was settled

This is the pilot on the unsettled start world. The lesson no longer shows these numbers: lakes and glaciers were still filling or
draining here, so the planet is now settled first (next sections) and the dataset was rebuilt from the settled save.

| Reservoir | Baseline stock (km³) | Baseline outflow (km³/yr) | Baseline | +4% stock (km³) | +4% outflow (km³/yr) | +4% |
|---|---:|---:|---|---:|---:|---|
| Atmosphere | 8,257 | 4.967e+05 | 6.07 days | 9,901 | 5.927e+05 | 6.10 days |
| Liquid ocean | 1.339e+09 | 4.903e+05 | 2,730 years | 1.339e+09 | 5.849e+05 | 2,289 years |
| Rivers | 377.7 | 3.623e+04 | 3.81 days | 413 | 4.137e+04 | 3.65 days |
| Lakes and lake ice | 2.516e+04 | 3,037 | still filling | 2.905e+04 | 3,602 | still filling |
| Glaciers and ice sheets | 2.17e+07 | 4.716e+04 | still draining | 2.167e+07 | 6.999e+04 | still draining |

Stocks are water-equivalent volumes: the mean of the measured interval's opening and closing stock for the land rows, the opening
liquid inventory for the ocean, the seasonal mean for the air. Outflows are the water that leaves each reservoir's own boundary, per
model year (`backend/app/hydroclimate/reservoirs.py` lists exactly which terms). The displayed stocks and outflows are the final
pass's values; only the residence times and statuses are gated across passes.

## Land rows, baseline: balances, steadiness and interval sensitivity

| Reservoir | Opening (km³) | Closing (km³) | Change / mean stock | Change / exits | Re-derived imbalance (m³) | Guard loss (m³) | 5-year residence time (only when that interval also qualifies) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Rivers | 381.2 | 374.2 | 0.0186 | 0.000194 | -0.000427 | 0 | 3.76 days |
| Lakes and lake ice | 1.719e+04 | 3.312e+04 | 0.633 | 5.24 | +0.0117 | 0 | - |
| Glaciers and ice sheets | 2.172e+07 | 2.168e+07 | 0.00173 | 0.794 | +0 | 0 | - |

Each scenario runs the hydrology for one spin-up year first and keeps its water state, so these intervals start from relaxed stores.
Without the spin-up (the first two pilots, plan amendment v2.3) the rivers opened from a seed (232 km³) and closed at 381 km³, so the
midpoint stock (307 km³) understated the time-mean stock by about 19% and the river time read 3.11 days instead of 3.8. Rivers relax in
days, so a rule that compares the change in stock with annual throughput cannot see this; the change must also be small against the
reservoir's own mean stock (10%).

On this unsettled world only the rivers qualify (1-year and 5-year times agree to 1.4%). The lakes are still filling after the spin-up year (the ETOPO
bootstrap starts them empty) and the ice, which starts from the ETOPO surface-minus-bed difference, is far out of balance with the
model's own climate, so it drains. Both rows showed their stock and outflow with a "still filling" or "still draining" status and no
quotient. A student reading that could not tell a model limit from a lesson fault, so milestone 8 settles the planet before the
lesson measures it.

## The settled planet (milestone 8)

`backend/app/hydroclimate/settle.py` runs only the hydrology forward from a saved world, in 100-year chunks, until the lake and
ice stores each change by less than 0.5% over the last 1,000 years (`bin/debug/settle_water_world.py`; `settle.json` is its
trajectory). Each chunk's water state is written back to the world, the shorelines are updated for the new ice (`eustasy.update_sea_level`,
which a live step also calls), the drainage cache is refreshed, and the climate is re-solved with damped lagged rain every 1,000 years.
The bed is held fixed: this is Earth as the model settles it, not Earth as it is.

| | Start (ETOPO save) | Settled |
|---|---:|---:|
| Model years run | 0 | 6,100 (70 s) |
| Lakes and lake ice (km³) | 1.7e+04 after the pilot's spin-up year | 1.237e+06 |
| Glaciers and ice sheets (km³) | 2.17e+07 | 1.22e+07 (56%) |
| Sea level against the start | 0 | +21.0 m |
| Deepest lake (m) | - | 1,798 (the 1,800 m cap) |
| Change over the last 1,000 years | - | lakes 0.023%, ice 0.36% |

Input `earth-etopo2022.bloom` (SHA-256 `44ccb178a25fc5d8d40f6d5a162273e752d7b31fee5ed173d8c34fcd2f971ff6`); output
`earth-etopo2022-settled.bloom` (SHA-256 `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a`), stored in the B2 bucket
(`bin/b2_saves.py pull earth-etopo2022-settled.bloom`). Some settled lakes are bigger than the real ones (the Tarim and Lut basins
hold water that is dry on Earth): closed basins fill until they spill or reach the 1,800 m depth cap. That
is a property of the model, not of the lesson, and it is listed for the owner to accept in the milestone's checkpoint on #1220.

## Decisions the pilots made

1. **Guided experiment.** +4% sunlight moves the atmosphere's residence time from 6.072 to
   6.101 days (stock and outflow both rise about 20%), so the planned 0.2-day rule fails
   and is not relaxed. The prediction moves to the ocean (2,730 to 2,289 years, -16.2%, rule: at least 5% and qualified at both
   settings, fixed before the second run). The atmosphere is reported as "about the same time" (plan amendment v2.1 on #1220).
   The ocean volume is held fixed in every scenario, so the change is the evaporation alone; lesson text must say so, so a student does
   not read it as a smaller ocean.
2. **Recycling convergence.** Recycling follows a step function of the Köppen class, so a few cells flip class on every pass. The same
   input gives identical output (`recycling_floor.txt`), and with damping 0.5 the pass-to-pass rain change flattens near 0.2% (0.18 to
   0.27% over passes 8 to 15; with damping 0.8 it is still falling at pass 15). The rain-field bound is 0.5% (planned 0.1%) and a pass's
   lagged rain is damped 0.5 toward its input (undamped, a generated world falls into a two-pass cycle). Convergence is declared while the
   field is still contracting, so 0.5% bounds the rain; it does not claim the floor was reached. The residence-time rules are bounds
   (atmosphere within 0.05 day, others within 0.5%, over the last two comparisons) with no display-equality test, which a 0.02% change
   across a rounding edge defeats. Pass-to-pass rain change (%), baseline: -, 2.94, 1.36, 0.76, 0.48, 0.33; +4%: -, 3.24, 1.54, 0.82, 0.52, 0.34, 0.27.
3. **Ocean boundary.** The moisture grid's ocean and the connected ocean that holds the stock are checked in both directions: connected-ocean
   evaporation the moisture grid calls land (which the quotient would drop) and moisture-ocean evaporation the connected ocean excludes
   (enclosed basins). Both are 0.00% and 0.00% in the baseline, inside the 1% limit for each.
4. **Groundwater.** `groundwater_share` is 0.0, so the bypass is 0 m³; the row reads
   "Water stored underground: not modelled".
5. **Atmosphere.** The annual value is the ratio of seasonal means; the per-season times match `season_water_budget` to 1e-10 in
   `test_reservoir_run.py`.

## Stock provenance

`pilot.json` records `plates_river_water_m3_at_open` and `plates_lake_water_m3_at_open`: the water the plates hold when the measured
interval starts (the spin-up's closing state; both are 0 without a spin-up because the ETOPO bootstrap stores no standing water). The
rows' opening stocks come from the solve's own ledgers and agree with them.

## What the engine cannot honestly show

No groundwater stock or underground travel time, no soil-water store, no water in living things, no floating sea-ice inventory, and
no separate seasonal-snow store. The atmosphere, ocean and land ledgers have different accounting boundaries, so their rows are not
asked to sum to one closed global budget. The climate stops are prepared model runs from one starting planet; they are not the
planet's eventual state after thousands of years of that climate.

## The committed dataset (milestones 2 and 8)

`backend/app/data/water_lesson.json` (20 KiB, all five stops) was built from the settled save, from a clean
tree at engine revision `3904544661`, with `--years 1 --sensitivity-years 5 --max-passes 8` (spin-up 1 year, damping 0.5):

```bash
backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$SAVE" --build --out backend/app/data/water_lesson.json
backend/.venv/bin/python bin/debug/build_water_lesson.py --save "$SAVE" --verify backend/app/data/water_lesson.json
```

All five stops converged (3 to 8 passes; the whole build took 2 min 21 s and peaked at 0.99 GB). The guided prediction is still the
ocean, which moves -16.2% (2,715 to 2,275 years), so the M1 decision stands.

| Sunlight | Atmosphere (days) | Ocean (years) | Rivers (days) | Lakes and lake ice (years) | Glaciers and ice sheets |
|---:|---:|---:|---:|---:|---|
| -4% | 6.03 | 3,268 | 3.29 | 68.7 | still filling |
| -2% | 6.04 | 2,975 | 3.16 | 62.2 | still filling |
| 0% | 6.05 | 2,715 | 2.95 | 55.5 | 1,049 years |
| +2% | 6.07 | 2,483 | 2.95 | 44.7 | still draining |
| +4% | 6.08 | 2,275 | 2.84 | 41.6 | still draining |

Four reservoirs give a time at every stop. The ice gives one only at today's sunlight: a changed sunlight shifts the
ice's stock and outflow, and the ice is still adjusting at those stops, so the lesson says so rather than show a number the model
does not support. The
table the student fills in therefore has five calculated rows at today's sunlight and four at +4%. The staleness test fingerprints the engine files listed in
`lesson_water.FINGERPRINT_MANIFEST`; rebuild the dataset in any pull request that changes one.

## The prepared map (milestone 9)

The dataset's `map` block was measured on the settled Earth save before any serving code was written (`lesson_water_map.py`):

| Part | Uncompressed | Note |
|---|---:|---|
| Class raster, 720 x 360 half-degree cells, run-length coded | 40.7 KB | ocean 74% of the mesh nodes |
| 250 largest lake bodies (557 on the planet) | 29.9 KB | the rest, 24,274 km3, are one total |
| 30 largest rivers by mouth discharge | 12.3 KB | 241 segments are drawn on the app's own map |
| Whole map | 83.8 KB, 26.8 KB gzip | budget 400 KB and 150 KB |

The real coastline has 24,852 segments, which alone would have been about twice the whole budget, so the page draws it from the
raster instead (where ocean meets land). That also meant no change to `main.py`'s `_coastline_segments_json` and `_map_rivers_json`
(plan v3.1 item 9 expected to move them): the builder uses `hydrology.group_rivers`, `hydrology.flow_segments` and
`hydrology.lake_components` directly. Lake and ice water reconcile with the baseline rows: lakes 1.2198e6 km3 listed against a
closing stock of 1.2373e6 km3 (the 1.4% gap is the ice floating on lakes, which the map's liquid lakes leave out), ice 12.2024e6 km3
against 12.2002e6 km3 (0.02%).

Each river's mouth discharge changes strongly with the sunlight. The largest river reads 37,540, 43,174, 67,357, 86,109 and
100,680 m3/s at -4, -2, 0, +2 and +4%, so the map has something real to show when the student moves the control.
Rebuilding the dataset with the map reproduced every number of the settled dataset to the last digit.

## The lesson page and hosted measurements (milestones 4 to 6)

The page is `frontend/src/lessons/water/` (see `docs/lessons.md`, "The water lesson's page"). Nothing in it simulates:
every number is read from the committed dataset through `GET /public/lessons/water`.

### What the lesson shows (the committed datasets)

Earth: engine revision `381384e6f9`, prepared 2026-12-23. Made-up planet: engine revision `107102a252`, prepared 2026-12-24.

Earth (settled; `water_lesson.json`):

| Reservoir | Today's sunlight | +4% sunlight | Status |
|---|---:|---:|---|
| Atmosphere | 6.1 days | 6.1 days | about the same: stored water and outflow both rise by about 20% |
| Liquid ocean (volume held fixed) | 2,710 years | 2,280 years | shorter, -16.2% (the guided prediction) |
| Rivers | 3.0 days | 2.8 days | shorter |
| Lakes and lake ice | 55.5 years | 41.6 years | shorter |
| Glaciers and ice sheets | 1,050 years | no time (still draining) | no comparison |

The made-up planet (`water_lesson_made_up.json`):

| Reservoir | Today's sunlight | +4% sunlight | Status |
|---|---:|---:|---|
| Atmosphere | 5.9 days | 5.9 days | about the same |
| Liquid ocean (volume held fixed) | 2,910 years | 2,440 years | shorter, -16.2% (the guided prediction) |
| Rivers | 4.5 days | 4.1 days | shorter |
| Lakes and lake ice | 41.8 years | 35.9 years | shorter |
| Glaciers and ice sheets | no time (still draining) | no time (still draining) | no comparison |

The other three stops (-4, -2, +2) are in the same datasets.

### Hosted measurements (`hosted_measurements.py`: a fresh `app.hosted` process, no worker; Apple A18 Pro, 8 GB, localhost, so not internet latency)

Measured again after the third round of demo notes, with the new made-up planet (the first six milestones measured a 20 KiB file).

| Metric | Budget | Measured |
|---|---:|---:|
| First JSON response after the process was ready (loads and validates Earth's 221 KiB file), three fresh starts | <= 250 ms | 5.6, 6.8, 7.6 ms |
| First map response, Earth / first made-up numbers / first made-up map | | 1.4 to 1.8 / 3.5 to 4.4 / 0.9 to 1.1 ms |
| Warm numbers responses, 30 requests over the five stops | p95 <= 50 ms | p50 0.37 ms, p95 0.40 ms, max 0.55 ms |
| Uncompressed numbers JSON per setting | <= 32 KiB | 3.2 KiB on both planets (1.3 KiB gzip) |
| Map JSON, Earth | <= 400 KB, 150 KB gzip | 84.2 KiB, 27.9 KiB gzip; warm p50 1.8 ms, p95 3.4 ms |
| Map JSON, made-up planet | <= 400 KB, 150 KB gzip | 58.4 KiB, 19.9 KiB gzip; warm p50 1.5 ms, p95 2.4 ms |
| Dataset files | <= 1 MiB each | Earth 221 KiB, made-up 169 KiB |
| Process memory growth after loading all five stops of Earth | <= 10 MiB | 1.2 MiB (RSS 66.9 to 68.1 MiB) |
| Process memory growth after both planets, all stops and both maps | <= 10 MiB | 1.3 MiB (RSS 66.9 to 68.3 MiB) |
| Worker started by water requests (successful, invalid and rate-limited) | 0 | 0 (no child process after 70 requests) |
| Request-time simulation solves | 0 | 0 (the hosted process does not import the simulation) |

Invalid values answer 422 or 400, an unknown planet answers 400 on both routes, a value between two stops snaps (200), and 70 requests in
a burst gave 60 answers then 429, with the worker still asleep. The packaged datasets are under `backend/app/data/`, which the
Dockerfile copies whole. The measuring script pauses 11 seconds between groups of requests, because the lesson limiter allows 60 per
10 seconds.

### What was and was not checked in a browser

`browser_walkthrough.py` starts its own hosted process and its own headless Firefox (a throwaway profile, free ports), then walks
the lesson on both planets at 1200 px and 420 px: the opening screen with the planet choice, then each of the six steps, plus
Explore at -4% sunlight. Its report is `browser_walkthrough.json` (108 screenshots since milestone 13, which added a 1440 x 780 laptop window and a shot for each reservoir; the figures below are milestone 12's, at two widths). At milestone 12:

- Every step was reached on both planets at both widths; the page never scrolled sideways.
- The planet picture is on screen at steps 1, 2, 4 and 6 and is painted (73% of its canvas is globe); it is absent at steps 3 and 5,
  as designed. The made-up note is on every step of the made-up planet and never on Earth.
- Each planet opens turned to its own land (`bestViewCentre`, the hemisphere with the most land, lake and ice), where the first
  screenshots had opened the made-up planet on mostly ocean.
- Screenshots of the steps were read at displayed size. The made-up planet is a large supercontinent with many lakes and broad ice
  sheets, which looks very unlike Earth; the owner should confirm that is acceptable (see the owner items).

- The walkthrough picks the largest river ("Rivers on the planet") at -4%, today and +4% and records its readout. It does **not** always
  rise with the sunlight. Earth's largest river carries 38,000, 67,000 then 100,000 m3/s into a lake. The made-up planet's largest river
  carries 79,000, then 170,000 today, then 140,000 at +4% into the ocean (its five stops are 78,879 / 79,272 / 174,984 / 131,247 / 140,419),
  so a student who moves the slider from today to +2% sees the biggest river's flow fall. The planet's rivers as a whole rise steadily
  (the rivers row's outflow is 43.6k, 51.1k, 63.4k, 69.6k, 78.8k km3/yr), so most of the unevenness is single basins switching where they spill,
  because lakes are held at their settled size while the sunlight changes (river 4 below falls steadily and is not explained by that).
- Rivers whose flow nearly stops or reverses are in the datasets and are not selected by the walkthrough. Earth: river 3 (32,448 m3/s
  today, 719 at -2%, 88 at -4%) and river 17 (14,482 today, 31 at -4%); 5 of its 30 rivers have uneven flows, mostly by a few percent.
  Made-up planet: river 2, the second largest, runs 404 / 83,813 / 119,718 / 134,514 / 164,308 m3/s (a 99.7% fall at -4%); 11 of its 30
  rivers are uneven, the larger ones being river 11 (21,581 today, 25,269 at +2%, 23,405 at +4%) and river 15 (15,304 at -2%, 14,531
  today). "Uneven" here means a river whose flow fails to rise at some step from -4% to +4%. The made-up planet's river 4, the
  fourth largest, is the clearest steady case: 39,876 / 39,682 / 38,534 / 37,178 / 33,297 m3/s, down 13.6% from today to +4% at every
  step, not a switch between spills; Earth's river 2 (39,182 / 39,633 / 39,787 / 39,075 / 38,629) falls 2.9% from today to +4%. The
  owner should decide whether the readout needs a sentence for a river whose flow nearly stops or falls as the sun strengthens.
  Also, the readout's "Where the water leaving it goes" line describes all the planet's rivers together, not the river clicked, so its
  first item can change between "Soaks into" and "Flows out" as the sunlight moves (seen on the made-up planet).

Still not done: the lesson was not read by an uncoached student, and a screen reader and the keyboard route (arrow keys on the globe,
Tab through the legend and table) were exercised only by tests, not by hand.

### Model gaps (not implemented here; proposals for the owner)

| Gap | Size |
|---|---|
| Groundwater storage and delayed release | RFC-sized |
| Soil-water storage | RFC-sized |
| Atmospheric and terrestrial budget coupling | RFC-sized |
| Biological water storage | RFC-sized |
| Persistent seasonal snow | RFC-sized |
| Floating sea-ice inventory | RFC-sized |
| Reusable global reservoir diagnostics | small issue |
| Persistent ledger interval metadata | small issue |

## The water view (milestone 10)

`WaterMap.tsx` draws the prepared raster as an orthographic globe on a 420-pixel canvas (drag to turn, click to pick; a
legend of four buttons and the arrow keys do the same without a pointer). Selecting a feature also selects its table row
while the student is at the first three steps. Checked in headless Firefox at 1200 and 420 px wide: the globe, the
coast (drawn where ocean meets other cells), lakes, ice and the Congo river system all render, and picking "Lakes" circles
lake 1 and writes where its water goes. Rivers are a light blue (150,220,255) and lakes a cyan (96,214,224); they are
told apart by shape (thin lines against filled patches) and by the legend.

## The made-up planet (milestone 11, replaced in the third round of demo notes)

**Which world.** Generated by `bin/debug/regenerate_lesson_worlds.py` from its `MADE_UP` settings: seed 2095303944, node density 4
(the Earth save's), `land_fraction` 0.3, `groundwater_share` 0 (Earth's), then settled (4,500 model years; lakes 0.28% and ice
0.32% over the last window, rule 0.5%; trajectory in `settle-made-up.json`) into `made-up-seed2095303944-d4-settled.bloom`
(SHA-256 `53869a4234a09268a3b663dd8de05e624671b6b1f818da82475376636fdd39ae`, in B2). The dataset is
`backend/app/data/water_lesson_made_up.json` (169 KiB). The first made-up planet was a node-density-1 start save (31,308 nodes,
a quarter of Earth's resolution), which made its lakes and coasts blocky.

**Candidates screened.** Seed 1789257378 (the first planet's) at density 4 makes a different world: 22% land at the default
land fraction, under the rule's 25%. With `land_fraction` 0.3 and the groundwater bypass off, its +4% build missed the recycling
convergence rule after 8 passes, so it was not used. The rule was not loosened.

| Test | Result |
|---|---|
| 25 to 45% land | 30.1% as generated; 31.8% after settling |
| Guided ocean change at +4% at least 5% | -16.2% (2,911 to 2,440 years), both qualified |
| Recycling converges at every stop | yes |
| Map reconciles with the rows within 2% | yes (checked at build time) |

**What the planet is like.** Today's air turns over in 5.9 days, the ocean in 2,911 years, rivers in 4.5 days and lakes in 41.8
years. Ice (17 million km2) never qualifies for a time: still filling at -4%, still draining from -2%. It lists 107 lakes.

## The owner's second round of demo notes (milestones 13 to 15)

The owner ran the hosted demo and gave five notes. All five are in this PR.

1. **A static picture of each planet at the choice** (`frontend/public/water-lesson/planet-earth.png`, `planet-made-up.png`, 6.3 and 5.1 KB).
   `bin/debug/render_water_planets.ts` paints each committed dataset's map with the lesson's own `paintGlobe` at the view the lesson
   opens on. A test decodes each checked-in PNG and compares it pixel for pixel with a fresh painting of the committed dataset,
   so a rebuilt dataset fails the test until the pictures are rerun.
2. **The whole reservoir lights up when its row is selected.** The ocean was the only one that showed: ice is white and cannot be
   made brighter, a lake or river is thin. Now the selection is brightened and every other cell darkened to 55% (`DIM`); a lake
   row rings every lake and a river row draws every river in gold. A single feature the student picks on the planet is lit alone.
3. **Arrows for "Where does it go?"** (`flowArrows.ts`). One arrow per flow path of the row opened last, thicker for a bigger share
   and labelled with the path's name and share. Where each kind of place is in view comes from the painted grid (the middle of the
   visible ocean, land or ice, the biggest visible lake, a point on the biggest visible river). They are schematic and the page
   says so; a path to the far side is not drawn. They are drawn in step 2 and in Explore, not over the prediction question.
4. **The table is under Back and Next.** The wizard's right column is wider (360 to 560 px) and holds the step box, then the table;
   the planet is the stage at every step. At 1440 x 780 (a 695 px window) the table starts inside the window at steps 1 to 3
   (top at 215, 388 and 412 px, with Next above it at 123, 296 and 320 px). It does **not** at step 4, where the prediction,
   the slider and the new-estimate box make the box taller (table top 762 px, Next at 670 px); at 1200 x 1000 it starts at 823 px,
   inside a 915 px window.
5. **Step 3 no longer asks for division.** Each reservoir gets a choice of five ranges (days or weeks, months to a few years, decades,
   centuries, thousands of years) and is told "Right range", "One range away" or "Further off" beside the model's time. The stuck
   page: the new-estimate box (and the old estimate boxes) were `type="number"` inputs, which discard a number written with a
   thousands separator, and the table writes the ocean's time as "2,710". A student who typed what they saw had an empty box and a
   disabled Next. The new-estimate box is now a text box that reads "2,280". I did not reproduce the stuck page in a browser before
   changing it; the diagnosis is from how number inputs treat a comma and is covered by a test that fails with a number box.

**Measured at this head.** The browser walkthrough reached every step on both planets at 1200, 1440 and 420 px (108 screenshots), with
no failed click and no sideways scrolling. The lesson's test file ran one test at a time (48 tests, 370 MB peak); the whole file
failed earlier because a failing assertion that compared a page element made Node print the page's whole object graph, which
stalled and used over 1.5 GB (the assertion is fixed). The whole file runs in GitHub CI.

**Where the choices were mine.** The ranges' limits (0.1, 10, 100 and 1,000 years) are round numbers, not measured; the settled
Earth's ice is 1,049 years, so a student who says "centuries" is told "One range away", not "wrong". The arrows' anchors are
schematic positions, not routes. The 0.55 dimming and the 140 px pictures were chosen by eye from the screenshots.

## The owner's third round of demo notes

1. **"Rivers" and "Lakes" under the planet light every river and lake.** The buttons picked the largest one only.
2. **Step 4 asks for no number.** After the direction, the student picks how big the change in the ocean's time will be (under 5%,
   5 to 10%, 10 to 25%, 25% or more); both are locked once a changed result is seen, and step 5 says whether the size was in range.
   "% change in ocean" is read as the change in the ocean's time: the model holds the ocean's volume fixed.
3. **One choice of reservoir, shared by the planet and the table.** The buttons under the planet and "Where does it go?" do the
   same thing. One breakdown is open at a time, its arrows drawn from step 2 on. A choice made on the planet turns the table so
   that row is first (rows slide; no animation under reduced motion). A choice made in the table moves nothing.
4. **`bin/debug/regenerate_lesson_worlds.py`** rebuilds every stored lesson world, dataset and picture; the lesson-creation skill
   says to add new ones to it. Run end to end from the cached ETOPO files (347 s, peak RSS 2.7 GB): the rebuilt Earth numbers
   matched the committed dataset to four figures in every row checked, so Earth's file was left as it was.
5. **The made-up planet is generated at Earth's node density** (above).

**Measured.** The browser walkthrough (`browser_walkthrough.json`) took 120 screenshots on both planets at 1200, 1440 and 420 px,
with no failed click and no sideways scrolling.

## Fourth round of demo notes

- Step 4 asks how much the ocean's time changed only after the sunlight has been raised to +4%, with both times beside the
  question and the new times in the table. The direction is still predicted first and locked. The size is no longer a
  prediction, so it can be corrected.
- "Lakes" and "Rivers" light the features in their own colours. Lit lakes are spread one pixel past their raster cells; the
  one lake on Earth with no cell gets a dot.
- With rivers chosen after the sunlight has moved, the page says why one river can shrink while the rivers together carry
  more (their total rises at every step on both planets).
- The walkthrough was rerun: 120 screenshots, no failed click.
- Every percentage, share, size verdict and time range is now worked from the values as shown: the guided change reads
  15.9% on Earth (the unrounded quotients give 16.2%, the figure in the tables above).
