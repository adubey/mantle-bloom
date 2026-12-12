# Issue #1240 climate runtime profile

## Question

Determine whether the climate changes in PR #1207 explain the slowdown reported in
issue #1240, and identify the dominant climate stage. This is a profiling report; it
does not change simulation behavior.

## Setup and reproducibility

- Issue baseline: `origin/main` at `7ed65d7396ca8370933ad9dc8bfbf9c28751fc01`.
- PR comparison: PR #1207 at `0df2aeaedb6084fdb79c22fd836ef1f6688d60ae`.
- Fixed saved world: `earth-etopo2022.bloom`, SHA-256
  `a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`.
- Climate profile: three fresh processes per revision, four `compute_climate` calls
  per process. The first call is cold (geometry/cache construction); the following
  three are warm calls on the same loaded world. The world is not stepped or mutated.
- World-step comparison: three serial runs each of the three fault tests named in
  issue #1240, with climate enabled and with the issue's climate-disabled diagnostic.
  The disabled control sets `simulate_climate_biomes=False` immediately before each
  world step; assertions, seeds and inputs are otherwise unchanged. Each run passed.
- Run the diagnostics from a prepared checkout with
  `PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_issue1240_climate.py <save> --runs 4 --out <capture.json>`
  and
  `PYTHONPATH=backend backend/.venv/bin/python bin/debug/profile_issue1240_world_steps.py --climate on|off`.
  The scripts are included in this issue worktree under `bin/debug/`.
- Raw JSON, logs and sampled profiles are kept outside the repository and checksummed
  in the adjacent `SHA256SUMS` file. Profiling tools used were the diagnostic's stage
  timers, macOS `sample`, and `/usr/bin/time -l` for the world-step runs. No swapping
  was observed.

## Results

### Direct climate calls

| Revision | Cold call median (3 runs) | Warm call median (9 calls) | Warm range | Peak RSS (3 processes) |
| --- | ---: | ---: | ---: | ---: |
| `origin/main` | 3.153 s | 0.315 s | 0.307–0.334 s | 800–883 MB |
| PR #1207 | 3.966 s | 2.058 s | 2.005–2.675 s | 720–742 MB |

The warm median is about **6.5× slower** on the PR revision. Cold calls are about
**1.26× slower**. Seven warm PR calls took 2.005–2.115 s. Two took 2.547 and
2.675 s. All nine contribute to the median.

On the PR revision, inclusive stage timers attributed most work to layered moisture
transport and its native LFPM solve. Across the two concurrently solved seasons,
`solve_lfpm_rs` accumulated about 3.57 s of inclusive time while total climate wall
time was about 2.06 s. Seasonal wind solving was about 0.035 s. The two column-wind
projections together were about 0.095 s. Vertical exchange-rate calculation was under
0.001 s. The native, projection and exchange timers cover the six warm calls in
processes two and three. Concurrent season timers overlap, so stage totals must not be summed as wall
time. Sampling also concentrated in the native `Solver::linear` path.

At climate density 4, the baseline solves one moisture layer at nside 64 (49,152
cells). The PR solves two coupled layers at nside 32 (12,288 cells per layer, 24,576
native graph cells across both layers). Each PR season used tier S3, 7 closure
iterations, 887–919 Krylov steps and 3,564–3,572 relaxation sweeps. The final scaled
nonlinear residuals were about `7.5e-13` and `1.65e-12`. The humidity path returns
this metric in the field called `relative_linear_residual` in the original captures.
Water-ledger errors were at most `1.01e-15`. Baseline seasons used tier S1, 31
Krylov steps, no relaxation and water-ledger residuals below `1e-14`. The profile
reports 12,288 cells because the output combines the two layers after the native solve.

### Where the solver spends time

