# Issue 1043: Rust flow tracing and CFD kernels

## Atmospheric step check

The Numba implementation on `origin/main` (`f72aa7ef`) and the Rust implementation were
measured on the same 16 GB Apple Silicon machine, in separate worktrees and sequentially.
Both generated seed 1043 with six plates, node and climate density 0.5 and fluid density 1.0.
After one warm-up day, three consecutive one-day `step_atmosphere_cfd` calls were timed.
No other heavy runs were reported by the compute-budget check before either measurement.
This is a small warm-run microbenchmark, not a full-world replay; the samples include the
Python-to-Rust bridge and terrain-forcing setup.

| Implementation | One-day samples (s) | Median (s) |
| --- | --- | --- |
| Numba, `origin/main` | 0.2250, 0.2202, 0.2504 | 0.2250 |
| Rust, compact neighbor lists | 0.2135, 0.2116, 0.2146 | 0.2135 |

The Rust median is about 5% lower for this case; three samples on a shared machine do not
establish a general speedup. The unit comparison checks one day against Numba with a
relative tolerance of `2e-5` and absolute tolerance of `1e-5` for the four state arrays.
It is numerical parity at that tolerance, not bit-for-bit equality. Multi-step boundedness
checks exercise the native solver independently.

## Review follow-up

Rust operation selection now uses shared string names (`gradient`, `laplacian`,
`divergence`, `noise`, and the regular-grid operation names); both f32 and f64 HEALPix
entry points validate the same names. Unknown names raise `ValueError` instead of silently
selecting a different operation based on dtype.

The regular-grid Rust entry point accepts float64. A 180 × 360 float32 Laplacian timing
measured a 0.143 ms median on the Rust wrapper versus 0.106 ms on the `origin/main`
Numba baseline. Float32 regular-grid dispatch therefore remains on Numba, avoiding a
full-grid widen-and-narrow copy and this measured slowdown. The Rust regular-grid kernels
remain available for float64 fields. A direct float32 Rust entry point is still needed
before those production solver calls can move to Rust without conversion.

Atmospheric replay records include the selected CFD backend (`rust` or `numba`) and refuse
to compare a record under a different backend. Earlier sidecars lack this field and remain
readable, but cannot establish which backend produced their result. The existing replay
fingerprint still captures world state; backend provenance is recorded separately.

## Flow-arrow check

On the same machine and baseline, a 180 × 360 eastward field with a rectangular invalid
coastal region produced 107 arrows in both implementations. After one warm-up, three
full `trace_flow_arrows` calls took 0.05409, 0.05379, and 0.05375 s on Numba (median
0.05379 s), and 0.05338, 0.05253, and 0.05231 s on Rust (median 0.05253 s). This is
one synthetic field, not a general rendering benchmark. Unit tests compare the Rust and
Python traces for eastward and curved flow, with and without a coastline.

## Plate-boundary refinement and HEALPix wavefront fill

`plate_partition._refine` and `_is_simple` ran under Numba with no other implementation, and
world generation called them on every cratons-first layout. `refine_boundaries_rs` now runs
the same sweeps in Rust. It adds the same values in the same order, so labels and every J in
the refinement history are bit-identical to the Numba kernel. `test_plate_partition.py`
checks this for seeds 1–3. One difference in control flow: the Rust kernel skips a point
whose edge neighbours all share its plate before summing link costs. Such a point has no
move, and the sums for the points that remain are unchanged. The Numba kernel remains the
fallback when Rust is unavailable or disabled.

`healpix_grid._wavefront_fill_round` is now NumPy, with no Numba. It fills pending pixels
one neighbour slot at a time in ascending slot order, which gives the lowest filled slot
precedence, as the Numba loop did. A Rust version that rebuilt the `(npix, 8)` neighbour
table on each call took 10.6 ms against 0.38 ms for Numba at 196,608 pixels, so it was dropped.

Both were measured on an Apple M4 with 16 GB, warmed, best and median of 20 calls each.
The refinement timings cover the kernel only. The 0.8 ms of link-cost and J setup in
`refine_boundaries` is the same on both paths.

| Workload | Numba median (ms) | New median (ms) | Output |
| --- | ---: | ---: | --- |
| Refinement, seed 1, 32,856 points, 20 sweeps (Rust) | 2.38 | 2.32 | identical |
| Refinement, seed 2 (Rust) | 2.42 | 2.28 | identical |
| Refinement, seed 3 (Rust) | 2.41 | 2.29 | identical |
| Wavefront fill, 40,000 nodes, 49,152 pixels (NumPy) | 0.17 | 0.35 | identical |
| Wavefront fill, 160,000 nodes, 196,608 pixels (NumPy) | 0.38 | 1.42 | identical |

The NumPy fill costs about 1 ms more per node-pixel index build at the larger size.
Refinement runs once per generated world, and the fill once per index build.

## Copies at the Python–Rust boundary

