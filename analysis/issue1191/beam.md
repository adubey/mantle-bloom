# Can guided mantle flow follow the first 50 Myr of breakup?

The [200 Myr continuation](beam200.md) resumes both surviving histories
from this experiment and compares them with the same control through today.

## Test fixed before running

Start at the same reconstructed seed 6 save as the [age comparison](ages.md).
Run five intervals of ten 1 Myr steps. Retain two histories after each
interval. From each survivor try three settings for the fitted mantle
flow, rift strength and slab pull. Allow one setting to defer stochastic
collision mergers. Keep the seed, timestep, terrain resolution, contact
drag, slab inventory at the start and climate settings matched. No
prescribed rotations, land editing or position resets.

Minimise the sum over all checkpoints of four equally weighted losses.
Use the mean great-circle error of 52 sites divided by 1,000 km, the
mean norm of the 10 Myr displacement-vector error divided by 500 km,
one minus area-weighted land intersection over union, and one minus
boundary F1 within 3 degrees. Use 3D chord differences in the fixed
Earth frame for the vector term, equivalent to a scale of 5 cm/year.
Report all components and compare to the reconstructed control and
the earlier tuned Atlantic experiment. Count a win over both only if
the cumulative loss, final mean site error and final land mismatch
all improve. This is a calibration against known destinations.

## Results

The winning history was **CCCCC**. It won on cumulative loss and final
land overlap. The lowest final site error alone belonged to CCCAC at
222 km. Both histories descend from the same 170 Ma state. A greedy
choice would also have selected C each time in this experiment. We
have evidence for the guidance, but no measured gain from keeping a
second history on this seed.

| Age | Kept paths | Mean site error | Interval vector error | Land overlap | Boundary F1 | Plates, simulated / target |
|---|---|---:|---:|---:|---:|---:|
| 190 Ma | C, A | 39 km | 0.39 cm/yr | 80.8% | 86.7% | 12 / 14 |
| 180 Ma | CC, CA | 31 km | 0.48 cm/yr | 77.3% | 62.4% | 13 / 13 |
| 170 Ma | CCC, CCA | 91 km | 0.99 cm/yr | 74.2% | 51.7% | 12 / 17 |
| 160 Ma | CCCC, CCCA | 134 km | 0.86 cm/yr | 72.5% | 49.1% | 11 / 20 |
| 150 Ma | CCCCC, CCCCA | 234 km | 1.24 cm/yr | 68.4% | 40.3% | 12 / 23 |

The 150 Ma land and motion test passes the three conditions in
`50a115cc`. Boundary F1 still falls by 46 percentage points from 190 Ma
to 150 Ma. The [maps](../../docs/data/pangaea-beam.png) show why a good
land match alone cannot validate the oceanic plate network.

| Run | Cumulative loss ↓ | Final mean error | Last vector error | Land overlap | Boundary F1 | PaleoDEM overlap |
|---|---:|---:|---:|---:|---:|---:|
| Matched control FFFFF | 4.650 | 2,684 km | 7.63 cm/yr | 33.6% | 28.9% | 33.3% |
| Archived free control | 4.658 | 2,707 km | 7.49 cm/yr | 32.1% | 30.0% | 32.9% |
| Archived fixed Atlantic | 4.565 | 2,703 km | 8.04 cm/yr | 29.5% | 27.2% | 30.2% |
| Guided CCCCC | 1.172 | 234 km | 1.24 cm/yr | 68.4% | 40.3% | 50.8% |

At 150 Ma the guided median errors in km are 231 in North America, 332
in South America, 405 in Africa, 44 in Europe, 193 in Asia, 222 in India,
75 in Australia and 215 in Antarctica. None of the regional medians
crossed 1,000 km at any scored age. These sites were used for calibration.
The southern separation stayed at 1,437 km. The northern pair reached
3,527 km against 3,378 km in the reconstruction.

The winning background fields reached sampled speeds of 23.0, 34.6,
33.2, 31.8 and 38.6 cm/year on 2,000 equal-area points. These peaks
measure the sum of the fitted centres alone. The 15 cm/year cap applies
to desired site motion. The fit permits strong local mantle flow and
changes it abruptly every ten steps. We have not established whether
those fields or the large strength changes are physically plausible.

The search and matched control ran sequentially in 595 seconds with
a peak resident size of 454 MB. At all five checkpoints the selected
saves reloaded with the recorded scores and a closed slab ledger.
Replaying the frozen weights without any fitting took 66 seconds. All 52
site coordinates at every checkpoint matched the selected path exactly.

## How the search works

This diagnostic changes the input to the existing torque solver. It does
not prescribe plate angular velocities or move terrain to match the target.
The simulator decides which plates split, where they split and how they move.
The [search](../../bin/debug/pangaea_beam.py) starts with the 12 plates,
46 seeded slab contacts and inherited rifts of the [reconstructed
control](pangaea200.md). It uses the seed 6 starting save, density 1,
0.5× contact drag, slab-driven flow and no climate updates. The fitted
background field supplements slab-driven flow.

At each checkpoint the harness reloads each surviving save into a separate
copy to fit the next interval. It aims each of the 52 current sites at its
next reconstructed position along a great circle, capping the desired
correction at 15 cm/year. It measures the change in the solver's initial
velocity vectors from each of 42 evenly distributed convection centres.
These responses use a common intermediate slab pull fraction of 0.36.
A regularised least-squares fit assigns a signed strength to each centre.
The field stays fixed in geographic coordinates for ten steps. The next
interval fits a new field from the state that actually arrived.

