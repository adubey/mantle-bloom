# Profiling

A running record of where wall-clock time actually goes, measured against a real code
path rather than guessed at. Each section says what was measured, on what commit, with
what inputs, so a later run can be compared like-for-like.

Passes dated before 2026-10-02 (#250) profiled the elevation-line plate surface
(`PlateWithLines`, `LithospherePlate`, `ElevationLine`), retired in #251; the hot spots they
name in that code no longer exist, but their measurements of the shared phases still stand.

The atmospheric CFD and one-dimensional humidity entries describe historical
builds. Current steps use seasonal HEALPix wind and moisture. See the
[Phase 4 timing report](../analysis/issue1109/README.md) for the paired CFD retirement measurements.

## File > Make Animation (`POST /worlds/{world_id}/animate`), 60 frames

**Measured:** re-run 2026-09-01, commit `f68fa46` (`perf/vectorize-all-points-elevation`
-- `main`, which carries fixes 1-4 below, plus fix 5). 6-core Apple Silicon (2 performance + 4 efficiency
cores), Python 3.14.6, backend `.venv`. Drove the animate path directly (no vite/uvicorn
dev servers up this time), so less background contention than the earlier same-day re-run
at `75e8c95`. Supersedes both that run and the original at `c8f9990`, 2026-08-31; the
`c8f9990` numbers are kept in the tables for the before/after.

**Inputs** -- the frontend's own defaults (`frontend/src/App.tsx`, `frontend/src/FileModal.tsx`):
`eckert4` projection, `combined` view, 2200x1222 render (1100x611 display x RENDER_SCALE 2),
100 kyr/frame (1 step/frame x default 100 kyr/step), `node_density` = `climate_density` = 4.0,
`fluid_density` = 2.0, `wind_model` = `"diagnostic"` (the frontend default -- matters, see
the step breakdown), identity view rotation. `seed = 0`: 19 plates, ~131 K nodes; the
Biome/Combined render grid at `climate_density` 4.0 is **801 x 1601 = 1.28 M points**.

**Method:** drove `render_image.stream_animation_mp4` directly (same call `/worlds/{world_id}/animate`
makes) for two back-to-back 60-frame runs to get end-to-end timings, then a warmed
12-frame run under `cProfile` for the breakdown. The `combined` view path is
`_render_combined_view` -> `_biome_fields` + `_project_climate_grid` + `_fill_rects`.

### Headline (2026-09-01, `f68fa46`)

| | | vs `c8f9990` |
| --- | --- | --- |
| 60 frames, wall | **278 s and 302 s** on two back-to-back runs (**~4.6 and ~5.0 s/frame**) | 607 s (10.1 s/frame) -- **~2.0-2.2x faster** |
| First frame (render only, no step) | 1.8-2.0 s | 6.5 s |
| Steady state (step + render) | 4.4-7.5 s, mostly ~4.6-4.8 | 9.0-12.9 s |
| Split | **~40% rendering, ~60% simulation step** | was ~62% / ~38% -- rendering took the biggest cut |
| Output | 1.5-1.6 MB H.264/MP4 | 1.9 MB |

The old monotonic upward drift (9 s -> 13 s as the river/lake networks densified) is gone
-- run A was dead flat at 4.4-5.0 s/frame across all 60 frames; run B bounced 4.5-7.5 s
with a couple of mid-run contention spikes, not with simulated age. On an idle box expect
the low end.

### Rendering -- ~1.8-2.0 s/frame

Render-only cost is measured directly by frame 0 (no step): 1.80 s (run A), 2.04 s (run B).
Per-hotspot figures below are from the 12-frame `cProfile` run (profiler inflates absolute
time; ratios hold): `render_png` cumulative 1.97 s/frame there.

| Hotspot | Cost/frame | What it is |
| --- | --- | --- |
| `render_image._biome_fields` | **~1.3 s -> ~0.5 s** (fix 6) | a fresh `cKDTree(all_points)` + a `query` of all 1.28 M grid points, then `hydrology.sample_is_ocean` (a *second* fresh-tree full-grid query); 3x `_bilinear_resample` ~0.06 s; `climate.compute_climate_cached` is a cache hit. Fix 6 put `workers=query_workers(...)` on both full-grid queries -- microbench at the profiled grid size: `_biome_fields` end-to-end ~1.30 s -> ~0.53 s |
| `hydrology.sample_is_ocean` | **~0.38 s -> parallel** (fix 6) | was the single biggest line item -- a single-threaded fresh-tree full-grid `query`. Called once per render (full grid) and once per step; the render call now runs `workers=`-parallel (the per-step call's `query_xyz` is the coarse climate grid, also now parallel above its cutoff) |
| `biomes.smooth_biome_field` | ~0.2 s | Koppen classification + the `_neighbour_vote` boundary-cleanup pass |
| `_encode_image` + `GaussianBlur` | ~0.1 s | PNG encode ~0.07 s, blur ~0.03 s, both vectorized |
| `_project_climate_grid`, `_fill_rects`, `projections._eckert4_theta` | **~0** | fixes 1-3 below. Geometry served from the ring cache (0.000 s), `_fill_rects` njit'd (~0.014 s/call), the Eckert solve runs on ~801 unique latitudes (~0.0001 s). All three fell off the profile entirely. |

### Simulation step -- ~2.8-3.0 s/step

Steady-state frames run ~4.6-4.8 s (run A), so ~2.8-3.0 s of that is the step once the
~1.8 s render is subtracted. Per-hotspot figures from the same 12-frame `cProfile` run
(`step_world` cumulative 3.26 s/step there).

| Hotspot | Cost/step | Note |
| --- | --- | --- |
| `erosion.apply_erosion` | **~1.7 s -> ~1.5 s (fix 7) -> ~1.2 s (fix 8)** | `climate.compute_climate` fresh (~0.59 s), `hydrology.compute_hydrology` (~0.48 s), `_spread_coastal_leveling` (**~0.27 s -> ~0.02 s**, fix 8 -- was a k=48 k-d tree query over ~110 K "sources" that are really every ocean node; now pre-filtered to the few thousand within `INFILL_RANGE_RAD` of a sink), `hydrology._compute_basin_spill` (**~0.16 s -> ~0.02 s**, fix 7 -- was a pure-Python priority-flood, ~0.75 M `heapq.heappop` across the profiled run; now an njit heap kernel), `_coastal_openness` (**~0.15 s -> ~0.10 s**, fix 8 -- counts the smaller non-open neighbour set and subtracts), `lakes.build_lake_hierarchy` (~0.09 s) |
| plate movement (`shift` + `deform`) | ~1.4 s | `torque.gather_boundary_force_inputs` cumulative ~0.5 s but own time only ~0.05 s -- fix 4 landed, so its ~44 calls/step each hit a *cached* per-plate tree; what's left is `plates._plates_within` / `get_neighbours` (~0.2 s) and the `tree.query` itself. `lithosphere_plate._grow_or_shrink_line_for_deform` ~0.23 s. |
| `PlateWithLines.all_points_and_elevation` | **~0.05 s** | was ~0.26 s/step of per-node `geometry.latlon_to_xyz` (~234 K calls). Fix 5 landed: `PlateWithLines._get_world_points` builds the whole plate's world-space cloud in one `local_xyz` + one frame rotation and caches it; `latlon_to_xyz` is down to ~14 K calls / ~0.13 s across the 11 steps, and almost every `all_points_and_elevation` call in a step is a warm-cache read. |
| `world._advance_fluid_dynamics` | **0 (no-op)** | `World.wind_model` defaults to `"diagnostic"` (`frontend` `DEFAULT_WIND_MODEL`), and `_advance_fluid_dynamics` early-returns unless it is `"cfd"`. The old "runs in background threads" note only held when CFD wind was active. Diagnostic wind is rebuilt inside each `compute_climate`. |

The 12-frame `cProfile` still shows ~16 K short-lived thread joins (~27 s cumulative but
overlapped, off the critical path) -- these are scipy `cKDTree.query(workers=-1)` pools
from the many k-d tree queries across `erosion` / `climate` / `torque`, not fluid dynamics,
which no longer threads at all.

### Cheap -- measured, not worth touching

- PNG-encode then `Image.open`-decode round-trip inside `stream_animation_mp4`: **~0.04 s/frame**.
- libx264 encode + muxing: negligible at this frame count and 5/2 fps.

### Fixes

Landed since the original profile (each measured on the box it was written on):

1. ~~**Cache `_project_climate_grid` across frames + `lru_cache` `_biome_grid`.**~~ **Done**
   (`_PROJECT_GRID_CACHE` ring keyed on grid size + projection + rotation bytes + dimensions +
   padding; `_biome_grid` is `lru_cache`d). `_render_combined_view` 5.25 s (cold) -> 2.85 s
   (warm) per frame, ~2.4 s/frame saved.
2. ~~**Numba-jit `_fill_rects`.**~~ **Done** (`_fill_rects_kernel`, `@njit(cache=True)`,
   serial -- overlapping cells would race under `prange`). ~0.78 s -> ~0.014 s per call at
   the profiled grid size, run twice per render -- ~1.5 s/frame saved.
3. ~~**`_eckert4_theta`: fewer Newton iters + solve on unique latitudes.**~~ **Done**
   (`np.unique` on the flattened latitudes so ~801 distinct values are solved and scattered
   back; loop caps at 12 iters, breaks below 1e-14 correction -- ~5 in practice; bit-exact vs
   a 60-iter reference). Full-grid `eckert4` ~380 ms -> ~22 ms, ~8 passes/render -- roughly
   2.7 s/frame saved.
4. ~~**Build the neighbour `cKDTree` once per step in `torque`.**~~ **Done**
   (`Plate.get_node_kdtree`, a per-plate tree cached/invalidated in lockstep with the
   bounding-polygon caches; `gather_boundary_force_inputs` queries each neighbour's cached
   tree and keeps the elementwise-nearest via an argmin. Bit-exact vs the old combined-tree
   path.) `gather_boundary_force_inputs` cumulative 6.29 s -> 3.78 s over 6 steps; its own
   `tottime` is now near zero.
5. ~~**Vectorize `all_points_and_elevation` / `elevation_lines.world_xyz`.**~~ **Done**
   (`PlateWithLines._get_world_points` concatenates every non-empty line's `(phi, theta)` and
   runs one `local_xyz` + one frame rotation over the whole plate, cached in
   `_world_points_cache` and invalidated in lockstep with the bounding-polygon / node-kdtree
   caches -- on `rotate` or a node-set change, never an elevation-only edit.
   `all_points_and_elevation` returns that cached array paired with a fresh
   `collect("elevation")`. Matches the old per-line path to ~1 ULP.) ~0.26 s/step -> ~0.05
   s/step; microbench (9-plate world, `node_density` 4, 300 full-cloud sweeps) 2.94 s old ->
   1.24 s vectorized-cold -> 0.10 s warm cache.

6. ~~**`workers=` on the full-grid render k-d tree queries.**~~ **Done.** `_biome_fields`'
   `cKDTree(all_points).query(flat_xyz)` and `hydrology.sample_is_ocean`'s
   `cKDTree(hydro.points).query(...)` each built a fresh tree and ran a **single-threaded**
   query over all 1.28 M grid points every frame -- together ~1.0 s of the ~1.9 s render.
   Both now pass `workers=query_workers(len(flat_xyz))` (`-1` at this size), matching how
   `torque` / `climate` / the hydrology neighbour-index build already parallelize. Same
   one-liner applied to the sibling full-grid resamples on the same render path:
   `render_image._resource_fields`, `_render_geomorph_view`, `_render_elev_reason_view`, and
   `coastline._lake_mask_on_grid`. Microbench (seed 0, `node_density`/`climate_density` 4,
   801x1601 grid, 6-core Apple Silicon): `_biome_fields` end-to-end **1.30 s -> 0.53 s**
   (~0.77 s/frame), nearest-node output bit-identical (deterministic query). Speeds every
   `combined`/`biome`/`geomorph`/`resources` re-render, not just animation.

   ~~The tree itself is still rebuilt per render (it only changes on a step) -- caching it is
   a further, separate win left for later.~~ **Done** (`World.node_kdtree_cache`, populated by
   `render_image._node_cloud_and_tree` and reset at the top of `step_world` -- the node cloud
   is fixed between steps and no render runs mid-step; dropped on load like the other derived
   caches). Turned out smaller than the "~0.5-0.8 s" this note implied: at `node_density` 4
   (~131 K nodes) the `cKDTree` *build* is only ~20 ms -- the ~165 ms grid `query` is the real
   cost and fix 6 already parallelized that. Still worth it because a single
   `combined`/`elevation` render runs several separate resamples off one tree and an animation
   re-renders every frame without moving a node: measured ~35 ms/render on a 5-render
   view-switching sequence (4.61 s -> 4.44 s), render output bit-identical.

   Not cached: `hydrology.sample_is_ocean`'s `cKDTree(hydro.points)` (built once per
   `_biome_fields` / `_resource_fields` call). It keys off `world.hydrology_cache`, which is
   already per-step, so a `_ocean_tree` lazy attribute on `HydrologyFields` would be the same
   pattern for another ~20 ms/frame -- left as a small follow-up.

7. ~~**`hydrology._compute_basin_spill`'s `heapq.heappop` priority-flood** -- pure Python,
   ~0.21 s/step and grows with basin count. Candidate for a numba kernel or a
   `scipy.ndimage`-based watershed.~~ **Done** (`hydrology._basin_spill_kernel`, `@njit(cache=True)`).
   The k-NN graph isn't a grid, so `scipy.ndimage` watershed doesn't apply -- instead the
   multi-source minimax Dijkstra now runs over an array-backed binary min-heap, ordered
   lexicographically on `(key, node)` to match Python `heapq`'s tuple comparison. Every heap
   entry has a distinct `(cost, node)` key (`cost[j]` only changes on a strict decrease), so
   the min is unique and pop order is identical regardless of heap internals -- **bit-exact**
   with the old path (verified over every spill call across a 4-step seed-0 run, `cost` and
   `spill_target` both `array_equal`). Microbench (seed 0, `node_density` 4, ~131 K nodes):
   **~162 ms -> ~18 ms per call** (~9x), ~0.14 s/step off `apply_erosion`.

8. ~~**`erosion._spread_coastal_leveling` (~0.27 s/step) and `_coastal_openness` (~0.15 s/step)**
   -- the next tier down in `apply_erosion` after climate/hydrology.~~ **Done** -- neither was
   a Python neighbour sweep after all; both were dominated by one oversized scipy k-d tree
   query.
   - `_spread_coastal_leveling`: `source_amount` is `> 0` at ~110 K nodes (every ocean node
     carries a sliver of redirected submarine/coastal spoil), but the fill sinks are a thin
     coastal band (~800 nodes at the profiled size). The `cKDTree(points[sink_idx]).query(
     points[source_idx], k=48, workers=-1)` was therefore ~110 K x 48 -- **~85 ms**, and its
     `np.add.at` / `reduce` tails scaled with it too. Now a cheap `sink_tree.query_ball_point(
     sources, INFILL_RANGE_RAD, return_length=True)` pre-filter drops the source set to the
     ~2.7 K within reach of any sink before the k=48 query; the out-of-range sources keep
     their full amount, which is exactly the `any_reachable is False` branch that handled
     them before -- **bit-exact** (verified `array_equal` on both fields across a 4-step
     seed-0 run). ~197 ms -> ~19 ms per call.
   - `_coastal_openness`: two `query_ball_point(..., return_length=True)` radius counts, one
     over all nodes (`total`), one over the ~111 K open-ocean nodes. The second now runs over
     the ~20 K *non*-open nodes instead and recovers `ocean_count = total - non_open_count`
     (every node is in exactly one set, self included, so the subtraction is exact) -- same
     `ocean_count / max(total, 1)`, **bit-identical** output, ~6x smaller tree + query.
     ~0.15 s -> ~0.10 s per call (the `total` count is the irreducible half).

Still open, roughly in order:

9. ~~**`climate.compute_climate` (~0.59 s/step) and `hydrology.compute_hydrology` (~0.48 s/step)**
   -- with the coastal passes and the basin spill handled, these two are now what
   `apply_erosion` spends its time on. Not yet broken down.~~ **Broken down** (2026-09-01,
   `main` at `391cd71`). Re-measured directly -- 15 warmed `compute_climate` + `compute_hydrology`
   calls at the frontend defaults (seed 0, `node_density` 4, `climate_density` 4 -> **360 x 720
   grid**, ~131 K nodes), driving exactly the pair of calls `apply_erosion` makes, on 6-core
   Apple Silicon, unprofiled wall clock. Current cost is **climate ~0.50 s/call**, **hydrology
   ~0.23 s/call** -- hydrology already roughly halved vs the ~0.48 note (fix 7's njit basin-spill
   postdates that figure), climate a touch under ~0.59.

   Per-region wall (wrapper timers on the named sub-functions; nested regions indented, so a
   parent's number includes its children; `workers=-1` k-d tree pools spin up inside several
   of these and overlap, so the column over-counts the true critical path -- treat it as a
   ranking, not an additive budget):

   | `compute_climate` region | ms/call | what |
   | --- | --- | --- |
   | `compute_ocean_currents` | **~205** | `_land_swirl_current` ~120 (a fresh `cKDTree` over the land grid cells + a full-grid nearest query, then per-cell `np.cross`/`np.stack` over `(H, W, 3)` to build the tangent frame, and `_lon_grid` rebuilt twice); `_smooth_along_coast` ~59 (8 Jacobi passes, each 4x`np.roll` on `u` and `v` plus a re-deflect) |
   | `_sample_elevation_and_crust` | **~185** | a fresh `cKDTree` over the ~131 K node cloud + a full-grid query (259 K points), then `hydrology.sample_is_ocean` -- **a second fresh ~131 K-node tree** (last step's cached points) with its own full-grid query, ~86 of the 185 |
   | `biomes.smooth_biome_field` | ~80 | Koppen classification + `_neighbour_vote` boundary cleanup |
   | `compute_humidity` | ~69 | `_humidity_zonal_sweep` ~48 -- a **Python loop over all 720 columns x 2 laps**, each pass ~15 vectorized `(H,)` ops; a sequential scan along the sweep direction, not vectorizable as-is |
   | `compute_wind` | ~49 | `_sample_at_offset` x~11 (~30 total -- mountain-tangent pick + 5-step wake lookback, each a closed-form lat/lon->row/col gather with a `.tolist()`), `_smooth_field` x2, `_mountain_deflection` / `_mountain_wake_factor` |
   | `compute_moisture_flux_convergence` | ~39 | banding noise + flux-divergence sweep |
   | `_vegetation_transpiration_source` | ~28 | `biomes.classify_biomes` of last step's snapshot |
   | `advect_ocean_temperature`, `_build_grid` | ~7, ~6 | -- |

   | `compute_hydrology` region | ms/call | what |
   | --- | --- | --- |
   | `_build_neighbor_graph` | **~71** | a fresh `cKDTree(points)` (~131 K, `balanced_tree=False`) + one batched k=9 self-query. A **third** rebuild this step of essentially the same node-cloud tree `_sample_elevation_and_crust` already built |
   | `lakes.step_lakes` -> `build_lake_hierarchy` | **~58** | `_catchment_roots` ~22 (Python pointer-chase with path compression over all N nodes) + Python union-find (`find`, ~3.5 M calls across the 12-frame profile) over the catchment-boundary edges + a `_make_leaf` per catchment |
   | `_lake_component_sizes` -> `lake_components` | **~42** | a *separate* Python union-find over the whole k-NN graph (`is_lake.tolist()`, `neighbor_idx.tolist()`, nested loop), only to get each node's lake-component node count |
   | `_compute_basin_spill` | ~40 | njit heap kernel (fix 7) is ~20 of this; the rest is `neighbor_idx` marshalling into the kernel |
   | `route_downstream` (x2 paths) | ~28 | downstream flux accumulation |
   | `connected_ocean_mask` | ~24 | `coo_matrix` + `scipy` `connected_components` over the below-sea-level subgraph |
   | `_compute_flow_direction` x2 | ~22 | water + ice flow targets |

   Follow-ups, split out as their own items below (10-13).

   - Note on the sibling spreads: `_spread_marine_sediment` has the same ~110 K-source shape
     `_spread_coastal_leveling` did, but its targets are the *entire* ocean node set, not a
     thin band, so the source pre-filter doesn't apply -- nearly every source has an in-range
     lower-ocean target. `_spread_beach_sediment`'s sources are just river-mouth nodes (small).
     Neither showed up as a hotspot; left alone.

10. **Build the node-cloud `cKDTree` once per step and share it across climate + hydrology.**
    `_sample_elevation_and_crust` (climate) and `_build_neighbor_graph` (hydrology) each build a
    fresh `cKDTree` over the identical ~131 K-node `node_cloud` every step (~20-30 ms each), and
    the render path builds a third. `World.node_kdtree_cache` already exists for the render side
    (fix 6) and is reset by `step_world`; erosion's per-step `node_cloud` is that same cloud.
    Populate/read that cache from the two erosion-path callers too -> ~40-60 ms/step. (`sample_is_ocean`
    genuinely can't share -- it queries *last* step's cached points against a tree of *this*
    step's, on purpose -- but it can at least take `balanced_tree=False`.)

11. **numba the lake pipeline's Python union-find passes.** `lakes._catchment_roots`,
    `build_lake_hierarchy`'s boundary-merge loop, and `hydrology.lake_components` are ~100 ms/step
    of pure-Python pointer-chasing and `.tolist()` loops -- the same shape as the basin-spill
    priority-flood fix 7 replaced with an njit kernel. `_lake_component_sizes` -> `lake_components`
    in particular is a whole second union-find over the k-NN graph that runs every step purely
    for per-node component sizes.

12. **`climate._humidity_zonal_sweep` (~48 ms/step) is a 720-iteration Python column scan** (x2
    laps). It's a strict left-to-right recurrence along the sweep direction, so it can't be
    vectorized away, but it's a clean candidate for an njit prefix-scan kernel (fix 7 pattern).

13. **`climate._land_swirl_current` (~120 ms/step).** Fresh land-cell `cKDTree` + full-grid
    query, then a per-cell `np.cross` / `np.stack` tangent-frame build over `(H, W, 3)`. The
    `east`/`north` tangent frame is a pure function of the fixed grid -- precompute it once
    (module-level, keyed on `(height, width)`) instead of every call; `_lon_grid` is currently
    built twice per call on top of that.

## Stepping + rendering: cKDTree construction vs. query, and three alternative
## representations (2026-09-13, commit `88b4db6`)

**Measured:** commit `88b4db6` (`main`, post fault-based tectonics, frontier gap-fill,
lake/sea tiers, and the eustasy connectivity fix -- all landed after the profile above).
10-core Apple Silicon (M4) -- a different, faster box than the 6-core one the `f68fa46`
numbers above were measured on, so absolute wall-clock isn't directly comparable step-for-
step; the *proportions* (build vs. query, which call sites dominate) are what this section
leans on. Python 3.14.6, backend `.venv`.

**Inputs:** identical to the section above -- seed 0, `node_density=4.0`,
`climate_density=4.0`, `fluid_density=2.0`, `eckert4`/`combined`, 2200x1222, 100 kyr/step,
diagnostic wind. 19 plates, ~130,600 nodes; the combined-view render grid is 1,282,401 points.

**Method:** a `cKDTree` subclass (`InstrumentedKDTree`) swapped into every already-imported
`app.*` module's own `cKDTree` name (each does `from scipy.spatial import cKDTree`, binding
its own reference at import time, so this has to happen post-import, per-module) that records,
per call site (source file:line:function), construction count/time/point-count and
query/query_ball_point count/time/point-count separately. Driven against 9 real `step_world`
calls + 10 real `render_png` calls (same call `stream_animation_mp4` makes), then separately
under `cProfile` for the usual hotspot breakdown. This directly answers the question the three
alternative representations below all hinge on: is tree *construction* or tree *query* the
actual cost, and by how much.

### Headline: query dominates construction, roughly 2.6:1

Over the 9-step + 10-render run: **8,772 ms total in `.query`/`.query_ball_point`** vs.
**3,314 ms total in tree construction** (`cKDTree.__init__`), across every `cKDTree` built or
queried anywhere in plates/torque/faults/erosion/hydrology/climate/render. Per-tree
construction is cheap at this node count -- the priciest single builder
(`lithosphere_plate._claim_adjacent_territory`'s ~42K-point neighbour-cloud tree) is ~4.7 ms/
call; a full ~130K-node tree is ~15-20 ms to build. Nothing here is spending its time in
median-finding -- it's spending it walking the tree many, many times, and (see below) often
building the *same* tree redundantly before doing so.

Wall-clock: step ~2.9-3.1 s, render ~1.5 s at these settings on this box (render is down from
the ~1.8-2.0 s in the section above -- fix 6's `workers=` parallelism holding up; step is
roughly flat despite fix 7-9 landing, because fault generation, frontier gap-fill, and the
eustasy connectivity solve -- all added since -- backfilled the time those fixes freed).

### New since the last profile: redundant per-step tree construction

The single most actionable finding, and the direct, evidence-backed answer to "what if every
continent were a kd-tree, rebuilt every step": **that's already most of the architecture**
(`Plate.get_node_kdtree`, cached and invalidated only on `rotate()`/a node-set change -- see
fix 4 above), **but several call sites don't use the cache that already exists, and rebuild
an equivalent tree over the same ~130K-node cloud from scratch, once per step, independently
of each other:**

| Call site | Build cost | What it builds |
| --- | --- | --- |
| `climate._sample_elevation_and_crust` | ~15.6 ms/step | reads `World.node_position_tree_cache` if warm, else builds+populates it -- this one's already fixed (5ec022c) |
| `erosion.compute_slope` | ~17.3 ms/step | its own fresh `cKDTree(points)`, immediately `.query(points, k=5)` |
| `erosion._earthquake_erosion_multiplier` | ~15.5 ms/step | its own fresh `cKDTree(points)`, then a handful of tiny `query_ball_point` calls around each epicentre |
| `plates.compute_node_overlap` | ~15.5 ms/step | its own fresh `cKDTree(concatenated clouds)`, `.query_pairs(...)` |
| `hydrology._build_neighbor_graph` | ~5.9 ms/step | its own fresh `cKDTree(points, balanced_tree=False)`, `.query(points, k=9)` |
| `faults.generate_boundary_faults` | ~5.9 ms/step | its own fresh `global_tree` over all points |
| `erosion._route_wind_deposit` | ~2.7 ms/step | its own fresh tree over all points |
| `erosion._spread_marine_sediment` | ~5.3 ms/step (over the ocean subset) | its own fresh tree |
| `gaps._existing_node_tree` | ~15 ms on the (rare) steps it runs | its own fresh tree |

None of these are wrong -- every one gets the right answer -- but together they're
**~85-105 ms/step of pure `cKDTree.__init__` spent rebuilding what is, modulo ordering, the
same point cloud `World.node_position_tree_cache` already holds once climate.py has run this
step.** This is exactly item 10 above, except it turns out to be a wider problem than
originally scoped: fix 5ec022c only wired the cache through `climate.py`; `hydrology.py`,
`erosion.py`, `plates.py`, `faults.py`, and `gaps.py` each independently reinvented it. The
fix is mechanical and bit-exact (same points, same tree semantics, only the constant-factor
build cost changes) -- thread `world.node_position_tree_cache` through these call sites the
same way `climate.py` already does, falling back to a fresh build only where the query shape
genuinely differs (e.g. `_spread_marine_sediment`'s ocean-only subset can't reuse the
full-cloud tree, but could still build its subset tree with `balanced_tree=False,
compact_nodes=False` like its siblings already do).

### New since the last profile: two call sites reinvent torque.py's neighbour-tree fix, worse

`faults._plate_stress` (`~44K`-point concatenated-neighbour tree) and
`lithosphere_plate._claim_adjacent_territory` / `_fill_corner_notch_frontier` (`~42K`-point
concatenated-neighbour tree) each explicitly comment that the tree "is rebuilt from scratch
every call, a fresh combined-neighbour point set each time, so nothing to cache across
calls" -- which was exactly torque.py's problem before fix 4, and fix 4's actual solution
(query each neighbour's own cached `Plate.get_node_kdtree()` and keep the elementwise
nearest via `argmin`, rather than concatenating every neighbour into one fresh tree) applies
here unchanged, since it's the identical shape of computation ("nearest cross-plate boundary
node"). Measured cost of the current, uncached version:

| Call site | Calls/9 steps | Build | Query | Combined/step |
| --- | --- | --- | --- | --- |
| `faults._plate_stress` | 171 (~19/step) | 252 ms | 249 ms | ~56 ms/step |
| `lithosphere_plate._claim_adjacent_territory` | 153 (~17/step) | 717 ms | -- | ~80 ms/step |
| `lithosphere_plate._fill_corner_notch_frontier` | 153 (~17/step) | 714 ms | 399 ms | ~124 ms/step |

That's **~260 ms/step combined**, and unlike the previous section's fix, this one has an
exact, already-proven-correct blueprint sitting in the same codebase (`torque.
gather_boundary_force_inputs`) rather than needing new design work.

### Still the biggest single line item: `hydrology`'s ocean/sea nearest-node resample

`hydrology._nearest_hydro_node_idx` (backing `sample_is_ocean`/`sample_is_sea`) is the single
largest query-time consumer measured outside `torque`: 1,315 ms of query time across just 17
calls (some at the ~259K-point climate-grid resolution, some at the ~1.28M-point render-grid
resolution) plus 264 ms rebuilding `cKDTree(hydro.points)` from scratch each of those calls.
This is exactly the follow-up the previous section's fix 6 flagged and left undone ("`a
_ocean_tree` lazy attribute on `HydrologyFields` would be the same pattern... left as a small
follow-up") -- still true, still worth doing, and now clearly the biggest single win left in
this family: `HydrologyFields` already keys off `world.hydrology_cache` (per-step), so caching
`cKDTree(hydro.points)` there is a direct lazy-attribute add, no invalidation logic beyond what
already exists.

### Where the render-side query time actually goes

`render_image._biome_fields`'s `tree.query(flat_xyz)` (773-1,232 ms across 8-10 renders, no
stepping between) is the single biggest render cost, and its tree is already the cached,
shared one (fix 6/render_image._node_cloud_and_tree) -- there's no more construction cost left
to cut here. What's left is the query itself: 1.28M grid points, each asking "which of ~130K
moving nodes is nearest," `workers=-1` parallel. This is the same shape of cost as
`_sample_elevation_and_crust`'s climate-grid resample and `distance_from_land_approx`'s
coastline-distance resample -- all three are "fixed grid asks a moving point cloud who's
closest," and together they're roughly a third of all measured query time. See the HEALPix
discussion below for why this specific shape, not the other two, is the one worth
re-architecting rather than just caching harder.

### Answering the three alternative representations

**1. "Every continent as a kd-tree, rebuilt at every step."** Substantially already true --
`Plate.get_node_kdtree()` is exactly that, and it's cheap: building a ~7,000-node per-plate
tree or even the full ~130,600-node world tree costs single-digit-to-tens of milliseconds
(measured above). The actual waste this profile found isn't "we don't rebuild enough" or
"rebuilding is slow" -- it's that **several call sites rebuild an equivalent tree redundantly
within the same step** instead of sharing the one `World.node_position_tree_cache` (or a
per-plate `get_node_kdtree()`) already computed this step. The fix is "cache once per step
and thread it through more callers," which this codebase has already proven out twice (fix 4
for `torque.py`, fix 6/5ec022c for `climate.py`/render) -- it just hasn't reached
`hydrology.py`, `erosion.py`, `plates.py`, `faults.py`, or `gaps.py` yet. Rebuilding *across*
steps, by contrast, is unavoidable and correct: every plate rotates rigidly every step, so
every node's position genuinely changes and a stale tree would silently return wrong nearest-
neighbours.

**2. "Stored natively as an R-tree, allowing cheaper construction of kd-trees."** The evidence
here argues against it, on both halves of the premise:
- *Construction isn't the bottleneck to begin with* -- query time outweighs construction
  time 2.6:1 in this profile, and per-tree construction is already a few to tens of
  milliseconds even at ~130K points. There's no large "construction cost" left for a
  different data structure to undercut.
- *An R-tree's actual advantage -- amortized incremental insert/delete instead of a full
  rebuild -- doesn't apply to this workload.* That advantage pays off when most points are
  stable between rebuilds and only a few move (a particle simulation with local motion, a
  scene graph with occasional edits). Here, every plate's node cloud undergoes a **rigid
  rotation** every step (`Plate.rotate`) -- every single node's coordinates change, even if by
  a small angle -- so there is no stable majority to amortize an incremental update against;
  the correct operation is "throw away the old tree, build a new one from the rotated
  positions," which is exactly what happens today. Bulk-loading an R-tree (STR-packing) is
  also `O(n log n)`, the same order as `cKDTree`'s own median-split build -- nothing here is
  asymptotically cheaper.
- R-trees are optimized for bounding-box/range queries over extended geometries (their whole
  reason to exist); this workload is uniformly nearest-neighbour-over-point-clouds, which is
  `cKDTree`'s strong suit -- a single compiled call, batched, `workers=-1`-parallel. A Python
  `rtree`/libspatialindex binding has no batched multi-query equivalent and would almost
  certainly lose on the actual measured hot path (`tree.query(1.28M points)` in one call)
  even before counting construction.

Net: an R-tree would trade a data structure well-suited to this workload for one that isn't,
in exchange for solving a construction-cost problem that isn't actually the bottleneck.
Recommend against.

**3. "Elevation points fixed to HEALPix positions via a lookup table."** This is the one idea
of the three that changes the *asymptotic* shape of the actual bottleneck rather than just its
constant factor -- and this codebase has already built and validated the exact mechanism, just
for a different field. `healpix_grid.py` + `fluid_dynamics_healpix.py` (the opt-in `"cfd"`
wind model) replace `atmosphere_cfd.py`'s equirectangular grid with a fixed HEALPix pixel set
and an `ang2pix_nest_scalar` njit kernel -- an **O(1) per-point lookup with no tree at all**,
built specifically because (per that module's own docstring) an astropy-backed nearest-pixel
lookup "was `semi_lagrangian_advect`'s single costliest call." Two different places this idea
could go, with very different cost/benefit:
- *Snapping the plate/elevation node mesh itself to fixed HEALPix pixels* fights the physics
  rather than helping it: `ElevationLine` rows exist specifically to track continuous rigid
  rotation and deformation (row spacing, contested/open boundary claiming, stretch/shrink at a
  row's ends -- see `lithosphere_plate.py`), and every one of those operations assumes
  positions that move by arbitrary sub-pixel amounts each step. Quantizing to the nearest
  fixed pixel every step is itself a nearest-neighbour query (`ang2pix` per node is O(1), but
  *deciding what value belongs in each pixel as the underlying node moves through it* still
  needs the same resample this profile is trying to avoid) -- it relocates the cost rather
  than removing it, and would mean rebuilding plate tectonics as an Eulerian (fixed-grid)
  simulation instead of the current Lagrangian (moving-point) one. Not a data-structure swap;
  a different simulation.
- *Applying it to the render/climate/hydrology resample grids* is the actually promising
  version, and it's the direction this profile's own numbers point at: `render_image.
  _biome_fields`, `climate._sample_elevation_and_crust`, `hydrology._nearest_hydro_node_idx`,
  and `world.distance_from_land_approx` are all doing `cKDTree(moving_node_positions).query
  (fixed_grid_points)` -- the *gather* direction, `O(M log N)` for `M` grid cells and `N`
  nodes -- and together they're roughly a third of all measured query time. If that fixed
  grid were HEALPix (as `fluid_dynamics_healpix.py`'s already is) instead of equirectangular,
  the resample could run in the *scatter* direction instead: `ang2pix(node_positions)` is an
  `O(1)`-per-node, vectorized/njit lookup -- no tree, no `log N` -- that says which fixed pixel
  each of the ~130,600 moving nodes now falls into; splat elevation/lake/channel data into
  those pixels (keeping the same "nearest/owning node wins" tie-break the current resample
  uses) instead of asking each of 1.28M fixed cells "which moving node is closest." That's
  `O(N)` in the node count instead of `O(M log N)` in the grid resolution -- a real complexity
  win, not just a constant-factor one, and it's the only one of these three ideas that is. The
  cost is real too, though: it's a new grid representation for every render/climate/hydrology
  consumer (not just the CFD solver), a new resample/splat implementation, and a rethink of
  everywhere code currently assumes an equirectangular `(lat row, lon col)` grid --
  `projections.py`'s map projections, `elevation_lines`/hex export, and the frontend's own
  pixel mapping all lean on that shape today. Worth scoping as a real project, not a
  profiling-session patch -- but with a working precedent already in this repo to build it
  from.

### Suggested order

1. Thread `world.node_position_tree_cache` through `hydrology._build_neighbor_graph`,
   `erosion.compute_slope`/`_earthquake_erosion_multiplier`/`_route_wind_deposit`,
   `plates.compute_node_overlap`, and `faults.generate_boundary_faults` -- mechanical,
   bit-exact, ~85-105 ms/step.
2. Port `torque.gather_boundary_force_inputs`'s per-neighbour-cached-tree-plus-`argmin`
   pattern into `faults._plate_stress` and `lithosphere_plate._claim_adjacent_territory`/
   `_fill_corner_notch_frontier` -- ~260 ms/step, same proof of correctness fix 4 already did.
3. Cache `cKDTree(hydro.points)` on `HydrologyFields` the way item 10 originally asked for --
   ~150 ms/step-and-render combined, direct lazy-attribute add.
4. Scope HEALPix-ifying the render/climate/hydrology resample grid as its own project --
   the biggest number on this page (~a third of query time), the only complexity-class win of
   the three ideas, and the one with a working local precedent (`healpix_grid.py`).
5. Leave the R-tree idea aside -- no measured bottleneck it would address.

### Items 1-3, done (2026-09-13)

**Measured:** same box/inputs as the section above, before vs. after, via the same
instrumented-`cKDTree` harness (9 steps + 10 renders). Total `cKDTree` construction time
**3,314 ms -> 2,192 ms (-34%)**; total query time roughly flat (8,772 ms -> 8,998 ms, within
this box's own run-to-run noise -- see the caveat below). Wall-clock step/render means were
likewise flat (step 2.91 s -> 2.94 s, render 1.53 s -> 1.59 s): expected, since query -- which
these fixes deliberately didn't touch -- was already ~2.6x the size of construction, so cutting
a third of the smaller half moves the total by only a few percent. The win here is real but
modest; it doesn't change the headline number, only removes waste that was never load-bearing.

- **Item 1, landed as scoped, minus two call sites.** Added `plates.cached_node_position_tree
  (world, points)` (check `World.node_position_tree_cache`, build+populate on a miss, `world=
  None` always builds fresh for a direct-unit-test caller) and threaded it through
  `erosion.compute_slope`, `erosion._earthquake_erosion_multiplier`, `erosion._route_wind_
  deposit`, and `hydrology._build_neighbor_graph`'s `compute_hydrology` call site (all four
  already ran downstream of `world.py`'s per-step `gather_node_positions` call, strictly after
  shift/deform/topology-changes/gap-fill have settled the node set for the rest of the step --
  see `World.node_position_tree_cache`'s own docstring for why that window is safe to share
  across).

  **`faults.generate_boundary_faults` and `plates.compute_node_overlap` were deliberately left
  out**, on closer reading than the original write-up gave them: both run *before* that window
  closes -- `generate_boundary_faults` from `faults.update_faults`, called mid-`step_world`
  before topology changes/gap-fill can still add or remove nodes; `compute_node_overlap` from
  `merge_split.py` during the topology-change pass itself (and separately from `main.py`,
  outside `step_world` entirely). Sharing `world.node_position_tree_cache` from either would
  let a caller earlier in the step populate it with a node set gap-fill or topology changes
  are about to change, and nothing re-invalidates the cache in between -- climate.py's later
  read would then silently resample against a stale, too-small node cloud for the rest of the
  step. Not worth the correctness risk for ~15-20 ms/step apiece; left building their own
  fresh trees.

  Measured: the redundant full-node-cloud builds these four used to do independently
  (`erosion.py:628`/`596`/`701`, `hydrology.py:393`) have disappeared from the per-call-site
  breakdown entirely, replaced by one shared `plates.cached_node_position_tree` build/step
  (~155-160 ms across the 9-step run, i.e. ~17-18 ms/step for the *shared* tree -- the four
  call sites' own previous combined cost was ~370 ms across the same 9 steps).

- **Item 2, half landed, half reverted after measuring a regression.**
  `lithosphere_plate._claim_adjacent_territory` and `_fill_corner_notch_frontier` now share one
  concatenated-neighbour `cKDTree`, built once per `deform()` call (right before both, since
  neither touches any *neighbour's* own nodes -- only self's -- so the neighbour cloud can't
  have changed between the two calls) instead of each rebuilding an equivalent one from
  scratch. Measured: their combined construction cost **1,431 ms -> 745 ms over the 9-step
  run (-48%)**; query cost unchanged (same single combined tree, same single batched query
  each still runs -- the ~469-780 ms range measured for `_fill_corner_notch_frontier`'s own
  query across different runs is this box's own noise, not a code change, since nothing about
  its query path moved).

  `faults._plate_stress` got the *other* fix -- torque.gather_boundary_force_inputs' own
  per-neighbour-cached-tree-plus-`argmin` pattern -- and it measured as a clear **regression**,
  caught by re-profiling rather than assumed correct from the pattern's own pedigree: construction
  cost dropped to ~0 as expected (reusing each neighbour's already-cached `get_node_kdtree()`),
  but query cost grew **roughly 8x** (249 ms -> ~2,080 ms of query time across the 9-step run),
  because this function queries its *own* full `own_points` array once per neighbour in a
  Python loop -- the same shape torque.py's own fix uses, but torque calls this ~200+ times a
  step (so eliminating each call's fresh combined-tree build dominates), while `_plate_stress`
  is called only ~19 times a step (once per plate) -- there, the old combined-tree build was
  cheap enough (~250 ms total) that looping a full-size query per neighbour instead of running
  one query against one combined tree came out net negative. Reverted to the original
  concatenated-tree implementation, with a comment recording the measurement so this isn't
  re-attempted blind later. **The general lesson**: the per-neighbour-cached-tree pattern's
  win depends on how many times a step the *old* combined tree would have been rebuilt, not
  just on "does this look like the same computation as `gather_boundary_force_inputs`" --
  worth checking call frequency before porting it anywhere else.

- **Item 3, landed as scoped.** Added a module-level `_LAST_OCEAN_TREE` cache in
  `hydrology.py` (identity-keyed on the `HydrologyFields` instance, same convention
  `_LAST_NEAREST_HYDRO_NODE` right above it already uses) backing a new `_ocean_node_tree(
  hydro)` helper, and pointed `_nearest_hydro_node_idx` at it instead of building
  `cKDTree(hydro.points)` fresh on every call. Deliberately a plain module global, not a field
  on `HydrologyFields` itself: `world.hydrology_cache` is part of the pickled save-file object
  graph (persistence.py never drops it on load, unlike `node_kdtree_cache`/
  `node_position_tree_cache`), so a `cKDTree` living there would round-trip through every
  save/load file for no benefit. Measured: 17 calls across the 9-step+10-render run now
  trigger only 9 tree builds (one per distinct `HydrologyFields` this step created, reused by
  every resample against it -- climate-grid and render-grid alike -- instead of one build per
  call).

All three verified against the full unit + stress test suite (`pytest unit_tests
stress_tests`, 401 tests, all green including after the `_plate_stress` revert). One test
(`test_faults.py::test_fault_systems_spawn_with_long_master_traces_and_strand_families`)
failed identically on unmodified `main` before any of this section's changes too -- a
pre-existing issue, not caused by this work -- and turned out to already be fixed on
`origin/main` (`9937bf5`, merged as part of PR #116 while this section's changes were in
progress: the lone-fault length assertion's own tolerance was too tight for real
`BEND_MAX_FRACTION` wander on top of the length-clipped nominal trace). Rebasing this work
onto that `origin/main` picked the fix up for free.

## Item 4, scoped: HEALPix-ifying the render/climate/hydrology resample grid (2026-09-13)

> The measurements below use the original helper names. For the current hydrology
> snapshot caches and fourfold ocean nside, see [node_sampling.py](../backend/app/node_sampling.py) (#1374).

Item 4 above was left as "scope this as its own project" rather than a patch, because it's the
one idea of the three that changes an asymptotic complexity class rather than a constant
factor -- which also makes it the one most worth getting the design right on paper before
writing code. This section is that scoping pass: no production code changed. It reads
`healpix_grid.py`/`fluid_dynamics_healpix.py` (the existing, validated precedent) and every
consumer named in the section above (`render_image.py`, `climate.py`, `hydrology.py`,
`world.py`) closely enough to turn "worth doing" into concrete phases, and surfaces the one
technical question (a fill step for scattered-but-sparse pixels) that has to be spiked with
real numbers before any of it is greenlit.

### What's actually in scope

The three-ideas section already separated "snap the physics mesh to HEALPix" (rejected -- fights
`ElevationLine`'s continuous rigid rotation) from "use HEALPix for the *resample* grids"
(promising). Reading each candidate consumer directly narrows that further:

| Consumer | Shape of the cost | In scope? |
| --- | --- | --- |
| `render_image._node_cloud_and_tree` gather -> `_biome_fields`/`_resource_fields`/`_render_grid_arrays` | `cKDTree(~130K moving nodes).query(fixed grid)`, nearest-value lookup only | **Yes** -- the core case |
| `climate._sample_elevation_and_crust` | Same shape, same node cloud, already shares `world.node_position_tree_cache` (item 1) | **Yes** -- do alongside render, same underlying tree |
| `hydrology._nearest_hydro_node_idx` (`sample_is_ocean`/`sample_is_sea`) | Same nearest-value shape, but deliberately queries *last* step's node positions against *this* step's grid (see item 10's own parenthetical) -- see caveat below | **Yes, with a semantics check** |
| `world.distance_from_land_approx` (`geology.py`'s caller) | Needs the **distance itself**, not just the nearest node's value -- `land_kdtree_cache.query(points)` returns `(dist, idx)` and only `dist` is used | **Different problem** -- see below, not a drop-in |
| `render_image._classify_terrain_relief` | `query_ball_point` (radius search, variable-count neighbours), not nearest-value | **Different problem** -- see below |
| `climate.py`'s own native simulation grid (`_build_grid`, `compute_climate`'s internal `(H,W)` physics arrays) | Not a moving-cloud resample at all -- it's climate's own fixed working grid | **Out of scope** -- see below |
| `fluid_dynamics_healpix.py` / CFD wind model | Already HEALPix | N/A, already done |
| `geodesic.py` hex export (`File > Export Hex Grid`) | A separate icosahedral tiling, separate output format, no render-grid resample in its critical path | **Out of scope**, unaffected either way |
| Frontend (`MapCanvas.tsx` `project`/`unproject`) | Operates on PNG bytes + its own lat/lon<->pixel math, never sees the backend's internal grid representation | **Unaffected** -- HEALPix would be purely a backend intermediate, invisible past `render_png`'s return value |

Climate's own simulation grid staying equirectangular is a deliberate exclusion, not an
oversight: `_humidity_zonal_sweep` (item 12) and the banding-noise/flux-divergence sweeps in
`compute_moisture_flux_convergence` are literal left-to-right/pole-to-pole row scans -- they
lean on "row `i` is a line of constant latitude, column `j+1` is column `j`'s immediate
eastward neighbour" being true by construction, which a HEALPix pixel index doesn't give for
free (its neighbour table is unordered/8-connected, not a scan direction). Porting *those*
kernels to HEALPix is a separate, unrelated project (arguably harder, since a prefix-scan
needs a consistent sweep order that nested-scheme HEALPix pixel numbering doesn't provide) --
this scope is only the moving-node-cloud -> fixed-grid *resample* step, which climate.py also
does (`_sample_elevation_and_crust`) but as input gathering, not as its own working grid.

### The one finding that reshapes the whole plan: `resample_to_equirect` is already O(1)/cell

`healpix_grid.resample_to_equirect` (used today by the CFD wind path to hand v2's HEALPix wind
state back to v1's equirectangular `climate.py`) does `pix = grid.ang2pix(lon_grid, lat_grid)`
then `field_pix[pix]` -- an `O(1)`-per-cell **lookup**, not a tree query, because it's going
*from* a HEALPix pixel array *to* arbitrary query points via the njit `ang2pix` kernel, same
direction as the scatter step below. That means the render/climate/hydrology migration doesn't
need to touch `_biome_grid`'s `(H, W)` array shape, `_bilinear_resample`, `biomes.
smooth_biome_field`, PNG encoding, the legend, or the frontend at all -- every one of those
stays exactly as it is today, fed by an `(H, W)` array. Only the step that currently *fills*
that array changes:

```
today:     cKDTree(node_xyz).query(grid_xyz)          -- O(M log N), M=grid cells, N=nodes
proposed:  ang2pix(node_xyz)  -> scatter onto HealpixGrid(npix ~ N)   -- O(N)
           ang2pix(grid_xyz)  -> resample_to_equirect(HealpixGrid)    -- O(M), O(1)/cell
```

This is a materially smaller and safer change than "migrate the render pipeline to HEALPix"
(the more invasive alternative -- painting HEALPix pixels directly via `_fill_rects`, the way
the climate views already do for their backdrops -- was considered and
set aside for this scope: it would remove the final `O(M)` hop too, but at the cost of porting
`smooth_biome_field`'s neighbour-vote, `_bilinear_resample`, and the legend/blur/encode chain to
an irregular flat pixel list, none of which have a HEALPix equivalent today). Worth revisiting
only if the `O(M)` resample-to-equirect hop itself ever shows up as a cost on its own merits --
nothing in this profile suggests it will, since it was already cheap enough to be the *existing*
production path for wind vectors.

### The open technical question: scatter is sparse, and sparse needs a fill step

The `O(N)` half (`ang2pix(node_xyz)`) is the genuinely new work, and it isn't a drop-in swap for
`cKDTree(...).query(...)` the way `resample_to_equirect` is, for one concrete reason: **nearest-
neighbour query never leaves a query point unanswered, but scattering leaves most pixels
empty.**

- `render_image.py`'s own comment on `grid_spacing_rad` (picking the finer of a fixed 100km and
  `plates.line_spacing_rad(world.node_density)`) establishes that the render grid is
  deliberately sized to match, not exceed, the physics node spacing -- so `HealpixGrid(nside)`
  should be picked so `npix` is the same order of magnitude as `N` (~130,600 nodes at the
  profiled density), not the render grid's own, much larger `M` (1,282,401 for the combined
  view). That's the right target for the `O(N)` scatter half.
- At `npix ~ N`, scattering `N` points into `npix` pixels via a single-valued last-write-wins
  `ang2pix` assignment leaves a real fraction of pixels with **zero** nodes (an occupancy-1
  scatter, even over a fairly even point distribution, doesn't fill every bin -- coastlines,
  recently-created gap-fill regions, and the poles are exactly where this is worst) and a
  smaller fraction with **more than one** (needing a deterministic tie-break -- "nearest to
  pixel center," matching today's exact-nearest-node semantics most closely, is the natural
  choice, not "last node in plate/index order," which would make output depend on plate
  iteration order).
- Every empty pixel then needs a value pulled from somewhere, and the only cheap source is the
  `HealpixGrid.neighbours` `(npix, 8)` table already built by `healpix_grid.build()`: a wavefront
  fill (repeatedly copy a filled pixel's value into its unfilled neighbours, like a multi-source
  BFS) is the same *shape* of algorithm as `hydrology._basin_spill_kernel` (fix 7) -- and should
  be written the same way, an `@njit` array-backed frontier, not a Python loop. Its cost is
  `O(N + npix)` only if the average empty-run length is a small constant (true if nodes are
  roughly evenly spread relative to `nside`); a pathological case (e.g. an early-game world with
  large unclaimed ocean regions, or a `node_density` chosen much coarser than the render's
  `nside`) could make the fill dominate the whole exercise instead of the tree query it's meant
  to replace.

This is the one number this scope doesn't have yet, and it's the one that decides whether the
rest of the plan is worth doing at all: **the fill step's real cost, on this codebase's real
node distributions, has to be measured before committing to phases 1+ below.**

### Two shapes that don't fit the scatter pattern at all

- **`world.distance_from_land_approx`** needs the distance value itself (`geology.py` uses it for
  distance-banded effects), not a nearest-node's attribute. A HEALPix analogue exists in
  principle -- a multi-source Dijkstra/BFS from every land pixel over `neighbours`/
  `neighbour_distance_m`, the exact same shape as the basin-spill kernel again -- but it's a
  genuinely different algorithm from "scatter + fill," not a variant of it, and its accuracy
  depends on how well `neighbour_distance_m`'s chord-projection approximates true geodesic
  distance over many hops (fine for CFD's own single-hop gradient use; unverified over the
  many-hop distances this function actually returns). Left as a separate follow-up, not part of
  this migration.
- **`render_image._classify_terrain_relief`** needs a variable-radius neighbour *set* (`elevation.max() - elevation.min()` over every node within 50km), not a nearest-value lookup. HEALPix's
  fixed neighbour table gives a fixed number of rings, not a fixed real-world radius, so
  "how many rings equal 50km at this `nside`" would need its own derivation and would only be
  approximately right (rings are equal-area, not equal-real-distance near the poles vs equator
  the same way `cKDTree.query_ball_point`'s radius already is exactly right by construction).
  Also left out of this migration; it's a small, occasional cost (only the Elevation view's two
  optional toggles) next to the render grid it's excluded from sharing.

### `hydrology`'s last-step/this-step semantics need a check, not an assumption

Item 10's own note ("`sample_is_ocean` genuinely can't share [the cached tree] -- it queries
*last* step's cached points against a tree of *this* step's, on purpose") still applies here in
a slightly different form: under scatter+fill, `hydro.is_ocean` (an array over *last* step's
node positions) would need to be scattered using *last* step's `ang2pix` assignment, then the
render/climate grid resampled from *this* step's filled HEALPix array using `resample_to_
equirect` against *this* step's `ang2pix`. That's two different `HealpixGrid` populations one
step apart, not one -- workable, but it means `sample_is_ocean`/`sample_is_sea`'s one-step
staleness tolerance (already documented as deliberate) needs to be re-verified empirically
against the HEALPix path rather than assumed to carry over unchanged, since "nearest node" and
"nearest filled HEALPix pixel after a wavefront fill" are not quite the same nearest-neighbour
operation at a coastline boundary, which is exactly where `is_ocean` correctness matters most.

### Suggested phases

0. ~~**Spike only, no production code.**~~ **Done, 2026-09-14 -- see below.** Build a
   throwaway `HealpixGrid(nside ~ node count)`, scatter a real world's node cloud (elevation,
   is_ocean) via `ang2pix` with the nearest-to-center tie-break, run the njit wavefront fill, and
   measure: fill-step wall clock across a few real saves (early-game sparse, late-game dense),
   empty-pixel fraction before/after fill, and end-to-end scatter+fill+resample_to_equirect wall
   clock vs. today's `cKDTree(...).query(...)` at the same effective resolution. This is the
   number that makes or breaks the rest of the plan -- don't move past this phase without it.
   **Result: ~2.9-3.8x faster at steady state, fill cost negligible -- go, with two caveats
   budgeted into phase 1 (see "Phase 0, done" below).**
1. **Done (2026-09-14).** Landed the shared `HealpixGrid` + scatter/fill/resample plumbing as
   a new, optional code path (`World.node_cloud_resample_mode`, default `"kdtree"`, opt into
   `"healpix"`) behind `render_image._node_cloud_and_tree` only -- see "Phase 1 landed" below
   for why `plates.cached_node_position_tree`, also named in this checklist item's original
   text, turned out not to belong in this phase after all.
2. **Done (2026-09-14).** Extended to `climate._sample_elevation_and_crust` and `hydrology.
   _nearest_hydro_node_idx`/`sample_is_ocean`/`sample_is_sea` -- see "Phase 2 landed" below,
   including the last-step/this-step accuracy measurement this item was gated on.
3. Leave `world.distance_from_land_approx` and `_classify_terrain_relief` on their current
   `cKDTree` paths (see above) -- not part of this migration, no shared infrastructure to gain
   from doing them at the same time.
4. Only after 1-2 are shipped and measured on a real animation run: consider flipping the
   default, and only then consider the more invasive "paint HEALPix pixels directly" alternative
   mentioned above, if the remaining `O(M)` `resample_to_equirect` hop turns out to matter after
   all (nothing in this profile suggests it will).

### Why this is scoped as a project, concretely

Each phase above is independently revertable and individually small, but the honest total is
still substantial: a new shared data structure touching five modules
(`render_image.py`/`climate.py`/`hydrology.py`/`plates.py`/`world.py`), one new numba kernel
(the wavefront fill) that needs the same bit-exactness discipline fix 7's basin-spill kernel
went through, a tie-break rule that has to be chosen and justified, and a semantics re-check for
hydrology's cross-step read. That's why item 4 stayed "scope it" rather than "do it" even after
items 1-3 landed in one session -- and why phase 0's spike, not this write-up, is the actual
next action if this gets picked up.

### Phase 0, done (2026-09-14): scatter+fill+resample beats `cKDTree.query` ~3x at steady state

**Measured:** throwaway spike script (not committed -- scatter/fill/resample reimplemented
standalone against `healpix_grid.py`'s real `HealpixGrid.build`/`ang2pix`/`resample_to_equirect`,
not wired into `render_image.py`), backend `.venv`, same box as the sections above. `seed=0`,
`node_density=climate_density=4.0` (this doc's own convention), grid `801x1601 = 1.28M` points
(the Biome/Combined render grid size from the animation-profile section above). `nside=128`
(`npix=196,608`, chosen as the smallest power-of-2 `nside` with `npix >= node count`, per the
write-up's own "same order of magnitude as N" guidance) against a node cloud of ~130.6K nodes.
Wavefront fill: a genuinely new njit kernel (this spike's own, plain multi-source BFS over
`HealpixGrid.neighbours`/`neighbour_valid`, array-backed frontier, no priority queue needed since
every hop costs the same) -- not adapted from `hydrology._basin_spill_kernel` as the write-up
above suggested, because that function no longer exists in this checkout (see caveat below).

**Headline:** at steady state (JIT warm, repeated calls against the same already-built node
cloud), scatter+fill+`resample_to_equirect` consistently beats a warm `cKDTree.query` by
**~2.9-3.8x** -- 5 back-to-back trials against the early-game world: 63.4-102.3 ms end-to-end vs.
216.7-240.6 ms for `cKDTree.query` alone (both distributions overlap run to run, but the ratio
never dropped below 2.35x once past the first call in the process). The fill step itself is
cheap and not the bottleneck the write-up worried it might be: **2.2-4.8 ms, 2-4 BFS rounds**,
0% empty pixels remaining every time, from a **~35% empty-before-fill** starting point (both the
early- and late-game worlds landed at 35.0-35.1% empty pre-fill, effectively identical). Scatter
(nearest-to-center tie-break, plain numpy + a Python loop over ~130K nodes, not yet its own njit
kernel) is the actual larger piece of the proposed path at ~54-82 ms, still well under
`cKDTree.query`'s own 217-240 ms. **This is the number the write-up said would make or break the
plan, and it clears the bar -- recommend proceeding to phase 1**, with the two caveats below
budgeted into that work rather than treated as settled.

**Caveat 1 -- single-sample timings on this box are noisy enough to invert the result.** The
very first measurement taken (early-game world, first call in a fresh process) showed
scatter+fill+resample at 231.8 ms against `cKDTree.query`'s 235.0 ms -- a statistical tie
(1.01x), which would have read as "phase 1 isn't worth it" if taken at face value. Five
repeated trials against the same node cloud (no world regeneration, so this isolates measurement
noise, not a real early-game-specific effect) settled to a consistent ~3x once past that first
call -- first-call cost is dominated by cold caches/page faults/thread-pool warm-up, not the
algorithm. Any phase-1 PR's own before/after numbers should report repeated trials the way the
"Items 1-3, done" section above already does, not a single sample.

**Caveat 2 -- accuracy tolerance vs. `cKDTree` needs to be a real gate, not a formality.**
Nearest-filled-HEALPix-pixel elevation disagreed with the `cKDTree` ground truth at the same
grid resolution by mean 33.8 m (early) / 81.2 m (late), p95 124.3 m / 389.6 m, but **max 4.16 km
/ 8.12 km** -- a handful of pixels disagree by more than almost any single real elevation swing
on this planet. Phase 1's own checklist item ("diffed pixel-for-pixel ... not just visually --
an exact `array_equal`/tolerance check") needs to actually inspect where those outlier pixels
land (a coastline/land-ocean BFS-fill boundary is the likely suspect, not confirmed here) before
picking a tolerance, rather than accepting a mean/p95-level number as sufficient.

**Node count and empty-fraction didn't grow between early- and late-game, contrary to the
write-up's own worry.** The write-up above flagged "an early-game world with large unclaimed
ocean regions" as a plausible pathological case for the fill step. Measured against 0 steps vs.
60 steps (100 kyr/step, ~6 My simulated) at `seed=0`: node count barely moved (130,587 ->
130,573) and empty-before-fill was effectively flat (35.0% -> 35.1%) -- plates tile the whole
globe by construction (Voronoi-based generation), so there's no growing "unclaimed" region over
time in this codebase's model, at least for this seed/density. Worth spot-checking a sparser
`node_density` and/or a sketch-based premade world with a deliberately uneven landmass before
treating the fill step's cost as settled for every world shape -- this run only ever saw one
node-density/seed combination.

**Aside -- two doc-drift findings, unrelated to the numbers above but worth flagging for
whoever picks up phase 1:**

- `hydrology._basin_spill_kernel`, cited both by the write-up above and by this doc's own
  "Why this is scoped as a project" paragraph as the precedent for "the same bit-exactness
  discipline" the wavefront-fill kernel should follow, no longer exists -- `hydrology.py`'s own
  current module docstring says it was removed because it could drift out of sync with
  `lakes.py`'s own, physically-correct spill hierarchy (`lakes.compute_spill_routing`). That's
  worth more than a shrug: it's a second instance of the exact failure mode phase 2's own
  hydrology cross-step semantics check is worried about (a derived resample diverging from its
  authoritative source), and whoever writes the real fill kernel should read that removal's
  history before using the old kernel as a model that isn't there anymore.
- This spike's first cut segfaulted (exit 139, no Python traceback) rather than raising, from a
  numba warm-up/precompile call that sliced `filled`/`values` to a small dummy length while
  still passing the full-size `neighbours`/`neighbour_valid` arrays -- an out-of-bounds read
  inside `nopython` code. Not a production bug (no production kernel exists yet), but a concrete
  footgun for phase 1: a kernel warm-up call needs an internally consistent dummy shape, never a
  slice of one array paired with another at full production size.

### Phase 1 landed (2026-09-14)

Implements `healpix_grid.scatter_node_indices` (HEALPix-pixel-center tie-break, via a single
`np.lexsort` rather than a per-pixel loop), a double-buffered `@njit` wavefront-fill kernel
(`_wavefront_fill_round`/`_wavefront_fill`, fixed lowest-neighbour-slot tie-break, raises rather
than ever returning an unfilled `-1`), and `NodePixelIndex` -- a `cKDTree.query()`-compatible
wrapper so every real `_node_cloud_and_tree` consumer (`_render_grid_arrays`, `_biome_fields`,
`_resource_fields`, and the elev-reason/crust-type/speckle views) needed zero changes. Gated by
a new `World.node_cloud_resample_mode` flag (`"kdtree"` default / `"healpix"`) -- backend/API-only
for now (`POST /worlds/{world_id}/controls`), no Controls-panel entry, since this is a proving-out flag, not
yet a user-facing tuning knob.

**Deviation from this checklist item's original text:** it named both
`render_image._node_cloud_and_tree` and `plates.cached_node_position_tree` as Phase 1's entry
points. Checking the latter's five real call shapes found three are flatly incompatible with a
HEALPix pixel-ownership index -- `hydrology._build_neighbor_graph`/`erosion.compute_slope`
both call `.query(..., k>1)` (self k-NN for a routing/slope graph) and
`erosion._earthquake_erosion_multiplier` calls `.query_ball_point` (a radius search) -- and the
remaining compatible, relevant caller (`climate._sample_elevation_and_crust`) was already this
document's own **Phase 2**, never Phase 1. So Phase 1 only touches
`render_image._node_cloud_and_tree`; `plates.cached_node_position_tree` is untouched, deferred
to Phase 2 alongside `climate._sample_elevation_and_crust`/`hydrology._nearest_hydro_node_idx`
as originally planned.

`_classify_terrain_relief`'s `query_ball_point` radius search (already out of scope per the
table above) still needs a real tree under `"healpix"` mode -- handled at its one call site in
`_render_grid_arrays`, which now builds a real `cKDTree` on demand (cached on the new
`World.node_kdtree_relief_cache`) only when the Elevation view's relief toggles are on, leaving
every other caller on the fast path.

**Numbers, measured on the real implementation** (not phase-0's throwaway script), same config
as phase-0's own spike (seed=0, node_density=climate_density=4.0, 4 steps, ~130.5K nodes,
nside=128/npix=196,608, 801x1601 render grid -- see `backend/stress_tests/test_healpix_
resample.py`):

- **Query speedup: ~8-9x** at steady state (already-built index/tree, 5 repeated trials) --
  notably better than phase-0's own ~2.9-3.8x, likely implementation/box-specific rather than a
  meaningful discrepancy (phase-0's own writeup already flagged single-box timing as noisy).
- **Scatter+fill rebuild cost: ~22-25ms** (5 repeated trials, includes the scatter/tie-break sort,
  not just the fill rounds), 3 rounds to close the gap to zero empty pixels -- comparable to,
  not cheaper than, a `cKDTree` build over the same node cloud (~20ms, per `_node_cloud_and_tree`'s
  own docstring), so the win is entirely on the query side, exactly as phase 0 predicted.
- **Accuracy vs. `cKDTree` ground truth, full 801x1601 render grid:** mean 53.5m, p95 256.9m,
  max 7048.2m -- squarely inside phase-0's own reported ranges (mean 34-81m, p95 124-390m, max
  4.2-8.1km), despite being a different (real, not throwaway) implementation.
- **Where the outliers actually land (phase-0 could only guess):** correlation between
  per-pixel disagreement and local elevation-gradient magnitude is **0.53**, and the worst
  disagreements concentrate in the highest-relief terrain, not randomly -- confirmed by direct
  measurement, not inferred. Coastlines are part of this (a dilated land/ocean boundary mask's
  mean disagreement there is ~10x the non-coastal mean: 435m vs. 44m in one measured run) since
  a land/ocean transition is by definition a steep one, but only explains a minority of large
  (>1km) disagreements on their own (~29% in one measured run) -- rugged interior terrain
  (mountain ridgelines, valley edges) drives the rest. So: high local relief generally, not
  "coastline specifically," is the real, confirmed explanation phase-0's writeup asked for.
- `hydrology`'s own one-step-behind `is_ocean`/`is_sea` semantics (this document's own
  "last-step/this-step" note above) are unaffected by Phase 1 -- `hydrology.py` isn't touched
  this phase at all (deferred to Phase 2 along with everything else hydrology-related).

### Phase 2 landed (2026-09-14)

Extends `World.node_cloud_resample_mode` to the two remaining call sites this checklist named:
`climate._sample_elevation_and_crust` and `hydrology._nearest_hydro_node_idx` (reached via
`sample_is_ocean`/`sample_is_sea`). No new user-facing surface -- still the same backend/API-only
flag Phase 1 introduced.

**`climate._sample_elevation_and_crust`.** Rather than each caller building its own
`NodePixelIndex`, `plates.cached_node_healpix_index(world, points)` was factored out of what was
Phase 1's private `render_image._healpix_node_index` -- the `"healpix"` analogue of
`cached_node_position_tree`, with the identical `World.node_healpix_grid_cache`/
`node_healpix_index_cache` split (grid keyed by `nside`, reused all game; per-step scatter+fill,
rebuilt every `step_world`). `render_image._node_cloud_and_tree` and `climate.
_sample_elevation_and_crust` now both call this one function, so whichever runs first this step
pays the scatter+fill and the other reuses it -- confirmed directly (not just by code reading):
calling `render_image._node_cloud_and_tree` then `climate._sample_elevation_and_crust`
back-to-back against the same step leaves `World.node_healpix_index_cache` at the exact same
object identity, i.e. climate's call didn't rebuild.

Because it's the literal same node cloud and the literal same `NodePixelIndex` as the render
path, climate's elevation accuracy against `cKDTree` (measured over the same 801x1601 full-
sphere grid, same `seed=0`/`node_density=4.0` world Phase 1 measured) comes out identical to
Phase 1's own numbers to one decimal place: **mean 53.5m, p95 256.9m, max 7048.2m**. `is_ocean`/
`is_sea` (both routed through `hydrology.sample_is_ocean`/`sample_is_sea`, same as before --
unaffected by this specific change since they resample a *different* node cloud, see below)
agreed >99% of the time.

**`hydrology._nearest_hydro_node_idx` / `sample_is_ocean` / `sample_is_sea` -- the accuracy gate
this checklist item was explicitly waiting on.** Unlike the climate/render pair above, this
resamples **last step's** cached `hydro.points` (`World.hydrology_cache`), not this step's live
node cloud -- a genuinely different, and smaller, point population, one step stale by design (see
this document's own "last-step/this-step" note). Given its own module-global cache placement
(`_LAST_OCEAN_TREE`, not on `World`, to avoid round-tripping a tree through every save/load), the
HEALPix path mirrors that exactly: two new module globals (`_LAST_OCEAN_HEALPIX_GRID`/
`_LAST_OCEAN_HEALPIX_INDEX`), same grid/index split, same identity-keyed "worst case is an extra
rebuild" safety. `_nearest_hydro_node_idx` now takes `resample_mode` and folds it into its
single-entry cache key so a mode flip mid-process can't serve a stale cross-mode hit.

**Measured directly, at the same real-world config as every number above:** overall `is_ocean`
disagreement between `"kdtree"` and `"healpix"` is small, **0.43%** of the full 801x1601 grid.
But split by a dilated/eroded coastal band the same way Phase 1's own outlier check does, the
picture the issue's text worried about is real, not a formality: **coastal-band mismatch is
16.1%**, against **0.03%** in the interior -- roughly a 500x concentration, and not a small
absolute number either. This is a materially worse agreement rate than Phase 1's own
render-path *elevation* outlier concentration (that one was about magnitude of a continuous
field skewing high near coastlines; this is a binary classification actually flipping for
roughly 1 in 6 coastal-band cells). The cause is the same double jump the issue's own text
called out before this was measured: (1) last-step's node cloud resampled through a *different*
scatter+fill population than this step's, so even a stationary coastline sees two independent
nearest-pixel-after-fill assignments, not one nearest-node lookup reused twice, and (2) exactly
at a land/ocean transition, "nearest filled HEALPix pixel" and "nearest node" are the two
operations most likely to pick different sides of the boundary. **Caveat for whoever picks up
Phase 4 (flipping the default):** this number, not Phase 1's elevation-outlier number, is the one
that should gate that decision for anything coastline-sensitive (lake/river mouth detection,
coastal climate effects) -- 16% coastal disagreement is well short of "no visible difference,"
even though the overall grid-wide number looks clean. Not investigated further here (out of
Phase 2's own scope, which was wiring the flag through and measuring it honestly, not tuning it
away) -- a smaller coastal `nside` relative to node density, or a tie-break rule aware of
`is_ocean` itself rather than pure nearest-center distance, are the two most likely levers if
this needs to shrink later.

Tests: `backend/stress_tests/test_healpix_resample.py` (real-scale accuracy/sharing checks
above) and `backend/unit_tests/test_plates.py`/`test_climate.py`/`test_hydrology.py`
(fast-suite equivalence checks for `cached_node_healpix_index` and the mode-aware hydrology
resample).

### Phase 3, closed as a no-op (2026-09-14)

No production code changed. This phase's own definition, set when the issue was scoped, was to
*leave* `world.distance_from_land_approx` and `render_image._classify_terrain_relief` on their
current `cKDTree` paths rather than migrate them -- so closing it out means confirming that
decision still holds, not writing a HEALPix version of either.

It does. Both were already ruled out above ("Two shapes that don't fit the scatter pattern at
all") for reasons specific to what each actually needs, not for lack of time: `distance_from_
land_approx` returns `land_kdtree_cache.query(points)`'s **distance**, not a nearest node's
attribute, so scatter+fill (a value-lookup operation) doesn't apply without a different
algorithm entirely (a multi-source BFS over `neighbours`/`neighbour_distance_m`, whose accuracy
over many hops is unverified); `_classify_terrain_relief` needs a variable-radius neighbour
*set* via `query_ball_point`, and HEALPix's fixed ring structure only approximates a real-world
radius, exactly (not approximately) the way `cKDTree`'s radius already does today. Phase 2's
measured numbers sharpen the case for leaving both alone rather than weaken it: the one shared-
infrastructure win phases 1-2 delivered (`cached_node_healpix_index`'s one-scatter-per-step
reuse) doesn't transfer to either function's different query shape, and phase 2's 16.1%
coastal-band `is_ocean` disagreement is a reminder that scatter+fill's accuracy cost concentrates
exactly at the coastlines `distance_from_land_approx` and terrain-relief classification care
about most -- more reason to keep both on the exact `cKDTree` semantics they have now, not less.

No new shared infrastructure, no new tests, no behavior change. See issue #133 for the checklist.

### Phase 4, in progress (2026-09-14): shrinking the coastal `is_ocean` gate before considering the default flip

Phase 4's own text says "consider flipping the default" once phases 1-2 are shipped and measured
-- but phase 2's own measurement (16.1% coastal-band `is_ocean` mismatch vs. 0.03% interior) is
exactly the number that write-up flagged as the thing that should gate this, "for anything
coastline-sensitive," rather than a formality to note and move past. So before touching
`World.node_cloud_resample_mode`'s default, this phase tried the first of the two levers phase
2 flagged as likely: a finer coastal HEALPix grid, on the theory that "nearest filled pixel"
converges toward "nearest node" as pixels shrink relative to internode spacing. (The second
lever -- an `is_ocean`-aware scatter tie-break instead of pure nearest-pixel-center distance --
is unimplemented; not needed once the first lever's numbers came in, see below.)

**Measured** (throwaway spike, same seed=0/node_density=4.0/4-step world every number in this
document since phase 0 has used), sweeping an nside multiplier applied only to `hydrology.
py`'s ocean grid (`_ocean_node_healpix_index`, not the shared render/climate grid -- this
migration's own architecture already keeps the two separate, since hydrology resamples a
different, one-step-stale node cloud):

| oversample | nside | npix | coastal mismatch | one-time grid build | per-`step_world` fill |
| --- | --- | --- | --- | --- | --- |
| 1x (today) | 128 | 196,608 | 16.1% | ~0.1s | ~24ms |
| 2x | 256 | 786,432 | 11.4% | ~0.5s | ~31ms |
| **4x (chosen)** | 512 | 3,145,728 | **7.2%** | ~3.2s | ~65-90ms |
| 8x | 1024 | 12,582,912 | 5.4% | ~67s | ~3.4s |

Diminishing returns past 4x, and 8x's cost stops being negligible on either axis: a 67-second
one-time `HealpixGrid.build()` (still paid once per node-count bracket, not every step, per this
migration's own grid/index cache split) and a 3.4-second-per-step fill would be a real tax
against `step_world`'s own ~4.3-4.8s measured wall time (a full-world, node_density=4.0 step,
same config as every number here) -- a ~70% step-time regression under "healpix" mode just from
this one lever, self-defeating for a change whose entire point was speed. 4x's own fill cost
(~65-90ms) is under 2% of that same step time, negligible by the same yardstick 1x already
cleared.

**Landed:** `hydrology._OCEAN_NSIDE_OVERSAMPLE = 4`, threaded through `healpix_grid.
nside_for_node_count`'s new `oversample` parameter (default 1, a no-op for every other caller --
`render_image`/`climate`'s shared grid via `plates.cached_node_healpix_index` is untouched,
since phase 1/2's own elevation-outlier numbers there were never the thing this gate is about).
Confirmed on the real implementation, not just the spike: `backend/stress_tests/
test_healpix_resample.py`'s coastal-band test now measures **7.17%** (down from 16.1%), bound
loosened to `< 0.15` (headroom above the measured value, same convention the original 16%
bound used, not tightened to "prove" accuracy).

**Still open: the default-flip decision itself.** 7.2% is real progress -- roughly a 55%
relative cut -- but it is not "no visible difference": still meaningfully more than 1 in 20
coastal cells flipping `is_ocean` under "healpix" mode, for exactly the boundary lake/river-
mouth detection and coastal climate effects phase 2's own caveat named. `World.
node_cloud_resample_mode` default is unchanged (`"kdtree"`) pending that call. Source spike not
committed (same convention every phase-0-style measurement in this document has followed) --
numbers above are reproducible via `backend/stress_tests/test_healpix_resample.py`'s existing
`test_hydrology_sample_is_ocean_healpix_and_kdtree_agree_with_coastal_band_measured` plus the
`_OCEAN_NSIDE_OVERSAMPLE` sweep described above.

## Issue #147 ("World stepping is slow"): full re-profile at 100 kyr/step, steps/frame=10 (2026-09-14)

**Measured:** commit `9cfb1af` (branch `feat/lake-hierarchy-diagnostics`, even with `main`;
two untracked/uncommitted files -- `backend/app/lake_hierarchy_diagnostics.py` and its test --
are unrelated in-progress work, not imported by anything in `app/__init__.py` or `main.py`, so
they run zero code on this path and don't affect the numbers below). A third, different box
from either prior section: `sysctl machdep.cpu.brand_string` reports **Apple A18 Pro**, 6
physical/6 logical cores, Darwin 25.6.0, Python 3.14.6, same backend `.venv`. Per-step and
per-render wall-clock is **not** comparable across boxes as an absolute number (this box is
markedly slower than either the 6-core-Apple-Silicon or 10-core-M4 boxes the sections above
used -- see the headline), but the internal breakdown -- which function eats which fraction of
a step -- is what this section leans on, same caveat the 2026-09-13 section already stated for
its own cross-box comparison.

Issue #147 itself is a single unadorned sentence ("World stepping is slow") with no repro
details attached, so this profile drives the exact settings requested for the redo rather than
inferring them: **Map View = "Elevation & Biome"**, **Projection = "Eckert IV"**,
**Resolution = "Standard"**, **step = 100,000 years**, **steps/frame = 10**.

**Inputs:** frontend source confirms the internal names/values these map to (`frontend/src/App.tsx`,
`frontend/src/AnimationModal.tsx`, `frontend/src/api.ts`) -- "Elevation & Biome" is `view=
"combined"` (`App.tsx:1166`, also the app's own default view); "Eckert IV" is `projection=
"eckert4"` (`App.tsx:1199`, also the default); "Standard" is the Detail dropdown's default
(`DETAIL_CHOICES`, `App.tsx:72-78`), `node_density=climate_density=4.0` (backend defaults,
`elevation_lines.DEFAULT_NODE_DENSITY`/`climate.DEFAULT_CLIMATE_DENSITY`); `step_years=100_000`
is `STEP_YEARS_OPTIONS[1]`, the frontend's own default (`App.tsx:51,279`); `steps_per_frame=10`
is `STEPS_PER_FRAME_OPTIONS[1]` in the Animation modal (`AnimationModal.tsx:10-11`, default is
1 -- so this is a deliberate, non-default choice the issue's redo asked for). Render dimensions
are the fixed `RENDER_WIDTH/RENDER_HEIGHT` constants (2200x1222, `App.tsx:46-50`), unaffected
by Detail. `fluid_density=2.0` (`DEFAULT_FLUID_DETAIL`) and `wind_model="diagnostic"`
(`World.wind_model`'s own default, `world.py:442` -- confirmed still true, `_advance_fluid_
dynamics` still a no-op unless `"cfd"`) are both untouched by anything this profile's settings
name. `World.node_cloud_resample_mode` is still `"kdtree"` (issue #133's default-flip is still
undecided, see above). `seed=0`: **130,587 nodes, 19 plates** -- identical to every prior
section's world (same seed/density), so node count isn't a confound here.

**Method:** a throwaway driver script (not committed, same convention every spike in this
document follows), three passes:
1. Two back-to-back real `render_image.stream_animation_mp4` calls (the same call `/worlds/{world_id}/
   animate` makes) at `num_frames=4`, i.e. 3 real "advance" frames of `steps_per_frame=10`
   real `step_world` calls each, for genuine end-to-end wall-clock at the requested cadence.
2. Isolated, unprofiled single-call timing (`step_world`/`render_png` called directly, no
   `cProfile` overhead) to get a clean per-call baseline.
3. A warmed 6-step / 4-render run under `cProfile`, `pstats` sorted by cumulative and by
   internal (`tottime`) time, for the hotspot breakdown.

### Headline: ~6.4s/step, ~4.1s/render on this box -- and steps/frame=10 makes rendering nearly disappear from the animation budget

| | |
| --- | --- |
| `step_world` (isolated, unprofiled, 3 calls) | **5.98s, 6.59s, 6.74s** -- mean 6.44s |
| `render_png` (isolated, unprofiled, warm, 2 calls) | **4.24s, 3.97s** -- mean 4.10s |
| First render (cold, right after `generate_world`) | 6.02s |
| One animation "frame" at `steps_per_frame=10` (10 steps + 1 render) | **60.0-72.8s** across 6 measured frames (two back-to-back 4-frame runs), mean **66.8s** |
| Full end-to-end run, `num_frames=4` (3 advance-frames) | run A: 221.5s wall (55.4s/frame incl. the cheap frame-0 render); run B: 188.8s wall (47.2s/frame) |

**The one number that actually answers "is world stepping slow":** at these exact settings, a
60-frame animation (the same frame count every prior section in this doc used for its own
end-to-end headline) advances `(60-1) x 10 x 100,000 = 59,000,000` simulated years and costs
roughly `59 x 66.8s ~= 3,940s`, **about 66 minutes of wall clock**, plus the first frame. That's
the concrete, reproducible shape of issue #147's one-line complaint.

**Why rendering barely matters at this specific cadence.** Every prior section in this document
profiled `steps_per_frame=1` (a fresh animation's own default), where rendering ran every
single step and made up ~40-60% of frame time (see the very first section's own "~40%
rendering, ~60% simulation step" split). At `steps_per_frame=10`, one render is amortized over
ten real steps: render is ~4.1s of a ~66.8s frame, **~6%** -- stepping is essentially the whole
budget. Concretely, this means every render-side optimization landed since the last profile
(the shared/cached k-d tree, `workers=` parallelism, the whole HEALPix resample migration) is
real and correct, but **invisible to a user animating at steps/frame=10** -- it was already a
minority of frame cost at steps/frame=1, and amortizing it over 10x more steps makes it round
to noise. Anyone picking up issue #147 with these settings in mind should spend zero further
effort on `render_image.py` and all of it on `step_world`.

### Simulation step -- ~6.4s/step unprofiled, ~7.1s/step under `cProfile` (6-step warmed run, 42.87s total)

| Hotspot | Cost/step (cumulative) | Note |
| --- | --- | --- |
| `lithosphere_plate.deform` (all 19 plates) | **~2.31s** (13.878s/6 steps) | own time only ~0.25s/step; children are `torque.gather_boundary_force_inputs` (~0.90s/step, 228 calls/6steps -- fix 4's per-plate cached-tree pattern still holding up, its own `tottime` stays low), `_grow_or_shrink_line_for_deform` (~0.42s/step, 11,149 calls/6steps), `_fill_corner_notch_frontier` (~0.41s/step, 102 calls/6steps -- unchanged from the 2026-09-13 section's own "~17/step" figure, so this call site's cost hasn't drifted) |
| `erosion.apply_erosion` | **~1.70s** (10.223s/6) | `climate.compute_climate` ~0.77s/step, `hydrology.compute_hydrology` ~0.36s/step, `lakes.build_lake_hierarchy` ~0.13s/step, plus `compute_slope`/erosion's own per-node work not separately broken out this pass |
| `faults.update_faults` | **~1.16s** (6.972s/6) | `generate_boundary_faults` ~0.39s/step; `_apply_plate_fault_relief` ~0.26s/step; `fault_tangent_components` (own time, not a child of the two lines above) ~0.23s/step over ~158 calls/step; `_maybe_spawn_faults` ~0.19s/step; `_generate_earthquakes` ~0.19s/step; **`_apply_plate_fault_shear` ~0.13s/step (114 calls/6steps = 19/step, one per plate)** -- see "new since last profile" below, this function didn't exist at the last profile |
| `eustasy.update_sea_level` | **~0.77s** (4.642s/6) | new hotspot, not broken down at either prior profile -- see below |
| `lithosphere_plate.shift` + `torque.shift_plate` | **~0.88s** (5.265s/6) | unchanged in shape from prior profiles |
| `plates.compute_node_overlap` (`merge_split.py`) | ~0.07s/step | still its own fresh `cKDTree` every step, per the 2026-09-13 section's own item-1 writeup (deliberately excluded from that fix on correctness-timing grounds, not forgotten) |
| gap-fill (`gap_fill_frontier.fill_gap_by_growing_plates`) | ~0.24s/step *amortized*, but only runs 1 step in every 4 (`gaps.GAP_FILL_INTERVAL_STEPS=4`) | a real gap-fill step costs ~1.45s more than a plain one, not spread evenly |
| continental re-lattice (`merge_split.py`, `RELATTICE_INTERVAL_STEPS=20`) | not captured this pass | runs only 1 step in 20; a 6-step profiling window can't land on it -- flagged, not measured, see caveats below |
| `{method 'join' of '_thread._ThreadHandle'}` | 21.37s cumulative / 9,000 calls across the 6 steps | **not real serial cost** -- the same "overlapped `workers=-1` scipy thread-pool joins" artifact the 2026-09-13 section already flagged and excluded from its own headline; ~1,500 joins/step matches how many parallel k-d tree queries this codebase now runs per step |

### New since either prior profile: two real hotspots this specific pass is the first to measure

**1. `eustasy._seeded_connected_mask`'s per-step bisection -- ~0.77s/step, ~11-12% of total step time.**
`eustasy.update_sea_level` -> `_solve_sea_level_connected` bisects for the sea level matching
the world's conserved water budget (`docs/profiling.md` never profiled this before; the
2026-09-13 section's own text calls the underlying connectivity fix "landed after" that
profile, but didn't break it down). The bisection ran **~28-29 iterations/step** in this
profiled run (171 calls / 6 steps), well under its `_SOLVE_MAX_ITERS=80` cap but still a lot:
every iteration calls `_ocean_connected_mask` -> `_seeded_connected_mask`, which builds a fresh
`scipy.sparse.coo_matrix` over the below-candidate-sea-level edges of the full ~131K-node,
k=9 neighbour graph and runs `scipy.sparse.csgraph.connected_components` on it --
**one full sparse-graph connectivity solve per bisection iteration, every step.**
`_seeded_connected_mask`'s own `tottime` (excluding the `coo_matrix`/`connected_components`
machinery it calls) is already 0.213s/step on its own; the `coo_tocsr`/`csr_sort_indices`/
`csr_tocsc` scipy internals visible lower in the `tottime` table (0.91-1.09s combined across
196 calls/6 steps) are the rest. This is architecturally sound -- bisection is the correct way
to invert a monotonic function, and the docstring's own math argument for why "seeded" rather
than "largest wins" connectivity is required for correctness is solid -- but nothing here caches
or amortizes across iterations: each of the ~29 iterations rebuilds the sparse graph from
scratch against the same fixed neighbour topology, only the candidate sea level (hence which
edges are "both endpoints below the candidate") changes. A candidate fix in the same spirit as
this doc's own greedy-union-find or watershed precedents (fixes 7/section-"11 above"): thread
the graph structure (`rows`/`cols`, i.e. `neighbor_idx` unrolled) through once and reuse it
across bisection iterations, only recomputing which edges currently qualify as "both endpoints
below `mid`" and re-running `connected_components` on the filtered subset -- or replace the
per-iteration `scipy.sparse.csgraph` round-trip with a numba union-find over the same
edge list (same shape of win the basin-spill kernel already proved out). Not attempted here --
this pass is measurement only.

**2. `faults._apply_plate_fault_shear` -- ~0.13s/step, new since the 2026-09-13 profile.**
Landed in the most recent commit on this branch (`9cfb1af`, "shear the node field across
active strike-slip faults," issue #125 item 2) -- entirely absent from every prior profiling
section because the code didn't exist yet. Builds one `cKDTree(own_points)` per plate per step
(`faults.py:1336`) immediately followed by `_apply_plate_fault_relief` building a **second,
separate** `cKDTree` over the exact same `own_points` array one function call later
(`faults.py:1406`) -- the two functions are called back-to-back from the same `update_faults`
loop (`for plate in world.plates: _apply_plate_fault_shear(...); _apply_plate_fault_relief
(...)`, `faults.py:679-681`) and neither reuses the other's tree. This is the identical
redundant-construction shape the 2026-09-13 section's own "New since the last profile:
redundant per-step tree construction" finding described for `climate`/`hydrology`/`erosion`/
`plates`/`faults` (that finding predates this specific pair, which is new code) -- same fix
shape would apply: build one `cKDTree(own_points)` per plate per step and pass it to both
functions, since nothing between the two calls changes `own_points`. Measured cost of the
redundant half: a `~7,000`-node-per-plate tree build is cheap in isolation (single-digit ms,
per the 2026-09-13 section's own per-tree numbers), so this alone is not the ~0.13s/step figure
above -- most of `_apply_plate_fault_shear`'s own cost is the per-fault `query_ball_point` +
brute-force nearest-trace-point distance matrix + the `tree.query(upstream, workers=...)`
semi-Lagrangian sample, all real work its docstring's own algorithm requires. Flagged for
completeness, not a large win on its own.

**Aside -- `fault_tangent_components` re-scans every active fault on every call.**
Not new this profile (the function predates this section), but its `tottime` (0.953s across
948 calls, i.e. ~0.16ms/call, ~0.23s/step total, own time only) shows up prominently enough to
flag: every call rebuilds `[f for f in _all_faults(world) if f.plate_id == plate.plate_id and
f.active and len(f.local_phi) >= 2]` (`faults.py:1266`) from scratch, an O(total active faults)
Python-level filter, called from a per-node rift-stretch hot path in `lithosphere_plate.py`
(~158 calls/step at this world's fault count). A per-plate cached "active strike-slip faults"
list, invalidated the same way `update_faults` already invalidates its own per-step state,
would turn this into an O(1) lookup per call -- small (a few tens of ms/step at this fault
count), but free once measured, and would grow if a world accumulates many more faults over a
longer run than this profile's 6 steps covered.

### Rendering -- ~2.9-4.1s/frame (small in absolute terms, and now a small fraction of total frame time at this cadence)

| Hotspot | Cost/frame | Note |
| --- | --- | --- |
| `biomes.smooth_biome_field_blend` -> `classify_biomes_soft` -> `classify_koppen_soft` -> `_soft_lt` | **~1.73s** (6.913s/4 calls, profiled) | the single largest render-path cost measured this pass -- and new information, not a regression: "blend biome boundaries instead of snapping hard between classes" landed 2026-09-04 (commit `aebb76c`), *after* the 2026-09-01 profile (which measured the old hard-classify `biomes.smooth_biome_field` at ~80ms inside `compute_climate`, a different, smaller call) and the 2026-09-13 profile never re-ran a full render hotspot breakdown (it was scoped to k-d tree construction/query only). This is the first profiling pass to actually measure the soft-blend feature's render cost, and it's substantial: `_soft_lt`'s own `tottime` alone is 2.220s across 144 calls (36/frame) |
| `render_image._biome_fields` (node-cloud resample, `"kdtree"` mode) | ~0.42s (1.695s/4) | down from the 2026-09-01 profile's ~0.53-1.30s range -- the shared/cached-tree and `workers=` fixes (items 6, and 2026-09-13's phase 1-2 HEALPix work sitting alongside it on the `"kdtree"` path too) are holding up |
| PNG encode (`_encode_image`) | ~0.11s (0.455s/4) | unchanged in shape from prior profiles |
| `_draw_rivers` | ~0.11s (0.440s/4) | not separately profiled before |
| Everything else (coastline, legend, blur, `_fill_rects`) | small, each well under 0.1s/frame | consistent with fixes 2/3/6 above still holding |

Net: rendering's internal shape has shifted since the last full render breakdown (2026-09-01)
-- the k-d tree query that used to dominate is now a minor cost, and biome soft-blending (a
feature added afterward, for visual quality, not measured until now) has taken its place as
the largest single render-path line item. In absolute terms this is still only ~4.1s of a
~66.8s frame at this profile's `steps_per_frame=10`, so it's flagged for completeness rather
than urgency -- see the headline above for why rendering isn't where effort should go for this
specific issue.

### Caveats on this pass

- **Two periodic maintenance passes weren't captured.** `merge_split.py`'s continental
  re-lattice (`RELATTICE_INTERVAL_STEPS=20`) and, within the window this profile did capture,
  gap-fill (`GAP_FILL_INTERVAL_STEPS=4`) both run on a fixed step cadence rather than every
  step. The 6-step `cProfile` window landed on one gap-fill step (contributing the ~1.45s
  `fill_gap_by_growing_plates` line above) but no re-lattice step; the end-to-end 30-step
  `stream_animation_mp4` runs above did cross a `steps_taken % 20 == 0` boundary (twice, once
  per run) without an obvious per-frame spike in the raw per-frame timings, but re-lattice's
  own cost was never isolated the way gap-fill's was here -- worth a dedicated, longer profiled
  window (>=20 steps) if re-lattice cost specifically becomes a question.
- **Box-to-box comparison is qualitative only.** This box's raw step/render times are roughly
  2-2.7x the 2026-09-13 section's 10-core M4 numbers for the same settings-shape (step
  2.9-3.1s there vs. ~6.4s here; render ~1.5s there vs. ~4.1s here) -- plausibly explained by
  fewer cores (6 vs. 10) feeding every `workers=-1` parallel k-d tree query and general
  per-core throughput, not by anything code-side, but this pass didn't control for that (no
  same-box before/after available). Treat the hotspot *proportions* in the tables above as the
  trustworthy output of this profile, not the absolute seconds, if comparing against either
  prior section.
- Uncommitted work on this branch (`lake_hierarchy_diagnostics.py` and its test) is confirmed
  unreferenced by any import in `app/__init__.py`/`main.py`/`world.py`, so it contributes zero
  cost to any number above.

### Suggested next steps

1. **`eustasy._seeded_connected_mask`'s per-bisection-iteration sparse-graph rebuild** is the
   single largest *newly identified* hotspot (~0.77s/step, ~11-12% of total) with no cache or
   amortization today -- the most promising target this pass surfaced. A numba union-find over
   a once-built edge list (same shape as the basin-spill/wavefront-fill kernels this doc's
   history already proved out) is the natural next design, but wasn't attempted here.
2. **Share one `cKDTree(own_points)` between `_apply_plate_fault_shear` and
   `_apply_plate_fault_relief`** -- small (~single-digit ms/step) but mechanical and free, same
   proof-of-pattern as the 2026-09-13 section's own item 1.
3. **Cache `fault_tangent_components`'s per-plate active-strike-slip-fault list** instead of
   re-filtering `_all_faults(world)` on every one of its ~158 calls/step -- small today, grows
   with fault count over a longer run.
4. Re-run this same profile with a >=20-step warmed `cProfile` window specifically to isolate
   continental re-lattice's own per-occurrence cost, which this pass could only flag, not
   measure.
5. Rendering is not a target for this specific issue/settings combination -- see the headline's
   "why rendering barely matters" note. Any future render-path work (e.g. investigating
   `_soft_lt`'s cost if biome-view-only performance becomes its own issue) should be scoped and
   profiled separately from stepping.
