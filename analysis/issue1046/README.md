# Issue #1046 — Track C Baseline & Step 2 Lake Kernels in Rust

## Summary

1. **Post-#1037/#1044 baseline (`origin/main` @ `2c9ebffa`):** Measured young (`seed 0`, 124,046 nodes, 17 plates) and mature (`mantle-bloom-seed47235302-67900000y.bloom`, 67.9 Myr, 125,497 nodes, 28 plates, SHA-256 `eff1f6d7abdfe46c7af5b45ab23f136f3fac591f4d95f3457017c1e7d933216b`) stepping with `bin/debug/profile_phases.py`.
2. **Sequencing confirmation:** On the mature world, non-march step time is **10.68 s / 20.43 s (52.3%)**. Within non-march, `Updating faults` is 2.36 s/step (11.6%), `hydrology.py` routing (`Ordering the flow network` + `Routing flow downstream`) is ~1.69 s/step, `lakes.py` + `hydrology.lake_components` is ~0.79 s/step (2.366 s across 3 steps in cProfile), and `climate.py` is 0.44 s/step. The shared spatial index landed before the climate kernels: PR #1058 observed that the spatial-index work was independently ready and did not depend on the climate step. This moved foundational step 5 ahead of step 4, while preserving the dependency that the `faults.py` port builds on the shared index.
3. **Step 2 (`lakes.rs` + `_lakes_rust.py`):** Ported `lake_components_rs`, `catchment_roots_rs`, `lake_hierarchy_events_rs`, and `_integrate_body_volume`'s multi-member Newton/bisection loop (`integrate_body_volume_rs`, triggered because `_integrate_body_volume` was **21.8%** of mature lake time in `cProfile`, above the 15% threshold). Kernels take `neighbor_idx` directly rather than `MarchGraph` because lake callers do not hold a `MarchGraph`. `_settle_prognostic_slice` (`0.017 s` own time over 3 steps) and Python `Lake`/accounting orchestration (`~0.21 s/step`) remain in Python and are deferred.

## Track C mature-world before and after

The Track C acceptance metric is non-march time: mean step wall time minus the inclusive
`Solving march ice` and `Re-solving march sea level` phases. The latter includes its nested
connected-ocean solve. These measurements use the same 67.9 Myr save and checksum above,
`--scenarios step --steps 3 --warmup 1 --wind-model diagnostic`, and `/usr/bin/time -l`.
The two arms ran sequentially on the same 16 GB host with no other tracked heavy runs at
the capacity checks. Neither used cProfile. Each value is one run's three-step mean;
peak RSS is decimal MB. Raw selected values and individual step times are in
[track-c-summary-profile.json](track-c-summary-profile.json).

| Metric | Before Track C (`2c9ebffa`) | After step 6 (`f84fa47e`) | Change |
|---|---:|---:|---:|
| Total step | 15.475 s | 11.490 s | −3.985 s (−25.8%) |
| Glacier march, including march sea-level solve | 8.506 s | 7.526 s | −0.980 s (−11.5%) |
| **Non-march step** | **6.969 s** | **3.964 s** | **−3.005 s (−43.1%; 1.76×)** |
| Fault updates | 1.431 s | 0.784 s | −0.648 s (−45.3%) |
| Routing and flow-network ordering | 1.690 s | 0.262 s | −1.428 s (−84.5%) |
| Climate | 0.372 s | 0.214 s | −0.157 s (−42.3%) |
| Peak RSS | 947 MB | 1,041 MB | +94 MB (+9.9%) |

This is a descriptive single-pair comparison, not a replicated estimate or an attribution
of every change to Track C: the revisions also span other merged work, including glacier-march
changes. Host load and simulation trajectory may affect the result. Phase rows are selected
inclusive tracer timings, not a partition of non-march time. The original baseline table
below used cProfile and overlapped other work; it should not be compared directly with this
uninstrumented pair. The final fault transfer reduction-order fix is included in `f84fa47e`,
and its mature replay parity is reported under Step 6 below.

## Commands