In the [profiled Rust implementation](https://github.com/adubey/mantle-bloom/blob/0df2aeaedb6084fdb79c22fd836ef1f6688d60ae/backend/rust/src/lfpm.rs#L436-L502),
`solve_humidity` first calls `Solver::solve` for a positive dry-air estimate.
All recorded relaxation sweeps belong to this initialization. Signed Newton
corrections return an error if Krylov fails, before the relaxation loop. The S3
label covers the whole season. Krylov counts include both phases.

| Sampled workload | Samples in the dry-air solve | Share of LFPM samples | Share in the preconditioner across both phases |
| --- | ---: | ---: | ---: |
| Repeated climate calls | 5,342 / 10,880 | 49% | 36% |
| World steps | 4,865 / 9,200 | 53% | 38% |

These are inclusive stack counts from the call graph of `native-pr.sample` and
`world-pr-on.sample`. Sum counts for each of `Solver::solve` and `precondition`
across threads, dividing each by the counts for `___pyfunction_solve_lfpm_rs`.
The categories overlap and the seasons run concurrently. These shares indicate where
to experiment and do not predict wall-clock speedups.

### Representative world-step tests

Median pytest elapsed times across three serial runs:

| Revision | Climate on | Climate off | Increment attributable to climate in this control |
| --- | ---: | ---: | ---: |
| `origin/main` | 43.49 s | 33.69 s | 9.80 s / 53 steps (0.185 s per step) |
| PR #1207 | 154.33 s | 44.87 s | 109.46 s / 53 steps (2.065 s per step) |

Climate-on PR runs took 151.35–155.24 s; baseline runs took 43.16–45.85 s. The
climate-enabled gap for these tests is 110.84 s. The difference between the two
climate-on/off increments is 99.66 s, or about 90% of that gap. The remaining
climate-off gap is 11.18 s (about 0.21 s per step); because the comparison uses two
different commits, this may include unrelated changes.

## Assessment

The two-layer humidity closure and its repeated native linear solves are the clear
runtime hotspot in the PR climate path. This explains most of the slowdown in the
selected climate-enabled fault tests. It is not enough evidence to attribute the full
issue regression: issue #1240 reports 52:34 versus 10:35 across 2,703 affected test
IDs, while this controlled set accounts for about 111 seconds, roughly 4.4% of that
42-minute gap. At the measured additional climate cost of about 1.88 s per step,
roughly 1,340 climate-enabled steps elsewhere in the affected suite would be needed to
explain the whole difference. We have not profiled or counted those remaining steps.

## Optimization hypotheses

These are proposed experiments. First record time, true residual, minimum water
component and reason for leaving Krylov for each seed solve. The seasonal Krylov
totals are below the 1,200-step per-solve cap, so increasing that cap would not
address this case. Distinguish a failed positivity check, a missed residual target
and numerical breakdown. Record Newton iterations and line-search halvings separately.

1. **Spend less on the initial estimate.** The seed aims for a relative linear
   residual of `2e-14` and discards its first rejected Krylov result. Try a finite,
   nonnegative approximation at `1e-4`, `1e-6` and `1e-8`. Give this predictor
   its own acceptance rule so the standalone solver's strict ledger check does
   not discard a useful guess. If only small negative
   components prevent acceptance, project the estimate to zero there and recompute
   its residual. Keep the current seed as a fallback if Newton stalls. Compare total
   solve time, including any extra Newton work.
2. **Reuse the previous solution for each solstice.** Pass both layers' vapor and
   cloud fields into the humidity solve. The existing `initial` argument only reaches
   the linear path. Evaluate the guess under the new forcing and retain the cold
   path for missing or poor guesses. Measure this on successive world steps and
   compare uninterrupted runs with save/reload runs.
3. **Use inexact Newton corrections.** Start with a relative linear target around
   `1e-3` instead of `1e-11`, tighten as the nonlinear residual falls, and retry
   with the original tolerance on a rejected step. Keep the final nonlinear and
   water-budget criteria. Compare Krylov steps saved against extra backtracking.
4. **Make each graph traversal cheaper.** Store incoming edges contiguously and
   partition each row's lower and upper neighbors for the forward and reverse
   sweeps. Preserve summation order within each partition. Compare time per Krylov
   step and per relaxation sweep at fixed solver settings.
5. **Solve both layers together locally.** Compare the current two-variable
   preconditioner with a four-variable block per column that includes vertical
   exchange. Keep the full transport operator. Measure whether fewer Krylov
   steps repay the larger block factorization and application cost.
6. **Use a coarser predictor.** Solve both layers at nside 16, conserve each
   layer's water when transferring to nside 32 and finish on the full grid.
   Evaluate stopping at nside 16 separately as a change to spatial accuracy,
   especially for coastlines and rain shadows.

For Principle 2, compare total climate wall time on both the fixed save and changing
worlds. Check nonnegative water, scaled nonlinear residual at most `1e-8`, relative
water-ledger error below `1e-8`, and drift from the original rainfall maps. Report
ocean, coastal and inland rainfall and Köppen class changes. A closed global budget
can still hide misplaced rainfall.

## Files

- `summary.json` contains the compact machine-readable measurements.
- `bin/debug/profile_issue1240_climate.py` and
  `bin/debug/profile_issue1240_world_steps.py` reproduce the measurements.
- Raw traces are kept outside the repository; see the private capture directory's
  `SHA256SUMS` for integrity checks.
