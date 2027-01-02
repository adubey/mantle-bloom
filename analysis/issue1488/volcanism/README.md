# Volcanic relief in deep basins on seed 982386171

Eruptions raise entire oceanic cells and the surrounding seafloor. In
the tuned post-merge world, 93.5% of their direct deep capacity loss
occurred 1–3 km below the opening sea level. The extra 5.408 million km³
relative to the pre-merge trajectory came from **more eruptions**,
primarily at vents with a decompression-melting history. Average loss
per event actually fell.

| Metric | Control (before @ bfce3cc6) | Experiment (after @ f631d80a) | Δ | Variability / noise | Gate / target | Reference | Status |
|---|---:|---:|---:|---|---|---|---|
| Volcanic plain share | 39.42% | 40.01% | +0.59 pp | 38.7–40.8% by Myr | >50% | Prior prediction | FAIL |
| Oceanic crust share | 98.63% | 98.71% | +0.08 pp | 97.9–99.3% by Myr | >50% | Prior prediction | PASS |
| Sum of absolute phase errors (km³) | <0.001 | <0.001 | <0.001 | Rounding | <0.01 | [Archived comparison](../erosion-1490/README.md) | PASS |
| Eruptions | 43,285 | 47,144 | +8.9% | Increase in 17 of 20 intervals | Generalization beyond this seed | One paired trajectory | INCONCLUSIVE |

## Why a submerged eruption takes up so much space

At the saved multiplier of 1.0, [volcanism](../../../backend/app/hydroclimate/volcanism.py)
raises the whole cell by up to **300 m**. Every eruption also builds
a **60 m** apron at the vent tapering to zero at **120 km** on that
plate. Overlapping aprons take the maximum within a step and can
accumulate across steps. Density 4 gives an effective vent footprint
of about 3,858 km² here (global point uplift divided by event count
and 0.3 km). The apron raised 7.65 cells per event on average,
counting each recipient once per step including the vent.

[The isostatic calculation](../../../backend/app/lithosphere.py)
solves for the crust needed to support the prescribed relief. Away
from clipping and the water-loading transition, each metre of submerged
oceanic uplift requires (3250 − 1000)/(3250 − 2900) = 6.43 m of crust.
Thus the 300 m rise takes 1.93 km of crust and the apron at the vent
can add another 0.39 km. The eruption code sets relief directly without
drawing down a local melt reservoir. It can build on crust already
emplaced at a spreading boundary. These observations motivate a magma
supply check. They do not establish double counting of the same material.

| Direct additions, million km³ | Before | After |
|---|---:|---:|
| Supporting crust across all elevations | 515.671 | 566.373 |
| Surface uplift across all elevations | 80.698 | 88.599 |
| Vent contribution to deep loss | 43.279 | 46.099 |
| Apron contribution to deep loss | 28.157 | 30.745 |
| **Direct deep loss** | **71.436** | **76.844** |
| Of which, at depths over 3 km | 4.427 | 4.957 |
| Of which, at depths over 5 km | 0.018 | 0.023 |

These are accumulated flows. Supporting crust extends below the surface.
Only the surface change displaces water. The apron includes the vent
itself. Grouping by location instead, 71.2% of post-merge deep loss
occurred on an erupting cell and 28.8% on its neighbors. For each
subphase the diagnostic integrates area times change in excess depth
below the fixed −3,276.028 m cutoff. The depth bands use each affected
cell's depth just before that subphase. They describe all depressions
under the opening waterline, without testing ocean connectivity.

The [whole budget](../erosion-1490/README.md) after the merge is
+76.844 eruptions, +7.184 plumes and magma transport, −62.251 plate
processes, +32.478 sediment and −0.025 ice, or **54.229 million km³**
of net lost space before rounding. Plate processes offset much of the
volcanic gain. The eruption total alone cannot predict the outcome of
disabling volcanism.

## Why the two trajectories diverged

The erosion update left the eruption rule unchanged. The number of
simultaneously active vents, averaged using active fractions of each
step, rose from **442 to 483** (+9.4%). Eruptions per active vent per
Myr were nearly unchanged (4.90 → 4.88). The random draws produced
43,285 and 47,144 events against expectations of 43,113 and 47,153
given each trajectory's active vents. Both 10 Myr halves had more
events after the merge (+1,923 and +1,936).

Average direct deep loss per event fell from 1,650 to 1,630 km³.
Multiplying the count change by the mean of the two per-event losses
gives **+6.329 million km³**. Multiplying the change in per-event loss
by the mean count gives **−0.922 million km³**. Together they reproduce
the +5.408 million km³ difference to rounding.

