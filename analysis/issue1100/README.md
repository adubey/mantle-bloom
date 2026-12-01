# Issue #1100 — Glacier march: signed distance, domain build and ocean mask in `step_ice`

Principle #2 (keep the planet moving at a useful pace). Invariant for levers 2 and 3:
bit-identical march output. Lever 1 changes results and is written up for an owner decision.

## Method

- **Worlds.** Young: `--seed 0`, Density-4 (124,046 nodes), generated fresh, one warm-up step.
  Mature: `mantle-bloom-seed47235302-67900000y.bloom` (67.9 Myr, 125,497 nodes, SHA-256
  prefix `eff1f6d7abdfe46c`), the save `analysis/issue1041` used.
- **Arms.** Baseline is `origin/main` at `dca4034a`. Each arm has its own detached or branch
  worktree and Rust build. Host: 16 GB / 10-core Apple Silicon, 2026-12-01, with no other
  run going (`bin/compute_budget.py check` before each arm).
- **Parity.** `bin/debug/march_parity.py digest` hashes the outputs of every `step_ice`,
  `connected_ocean_mask` and march sea-level re-solve call, plus the world after each step.
  `compare` diffs two builds' digests call by call. Two world steps per world.
- **Kernel timing.** `march_parity.py capture` saved the inputs of `step_ice` calls 40–47 and
  of all 244 march `connected_ocean_mask` calls from the young world's second step.
  `march_parity.py bench` replays them (best of 5–7) and hashes the outputs, so builds are
  compared on identical inputs. `MANTLE_BLOOM_ICE_PROFILE=1` gives the per-section split.
- **Step timing.** `bin/debug/profile_phases.py --scenarios step --steps 3 --warmup 1
  --wind-model diagnostic` under `/usr/bin/time -l`, two rounds per arm, rounds interleaved.

## Lever 2: plastic domain build

**Where the time went.** Temporary probes split the young world's 6.4 ms domain build
(median per `step_ice` call, ~2 plastic bodies, 93.5k domain nodes):

| Part | ms/call |
|---|---:|
| Labelling nodes into body domains | 0.32 |
| Edge and node gathers (parallel blocks, run concurrently) | 3.06 |
| Concatenating block buffers and unzipping per-node tuples into 13 fresh vectors | 2.57 |
| Margin-hint medians | 0.005 |

Domain membership churns between substeps, so reusing whole domains was not an option (#1041
item 5). What the build did besides gathering was the target: per-block buffers, a second
copy to concatenate them, a tuple vector unzipped field by field, and two per-edge arrays
that can be derived exactly.

**Change** (`backend/rust/src/plastic.rs`):

- The domain's arrays are allocated once at their final size. Each 2,048-node block fills
  its own disjoint slices in parallel, so nothing is concatenated or unzipped afterwards. A
  small domain is one block, filled serially. `phi_min` and `phi_max` combine block results
  in block order with the serial scan's strict comparisons, so equal extremes (+0 and −0)
  resolve as before.
- `nbr_phi` and `nbr_cap` are no longer stored per edge. `margin_point` derives them from the
  same operands the build used: the neighbour's `phi`, or this node's `phi` plus the edge
  length for a wall edge, with a cap of 0.5 on walls and 1 elsewhere. The two arrays held
  16 of the 37 bytes stored per edge.

**Parity.**

- A Rust test (`block_build_matches_the_pre_1100_serial_build_bit_for_bit`) keeps the
  pre-#1100 serial build verbatim. On a 9,000-node random graph with walls, NaN and a ±0 tie
  at the phi minimum, it checks the serial and parallel block builds against it bit for bit,
  with optional fields both present and absent. It also checks the derived `nbr_phi`/`nbr_cap`
  against what the old build stored. Making the block combine use `<=` fails it.
- `test_glacier_rust.py` + `test_ice_sheet.py`: 56 passed.
- March digests are identical to baseline: 1,282 calls over 2 young steps and 1,423 calls
  over 2 mature steps.

**Kernel timing (captured young calls, best of 7):**

| | Baseline | Lever 2 |
|---|---:|---:|
| Domain build (labels + build), median ms/call | 6.43 | 1.76 |
| `step_ice`, sum of 8 calls' best times | 185.4 ms | 143.4 ms (−23%) |

**Step profiles** (`profile_phases.py`, per step, mean of 3 steps; two runs per arm,
interleaved with the baseline runs):

| Per step | Young baseline | Young lever 2 | Change | Mature baseline | Mature lever 2 | Change |
|---|---:|---:|---:|---:|---:|---:|
| `Solving march ice` | 5.48 / 5.42 s | 4.38 / 4.46 s | **−18.9%** | 5.28 / 5.36 s | 4.51 / 4.55 s | **−14.8%** |
| `Marching glaciers` (Rust `step_ice`) | 5.35 / 5.29 s | 4.25 / 4.33 s | −19.4% | 5.15 / 5.23 s | 4.38 / 4.42 s | −15.2% |
| `Re-solving march sea level` | 1.15 / 1.16 s | 1.12 / 1.16 s | — | 1.21 / 1.23 s | 1.21 / 1.23 s | — |
| Total step | 9.67 / 9.60 s | 8.47 / 8.61 s | −11.4% | 10.08 / 10.19 s | 9.30 / 9.39 s | −7.8% |
| Peak RSS (MB, 10⁶ bytes) | 1,434 / 1,450 | 1,139 / 1,126 | −21% | 1,160 / 1,185 | 1,154 / 1,171 | none |
| Process CPU, user / sys (s) | 79.3 / 6.0, 78.2 / 5.5 | 73.0 / 5.4, 73.5 / 5.1 | user −7% | 69.7 / 9.6, 69.9 / 9.4 | 65.1 / 8.3, 65.4 / 8.3 | user −7%, sys −13% |

