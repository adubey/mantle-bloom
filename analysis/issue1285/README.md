# #1285 validation: groundwater bypass, lake sediment capture and basin fill

Preregistered in https://github.com/adubey/mantle-bloom/issues/1285#issuecomment-7918933671 before any run.
Seepage (PR 2 of the plan) is not implemented, so arm A4 does not exist and "the stack" is bypass + capture + fill.

Code: PR 1 (#1293, merged) and PR 3 (#1294, this branch). The fill-arm numbers below were re-run at the fixed head after peer review (kept basins held as flood seeds, planet radius, first-bootstrap channels reset before the second bootstrap, above-sea land ratio); `control`, `no_fill` and `all_off` are unaffected by those fixes and were kept.
Baseline `control` = detached worktree at `083bd153` (origin/main before #1293 merged; #1293 is inert on every
loaded save and with the options off). Drivers: `bin/debug/issue1285_cohort.py` (one world, one arm, compact JSON),
`bin/debug/issue1285_score.py` (paired aggregation), `bin/debug/issue1285_replay_hash.py` (bit-identity of a loaded
save). Raw per-run JSON is in `cohortA/`, `cohortB/`, `cohortC/`, `replay/`; the per-arm means are in each `summary.json`.

Arms are option settings on one branch: `full` (bypass 60%, capture, fill), `no_fill`, `no_bypass`, `no_capture`,
`all_off` (all four off). `control` is origin/main. Cohort A: seeds 204924154, 241238966, 271828182, 314159265,
751460621, 825170081, 1070159096, 1180873694, 1456841831, 2025224344; cratons-first, synthetic relief, density 2,
plates off, 20 steps of 10 kyr. Cohort B: seeds 910211954, 447276134, 997271774, 649658380; density 4,
keep-land-off-poles, `age_force_column`, the #1007 UI controls, plates on, 30 steps. Cohort C: the premade Earth sketch
(seed 21, as the app sends it), density 2, 20 steps.

## Decision: the bypass is switched on after generation (owner, 2026-12-21)

The first design applied the 60% bypass during generation, so the fill sized basins against `(1 - share)` of their
runoff (D7). On 30 worlds that left 15% **more** lake at step 20 than a fill without the bypass (`full` against
fill + capture: +15%, 95% interval +6 to +26%, 21 of 30 worlds; the 20 extra worlds are in `cohortA_extra/`):
the bypass shrank the fill (3.6% of land raised against 4.8%) and the bypass did not make up the difference.

The shipped design computes the fill with the bypass off and sets the share after generation finishes
(`generate_world_progress`). Arm `fill_then_bypass` (the driver's `full` arm now reproduces it bit for bit;
checked on seed 204924154). Cohort A, 10 worlds, step 20 against `control`, geometric mean with 95% bootstrap interval
(`full_*.json` in `cohortA/` are the **superseded** design, bypass during generation):

| Arm | Step 1 | Step 10 | Step 20 | Lake share at step 20 | Land raised |
|---|---|---|---|---|---|
| Fill + capture (`no_bypass`) | -56.8% (-64 to -48) | -62.0% (-70 to -54) | -63.1% (-71 to -56) | 2.89% | 4.8% |
| Fill + bypass + capture, bypass during generation (superseded `full`) | -53.2% (-61 to -44) | -56.0% (-61 to -51) | -56.1% (-60 to -52) | 3.28% | 3.5% |
| **Fill, then bypass + capture (`fill_then_bypass`, shipped)** | -65.4% (-72 to -57) | -70.5% (-77 to -64) | **-68.6%** (-76 to -62) | **2.44%** | 4.8% |

Against fill + capture (the plan's A1 against A3): -19.8%, -22.4%, **-14.9%** (-24 to +2) at steps 1, 10, 20; 9 of
10 worlds lower. Against the superseded design: -28.6% at step 20. Gate 6 is therefore met within 0.1 point at step 20
and clearly met at steps 1 and 10. The planned 30-world confirmation of this arm was cancelled by the owner.
Ocean discharge at step 20 is 1.05e6 m^3/s (superseded: 1.03e6), rock residual at most 1.2e-5. **Cohort B (4 worlds,
30 steps) and the numbers in the tables below for `full` were measured with the superseded design and have not been
re-measured for the shipped one.** Owner decisions recorded: gate 8 (widened water budget), gates 10 and 11
(marginal results) accepted.

## Verdict against the preregistered thresholds

| Check | Result | Verdict |
|---|---|---|
| A6 (`all_off`) equals A0 (`control`) | lake area and volume, ocean discharge and ocean export identical at steps 1, 10, 20 on all 10 seeds. The `rain_m3` ledger scalar differs by 1 ulp in 2 of 120 reads (the sum is now formed from the unrelocated runoff, not `runoff + melt - melt`); no state differs | met, with that footnote |
| `replay-ab` on loaded saves | state hash and hydrology hash identical over 2 steps on the mature seed-443034896 save and the ETOPO Earth save, branch against origin/main (`replay/`) | met |
| Runoff / land-water conservation <= 1e-9 | worst residual / rain about 1e-15 (lake ledger residual, every arm); the land-water ledger about 1e-16 | met |
| Sediment ledgers | rock residual 0 to 1e-16 on cohort B `full`; see "the rock residual" for cohort A | met on B; cohort A residual is pre-existing and also appears in `control` |
| A2 (bypass + capture, no fill) step-20 lake area -17% to -21% | -17.7 +/- 5.5% (sd over 10 seeds) | met |
| Groundwater alone cuts step-20 lake area by >= 15% | **bypass + capture with no fill** (`no_fill` against `control`; capture adds little, `full` against `no_capture` is -4.0%): -17.7%, met. **As framed in the plan** (`full` against `no_bypass`, A1 against A3): +23.9 +/- 40.1% (mean of per-seed ratios; ratio of arm means +12%), not met | met without the fill; **not met as A1 against A3, the arm pair that matches the shipped default** (see "interaction") |
| Fill cuts cohort B step-1 lake share by >= 50% | 5.74% -> 2.05% (-65%) | met |
| Ocean discharge decomposition within 1% of control export | **Preregistered formula** (export change plus change in lake evaporation, river evaporation, lake liquid and river storage): step 20 A -4.9% (steps 1 and 10: +2.6% and -4.6%), step 30 B -8.9%. **Not met as written.** The residual is the other water terms the arms differ in (sublimation, ice, rain, melt, dry-land ET); with them included the gap is below 1e-7 of control export at every step. The extended budget closes; the frozen one does not | **not met as preregistered**; met on the extended budget |
| Median step time within +10% | A: 1.82 s `full` against 1.73 s `control` (+5%); B: see `cohortB/summary.json` | met |
| Generation time within +20% | A: 10.95 s against 9.15 s (+20%, borderline); B: 17.5 s against 15.8 s (+11%) | met (A at the limit) |
| Prediction: B steps 26-30 lake share below probe B's 3.2-3.6% | 3.14-3.21%, at or just under the low end of the probe-B range | not clearly met (marginal) |
| Prediction: fill raises less land than probe B's 3.7-6.4% | A: 3.4% (1.7-4.6% by seed); B: 3.7% (2.7-5.4%) | met in A, equal in B |

## What each mechanism does (cohort A, step 20, change in land lake area against `control`, mean +/- sd over 10 seeds)

| Arm | Step 1 | Step 10 | Step 20 |
|---|---|---|---|
| `no_fill` (bypass + capture) | -17.3% | -18.2% | -17.7 +/- 5.5% |
| `no_bypass` (fill + capture) | -56.0% | -58.7% | -61.3 +/- 11.3% |
| `no_capture` (fill + bypass) | -52.8% | -54.6% | -53.6 +/- 7.7% |
| `full` | -52.8% | -54.6% | -55.5 +/- 7.4% |

Steps 1 and 10 are ratios of the arm means; step 20 is the mean of per-seed ratios.

Lake share of land: `control` 6.0% -> 7.3% (steps 1 -> 20), `full` 3.0% -> 3.3%, `no_fill` 4.9% -> 6.0%. Lake bodies:
`control` 279, `full` 153, at step 20. Lake volume and the largest body fall with them (JSON).

- **The fill is the large lever.** It removes about half the lake area at step 1 and the effect persists to step 20.
  Fill alone (`full` against `no_fill`): -45.6 +/- 10.0%.
- **The bypass is a steady 17-18%,** in line with the #1208 sweep's -19.0 +/- 1.6%. Moved water is 5.5% of rain
  (60% of the bare-ground rain runoff, D1); 18% of it reaches the sea directly as submarine groundwater discharge because the
  basin's rim opens onto the ocean (decision D5), the rest re-enters rivers.
- **Capture is small and noisy:** `full` against `no_capture` -4.0 +/- 2.4% at step 20.
- **Interaction.** Bypass and fill overlap. With the bypass on, the fill raises 3.5% of land (`full`); without it,
  4.8% (`no_bypass`), because fewer basins overflow once 60% of runoff goes underground (D7). So the two do not add:
  `full` against `no_bypass` is +24% +/- 40% across seeds (mean of per-seed ratios; ratio of areas by seed 0.83-2.24). This is why the
  plan's "A1 against A3 cuts >= 15%" reading fails, though the bypass alone passes. **Owner decision:** whether the
  threshold is read as the bypass alone (met) or on top of the fill (not met, and the fill already does the work).
- Cohort B shows the same: lake share of land 5.7% -> 7.5% (steps 1 -> 26-30) in `control`, 2.1% -> 3.2% in `full`.
  Lakes still regrow after the fill (+1.1 points over 30 steps, as in the #1279 probe's 1.2-1.7), which the
  bypass does not absorb. Earth's ~2% is not reached.

## The fill (what the terrain pays)

Cohort A (10 seeds): raised 3.4% of land (1.7-4.6% by seed), mean raise 76 m, 4.1 passes, converged on every
seed, backing error 3.2e-12 m at worst. Cohort B (4 seeds): raised 3.7% (2.7-5.4%), mean 84 m, maximum 1,020 m, 5.5
passes, converged, p95 backing error 2.0e-12 m. Above-sea land after against before the fill: 1.0 (the fill only
raises ground; an earlier version divided by a different land mask and printed 0.9973). Closed depressions over 1 m
deep fall from 7.3% to 4.4% of land in A and 8.1% to 5.0% in B (over 100 m: 2.1% to 1.4%, 2.0% to 1.3%), against
Earth's ~10%: the fill over-smooths, as the plan warned. Not gated.

## Cohort C (premade Earth, no fill)

Premade worlds are not cratons-first, so the fill does not run (D6); bypass + capture only. Land lake area at step
20 is -6.2% against `control`, 12.4% of land against 13.2%: this world starts with far more lake than Earth
(about 2%), which the lever barely moves, and the plan does not promise it would. Ocean discharge 3.28e6 against
3.27e6 m^3/s (+0.4%). Named mouths at step 20 (m^3/s, `control` -> `full`): Mississippi 96,102 -> 98,087;
Ganges 8,513 -> 8,747; Yellow 1,627 -> 2,460. Conservation about 1e-16. Mouth discharge is read as the maximum
within 4 degrees (the method of `analysis/issue1208/probe_arms.py`), not a gauge value.

## The rock residual

The #1279 probe reported a rock residual of 2.2e-4 that nobody investigated. It is pre-existing, not caused by
capture: cohort A seed 204924154 at step 10 shows 2.185e-4 in **both `control` (origin/main) and `all_off`**, and
other `control` seeds have 1e-5 to 2e-5 (`rock_residual_frac` is `(removed - deposited - terminal) / removed`).
`full` and `no_fill` peak at about 1.3e-5 and 2e-5. **`no_capture` (fill + bypass, capture off) shows 5.3e-4 and 8.5e-4
at step 20 on seeds 2025224344 and 241238966**, larger than `control`'s worst: the same unexplained budget residual
appears when lakes do not retain sediment, so it is not a capture defect and the capture default is not the cause.
It remains an unexplained erosion-budget residual on some seeds; this work neither causes nor fixes it.

## Not done / caveats

- Seepage (PR 2) and its arm A4; the plan's unlimited-reach default for the bypass was not varied (`groundwater_reach_km`).
- Ten seeds per arm in cohort A and four in B; the sd above is across seeds. The `full` against `no_bypass`
  comparison is dominated by a few seeds (JSON per seed).
- The gate inconsistency D8 (the breach gate still reads full runoff) is unchanged.
- The gate on the discharge decomposition is reported both as preregistered (missed) and extended (closed).
- Cohort B first-pass runs used an incomplete discharge decomposition (it omitted lake sublimation, a 2.9% gap) and
  were rerun with the corrected driver; only the corrected runs are kept here.
