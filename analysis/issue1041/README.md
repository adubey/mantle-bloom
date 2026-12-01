# Issue #1041 — Hydrology Routing Benchmark

## Pre-registration

**Question:** Does the Rust flow-direction kernel improve the hydrology routing workload without changing flow targets or spill masks?

- **Control:** detached baseline worktree at `334e1eeb` (the fetched `origin/main` used when this task-specific baseline was created; current `origin/main` is `d332eadd`, whose intervening commits do not change simulation code).
- **Candidate:** `codex/issue-1041-biome-kernels` at the rebased implementation commit recorded with the results below.
- **Young case:** seed 0, density 4/4/2, diagnostic wind, one warmup and three measured steps.
- **Mature case:** `mantle-bloom-seed47235302-67900000y.bloom` (67.9 Myr), diagnostic wind, one warmup and three measured steps.
- **Primary metrics:** mean step wall time and the combined `Ordering the flow network` plus `Routing flow downstream` phase times; peak RSS is secondary. Compare each case on the same machine with identical inputs, running arms sequentially.
- **Expected direction:** lower flow-routing time and no material increase in total step time. Treat a total-step change below 2% as inconclusive given three-step sampling and simulation variance. A routing-phase decrease of at least 10% is the threshold for calling this slice a measurable speedup.
- **Parity invariant:** exact flow-target arrays and `should_spill` masks; a saved-world replay must preserve the existing output/ledger tolerances before claiming end-to-end parity.

The earlier exploratory young baseline run on `334e1eeb` is retained in the local scratch outputs; the registered baseline and candidate runs below are the comparison used for claims.

## Registered Benchmark Results

The comparison ran sequentially on the same 16 GB Apple Silicon host, with no other tracked
heavy run active. `profile_phases.py` used one warmup and three measured steps per run. Young
profiles use seed 0 at density 4/4/2; mature profiles load the named 67.9 Myr save. Both used
diagnostic wind. Peak RSS is `/usr/bin/time -l` maximum resident set size.

| Case | Baseline total step | Candidate total step | Baseline routing + order | Candidate routing + order | Peak RSS baseline → candidate |
|---|---:|---:|---:|---:|---:|
| Young, one registered run | 14.263 s | 14.276 s | 1.711 s | 1.717 s | 1,051 → 941 MB |
| Mature, run 1 | 16.757 s | 15.966 s | 2.031 s | 1.833 s | 979 → 1,007 MB |
| Mature, replicate | 13.925 s | 13.984 s | 1.463 s | 1.499 s | 1,076 → 1,045 MB |
| Mature, mean of two runs | 15.341 s | 14.975 s | 1.747 s | 1.666 s | 1,027 → 1,026 MB mean |

The mature routing/order phase mean fell **4.6%**, below the preregistered 10% threshold for
calling a subsystem speedup. The young routing/order phase was unchanged (+0.4%). Mature total
step time fell 2.4% across two runs, but individual runs varied by about 2.8 seconds, so that
difference is inconclusive. Peak RSS was effectively unchanged across the mature runs; the
young single-run reduction is not replicated and should not be treated as an established memory
saving.

A `cProfile` pass measured `_compute_flow_direction` and its Python bridge at about 20.4 ms →
4.6 ms per call in the young case and 22.6 ms → 5.5 ms per call in the mature case (about
4.0–4.2x faster). This kernel is called three times per measured step. Its local improvement
is real in the profile, but the full routing phase remains dominated by Python routing and DAG
ordering, outside this PR's current port.

**Decision:** the isolated flow-direction kernel is faster, but the registered whole-routing
metric did not reach its 10% threshold. Treat the current change as a small kernel-level
improvement; do not claim a material step-time or peak-RSS win. The next routing slice should
port `_routing_order` and `route_downstream` to address the remaining measured cost.

Reproduce with `bin/debug/profile_phases.py` (`--seed 0` for young; `--load <local-save>` for
mature), `--scenarios step --steps 3 --warmup 1 --wind-model diagnostic --cprofile <scratch.prof>
--json <scratch.json>`, wrapped in `/usr/bin/time -l`. Control commit: `334e1eeb`; candidate
commit: `934dbd94`. The control worktree predates current `origin/main` (`d332eadd`) only by
non-simulation RFC closeout commits. Scratch profiles and full run output are not checked in.

## Glacier-march glue and `ice_step.rs` profiling (item 5)

**Question:** Where does the glacier march's remaining time go — Python glue around
`mantle_bloom_rust.step_ice`, the sea-level re-solve, or inside the Rust kernel — and what
exact-parity optimization does that support? Principle #2 (keep the planet moving at a
useful pace); parity invariant is bit-identical march output (the existing Rust-vs-Python
`test_glacier_rust.py` / `test_ice_sheet.py` parity tests are the check).

**Method:** `bin/debug/profile_phases.py --seed 0 --scenarios step --steps 3 --warmup 1
--wind-model diagnostic` (young Density-4 world, 124,046 nodes), plus per-section Rust
timing gated on `MANTLE_BLOOM_ICE_PROFILE=1` (new in this change; prints setup / components /
signed-distance / domain-build / solve+scatter per `step_ice` call to stderr). Baseline arm
is `origin/main` (`069d1d38`) measured in the same worktree by stashing the change; arms ran
sequentially on a shared 16 GB host, so total-step wall times are noisy and phase times are
the primary metric.

