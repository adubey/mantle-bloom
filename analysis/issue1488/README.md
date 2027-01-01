# Why deep basins lost capacity on seed 982386171

## Result

Net sediment redistribution explains about 79% of deep capacity loss
on both trajectories. Volcanic and magmatic buildup more than offset the
space opened by plate processes, contributing another 21% on balance.
These results describe the historical model before
[PR #1490](https://github.com/adubey/mantle-bloom/pull/1490).

| Metric | Original @ 804939c8 | Tuned @ fe44d63d | Δ | Variability / noise | Target | Status |
|---|---:|---:|---:|---|---|---|
| Deep capacity loss (million km³) | 48.538 | 54.444 | +5.905 | One seed | Reproduce saved profiles | PASS |
| Sediment contribution (%) | 78.97 | 79.04 | +0.08 pp | Half-run shares 58–108% | >50% in both full runs | PASS |
| Tectonic phases including igneous activity (%) | 21.05 | 21.00 | −0.05 pp | Changes sign by half | >50% in both full runs | FAIL |
| Absolute volume closure error (km³) | <0.01 | <0.01 | <0.01 | Floating point | <0.01 | PASS |
| Population effect of tuning | 1 world | Same world | — | No independent seeds | Generalization | INCONCLUSIVE |

The dominance test is descriptive. A failure here means the process
did not dominate. See [issue #1488](https://github.com/adubey/mantle-bloom/issues/1488)
for coordination and [budget.json](budget.json) for the signed budgets
in km³, with one row per million years and separate gross contributions.
The recorded plan follows the reproduction notes.

### Which processes filled the basins?

Positive numbers consume space. Negative numbers open space. Values
are cumulative million km³ below the first kilometre at the original
waterline. All values use the model's node accounting areas.

| Direct contribution | Original | Tuned |
|---|---:|---:|
| Net sediment movement | +38.329 | +43.034 |
| Eruptions and volcanic plains | +64.343 | +72.760 |
| Plumes and magma transport | +7.238 | +7.728 |
| Plate column updates and overflow | −42.385 | −44.110 |
| Boundary retreat, advance and gap filling combined | −19.642 | −22.865 |
| Other plate processes including faults and topology | +0.664 | −2.078 |
| Ice loading | −0.008 | −0.024 |
| **Total** | **+48.538** | **+54.444** |

The tuned run's extra 5.905 million km³ consists of +4.705 from
sediment, +8.908 from the igneous phases, −7.690 from the plate
phases and −0.017 from ice. The last three combine to +1.200.
Direct volcanic activity adds relief at vents and over surrounding
plains. Plate phases include any magmatism internal to their column
updates. Treat these as measurements of the executing phases, not
a split by the ultimate source of every parcel of rock. For example,
retreat removes nodes and filling gaps restores area. Their individual
numbers depend on when footprint changes are measured.

### Gross movement and net change

The sediment subtotal is deposition after removal (+662.216, +680.863)
plus removal (−623.888, −637.829). For each step the model writes a
combined change. The probe reconstructs a removal-only bed from the
same columns and isostatic response. It checks that applying the full
column change reproduces the actual pre-ice bed within 1e−7 m.
Using deposits alone first gives +661.676 and +680.245. The net is
independent of that ordering.

In the tuned arm, 345.44 of gross deposition came through the marine
pathway and 318.91 through coastal leveling. These labels refer to
placement routes. Coastal leveling includes submarine material retained
at its source when no sink can accept it. The probe allocates each
receiver's bed change in proportion to deposited volumes after overflow,
excluding the tracer column. Material can be removed and redeposited
many times. These volumes cannot identify the net contribution of an
individual slider or distinguish all marine recycling from fresh input.

The first and last 10 Myr give sediment shares of 59.4% and 107.5% in
the original and 58.2% and 104.0% in the tuned run. In the second
half, the other processes in combination opened space. The full-column
shares are 82.6% and 85.5%. Restricting to steps 101–2,000 reproduces
the earlier 44.874 and 50.755 million km³ of deep capacity loss.

### Implications and limitations

The first 50 original steps give 1.65 km³/yr of net sediment-related
capacity loss and 3.39 km³/yr of total deep capacity loss. In contrast,
[the erosion comparison](https://github.com/adubey/mantle-bloom/blob/501e7b065e112a6f146ff0ae075bac8295288242/analysis/issue1471/README.md)
measures rock flux on ocean nodes more than 1 km below the live level.
It found net deep gain fell only from 5.5 to 5.3 km³/yr despite much less
gross churn. The direct volume budget includes all depressions and measures
the bed after isostatic adjustment against a fixed datum. The two metrics
answer different questions.

First repeat the comparison on the new erosion model while measuring
both quantities together. Use fresh reference outputs for that revision.
Then separate offshore export from marine recycling and vent additions
from volcanic plains. This one-world exercise checks accounting and
history (principles 4, 6, 9 and 10). It establishes neither the physical
realism of the fluxes nor the effect of disabling any process. The logs
include lake routing, glacier drainage and ice depth warnings.

### Reproduction and validation

Use seed 982386171 at 85.06 Myr, SHA-256
`2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`.
Use the recorded [parameter blocks](../issue797/seed982386171-10k/candidates.json),
density 4, full steps, marine settling and coastal leveling 1, saved
ocean and glacier erosion 2. Set DRIVER to the absolute path of
[deep_basin_982.py](../../bin/debug/deep_basin_982.py) alongside
the replay helpers. AB contains the original paired trial outputs.
SEA contains profiles.json from profile_basins_982.py. Use absolute
paths for SAVE, AB, SEA and OUT. Check available memory before each run.

```sh
# Candidate model tree at fe44d63d
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$AB" "$SEA" "$OUT" experiment
# Control model tree at 804939c8
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$AB" "$SEA" "$OUT" control
# Analysis tree
backend/.venv/bin/python bin/debug/score_deep_basin_982.py "$OUT" "$SEA" > budget.json
```

All 4,000 steps matched the recorded year and plate count, water level
within 1e−7 m, corrected exposure within 0.01 km² and grid fraction
within 1e−8 pp. Both capacity integrals matched all 40 checkpoints to
0.01 km³. The model code was unchanged. The candidate took 15,133 s
(2.44 GB peak RSS) and the control 15,302 s (2.15 GB peak RSS).
A corpus build was present at each launch. The candidate ran under
an approved compute override. Timings describe cost only.

## Plan before measurement

Repeat the [original two arms](../issue797/seed982386171-10k/long-ab/README.md) under their own model
revisions and settings. The primary comparison is the tuned world.
Keep the fork's waterline fixed for measurement only. Track volume
below that level minus 1,000 m using the solver's node areas, with
the entire column as a sensitivity check. Positive values denote
lost space. Use 2,000 steps of 10 kyr per arm. Also compare steps
101–2,000 to the [previous depth check](../issue797/seed982386171-10k/long-ab/sea-level/README.md).

Measure changes at phase boundaries. Separate gross deposition after
removal from net sediment redistribution, ice loading and final caps.
Measure plate deformation, boundary retreat and advance, faulting,
topology, gap filling, magma, plumes and volcanic activity separately.
Report opposed flows as signed contributions. Expect combined sediment
redistribution and column adjustment to explain most of the loss.
A process dominates if its net contribution exceeds half the measured
loss, and is robust if the same holds across both arms. Evaluate
sensitivity to order of applying removal and deposition and to time
interval. Cumulative volume must close within 0.01 km³, with original
per-step level, plate count, land and all saved capacity checkpoints
reproduced. This measures direct contributions on the actual trajectory,
not feedbacks from disabling a process.
