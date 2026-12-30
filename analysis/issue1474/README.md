# Staged Rust lake settling (#1474)

After the precision fixes, the Rust solver cut lake time by **84.29%
on the young world and 90.80% on the mature world** against the pinned
[#1473 control](https://github.com/adubey/mantle-bloom/pull/1473).
Whole steps took **14.63% and 17.95% less time**. All 42 solve checkpoints
matched, including 220,106 ordered transfers.

## Final precision check

| Metric (s/step) | Control @ 5848122f | Final S3 @ 8263bc29 | Δ | Relative range, control / S3 | Gate | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| S3 young lakes | 1.217 | 0.191 | -84.29% | 0.98% / 0.17% | Reduction >5% and spread | PASS |
| S3 young step | 6.922 | 5.910 | -14.63% | 0.52% / 0.42% | No regression | PASS |
| S3 mature lakes | 2.717 | 0.250 | -90.80% | 0.79% / 3.27% | Reduction >5% and spread | PASS |
| S3 mature step | 13.854 | 11.367 | -17.95% | 0.37% / 0.12% | No regression | PASS |

| Workload and arm | Lake s/step, 1 / 2 | Step s, 1 / 2 | Peak RSS MiB, 1 / 2 |
| --- | ---: | ---: | ---: |
| Young BASE | 1.223 / 1.211 | 6.940 / 6.904 | 1,644 / 1,793 |
| Young S3 | 0.191 / 0.191 | 5.898 / 5.922 | 1,654 / 1,740 |
| Mature BASE | 2.706 / 2.727 | 13.828 / 13.880 | 1,465 / 1,469 |
| Mature S3 | 0.254 / 0.246 | 11.374 / 11.360 | 1,470 / 1,457 |

[The second review](https://github.com/adubey/mantle-bloom/pull/1476#issuecomment-8231915566)
found that widening float32 terrain before subtracting sub-cell relief could
connect two separate sinks. Widening a float32 duration also changed source
volumes. The final solver selects the reference loop when terrain, relief,
cell area, slice duration or an optional source component has a dtype other
than float64. New tests keep the two sinks separate with no split event and
book 0.30000001192092896 m³ for 0.1 m³/yr over three float32 years.

[The routing review](https://github.com/adubey/mantle-bloom/pull/1476#issuecomment-8232795412)
found two more cases outside the native solver's assumptions. With a float32
rim, widening before subtracting the floor created an ocean transfer of
0.79071044921875 m³. With separate routing and storage surfaces, selecting
the lowest member on the storage surface changed three published spill
targets. The solver now also uses the reference loop for precision-sensitive
floor, saddle or rim levels and for unequal surfaces. Regression tests check
the absence of the ocean spill, the exact ledger and trace, spill targets,
rim nodes and filled elevations.

The [final data](precision.json) compare the two revisions in fresh processes
using the same driver and workloads described below. The first round ran
the control then S3. The second reversed both build and world order.
No other heavy runs were active at any of the 12 starts. Both arms matched
the earlier digests and counts. All 1,574 audited S3 slices used Rust.
Mean process peaks fell by 22 MiB and 4 MiB. The staged rerun saw small
increases, so these short replays give no consistent evidence of a memory
improvement. The [preceding comparison](https://github.com/adubey/mantle-bloom/blob/0a1cf316/analysis/issue1474/README.md)
records the results before the scalar and terrain routing checks.

## Three-stage rerun after the first review

| Metric (s/step) | Control @ 5848122f | Stage mean | Δ | Relative range, control / stage | Gate | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| S1 young lakes | 1.219 | 0.853 | -30.07% | 0.85% / 1.70% | Reduction >5% and spread | PASS |
| S1 young step | 6.948 | 6.580 | -5.30% | 0.15% / 0.20% | No regression | PASS |
| S1 mature lakes | 2.689 | 1.506 | -44.00% | 0.26% / 1.05% | Reduction >5% and spread | PASS |
| S1 mature step | 13.951 | 12.715 | -8.86% | 0.81% / 0.87% | No regression | PASS |
| S2 young lakes | 1.219 | 0.467 | -61.69% | 0.85% / 0.71% | Reduction >5% and spread | PASS |
| S2 young step | 6.948 | 6.157 | -11.38% | 0.15% / 0.51% | No regression | PASS |
| S2 mature lakes | 2.689 | 1.011 | -62.42% | 0.26% / 2.46% | Reduction >5% and spread | PASS |
| S2 mature step | 13.951 | 12.271 | -12.04% | 0.81% / 2.05% | No regression | PASS |
| S3 young lakes | 1.219 | 0.197 | -83.84% | 0.85% / 1.94% | Reduction >5% and spread | PASS |
| S3 young step | 6.948 | 5.890 | -15.23% | 0.15% / 0.25% | No regression | PASS |
| S3 mature lakes | 2.689 | 0.247 | -90.81% | 0.26% / 0.27% | Reduction >5% and spread | PASS |
| S3 mature step | 13.951 | 11.409 | -18.22% | 0.81% / 0.04% | No regression | PASS |

Means use two fresh processes per arm. Relative range is the difference
between process means divided by their mean. Lake time includes the entire
prognostic solve, including setup and output. Each stage beat the 5% floor
and both measured ranges. For whole steps, treat changes within 5% or either
range as inconclusive. No stage regressed beyond this margin.

This table uses fresh runs after the first review, including a new control. S1 and S2
are the original intermediate commits. S3 here is `dd956a72`, before the terrain and duration check. S3 saved
another 0.27 s and 0.76 s per step in the solver compared with S2.

Lakes now account for 3.3% of the young step and 2.2% of the mature step.
Even eliminating the remaining 0.20 s of young lake work would leave roughly
5.69 s against the 5 s target in [#1419](https://github.com/adubey/mantle-bloom/issues/1419).

## Individual runs

| Workload and arm | Lake s/step, 1 / 2 | Step s, 1 / 2 | Peak RSS MiB, 1 / 2 |
| --- | ---: | ---: | ---: |
| Young BASE | 1.225 / 1.214 | 6.943 / 6.953 | 1,567 / 1,594 |
| Young S1 | 0.845 / 0.860 | 6.573 / 6.587 | 1,501 / 1,568 |
| Young S2 | 0.465 / 0.469 | 6.173 / 6.142 | 1,625 / 1,589 |
| Young S3 | 0.195 / 0.199 | 5.898 / 5.883 | 1,614 / 1,628 |
| Mature BASE | 2.692 / 2.685 | 14.008 / 13.895 | 1,236 / 1,460 |
| Mature S1 | 1.514 / 1.498 | 12.660 / 12.770 | 1,397 / 1,357 |
| Mature S2 | 1.023 / 0.998 | 12.145 / 12.397 | 1,460 / 1,430 |
| Mature S3 | 0.247 / 0.247 | 11.407 / 11.411 | 1,314 / 1,463 |

Mean process peaks were about 40 MiB higher on the young world and 41 MiB
higher on the mature world at S3. Mature control RSS varied by 225 MiB.
These peaks include setup and rendering and cannot isolate solver allocations.

## What changed

Each stage includes its predecessors. The control is [#1473](https://github.com/adubey/mantle-bloom/pull/1473)
at `5848122f`, timed again for this comparison.

| Arm | Revision | Additional work in Rust |
| --- | --- | --- |
| S1 | `c343dfbb` | Index the forest once per solve. Recheck connected bodies at live water levels. Reuse spill order only for the same ordered set of bodies. |
| S2 | `d524bf03` | Charge sources, solve the body, project cell depths, replace provisional losses and compute overflow. |
| S3 | `dd956a72` | Run bounded flush passes, reroute held cycles, handle topology changes and record ledger entries, silt inputs and ordered traces. |

The slice still calls Python to check cancellation on each pass, compare storage
at a saddle with NumPy's dot product, and hash cell columns when checking for
repeated topology. The temperature loop, slice duration and early stopping,
and final publication stay in Python. The instrumented reference path remains
available to four offline probes that hook Python functions inside a pass.
When optional source components have a dtype other than float64 the solver
uses the reference loop. This preserves the input precision of NumPy's
component sums and per-node products. Both workloads used the Rust loop
for every audited slice, including with diagnostic traces enabled.

## Review fixes and coverage

[The first review](https://github.com/adubey/mantle-bloom/pull/1476#issuecomment-8230062707)
identified a difference that the [original replays](https://github.com/adubey/mantle-bloom/blob/d084cfee/analysis/issue1474/README.md)
missed. On a topology change with no deferred water, the control stops on a
first visit unless rerouting releases more water. The original Rust loop
continued and reapplied child caps immediately. The corrected S3 follows
the control, including its first-visit decision. Any change to that rule
would require a separate model comparison.

The new audit counts calls to the state digest on this branch (the
`_first_visit` call in the earlier builds). It recorded **zero** on all
arms for both workloads. Both replays therefore leave this decision untested.
[Focused regressions](../../backend/unit_tests/test_lakes_rust.py) cover the
cases that exposed the differences.

- On a 170 km radius world, two sinks initially hold 2,200 m of water each.
  After 100 years of evaporation the sea splits. The corrected solver keeps
  2,100 m at each sink with zero overflow. The previous version capped both
  at 1,800 m and exported 7.26336 × 10¹³ m³. A separate merge test checks
  the exact ledger and event and transfer order. A forced saddle flicker
  also stops after one transition.
- [The second finding](https://github.com/adubey/mantle-bloom/pull/1476#issuecomment-8230103169)
  concerned lower-precision components. With float32 inputs of 0.1 and 0.2
  m³/yr over three years, each tested component now books 0.9000000357627869 m³,
  matching the control. Widening before summation gave 0.9000000134110451 m³.
  The tests cover precipitation, dry runoff, meltwater and river storage,
  including per-node traces for the three traced components.

## Exact checks

Every stage matched every control solve. Each audit checks the shape, dtype
and bytes of the result and trace arrays, ledger, events, ordered transfers,
and each hierarchy body's level and spill flag. The counts of slices and
body updates in each size class also matched on every step. The
[comparison data](comparison.json) stores one copy of these shared digests
with the individual wall times and process peaks.

| Workload | Solves | Slices | Body updates | Transfers | Merges | Splits | Max relative residual |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Young | 30 | 772 | 246,534 | 137,958 | 120 | 30 | 1.33 × 10⁻¹⁵ |
| Mature | 12 | 802 | 220,125 | 82,148 | 168 | 114 | 1.26 × 10⁻¹⁴ |

Residuals use the largest of external supply, absolute storage change and
1 m³ as the denominator. Transfer counts include intermediate temperature
guesses. The audit compares results after each solve, with separate tests
for cancellation, late arrivals, repeated topology, equal-priority bodies
and artificial cap cycles.

An early reduction split sums at 8,192 cells. A 16,401-cell differential
test exposed different rounding. S2 and S3 use one pairwise reduction tree
with the same grouping as the pinned NumPy for contiguous float64 arrays.
Keep the exact comparisons when upgrading NumPy.

## Reproduction

Use the [benchmark driver](../../bin/debug/benchmark_lake_slices.py) from
`dd956a72` (unchanged at `8263bc29`) with each revision in a separate release-built tree. The same driver
counts Python body calls in the first three builds and reads the three
native counts returned per slice in S3. Set TREE to the absolute path of the
selected tree and OUT to a fresh private file. Check the compute budget
before each run.

```sh
save="$(bin/b2_saves.py resolve mantle-bloom-seed628977350-226700000y.bloom)"
PYTHONHASHSEED=0 PYTHONPATH="$TREE/backend" "$TREE/backend/.venv/bin/python" \
  bin/debug/benchmark_lake_slices.py --out "$OUT"
```

Use `--load "$save"` for the mature case. Add `--audit` for the separate
parity pass. The save SHA-256 is
`e5acdb30a642b1c6d3cccc1480874acf807a16ff0b5258ef9958ee6e89af2303`.
As in [#1422](../issue1422/README.md), this old save uses the Earth-radius
default for two missing fault fields during the offline load. Each step
advances 10,000 years with 50-year lake slices. Seed 0 has one warm-up step
and two renders outside the timer after each measured step. The mature run
starts at load and skips rendering. Each recorded step made six solves.

The first timing round ran control, S1, S2, S3, young then mature for each.
The second reversed both orders. The compute check found no other heavy run
at the start of each timing on the 16 GB, 10-core Mac. An unrelated simulation
overlapped the first untimed control audit. Two processes per arm give a
rough measure of noise.

## Plan before replay

Use the [#1473 control](https://github.com/adubey/mantle-bloom/pull/1473) at
`5848122f` in its own detached tree. The issue branch starts at `797411b8`
with that dependency merged. The intervening change concerns plume displays.
Compare three cumulative stages against that same control.

1. Determine active bodies and stable spill order with a solve-local indexed forest.
2. Advance storage, evaporation, sublimation and overflow per body in Rust.
3. Settle a whole slice in Rust including transfer passes, cycle handling and events.

Principle 2 favors sharing fixed work. Principles 3 and 6 require identical
slice lengths, intermediate events, ordered transfers and water ledger. Keep
the temperature loop, stopping criteria and public lake results unchanged.
The forest and forcing are fixed for one solve. Depth in metres, provisional
losses in m³, pending transfers, spilling state and diagnostics change in
the existing member and routing order. Check cancellation on each flush pass.
No cache survives the solve or enters a save.

Use the [same controls and save](../issue1422/README.md) and release builds,
PYTHONHASHSEED=0. Measure five seed 0 steps after warm-up and two 10,000-year
steps from seed 628977350 at 226.7 Myr. Run each arm twice in fresh processes,
reversing the order. Estimate 2–5% noise from #1422. Expect 15–30% less lake
time from stage 1, 30–50% cumulatively from stage 2 and 50–75% from stage 3.
Require exact agreement on every audited solve, a mean lake time improvement
over #1473 exceeding 5% and both arms' relative ranges, and no step regression
beyond noise. Report process peak RSS. Investigate any mismatch before advancing.

## Plan for the review rerun

Repeat the two workloads above with fresh release builds at the pinned #1473
control, S1, S2 and the corrected S3. The two intermediate revisions measure
the original stages. Compare the full fix with the control on both a fresh
audit and two timed processes per arm, reversing the arm order for the second
repeat. Expect roughly 85–90% less lake time in S3 and 2–12% relative ranges.
Keep the original gates, with exact per-solve digests and equal counts by
body size and slice. Also count checks for a topology change with no deferred
water on each arm and confirm S3 uses Rust in both workloads. Test the
saddle transition and mixed-precision component cases separately, regardless
of their frequency in these workloads.

## Plan for the terrain and duration check

After extending the input precision check, repeat the pinned control and
the final S3 build on both workloads. Keep the first review rerun for the
comparison of all three stages. Use the same two timing repeats, reversed
order, separate audits and gates. Expect 80–95% less lake time with 2–12%
variability. Check that all 1,574 audited slices still use Rust. Check
float32 terrain and duration separately against the Python reference.

## Plan for the direct-call routing check

Repeat the final precision comparison with a fresh control after checking
body levels and terrain agreement at dispatch. Keep the same workloads,
reversed order, 80–95% expected lake improvement, exact audits and gates.
Allow 2–16% timing spread based on the previous round. Pin the direct-call
cases with regression tests for an ocean outlet and unequal surfaces.
