# Issue #1100 lever 3: reuse and update the march's ocean mask between sea-level re-solves

Principle #2 (keep the planet moving at a useful pace). Invariant: bit-identical march
output. Method, worlds and arms are as in this directory's `README.md` (lever 2's PR); the
baseline is `origin/main` at `dca4034a`.

**Question.** Each march substep's sea-level re-solve reclassifies the ocean with
`connected_ocean_mask`: a union-find over every below-sea-level node, 3.1 ms per call on the
young Density-4 world. How often does its answer actually change?

**Finding.** Few nodes cross sea level between re-solves: sea level moves centimetres per
substep and abrasion lowers few beds across it. On the young world the below-sea-level set
was unchanged in 228 of 243 transitions (largest change 7 nodes). On the mature world it was
unchanged in only 59 of 228, but changed by 2.65 nodes on average (largest 34). The mask
depends only on that set, the node areas, the prior mask and three constants.

**Change** (`backend/rust/src/eustasy.rs`, `graph.rs`):

- `connected_ocean_mask_core` is split into its stages: the below-sea-level set; the bodies
  (any labelling of them, renumbered by lowest node with areas summed in node order, as
  before); and the classification against the prior mask and the enclosed-ocean thresholds.
  Because renumbering and summing don't depend on how the bodies were found, the same
  bodies always give bit-identical sums and masks.
- `MarchGraph` (built once per march) keeps a memo of its last classification and every
  input it used. A call whose areas and planet radius are bit-identical takes one of three
  paths:
  - **Same below set:** reuse the bodies; if the prior and thresholds are also unchanged,
    reuse the mask itself.
  - **Up to 256 nodes crossed:** update the bodies around the crossing nodes.
    - Flooded nodes merge the bodies they touch.
    - For drained nodes, a bounded search (at most 8,192 visits) from their remaining
      neighbours in each old body must show those neighbours still connected. Any path
      through a drained node enters and leaves through those neighbours, so that proves the
      rest of the body connected. If the search finds a split or runs out, the call falls
      back to the full search.
  - **Otherwise:** the full union-find.

  Calls without a march graph (end-of-step hydrology, the Python fallback,
  `MANTLE_BLOOM_DISABLE_RUST=1`) are unchanged.

**Parity.**

- Rust test `memo_matches_the_pre_1100_mask_along_a_march_like_sequence` keeps the pre-#1100
  core verbatim. It steps a 40 × 40 lattice (an ocean, two enclosed basins and a shelf)
  through 13 calls: a creeping sea level, a changed threshold, default areas, no node below
  and every node below. Each mask must equal the old core's, and each call must take the
  expected path. A second case changes only the prior, so the enclosed basins switch to
  their keep threshold.
- Rust test `incremental_updates_match_the_pre_1100_mask_through_merges_and_splits` takes
  600 random-walk sea levels over a 60 × 60 lattice with a saddle-filled shelf and k-NN rows
  missing 15% of edges. Every mask must equal the old core's. The run takes 332 incremental
  updates and 183 fallbacks. Making the split check always pass fails it.
- Python test `test_march_graph_ocean_mask_memo_matches_python_across_re_solves`: memoised
  Rust masks equal the Python classification along a march-like sequence, including a prior
  edited the way Earth's strait forcing edits it.
- `cargo test`: 28 passed. `test_glacier_rust.py` + `test_ice_sheet.py`: 57 passed.
  `stress_tests/test_glacier_rust.py`: 2 passed.
- March digests are identical to baseline: 1,282 calls over 2 young steps and 1,423 calls
  over 2 mature steps.

**Kernel timing.** Each step's captured march sequence (young 244 calls, mature 229),
replayed through a fresh march graph per repeat (best of 3–5), with identical output
digests:

| | Young | Mature |
|---|---:|---:|
| Re-solves with no node crossing sea level | 228 of 243 | 59 of 228 |
| Nodes crossing per re-solve, mean / max | 0.11 / 7 | 2.65 / 34 |
| Baseline, ms per call | 3.08 | 3.35 |
| Reuse only (first version of this change) | 0.25 | 2.54 |
| Reuse + incremental update (this PR) | 0.12 | 1.41 |

On the mature sequence, 135 of the calls with crossings were updated incrementally and 34
fell back to a full search (larger changes, or a drained node that did split a body).
Handling splits incrementally too would save about 0.1 s per mature step; not done.

**Step profiles** (`profile_phases.py`, per step, mean of 3 steps, two runs per arm). The
baseline runs are those in `README.md`. The lever 3 runs came after them on the same idle
host, not interleaved, because the incremental update was added after the interleaved
rounds.

| Per step | Young baseline | Young lever 3 | Change | Mature baseline | Mature lever 3 | Change |
|---|---:|---:|---:|---:|---:|---:|
| `Re-solving march sea level` | 1.15 / 1.16 s | 0.42 / 0.42 s | **−64%** | 1.21 / 1.23 s | 1.01 / 1.02 s | **−17%** |
| of which `Solving connected-ocean sea level` | 0.33 / 0.33 s | 0.32 / 0.32 s | — | 0.37 / 0.37 s | 0.38 / 0.38 s | — |
| `Solving march ice` | 5.48 / 5.42 s | 5.42 / 5.46 s | — | 5.28 / 5.36 s | 5.39 / 5.36 s | — |
| Total step | 9.67 / 9.60 s | 8.87 / 8.92 s | −7.7% | 10.08 / 10.19 s | 10.02 / 10.00 s | −1.2% |
| Peak RSS (MB, 10⁶ bytes) | 1,434 / 1,450 | 1,400 / 1,427 | within run spread | 1,160 / 1,185 | 1,145 / 1,137 | within run spread |

The mature re-solve's remaining ~1.0 s is the sea-level solve itself (0.38 s), the mask
(~0.3 s) and Python glue around them.