```bash
# Young world (mean of 3 steps after 1 warmup, diagnostic wind)
/usr/bin/time -l backend/.venv/bin/python bin/debug/profile_phases.py \
  --seed 0 --scenarios step --steps 3 --warmup 1 --wind-model diagnostic \
  --json <scratch-output>/young.json

# Mature world (67.9 Myr save, mean of 3 steps after 1 warmup)
/usr/bin/time -l backend/.venv/bin/python bin/debug/profile_phases.py \
  --load <local-save> --scenarios step --steps 3 --warmup 1 --wind-model diagnostic \
  --json <scratch-output>/mature.json --cprofile <scratch-output>/mature.prof

# Mature-save 1 Myr replay A/B (67.9 -> 68.9 Myr, 10 steps)
PYTHONPATH=backend backend/.venv/bin/python bin/debug/attribute_hm_ratchet.py \
  <local-save> --myr 1.0 --checkpoint-myr 1.0 --out <scratch-output>/replay.json
```

> **Note:** All timing and replay runs ran with an explicit compute-budget override on a shared 16 GB Apple Silicon host while other background simulations were active (`0` swaps in `/usr/bin/time -l`).

## Before / After Phase Profiles

### Young World (`seed 0`, 124,046 nodes, 17 plates, `wind_model=diagnostic`)

| Metric | `origin/main` (`2c9ebffa`) | Branch (`issue-1046`) | Delta / Speedup |
|---|---:|---:|---:|
| Step wall time (mean of 3) | **17.01 s** (`16.63, 17.34, 17.06`) | **15.97 s** (`16.31, 15.65, 15.95`) | **1.07x** (-1.04 s) |
| Glacier march total (`Solving march ice` + `Re-solving march sea level`) | 9.32 s | 8.95 s | 1.04x |
| Non-march step time | **7.69 s** (45.2%) | **7.02 s** (44.0%) | **1.10x** (-0.67 s) |
| — `Resolving lakes` | **0.42 s** (2.5%) | **0.31 s** (1.9%) | **1.35x** (-0.11 s) |
| — `Routing flow downstream` (all) | 0.85 s | 0.80 s | — |
| — `Ordering the flow network` (all) | 0.74 s | 0.65 s | — |
| — `Resolving climate` | 0.49 s | 0.43 s | — |
| — `Updating faults` | 1.00 s | 1.02 s | — |
| Peak RSS (`/usr/bin/time -l`) | 990.3 MB | 854.2 MB | -13.7% |

### Mature World (`mantle-bloom-seed47235302-67900000y.bloom`, 67.9 Myr, 125,497 nodes, 28 plates)

| Metric | `origin/main` (`2c9ebffa`) | Branch (`issue-1046`) | Delta / Speedup |
|---|---:|---:|---:|
| Step wall time (mean of 3) | **20.43 s** (`21.73, 20.27, 19.29`) | **19.67 s** (`19.76, 19.27, 19.99`) | **1.04x** (-0.76 s) |
| Glacier march total (`Solving march ice` + `Re-solving march sea level`) | 9.75 s | 9.66 s | 1.01x |
| Non-march step time | **10.68 s** (52.3%) | **10.01 s** (50.9%) | **1.07x** (-0.67 s) |
| — `Resolving lakes` (tracer phase) | **0.41 s** (2.0%) | **0.22 s** (1.1%) | **1.86x** (-0.19 s) |
| — `Ordering the flow network` (all) | 0.86 s | 0.83 s | — |
| — `Routing flow downstream` (all) | 0.83 s | 0.80 s | — |
| — `Resolving climate` | 0.44 s | 0.43 s | — |
| — `Updating faults` | 2.36 s (11.6%) | 2.21 s (11.3%) | — |
| Peak RSS (`/usr/bin/time -l`) | 927.7 MB | 849.2 MB | -8.5% |

## Mature cProfile Breakdown (3 Measured Steps)

| Function | Calls | `origin/main` cumtime (s) | Branch cumtime (s) | Speedup |
|---|---:|---:|---:|---:|
| `hydrology.lake_components` | 12 | 0.7748 | 0.0233 | **33.3x** |
| `lakes.build_lake_hierarchy` (incl. `_catchment_roots`) | 3 | 0.3678 | 0.0748 | **4.9x** |
| `lakes._integrate_body_volume` | 3,978 | 0.5164 | 0.0275 | **18.8x** |
| **Combined ported lake kernels** | — | **1.6590** | **0.1256** | **13.2x** |
| `lakes.solve_lakes_prognostic` (incl. `_integrate_body_volume`) | 3 | 1.2235 | 0.6605 | 1.85x |
| `lakes._settle_prognostic_slice` (own time) | 12 | 0.0165 | 0.0135 | — |

