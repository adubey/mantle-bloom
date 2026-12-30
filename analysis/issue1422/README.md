# Lake storage and spill costs (#1422)

Keep solve-local reuse and the Rust projection. Lake time fell **55% on seed 0**
and **46% at 226.7 Myr**, cutting whole-step time by 19% and 14%.
All 42 lake checkpoints matched, including the order of 220,106 transfers.

## Scorecard

| Metric | Control @ 6f8233f1 | Candidate @ 509d72cd | Δ | Relative range, control / candidate | Gate | Status |
| --- | ---: | ---: | ---: | ---: | --- | --- |
| Young lakes (s/step) | 2.853 | 1.291 | −54.7% | 1.97% / 1.28% | Reduction >5% and spread | PASS |
| Young step (s) | 8.855 | 7.171 | −19.0% | 2.52% / 0.51% | No regression | PASS |
| Mature lakes (s/step) | 5.176 | 2.801 | −45.9% | 2.62% / 2.17% | Reduction >5% and spread | PASS |
| Mature step (s) | 16.589 | 14.275 | −13.9% | 2.30% / 2.33% | No regression | PASS |
| Mismatched lake checkpoints | 0 | 0 | 0 | None | Zero | PASS |

Times are means of two fresh processes per arm. Relative range is the difference
between process means divided by their mean. Each pair ran in opposite order to
the other pair on that world. The compute check listed no competing runs at
the start of each timed process on the 16 GB, 10-core Mac with Python 3.15.3.
These are short replays. The young mean is still 2.17 s above the 5 s target
in [#1419](https://github.com/adubey/mantle-bloom/issues/1419).

| World and run | Step (s) | Lakes (s/step) | Peak RSS (MiB) |
| --- | ---: | ---: | ---: |
| Young control 1 | 8.744 | 2.825 | 1,568 |
| Young candidate 1 | 7.189 | 1.283 | 1,822 |
| Young candidate 2 | 7.153 | 1.300 | 1,693 |
| Young control 2 | 8.967 | 2.881 | 1,433 |
| Mature control 1 | 16.780 | 5.244 | 1,465 |
| Mature candidate 1 | 14.109 | 2.771 | 1,399 |
| Mature candidate 2 | 14.441 | 2.832 | 1,247 |
| Mature control 2 | 16.398 | 5.108 | 1,363 |
| Young reuse with NumPy | 7.634 | 1.923 | 1,884 |
| Mature reuse with NumPy | 14.610 | 3.445 | 1,461 |

Peak process memory averaged 257 MiB higher on the young workload and 91 MiB
lower on the mature workload. These process peaks do not isolate solver memory.
The cache holds scalars per visited body and leaf, without retaining cell arrays
or a history of solved levels.

### What Rust added

Keeping reuse in place and switching just the projection to separate NumPy
passes cost **0.63 s per young step and 0.64 s per mature step** in lakes.
That suggests a further 33% and 19% reduction in lake time from the native pass.
The NumPy variant ran once per world, so these estimates have less support
than the paired comparison. Reuse alone also saved substantial time. The
measurements support keeping routing and convergence in Python.

## Which work repeated

The [profiling workload](../../docs/profiling.md) reached six temperature solves
on every step. The current main branch produced 772 slices and 246,534 body updates
on seed 0. The earlier profile on `6b607435` recorded 649 and 192,925.
All speed comparisons here use the new control.

A repeat is a call to the same method at the same scalar level with the same
ordered member indices in one solve. Terrain, relief and the glacier mask stay
fixed for that solve. The last two columns count calls to the Python methods.
The Rust kernel still computes both quantities for each newly solved surface.

| World | Cells | Body updates | Depth calls (repeats) | Wet fraction calls (repeats) | New depth | New wet fraction |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Young | 1 | 3,690 | 0 (0) | 3,193 (2,116) | 0 | 102 |
| Young | 2–99 | 186,218 | 225,108 (181,794) | 169,925 (125,865) | 222 | 6,738 |
| Young | ≥100 | 56,626 | 274,857 (264,125) | 55,472 (45,362) | 762 | 2,040 |
| Mature | 1 | 21,951 | 294 (282) | 1,592 (1,316) | 0 | 276 |
| Mature | 2–99 | 177,573 | 259,359 (255,158) | 67,861 (62,076) | 150 | 2,454 |
| Mature | ≥100 | 20,601 | 95,467 (94,341) | 19,097 (18,085) | 156 | 162 |

The old single-cell path already calculated exposed depths on scalars. The big
opportunity was repeated work on multi-cell bodies. A parent needs a fixed
volume to reach its saddle. The solver now computes this once per parent and
compares it against live storage on every pass. Each body also keeps its dry
level, opening tier and source rates. The same external rate used to be reduced
again for silt and each leaf's supply was summed on every slice. The new code
keeps those rates and still multiplies by the current duration, including zero
on flush passes and the full remaining time on a lumped slice.

The lake forest keeps parents and children alive with distinct identities.
A merge or split selects the inputs for that specific body. No cached number
survives a solve. Across temperature iterations, terrain, mask, opening column
and supply are fixed but evaporation and sublimation change. Only 5,131 young
depth calls and 2,959 mature calls were first visits within a solve that already
occurred in an earlier solve with the same geometry. The extra reuse would
require a longer cache lifetime for a small fraction of calls. The solver
rebuilds its inputs at that boundary.

The multi-cell level search already ran in Rust. The new kernel uses its depth
and wet-fraction equations again at the returned level, once per member, and
returns depths and raw evaporation and sublimation. NumPy still reduces in
member order and rescales the two losses to the integrated amount. The
dry-body fallback, provisional loss replacement, overflow routing, slice
lengths and temperature stopping rules stay in Python.

## Exact checks

The [comparison data](comparison.json) includes one shared SHA-256 per solve
after equality checks. The audit hashes every result array with shape and
dtype, the ledger, ordered events, trace arrays, ordered spill transactions,
and the elevation and spilling flag of every hierarchy body. It compares each
temperature iteration, including the intermediate guesses.

| World | Solves | Slices | Transfers | Merges | Splits | Peak relative residual | Mismatches |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Young | 30 | 772 | 137,958 | 120 | 30 | 1.33 × 10⁻¹⁵ | 0 |
| Mature | 12 | 802 | 82,148 | 168 | 114 | 1.26 × 10⁻¹⁴ | 0 |

The denominator is the largest of external supply, absolute storage change and
1 m³. Transfer counts include rerouting and repeat solves, so summing the
transferred water would overstate new supply. The mature run ended its steps
with 989 and 1,286 wet cells. Both worlds hit depth caps.

## Reproduction

Use [the benchmark driver](../../bin/debug/benchmark_lake_slices.py) from
`bdfaf5b1` for both trees. The model under test is `509d72cd`. The driver
gained the optional NumPy comparison after the first runs. Set TREE to the
absolute root of the selected worktree and OUT to a fresh private JSON path.
Run setup in each tree, then check the compute budget before each process.

```sh
save="$(bin/b2_saves.py resolve mantle-bloom-seed628977350-226700000y.bloom)"
PYTHONHASHSEED=0 PYTHONPATH="$TREE/backend" "$TREE/backend/.venv/bin/python" \
  bin/debug/benchmark_lake_slices.py --out "$OUT"
```

Append `--load "$save"` for the mature case. For the separate count and parity
runs add `--audit`. For the comparison with unchanged reuse and separate NumPy
passes add `--numpy` on the candidate only. Use the same controls, including
50-year lake slices, in every run.

The first mature audit stopped during load, before stepping. This v5 Earth-radius
save lacks the later `planet_radius_km` column on fault records. During load
only, the driver permits the dataclass defaults for that column on `Fault`
and `FaultSystem` on both arms. Neither the save nor the production loader
changed. The young workload uses the profiling script's generation, warm-up
and two renders per step. The mature workload starts at load and omits renders.
Only `step_world` and the nested lake solves have wall timers. Peak RSS covers
the whole process including setup and any renders.

## Plan before measurement

Compare detached main at `6f8233f1` with solve-local reuse and a fused Rust
pass over the cells of each body. Principle 2 calls for sharing repeated work.
Principles 3 and 6 require unchanged slice and transfer order and water accounts.

Use the [reference workload](../../docs/profiling.md) with seed 0, one warm-up
and five 10,000-year steps including two renders outside each step timer.
Also reload seed 628977350 at 226.7 Myr and measure two 10,000-year steps with
50-year lake slices. Verify that the mature run exercises many lake bodies.
The input `mantle-bloom-seed628977350-226700000y.bloom` has SHA-256
`e5acdb30a642b1c6d3cccc1480874acf807a16ff0b5258ef9958ee6e89af2303`.

Use fresh processes with PYTHONHASHSEED=0, matching controls and release builds.
Run two pairs per world, reversing order. Expect 20–35% less time in lake solves
and about 5–8% less step time on seed 0. Expect a few percent timing noise.
Require the mean lake time reduction to exceed 5% and both arms' relative
ranges on both worlds, with no step regression outside spread. Report peak RSS.
Use separate instrumented runs for call counts and exact comparison of lake
outputs, levels, ledgers, ordered transfers and events at each solve.
Any discrepancy blocks adoption.