The young baseline's first run was the opening profile of this work; every other run
belongs to two rounds that cycled baseline, lever 2 and lever 3 on each world. Unlike PR #1062's chunked gathers, the in-place build lowers
CPU as well as wall time: no block buffer is allocated, filled and copied a second time.

## Lever 3: per-substep `connected_ocean_mask`

See [`ocean-mask.md`](ocean-mask.md) (its own PR).

## Lever 1: signed-distance Dijkstra (owner decision)

**Finding: the reach bound has never been on in the march.** `_march_glacier`'s
`solve_once` calls `ice_sheet.step_ice` without a `MarchCost`. That has been so since the
cost options landed (#822, `6dc9a483`), so `dijkstra_limit_m` stays `None` under every
preset, `cheap-substep-limited` included. Each substep's outside Dijkstra therefore floods
the whole eligible graph, and every eligible node joins the domain of its nearest body: 93.5k
domain nodes per call on the young world, 101k on the mature one. Bounding the reach shrinks
three things at once: the Dijkstra, the domain build, and the plastic solve that sweeps the
domain.

**Probe.** `bin/debug/probe_march_dijkstra_reach.py` steps each world once per arm from the
same opening state. It injects `MarchCost(dijkstra_limit_m=L)` into the march's `step_ice`
calls; the existing fallback to the unlimited search still applies. The noise arm is the
unlimited march with opening ice scaled by 1 + 1e-12, the march's own sensitivity. Changes
are measured against the unlimited arm after one 100 kyr step.

| World | Reach | `step_ice` ms/call | Domain nodes/call | Mean \|Δ depth\| / mean depth | Max \|Δ depth\| | Δ sea level |
|---|---|---:|---:|---:|---:|---:|
| Young | unlimited | 17.8 | 93,530 | — | — | — |
| Young | noise arm | 17.9 | 93,530 | 1.3e-12 | 7e-9 m | 9e-12 m |
| Young | 2,000 km | 4.7 | 8,116 | 7.4% | 480 m | +0.8 cm |
| Young | 1,000 km | 4.1 | 2,843 | 7.6% | 453 m | +1.3 cm |
| Young | 500 km | 4.0 | 1,547 | 4.1% | 489 m | −0.4 cm |
| Mature | unlimited | 18.7 | 101,181 | — | — | — |
| Mature | noise arm | 18.9 | 101,181 | 5.4e-5 | 7.5 m | −0.03 cm |
| Mature | 2,000 km | 9.4 | 32,006 | 0.25% | 375 m | −0.3 cm |
| Mature | 1,000 km | 6.9 | 16,565 | 0.62% | 554 m | +3.1 cm |
| Mature | 500 km | 5.8 | 9,526 | 0.77% | 609 m | +2.2 cm |

(The `step_ice` times are from the lever 2 build. The young world carries little ice, a mean
depth of 1.2 m, so its relative change is large. On the mature world, mean ice depth moved by
−0.4% at 1,000 km.)

The changes are real model changes, not chaos: the noise arm stays 4–10 orders of magnitude
smaller. The likely mechanism (inferred, not traced): each body's extent search bisects over
`[phi_min − 1, phi_max]` of its domain to a tolerance of one median edge. A bounded domain
has a smaller `phi_max` (and walls), so the bisection takes different midpoints and settles
on a different extent within that tolerance. Margins move by up to about one cell, which is
where the several-hundred-metre changes sit.

**Options:**

1. **Turn the bound on** (pass the march's `MarchCost` to `step_ice` and give the production
   preset a `dijkstra_limit_m`). `step_ice` costs 0.25–0.5× as much (above). Results move
   once by the amounts above, and every later step differs by margin-level amounts. Needs a
   `replay-ab` on the G3 replays before landing.
2. **Make the extent search independent of the domain, then bound.** Anchor the bisection
   cells to a fixed grid (multiples of the median edge from `phi_min`) instead of
   `[phi_min − 1, phi_max]`. While a body's ice stays inside half the reach (the existing
   fallback condition), a bounded and an unbounded domain would then give the same answer.
   Results move once, for the re-anchoring, and after that the bound is free. Not measured.
3. **Warm-start from the previous substep's distances.** An exact incremental update must
   handle seeds disappearing (distances that grow) and keep SciPy's tie order for
   `sources`; it saves only the Dijkstra (~7.4 ms of ~18 ms), not the domain or solve
   cost. Not recommended over 1 or 2.

Recommendation: option 1 at 2,000 km (mature: half the `step_ice` time, mean ice change
0.25%), or option 2 if exact continuity with today's march matters more than a one-time move.
