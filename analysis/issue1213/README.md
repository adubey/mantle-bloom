# Floating crust — can a mountain get lower while its base rises?

**Yes.** In a worked example using Mantle-Bloom’s existing flexure calculation,
removing 1,000 m of rock at the summit lowers the surface by **922 m** while
the base of the crust rises **78 m**. At a marker 52 km toward the sea, the
ground goes from 5 m below the water line to 40 m above it. The sea stays level.

For [#1213](https://github.com/adubey/mantle-bloom/issues/1213), I recommend
a mountain first. One calculation shows both uplift beneath the mountain and
bending beyond its edge. A standalone page on the [lesson shell](../../docs/lessons.md)
is feasible with a small read-only adapter and **no new model physics**.
This is a proposed lesson. The numbers come from an idealized load on a
sloping coast, with no world save or time step.

## What the student does

A static introduction explains that the crust is the outer layer of rock and
can bend under weight. Start loading the initial section while the student
reads. Offer Start immediately and Retry if loading fails.

| Step | Task and controls | When to continue |
| --- | --- | --- |
| 1. Find the mountain | Show a side view, with distance in km increasing toward the sea on the right and height in m above or below sea level. Mark the summit, the base of the crust below it and the site 52 km away. Ask whether that site is wet or dry. | The initial section is visible and the student has made a choice. |
| 2. Predict | “We’ll take away 1,000 metres of rock at the summit. How far will the **base of the crust** rise there?” Enter a guess in metres, including zero. | Save the guess before revealing any change. |
| 3. Remove rock | Move **Rock removed at the summit** from 0 to 1,000 m in 250 m steps. Overlay the original surface, keep the water line fixed and show the change at the base on a separate displacement scale. | The 1,000 m result is on screen. |
| 4. Compare and explain | Show the card below. Ask the student to explain why the summit and base moved in different directions in one sentence. | A sentence has been entered. |
| 5. Explore | Try any of the five settings. Compare 500 m and 750 m of removal. Does the ground at the 52 km marker rise? Does the shoreline move to another pair of samples? | Done ends the run. |

**Example of the on-screen card** with an illustrative student response

> **My guess** · 200 m up at the base<br>
> **Model** · 78 m up at the base, 922 m down at the surface<br>
> **Shore** · The water’s edge moved seaward, from 48–52 km to 60–64 km.
> The marker at 52 km is now dry.<br>
> **My explanation** · “With less weight the crust rose, but we took away more rock than the ground rose.”

Keep the card unscored, in the browser, with no export. Freeze the guess,
guided result and explanation together. Back preserves entered values and
exploration has its own slider state. Label any vertical exaggeration and use
a relative marker for the base. Its absolute depth is unknown.

## How to get those numbers

[Design principle 1](../../docs/design-principles.md) asks us to state the
question and the model boundary. This experiment asks how the plate bends
between two loads. It prescribes the rock removed and treats it as exported
from the section. It says nothing about the erosion rate or where the sediment
settles. The water line is a fixed reference at 0 m. Water adds no load here.

[`range_tectonics.flexure`](../../backend/app/range_tectonics.py)
takes a square grid of signed changes in rock thickness `L` in metres and
cell spacing in metres. It returns downward deflection `D` in metres. Apply
it to the whole grid with its reflected edges, then take the centre row.
The plate bends as a unit. Infer the vertical change at the crustal base
as `−D` (up positive) and the surface change as `L − D`. Their difference
must equal `L`. A root is the downward extension of crust beneath high
ground. Here we infer how far its base moves relative to a fixed level.
The solver returns neither a measured root depth nor a crustal boundary map.

[`MountainRange.step`](../../backend/app/range_model.py) also subtracts
deflection, but measures the net load **since the beginning of that step**
and later pins the outlet elevations. An edit made before stepping would
already be in the baseline. Call the function directly for this experiment.

The example uses a round cap of rock tapering to zero 40 km from the summit.
Start with the cap and its sag. At each slider stop apply the corresponding
fraction of the full removal to that same initial state. Beyond the cap the
ground moves solely because the plate bends. At 52 km that removes about
45 m of sag, enough to expose the marker.

| Rock removed at centre (m) | Inferred base rise (m) | Summit elevation (m) | Shore interval (km from centre) |
| ---: | ---: | ---: | ---: |
| 0 | 0 | 1,042 | 48–52 |
| 250 | 19 | 812 | 52–56 |
| 500 | 39 | 581 | 56–60 |
| 750 | 58 | 351 | 56–60 |
| 1,000 | 78 | 120 | 60–64 |

The table rounds each column independently, so differences calculated from
the displayed heights can be off by 1 m. From 500 to 750 m of removal, the marker rises from
about 17 to 29 m above water while the shore stays in the 56–60 km interval.

Read from the right-hand sea toward land to the first sample above zero.
Report that sample and its wet neighbour. If the interval repeats, report
“same interval at this scale”. If the sea edge is dry or no land is found,
report “no shore in view”. This is a crossing on one profile. It does not
establish ocean connectivity elsewhere or predict a global sea-level change.

### Reproduce from the repository root

Engine revision `2439bad0`, default gravity, 129 × 129 samples at 4 km spacing.
The inputs are deterministic. After setup, run this to print each row above,
followed by the surface change at the summit and the height at the marker (m).

```bash
PYTHONPATH=backend backend/.venv/bin/python - <<'PY'
import numpy as np
from app.range_tectonics import flexure

x = np.arange(-64, 65) * 4  # km
r = np.hypot(x[:, None], x[None, :])
cap = 500 * (1 + np.cos(np.pi * np.minimum(r / 40, 1)))
bare = 120 - 4 * np.maximum(x - 32, 0)  # m
sag = flexure(cap, 4000)
before = bare + cap[64] - sag[64]

np.testing.assert_allclose(flexure(0 * cap, 4000), 0)
np.testing.assert_allclose(sag, -flexure(-cap, 4000), atol=1e-9)
np.testing.assert_allclose(flexure(np.full((32, 32), -1000.), 4000), -1000 * 2700/3300)
for removed in range(0, 1001, 250):
    L = -cap * (removed / 1000)
    D = flexure(L, 4000)
    z = before + L[64] - D[64]
    i = np.flatnonzero(z > 0)[-1]  # right edge is wet at all five stops
    print(removed, -D[64, 64], z[64], x[i], x[i+1], z[64] - before[64], z[77])
PY
```

Zero load gives zero deflection and reversing the load reverses the sign.
The [uniform-load control](../../backend/unit_tests/test_range_tectonics.py)
also checks magnitude. Uniform removal of 1,000 m lifts the plate by
`1000 × 2700 / 3300 ≈ 818 m` and lowers the surface by 182 m. The localized
cap gives a smaller central rise because the surrounding plate supports part
of the load. The 78 m result depends on this footprint, grid and rigidity.

## What a page would need

- **Small issue for the lesson.** Add a proposed `/lessons/floating-crust`
  entry in [the catalog](../../frontend/src/lessons/lessonCatalog.ts) and
  [LessonsApp](../../frontend/src/lessons/LessonsApp.tsx). Use `IntroScreen`,
  `Wizard` with `canContinue`, `LessonSlider`, localized text, `useIdleTimeout`
  and `Ended`. Draw the section from the engine results. Warm the initial
  and target values in order, sharing requests with the slider. Keep the last
  section visible while updating and ignore stale replies.
- **Small issue for the adapter.** Follow the stateless rain sandbox in
  [lesson_routes.create_router](../../backend/app/lesson_routes.py).
  A proposed `GET /public/lessons/floating-crust` takes only removal in metres.
  Validate and snap to the five stops in [lesson_params](../../backend/app/lesson_params.py)
  on both worker and [hosted proxy](../../backend/app/hosted.py). Register
  and rate-limit the route there. Return distance, surface elevation, base
  displacement and the shore interval or absence. No writable student world,
  new save fields or shared planet controls are needed.

### Separate options for the owner

| Follow-up | Size and boundary |
| --- | --- |
| Substitute an ice sheet | **Small issue** for a separate equilibrium column exercise. Use the [lithosphere helpers](../../backend/app/lithosphere.py) described below. |
| Show a changing absolute root in a regional simulation | **RFC-sized** if it requires tracking crustal thickness, its lower boundary and material transfers through regional deformation and erosion. |
| Show delayed rebound after melting | **RFC-sized** for a time-dependent response with load history, a relaxation law and validation against uplift over time. No years slider in the equilibrium lesson. |
| Couple retreating ice to a moving sea | **RFC-sized** for a regional demonstration that accounts for meltwater, ocean connectivity, changing water loads and flexure together. |

For ice, `grounded_ice_load_kg_m2` uses ice thickness, the bed before ice
depression, sea level and an ocean mask. It subtracts displaced seawater
where connected, so floating ice adds zero. Pass the resulting kg/m² to
`ice_load_deflection` with crust and mantle-lithosphere thicknesses and
crust density. It uses `isostatic_elevation` to compare loaded and unloaded
columns with tracked thickness. Its sign is **negative for sinking**.
Removing the ice restores the bed with unchanged crustal thickness.
This local balance omits bending of neighbouring columns. Keep it separate
from the rock calculation to avoid compensating twice or treating ice as rock.
See the [flotation and deflection checks](../../backend/unit_tests/test_lithosphere.py).

### Further reading

Steven Earle’s *Physical Geology*, second edition, connects
[isostasy and rebound (§9.4)](https://opentextbc.ca/physicalgeology2ed/chapter/9-4-isostasy/)
to [local sea-level change (§17.4)](https://opentextbc.ca/physicalgeology2ed/chapter/17-4-sea-level-change/).
The [foreland basin in §21.4](https://opentextbc.ca/physicalgeology2ed/chapter/21-4-western-canada-during-the-mesozoic/)
gives context for bending beside a range. The example makes no reconstruction
of that basin. Leave the mineral-density calculation in Exercise 9.4 as optional
reading so the lesson has one prediction.