- `_integrate_body_volume` represented `0.5164 s / (1.2235 + 0.7748 + 0.3678) = 21.8%` of mature lake time on `origin/main`, meeting the ≥15% criterion for porting its multi-member Newton/bisection loop.
- Remaining time inside `solve_lakes_prognostic` (`~0.63 s` over 3 steps, `~0.21 s/step`) is Python `Lake` object / accounting / slice orchestration (`_advance_prognostic_body`, `_active_bodies`, `_ordered_spill_bodies`), deferred from this PR.

## Mature-Save 1 Myr Replay A/B (`67.9 → 68.9 Myr`, 10 Steps)

Because `integrate_body_volume_rs` sums float64 terms sequentially rather than via `np.dot` (parity within `rtol=1e-12`), a 10-step replay was run on `mantle-bloom-seed47235302-67900000y.bloom`:

| Metric at 68.9 Myr | `origin/main` (`2c9ebffa`) | Branch (`issue-1046`) | Delta |
|---|---:|---:|---:|
| `continental_area_km2` | 354,249,271.18 | 354,249,271.18 | 0.00 |
| `hm_cap_area_km2` | 542,048.26 | 542,048.26 | 0.00 |
| `hm_volume_all_km3` | 40,616,446,488.1490 | 40,616,446,488.1495 | +0.0004 km³ (+1.1e-14 rel) |
| `land_area_km2` | 171,923,348.54 | 171,884,385.35 | -38,963.20 km² (-0.023%) |
| `sea_level_m` | -61.380 | -61.200 | +0.179 m |
| `continental_material_live_km3` | 11,487,261,825.12 | 11,487,261,614.98 | -210.15 km³ (-1.8e-8 rel) |
| `craton_balance_error_km3` | 1.024e-06 | 0.0 | -1.024e-06 |
| Runtime | 156.9 s | 159.2 s | +2.3 s (noisy shared host) |
| Peak RSS | 984.6 MB | 908.3 MB | -7.8% |

## Step 3 routing comparison: preregistration

Principle #2 calls for compiled work where per-node routing limits simulation pace. This
comparison tests whether native accumulation and uphill DAG ordering reduce routing time while
preserving flow destinations, ledgers, and reservoir state. The baseline is `f1b75db6`;
the candidate is the issue branch. Both use diagnostic wind, one warmup and three measured
100,000-year steps, sequentially on the same host. The young world uses seed 0 and densities
4/4/2. The mature world is `mantle-bloom-seed47235302-67900000y.bloom`, SHA-256
`eff1f6d7abdfe46c7af5b45ab23f136f3fac591f4d95f3457017c1e7d933216b`.

The primary performance measure is the sum of `Ordering the flow network` and `Routing flow
downstream` phase times; total step time and peak RSS are secondary. Expect a reduction in
routing time, with no material increase in RSS. As in the preceding routing slice, a phase
change below 10% or total-step change below 2% is inconclusive; replicate noisy results.
Exact routing-order, flux, and ledger parity are the principal invariants, with tight numerical
parity for reservoir arithmetic. Any observed model-output change requires a saved-world
replay comparison before claiming end-to-end parity.

For an end-to-end parity check, replay the same mature save for 1 Myr in ten 100,000-year
steps on each arm. Expect identical or numerically negligible differences in land area, sea
level, crust/mantle volumes and conservation ledgers. Compare the final values and their
trajectory at each 0.1 Myr checkpoint; investigate any model-output movement before drawing a
parity conclusion. Use `attribute_hm_ratchet.py` with `--myr 1 --checkpoint-myr 0.1` and run
the arms sequentially on an otherwise idle machine.

### Step 3 phase profiles

`profile_phases.py --scenarios step --steps 3 --warmup 1 --wind-model diagnostic`, wrapped
in `/usr/bin/time -l`, ran sequentially on the same 16 GB host with no other tracked heavy
runs. Routing and ordering are exclusive phase times summed across traced call sites; RSS is
maximum resident set size in decimal MB. The candidate was `105385b6`.

| Case | Mean step, baseline → candidate | Routing + ordering, baseline → candidate | Peak RSS, baseline → candidate |
|---|---:|---:|---:|
| Young, seed 0 | 12.935 → 12.196 s | 0.975 → 0.170 s (−82.6%) | 978 → 975 MB |
| Mature, 67.9 Myr | 14.246 → 13.312 s | 1.120 → 0.209 s (−81.3%) | 987 → 1,020 MB |

