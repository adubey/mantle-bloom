# Effect of the erosion update on seed 982386171

[PR #1490](https://github.com/adubey/mantle-bloom/pull/1490) reduced gross marine
erosion by 92% and sediment-driven shallowing by 18–19%. Deep basins still
lost about 3.5% **more** capacity over 20 Myr because igneous activity
filled more space and plate processes opened less. Exposed land declined
more slowly even though sea level rose at least as much.

| Metric | Control (before @ bfce3cc6) | Experiment (after @ f631d80a) | Δ | Variability / noise | Gate / target | Earth / paper ref | Status |
|---|---:|---:|---:|---|---|---|---|
| Deep loss, tuned (million km³) | 52.360 | 54.229 | +1.869 (+3.57%) | Half deltas +1.393, +0.477 | ≥10% less | Same save | FAIL |
| Deep loss, original (million km³) | 47.077 | 48.705 | +1.629 (+3.46%) | Half deltas +2.143, −0.514 | ≥10% less | Same save | FAIL |
| Gross marine erosion, original, first 50 steps (km³/yr) | 178.49 | 9.93 | −168.56 | Published rounding | Reproduce 178 → 9.9 | [#1471](../../issue1471/README.md) | PASS |
| Absolute phase closure (km³) | <0.01 | <0.01 | <0.01 | Floating point | <0.01 | Accounting identity | PASS |
| General effect on deep basins | 1 seed | Same seed | — | No independent replication | Reproducible across seeds | — | INCONCLUSIVE |

The 10% threshold is a diagnostic for this seed, recorded before running.
It is not a merge criterion for the erosion work. Each rift setting had
more loss after the update in only 10 of 20 paired million-year intervals.
These intervals share history and cannot estimate between-world variability.

## What took up the space?

Signed changes below 1 km at the **opening** sea level (−2,276.028 m),
in million km³. Positive values consume space. Negative values open it.
The model updated its own water level normally. The diagnostic integrates
node area times excess depth over all depressions, without a connectivity
filter or ice displacement. It measures geometry independent of sea level rise.

| Contribution | Tuned before | Tuned after | Δ | Original before | Original after | Δ |
|---|---:|---:|---:|---:|---:|---:|
| Sediment deposition less removal | 40.298 | 32.478 | −7.820 | 37.190 | 30.624 | −6.566 |
| Igneous activity | 78.980 | 84.027 | +5.047 | 71.298 | 77.936 | +6.638 |
| Plate processes | −66.902 | −62.251 | +4.651 | −61.411 | −59.855 | +1.557 |
| Ice load | −0.017 | −0.025 | −0.008 | −0.0003 | 0.000 | +0.0003 |
| **Deep capacity lost** | **52.360** | **54.229** | **+1.869** | **47.077** | **48.705** | **+1.629** |
| First 10 Myr | 28.860 | 30.252 | +1.393 | 27.543 | 29.685 | +2.143 |
| Last 10 Myr | 23.500 | 23.977 | +0.477 | 19.534 | 19.020 | −0.514 |
| Full column, all depths | 49.552 | 58.218 | +8.666 | 44.807 | 53.578 | +8.770 |

After the update, sediment explains **59.9%** (tuned) and **62.9%**
(original) of the deep loss, down from 77.0% and 79.0%. Net igneous
and plate effects explain almost all the rest. The eruption phase alone
accounts for +5.408 and +6.608 million km³ of the differences. This is the
first place to investigate the offset. Direct phase accounting describes
the paths the worlds took. It cannot establish that the erosion law
directly increased melt production. Plate histories and geography diverge.

In the tuned pair, gross geometric filling from deposition fell from
679.805 to 65.572 million km³, but deepening from removal fell from
639.506 to 33.094 million km³ as well. Most of the reduction cancels
within the sediment budget. The [phase method](../README.md) applies
removal first. Reversing this order leaves net sediment unchanged.

Gross seafloor and coastal removal fell from 195.04 to 15.19 km³/yr
(tuned) and from 188.27 to 14.81 (original). The same sediment can move
many times. Net rock gain in live ocean water deeper than 1 km changed
from 8.52 to 8.58 and 7.61 to 7.91 km³/yr. For the original first 50
steps it was 5.47 to 5.29, consistent with [the short study](../../issue1471/README.md).
Net rock flux uses the waterline at each erosion solve. Capacity also
depends on where the load lands, how the crust responds isostatically,
and which columns cross the fixed depth threshold.

The [earlier results](../README.md) predate the polar-ice change. Direct
comparison to those would show only −0.215 million km³ for tuned rifts
and +0.167 million km³ for original rifts. The matched before runs here
hold the ice code fixed and isolate the merge boundary.

## Land and turnover

| Metric | Tuned before | Tuned after | Original before | Original after |
|---|---:|---:|---:|---:|
| Sea level rise (m) | 155.84 | 157.27 | 131.29 | 143.13 |
| Grid land fraction drift (percentage points) | −1.564 | −0.861 | −1.275 | −0.351 |
| Overlap-corrected exposed area change (million km²) | −7.456 | −3.990 | −5.951 | −2.120 |
| Rifts + fragments − deaths | 5 + 2 − 4 | 3 + 1 − 3 | 0 + 2 − 4 | 0 + 2 − 4 |
| Plates at 105.06 Myr (start 12) | 15 | 13 | 10 | 10 |

Land and sea changes compare means over the first and last 1 Myr.
On this seed the post-merge tuned law kept turnover closer to balance
while the original law retained more land. Both lost land. A lower sea
level rise cannot explain the improvement in land retention.

## Continental material and [issue #304](https://github.com/adubey/mantle-bloom/issues/304)

The full deep-subduction ledger is available for all four runs. The
host split was added after the tuned pair began, so both original-rift
runs also measure continental tracer transfer across each erosion solve
and partition each deep sink by host type at retreat or craton attrition.
The net export measure subtracts continental sediment returning from
oceanic hosts. Oceanic crust can be exposed and continental crust can
be submerged. Delivery to seawater and transfer onto oceanic crust
therefore answer different questions.

| 20 Myr mean or stock change | Tuned before | Tuned after | Original before | Original after |
|---|---:|---:|---:|---:|
| All deep subduction (km³/yr) | 1.750 | 1.375 | 1.537 | 1.182 |
| Net export by erosion to oceanic hosts (km³/yr) | — | — | 2.720 | 1.464 |
| Trench consumption on oceanic hosts (km³/yr) | — | — | 1.535 | 1.180 |
| Trench consumption on continental hosts (km³/yr) | — | — | 0 | 0 |
| Craton attrition (km³/yr) | — | — | 0.0025 | 0.0026 |
| Continental stock change on oceanic hosts (million km³) | +38.141 | +23.274 | +33.236 | +15.196 |

Net export fell 46.2% and oceanic-host trench consumption fell 23.1%
with original rifts. These rates went from 0.0242% to 0.0130% and
0.0137% to 0.0105% per Myr of the world's initial 11.232 billion km³
continental inventory. There were 8.228 billion km³ on the surface at
the fork, including 18.601 million km³ on oceanic hosts. The stock
change includes all processes, including changes of host type. In
the original post-merge run it exceeded net erosion export less
oceanic-host trench losses by 9.51 million km³. That residual merits
a separate breakdown before attributing stock changes to erosion.

The post-merge rates show no excessive recycling on this window
relative to the issue's 7.5 km³/yr offshore delivery and 1.65 km³/yr
trench benchmarks. The offshore benchmark describes delivery to the
ocean and is only a scale reference for net host transfer. Lower rates
alone do not establish calibration. The [issue discussion](https://github.com/adubey/mantle-bloom/issues/304#issuecomment-8217152728)
distinguishes administrative closure from acceptance. This single seed
at one step length cannot establish multi-seed 500 Myr behavior or
timestep convergence.

## Reproduction and validation

The [comparison data](comparison.json) use `experiment` for tuned rifts
and `control` for original rifts. Within each setting, `before` and
`after` identify the erosion models. Use separate prepared model trees
at the two revisions. Point `DRIVER` at this analysis checkout's
`bin/debug/compare_basin_1490.py` and use the same absolute `SAVE` and
empty output root `OUT` across runs. Run once per pair of labels from
the corresponding model root, checking capacity before each run.

```bash
python3 bin/compute_budget.py check --run sim --gb 3
PYTHONPATH=backend backend/.venv/bin/python "$DRIVER" "$SAVE" "$OUT" "$REVISION" "$ARM"
# Once all four finish, from the analysis checkout
PYTHONPATH=backend backend/.venv/bin/python bin/debug/score_basin_1490.py "$OUT" --verify "$SAVE" > comparison.json
```

| Run in order | Time (h) | Peak RSS (GiB) |
|---|---:|---:|
| Tuned after | 3.99 | 2.46 |
| Tuned before | 4.03 | 2.16 |
| Original after | 3.79 | 2.13 |
| Original before | 3.91 | 2.24 |

All runs completed without restart or exclusion. The runs were serial
with other jobs sharing the machine. Times include instrumentation
and checkpoint writes. Raw saves and the checksum manifest stay private.

Following [design principles 6 and 9](../../../docs/design-principles.md),
the scorer checks the ledger, phase closure, plate counts and independent
geometry. All 80 checkpoint hashes matched. Recomputed capacity and
exposed area agreed to within 0.01 km³ and 0.01 km², respectively.
The maximum relative continental imbalance was below 6 × 10⁻¹⁵.
Tagged deep sinks reconciled with each original-rift ledger increment.
No additional sediment was discarded by the deposition control.
The driver checked the four recorded fluxes against the model cache on every
post-merge step. The model logged lake depth-cap overflow routed through
lakes, a reason to keep the water and geometry diagnostics separate.

End-state maps showed local changes around coasts and plate boundaries,
especially in the southwest on the tuned pair. The broad wind belts
persisted. Changed plate-map pixels covered 19.2% (tuned) and 19.3%
(original), including labels and plate colors. The renderer emitted a
HEALPix neighbour warning. No obvious map seam appeared on inspection.

## Comparison plan

Use the [historical basin budget](../README.md) as context. The newer
polar-ice changes affect this world, so isolate [#1490](https://github.com/adubey/mantle-bloom/pull/1490)
by comparing its first parent `bfce3cc6` to the merged model `f631d80a`.
Repeat the paired erosion test under both tuned and original rifts.
The later slab-scorer change leaves the application and Rust code identical.

Use the original density-4, 85.06 Myr save for every arm, SHA-256
`2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`.
Apply the recorded candidate and control rift settings explicitly.
Use ocean deposition and coastal leveling 1, ocean and glacier erosion 2,
all other settings as saved. Run 2,000 full 10 kyr steps per arm to
105.06 Myr. Keep the original waterline for capacity diagnostics only.

The primary outcome is the difference in lost space below 1 km in
million km³ and as a percent of the pre-merge loss. Expect a large
reduction in gross submarine and coastal erosion, but a smaller change
in net capacity loss (under 10%) given the published short run. Flag
a reduction of at least 10% as material on this seed, and report
direction and magnitude for each rift law, both 10 Myr halves and the
full water column. Compare the old and new sediment, volcanic and plate
contributions and measure the live deep sediment flux separately.
Report land, sea level and turnover as secondary outcomes. The prior
1 Myr blocks varied by several million km³. No independent seeds enter
this comparison. A difference near the cutoff is descriptive only.

Require cumulative phase closure within 0.01 km³, verify saved capacities
against independently loaded checkpoints and reconcile births and deaths.
Check the new erosion diagnostics against reconstructed rates and the
published short window. Keep raw outputs private.