**Baseline findings (per step, mean of 3):**

| Phase | Baseline | Notes |
|---|---:|---|
| `Solving march ice` (238 substeps) | 7.56 s | of which Rust `step_ice` 7.40 s (28 ms/call) |
| `Re-solving march sea level` (237 re-solves) | 1.37 s | Rust `connected_ocean_mask` 0.89 s, Rust sea-level solve 0.37 s, Python glue the rest |
| Inside one `step_ice` call (~28 ms) | — | signed distance 8.8 ms, domain build 8.3 ms, plastic solve+scatter 7.9 ms, setup 1.5 ms, components/seed scan 1.2 ms |

Domains average ~93k nodes over ~2 plastic bodies per call, rebuilt from scratch every
substep. A cross-substep topology cache on `MarchGraph` was tried and reverted: domain
membership churns between substeps (27% hit rate over 927 body builds), and the snapshot
compares plus cache-entry cloning cost more than the gathers they saved (domain build
8.3 → 10.2 ms/call). The sea-level re-solve count and the Dijkstra reach are `MarchCost`
owner decisions (production `trend-1k` re-solves every substep); not changed here.

**Change:** chunked parallel gathers in `plastic::build_local_domain` for domains at or
above 4,096 nodes (one rayon task per 2,048-node block, concatenated in node order; the
direct single-pass serial gather is kept below the threshold), a lazy per-body
`touches_out` seed scan in `step_ice` (only all-positive bodies read it, so it runs over
their own nodes instead of the whole cloud), both bit-identical to the serial builds, plus
the gated `MANTLE_BLOOM_ICE_PROFILE=1` section timing. A Rust test
(`parallel_domain_build_matches_serial_above_threshold`, 5,002-node domain with a partial
last block, wall edges and optional fields) compares the serial and parallel domain builds
field by field. These incorporate the PR #1062 peer-review fixes (antigravity + codex).

**Results (same profile, candidate vs baseline):**

| Phase | Baseline | Candidate | Delta |
|---|---:|---:|---:|
| `Solving march ice` | 7.56 s | 6.76 s | −10.6% |
| `Marching glaciers` (Rust `step_ice`) | 7.40 s | 6.62 s | −10.6% |
| `Re-solving march sea level` | 1.37 s | 1.33 s | — (noise) |
| Mean total step | 13.43 s | 12.16 s | noisy, shared host |

Per-call section means: components/seed scan 1.21 → 0.40 ms (lazy `touches_out`);
domain build unchanged within noise (the gathers are memory-bandwidth bound, so chunking
alone does not move them). Parity: `cargo test` 25 passed; `test_glacier_rust.py` + `test_ice_sheet.py` 56 passed,
including the Rust-vs-Python step-ice parity tests (the march calls `step_ice` repeatedly
on one graph, so the parallel gathers are exercised across substeps).

**Next levers, in measured order:** (1) the signed-distance Dijkstra (8.8 ms/call) — needs a
warm-start/bounded variant, which changes results and is an owner/`MarchCost` decision;
(2) domain-build gathers (8.3 ms/call) — needs partial topology reuse keyed on the stable
subset of a body's nodes, not whole-domain identity; (3) the per-substep
`connected_ocean_mask` (3.7 ms/call) inside the sea-level re-solve.

### Mature world and peak RSS (item 5 follow-up)

The young-world result above has no mature-world or peak-RSS arm, which the issue's
acceptance check asks for. This run fills that gap.

**Method:** baseline `069d1d38` (the merge base of PR #1062) and candidate `f7955d3b` (the
PR head; `main` merged it with no other changes), each in its own detached worktree with its
own Rust build. `bin/debug/profile_phases.py --load
mantle-bloom-seed47235302-67900000y.bloom --scenarios step --steps 3 --warmup 1
--wind-model diagnostic` (67.9 Myr, 125,497 nodes) under `/usr/bin/time -l`. Arms ran in
the order baseline, candidate, baseline, candidate; `bin/compute_budget.py check` showed no
other run at the start of each arm. 16 GB / 10-core Apple Silicon, 2026-11-30.

| Per step, mean of 3 steps | Baseline (run 1 / run 2) | Candidate (run 1 / run 2) | Change of means |
|---|---:|---:|---:|
| `Solving march ice` (232 substeps) | 5.64 / 5.77 s | 5.34 / 5.40 s | **−5.9%** |
| `Marching glaciers` (Rust `step_ice`) | 5.50 / 5.63 s | 5.21 / 5.26 s | **−6.0%** (24.0 → 22.6 ms/call) |
| `Re-solving march sea level` | 1.19 / 1.22 s | 1.21 / 1.23 s | no change |
| Total step | 10.92 / 11.23 s | 10.71 / 10.79 s | −3.0% |
| Peak RSS (MB, 10⁶ bytes) | 1,158 / 1,106 | 1,166 / 1,144 | +2%, within run spread |
| Process CPU, user / sys | 68.9 / 5.0, 68.6 / 4.8 s | 73.4 / 10.0, 72.6 / 9.9 s | user +6%, sys ×2 |

