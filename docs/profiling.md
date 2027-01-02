# Profiling

On a young Standard world, [stepping](../backend/app/world.py) took **6.82 s per
10,000 years** on average. [Rendering](../backend/app/render_image.py) the resulting
map took **0.62 s**. Stepping used **92%** of the time for those two operations
together (34.09 of 37.19 s).

For a faster step, start with [lake solves](#where-a-step-goes). For the
highest self time per step, see [ocean circulation](#five-10000-year-steps).
For the older 100,000-year workload, start with [ice](#two-100000-year-steps).

## Wall time

These measurements use `perf_counter` with profiling off. Each row after warm-up
covers the same five world states, from 20,000 through 60,000 years.

| Operation | Calls | Total (s) | Mean (s) | Median (s) | Range (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generate a fresh world | 1 | 11.90 | 11.90 | — | — |
| First step, excluded from the mean below | 1 | 9.15 | 9.15 | — | — |
| Advance one step | 5 | 34.09 | 6.82 | 6.07 | 5.73–9.26 |
| First PNG after a step | 5 | 3.10 | 0.62 | 0.55 | 0.55–0.89 |
| Repeat that PNG without stepping | 5 | 2.62 | 0.52 | 0.52 | 0.52–0.53 |

The five steps took 9.26, 6.07, 5.92, 7.10 and 5.73 s in order. The first PNG
took 0.89 s and the next four took about 0.55 s each. Use the first-render row
for a changing world. Repeating the same map can reuse cached data.

## Where a step goes

Six lake solves took **1.82 s per step**, about a quarter of the traced time.
Ocean circulation took another 0.96 s.

The [phase tracer](../bin/debug/profile_phases.py) timed the same five steps in
a separate run (7.43 s/step). The rows below cover distinct parts of a step.
The last column shows how the same functions timed under `cProfile`, including
their callees. The difference is largest for lakes, where the profiler records
hundreds of thousands of small calls. Run-to-run variation also affects
these figures.

| Work | Function | Calls/step | Phase s/step | Share of traced step | cProfile s/step |
| --- | --- | ---: | ---: | ---: | ---: |
| Lake storage and spill | `solve_lakes_prognostic` | 6 | 1.82 | 24.5% | 3.09 |
| Ocean circulation | `solve_ocean_climate` | 1 | 0.96 | 12.9% | 0.91 |
| Merging and splitting | `apply_topology_changes` | 1 | 0.63 | 8.5% | 0.62 |
| Faults | `update_faults` | 1 | 0.54 | 7.3% | 0.77 |
| Ice sheets | `ice_sheet.step_ice` | 40 | 0.51 | 6.8% | 0.46 |
| Mantle flow and plate motion | `shift_plates_quasistatic` | 1 | 0.49 | 6.6% | 0.64 |
| Seafloor gaps | `fill_gaps_by_growing_neighbours` | 1 | 0.24 | 3.2% | 0.19 |
| Collisions | `observe_contacts` | 1 | 0.24 | 3.2% | 0.29 |

For example, the broader `apply_erosion` phase took 4.72 s/step. It includes
the lakes, ice and ocean rows above. Only 0.09 s/step fell outside its traced
children.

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

The profiler recorded **44.72 s** across the five steps. Elapsed time with
profiling enabled was 44.74 s, **31% above** the 34.09 s baseline. Frequent
Python calls pay more of this overhead than long native calls. Use these
numbers to locate work and the wall timings to evaluate a change.

| Function | Calls | Self (s) | Self share | Self ms/step | Self ms/call | Inclusive (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`OceanSolver.step`](../backend/app/hydroclimate/ocean.py) | 5 | 4.480 | 10.0% | 896 | 895.95 | 4.480 |
| [`mantle_bloom_rust.step_ice`](../backend/rust/src/ice_step.rs) | 200 | 2.312 | 5.2% | 462 | 11.56 | 2.312 |
| `CellHypsometry.mean_depth` | 296,013 | 1.690 | 3.8% | 338 | 0.0057 | 2.914 |
| `_advance_prognostic_body` | 192,925 | 1.417 | 3.2% | 283 | 0.0073 | 9.707 |
| [`KdIndex.query`](../backend/app/spatial_index.py) | 44,950 | 1.273 | 2.8% | 255 | 0.0283 | 1.273 |
| `CellHypsometry.wet_fraction` | 175,111 | 0.981 | 2.2% | 196 | 0.0056 | 1.552 |
| `_loss_by_node` | 166,538 | 0.835 | 1.9% | 167 | 0.0050 | 2.503 |
| [`locate_cells`](../backend/app/sparse_quad_patch.py) | 5,858 | 0.819 | 1.8% | 164 | 0.1398 | 1.212 |
| `_ordered_spill_bodies` | 1,965 | 0.594 | 1.3% | 119 | 0.3020 | 1.133 |

**Lake updates.** The [temperature loop](../backend/app/hydroclimate/hydrology.py)
called [`solve_lakes_prognostic`](../backend/app/hydroclimate/lakes.py) 30 times,
reaching its six-solve limit on all five steps. Those solves made 649 calls to `_settle_prognostic_slice`.
The solver spent 0.151 s in its own body and 15.436 s including callees. Start with how often the body updates need depth and wet area.
`mean_depth` and `wet_fraction` together accounted for 471,124 calls and
2.671 s of self time. Check whether any repeated evaluations use the same
water level, member cells and glacier mask before attempting reuse.

**Ocean circulation.** Of 4.574 s in `solve_ocean_climate`,
4.480 s went into the native step. Profile [the Rust solver](../backend/rust/src/ocean.rs)
to separate its costs. Reducing Python call overhead here has little room to help.

**Threaded work.** The [two seasonal workers](../backend/app/hydroclimate/climate_moisture.py)
overlap. Direct timers around [`solve_lfpm_rs`](../backend/app/hydroclimate/lfpm.py)
measured 10 calls taking 1.485 s summed across workers. Merging overlapping
intervals gives **0.783 s elapsed** (157 ms/step). This time is already inside
the climate phase. On this Python build the profiler sometimes attributes
more self than inclusive time to concurrent calls. The tables omit those
rows, including thread bookkeeping and the pooled NumPy `reduce` entry.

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

These are selected costs from one generation (12.32 s profiled), five
first renders (3.10 s) and five repeats (2.63 s). Each share uses its own
operation's total.

| Operation | Function | Calls | Self (s) | Self share | Self ms/call | Inclusive (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Generate | SciPy `csr_sort_indices` | 131 | 1.060 | 8.6% | 8.09 | 1.060 |
| Generate | `OceanSolver.step` | 1 | 0.910 | 7.4% | 909.82 | 0.910 |
| Generate | `nearest_seed_labels_rs` | 150 | 0.806 | 6.5% | 5.38 | 0.806 |
| Generate | SciPy `coo_tocsr` | 179 | 0.643 | 5.2% | 3.59 | 0.643 |
| Generate | `healpix_ang2pix_rs` | 95 | 0.562 | 4.6% | 5.91 | 0.562 |
| First PNG | `render_biome_or_combined` | 5 | 2.872 | 92.7% | 574.46 | 2.872 |
| First PNG | `group_rivers` | 5 | 0.014 | 0.5% | 2.89 | 0.156 |
| Repeat PNG | `render_biome_or_combined` | 5 | 2.546 | 96.8% | 509.15 | 2.546 |

These PNG and MP4 timings predate the [polar and seam coverage changes](https://github.com/adubey/mantle-bloom/pull/1414)
that merged during measurement. The [Rust renderer](../backend/app/_render_rust.py)
handled all ten PNGs.
The first renders spent 0.226 s total preparing snapshots. For a map-only
speedup, measure inside [`render_biome_or_combined`](../backend/rust/src/render/mod.rs) first.

## MP4 recording

Each run drove [`stream_animation_mp4`](../backend/app/render_image.py) on a fresh
world at 10,000 years per step. The first frame shows the starting world.
The timer includes rendering and H.264 encoding through the finished MP4.
It excludes generation, [route and session work](../backend/app/main.py),
intermediate previews and browser rendering.

### Latest run (`7c7a7953`, Apple A18 Pro, 8 GB RAM, Python 3.14.6)

Measured 2027-01-01 with `MANTLE_BLOOM_THREADS=1` (the default for direct
Python scripts and offline tools in [`thread_options.py`](../backend/app/thread_options.py),
which also forces `render_pool_threads=1` and disables pipelined frame
rendering in `stream_animation_mp4`) and with `MANTLE_BLOOM_THREADS=auto` (the
default in `bin/restart.sh`, [`desktop.py`](../backend/app/desktop.py), and
[`hosted.py`](../backend/app/hosted.py), which gives `render_pool_threads=2`
and enables parallel frame rendering on the 4-frame run).
Both thread modes produced **identical MP4 byte sizes** because
[`Mp4FrameEncoder`](../backend/app/render_image.py) pins `thread_count = 1`
(#1409).

| Thread mode | Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Non-step (s) | Step share | MP4 bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Default (`1`) | 1 | 4 | 3 | 2.97 | 36.19 | 45.50 | 9.31 | 79.5% | 256,051 |
| `auto` | 1 | 4 | 3 | 1.23 | 16.52 | 18.86 | 2.34 | 87.6% | 256,051 |
| Default (`1`) | 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 2.61 | 87.51 | 91.89 | 4.38 | 95.2% | 177,420 |
| `auto` | 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 1.25 | 55.50 | 57.98 | 2.47 | 95.7% | 177,420 |

Switching from default (`1`) to `auto` cut the 4-frame run by **2.41×**
(45.50 s → 18.86 s) and the 10-step-per-frame run by **1.58×** (91.89 s →
57.98 s), cutting non-step time from 9.31 s to 2.34 s on the 4-frame run via
2-thread Rust rendering plus overlapped frame rendering.

### Per-frame breakdown (default `MANTLE_BLOOM_THREADS=1`, after 1 warmup step)

| Stage | Time (ms) | Notes |
| --- | ---: | --- |
| [`build_render_snapshot`](../backend/app/_render_rust.py) (cold) | 76.6 | Top `cProfile` self times: `KdIndex.query` (30 ms), `csr_sort_indices` (9 ms), `spatial_index.__init__` (8 ms), `coo_tocsr` (5 ms), `spill_path_rs` (4 ms). `_rivers_to_draw` / `group_rivers` accounts for 35–36 ms inclusive. |
| [`build_render_snapshot`](../backend/app/_render_rust.py) (warm) | 38.7 | Repeated snapshot on the same world state |
| `render_snapshot` (`png=True, rgb=True`) | 1,287.8 mean | 1,757.7 ms cold, 1,051.0–1,054.8 ms warm |
| `render_snapshot` (`png=False, rgb=True`) | 1,026.0 mean | Isolates raster + RGB copy (~24 ms less than PNG+RGB) |
| `render_snapshot` (`png=True, rgb=False`) | 1,058.3 mean | Isolates raster + PNG encode |
| `render_snapshot` (`png=False, rgb=False`) | 1,034.2 mean | Pure Rust [`render_biome_or_combined`](../backend/rust/src/render/mod.rs) (~97% of `render_snapshot`) |
| [`Mp4FrameEncoder`](../backend/app/render_image.py) (4 frames, current `tc=1`, default preset) | 120.6 | `add=[6.2, 4.3, 4.0, 3.9]`, `flush=102.1 ms`, 159,260 B |
| `Mp4FrameEncoder` (4 frames, `tc=1`, `preset=veryfast`) | 65.4 | 1.8× faster, still serial (`flush=46.9 ms`), 163,033 B (+2.4%) |
| `Mp4FrameEncoder` (4 frames, `tc=0` auto, default preset) | 49.3 | 2.4× faster (`flush=39.5 ms`), 161,536 B (+1.4%), trades cross-mode determinism (#1409) |
| `Mp4FrameEncoder` (4 frames, `tc=0` auto, `preset=veryfast`) | 25.4 | 4.7× faster (`flush=15.3 ms`), 166,095 B (+4.3%) |

`rgb24` returned from Rust is already `C_CONTIGUOUS` (`(1222, 2200, 3)`,
`uint8`), so `np.ascontiguousarray(rgb24)` in `_encode_rgb_to_mp4` is a
no-op check.

### Optimization opportunities

1. **Offline/script thread mode (`MANTLE_BLOOM_THREADS=1`).** App launchers
   (`bin/restart.sh`, `desktop.py`, `hosted.py`) already default to `auto`
   (#1409), while direct scripts and `profile_functions.py` default to `1`.
   Pass `MANTLE_BLOOM_THREADS=auto` when benchmarking user-facing video speed.
2. **Rust `gaussian_blur_rgb` ([`raster.rs`](../backend/rust/src/render/raster.rs)).**
   Previously used a naive O(radius) inner box sum across 3 horizontal +
   vertical passes over two ~64 MB `f64` buffers (2200 × 1222). Switched to an
   O(1) sliding-window pass with L1-friendly coarse vertical bands (bit-exact,
   `max_diff = 0`, 0/8,065,200 channels changed vs baseline `rgb` SHA-256
   `00aa8821…`). Direct single-thread `2200 × 1222` benchmark:
   `l=0` **85.8 → 48.6 ms (1.76×)**, `l=1` **68.7 → 47.0 ms (1.46×)**.
   (Full `render_snapshot` wall timing overlapped another agent's profiling
   run at load 4–21, so re-measure idle before quoting a full-frame delta.)
3. **Skip empty canyon blur in `draw_rivers_rgb` ([`raster.rs`](../backend/rust/src/render/raster.rs)).**
   Lazily allocates `canyon_mask` and skips the full-frame `gaussian_blur_gray`
   when no river segment has `canyon_fill > 0`.
4. **Rust `render_biome_or_combined` per-frame work ([`mod.rs`](../backend/rust/src/render/mod.rs)).**
   Rebuilds `KdTree::build(&pts_v)` on every frame and allocates/repacks
   `sampled_rows: Vec<Vec<SampledCell>>` into five separate vectors plus a
   flattened `flat_cells` copy. Reusing or flattening directly cuts allocation
   and memory traffic inside the ~1,030 ms/frame single-threaded raster path.
5. **`Mp4FrameEncoder` libx264 preset ([`render_image.py`](../backend/app/render_image.py)).**
   Setting `preset="veryfast"` while keeping `thread_count = 1` preserves
   serial determinism (#1409) and cuts 4-frame encode time from 120.6 ms to
   65.4 ms (1.8× faster) for +2.4% file size.
6. **Snapshot river grouping ([`_render_rust.py`](../backend/app/_render_rust.py)).**
   `_rivers_to_draw` / `group_rivers` is nearly half of a cold
   `build_render_snapshot` (35–36 ms of 76.6 ms). Caching river grouping across
   unchanged hydrology states avoids redoing `KdIndex.query` (30 ms) when
   re-rendering or adjusting view settings.

### Previous run (`6b607435`, Apple M4, 16 GB RAM, Python 3.15.3)

| Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Step share |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 | 3 | 1.00 | 26.16 | 27.86 | 93.9% |
| 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 0.92 | 78.39 | 79.95 | 98.0% |

The runs cover different spans of simulated time and different hardware/thread
defaults. Compare the share spent stepping within each run. The four-frame
stream with `auto` can render intermediate frames while the next step runs, so
subtracting step time from total time would miss overlapped rendering. Neither
run measures a full-length movie.

## Reproduce the profile

Measured 2026-12-28 on [`6b607435`](https://github.com/adubey/mantle-bloom/commit/6b60743562147690f15c5d9aa6f0bf688a4fbc87)
with a 10-core Apple M4, 16 GB RAM, macOS, Python 3.15.3, [pinned dependencies](../backend/constraints.txt)
and the release Rust extension. Each run started in a fresh process with no
other heavy runs listed by the [compute check](../.agents/skills/compute-budget/SKILL.md).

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
