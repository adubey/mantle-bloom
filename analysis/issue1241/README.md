# Issue #1241: layered LFPM humidity solve profiling

## Finding

The current layered humidity solver violates **Design Principle 2 (Keep the simulation
tractable)**: each dry-air predictor misses the positive BiCGSTAB residual threshold by a
small factor, then spends roughly 3,500 relaxation sweeps reaching a positive linear seed.
The fallback is driven by residual tolerance, not by negative concentrations. On the captured
Earth save, all eight predictors used in the two seasonal closures had positive Krylov results
with residuals between `1.59e-13` and `1.60e-13`, against the `5e-14` acceptance threshold.
The predictors then took `813–1,283 ms` each in relaxation.

The optimization uses a positive dry-air seed tolerance of `1e-8` and an inexact-Newton forcing
term for signed corrections. It eliminates predictor relaxation and cuts warm climate-call
time by 47–52% in the measured worlds. The nonlinear closure still converges to the existing
final acceptance checks; failed inexact closures retry with a strict seed and strict Newton
corrections. The seed is merely a predictor; it is not accepted as the final humidity solution.

## Method

The comparison used the same fixed world in each arm, without stepping or mutating it. For each
save, it computed the default solve, then the experimental seed tolerance `1e-8`. Rainfall was
measured with the established RFC 0022 regions in `bin/debug/rfc0022_climate_metrics.py`.
Köppen impact is reported as the area-weighted fraction of land cells whose native-grid biome
class changed; no external Beck reference score was used. The experimental Rust tolerance and
trace hooks were temporary local changes in a detached worktree at PR #1207's commit
`0df2aeaedb6084fdb79c22fd836ef1f6688d60ae`. They are not part of the production branch yet.

The Earth input was `earth-etopo2022.bloom`, SHA-256
`a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`. The evolved input was
`mantle-bloom-seed443034896-67400000y.bloom`, SHA-256
`f0159205445a9a550bb04b45dac97ab11bbfb1b26245b29253f32c86a290f20a` (67.4 Myr).

## Results

The Earth wall-time profile used four climate calls per arm in one process; the first call was
cold and the remaining three warm. With tracing enabled in both arms:

| Earth arm | Warm climate wall times (s) | Median (s) | Peak RSS |
|---|---|---:|---:|
| Default positive-seed tolerance | 1.900, 1.881, 2.362 | 1.900 | 931 MB |
| Seed tolerance `1e-8` | 1.184, 1.132, 1.153 | 1.153 | 832 MB |

The relaxed seed reduced median warm time by **39.3%** on this Earth capture. The two seasonal
closures remained at seven iterations each. Final scaled nonlinear residuals were
`7.63e-13` and `1.65e-12`; water-ledger residuals were `8.62e-16` and `4.45e-16`. Minimum
vapor and cloud values remained positive (`2.65 kg/m²` and `0.00257 kg/m²` or higher). Each
season used zero positive relaxation sweeps, down from 3,564–3,572. Krylov work including the
unchanged Newton corrections fell from 887–919 to 825–865 steps per season.

After implementing the `1e-8` seed with strict-seed recovery in Rust, a fresh four-call profile
of that production path measured warm calls at `1.208`, `1.179` and `1.252 s` (median
`1.208 s`, peak RSS 920 MB). It again used zero predictor relaxation sweeps, with the same
closure counts and residuals. The measured seed-only gain is meaningful, but does not by itself
show that the whole PR's CI timeout is resolved; the issue's other solver-cost hypotheses and
the full world-step measurement remain open.

On the evolved 67.4 Myr world, both seasonal closures remained at eight iterations. The default
used 3,456–3,464 predictor relaxation sweeps per season; the relaxed seed used zero. Total Krylov
steps fell from 908/926 to 848/870. Final scaled residuals were `2.43e-12` and `3.59e-13`;
water ledgers were `5.49e-15` and `7.21e-15`. Vapor and cloud stayed positive, with minimums
`0.00917 kg/m²` and `0.000101 kg/m²` or higher.

A fresh four-call profile of the built fast-seed path on that same evolved save measured warm
calls at `1.318`, `1.224` and `1.203 s` (median `1.224 s`, peak RSS 840 MB). It used zero
predictor sweeps in both seasons, with the same closure counts, nonlinear residuals and ledgers.
These historical profiles predate seed-failure telemetry. Their zero sweep counts exclude a
Gauss-Seidel seed fallback, but do not establish whether an earlier Krylov seed error fell back
to zero; new profiles expose both `seed_failures` and `strict_retry` directly.

