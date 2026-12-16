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
