# #1285 validation: groundwater bypass, lake sediment capture and basin fill

Preregistered in https://github.com/adubey/mantle-bloom/issues/1285#issuecomment-7918933671 before any run.
Seepage (PR 2 of the plan) is not implemented, so arm A4 does not exist and "the stack" is bypass + capture + fill.

Code: PR 1 (#1293, merged) and PR 3 (#1294, this branch, head `d0725c63` plus this directory).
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

## Verdict against the preregistered thresholds

| Check | Result | Verdict |
|---|---|---|
| A6 (`all_off`) equals A0 (`control`) | lake area and volume, ocean discharge and ocean export identical at steps 1, 10, 20 on all 10 seeds. The `rain_m3` ledger scalar differs by 1 ulp in 2 of 120 reads (the sum is now formed from the unrelocated runoff, not `runoff + melt - melt`); no state differs | met, with that footnote |
| `replay-ab` on loaded saves | state hash and hydrology hash identical over 2 steps on the mature seed-443034896 save and the ETOPO Earth save, branch against origin/main (`replay/`) | met |
| Runoff / land-water conservation <= 1e-9 | worst |residual| / rain = 4.9e-16 (A), about 1e-16 (B, C), every arm | met |
| Sediment ledgers | rock residual 0 to 1e-16 in cohort B; see "the 2.2e-4 rock residual" | met |
| A2 (bypass + capture, no fill) step-20 lake area -17% to -21% | -17.7 +/- 5.5% (sd over 10 seeds; per seed -3.7 to -24.4) | met |
| Groundwater alone cuts step-20 lake area by >= 15% | **bypass alone** (`no_fill` against `control`): -17.7%, met. **As framed in the plan** (`full` against `no_bypass`, A1 against A3): +11.4 +/- 38.6%, not met | met as the bypass alone; **not met as A1 against A3** (see "interaction") |
| Fill cuts cohort B step-1 lake share by >= 50% | 5.74% -> 1.96% (-66%), every seed (control 4.9-7.0%, full 1.7-2.2%) | met |
| Ocean discharge decomposition within 1% of control export | gap 0.000 at steps 1, 10, 20 (A) and 1, 26, 30 (B); counts rain, melt, dry ET, lake evaporation and sublimation, river evaporation and storage | met |
| Median step time within +10% | A: 1.65 s `full` against 1.74 s `control`; B: 5.9 s against 6.0 s | met |
| Generation time within +20% | A: 10.3 s against 9.2 s (+12%); B: 16.8 s against 15.8 s (+6%) | met |
| Prediction: B steps 26-30 lake share below probe B's 3.2-3.6% | 3.13-3.26%, at the low end of the probe-B range, not clearly below | **not met** |
| Prediction: fill raises less land than probe B's 3.7-6.4% | A: 3.5% (1.7-4.6% by seed); B: 3.7% | met in A, equal in B |

## What each mechanism does (cohort A, step 20, change in land lake area against `control`, mean +/- sd over 10 seeds)

| Arm | Step 1 | Step 10 | Step 20 |
|---|---|---|---|
| `no_fill` (bypass + capture) | -17.0% | -18.0% | -17.7 +/- 5.5% |
| `no_bypass` (fill + capture) | -56.4% | -59.2% | -58.2 +/- 10.5% |
| `no_capture` (fill + bypass) | -53.9% | -55.0% | -53.9 +/- 8.3% |
| `full` | -52.5% | -56.2% | -56.5 +/- 8.0% |

Steps 1 and 10 are ratios of the arm means; step 20 is the mean of per-seed ratios.

Lake share of land: `control` 6.0% -> 7.3% (steps 1 -> 20), `full` 2.9% -> 3.2%, `no_fill` 4.9% -> 6.0%. Lake bodies:
`control` 279, `full` 151, at step 20. Lake volume and the largest body fall with them (JSON).

- **The fill is the large lever.** It removes about half the lake area at step 1 and the effect persists to step 20.
  Fill alone (`full` against `no_fill`): -46.9 +/- 10.1%.
- **The bypass is a steady 17-18%,** in line with the #1208 sweep's -19.0 +/- 1.6%. Moved water is 5.5% of rain
  (60% of the bare-ground rain runoff, D1); 18% of it reaches the sea directly as submarine groundwater discharge because the
  basin's rim opens onto the ocean (decision D5), the rest re-enters rivers.
- **Capture is small and noisy:** `full` against `no_capture` -4.7 +/- 12.3% at step 20.
- **Interaction.** Bypass and fill overlap. With the bypass on, the fill raises 3.5% of land (`full`); without it,
  4.9% (`no_bypass`), because fewer basins overflow once 60% of runoff goes underground (D7). So the two do not add:
  `full` against `no_bypass` is +11% +/- 39% across seeds (ratio of areas by seed 0.78-2.10). This is why the
  plan's "A1 against A3 cuts >= 15%" reading fails, though the bypass alone passes. **Owner decision:** whether the
  threshold is read as the bypass alone (met) or on top of the fill (not met, and the fill already does the work).
- Cohort B shows the same: lake share of land 5.7% -> 7.5% (steps 1 -> 26-30) in `control`, 2.0% -> 3.2% in `full`.
  Lakes still regrow after the fill (+1.2 to +1.3 points over 30 steps, as in the #1279 probe's 1.2-1.7), which the
  bypass does not absorb. Earth's ~2% is not reached.

## The fill (what the terrain pays)

Cohort A (10 seeds): raised 3.5% of land (1.7-4.6% by seed), mean raise 74 m, 4.1 passes, converged on every
seed, backing error 4.5e-12 m at worst. Cohort B (4 seeds): raised 3.7%, mean 84 m, maximum 1,020 m, 5.5 passes,
converged, p95 backing error 2.0e-12 m, land above sea level 0.9991 of before. Closed depressions over 1 m deep
fall from 7.3% to 4.4% of land (over 100 m: 2.1% to 1.3%), against Earth's ~10%: the fill over-smooths, as the plan
warned. Not gated.

## Cohort C (premade Earth, no fill)

Premade worlds are not cratons-first, so the fill does not run (D6); bypass + capture only. Land lake area at step
20 is -6.2% against `control`, 12.4% of land against 13.2%: this world starts with far more lake than Earth
(about 2%), which the lever barely moves, and the plan does not promise it would. Ocean discharge 3.28e6 against
3.27e6 m^3/s (+0.4%). Named mouths at step 20 (m^3/s, `control` -> `full`): Mississippi 96,102 -> 98,087;
Ganges 8,513 -> 8,747; Yellow 1,627 -> 2,460. Conservation about 1e-16. Mouth discharge is read as the maximum
within 4 degrees (the method of `analysis/issue1208/probe_arms.py`), not a gauge value.

## The 2.2e-4 rock residual

The #1279 probe reported a rock residual of 2.2e-4 that nobody investigated. It is pre-existing, not caused by
capture: cohort A seed 204924154 at step 10 shows 2.185e-4 in **both `control` (origin/main) and `all_off`**, and
the same seed has several 1e-5 to 2e-5 residuals in `control` on other seeds (`rock_residual_frac` is
`(removed - deposited - terminal) / removed`). The capture and fill arms have equal or smaller values. It remains an
unexplained erosion-budget residual on some seeds; this work neither causes nor fixes it.

## Not done / caveats

- Seepage (PR 2) and its arm A4; the plan's unlimited-reach default for the bypass was not varied (`groundwater_reach_km`).
- Ten seeds per arm in cohort A and four in B; the sd above is across seeds. The `full` against `no_bypass`
  comparison is dominated by a few seeds (JSON per seed).
- The gate inconsistency D8 (the breach gate still reads full runoff) is unchanged.
- Cohort B first-pass runs used an incomplete discharge decomposition (it omitted lake sublimation, a 2.9% gap) and
  were rerun with the corrected driver; only the corrected runs are kept here.