## Contiguous graph experiment

The graph layout stores incoming links in one contiguous array with per-row index ranges,
and shares the assembled graph between the seed solve and humidity closure. This preserves the
per-row link order. In three warm calls before and after that change, the medians were:

| World | Seed-only median (s) | Flat-graph median (s) | Change | Solver work and closure |
|---|---:|---:|---:|---|
| Earth | 1.208 | 1.150 | −4.8% | 7 closure iterations, 865/825 Krylov steps, zero sweeps |
| 67.4 Myr world | 1.224 | 1.122 | −8.4% | 8 closure iterations, 848/870 Krylov steps, zero sweeps |

The closure residuals and water ledgers matched the seed-only run. With only three warm samples
per arm and some per-call variation, these gains are preliminary. The measured warm native-kernel
stage was mixed across worlds, so the reduction may come from sharing graph construction rather
than faster edge traversal.

One 100 kyr step from the evolved save took `37.77 s` with the fast-seed/strict-Newton path
and `37.39 s` with the combined fast-seed, flat-graph and inexact-Newton path. The latter's
climate-off control took `3.66 s`, leaving `33.73 s` of climate-enabled overhead. The step
profile counted one `compute_climate` call at `2.26 s`; most of the step cost is outside that
call. This full-step comparison shows only a 1% total improvement, so the solver speedups do
not materially change this evolved world's total step time. The climate-off arm mirrors issue
#1240's diagnostic and starts from fresh bytes of the same save. This does not establish that
the CI tests pass; the observed test timeout still needs to be checked on the actual test path.

## Inexact-Newton experiment

For a solver-only A/B, both arms used the fast seed and flat graph; the strict control kept the
existing Newton correction target `1e-11`. The candidate used a forcing term
`1e-3 * sqrt(scaled_nonlinear_residual)`, clamped to `[1e-11, 1e-3]`, then retained the existing
positivity-preserving line search and final `1e-8` nonlinear residual and ledger checks. A
failed inexact closure retries from a strict seed with strict Newton corrections.

| World | Strict Newton median (s) | Inexact Newton median (s) | Change | Krylov steps by season | Closure iterations |
|---|---:|---:|---:|---:|---:|
| Earth | 1.150 | 0.558 | −51.5% | 865/825 → 294/270 | 7/7 → 7/7 |
| 67.4 Myr world | 1.122 | 0.592 | −47.2% | 848/870 → 326/343 | 8/8 → 8/8 |

The inexact arm's scaled nonlinear residuals were `2.45e-12` and `2.05e-12` on Earth, and
`2.42e-12` and `4.00e-13` on the evolved world. Its seasonal water-ledger residuals stayed
between `1.79e-14` and `5.75e-14` on Earth and below `1.24e-14` on the evolved world. Vapor
and cloud stayed positive, and no predictor relaxation sweeps were needed.

Across this A/B, **no native-grid land biome cells changed** on either world. Every regional
rainfall mean changed by at most `2.23e-11 mm/year` on Earth and `1.89e-11 mm/year` on the
evolved save. This is a solver tolerance change with no measurable climate-field shift in these
captures.

The result preserved rainfall and classification on both worlds to numerical precision:

| World | Near-coast land rain, default → `1e-8` (mm/yr) | Deep-interior rain, default → `1e-8` (mm/yr) | Changed land biome area |
|---|---:|---:|---:|
| Earth | 811.5006819509 → 811.5006819509 | 566.9338329911 → 566.9338329911 | 0% |
| 67.4 Myr world | 1371.9330956050 → 1371.9330956050 | 299.7067258953 → 299.7067258953 | 0% |

The other regional means (equatorial and subtropical ocean, warm and cold coastal SST proxies,
and polar land) also matched to floating-point noise. These results preserve the issue's closure
invariants by a wide margin: scaled nonlinear residual below `1e-8`, relative water ledger below
`1e-8`, and nonnegative vapor/cloud.

## Scope and next step

