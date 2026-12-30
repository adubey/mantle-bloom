# Staged Rust lake settling (#1474)

The full Rust loop cut lake time by **84.6% on the young world and 90.6% on
the mature world** against [#1473](https://github.com/adubey/mantle-bloom/pull/1473).
Whole steps took **14.5% and 13.9% less time**. All three stages preserved
the 42 lake checkpoints, including 220,106 ordered transfers per arm.

## Scorecard

| Metric (s/step) | Control @ 5848122f | Stage mean | Δ | Relative range, control / stage | Gate | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| S1 young lakes | 1.284 | 0.919 | -28.41% | 3.04% / 1.63% | Reduction >5% and spread | PASS |
| S1 young step | 7.157 | 7.160 | +0.04% | 2.03% / 10.94% | No regression | INCONCLUSIVE |
| S1 mature lakes | 2.809 | 1.670 | -40.54% | 0.32% / 11.79% | Reduction >5% and spread | PASS |
| S1 mature step | 14.374 | 13.739 | -4.42% | 3.34% / 3.11% | No regression | INCONCLUSIVE |
| S2 young lakes | 1.284 | 0.487 | -62.08% | 3.04% / 1.51% | Reduction >5% and spread | PASS |
| S2 young step | 7.157 | 6.391 | -10.71% | 2.03% / 0.49% | No regression | PASS |
| S2 mature lakes | 2.809 | 1.056 | -62.39% | 0.32% / 4.75% | Reduction >5% and spread | PASS |
| S2 mature step | 14.374 | 12.487 | -13.13% | 3.34% / 0.41% | No regression | PASS |
| S3 young lakes | 1.284 | 0.197 | -84.62% | 3.04% / 2.97% | Reduction >5% and spread | PASS |
| S3 young step | 7.157 | 6.121 | -14.47% | 2.03% / 1.15% | No regression | PASS |
| S3 mature lakes | 2.809 | 0.265 | -90.55% | 0.32% / 7.27% | Reduction >5% and spread | PASS |
| S3 mature step | 14.374 | 12.378 | -13.88% | 3.34% / 5.66% | No regression | PASS |

Means use two fresh processes per arm. Relative range is the difference
between process means divided by their mean. Lake time includes the entire
prognostic solve, including setup and output. Each stage beat the 5% floor
and both measured ranges. For whole steps, treat changes within 5% or either
range as inconclusive. No stage regressed beyond this margin.

S1 improved the lake timings but the young step repeats differed by 10.94%.
S2 delivered a clear whole-step win on both workloads. S3 saved another
0.29 s and 0.79 s in the solver compared with S2. The mature whole-step
difference between S2 and S3 was just 0.11 s, within the run-to-run spread.

Lakes now account for 3.2% of the young step and 2.1% of the mature step.
Even eliminating the remaining 0.20 s of young lake work would leave roughly
5.92 s against the 5 s target in [#1419](https://github.com/adubey/mantle-bloom/issues/1419).

## Individual runs

| Workload and arm | Lake s/step, 1 / 2 | Step s, 1 / 2 | Peak RSS MiB, 1 / 2 |
| --- | ---: | ---: | ---: |
| Young BASE | 1.265 / 1.304 | 7.085 / 7.230 | 1,755 / 1,215 |
| Young S1 | 0.927 / 0.912 | 7.552 / 6.768 | 1,362 / 1,374 |
| Young S2 | 0.483 / 0.491 | 6.407 / 6.375 | 1,316 / 1,351 |
| Young S3 | 0.200 / 0.195 | 6.086 / 6.157 | 1,401 / 1,390 |
| Mature BASE | 2.813 / 2.804 | 14.134 / 14.614 | 1,463 / 1,245 |
| Mature S1 | 1.769 / 1.572 | 13.952 / 13.526 | 966 / 1,011 |
| Mature S2 | 1.031 / 1.081 | 12.461 / 12.512 | 1,141 / 1,251 |
| Mature S3 | 0.275 / 0.256 | 12.729 / 12.028 | 1,058 / 1,206 |

Mean process peaks were about 90 MiB lower on the young world and 222 MiB
lower on the mature world at S3. The spread in control RSS was large.
These peaks include setup and rendering and cannot isolate solver allocations.

## What changed

Each stage includes its predecessors. The control is [#1473](https://github.com/adubey/mantle-bloom/pull/1473)
at `5848122f`, timed again for this comparison.

| Arm | Revision | Additional work in Rust |
| --- | --- | --- |
| S1 | `c343dfbb` | Index the forest once per solve. Recheck connected bodies at live water levels. Reuse spill order only for the same ordered set of bodies. |
| S2 | `d524bf03` | Charge sources, solve the body, project cell depths, replace provisional losses and compute overflow. |
| S3 | `4616be84` | Run bounded flush passes, reroute held cycles, handle topology changes and record ledger entries, silt inputs and ordered traces. |

The slice still calls Python to check cancellation on each pass, compare storage
at a saddle with NumPy's dot product, and hash cell columns when checking for
repeated topology. The temperature loop, slice duration and early stopping,
and final publication stay in Python. The instrumented reference path remains
available to four offline probes that hook Python functions inside a pass.
Normal solves and the diagnostic trace both use Rust.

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
`4616be84` with each revision in a separate release-built tree. The earlier
driver at `5848122f` counted Python body calls. The S3 driver also reads the
three native counts returned per slice. Set TREE to the absolute path of the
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

The control ran first and last on each workload. Each stage ran twice between
the two controls, in young/mature then mature/young order. This brackets
each comparison with the baseline. The stages themselves ran in development
order. The compute check reported no other heavy run at each start on the
16 GB, 10-core Mac. Background activity and memory pressure varied, and two
processes per arm only give a rough measure of noise.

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