Each row is one run per arm; total-step and RSS changes should not be treated as replicated
estimates. The routing result exceeds the preregistered 10% threshold on both worlds. An
initial young baseline produced 13.638 s/step and 0.992 s routing plus ordering, but the
sandbox blocked `time` from obtaining RSS; it was repeated outside the sandbox and is excluded
from the table. The report's timing figures are not model-output parity evidence.

### Step 3 mature replay A/B

The preregistered 1 Myr replay used `attribute_hm_ratchet.py <local-save> --myr 1
--checkpoint-myr 0.1 --out <capture>` on baseline `f1b75db6` and candidate `96319a09`,
sequentially with no other tracked heavy runs. The measured metrics, inventories, mantle
budgets, shortening and mantle closure were exactly equal at every checkpoint; timing fields
varied as expected. The compact checkpoint comparison is in `routing-replay-comparison.json`.

| At 68.9 Myr | Baseline | Candidate |
|---|---:|---:|
| Land area (km²) | 171,862,737.117 | 171,862,737.117 |
| Continental area (km²) | 354,249,271.179 | 354,249,271.179 |
| Sea level (m) | −60.8954356473 | −60.8954356473 |
| Mantle volume (km³) | 40,616,446,488.168 | 40,616,446,488.168 |
| Runtime (s) | 142.845 | 134.946 |
| Peak RSS (MiB) | 1,037.1 | 1,051.0 |

This confirms parity for the reported diagnostics on this save and interval, not for every
possible world. The single-run replay timings are descriptive, not a replicated performance
estimate.

The affected suite passed 2,605 tests, and both 300,000-node routing and river-reservoir stress parity tests passed.
The full stress run was interrupted after 9 passed and one failure: the glacier seed-1 parity
case measured a sea-level difference of `0.01009711276609293 m` against its `0.01 m` limit.
The same test on the unchanged baseline failed with the identical values, confirming that
failure predates this routing port. Remaining full-suite stress cases were not run.

### Gemini review-fix profiles

After the review fixes, the same profile command, worlds, warmup and three-step schedule were
run sequentially on the same host with no other tracked heavy runs. The earlier candidate is
`105385b6`; the revised measurements include native ordering for non-NaN land elevations,
including glacier graphs with infinite off-ice values, and avoid unused erosion buffers.

| Case | Mean step, previous → revised | Routing + ordering, previous → revised | Peak RSS, previous → revised |
|---|---:|---:|---:|
| Young, seed 0 | 12.196 → 12.290 s | 0.170 → 0.172 s | 975 → 904 MB |
| Mature, 67.9 Myr | 13.312 → 13.352 s | 0.209 → 0.195 s | 1,020 → 1,048 MB |

These are single runs per arm; the differences are too small or variable to attribute a
further speed or memory change to the review fixes. The large original routing improvement
remains evident relative to the `f1b75db6` baseline above.

## Step 4 climate kernels: comparison plan

Principle #2 calls for reducing diagnostic climate time while preserving humidity, wind,
current and precipitation fields. Compare baseline `31094ae7` with the climate branch on
seed 0 and the same 67.9 Myr save (SHA-256 above), diagnostic wind, one warmup and three
measured 100,000-year steps. Run each arm sequentially, recording climate phase time, total
step time, and peak RSS. The kernel parity tests compare both wind directions, land and
open-water cells, and periodic boundaries against the Python path. If model outputs differ,
compare the mature save over 1 Myr at 0.1 Myr checkpoints before claiming parity. A single
profile per arm is descriptive; replicate if the change is too small to distinguish from noise.

For the 1 Myr replay, the primary invariants are land area, sea level, material volumes,
and conservation-ledger values at each 0.1 Myr checkpoint. Expect zero or roundoff-level
movement from the port; the test is deterministic, so repeatability rather than the ±2%
inter-seed variation is the relevant reference. Any nonzero change will be reported and
investigated, with differences greater than 1e-10 relative in continuous global metrics or
any changed discrete area counted as a failed tight-parity expectation. This is a single-save
numerical check, not evidence across seeds. If differences are near the threshold, repeat
both arms to distinguish run variability from the port.

### Initial zonal humidity and coastal-smoothing slice

A first comparison covers only these two kernels, with the commands and controls above.
The candidate was the working tree based on `31094ae7`; it included the humidity and
coastal kernels and dtype-preserving fallback. Peak RSS is decimal MB. A mature candidate
run overlapping a climate unit test was discarded and repeated after the test stopped.

