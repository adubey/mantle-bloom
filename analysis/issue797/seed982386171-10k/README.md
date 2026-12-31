# Seed 982386171 at 85.06 Myr, 10,000 years per step

## Findings

**[20 Myr follow-up](long-ab/README.md)** The candidate produced three
rift splits and ended at 13 plates versus 10 in the control. It missed
the land-stability target on both measures. The shorter screen below
tested onset and short-term land changes.

[Candidate settings](candidates.json) start rift growth on four of the six
plates large enough to split. No plate split in 120,000 years. Use these
settings for longer development runs. Newly generated worlds now store
the `candidate` rift settings. The viewer selects rift lines at generation.
The raw Python generator still starts on great circles unless the caller
selects rift lines. The shoreline multipliers already default to 1.
Previously saved worlds retain their settings. The replays below used
the original model at `804939c8` with explicit overrides.

On the [original world](history.md), all strain in the 120 kyr baseline
fell on plates too small to split. Plate 22 alone took 98.4% and crossed
the half-broken threshold four times, with roughly 425 of the required
2,800 cells. With the paired settings below, plates
0, 2, 3 and 4 accumulated strain. No eligible line reached breakthrough.

| Metric | Saved @ 804939c8 | Selected rifts, full settling @ 804939c8 | Δ | Variability / noise | Screening target | Status |
|---|---:|---:|---:|---|---|---|
| Eligible plates growing at least once | 0 | 4 | +4 | One world | Positive when baseline zero | PASS |
| Eligible area-integrated strain (km²) | 0 | 3,826 | +3,826 | No seed spread | Onset only | PASS |
| Grid land RMS deviation (pp) | 0.0774 | 0.0821 | +0.0047 | Recent SD 0.054 | ≤ +0.06 | PASS |
| Largest grid land jump (pp) | 0.1091 | 0.1105 | +0.0015 | Historical p95 0.216 | ≤ +0.06 | PASS |
| New marine discard (km³) | 2,869,112 | 0 | −2,869,112 | Explicit ledger | 0 | PASS |
| Plate count change | 0 | 0 | 0 | No turnover | Sustained balance | INCONCLUSIVE |

Both land measures stayed within the preset short-run tolerances. Differences are too
small to establish improvement. The last 10 Myr of the save drift down,
while the full 85.06 Myr drift up. Each 120 kyr run covers only three
four-step cycles. Test for renewed land growth across multiple Myr and
worlds before promoting any setting. The screen uses no fixed Earth land
fraction. It preserves the mean of the previous 31 snapshots as its reference.

### Settings and controls

[The parameter file](candidates.json) stores full-precision overrides.
The keys match the runs in [screen.json](screen.json) as follows.

| Configuration | Run | Purpose |
|---|---|---|
| `candidate` | `rift-12` | Selected rift parameters with full marine settling |
| `control` | `unity-12` | Original rift parameters with the same shoreline settings |
| `optimizer` | `best-12` | Joint optimizer result before restoring full settling |

Apply the two blocks together to a fresh copy of the source world.
`rift_line_params` overrides the rift-line method and `world_knobs` lists
the shoreline fields. For a plates-only sensitivity run,
[`run_rift_lines_d1.py`](../../../bin/debug/run_rift_lines_d1.py) accepts
the first block via `--params`. That run cannot assess sediment deposition.
Keep the required #969 comparison at its specified defaults.

Use `k_cap = 0.211612164`, `lam_grow = 0.162031754` and
`eps_dot0 = 9.07181162e-08` per year as an experimental set.
The capacity and growth threshold changes both lower the load required
to start a rift. Their individual effects are unresolved. Keep ocean
deposition and coastal leveling at 1 for this follow-up. River deposition
remains 1, ocean and glacier erosion remain 2. Compare with the unity
save to isolate the combined rift changes. All exports start at 85.06 Myr.

| 120 kyr run | Ocean / coast | Eligible strain (km²) | Last four mean land (%) | End exposed area (million km²) | Discard (km³) | Craton loss (km³) |
|---|---:|---:|---:|---:|---:|---:|
| Saved | 0.2000 / 0.2000 | 0 | 40.1169 | 204.1236 | 2,869,112 | 299,431 |
| Full settling | 1.0000 / 1.0000 | 0 | 40.1275 | 204.1719 | 0 | 213,680 |
| Optimizer selection | 0.7197 / 0.9947 | 3,827 | 40.1108 | 204.1607 | 1,355,810 | 247,143 |
| Selected rifts with full settling | 1.0000 / 1.0000 | 3,826 | 40.1246 | 204.1679 | 0 | 214,108 |

The joint optimizer selection still discards material and fails the
zero-discard requirement. Its paired full-settling follow-up is separate
from the fit. During the four-step controls, changing coastal leveling alone
had almost no effect on the discard sink. Restoring ocean deposition alone
eliminated it. No historical discard is reversed by changing a slider.

[Compact results](screen.json) include all four controls, all five proposals
and the four longer runs. The selected point was ask1. Ask4 also started
rifts with no discard during the short screen and deserves a comparison
if stronger activity is needed. It used both the maximum rate and minimum
growth threshold tested. Do not infer a unique optimum.

## Pre-run plan

Use only the requested v5 save, SHA-256
`2826283850b1be9288c13eb7aaba49ab22454fd75c71e12410c1f24ed4114409`,
on model `804939c838ead1c63100e9fac9718efa2446d899`. Only this seed enters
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
  The screen itself used no held-out data and made no default changes.
  The subsequent generation change is separate from the screen.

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
with no physical interpretation. A plate-step is one plate with positive strain
on one step. An area-integrated strain in km² is the sum of dimensionless
increments multiplied by cell areas. It measures deformation.

### Verification and cost

Across 13 sequential runs (84 steps total) maximum relative residuals were
3.10e-15 for continental material, 2.55e-15 for slab inventory and 4.94e-16
for rift thinning. Each check passed. No other simulations were listed
at launch. Arm times sum to 634 seconds with peak process RSS 1.79 GB
on macOS. These times include loading the world. Freshly loaded
12-step runs of the saved, full-settling and selected settings reproduced
all four initial rows exactly. This only measures repeatability at this
starting state. The solver logged lake depth-cap warnings and a HEALPix
neighbor warning. No grid land row was stale. No causal assignment of the
historical jumps was made.

### Generation smoke check

On the generation change, generate seed 982386171 with node density 1 and
otherwise standard Python generation options. Set `split_method` to
`rift_lines` as the viewer does. Fork the same exact opening save twice.
Restore `rift_line_params = {}` on one copy and leave the other unchanged.
Step each copy for 10,000 years with climate enabled.

| First step of a new world | Original law | Generated settings |
|---|---:|---:|
| Plates accumulating strain, all sizes | 1 | 6 |
| Area-integrated strain, all sizes (km²) | 26.35 | 1,265.28 |

The new world is a different experiment from the 85.06 Myr replay.
This large initial response verifies that the parameters reach the simulation
and makes long-run checks for excessive fragmentation especially important.
Neither the age nor the size requirement was relaxed. Both runs logged lake
and glacier depth-cap warnings.
