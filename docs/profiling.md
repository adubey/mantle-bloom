# Profiling

On a young Standard world with `MANTLE_BLOOM_THREADS=auto` (`701e1ba6`),
[stepping](../backend/app/world.py) took **7.00 s per 10,000 years** on average
on an Apple A18 Pro (8 GB RAM, 6 cores, with `app.desktop` active in the
background at ~105–127% CPU; see [Reproduce the profile](#reproduce-the-profile)).
[Rendering](../backend/app/render_image.py) the resulting map took **1.00 s**
mean (**0.90 s** median; **0.76 s** on a repeat render). Stepping used **87.5%**
of the time for those two operations together (35.02 of 40.00 s) and **90–97%**
of a 10,000-year-step MP4 recording.

Since `7c7a7953`, polarity-frame remapping (`_blocked_contact_response`, #1522),
bounded boundary-force KD-tree queries (#1530), spatial-index reuse (#1524),
faster `locate_cells` (#1525), Rust render sliding-window blur (#1519),
row-hoisted render sampling (#1523), faster biome blending (#1527), and the
`libx264` `veryfast` MP4 preset (#1531) have landed. `_blocked_contact_response`
dropped out of the top profile, `KdIndex.query` calls per 5 steps fell from
35,585 to **16,438**, `gather_boundary_force_inputs` inclusive time fell from
1.61 s to **1.11 s**, first-PNG wall time dropped from 1.20 s to **1.00 s**
(repeat 0.94 s → **0.76 s**), and world generation dropped from 29.23 s to
**24.29 s**.

For a faster 10,000-year step (and faster 10,000-year-step videos, where
stepping is 90–97%+ of runtime), start with
[stepping optimization opportunities](#stepping-optimization-opportunities)
(glacier march + sea-level re-solves, fault loops and `_plate_stress`,
`route_downstream` `.tolist()` sums, `_leaf_key_at` / `locate_cells`, and
cross-phase `world_flow_at` / `gather_boundary_force_inputs` duplication). For
the older 100,000-year workload, start with [ice](#two-100000-year-steps).

## Wall time

These measurements use `perf_counter` with profiling off and
`MANTLE_BLOOM_THREADS=auto`. Each row after warm-up covers the same five world
states, from 20,000 through 60,000 years.

| Operation | Calls | Total (s) | Mean (s) | Median (s) | Range (s) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Generate a fresh world | 1 | 24.29 | 24.29 | — | — |
| First step, excluded from the mean below | 1 | 8.48 | 8.48 | — | — |
| Advance one step | 5 | 35.02 | 7.00 | 7.02 | 6.80–7.19 |
| First PNG after a step | 5 | 4.99 | 1.00 | 0.90 | 0.83–1.38 |
| Repeat that PNG without stepping | 5 | 3.82 | 0.76 | 0.76 | 0.73–0.79 |

The five steps took 7.17, 7.19, 7.02, 6.84 and 6.80 s in order. The first PNG
took 1.38 s (cold Rust projection/thread-pool warmup) and the next four took
0.83–1.04 s each. Use the first-render row for a changing world; repeating the
same map reuses cached river/hydrology data and drops `build_render_snapshot`
from ~85 ms to ~25 ms. Because `app.desktop` was active during measurement,
absolute wall times include background contention; re-measure idle before
quoting narrow deltas.

## Where a step goes

The [phase tracer](../bin/debug/profile_phases.py) timed the same five steps in
a separate run (**7.29 s/step** traced, `MANTLE_BLOOM_THREADS=auto`). Nearly
half of every step now sits in erosion, hydrology, glacier marching and climate
(**49.6%**), while coupled plate solve and boundary-force gathering dropped
sharply after #1522 and #1530:

- **Coupled plate solve** (`solve_plates_quasistatic`): **0.57 s/step (7.9%)**
  (down from 0.86 s/step, 12.0% on `7c7a7953`).
- **Gathering boundary forces** (`gather_boundary_force_inputs`): **0.07 s** in
  finding rifts + **0.06 s** in coupled plate solve (and below 0.5% in
  collision detection), down from 0.35 s/step on `7c7a7953`.
- **Resolving lakes** (`solve_lakes_prognostic`): **0.34 s/step (4.7%)**.
- **Ocean circulation** (`solve_ocean_climate`): **0.13 s/step (1.8%)**.

| Work | Phase / function | Calls/step | Incl s/step | Own s/step | Share of traced step |
| --- | --- | ---: | ---: | ---: | ---: |
| Erosion & sediment | `Eroding and depositing sediment` | 1 | 3.62 | 0.27 | 49.6% |
| Rivers & lakes (child) | `Resolving rivers and lakes` | 1 | 2.17 | 0.66 | 29.8% |
| Climate (child) | `Resolving climate` | 1 | 0.86 | 0.73 | 11.7% |
| Ice march (child) | `Solving march ice` (`step_ice`) | 40 | 0.68 | 0.04 | 9.3% |
| Lakes (child) | `Resolving lakes` (`solve_lakes_prognostic`) | 6 | 0.34 | 0.34 | 4.7% |
| Sea level (child) | `Re-solving march sea level` | 39 | 0.21 | 0.12 | 2.9% |
| Glacier-march graph (child) | `Building the glacier-march graph` | 1 | 0.13 | 0.13 | 1.8% |
| Ocean currents (child) | `Computing ocean currents` (`solve_ocean_climate`) | 1 | 0.13 | 0.13 | 1.8% |
| Routing (child) | `Routing flow downstream` (0.12 + 0.07) + `Routing mass wasting` (0.10) | 12 | 0.29 | 0.29 | 4.0% |
| Merging & splitting | `Merging and splitting plates` (`Finding rifts`) | 1 | 0.74 | 0.04 | 10.2% |
| Faults | `Updating faults` | 1 | 0.74 | 0.11 | 10.1% |
| Plate motion | `Coupled plate solve` (`solve_plates_quasistatic`) | 1 | 0.58 | 0.00 | 7.9% |
| Reshaping plates | `Reshaping plates` | 1 | 0.41 | 0.27 | 5.6% |
| Seafloor gaps | `Filling seafloor gaps` | 1 | 0.35 | 0.02 | 4.8% |
| Collisions | `Detecting collisions` | 1 | 0.32 | 0.25 | 4.4% |
| Stats & unloading | `Recording stats` (0.11) + `Triggering ice-unloading earthquakes` (0.07) | 1 | 0.18 | 0.18 | 2.6% |
| Untraced | `(untraced: not under any hook)` | — | 0.21 | — | 2.9% |

## Time spent in functions

A separate `cProfile` run repeated the same operations. **Self** (`tottime`)
counts time in a function across all calls, excluding separately recorded
callees. **Inclusive** (`cumtime`) includes those callees. Use inclusive time
to find an expensive phase, then rank by self time within it. Adding a parent's
inclusive time to its children counts the same work twice.

Self percentages divide by the profiled time for that operation. Self ms/call
divides by the actual call count. A Rust entry point includes the work behind
the Python boundary. Its self time cannot identify individual Rust routines.

### Five 10,000-year steps

The profiler recorded **41.61 s** across the five steps
(`MANTLE_BLOOM_THREADS=auto`, mean **8.33 s/step** vs 7.00 s/step unprofiled,
~19% profiler + contention overhead). Frequent Python calls pay more of this
overhead than long native calls. Use these numbers to locate work and idle wall
timings to evaluate a change.

| Function | Calls | Self (s) | Self share | Self ms/step | Self ms/call | Inclusive (s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [`mantle_bloom_rust.step_ice`](../backend/rust/src/ice_step.rs) | 200 | 2.997 | 7.2% | 599 | 14.98 | 2.997 |
| [`KdIndex.query`](../backend/app/spatial_index.py) | 16,438 | 2.416 | 5.8% | 483 | 0.1470 | 2.416 |
| [`locate_cells`](../backend/app/sparse_quad_patch.py) | 6,147 | 1.065 | 2.6% | 213 | 0.1732 | 1.390 |
| [`spatial_index.__init__`](../backend/app/spatial_index.py) | 1,182 | 0.996 | 2.4% | 199 | 0.8424 | 1.010 |
| `LakeSettler.settle` (Rust) | 668 | 0.751 | 1.8% | 150 | 1.1247 | 0.892 |
| `np._clip` | 244,490 | 0.642 | 1.5% | 128 | 0.0026 | 0.680 |
| `np.ndarray.tolist` | 628 | 0.611 | 1.5% | 122 | 0.9727 | 0.611 |
| [`geometry.angular_distance`](../backend/app/geometry.py) | 45,128 | 0.588 | 1.4% | 118 | 0.0130 | 1.314 |
| `mantle_bloom_rust.connected_ocean_mask` | 200 | 0.565 | 1.4% | 113 | 2.826 | 0.565 |
| `mantle_bloom_rust.solve_sea_level_connected` | 200 | 0.547 | 1.3% | 109 | 2.734 | 0.547 |
| `mantle_bloom_rust.routing_order_rs` | 85 | 0.478 | 1.1% | 96 | 5.625 | 0.478 |
| `np.cross` | 12,015 | 0.457 | 1.1% | 91 | 0.0380 | 0.838 |
| [`OceanSolver.step`](../backend/app/hydroclimate/ocean.py) | 5 | 0.425 | 1.0% | 85 | 85.06 | 0.425 |
| [`mantle.flow_at`](../backend/app/mantle.py) | 230 | 0.425 | 1.0% | 85 | 1.846 | 0.661 |
| `mantle_bloom_rust.gap_contains_rs` | 138 | 0.398 | 1.0% | 80 | 2.882 | 0.398 |
| [`mantle.interpolate_slab_flow`](../backend/app/mantle.py) | 230 | 0.375 | 0.9% | 75 | 1.631 | 0.582 |
| [`geometry.latlon_to_xyz`](../backend/app/geometry.py) | 76,581 | 0.363 | 0.9% | 73 | 0.0047 | 0.742 |
| [`faults._apply_plate_fault_relief`](../backend/app/faults.py) | 115 | 0.222 | 0.5% | 44 | 1.933 | 1.639 |
| [`faults._generate_earthquakes`](../backend/app/faults.py) | 5 | 0.215 | 0.5% | 43 | 43.02 | 1.054 |
| [`torque.gather_boundary_force_inputs`](../backend/app/torque.py) | 460 | 0.198 | 0.5% | 40 | 0.4309 | 1.113 |

**Lake updates.** [`solve_lakes_prognostic`](../backend/app/hydroclimate/lakes.py)
took **1.885 s inclusive across 30 calls** (377 ms/step profiled, 0.34 s/step
traced), with `LakeSettler.settle` at 0.892 s inclusive across 668 calls.

**Faults.** [`update_faults`](../backend/app/faults.py) took **5.616 s
inclusive** across 5 steps (1.12 s/step profiled, 0.74 s/step traced):
`_apply_plate_fault_relief` (1.639 s), `generate_boundary_faults` (1.629 s),
`_generate_earthquakes` (1.054 s), `_maybe_spawn_faults` / `_plate_stress`
(0.749 s), and `_apply_plate_fault_shear` (0.538 s).

**Threaded work.** The [two seasonal workers](../backend/app/hydroclimate/climate_moisture.py)
overlap. Direct timers around [`solve_lfpm_rs`](../backend/app/hydroclimate/lfpm.py)
measured 10 calls taking **3.225 s** summed across workers. Merging overlapping
intervals gives **1.745 s elapsed** (**349 ms/step**). This time is already
inside the climate phase. On Python 3.14 the profiler sometimes attributes more
self than inclusive time to concurrent calls (`numpy.ufunc.reduce`,
`solve_lfpm_rs`, `project_column_winds_rs`); those rows are omitted from the
table above.

### Stepping optimization opportunities

1. **Eliminate Python `.tolist()` residual sums in [`route_downstream`](../backend/app/hydroclimate/hydrology_routing.py) and [`_route_mass_wasting`](../backend/app/hydroclimate/erosion.py) (~122 ms/step self in `.tolist()` alone).**
   `hydrology_routing.py:485–486` computes `residual` via `sum(arr.tolist())`
   across five 125k-element arrays on every call (65 calls/step, **73 ms/step**
   in `.tolist()` plus Python `sum()` over ~40M boxed floats across 5 steps).
   `_route_mass_wasting` adds **20 ms/step** and `breaching.py` adds
   **~15 ms/step** in `.tolist()`. Returning the exact sums directly from Rust
   (`_routing_rust.route_downstream`) removes this allocation and loop overhead
   bit-for-bit.
2. **Cut per-fault Python overhead and redundant KD-tree builds in [`faults.py`](../backend/app/faults.py) (~0.74 s/step traced / 1.12 s/step profiled).**
   - **`_plate_stress` (`SpatialIndex.__init__`, ~73 ms/step):** builds 23 fresh
     combined-neighbour KD-trees per step (38% of all `SpatialIndex.__init__`
     time), even though `generate_boundary_faults` builds one `global_tree` over
     the same node cloud in the same `update_faults` call. Reusing `global_tree`
     (with a reach bound, matching `generate_boundary_faults`) eliminates those
     23 rebuilds.
   - **`generate_boundary_faults` (326 ms/step incl) and `_generate_earthquakes`
     (211 ms/step incl):** emit ~3,830 ephemeral boundary `Fault` objects per
     step (`_make_boundary_fault` round-trips `to_local -> xyz_to_latlon ->
     local_xyz -> to_world`, while `fault_world_points` ignores the cached
     `world_polyline` 7,658 times/step), and `_generate_earthquakes` computes
     `length_km()` + `fault_world_points()` for every one before discarding all
     but `BOUNDARY_FAULT_MAX_QUAKES_PER_STEP = 40`. Pre-storing length, reading
     `world_polyline` when valid, and pre-filtering boundary faults before
     constructing `Earthquake` objects removes most of this work.
   - **`_apply_plate_fault_relief` (328 ms/step incl):** loops over individual
     non-reverse faults in Python, issuing ~3,890 `query_ball_point_csr`,
     ~8,010 `np.unique`, and ~2,600 `_faults_rust.relief_transfer` calls per
     step. Batching all active non-reverse faults per plate into one Rust call
     eliminates the per-fault Python/FFI loop.
3. **Reduce glacier-march sea-level re-solves and graph build ([`hydrology.py`](../backend/app/hydroclimate/hydrology.py), [`eustasy.rs`](../backend/rust/src/eustasy.rs), [`ice_sheet.py`](../backend/app/hydroclimate/ice_sheet.py), ~340 ms/step).**
   - `_march_sea_level` runs 39–40 times/step, calling `solve_sea_level_connected`
     (109 ms/step) and immediately `connected_ocean_mask` (113 ms/step).
     Because basal abrasion lowers `working_elevation` slightly under glaciers
     each substep, `connected_ocean_mask_memo` misses its full-array elevation
     check and recomputes full-grid components even when no shoreline node
     changed. Skipping the full mask rebuild when no node near sea level moved
     (or reusing the connectivity result from `solve_sea_level_connected`) cuts
     most of the **222 ms/step** sea-level loop.
   - Moving `ice_sheet.symmetric_graph` + `median_edge_m` (**115 ms/step**) into
     Rust `_glacier_rust.build_march_graph` avoids building the symmetric graph
     in Python once per step.
4. **Move [`_leaf_key_at`](../backend/app/sparse_quad_patch.py) / `contains_batch` to Rust (~402 ms/step incl).**
   96% of `locate_cells` calls (2,407 of 2,513 in 2 steps) come from
   `_leaf_key_at`, which unpacks all keys to recompute `max_level` on every
   call and runs `locate_cells` over all query points at every level. Caching
   `_max_level` and moving `_leaf_key_at` + binary lookup into Rust speeds up
   `compute_node_overlap` (172 ms/step across `update_overlap_tracking` and
   `stats._overlap_once_totals`), `gaps`, and `deform` together.
5. **Reduce duplicate boundary-force and mantle-flow work across tectonic phases ([`torque.py`](../backend/app/torque.py), [`rift_damage.py`](../backend/app/rift_damage.py), [`mantle.py`](../backend/app/mantle.py)).**
   - `mantle.world_flow_at` runs 46 times/step (**234 ms/step** incl: 122 ms/step
     in `basal_drag_coefficients` during plate solve and 112 ms/step in
     `basal_drag_force_vectors_n` during `rift_damage.force_inputs`). Moving
     `mantle.flow_at` and `interpolate_slab_flow` to Rust or batching across
     all plates cuts most of that 160 ms/step self time.
   - `gather_boundary_force_inputs` still runs 92 times/step (**204 ms/step**
     incl across coupled plate solve, `observe_contacts`, `boundary_context`,
     and `rift_damage.force_inputs`), alongside 92 calls/step to
     `contested_boundary_mask` (320 ms/step incl) and `classify_boundary_nodes`
     (265 ms/step incl). Reusing post-rotation inputs between
     `observe_contacts` and `boundary_context` (before a plate deforms) avoids
     redundant passes.
6. **Speed up native ice stepping ([`step_ice`](../backend/rust/src/ice_step.rs), 599 ms/step) and seasonal moisture ([`solve_lfpm_rs`](../backend/rust/src/lfpm.rs), 349 ms/step elapsed).**
   These are now the two largest single native compute blocks in a 10,000-year
   step; optimizing them requires profiling inside Rust (e.g. `samply` / macOS
   `sample`).

### Two 100,000-year steps

The previous report used 100,000-year steps (`6b607435`). To revisit that case,
the `--long-steps` run uses the same seed and densities with backend defaults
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

These are selected costs from one generation (**24.90 s** profiled, down from
32.20 s on `7c7a7953`), five first renders (**5.25 s**) and five repeats
(**4.11 s**) on `701e1ba6` with `MANTLE_BLOOM_THREADS=auto`. Each share uses
its own operation's total.

| Operation | Function | Calls | Self (s) | Self share | Self ms/call | Inclusive (s) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Generate | `nearest_seed_labels_rs` | 150 | 2.092 | 8.4% | 13.95 | 2.092 |
| Generate | SciPy `csr_sort_indices` | 131 | 1.759 | 7.1% | 13.43 | 1.759 |
| Generate | `healpix_ang2pix_rs` | 95 | 1.756 | 7.1% | 18.48 | 1.756 |
| Generate | `OceanSolver.step` | 1 | 1.671 | 6.7% | 1,670.7 | 1.671 |
| Generate | SciPy `coo_tocsr` | 170 | 1.120 | 4.5% | 6.59 | 1.120 |
| Generate | `KdIndex.query` | 1,842 | 0.262 | 1.1% | 0.14 | 0.262 |
| First PNG | `render_biome_or_combined` | 5 | 4.785 | 91.2% | 957.0 | 4.785 |
| First PNG | SciPy `csr_sort_indices` | 5 | 0.068 | 1.3% | 13.53 | 0.068 |
| First PNG | `spatial_index.__init__` | 5 | 0.064 | 1.2% | 12.76 | 0.065 |
| First PNG | `KdIndex.query` | 5 | 0.060 | 1.1% | 12.03 | 0.060 |
| Repeat PNG | `render_biome_or_combined` | 5 | 3.849 | 93.7% | 769.8 | 3.849 |
| Repeat PNG | `KdIndex.query` | 5 | 0.102 | 2.5% | 20.29 | 0.102 |

The [Rust renderer](../backend/app/_render_rust.py) handled all ten PNGs.
First renders spent **0.461 s** total (92 ms/call) in `build_render_snapshot`,
and repeat renders spent **0.257 s** total (51 ms/call). For a map-only
speedup, measure inside [`render_biome_or_combined`](../backend/rust/src/render/mod.rs)
first.

## MP4 recording

Each run drove [`stream_animation_mp4`](../backend/app/animation_render.py) on a
fresh world at **10,000 years per step**. The first frame shows the starting
world. The timer includes rendering and H.264 encoding through the finished
MP4. It excludes generation, [route and session work](../backend/app/main.py),
intermediate previews and browser rendering.

### Latest run (`701e1ba6`, Apple A18 Pro, 8 GB RAM, Python 3.14.6, `MANTLE_BLOOM_THREADS=auto`)

Measured 2027-01-01 with `MANTLE_BLOOM_THREADS=auto` (the default in
`bin/restart.sh`, [`desktop.py`](../backend/app/desktop.py), and
[`hosted.py`](../backend/app/hosted.py), which enables `render_pool_threads=2`
and overlaps background frame rendering behind stepping when `num_frames > 2`).
[`Mp4FrameEncoder`](../backend/app/mp4_encoder.py) uses `preset="veryfast"`
(#1531) and pins `thread_count = 1` (#1409) for cross-mode pixel determinism.
(`app.desktop` was active in the background at ~105–127% CPU during these runs,
so step times are higher than on an idle machine while non-step costs and step
shares remain representative.)

| Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Non-step (s) | Step share | MP4 bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 | 3 | 1.51 | 23.19 | 25.82 | 2.63 | 89.8% | 259,370 |
| 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 1.40 | 73.77 | 76.11 | 2.34 | 96.9% | 180,089 |

Compared to `7c7a7953` (`auto`), non-step time on the 10-step-per-frame run
dropped from 2.47 s to **2.34 s** even under background load, and MP4 size rose
by ~1.3–1.5% from `preset="veryfast"` (#1531).

### Pipeline overlap on a 4-frame 10,000-year-step video

An instrumented 4-frame (`steps_per_frame=1`) run on a warmed world
(`MANTLE_BLOOM_THREADS=auto`) broke down the **24.76 s** total wall time:

| Pipeline component | Calls | Summed (s) | Per-call (ms) | On critical path? |
| --- | ---: | ---: | ---: | --- |
| `step_world` (10,000 yr) | 3 | 22.710 | 7,389–7,920 | Yes (**91.7%** of total) |
| `build_render_snapshot` | 4 | 0.333 | 74–89 | Yes (synchronous on main thread) |
| `_render_rust_frame_pair` (Rust raster + PNG + RGB) | 4 | 3.426 | 772–982 | Frames 1 & 4 only (**1.57 s**); frames 2 & 3 (**1.85 s**) overlapped 100% behind steps 2 & 3 |
| `_encode_rgb_to_mp4` (`add_rgb`) | 4 | 0.034 | 6.6–11.8 | Yes (negligible) |
| `Mp4FrameEncoder.flush` + overhead | 1 | ~0.11 | ~110 | Yes (fixed per video) |

Because one 10,000-year step (~7 s) takes ~8–10× longer than one frame render
(~0.7–0.9 s), `frame_pool` hides **100% of intermediate frame rendering**
behind stepping. On a longer recording (e.g., 60–480 frames at 10 steps/frame),
simulation stepping exceeds **98–99%** of total wall time, leaving
`build_render_snapshot` (~85 ms/frame) as the only recurring non-step cost on
the critical path.

### Per-frame breakdown (`701e1ba6`, `MANTLE_BLOOM_THREADS=auto`, after 1 warmup step)

| Stage | Time (ms) | Notes |
| --- | ---: | --- |
| [`build_render_snapshot`](../backend/app/_render_rust.py) (cold) | 84.5 | Dominated by `_rivers_to_draw` / `group_rivers` / `_undirected_neighbours` (~45 ms) and `sample_is_ocean` (`SpatialIndex` build + query, ~25 ms) |
| [`build_render_snapshot`](../backend/app/_render_rust.py) (warm) | 24.9 | Repeated snapshot on the same world state |
| `render_snapshot` (`png=True, rgb=True`) | 710.1 warm (1,444.2 cold) | 665.8–754.4 ms warm after cold first-call projection/pool init |
| `render_snapshot` (`png=False, rgb=True`) | 653.3 mean | 646.8–657.7 ms; raster + RGB copy (~15–20 ms less than PNG+RGB) |
| `render_snapshot` (`png=True, rgb=False`) | 670.6 mean | 634.8–724.3 ms; raster + PNG encode |
| `render_snapshot` (`png=False, rgb=False`) | 660.0 mean | Pure Rust [`render_biome_or_combined`](../backend/rust/src/render/mod.rs) (~95% of warm `render_snapshot`) |
| [`Mp4FrameEncoder`](../backend/app/mp4_encoder.py) (4 frames, `tc=1`, `preset=veryfast`) | 105.9 | `add=[22.9, 6.4, 6.0, 5.1]`, `flush=65.5 ms`, 163,033 B |

`rgb24` returned from Rust is already `C_CONTIGUOUS` (`(1222, 2200, 3)`,
`uint8`), so `np.ascontiguousarray(rgb24)` in `_encode_rgb_to_mp4` is a
no-op check.

### Rendering & video optimization opportunities

1. **Prioritize `step_world` for video speed.** At 10,000-year steps, stepping
   is 90–99%+ of MP4 wall time because `frame_pool` already overlaps
   intermediate renders. Any per-frame rendering speedup mainly improves
   interactive stepping/panning and the fixed first/last-frame latency (~1.6 s).
2. **Reuse the Rust `KdIndex` across frames in [`render_biome_or_combined`](../backend/rust/src/render/mod.rs).**
   `mod.rs:863` still calls `KdTree::build(&pts_v)` on every render — even on
   repeat renders of the same world state (panning, rotating, or switching
   views) — and copies every NumPy slice into fresh `Vec`s before packing
   `Vec<Vec<SampledCell>>` into five separate vectors plus `flat_cells`.
   Passing the already-built `SpatialIndex` handle from Python and flattening
   directly cuts allocation and tree-build cost inside the ~660 ms warm raster
   path.
3. **Avoid rebuilding river CSR graphs in [`build_render_snapshot`](../backend/app/_render_rust.py) (~45 ms/frame on the critical path).**
   `_rivers_to_draw` → `group_rivers` → `_undirected_neighbours` builds a
   fresh SciPy CSR matrix (`coo_tocsr` + `csr_sort_indices`) and runs
   `sample_is_ocean` (`SpatialIndex` build + query) on every post-step
   snapshot. Caching river grouping per hydrology revision and reusing the
   existing hydrology neighbour graph avoids both per-frame overhead on repeat
   views and critical-path snapshot time during video recording.
4. **Offline/script thread mode (`MANTLE_BLOOM_THREADS=1`).** App launchers
   (`bin/restart.sh`, `desktop.py`, `hosted.py`) default to `auto` (#1409),
   while direct scripts and `profile_functions.py` default to `1` (disabling
   `frame_pool` pipelining and multi-thread Rust rendering). Pass
   `MANTLE_BLOOM_THREADS=auto` when benchmarking user-facing video speed.

### Previous runs

**`7c7a7953` (Apple A18 Pro, 8 GB RAM, Python 3.14.6, idle machine, before #1519–#1531):**

| Thread mode | Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Non-step (s) | Step share | MP4 bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Default (`1`) | 1 | 4 | 3 | 2.97 | 36.19 | 45.50 | 9.31 | 79.5% | 256,051 |
| `auto` | 1 | 4 | 3 | 1.23 | 16.52 | 18.86 | 2.34 | 87.6% | 256,051 |
| Default (`1`) | 10 | 2 | 10 | 2.61 | 87.51 | 91.89 | 4.38 | 95.2% | 177,420 |
| `auto` | 10 | 2 | 10 | 1.25 | 55.50 | 57.98 | 2.47 | 95.7% | 177,420 |

**`6b607435` (Apple M4, 16 GB RAM, Python 3.15.3):**

| Steps per new frame | Frames | Steps | First frame (s) | All steps (s) | Whole MP4 (s) | Step share |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 4 | 3 | 1.00 | 26.16 | 27.86 | 93.9% |
| 10 ([UI default](../frontend/src/AnimationModal.tsx)) | 2 | 10 | 0.92 | 78.39 | 79.95 | 98.0% |

The runs cover different spans of simulated time, background load, and
hardware/thread defaults. Compare the share spent stepping within each run.
Neither short run measures a full-length movie.

## Reproduce the profile

Measured 2027-01-01 on `701e1ba6` with a 6-core Apple A18 Pro, 8 GB RAM, macOS,
Python 3.14.6, `MANTLE_BLOOM_THREADS=auto`, [pinned dependencies](../backend/constraints.txt)
and the release Rust extension (except `--long-steps`, which retains the
2026-12-28 `6b607435` Apple M4 numbers). Each run started in a fresh process
with no other heavy CLI runs listed by the
[compute check](../.agents/skills/compute-budget/SKILL.md), though
`python -m app.desktop` was active in the background (~105–127% CPU,
0.86–1.45 GB RSS, system load 4.0–5.8); re-run on an idle machine before using
absolute wall times as an A/B baseline.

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
each invocation. For timing comparisons, wait for an idle machine (including
stopping or pausing any active `app.desktop` run).

```sh
export PYTHONHASHSEED=0 PYTHONPATH=backend MANTLE_BLOOM_THREADS=auto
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