| Case | Mean step, baseline → candidate | Climate phase, baseline → candidate | Peak RSS, baseline → candidate |
|---|---:|---:|---:|
| Young | 12.342 → 12.257 s | 0.351 → 0.312 s | 960 → 1,036 MB |
| Mature | 13.282 → 13.141 s | 0.368 → 0.291 s | 1,070 → 1,093 MB |

These single-run results are descriptive. The other climate targets and saved-world parity
remain to be checked before the step is complete.

The first two kernels' 1 Myr mature replay compared `31094ae7` with `73131aa7` using
`attribute_hm_ratchet.py <local-save> --myr 1 --checkpoint-myr 0.1 --out <capture>`,
sequentially with no other tracked heavy run. Every recorded non-timing checkpoint,
inventory, material account, and closure value was exactly equal. At 68.9 Myr, land area
was 171,862,737.117 km² and sea level −60.8954356473 m in both arms. Runtime was 138.7 →
139.5 s and peak RSS 1,020.9 → 980.3 MiB; single-run timings are descriptive. Compact
checkpoint values are in `climate-slice-replay-comparison.json`. This result covers only
the first two kernels, one save and 1 Myr, not the remaining Step 4 work.

### All four climate paths: phase profiles

The complete candidate `7c53a46a` adds native offset indices and spherical moisture
flux divergence. The pre-registered profile commands ran sequentially on the same host;
peak RSS is decimal MB. Baseline is `31094ae7`. The final candidate used the same initial
worlds and diagnostic wind. The first mature candidate of the earlier two-kernel slice
was discarded due to overlap with a unit test, as noted above.

| Case | Mean step, baseline → candidate | Climate phase, baseline → candidate | Peak RSS, baseline → candidate |
|---|---:|---:|---:|
| Young | 12.342 → 12.371 s | 0.351 → 0.305 s | 960 → 849 MB |
| Mature | 13.282 → 13.651 s | 0.368 → 0.318 s | 1,070 → 946 MB |

The climate phase fell by 13.1% and 13.6%, respectively. These are single runs. Total-step
and peak-RSS changes are noisy and are not evidence that the port caused those changes.

The complete candidate's 1 Myr replay (`7c53a46a`) used the same saved world, command,
checkpoint schedule, and baseline as the first slice. Every recorded non-timing checkpoint,
inventory, material account and closure value was exactly equal. End-point land area and sea
level were 171,862,737.117 km² and −60.8954356473 m in both arms; see
`climate-final-replay-comparison.json` for compact checkpoints. Runtime was 138.7 → 146.7 s
and peak RSS 1,020.9 → 876.9 MiB. Each arm ran once, sequentially, with no other tracked
heavy runs; the timings are descriptive. This tests one save for 1 Myr, not all worlds.

A repeat of the complete mature candidate measured 13.963 s per step, 0.339 s for the
climate phase, and 949 MB peak RSS. Against the original baseline, the largest exclusive
phase increase was glacier marching (6.371 → 6.684 s); ocean currents and humidity fell
by 0.024 s and 0.023 s. A repeat of the baseline is needed before comparing total-step
runtime because other phases and host load varied.

The mature baseline repeat measured 14.065 s per step, 0.393 s for climate and 953 MB peak
RSS. Across two runs per arm, baseline/candidate climate times were 0.368–0.393 / 0.318–0.339 s,
while total-step times were 13.282–14.065 / 13.651–13.963 s. The climate phase is consistently
lower in this small sample, while the overlapping total-step ranges do not establish an
end-to-end speedup. Baseline and candidate repeats were not interleaved, and host load varied.


### Review fixes and glacier stress failure

The stopped full stress run reported 9 passes and one failure: the existing seed-1 glacier
parity case measured a 0.01009711276609293 m sea-level gap against a 0.01 m limit. With the
same opening world, ordinary NumPy summation produced 2.46298727874449 m, while the
high-precision Python reference and Rust each produced 2.4528901659783973 m; closing ice
volume and melt also matched between those latter paths. The Python glacier fallback now uses
accurate area-weighted summation in its volume and balance calculations, rather than relaxing
the parity threshold. Both seed-0 and seed-1 glacier stress cases passed against the real
fallback. This changes fallback numerical behavior near extent thresholds; it does not change
the default native glacier equations.