The strongest measured gains come from combining the cheaper positive predictor with inexact
Newton corrections; both retain strict nonlinear closure, positivity, and ledger acceptance,
and closure retries with a strict seed and Newton solve on failure. The targeted local checks
passed (`test_lfpm.py` and `test_climate_moisture.py`: 22 passed in 0.73 s), but the evolved
full-step profile shows only a 1% total gain, so this does not establish that the CI timeout
is fixed. The
two-layer implementation remains in open PR #1207, and its CI timeout is why the issue-specific
branch is stacked on that PR's code so the fix can address the blocker directly. This work is
not an independent change against `origin/main`. The graph layout result is small and needs
repeat timing before keeping that part of the patch. The other issue hypotheses remain
unevaluated. The experiment does not support loosening the final nonlinear residual, water
ledger, positivity, or the strict recovery path.

Review follow-up: predictor solves now accept up to five times their requested linear residual,
avoiding an unnecessary relaxation retry for a small true-residual overshoot. Rust unit tests
cover humidity closure, seed failure recovery, strict retry, and coarse humidity-field averaging.
The debug profiles include seed-failure and strict-retry counts. The experiment-only comparison
harness was removed because its temporary strict-Newton switch is absent from the production
head.

The strict-vs-inexact Newton comparison used a temporary experiment harness and
`MANTLE_BLOOM_STRICT_NEWTON` switch. Both were removed after capture; the published measurements
below are historical captures, not a runnable A/B harness on the production head. The current
profiling harness reports seed failures and strict retries for future runs. Raw JSON captures,
traces, and their SHA-256 manifest are kept in the private issue capture directory rather than
in the repository. The JSON capture checksums are:

| Capture | SHA-256 |
|---|---|
| `earth-control.json` | `18ed309843013c824bb5f65e0e1926dd7a82096dde268843274e629befa3ae7d` |
| `earth-seed-1e-8.json` | `a0c5f38f5aba04ac59853dedb9c817e29b5f3836d1db7a441fc1d90f6cfcf187` |
| `earth-fast-seed.json` | `d9bea8d239afbe1b8713837253d8d9aa2d78943f3a4405fb0047c81fd153fe22` |
| `evolved-67myr-fast-seed.json` | `2a7633a1018320daf3c9de3af2962934edd26facb2b89bf902daa1c3658e7054` |
| `earth-fast-seed-flat-graph.json` | `50a9fe804c2a33c00ac111f21a868f64c9c19f2c9ea37ec7987bb6502fd00ae9` |
| `evolved-67myr-fast-seed-flat-graph.json` | `55984bb08e27c5741d721909e1a6ac918ed3075fa3280abf5789f36210298f87` |
| `evolved-67myr-world-step.json` | `dc6b0f4a475f810c986e2cb7e455eaaae43edb038d2ecc11dafece8a2070f6c5` |
| `evolved-67myr-world-step-detailed.json` | `3fa9ec2b9776b542013b0a43d890550bbf9f8175f2c095ad43b2cafc6937c113` |
| `earth-seed-graph-inexact-newton.json` | `2d59680ab49bae602574dc64ccb3c4088c04448c565face33cf9f72a8d011f3f` |
| `evolved-seed-graph-inexact-newton.json` | `7eed6371b29ed420d647adcca536c2e11940c03ad33762f5f45341a31b32b6d4` |
| `evolved-67myr-world-step-inexact.json` | `3c873f7df9305e64ac29858359ab89989397d138a3815de437f1709c502c9fc3` |
| `earth-inexact-regions-koppen.json` | `ba99390f5c9033dd17980e98ccd22570503e1c1de3e8c992e757fc88d08f92e8` |
| `evolved-67myr-inexact-regions-koppen.json` | `32713ad8d57924142431b842554f256630a694edbcd5df7cfd5c8976ca120177` |
| `earth-regions-koppen.json` | `ac2ed51fcc25be2504696887ab34a9c424d7a2c01314cdb7667cb9a12441a482` |
| `evolved-67myr-regions-koppen.json` | `1fb285a8f1a30fd4ad65b03e1559c6b65352df1af88b65d27336c494d8043c8c` |

The initial instrumented A/B used issue #1241 scripts against a temporary PR #1207 worktree
with `MANTLE_BLOOM_LFPM_TRACE=1`; the candidate also set
`MANTLE_BLOOM_SEED_TOLERANCE=1e-8`. The production-path profiles used
`profile_issue1240_climate.py <save> --runs 4 --out <capture.json>` against the issue-specific
fast-seed branch stacked on PR #1207. The regional/Köppen harness made one control and one
candidate call per save in the instrumented experiment.