To test whether array type and layout mismatches cost real time, a census wrapped
`np.ascontiguousarray`, `np.asarray`, `np.array` and `np.require` in the 19 modules that call
`mantle_bloom_rust`. It counted every call that returned a new buffer and timed every Rust
function. The run generated seed 1 at default densities (31,639 nodes, 14 plates, diagnostic
wind), took one warm-up step, measured three 100,000-year steps, then made one cold 1100 × 611
combined render. Peak RSS was 0.8 GB. Another agent's young-world run overlapped it, so
the times are indicative; the counts and bytes are not affected.

| Workload | Wall time | Copies at the boundary | Inside Rust |
| --- | ---: | ---: | ---: |
| Step (mean of 3) | 2.82 s | 1.3 ms, 36 MB | 1.66 s |
| Combined render | 0.69 s | 0.2 ms, 10 MB | 0.67 s |

The largest copy sites were `_lakes_rust.lake_components` (0.37 ms per step) and the
`SpatialIndex` constructor's deliberate owned copy (0.36 ms over 125 indexes per step).
Copies made inside Rust (`to_vec` and index-width conversions in constructors) are not
counted here. They copy the same arrays, so they cost the same order of time.

At this world size, matching dtypes and layouts end to end would save about a millisecond per
step. It is worth doing only where it removes code, not for speed. Of the Rust ports dropped
or limited for performance:

- The float32 regular-grid kernels left on Numba in #1067 have no production caller. Only
  `coriolis_parameter` from `fluid_dynamics.py` is used outside tests, so those Numba
  kernels can be retired without a port.
- A Rust wavefront fill would save at most the ~1 ms per index build that the NumPy fill
  costs over Numba.
- The `MarchGraph` topology cache (#1062) failed on a 27% hit rate, not on copying.
- The #1057 nucleus-eligibility and brute-force seed kernels lost to BLAS and `cKDTree` on
  algorithm. Seed assignment later moved to a Rust k-d tree.

### Mature saves

The same census ran on four mature saves, each loaded, with one warm-up and three measured
100,000-year steps under diagnostic wind, then one cold combined render. Another agent's
replay overlapped every run.

| Save | Nodes | Plates | Step | Copies per step | Inside Rust | Render | Copies per render | Peak RSS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| seed 465273501, 163.4 Myr | 131,379 | 19 | 14.82 s | 7.6 ms, 183 MB | 9.81 s | 0.85 s | 1.2 ms, 51 MB | 1.84 GB |
| seed 605729497, 133.5 Myr | 131,028 | 9 | 13.29 s | 6.5 ms, 157 MB | 9.03 s | 0.85 s | 4.1 ms, 231 MB | 1.71 GB |
| seed 177324420, 479.6 Myr | 131,428 | 2 | 2.12 s | 5.5 ms, 132 MB | 0.24 s | 0.87 s | 1.6 ms, 89 MB | 1.51 GB |
| seed 997271774, 87.4 Myr | 132,253 | 21 | 12.14 s | 7.0 ms, 163 MB | 8.49 s | 0.85 s | 1.7 ms, 80 MB | 1.40 GB |

Boundary copies stay at 0.05–0.26% of a step on worlds four times the young world's node
count. The largest render cost is `_render_rust.spill_path`: on every lake's spill path it
widens the same int32 adjacency to int64. That reaches 24 calls and 202 MB per render on seed
605729497, but only 3.5 ms. Widening once where the adjacency is cached would remove it.

Under the default `node_cloud_resample_mode="kdtree"`, no step built a node-pixel index, so
the NumPy wavefront fill costs nothing per step by default. On each save's own node cloud
(about 131,000 nodes, 196,608 pixels, one round) it matched the Numba kernel exactly. It took
0.64–0.73 ms against Numba's 0.20–0.24 ms.

### Neighbour tables built as contiguous int64

Most of those per-call copies came from two tables. `hydrology._build_neighbor_graph`
returned `neighbor_idx[:, 1:]`, an int64 view with a stride of nine columns. Each Rust
wrapper (`lake_components`, `lake_hierarchy_events`, `flow_direction`,
`connected_ocean_mask`, `solve_sea_level_connected`, `build_march_graph`) copied it to make it
contiguous. `_undirected_neighbours` returned scipy's int32 CSR, which `spill_path` widened on
every lake. Both are now built as contiguous int64 once, the type the Rust entry points
declare, so the wrappers' `np.ascontiguousarray(..., dtype=np.int64)` returns the same array.

The scipy CSR from `ice_sheet.symmetric_graph` stays int32: `dijkstra` and
`connected_components` also read it, and scipy's graph routines work in int32. It is widened
once per glacier march when `build_march_graph` makes the Rust graph.

An exact A/B in one process on the seed 997271774 save (87.4 Myr) used the old tables in one
arm and the new tables in the other, with two 100,000-year steps and a combined render each.
All 40 hydrology arrays, sea level and the PNG bytes were identical. Peak RSS was 1.4 GB.