Review fixes also eliminate repeated coastal-smoothing allocations, reduce offset-guard
scans, return owned contiguous native output arrays, release the interpreter lock during the
native loops, and add stale-extension, disable-override and invalid-input coverage. The
four-neighbor smoothing used by moisture convergence and mountain deflection has a native
path with NumPy addition-order and periodic-boundary tests. In an exploratory 360×720,
48-pass microbenchmark, warm runs were 0.0124–0.0131 s native and 0.0177–0.0181 s NumPy;
these are local measurements, not whole-step results. The full stress suite was stopped at
user request after the reported failure and was not restarted.

The review-fix candidate `434761e5` was profiled on the mature save with the same warmup and
three measured steps. It measured 14.084 s per step, 0.308 s for climate and 1,087 MB peak
RSS. This run overlapped another unit worker and simulation under an explicit one-run compute
override, so its wall times and memory cannot be compared directly with the idle baseline
runs above. The prior replay and phase tables describe `7c53a46a`, before these review fixes;
the optimized smoother has exact unit parity and its revised-candidate replay is reported below.


The review-fix candidate `434761e5` was replayed for the same 1 Myr and 0.1 Myr
checkpoints against `31094ae7`. Every recorded non-timing checkpoint, inventory, material
account and closure value matched exactly. End-point land area and sea level remained
171,862,737.117 km² and −60.8954356473 m in both arms; compact checkpoint values are in
`climate-review-replay-comparison.json`. The candidate overlapped another simulation, so its
132.0 s runtime and 1,054.5 MiB peak RSS are descriptive and not comparable to the baseline
run. The comparison covers one save and interval; the glacier summation change affects the
Python fallback and is separately checked by the seed-0 and seed-1 glacier parity cases.

The reviewed candidate was also profiled on the young seed-0 world at `c778ed71` with the
same diagnostic-wind, one-warmup and three-step schedule. Mean total step time was 12.250 s
(individual steps: 13.181, 12.058, 11.512 s), the climate phase was 0.306 s/step, and peak RSS
was 1,074 MB. The run overlapped another simulation under an explicit one-run compute override,
so its timing and RSS are descriptive and should not be compared directly with the idle
baseline's 12.342 s total, 0.351 s climate and 960 MB RSS. The same candidate's mature profile
above also overlapped other work. CI was cancelled at the owner's request before this profile.

## Step 6 fault kernels: comparison plan

Principle #2 (keep the planet moving at a useful pace) motivates replacing repeated fault
geometry and transfer work with native kernels. The primary performance metric is the
`Updating faults` phase, with total step time and peak RSS secondary. The baseline is the
current `origin/main` and the candidate is this issue branch. Profile seed 0 and the same
67.9 Myr mature save (SHA-256 `eff1f6d7abdfe46c7af5b45ab23f136f3fac591f4d95f3457017c1e7d933216b`)
with diagnostic wind, one warmup and three measured 100,000-year steps. Run arms sequentially;
record overlapping workloads and avoid interpreting overlapped timings as comparable. A
change below 10% in the fault phase or 2% in total step time is inconclusive without
replication.

The conservation invariant is equal crust and continental-material volume by crust type for
individual fault transfers. Numerical parity tests cover neighborhood ties and event order.
The native transfer preserves NumPy's dot-product reduction for donor volume, receiver volume
and moved material, so it can retain the Python path's arithmetic order. Model-output parity
is checked against the task-specific mature save at 0.1 Myr checkpoints. Compare land area,
sea level, crust and mantle inventories, and ledger closure at every checkpoint. Report any
divergence rather than assuming bitwise parity. Timing and RSS are descriptive when other work
overlaps.

### Post-fix mature replay: preregistration

To check the reduction-order fix independently of other merged work, replay the same 67.9 Myr
save (SHA-256 above) for 1 Myr in 0.1 Myr checkpoints on merged commit `f84fa47e` in both
arms. The control sets only `app._faults_rust._rust = None` before invoking
`attribute_hm_ratchet.py`; all other native kernels remain enabled. The candidate uses the
normal native fault path. Run the arms sequentially after separate compute-budget checks.
Compare land and continental area, sea level, crust and mantle inventories, and conservation
ledgers at every checkpoint. The expectation is exact equality for these deterministic
recorded metrics; any nonzero difference fails that expectation and will be reported, with
its first checkpoint and size. Prior runs reproduced their selected metrics exactly, so the
observed spread for those runs was zero on this save, not an estimate across worlds. If a
result differs, repeat both arms to distinguish run variability and investigate. Report
runtime and peak RSS as descriptive, recording any overlapping work. This isolates the fault
wrapper path on one save and interval; it does not prove parity for every world or every
intermediate field.