The profile JSON `commit` field is the PR #1207 base commit because these measurements were
made with uncommitted issue changes. The solver patch used for these historical captures had SHA-256
`ab53d73681a57988a967b81583b4e7b6993bfb037942085cbff1df06d02a4f4b`; the full-step harness
`bin/debug/profile_issue1241_world_step.py` has SHA-256
`554a1d93f36114de131c29f3de686699ea5db09e9b31c57185ffec11c8f28c1f`.

## Follow-on optimizations from issue comment #7787760059

These changes address **Design Principle 2 (Keep the simulation moving at a useful pace)** by
reusing a season's prior humidity state and testing two alternatives for the paired-layer
Newton solve. They were implemented and measured against the local #1243 head (`1548d3ab`),
before that PR landed, at the user's direction. The climate invariant is nonnegative vapor and
cloud, scaled nonlinear residual below `1e-8`, and water-ledger residual below `1e-8`; the
climate-comparison invariant is no changed land Köppen cells and only numerical-noise rainfall
drift. The two-step world profile also records warm-start rejection and fallback behavior.

For each saved world, each profile arm made two climate calls without advancing the world. The
first call populated the cache and the second used the cached geometry; `--carry-cache` carried
the first solution into the second call while keeping the lagged-rain forcing unchanged. Times
below are the second calls, which isolate the solver options from cold geometry construction.
The same five arms ran independently on Earth (`earth-etopo2022.bloom`) and the evolved
67.4 Myr world (`mantle-bloom-seed443034896-67400000y.bloom`).

| World | Baseline | Warm start | Paired preconditioner | Coarse predictor | All three |
|---|---:|---:|---:|---:|---:|
| Earth | 0.542 s | 0.238 s (−56.1%) | 0.540 s (−0.2%) | 0.623 s (+15.0%) | 0.241 s (−55.5%) |
| 67.4 Myr | 0.582 s | 0.237 s (−59.2%) | 0.547 s (−6.0%) | 0.642 s (+10.2%) | 0.227 s (−61.1%) |

On unchanged forcing, both cached seasonal states were accepted; the warm solve needed zero
closure and Krylov iterations. The four-variable preconditioner changed Earth seasonal Krylov
counts from `294/270` to `286/270` and evolved-world counts from `326/343` to `328/340`, with
no consistent end-to-end gain. The coarse predictor kept the fine-grid closure at `7/7` Earth
and `8/8` evolved iterations, so its extra solve cost increased climate time by 10–15%. It
remains opt-in. With all options enabled, an exact warm state bypasses the coarse solve; the
warm result is not replaced by a less accurate coarse predictor.

The combined Earth profile had scaled residuals `1.49e-12` and `1.68e-12`, ledgers
`3.49e-14` and `1.01e-13`, and minimum vapor/cloud of `1.16 kg/m²` and `0.00119 kg/m²`.
The evolved profile had scaled residuals `2.00e-12` and `3.81e-13`, ledgers `4.90e-15` and
`7.06e-15`, and minimum vapor/cloud of `0.00390 kg/m²` and `0.0000436 kg/m²`. Across all
paired, coarse and combined climate comparisons, no land Köppen cells changed. Maximum absolute
rainfall drift was `1.61e-9 mm/year` on Earth and `8.26e-10 mm/year` on the evolved world;
ocean, coastal-under-500-km and inland-over-1500-km means also changed by less than those
roundoff-scale bounds.

For a two-step, 100 kyr world-step comparison on the evolved save, the cold baseline took
`145.50 s` with climate enabled and `6.59 s` with climate disabled (`138.91 s` incremental).
The combined run took `138.94 s` and `6.36 s` (`132.58 s` incremental). The climate solver
calls accounted for `2.85 s` and `2.75 s`, respectively, out of those totals. In the changing
steps, two of four seasonal warm guesses were rejected and safely fell back to the cold path;
none required strict retry. The maximum scaled residual was `6.25e-9`, maximum water ledger
`4.72e-13`, and all recorded water stayed positive. This single pair does not establish a
repeatable total world-step improvement: most measured time was outside `compute_climate`, and
run-to-run step timing varied by several seconds. The climate-call result is clear for repeated
unchanged forcing; the changing-step result remains inconclusive.

