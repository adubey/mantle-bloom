# Seed 982386171 at 85.06 Myr, 10,000 years per step

## Pre-run plan

Use only the requested v5 save, SHA-256
`2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`,
on model `804939c838ead1c63100e9fac9718efa2446d899`. No prior seed enters
the fit. Exact full steps, density 4, with climate, glaciers, Stage 3 slabs,
ocean and glacier erosion 2, river deposition 1 and all other controls
as saved. Local sensitivity analysis outside RFC acceptance. Principles
3, 6, 9 and 10 require timestep, material, uncertainty and history checks.

* Compare ocean settling and coastal leveling at (0.2, 0.2), (1, 1) and
  each singly restored. Expect the marine discard entry to stop at ocean 1,
  with increased exposed land of less than 0.1 percentage point (pp) at
  first. Compare grid fraction and overlap-corrected area separately.
* Fit capacity (0.15–1), growth threshold (0.1–0.3), reference strain
  rate (8e-8–1.6e-7/yr), ocean settling (0.5–1) and leveling (0.2–1).
  Use AskTellOptimizer seeded 982386171, three Latin hypercube draws and
  two expected improvement proposals, each from the same bytes for four
  steps. Expect more growing plates or about twice the accumulated strain.
* Count splits and ID changes separately. Three upward versus twelve
  downward net count changes over 85.06 Myr suggest no events in 120 kyr.
  Use area-integrated incremental strain on plates eligible by age and
  size as a leading indicator only. Minimize absolute log distance from
  twice the saved eligible strain (a moderate sensitivity target, no assumed
  linear mapping to births), plus RMS grid land error from the previous
  31-sample mean / 0.2 pp, maximum jump / 0.25 pp, and discard / saved
  discard. If saved eligible strain is zero, use a floor of 1 km² per
  step and seek first activation. Report onset separately in this case.
* Repeat saved, both 1 and winner with 12 full steps. Pair the winning
  rift controls with ocean settling and leveling 1 if needed to isolate
  rifting. Examine cycle averages, largest jump, onset, broken length,
  craton loss and relative residuals. To advance to longer tests seek
  1.25–4× eligible strain (or onset), no more than 0.06 pp extra RMS or
  jump and zero new marine discard. The previous 31 samples have SD 0.054
  pp and the last 10 Myr have a 95th percentile absolute jump of 0.216 pp.
  Call differences below 0.06 pp unresolved. Check repeat spread on common
  prefixes. Require continental closure to 1e-10, slab and rift to 1e-9.
  No default changes or held-out use. No claim of long-term balance.

## Gate implications

* [#797](https://github.com/adubey/mantle-bloom/issues/797) and
  [#969](https://github.com/adubey/mantle-bloom/issues/969) require
  [D1](../../../rfc/0018-plates-split-along-weak-open-paths.md) first.
  Pair rift lines and great circles at 1 and 0.5 Myr for 200 Myr on
  106533960, 1097624328 and 1397817354, density 1, plates only, current
  Stage 3 forces and default rifts. Count onset, advance, healing,
  breakthrough, skipped opportunities, completed splits and fragments.
  Explain any difference over 20% before formal tuning. The earlier
  48 vs 73 result used different controls. Keep a 10 kyr replay as a
  separate full-physics check. No held-out or reserve worlds were run.
* [#1276](https://github.com/adubey/mantle-bloom/issues/1276) needs birth
  and death channels, size distribution and lifetimes over long histories.
  Calibrate against actual turnover, including small fragments, before
  inferring any need for higher split rates from this one world.
* [#1172](https://github.com/adubey/mantle-bloom/issues/1172) has a stale
  checklist. [RFC 0023](../../../rfc/0023-slabs-and-persistent-boundaries.md)
  records S2a and S3 as met and [#1277](https://github.com/adubey/mantle-bloom/issues/1277)
  is closed. The optional arc stage was deferred. The fresh trench episode
  age check remains open at 6 and 7 Myr versus 30 Myr at 150 and 200 Myr.
  Audit episode continuity on development data separately. Do not retune
  slab forces or rescore the frozen cohort from this screen.
* [#1471](https://github.com/adubey/mantle-bloom/issues/1471) concerns
  timestep sensitivity of landslide sources. Compare removal, marine
  delivery, settling, discard and exposed area at equal physical times
  before selecting a lower sediment multiplier. This run holds step size
  fixed and cannot establish convergence.


## Reproduction

[Historical results and measurement definitions](history.md) use only the
original save. [The driver](../../../bin/debug/optimize_rift_coast_982.py)
uses the Bayesian engine from `app.optimize` directly because the standard
optimization CLI does not support nested rift settings or an eligibility
objective. Set the two shell variables to the requested save and a fresh
output directory. Run from the worktree root. The driver checks compute
budget before each uncached replay and exits on WAIT. Reuse the same
directory only to resume this exact run.

```sh
source backend/.venv/mantle-bloom-env.sh
PYTHONPATH=backend backend/.venv/bin/python bin/debug/optimize_rift_coast_982.py "$save" "$out"
```

Parameter arrays list capacity scale, growth threshold, ocean deposition,
coastal leveling and optional reference rate per year (default 8e-8).
The controls in the four-step screen reset one or both shoreline controls
to 1. Other erosion and deposition multipliers stay fixed. The optimizer
fits five proposals. The first three come from the Latin hypercube.
The final two use expected improvement. The saved eligible strain was
zero, so the fit used the preregistered numerical floor. The preference
for the smallest positive response near that floor is a search convention,
not a physical target. A plate-step is one plate with positive strain
on one step. An area-integrated strain in km² is the sum of dimensionless
increments multiplied by cell areas. It is not the area of new crust.