### Step 6 profiles and replay

On `origin/main` `069d1d38` and candidate `49ba239c`, `profile_phases.py --scenarios
step --steps 3 --warmup 1 --wind-model diagnostic` ran sequentially with no tracked heavy
runs at each capacity check. Young used seed 0; mature used the preregistered 67.9 Myr save.
Peak RSS is `/usr/bin/time -l` maximum resident set size in decimal MB. Each entry is a
single run per arm; total-step and RSS differences are susceptible to noise.

| World | Fault updates, baseline → candidate | Total step, baseline → candidate | Peak RSS, baseline → candidate |
|---|---:|---:|---:|
| Young | 0.754 → 0.515 s (−31.7%) | 11.558 → 11.165 s (−3.4%) | 1,076 → 1,136 MB |
| Mature | 1.174 → 0.771 s (−34.3%) | 12.092 → 11.695 s (−3.3%) | 1,153 → 1,102 MB |

A provisional young candidate run before the final boundary geometry changes measured
12.63 s/step, 0.55 s/step in fault updates and 962 MB RSS. It overlapped other work and
baseline setup, and is excluded from the paired table.

The 1 Myr replay used `attribute_hm_ratchet.py <local-save> --myr 1 --checkpoint-myr 0.1
--out <capture>`, sequentially on the same save and commits. A baseline repeat and a candidate
repeat reproduced their respective reported checkpoint values exactly. A fifth isolation run
used the candidate with only `app._faults_rust._rust` set to `None` before invoking the replay;
its land area, sea level, continental area and mantle volume exactly matched the baseline at
all checkpoints. Other native components remained enabled. The compact checkpoint data are in
[fault-kernel-comparison.json](fault-kernel-comparison.json).

| At 68.9 Myr | Baseline | Candidate | Candidate − baseline |
|---|---:|---:|---:|
| Land area (km²) | 171,941,407.993 | 171,801,473.873 | −139,934.120 (−0.081%) |
| Sea level (m) | −60.957943 | −60.990533 | −0.032590 |
| Continental area (km²) | 354,249,271.179 | 354,249,271.179 | 0 |
| Mantle volume (km³) | 40,616,446,488.161 | 40,616,446,488.166 | +0.0046 |
| Live continental material (km³) | 11,487,261,723.187 | 11,487,261,732.348 | +9.161 |
| Continental ledger error (km³) | −704.079204 | −695.127374 | +8.951831 |
| Craton ledger error (km³) | 0.000001024 | 0 | −0.000001024 |
| Mobile-cover ledger error (km³) | 0.000002496 | 0.000002944 | +0.000000448 |

The two repeats show no spread in these selected metrics on this save, not a general estimate
of simulation variability. A further exploratory isolation replay on review-fix commit `26b0a298` kept all native kernels
except `relief_transfer` enabled. It also matched baseline land area, sea level, continental
area and mantle volume exactly at every checkpoint. On this save, restoring only the Python
transfer removes the observed divergence in those metrics. Native transfer sums can differ from
NumPy dot-product order by a few floating-point units; this control supports their role but
does not prove every intermediate field is identical. Land area first differs at the
68.6 Myr checkpoint and varies in sign and size afterward. Do not claim bitwise model parity.
The isolation control covers one save and interval only.

The original affected suite passed 2,697 tests before the review fixes. After the review fixes,
the focused Rust parity file passed 36 tests and the required affected suite passed 2,698 tests
(602 warnings). The stress suite was stopped at the owner's request after 34 passed, with no
failures reported; the remaining stress cases were not run.

Muse's review prompted two non-finite input parity fixes after the profiled candidate: a
non-finite shear sense takes the Python path and foreign-neighbor selection preserves NumPy's
first-NaN ordering. These guards do not alter finite model inputs. The paired profile table
above measures `49ba239c`; the transfer-only control includes those review fixes.

### Review fixes

Claude identified that the native conservative transfer used sequential Rust accumulation where
the original Python path used NumPy/BLAS dot products. The Rust kernel now delegates those three
reductions to `numpy.dot`, retaining the native donor/receiver scan and updates while matching
the reference accumulation order. A 1,000-node parity fixture now asserts exact equality for
both returned arrays, in addition to per-crust-type volume conservation. A separate absolute
sign test pins normal-fault hanging-wall lowering and shoulder uplift; relief-rate and quake
magnitude constants now use named parameters at the Rust boundary.