| Vent history | Events before | Events after | Δ events | Δ direct deep loss (million km³) |
|---|---:|---:|---:|---:|
| Magmatic opening alone | 27,446 | 27,319 | −127 | −1.144 |
| Decompression melting alone | 13,472 | 16,634 | +3,162 | +5.477 |
| Multiple sources | 2,324 | 3,124 | +800 | +1.051 |
| Early rift alone | 43 | 67 | +24 | +0.023 |

Magmatic openings dominate absolute loss (56.3% after). Decompression
melting accounts for 82% of the net event increase. The [rift opening
code](../../../backend/app/quad_tectonics.py) ignites mostly magmatic
new cells, while [decompression melting](../../../backend/app/lithosphere_plate.py)
can reset a thinned column to 11 km of fresh oceanic crust and ignite
a vent when crust thins below 5 km. A vent can erupt repeatedly in its
0.1–1 Myr active lifetime. Source bits record history. A mixed history
cannot identify the most recent trigger. Apron attribution uses the
nearest erupting vent on the same plate, consistent with the maximum
taper. Display-only markers are excluded.

The strongest follow-up is to count new and repeat melting events
separately in old columns, stretched donors and newly inserted cells,
then compare their added crust with the later eruption budget. The
present traces establish the source of additional uplift. They do not
resolve why the changed erosion trajectory spent more time with active
melt vents, or whether the same shift occurs on other seeds.

## How much stays elevated?

| Follow-up | Before, visible | After, visible | After, matched weight |
|---|---:|---:|---:|
| 10 kyr | 97.8% | 97.8% | 99.9% |
| 100 kyr | 85.8% | 87.1% | 98.5% |
| 1 Myr | 49.0% | 53.9% | 85.9% |

For each uplifted cell, compare its later pre-eruption height with
its height before the original eruption, clipping to zero and the
original deep uplift. Weight by original cell area, exclude events
without enough follow-up time and match on plate, quad cell and
creation time. Unmatched cells count as unobserved, contributing
nothing to the visible fraction. Among matched cells the 1 Myr
value was 58.1% before and 62.8% after. Other uplift, repeat eruptions,
erosion, remapping and subsidence can change these heights. This
measures persistent relief, not tagged lava survival or net causation.

## Reproduction

Use the [original comparison](../erosion-1490/README.md) input, settings
and private four-arm archive. From each matching model root, point
`DRIVER` at `bin/debug/volcanic_basin_982.py` in the analysis checkout.
Set `REVISION` to `after` then `before` and use the same output directory.

```bash
python3 bin/compute_budget.py check --run sim --gb 3
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$ARCHIVE" "$OUT" "$REVISION"
# From the analysis checkout after both runs
python3 bin/debug/score_volcanic_basin_982.py "$OUT" > summary.json
```

[Summary data](summary.json) include 1 Myr intervals. Each replay
reproduced archived plate counts, sea level, exposed area and volcanic
phase loss on all 2,000 steps, plus full and deep capacity at every
million years. Continental ledger checks passed. The post-merge run
took 4.04 h (2.34 GiB peak RSS) and the pre-merge run 3.95 h (2.31 GiB).
The two ran serially alongside other jobs with approved memory overrides.
No runs were excluded. This analysis covers only the tuned rift setting
and the model versions on either side of [PR #1490](https://github.com/adubey/mantle-bloom/pull/1490).

## Measurement plan

Reproduce the tuned pair from the [erosion comparison](../erosion-1490/README.md)
on the same model revisions, first after #1490 and then before, starting
at 85.06 Myr and taking 2,000 steps of 10 kyr in each. Keep all model
parameters unchanged. The direct eruption phase removed 76.844 and
71.436 million km³ of deep capacity, respectively. Separate this flow
from plumes and magma transport.

As recorded on [PR #1507](https://github.com/adubey/mantle-bloom/pull/1507),
expect the 120 km aprons to account for more than half (roughly 60–80%)
of direct loss and oceanic hosts to account for most (>50%). Measure
vent and apron changes in order, with the original fixed waterline minus
1 km. Compare across both halves and the paired trajectories. The arms
share a seed. Their different plate histories do not give independent
replicates. Require the summed deep loss to match the archived phase
within 0.01 km³, verify the trajectory step by step and check the
continental material ledger.

Measure eruption counts, active exposure, relief and supporting crust,
source histories and the depth of the affected cells. Distinguish more
eruptions from more loss per eruption. Revisit uplifted cells after
10 kyr, 100 kyr and 1 Myr. Report same-cell retention separately from
the direct phase budget because cells can be removed, transferred or
reworked. No simulation change or alternate physics.