Each parent produces three children. A letter records one 10 Myr choice.
Strengths are fractions of the per-centre cap of 16 cm/year **before**
the gain below. Overlapping centres can drive much faster local flow.
Capacity scales the starting rift strength parameter `k_cap` of 0.2116.
The factors never compound across intervals.

| Choice | Fitted flow gain | Rift capacity | Slab pull fraction | Collision mergers |
|---|---:|---:|---:|---|
| A | 1.0 | 1× | 0.72 | Normal |
| B | 0.8 | 2× | 0.36 | Normal |
| C | 1.0 | 4× | 0.18 | Defer eligible random mergers |

For C, the single-process harness lets the normal collision clock and
random draw run, records the pair that would have merged and suppresses
that choice for the step. It keeps the deep-overlap backstop. The hook
is scoped to the interval and leaves no change in the application.
All branches use the same seed. Changing a plate ID or contact history
can still change which random draws apply. These bundled options cannot
isolate the effect of any one intervention.

The first round evaluates three children. The next four evaluate six
each. At every round the two lowest cumulative losses survive, with ties
broken alphabetically. Both survivors can come from one parent. We trace
the final winner back through its actual ancestors. The search evaluates
27 guided intervals out of a tree with 243 possible complete paths.
A separate control F runs five intervals with identical save and reload
timing and no guidance. It never competes for a beam slot. The original
free and fixed-flow runs are additional comparisons from archived saves.
Their simulator revision and uninterrupted stepping differ from F.

## Measurements

* [Motion and land](ages.md) use the original 52 sites and half-degree
  coastlines with no alignment. We compare both endpoints of each 10 Myr
  interval. Subtracting the two Earth-centred displacement vectors
  penalises speed and direction together. This is an interval average,
  not the instantaneous speed at the end. All sites count equally.
* The [boundary extractor](../../bin/debug/pangaea_boundaries.py) resolves
  topological polygons in [Merdith et al. (2021) v1.2.4](https://zenodo.org/records/13635864)
  under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  The [scorer](../../bin/debug/pangaea_score.py) samples each map on the
  same 1° grid. In the simulation each sample takes the nearest terrain
  node's plate ID. Changes in ID across adjacent cells locate boundaries.
  Edge lengths follow the spherical grid. We exclude edges touching the
  five unassigned samples at 160 Ma on both maps. The harmonic mean of
  the two fractions of edge length within 3° of the other map gives F1.
  This coarse measure ignores polarity, boundary type and plate identity.
  It cannot establish that the right oceanic plate survived.
* The score averages the four scaled errors at each age and sums those
  five averages. Its scale is specific to this test. We also checked
  [Scotese and Wright dry land](ages.md#what-the-maps-and-sites-measure)
  after selection. This secondary reference contributes nothing to the fit.

## Reproduce

Use the 200 Ma starting world and 10 Myr samples from the
[control and fixed Atlantic experiments](atlantic.md#reproduce).
Set `CONTROL` and `ATLANTIC` to their respective `reconstructed` and
`atlantic` directories. Use the [age comparison procedure](ages.md#reproduce)
to prepare `REFERENCES` with the coastlines, 52-site tracks, archived
replays and PaleoDEM archive. Only coastlines and `sites.npz` are needed
for the search. Use a fresh directory outside Git for `OUT`. Check the
[compute budget](../../.agents/skills/compute-budget/SKILL.md) before each
run and run sequentially. Use the simulation code from `844ed38a` with
these scripts. The results depend on the solver revision.

```sh
.venv-plates/bin/python bin/debug/pangaea_boundaries.py "$DATA/Merdith.zip" "$OUT"
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/pangaea_beam.py "$CONTROL" "$REFERENCES" "$OUT"
backend/.venv/bin/python bin/debug/pangaea_beam_report.py \
  "$CONTROL" "$ATLANTIC" "$REFERENCES" "$OUT" \
  --scores analysis/issue1191/beam.json --png docs/data/pangaea-beam.png
```

Repeat the search command to resume at the last completed round. Each path
has a `.bloom` world and a matching `.npy` site array. Keep them together.
The stage JSON files record the parent fits and both survivors. To replay
only the winning path, run the boundary extractor and then use the command
below. This skips fitting and selection, checks each recorded metric and
deferred merger, and writes the replay to its own subdirectory.

```sh
PYTHONPATH=backend backend/.venv/bin/python bin/debug/pangaea_beam.py \
  "$CONTROL" "$REFERENCES" "$OUT" --replay analysis/issue1191/beam.json
```

The [record](beam.json) contains the fixed settings, input checksums,
centre weights, rejected candidates, all component scores and regional
errors. Full saves, maps, reference archives and the animation stay local.

## Merger sensitivity

After observing deferrals among the 170 Ma candidates we added a separate
check. If the winning trajectory defers any mergers, repeat its five
choices and frozen flow weights with ordinary collision decisions. Add
`--allow-mergers` to the replay command. Compare the final site error,
land overlap, boundary F1 and cumulative loss. This checks the effect of
the decision in the selected history. It does not rerun selection or
test generality across seeds.

The [ordinary-merger replay](beam-mergers.json) let plates 2 and 4 merge
at elapsed 24 Myr. The winner had deferred this pair at 24 and 26 Myr.
Keeping that decision in the simulator's hands had little effect on
the final inland-site and land scores. The largest change was in
boundary F1. This comparison holds the fitted forces' inputs fixed even
after the simulated state diverges.

| Merger treatment | Cumulative loss | Mean site error | Land overlap | Boundary F1 |
|---|---:|---:|---:|---:|
| Defer in C | 1.172 | 234 km | 68.4% | 40.3% |
| Ordinary draws | 1.198 | 233 km | 68.1% | 36.5% |