Each candidate run's march phase was faster than both baseline runs. The mature gain is
about half the young one (−10.6%) because a mature `step_ice` call is cheaper (24 ms
against 28 ms), leaving less domain-build and seed-scan time to save. The parallel gathers
cost more CPU than they save in wall time (sys time doubles), so on a host already running
other simulations the wall-clock gain may shrink. Peak memory does not change. Per-section
Rust timing (`MANTLE_BLOOM_ICE_PROFILE=1`) was not run, because the baseline lacks it.

## Biomes (item 1): step and render profiles

**Question:** what did the Rust biome port (#1039, PR #1044) change in `profile_phases.py`
step time, render time and peak RSS, on a young and a mature world? PR #1044 measured
render benchmarks (`bin/debug/bench_render_rust.py`) but not step profiles.

**Method:** baseline `b589b8e9` (merge base of PR #1044) and candidate `39977372` (its merge
commit), in detached worktrees with their own Rust builds. `profile_phases.py
--scenarios render,step --steps 3 --warmup 1 --wind-model diagnostic`, young `--seed 0`
(density 4/4/2) and mature `--load mantle-bloom-seed47235302-67900000y.bloom` (67.9 Myr),
under `/usr/bin/time -l`. Arms alternated baseline, candidate, baseline, candidate per
world, each started with no other run listed by `bin/compute_budget.py check`. 16 GB /
10-core Apple Silicon, 2026-11-30. Values are "run 1 / run 2".

The step-path biome and total-step rows come from a separate step-only run (one per arm per world, same
settings) with two extra `PHASES` hooks, not committed:
`climate:classify_surface_biomes` and `climate:_vegetation_transpiration_source`.

**Instrumentation trap:** do not hook functions inside `hydroclimate/biomes.py`.
`biomes._can_use_rust_biomes` takes the Rust path only while `classify_biomes`,
`classify_koppen`, `grid_continentality` and the other classifier functions are the
module's original objects, so a profiler wrapper on any of them silently sends
`smooth_biome_field` to the Python fallback. A first pass that hooked `classify_biomes`
and `grid_continentality` measured that fallback in the candidate (−10 ms/step instead of
−25 ms); its step-path numbers were discarded. Its render and RSS numbers stand, because
the render goes through `render_biome_or_combined` without that guard (the Python
`_classify_biome_grid` hook never fired in the candidate).

| Measure | World | Baseline | Candidate | Change of means |
|---|---|---:|---:|---:|
| First render after a step, cold | Young | 2.56 / 2.34 s | 1.19 / 1.19 s | **−51%** |
| | Mature | 2.14 / 2.14 s | 1.18 / 1.19 s | **−45%** |
| First render after a step, warm | Young | 1.47 / 1.75 s | 0.87 / 0.82 s | **−47%** |
| | Mature | 1.41 / 1.44 s | 0.82 / 0.84 s | **−42%** |
| Step-path biome work per step (one run) | Young | 0.069 s | 0.044 s | **−36%** (−25 ms) |
| | Mature | 0.071 s | 0.045 s | **−36%** (−26 ms) |
| Total step (one run) | Young | 11.56 s | 11.70 s | no change (noise) |
| | Mature | 12.97 s | 13.43 s | no change (noise) |
| Peak RSS (MB, 10⁶ bytes) | Young | 3,207 / 2,706 | 1,199 / 1,203 | **−59%** |
| | Mature | 2,849 / 2,657 | 1,203 / 1,188 | **−57%** |

"Step-path biome work" is `classify_surface_biomes` plus `_vegetation_transpiration_source`,
the two places a step classifies biomes. In the baseline, the render's `Classifying biomes`
phase (`render_image:_classify_biome_grid`) was 1.12–1.61 s of each render, matching the
issue's ~1.2–1.55 s. The candidate renders through one Rust call
(`render_biome_or_combined`) that the hook can't see into, so the render rows compare
whole renders.

**Findings:**

- **Render and memory:** the port halves render time on both worlds. Peak RSS for a
  render-plus-step run falls from about 2.7–3.2 GB to 1.2 GB, because the
  `(41, H, W)` soft-weight tensor is gone; without it, step memory sets the peak
  (about 1.1–1.2 GB, as in the item 5 runs above).
- **Stepping:** the step path saves about 25 ms per step, invisible in total step time
  (11.6–11.7 s young, 13.0–13.4 s mature). `classify_surface_biomes` → `smooth_biome_field` now runs in Rust
  (51–53 → 30 ms). `_vegetation_transpiration_source` still calls the Python
  `classify_biomes`; only its `grid_continentality` distance transform moved to Rust
  (`grid_edt`), so it falls 17–18 → 14 ms. The issue's "~80 ms/step in `climate.py`" is now
  about 45 ms/step, under 0.4% of a step, so porting the remaining Python classifier is not
  worth a PR on speed grounds. Step-only peak RSS is unchanged (1,094 → 1,058 MB young,
  1,111 → 1,099 MB mature).