The reverse-fault guard now runs before trace construction and spatial queries. Boundary angular
velocity lookup uses a sorted owner array and `searchsorted` instead of a Python dictionary
lookup for every outline point. Rust module documentation and distance arithmetic were aligned.

A same-process microbenchmark compared each Python wrapper's Rust path with its NumPy/Python
fallback, using seven samples and the median per-call time. It is a kernel-level diagnostic,
not a simulation profile; arrays used 1,000 affected nodes and an eight-point trace unless noted.

| Kernel | Rust (µs) | Python (µs) | Ratio |
|---|---:|---:|---:|
| nearest trace | 8.31 | 111.28 | 13.4× |
| shear backtrace | 12.48 | 187.03 | 15.0× |
| fault influence | 0.58 | 2.11 | 3.7× |
| foreign nearest | 7.03 | 2,283.53 | 324.9× |
| relief contribution | 5.08 | 14.94 | 2.9× |
| relief transfer | 16.74 | 87.05 | 5.2× |
| boundary runs | 1.97 | 148.62 | 75.4× |
| unloading stress (8 values) | 0.29 | 1.60 | 5.5× |
| quake magnitude (scalar) | 0.87 | 1.48 | 1.7× |
| boundary regime | 1.42 | 4.23 | 3.0× |
| moment magnitude (scalar) | 0.70 | 1.26 | 1.8× |
| boundary resampling (8 points) | 0.79 | 6.73 | 8.5× |
| boundary strands (8 points) | 0.50 | 14.97 | 30.0× |

The reproducible harness is `bin/debug/bench_fault_kernels.py`. This synthetic microbenchmark
indicates each measured wrapper path is faster at these input
sizes, including the scalar and short-trace kernels. It does not attribute the end-to-end fault
phase reduction among kernels and should not be read as production call-weighted timing.
The mature replay divergence above was measured before the reduction-order fix; the new exact
transfer parity test covers randomized arrays and bounds. The post-fix replay below checks
the revised code on the mature save.


### Post-fix mature replay result

The preregistered 1 Myr replay ran at 0.1 Myr checkpoints on the same 67.9 Myr save and
SHA-256 above. Both arms used checkout `917d9ef7`, whose model code is identical to merged
`f84fa47e`; its additional commits only add the Track C report and this preregistration.
The control set only `app._faults_rust._rust = None`; the native arm used the normal Rust
fault path. Both otherwise used the same native kernels. The command was:

```bash
PYTHONPATH=backend backend/.venv/bin/python bin/debug/attribute_hm_ratchet.py \
  <local-save> --myr 1 --checkpoint-myr 0.1 --out <capture>
```

For the control, the script was invoked through `runpy.run_path` after setting
`app._faults_rust._rust = None`. The two arms ran sequentially; the control overlapped two
unit workers under a one-run user override, and the native arm started with no other tracked
heavy runs. Consequently their runtimes and RSS are descriptive and not a performance
comparison.

| At 68.9 Myr | Python fault control | Native fault path | Difference |
|---|---:|---:|---:|
| Land area (km²) | 171,941,407.993 | 171,941,407.993 | 0 |
| Sea level (m) | −60.957943040 | −60.957943040 | 0 |
| Continental area (km²) | 354,249,271.179 | 354,249,271.179 | 0 |
| Mantle volume (km³) | 40,616,446,488.161 | 40,616,446,488.161 | 0 |
| Live continental material (km³) | 11,487,261,723.187 | 11,487,261,723.187 | 0 |
| Continental ledger error (km³) | −704.079204352 | −704.079204352 | 0 |
| Craton ledger error (km³) | 0.000001024 | 0.000001024 | 0 |
| Mobile-cover ledger error (km³) | 0.000002496 | 0.000002496 | 0 |
| Runtime | 134.8 s | 122.3 s | not comparable |
| Peak RSS | 1,045.5 MiB | 1,038.3 MiB | not comparable |

All recorded non-timing checkpoint fields matched exactly at all 11 checkpoints, including
crust and mantle inventories, phase budgets, ledgers and per-plate metrics. This includes
68.6 Myr, where the earlier pre-fix replay first differed. The result meets the preregistered
expectation on this save and interval; it is not proof of equality for every world or every
intermediate field. The compact selected checkpoint data are in
[fault-postfix-replay-comparison.json](fault-postfix-replay-comparison.json).
