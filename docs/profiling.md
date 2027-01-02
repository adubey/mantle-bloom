# Profiling

On a young Standard world with `MANTLE_BLOOM_THREADS=auto` (`7c7a7953`),
[stepping](../backend/app/world.py) took **7.08 s per 10,000 years** on average
on an Apple A18 Pro (8 GB RAM, 6 cores). [Rendering](../backend/app/render_image.py)
the resulting map took **1.20 s**. Stepping used **85.5%** of the time for those
two operations together (35.40 of 41.42 s).

Since [`6b607435`](https://github.com/adubey/mantle-bloom/blob/6b60743562147690f15c5d9aa6f0bf688a4fbc87/docs/profiling.md),
lake solves and ocean circulation moved largely into Rust and dropped sharply as
a share of a step. For a faster step now, start with
[stepping optimization opportunities](#stepping-optimization-opportunities)
(`_blocked_contact_response`, `KdIndex` builds/queries, `gather_boundary_force_inputs`,
and `locate_cells`). For the older 100,000-year workload, start with
[ice](#two-100000-year-steps).

## Wall time

These measurements use `perf_counter` with profiling off and
`MANTLE_BLOOM_THREADS=auto`. Each row after warm-up covers the same five world
states, from 20,000 through 60,000 years.

| Operation | Calls | Total (s) | Mean (s) | Median (s) | Range (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generate a fresh world | 1 | 29.23 | 29.23 | — | — |
| First step, excluded from the mean below | 1 | 9.21 | 9.21 | — | — |
| Advance one step | 5 | 35.40 | 7.08 | 6.44 | 5.72–8.79 |
| First PNG after a step | 5 | 6.01 | 1.20 | 1.11 | 0.90–1.78 |
| Repeat that PNG without stepping | 5 | 4.68 | 0.94 | 0.98 | 0.77–1.13 |

The five steps took 8.79, 8.15, 6.44, 6.30 and 5.72 s in order. The first PNG
took 1.78 s and the next four took 0.90–1.31 s each. Use the first-render row
for a changing world. Repeating the same map can reuse cached data.

## Where a step goes

The [phase tracer](../bin/debug/profile_phases.py) timed the same five steps in
a separate run (**7.22 s/step** traced, `MANTLE_BLOOM_THREADS=auto`). Lake solves
and ocean currents are no longer the dominant phases:

- **Resolving lakes** (`solve_lakes_prognostic`): **0.25 s/step (3.4%)** (down
  from 1.82 s/step, 24.5% on `6b607435`).
- **Ocean circulation** (`solve_ocean_climate`): **0.12 s/step (1.7%)** (down
  from 0.96 s/step, 12.9% on `6b607435`).

| Work | Phase / function | Calls/step | Incl s/step | Own s/step | Share of traced step |
| --- | --- | ---: | ---: | ---: | ---: |
| Erosion & sediment | `Eroding and depositing sediment` | 1 | 3.05 | 0.18 | 42.2% |
| Rivers & lakes (child) | `Resolving rivers and lakes` | 1 | 1.75 | 0.54 | 24.2% |
| Climate (child) | `Resolving climate` | 1 | 0.81 | 0.69 | 11.2% |
| Ice march (child) | `Solving march ice` (`step_ice`) | 40 | 0.55 | 0.03 | 7.7% |
| Lakes (child) | `Resolving lakes` (`solve_lakes_prognostic`) | 6 | 0.25 | 0.25 | 3.4% |
| Sea level (child) | `Re-solving march sea level` | 39 | 0.18 | 0.10 | 2.6% |
| Ocean currents (child) | `Computing ocean currents` (`solve_ocean_climate`) | 1 | 0.12 | 0.12 | 1.7% |
| Plate motion | `Coupled plate solve` (`solve_plates_quasistatic`) | 1 | 0.86 | 0.51 | 12.0% |
| Merging & splitting | `Merging and splitting plates` (`Finding rifts`) | 1 | 0.84 | 0.03 | 11.6% |
| Faults | `Updating faults` | 1 | 0.71 | 0.10 | 9.8% |
| Reshaping plates | `Reshaping plates` | 1 | 0.42 | 0.25 | 5.9% |
| Collisions | `Detecting collisions` | 1 | 0.41 | 0.28 | 5.7% |
| Seafloor gaps | `Filling seafloor gaps` | 1 | 0.37 | 0.02 | 5.2% |
| Stats & unloading | `Recording stats` + `Triggering ice-unloading earthquakes` | 1 | 0.19 | 0.19 | 2.7% |
| Untraced | `(untraced: not under any hook)` | — | 0.26 | — | 3.6% |

`Gathering boundary forces` (`gather_boundary_force_inputs`) appears separately
under three phases — 23 calls in coupled plate solve (**0.13 s**), 23 in finding
rifts (**0.12 s**), and 23 in detecting collisions (**0.10 s**) — totaling
**0.35 s/step** in traced time alone.

## Time spent in functions

A separate `cProfile` run repeated the same operations. **Self** (`tottime`) counts
time in a function across all calls, excluding separately recorded callees.
**Inclusive** (`cumtime`) includes those callees. Use inclusive time to find an
expensive phase, then rank by self time within it. Adding a parent’s inclusive
time to its children counts the same work twice.

Self percentages divide by the profiled time for that operation. Self ms/call
divides by the actual call count. A Rust entry point includes the work behind
the Python boundary. Its self time cannot identify individual Rust routines.

### Five 10,000-year steps

The profiler recorded **37.12 s** across the five steps (`MANTLE_BLOOM_THREADS=auto`,
mean **7.43 s/step** vs 7.08 s/step unprofiled, ~5% overhead). Frequent Python
calls pay more of this overhead than long native calls. Use these numbers to
locate work and the wall timings to evaluate a change.

| Function | Calls | Self (s) | Self share | Self ms/step | Self ms/call | Inclusive (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`KdIndex.query`](../backend/app/spatial_index.py) | 35,585 | 2.518 | 6.8% | 504 | 0.0708 | 2.518 |
| [`mantle_bloom_rust.step_ice`](../backend/rust/src/ice_step.rs) | 200 | 2.123 | 5.7% | 425 | 10.61 | 2.123 |
| [`locate_cells`](../backend/app/sparse_quad_patch.py) | 6,147 | 1.247 | 3.4% | 249 | 0.2028 | 1.818 |
| [`spatial_index.__init__`](../backend/app/spatial_index.py) | 1,197 | 0.918 | 2.5% | 184 | 0.7672 | 0.931 |
| [`torque._blocked_contact_response`](../backend/app/torque.py) (`<genexpr>`) | 3,661,443 | 0.691 | 1.9% | 138 | 0.0002 | 1.058 |
| [`torque._blocked_contact_response`](../backend/app/torque.py) | 5 | 0.625 | 1.7% | 125 | 124.95 | 1.976 |
| `LakeSettler.settle` (Rust) | 668 | 0.561 | 1.5% | 112 | 0.8402 | 0.669 |
| `geometry.angular_distance` | 45,128 | 0.548 | 1.5% | 110 | 0.0121 | 1.137 |
| `np.ndarray.tolist` | 628 | 0.524 | 1.4% | 105 | 0.8341 | 0.524 |
| `mantle_bloom_rust.connected_ocean_mask` | 200 | 0.482 | 1.3% | 96 | 2.412 | 0.482 |
| `mantle_bloom_rust.routing_order_rs` | 85 | 0.445 | 1.2% | 89 | 5.240 | 0.445 |
| `mantle_bloom_rust.solve_sea_level_connected` | 200 | 0.445 | 1.2% | 89 | 2.225 | 0.445 |
| `dict.get` | 4,109,850 | 0.418 | 1.1% | 84 | 0.0001 | 0.418 |
| [`OceanSolver.step`](../backend/app/hydroclimate/ocean.py) | 5 | 0.349 | 0.9% | 70 | 69.76 | 0.349 |
| [`torque.gather_boundary_force_inputs`](../backend/app/torque.py) | 460 | 0.195 | 0.5% | 39 | 0.4247 | 1.611 |
| [`faults._apply_plate_fault_relief`](../backend/app/faults.py) | 115 | 0.181 | 0.5% | 36 | 1.571 | 1.248 |

**Lake updates.** [`solve_lakes_prognostic`](../backend/app/hydroclimate/lakes.py)
now uses Rust (`LakeSettler.settle`, `project_lake_body`,
`integrate_body_volume`) and fell to **1.461 s inclusive across 30 calls**
(292 ms/step, 0.25 s/step traced).

**Ocean circulation.** `OceanSolver.step` took **0.349 s** across 5 steps
(70 ms/step), down from 4.480 s (896 ms/step) on `6b607435`.

**Threaded work.** The [two seasonal workers](../backend/app/hydroclimate/climate_moisture.py)
overlap. Direct timers around [`solve_lfpm_rs`](../backend/app/hydroclimate/lfpm.py)
measured 10 calls taking **2.747 s** summed across workers. Merging overlapping
intervals gives **1.445 s elapsed** (**289 ms/step**). This time is already
inside the climate phase. On Python 3.14 the profiler sometimes attributes more
self than inclusive time to concurrent calls; those rows are omitted from the
table above.

### Stepping optimization opportunities

1. **Vectorize and cache key remapping in [`_blocked_contact_response`](../backend/app/torque.py) (~1.98 s / 395 ms/step incl).**
   Inside the `(front_id, side)` loop, lines 2029–2035 rebuild a Python dict
   `{int(key): i for i, key in enumerate(masks.node_keys)}` and run
   `np.fromiter((previous_index.get(int(key), -1) for key in current_keys), ...)`
   on every front/neighbour pair — generating **3.66M** generator calls and
   **4.11M** `dict.get` calls across 5 steps. Replace with a per-`plate_id`
   cached vectorized `np.argsort` + `np.searchsorted` lookup.
2. **Reuse `KdIndex` instances across phases ([`spatial_index.py`](../backend/app/spatial_index.py)).**
   Steps currently build **1,197** trees (184 ms/step) and execute **35,585**
   queries (504 ms/step). Sharing built trees within phases where plate node
   positions do not move cuts both build and query overhead.
3. **Deduplicate [`gather_boundary_force_inputs`](../backend/app/torque.py) across phases (460 calls, 1.61 s incl / 322 ms/step).**
   Called 23 times each in coupled plate solve, finding rifts, and collision
   detection (plus 23 more times per step). Sharing boundary inputs or caching
   unchanged geometry across consecutive phases avoids redundant work.
4. **Speed up [`sparse_quad_patch.locate_cells`](../backend/app/sparse_quad_patch.py) (6,147 calls, 249 ms/step self / 364 ms/step incl).**
   Allocates `face_lookup` and calls `np.einsum` + `_FACE_*[face]` fancy
   indexing three times per call. Hoist `face_lookup` to module scope and
   replace the three `einsum` calls with direct axis component indexing (or
   move to Rust).
5. **Glacier-march sea level checks (185 ms/step).**
   `connected_ocean_mask` (482 ms) and `solve_sea_level_connected` (445 ms) run
   200 times each across 5 steps during the glacier march. Check whether
   unchanged masks or smaller substeps can skip redundant full-grid solves.
6. **Ice stepping ([`step_ice`](../backend/rust/src/ice_step.rs), 425 ms/step).**
   Now the largest single native stepping function on the short run as well as
   the long run.

### Two 100,000-year steps

The previous report used 100,000-year steps. To revisit that case, the
`--long-steps` run uses the same seed and densities with backend defaults
(1,000-year lake slices and no polar land restriction). It starts at year zero,
with no warm-up or intervening renders. Multiple settings differ from the
10,000-year run, so this comparison cannot isolate the effect of step size.

| Years advanced | Wall (s) | Profiled (s) | Native `step_ice` calls | Ice self (s) | Ice self share | Ice ms/call |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0–100,000 | 22.08 | 24.07 | 183 | 15.93 | 66.2% | 87.0 |
| 100,000–200,000 | 81.98 | 90.61 | 183 | 81.53 | 90.0% | 445.5 |

**The same number of ice solves took 5.1 times as long.** The second
[glacier march](../backend/app/hydroclimate/hydrology.py) spent 83.66 s
including children, of which 81.53 s went to [native ice stepping](../backend/rust/src/ice_step.rs).
Start by timing work *inside* each solve. A one-second macOS `sample` of the
second wall step found [`build_shape`](../backend/rust/src/plastic.rs) and
[`IndexedHeap::pop`](../backend/rust/src/distance.rs) active. That sample
suggests where to instrument next, but cannot establish their shares across
the full step. Sampling may have added overhead to the second wall measurement.

### Generation and PNG rendering

These are selected costs from one generation (**32.20 s** profiled), five
first renders (**5.65 s**) and five repeats (**4.52 s**) on `7c7a7953` with
`MANTLE_BLOOM_THREADS=auto`. Each share uses its own operation's total.

| Operation | Function | Calls | Self (s) | Self share | Self ms/call | Inclusive (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Generate | `healpix_ang2pix_rs` | 95 | 2.454 | 7.6% | 25.83 | 2.454 |
| Generate | `KdIndex.query` | 1,842 | 2.077 | 6.4% | 1.13 | 2.077 |
| Generate | SciPy `csr_sort_indices` | 131 | 2.066 | 6.4% | 15.77 | 2.066 |
| Generate | `nearest_seed_labels_rs` | 150 | 2.043 | 6.3% | 13.62 | 2.043 |
| Generate | `OceanSolver.step` | 1 | 1.806 | 5.6% | 1,805.5 | 1.806 |
| Generate | SciPy `coo_tocsr` | 170 | 1.175 | 3.6% | 6.91 | 1.175 |
| First PNG | `render_biome_or_combined` | 5 | 5.064 | 89.7% | 1,012.9 | 5.064 |
| First PNG | `KdIndex.query` | 5 | 0.143 | 2.5% | 28.62 | 0.143 |
| First PNG | `spatial_index.__init__` | 5 | 0.136 | 2.4% | 27.16 | 0.137 |
| Repeat PNG | `render_biome_or_combined` | 5 | 4.356 | 96.4% | 871.3 | 4.356 |

The [Rust renderer](../backend/app/_render_rust.py) handled all ten PNGs.
The first renders spent 0.583 s total in `build_render_snapshot`. For a map-only
speedup, measure inside [`render_biome_or_combined`](../backend/rust/src/render/mod.rs) first.

## MP4 recording

Each run drove [`stream_animation_mp4`](../backend/app/render_image.py) on a fresh
world at 10,000 years per step. The first frame shows the starting world.
The timer includes rendering and H.264 encoding through the finished MP4.
It excludes generation, [route and session work](../backend/app/main.py),
intermediate previews and browser rendering.

| Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Step share |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 | 3 | 1.00 | 26.16 | 27.86 | 93.9% |
| 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 0.92 | 78.39 | 79.95 | 98.0% |

The runs cover different spans of simulated time. Compare the share spent
stepping within each run. The four-frame stream can render intermediate
frames while the next step runs, so subtracting step time from total time
would miss overlapped rendering. Neither run measures a full-length movie.

## Reproduce the profile

Measured 2027-01-01 on `7c7a7953` with a 6-core Apple A18 Pro, 8 GB RAM, macOS,
Python 3.14.6, `MANTLE_BLOOM_THREADS=auto`, [pinned dependencies](../backend/constraints.txt)
and the release Rust extension (except `--long-steps` and MP4 recording, which
retain the earlier 2026-12-28 `6b607435` Apple M4 numbers). Each run started in
a fresh process with no other heavy runs listed by the
[compute check](../.agents/skills/compute-budget/SKILL.md).

- **World** — seed 0, 23 plates, 125,160 initial nodes, node/climate/fluid densities
  4/4/2, ocean nside 16. The short run keeps land off the poles and uses rift
  lines, 50-year lake slices and 250-year glacier slices in resolve mode.
  See [UI controls](../frontend/src/uiDefaults.ts) and the
  [driver](../bin/debug/profile_functions.py) for the settings.
- **Map** — Elevation & Biome (`combined`), Eckert IV (`eckert4`), identity
  rotation, 2200 × 1222 pixels. Timers exclude module startup, HTTP and browser work.
- **Limits** — One young world gives a short sample. The model logged lake and
  ice depth caps and glacier drainage warnings. These timings include those
  paths. Recheck on a mature save before predicting the cost of a long replay.

Run `./bin/setup.sh` from the repository root. Run the commands below one at a
time, checking `python3 bin/compute_budget.py check --run sim --gb 3` before
each invocation. For timing comparisons, wait for an idle machine.

```sh
export PYTHONHASHSEED=0 PYTHONPATH=backend
backend/.venv/bin/python bin/debug/profile_functions.py wall
backend/.venv/bin/python bin/debug/profile_functions.py phases
backend/.venv/bin/python bin/debug/profile_functions.py functions
backend/.venv/bin/python bin/debug/profile_functions.py animation
backend/.venv/bin/python bin/debug/profile_functions.py animation --steps-per-frame 10
backend/.venv/bin/python bin/debug/profile_functions.py wall --long-steps
backend/.venv/bin/python bin/debug/profile_functions.py functions --long-steps
```

`phases` uses the existing span tracer for the five steps.
`functions` prints rows with at least 0.5% self or inclusive time, sorted by
self time. An asterisk flags self time higher than inclusive time.
For a saved world, use
[`profile_phases.py`](debugging/scripts-infrastructure.md#profile_phasespy).
Its exclusive time subtracts only traced children, so it can include untraced
calls that `cProfile` lists separately.

## Earlier measurements

The [previous report](https://github.com/adubey/mantle-bloom/blob/6b60743562147690f15c5d9aa6f0bf688a4fbc87/docs/profiling.md)
preserves the original animation runs, k-d tree comparisons and
[Item 4 HEALPix experiments, including phases 2 and 4](https://github.com/adubey/mantle-bloom/blob/6b60743562147690f15c5d9aa6f0bf688a4fbc87/docs/profiling.md#L567-L1023).
Those measurements predate the current plate surface and seasonal climate
solver. Hardware, controls and model changes prevent a direct speedup claim.