The final full affected test run passed `2,605` tests. After the predictor-selection fix, the
targeted Rust solver suite passed `10` tests, the climate/moisture/LFPM Python files passed `63`
tests, and a separate legacy-pickle compatibility test passed. Ruff passed, and
`quality_check.sh` found no dead or duplicate code. The private capture directory contains
per-arm JSON, baseline climate field arrays, and a `SHA256SUMS` manifest.
The implementation keeps warm starts enabled by default and paired/coarse switches disabled;
the latter two did not demonstrate a useful climate-time gain in these runs.

## Ten-seed 10 kyr world-step profile

To test whether the earlier small full-step change was specific to one evolved save, I profiled
one 10 kyr step from ten fresh worlds using the repository's deterministic sweep seeds. Each
seed's identical save bytes were run once with climate enabled and once with climate disabled,
then the paired profile was repeated with the combined warm-start, paired-preconditioner and
coarse-start options. Worlds began at 0 years with 20 plates and climate node density 4.0. The
remote mature-world saves timed out while downloading, so these fresh starts provide a broader
seed sample but do not replace an evolved-world cohort. Each number below is one run, so small
differences remain sensitive to timing noise.

| Seed | Baseline step (s) | Combined step (s) | Change (s) |
|---:|---:|---:|---:|
| 331006609 | 3.386 | 3.216 | −0.170 |
| 331015891 | 3.568 | 3.486 | −0.081 |
| 343559903 | 4.194 | 4.241 | +0.048 |
| 495717634 | 3.318 | 3.169 | −0.149 |
| 579428537 | 3.296 | 3.394 | +0.098 |
| 673790085 | 4.232 | 4.134 | −0.098 |
| 829071382 | 4.385 | 4.336 | −0.048 |
| 875551829 | 3.976 | 3.930 | −0.046 |
| 896200538 | 3.547 | 3.407 | −0.140 |
| 926698457 | 3.676 | 3.753 | +0.077 |
| **Median** | **3.622** | **3.619** | **−0.065** |
| **Mean** | **3.758** | **3.707** | **−0.051** |

Seven of ten combined runs were faster. The median full-step change was only 0.065 s (1.8%); the
mean change was 0.051 s (1.4%). Median climate-compute time changed from 2.152 s to 2.133 s
(0.9% faster), and median step time outside the measured climate call changed from 2.748 s to
2.779 s (1.1% slower). The climate solver occupies only part of the world step, so its small
timing gain does not translate into a clear end-to-end improvement in this sample. This supports
the earlier explanation: the >50% solver-only profile measured work inside the moisture solver,
while the world-step profile includes all other simulation work too.

Across the 20 climate solver instances in the combined arm, 9 warm guesses were accepted and 11
rejected safely; none used the coarse start or strict retry. Maximum scaled nonlinear residual
was `8.27e-9`, maximum relative water-ledger residual was `6.22e-11`, and minimum vapor and cloud
remained positive (`0.01135 kg/m²` and `4.20e-5 kg/m²`). Peak RSS was 0.94 GB. This is one 10 kyr
step per seed, not a repeated-step run, so these warm-start counts concern compatibility of the
initial cached climate state with the first changed forcing.

The profile and generated input captures remain in the private issue capture directory; its
`SHA256SUMS` manifest covers the new ten seed saves and paired profile JSONs alongside earlier
captures. The raw files are intentionally not checked into the repository.

## Peer-review follow-up

The review round added a guard so coarse restriction cannot merge layers at the nside-1
resolution, and a Rust test for the paired-layer boundary. The Python humidity wrapper continues
to reject malformed cached states and falls back cold; direct callers of the lower-level LFPM
binding retain the existing `ValueError` for malformed initial arrays. Coverage now checks
wrong-shaped and nonfinite cached states, and compares warm and cold climate results after a
small solar-forcing change while holding lagged rain fixed. The two paths agree within
`1e-7` relative tolerance for humidity and rainfall. Warm starts remain guesses, so bitwise
trajectory equality between a continuous run and a cold save/reload run is not guaranteed;
the nonlinear residual and water-ledger acceptance checks still apply.

After these fixes, the focused Python climate/moisture/LFPM/persistence run passed 124 tests, and
`cargo test --lib lfpm` passed 11 tests. Ruff and `quality_check.sh` also passed.
