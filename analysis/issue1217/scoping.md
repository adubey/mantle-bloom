## Scoping summary: River and base level (#1217)

Exploration only; no model change. Probe: `analysis/issue1217/base_level_probe.py` (2 km grid, seed 1, 40 steps of 20 kyr, then convergence off and 10 relaxation steps).

### What the engine already does (measured)
- **Base-level fall works.** `BASE_ELEVATION_M` is a single constant (200 m) pinning the north and south edge rows (`range_model.py:32,170`; `set_edges` in `range.rs`). Dropping it to -300 m made the biggest river's mouth drop 500 m at once; the incision wave then moved inland: 2nd sample point (about 20 km up) started falling after ~100 kyr, reaching -50 m by 160 kyr, while points further up were unchanged. That is a knickpoint travelling upstream, from the existing `E = K Q^0.5 S` law; no new erosion process.
- **Base-level rise gives a reservoir.** Raising it to 450 m floods the low ground behind the pinned edge: lakes up to 174 m deep, ~22,000 cells (~90,000 km² at 2 km) at 40 kyr, then sediment fills them: 9 m max depth by 240 kyr, while the river bed rises ~60 m. So "reservoir fills" and "profile aggrades" are shown.
- Cost: 40 steps at 2 km took ~3 s, so a 12-step response run is about 1 s.

### What it cannot honestly show
- **No sea, no delta.** The edge is a pinned elevation, not water; sediment crossing it is counted (`sediment_out`) and discarded. Nothing builds a delta or moves a shoreline. (The planet engine has sea level and shoreline, per the done lesson #1224, but not this erosion.)
- **A dam is not a base-level change.** The raise is a whole-edge sheet (90,000 km²), not a valley reservoir. A local dam needs a raise-terrain tool (the existing `lower_terrain` only lowers) and a spillway rule; small issue if wanted.
- **No grain size**, so Earle Fig 13.3.3 (erode/carry/deposit vs velocity) is out. RFC-sized (a second sediment class changes the ledger).
- No meanders. Time is 10^5 yr, not a human timescale; say so in the lesson.
- `/range` is a stateful, owner-only singleton; the shell (#1225, PR #1228) needs stateless public routes like `/public/lessons/sea-level`.

### Proposed wizard (replaces the draft)
1. Look: long profile of one river on a relaxed range, with its outlet marked.
2. Predict: sketch/pick where the profile will change after the outlet drops (choices: only at the mouth / a wave moving upstream / everywhere at once).
3. Change: slider for outlet drop (0 to -500 m); run.
4. Watch: step through time (20 kyr ticks); the knickpoint moves up the profile; before/after profile with the prediction overlaid.
5. Reverse (optional): raise the outlet; the lake forms and fills.

Learner output: before/after long-profile plot with the prediction overlaid, plus one line: the base-level change can only be felt upstream as fast as the river can cut. Show side by side, no score (as in the sea-level lesson).

### Engine calls and new work
Uses: `MountainRange.step`, `stats`, the discharge/flow-dir/lake frame, with `BASE_ELEVATION_M` made an argument.

| Item | Size |
|---|---|
| Make base level a control that can change between steps (today a module constant; the Rust call already takes it) | small issue |
| Stateless route: build and cache a relaxed range once, return the profile for (drop, years) | small issue (design the cache key; same pattern as `lesson_store.py`) |
| Pick and trace one representative river, return its long profile | small issue |
| Local dam (raise tool plus spillway) | small issue, optional |
| Sea at the outlet and a delta | RFC-sized (couples to planet sea level) |
| Grain size | RFC-sized |

Recommendation: build steps 1 to 4 with the first three small issues; drop dams, grain size and deltas from this lesson.
