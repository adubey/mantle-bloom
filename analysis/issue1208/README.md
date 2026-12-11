# Issue 1208: do spurious Earth-map lakes come from missing land water storage?

Exploration tracker: [#1208](https://github.com/adubey/mantle-bloom/issues/1208). Evidence for the
2026-12-09 revision of [RFC 0016](../../rfc/0016-effective-land-water-store.md). Every run starts from one
ETOPO-2022 world, `earth-etopo2022` (SHA-256 `a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`),
on origin/main `022ac4dc`, with production defaults, and is deterministic (the control was run twice and
reproduced exactly). The save is not in the repository. All lake and land-water ledger residuals are
under 3e-14 of their input.

Regenerate one arm (arms: `control`, `single20k`, `runoff-half`, `leak`, `fine`, `lake-fine`, `step5k`,
`step2k`, `outlet`, `outlet-all`, `outlet-fine`):

```bash
backend/.venv/bin/python -I analysis/issue1208/probe_arms.py <earth-etopo2022.bloom> --arm <arm> --out <dir>
```

The arms are monkeypatches of the running process (`runoff-half`, `leak`) or existing knobs
(`outlet*` use `river_substeps`, `lake-fine` sets `lake_step_years` and `lake_stop_mode`). They are
causal probes of a mechanism, not candidate fixes. `leak` adds 0.3 m/yr to lake evaporation, so its
water is lost, not returned downstream. The reference stepped save used for the first look was made with
two 10,000-year steps; the control does not reproduce its counts (316 bodies and 4.36 Mkm² against 282
and 3.5 Mkm²), cause unknown, so comparisons are between arms.

`lake_budget_decomposition.py` and `step0_pits_and_runoff.py` are the read-only first-look scripts
(they take two save paths and were run on the reference stepped save, which is not in the repository).

## Results (final step of each arm)

| Arm | Schedule | Bodies | Land lake area, Mkm² | Ocean discharge, 10⁶ m³/s | JSON |
|---|---|---|---|---|---|
| single20k | 1 × 20 kyr | 309 | 4.33 | 1.52 | `single20k.json` |
| control | 2 × 10 kyr | 316 | 4.36 | 1.47 | `step3/control.json` |
| runoff × 0.5 | 2 × 10 kyr | 306 | 3.93 | 0.88 | `runoff-half.json` |
| lake loss 0.3 m/yr | 2 × 10 kyr | 285 | 3.63 | 1.45 | `leak.json` |
| lake solve at 100-year slices, no early stop | 2 × 10 kyr | 316 | 4.36 | | `step3/lake-fine.json` |
| 4 × 5 kyr | 4 × 5 kyr | 371 | 6.04 | | `step3/step5k.json` |
| 10 × 2 kyr | 10 × 2 kyr | 376 | 5.76 | | `step3/step2k.json` |
| 20 × 1 kyr | 20 × 1 kyr | 394 | 6.11 | 1.71 | `step3/fine.json` |
| outlet bound, threatened pits | 2 × 10 kyr | 284 | 3.54 | 1.48 | `step4/outlet.json` |
| outlet bound, every pit | 2 × 10 kyr | 250 | 2.87 | 1.46 | `step4/outlet-all.json` |
| outlet bound, threatened pits | 20 × 1 kyr | 339 | 4.47 | 1.66 | `step4/outlet-fine.json` |

Named-basin lake area (within 6° of the point, km²), control against outlet and outlet-all: Pannonian
325,000, 282,000 and 275,000; Columbia 240,000, 67,000 and 67,000; Amazon East 155,000, 155,000 and
84,000; Amazon West 201,000, 163,000 and 75,000; Lower Egypt 150,000, 13,000 and 13,000.

Depth structure of the control: 25% of lake area is under 5 m deep, 39% under 10 m and 13.5% over 100 m;
19% of lake volume is in bodies deeper than 1,000 m. The lake-tier depth cap (1,800 m) binds on 4–7
bodies per step.

First look at the reference stepped save: 85% of lake-node supply is dry-area Fu–Budyko runoff, 13%
rain on the lake and 1.4% meltwater; mean precipitation over lake nodes is 276 mm/yr; 43% of bodies
(1.5 Mkm², mostly one to three nodes) show supply below open-water evaporation at their current area, but that
figure is unreliable: the supply field excludes water spilling in from upstream lakes (see step 5).
The pit census at step 0 was uninformative because the depression hierarchy counts every local minimum as
a closed pit (1,198 of 1,208 land leaves).

## Step 5: lake fill times and lateral capacity

`lake_timescales.py`; results in `step5/lake_timescales.json`. Control (2 × 10 kyr), run twice with the
world's own lake settings: default (1,000-year slices, stop when settled) and 100-year slices with no
early stop. The recorder wraps the lake solve's slice update and records total lake volume after every
slice. Preregistered on #1208 before the run.

**Filling from the empty map (step 1).**

| Lake slices | To 50% of final volume | To 90% | To 99% | Final volume, km³ |
|---|---|---|---|---|
| 1,000 years (default; 7 of 10 slices run, then the rest lumped) | 1,000 | 2,000 | 6,000 | 422,885 |
| 100 years, no early stop | 200 | 1,200 | 4,700 | 424,069 |

Lake volume after step 2 is 283,000 km³ (283,082 and 283,046 for the two settings), a third below step 1.
Preregistered prediction for the 100-year run (90% within 1,000 years) was missed by 200 years; the 1,000-year
prediction (90% within 3 slices) and agreement of the final states held (0.3%).

**Per-lake time scales** (316 bodies; fill time is final volume over supply minus open-water evaporation
on annual-mean temperature, so only bodies with positive net supply have one). Of 316 bodies, 124 have net supply
at or below zero by this estimate; that is partly an artefact, because the supply field excludes spill from upstream
lakes.

| Quantity | 10th / 50th / 90th percentile |
|---|---|
| fill time, years | 8 / 46 / 307 |

73% of bodies fill in under 100 years, 96% in under 1,000, none in over 10,000.

**Aquifer response time** `S_y L² / (π² T)`, `S_y` = 0.1 (assumed), years:

| T, m²/s | L = 10 km | 50 km | 100 km |
|---|---|---|---|
| 1e-1 | 0.3 | 8 | 32 |
| 1e-2 | 3 | 80 | 320 |
| 1e-3 | 32 | 800 | 3,200 |
| 1e-4 | 320 | 8,000 | 32,000 |

**Lateral capacity.** Upper bound on steady seepage `T (Δh / ℓ) W` as a share of each lake's external supply.
`Δh` is the lake level minus the lowest ground within the stated number of rings of nodes (the first run used one
ring, where a lake filled to its rim has `Δh` = 0 and every share came out as zero, so it is not used), `ℓ` the distance
to that node and `W` the perimeter of a circle of equal area. `T` is an assumed range. Median head 99 m at two rings
and 240 m at three.

| Rings | T, m²/s | Median share of supply | Share of bodies losing at least 10% |
|---|---|---|---|
| 2 | 1e-3 | 0.1% | 2% |
| 2 | 1e-2 | 1.1% | 15% |
| 2 | 1e-1 | 10.5% | 51% |
| 3 | 1e-3 | 0.2% | 2% |
| 3 | 1e-2 | 1.8% | 21% |
| 3 | 1e-1 | 18.1% | 61% |

Transmissivity needed for half of a lake's net supply (bodies with net supply above zero): median 0.17 m²/s
(two rings, 175 bodies) and 0.13 m²/s (three rings, 185 bodies).

## G2b lag screen

`lag_probe.py`; results in `g2b/tau<τ>-<schedule>.json`. Preregistered on #1208 before the run. A linear store of
time constant `τ` sits between dry-area runoff and lake supply inside the lake solve's 100-year slices (no early
stop), empty at step 1 and carried across steps; wet-cell rain and meltwater are not lagged. Because the node set
changes by about 40 nodes per step, the store is carried by moving each old node's volume to the nearest new node,
which conserves it. The first attempt stopped on that node-count change and is not reported. Store identity
(input = delivered + change in store) holds to 1e-15 in every arm; the lake ledger closes to 7e-14; the
land-water ledger shows a residual of 7e-6 to 1e-3 of input, equal to the water held in the store, as expected.

| Schedule | τ, years | Bodies | Land lake area, Mkm² | vs control | End lake volume, km³ | Step-1 time to 50% / 90% of volume | Store at end, 10⁶ km³ |
|---|---|---|---|---|---|---|---|
| 2 × 10 kyr | control | 316 | 4.3613 | | 277,574 | 200 / 1,200 | |
| | 10 | 316 | 4.3613 | 0.000% | 277,574 | 200 / 1,200 | 0.48 |
| | 100 | 316 | 4.3613 | 0.000% | 277,574 | 300 / 1,300 | 4.8 |
| | 1,000 | 316 | 4.3613 | 0.000% | 277,575 | 700 / 2,700 | 47.6 |
| 20 × 1 kyr | control | 394 | 6.1176 | | 375,679 | 200 / 500 | |
| | 10 | 396 | 6.1223 | +0.08% | 381,786 (+1.6%) | 200 / 500 | 0.53 |
| | 100 | 393 | 6.1177 | +0.00% | 376,141 (+0.1%) | 200 / 500 | 5.3 |
| | 1,000 | 391 | 6.1722 | +0.89% | 383,384 (+2.1%) | 300 / 700 | 53.4 |

On 20 × 1 kyr the response is not monotonic in `τ`, so the 1.6–2.1% volume differences are of the order of the
run's own sensitivity; no sham arm was run. Lake volume by step for control and `τ` = 1,000 years (10³ km³):
617, 333, 294, 481, 423, 375, 359, 371, 354, 354, 352, 369, 363, 357, 362, 377, 362, 365, 359, 376 against
522, 285, 271, 519, 526, 458, 428, 428, 400, 387, 377, 387, 377, 372, 370, 388, 377, 369, 365, 383.

Predictions: (1) settled area within 2% for every τ: held (largest 0.89%). (2) time to 90% lengthens by about τ:
held (0, +100 and +1,500 years for τ of 10, 100 and 1,000). (3) the store holds under 2% of lake-side water:
ill-posed, since a store with constant inflow holds inflow × τ; it is 1.7, 17 and 170 times the lake volume.

## Köppen probe of transpiration recycling (PR #1207's baseline)

Question: on the Earth map at age 0, does recycling from a root-zone store's transpiration, or from unstressed (groundwater-fed) transpiration, improve Köppen agreement with Beck 1991–2020 over PR #1207's baseline? Preregistration and its amendment are on [#1208](https://github.com/adubey/mantle-bloom/issues/1208). Script: `koppen_transpiration.py`. Results: `koppen/arms.json` (none, biome and shams), `koppen/transp.json` (the two transpiration arms), `koppen/control.json` (the control alone, before the arm run).

Setup: PR #1207 head `d6b64510`, `earth-etopo2022.bloom` (SHA-256 `a707bbd6…25b7`), climate density 4, production two-layer moisture, the #1192 classifier arm `modelled_t_modelled_p` at `7ca1402e`, 160,000 points. Only the recycling fraction changes, spun up at age 0 until land rain moves by under 0.5%. The Rust solver was rebuilt from the PR's source for this probe. The transpiration fraction is clipped to the humidity solver's accepted range, 0 to 0.35 (an amendment after the first attempt was rejected as invalid forcing).

| Arm | Exact, % | Major group, % | Near, % | Land rain, mm/yr | Pixels at the 0.35 cap |
|---|---:|---:|---:|---:|---:|
| none (#1207 baseline) | 18.14 | 40.09 | 56.91 | 1,101 | |
| biome proxy (production) | 18.09 | 40.25 | 56.96 | 1,085 | |
| biome × 0.98, × 1.02 (shams) | 18.09 / 18.09 | 40.25 / 40.24 | 56.96 / 56.96 | 1,085 | |
| transpiration, G1a central | 17.88 | 39.84 | 55.82 | 1,075 | 30% |
| unstressed transpiration (groundwater upper bound) | 18.01 | 39.90 | 55.56 | 1,072 | 76% |

Result against the preregistered rule: transpiration recycling does **not** improve Köppen agreement. It is 0.25 points lower in major group than the baseline and 0.41 lower than the biome proxy, with near agreement 1.1 points lower than both. The rule required a gain of at least 2 points over both. Prediction 2 (a change under 2 points) held; the expected small gain did not appear. The unstressed arm, an upper bound on any benefit from groundwater-fed plants within the solver's recycling limit, is no better. Every recycling arm lowers area-weighted land rain by 1.5% to 2.6% relative to no recycling. The control reproduces #1207's published numbers exactly.

What this does and does not show: it is one world at age 0, in sample against Beck, with deterministic single runs. The shams moved major group by 0.01 points, so differences of tenths of a point are above the probe's sensitivity but are small against the 40-point gap to Earth's own classification (77.78% major group from observed inputs). The recycling field is capped at 0.35, so the unstressed arm is not a full groundwater test. Lake seepage (RFC 0016 Part 2) has no channel to rain or temperature and was not tested. Per-class changes were not analysed.

## Köppen agreement after several water steps

Follow-up to the age-0 probe, at the owner's request: groundwater and transpiration can only matter as water builds up, so the world is stepped. Preregistration: [#1208 comment](https://github.com/adubey/mantle-bloom/issues/1208#issuecomment-7581028552). Script: `koppen_water_steps.py`; results (annual land-error blocks removed for size): `koppen-water/`.

A water step is `step_world` with plate movement off, 1,000 years, ten steps from the empty-lake Earth map, 100-year lake slices without early stop in every arm, on PR #1207's head `d6b64510`. Scored after steps 1, 2, 3, 5 and 10 with the #1192 classifier's `modelled_t_modelled_p` arm. One deterministic run per arm. `leak` and `lag` are scratch stand-ins for groundwater loss and lag (0.3 m/yr unreturned lake loss; a 1,000-year linear store between land runoff and lakes), not the RFC's Part 2 law.

Major-group agreement, %, with land lake area in Mkm² in brackets:

| Arm | Step 1 | Step 2 | Step 3 | Step 5 | Step 10 |
|---|---:|---:|---:|---:|---:|
| base | 39.66 (10.87) | 40.04 (10.94) | 38.29 (11.23) | 39.87 (11.23) | 39.89 (11.39) |
| sham, runoff × 0.998 | 39.66 | 40.05 | 38.29 | 39.86 | 39.98 |
| transpiration (G1a store) | 39.60 (10.69) | 39.48 | 38.10 | 39.66 | 39.78 (11.06) |
| unstressed transpiration | 39.70 (10.57) | 39.53 | 38.07 | 39.71 | 39.80 (11.02) |
| lake loss 0.3 m/yr | 39.66 (9.56) | 40.09 | 38.31 | 39.88 | 39.92 (9.99) |
| 1,000-year runoff lag | 39.66 (8.56) | 40.09 | 38.31 | 39.90 | 39.99 (11.61) |
| transpiration + loss + lag | 39.60 (7.67) | 39.53 | 38.18 | 39.75 | 39.73 (9.70) |

Near-match agreement at step 10: base 56.80, transpiration 55.79, unstressed 55.62, loss 56.73, lag 56.85, all three 55.67.

Result against the preregistered rule: **no arm improves Köppen agreement.** No arm gains 2 points in major group at step 5 or step 10; the largest gap from `base` is −0.21 points, and the sham moves major group by at most 0.09. The two transpiration arms and the combined arm lose about 1 point of near agreement, as at age 0. The accumulation reading is not supported: for the combined arm the gap to `base` is −0.06 at step 1 and −0.16 at step 10, a change of 0.10 against the 1 point required. Predictions 1 to 3 held.

What it does show about water: the loss arm cuts land lake area by 12% at step 10 (and by 12% at step 1), and the lag arm starts 21% low at step 1 and is 2% above `base` by step 10, a transient that has gone by step 5, as in G2b. Neither changes land rain: it is within 0.2% of `base` at every checkpoint for those two, because lakes enter the humidity solve only through land water fraction.

Caveats, in order of importance:

- **A step-3 dip in every arm.** Land rain jumps from about 1,100 to 1,190 mm/yr between steps 2 and 3 in every arm, and major group drops by about 1.7 points at step 3, then recovers. The cause is not found (the lagged-rain history is one candidate). It is larger than any arm effect, so single checkpoints are noisy at about that size; the arm-minus-base gaps are paired and small, which is why they are still readable.
- **Lake area is large.** `base` holds 10.9 to 11.4 Mkm² of land lake after 1,000 years and stays there, against 4.36 Mkm² in the earlier 2 × 10 kyr control with plates on. The differences in step length, lake slice, early stop and plate movement are not separated here, so this probe's lake areas are not comparable with the earlier tables.
- The ledger closure checks named in the preregistration were not recorded by this script, so no arm is shown valid on them; the same patches closed in G2b and the earlier probes.
- One world, in sample against Beck, ten kyr of water steps; the groundwater arms are proxies. Recycling is capped at 0.35 by the solver.

## Rainfall partition table and a transporting groundwater store (ten water steps)

Preregistered on #1208 (comments 7593011294, amendments 7593119316 and 7593194185). Script `koppen_rain_table.py`, JSON in `rain-table/`, captures outside Git. Same setup as the water-step probe: Earth map, ten 1,000-year water steps, plates off, 100-year lake slices, PR #1207's head `d6b64510` with the humidity solver's recycling limit lifted from 0.35 to 0.9 (Python check and Rust kernel, scratch worktree only), scorer 7ca1402e. The baseline and sham rows are the earlier water-step run.

Law: drainage = Fu-Budyko runoff with potential evaporation `K·(300 + 60 T)`, K = 1.153 calibrated on Beck's observed land climate so that Earth's rain-weighted ET share is 65 %; the same K is applied to the model's climate. Drainage splits 22.5 : 12.5 into direct runoff and recharge. Evapotranspiration returns to the air as that ET share of lagged rain. Aquifer: capacity 20 m, overflow to the node's runoff, ocean nodes sink, optional diffusion with a receiver-headroom factor (1 − s). Self-test: a point pulse matches 4Dt within 2 % at 1,000, 2,000 and 5,000 years on the 124,564-node Earth graph (median spacing 70.9 km).

Major-group Köppen agreement, % (land lake area, Mkm², in brackets):

| Arm | Step 1 | Step 3 | Step 5 | Step 10 |
|---|---|---|---|---|
| baseline (current model) | 39.66 (10.87) | 38.29 | 39.87 | 39.89 (11.39) |
| sham, runoff × 0.998 | 39.66 | 38.29 | 39.86 | 39.98 |
| table, recharge returned at once | 38.88 (9.58) | 38.03 | 39.71 | 39.60 (10.77) |
| table, local store | 38.88 (9.39) | 38.03 | 39.73 | 39.61 (10.75) |
| table, store + diffusion, 200 km | 38.88 (9.38) | 38.03 | 39.71 | 39.62 (10.69) |
| table, store + diffusion, 400 km | 38.88 (9.36) | 38.03 | 39.71 | 39.62 (10.37) |

Near agreement falls from 56.8 % to 52.0 % in every table arm, and land rain falls from 1,193 to about 1,116 mm/yr at step 10.

Realised partition on the model's own climate at step 10 (share of land rain): ET 29 %, direct runoff 45 %, recharge 25 %. The table's 65 % ET is reproduced on Earth's observed climate by construction, but not on the model's, because its rain is spiky and wet-tailed (calibrating on the model's rain gives K = 9, which makes ET nearly equal to rain in ordinary cells; not run). Store ledger closure is below 1e-16, and the store holds 0.83–1.24 million km³ with 22–33 % of nodes saturated. Transport sends 0.12 to 0.36 million km³ over ten steps into the sea (about 0.5 % and 1.4 % of recharge).

Reading: no table arm beats the baseline (preregistered rule: at least +2 pp at steps 5 and 10; the arms are 0.2 to 0.3 pp below). The store and its transport do not matter for Köppen: local against direct differs by at most 0.02 pp, and 200 km against none by 0.02 pp, both below the 0.5 pp rule. Lake area differs from the no-store arm by under 0.1 Mkm² except the 400 km arm (−0.4 Mkm², about 4 %), below the 10 % rule. The drop against baseline comes from the changed recycling law (lower recycling in the wettest cells and a different split in dry ones), not from the aquifer.

Caveats: one world, scored in-sample; the first `transport-wide` run silently reused D = 2×10⁶ because an edit removed its override (identical digits exposed it; kept as `INVALID-...` locally, rerun once); the aquifer's capacity, 100 m depth, overflow rule and the (1 − s) preference are untested design values; the transpiration and direct-evaporation split is not modelled (both are the same recycling); the step-3 dip remains in every arm.

## Forcing most land rain to evapotranspiration (ten water steps)

Preregistered on #1208 (comment 7593998144). Same setup, commit and baseline as the rainfall-table probe; script `koppen_rain_table.py` arms `et65`, `et80`, `uniform65`; JSON in `rain-force/`. No aquifer in these arms.

| Arm | Realised ET share of land rain, steps 1 / 5 / 10 | Major group, step 5 / 10 | Near, step 10 | Land rain, step 10 | Lake area, step 10 |
|---|---|---|---|---|---|
| baseline | 29 % (opening climate) | 39.87 / 39.89 | 56.8 | 1,193 mm | 11.39 Mkm² |
| table law (K = 1.15) | 35 / 29 / 29 % | 39.71 / 39.60 | 52.0 | 1,116 | 10.77 |
| `et65` (K = 9.07) | 87 / 81 / 81 % | 39.58 / 39.61 | 54.8 | 983 | 8.52 |
| `et80` (K hit its 20 limit) | 96 / 96 / 95 % | 40.34 / 40.11 | 55.3 | 920 | 8.39 |
| `uniform65` | 65 / 65 / 65 % | 39.88 / 39.87 | 55.4 | 1,066 | 12.20 |

Validity: `et80` is not an 80 % arm. Its bisection reached the upper limit K = 20 and gave about 96 % ET, so it is a "nearly all rain evaporates" arm. `et65` was calibrated on the opening climate-grid rain, but the hydrology's node rain and later steps give 81–87 %. Only `uniform65` sits at its target. Rain = runoff + dry_et per call holds in every arm (the ledgers are the same code path as before).

Reading: no arm improves major-group Köppen by the preregistered +2 pp at steps 5 and 10; the best is `et80` at +0.47 and +0.22 pp. Near agreement stays 1.5–2 pp below baseline. Predictions that failed: land rain did not rise (it fell 11 to 23 %), and lake area fell 25–26 % in `et65` and `et80` but rose 7 % in `uniform65`, because a uniform 35 % drainage sends water to arid cells where the Budyko law gives almost none.

Probable cause of the rain drop, not yet verified: the LFPM kernel books net rain as `(1 − recycling)·fallout` (`backend/rust/src/lfpm.rs`, ledger), so the climate's reported precipitation is net of recycling. If so, raising recycling lowers reported rain, and the ET fractions here are being applied to net rain. Check before using the recycling coupling in the RFC.

Caveats as before: one world, in-sample, the step-3 dip is in every arm, and ET forcing is a diagnostic rather than a physical claim.

## Rerun with the corrected recycling mapping (ten water steps)

Preregistered on #1208 (comment 7594756294). The kernel books the land's rain as net rain, `(1 − recycling) × fallout × cloud` (`climate_moisture.py`), so a land evapotranspiration share `e` of it needs `recycling = e / (1 + e)`. The earlier table and forced-ET probes used `recycling = e`, which returned about `e × gross` to the air while hydrology removed `e × net`. This rerun changes only that mapping (and the scratch solver limit, now 0.5, matching PR #1212; the K bracket rises to 200). Script `koppen_rain_table.py`, JSON in `rain-fix/`. Same Earth map, steps, commit `d6b64510`, scorer, baseline and sham. The run happened while another agent's simulation held memory, on the user's instruction to override the compute budget.

| Arm (old mapping → corrected) | Major group, step 5 / 10 | Near, step 10 | Land rain, step 10 | Lake area, step 10 | Realised ET share, step 10 |
|---|---|---|---|---|---|
| baseline | 39.87 / 39.89 | 56.8 | 1,193 mm | 11.39 Mkm² | n/a |
| table law (K = 1.15) | 39.71 / 39.60 → 39.70 / 39.77 | 52.0 → 55.1 | 1,116 → 1,164 | 10.77 → 10.66 | 29 → 35 % |
| `uniform65` | 39.88 / 39.87 → 39.57 / 39.83 | 55.4 → 55.8 | 1,066 → 1,146 | 12.20 → 12.33 | 65 % |
| `et65` (K = 9.07) | 39.58 / 39.61 → 39.66 / 39.96 | 54.8 → 55.4 | 983 → 1,132 | 8.52 → 8.41 | 81 → 82 % |
| `et80` (K = 23.9) | 40.34 / 40.11 → 39.91 / 40.05 | 55.3 → 55.5 | 920 → 1,119 | 8.39 → 7.91 | 95 % |

Reading: the mapping fixes the rain. Land rain is within 2.5 to 6 % of baseline in every arm, where the old mapping lost 6 to 23 %, and near agreement recovers about 1.5 to 3 pp. Major-group Köppen still does not improve: the gaps to baseline at steps 5 and 10 are −0.17/−0.12 (table law), −0.30/−0.06 (`uniform65`), −0.21/+0.07 (`et65`) and +0.04/+0.16 (`et80`), all far below the +2 pp rule and about the size of the sham's noise (≤ 0.09 pp) or its larger neighbours. Lake area follows drainage as predicted: `uniform65` +8 %, `et65` and `et80` −26 % and −31 %.

Predictions check: (a) land rain within ±10 % for the table law and `uniform65`: yes (−2 % and −4 %); `et65` and `et80` stayed below baseline: yes (−5 % and −6 %). (b) lakes: yes. (c) Köppen within ±2 pp and no arm clearing the rule: yes. Missed: `et80` should have reached about 80 % ET but reached 95 %, because K is calibrated on the opening climate-grid rain and the node-level hydrology later sees a different rain field (the same gap as `et65`: 65 % target, 82 % realised). The `e` cap at 1 is not the reason.

Caveats unchanged: one world, in-sample scoring, the step-3 dip in every arm, ET forcing as diagnostic, and the production biome recycling in the baseline is unchanged. The earlier uncorrected tables above stay as the record of the mapping error.

## Lake count and lake volume as the metrics (size-binned rerun)

Preregistered on #1208 (comment 7596402227). Köppen reads annual rain and temperature only, so it cannot see stored or transpired water except through rain; lake count and lake volume respond to the water balance directly. Same Earth map, ten 1,000-year water steps, plates off, 100-year lake slices, PR #1207's head `d6b64510`, solver limit 0.5, corrected recycling `e / (1 + e)` (PR #1212). Scripts `koppen_water_steps.py` (`base`) and `koppen_rain_table.py` (the others) now record lake sizes; JSON in `lakes/`. The baseline reproduces its earlier step-1 numbers exactly. `local` and `transport` are rerun with the corrected mapping (the earlier ones used the old one). A "small" lake is 1–2 nodes (median node area 4,382 km², so about 4,400–8,800 km²).

Step 10 (steps 5 and 1 in the JSON):

| Arm | Volume, 10³ km³ (step 1 / 5 / 10) | Volume vs base, step 10 | All lakes (1 / 5 / 10) | 1–2-node lakes (1 / 5 / 10) | Small lakes vs base, step 10 | 3–10-node lakes | > 10-node lakes | Volume in > 10-node lakes, 10³ km³ |
|---|---|---|---|---|---|---|---|---|
| base | 734 / 776 / 755 | — | 570 / 549 / 560 | 351 / 338 / 345 | — | 167 | 48 | 506 |
| table law (`direct`) | 704 / 725 / 720 | −5 % | 535 / 518 / 520 | 326 / 312 / 314 | −9 % | 164 | 42 | 477 |
| `uniform65` | 748 / 742 / 741 | −2 % | 696 / 666 / 670 | 459 / 429 / 427 | +24 % | 193 | 50 | 480 |
| `et65` | 592 / 589 / 580 | −23 % | 475 / 469 / 478 | 296 / 296 / 300 | −13 % | 147 | 31 | 359 |
| `et80` | 559 / 558 / 552 | −27 % | 453 / 449 / 456 | 289 / 292 / 291 | −16 % | 136 | 29 | 343 |
| `local` store | 697 / 725 / 720 | −5 % | 523 / 519 / 520 | 318 / 314 / 314 | −9 % | 164 | 42 | 477 |
| store + 200 km transport | 696 / 722 / 719 | −5 % | 521 / 517 / 520 | 316 / 312 / 313 | −9 % | 165 | 42 | 477 |

Earth reference: Messager et al. (2016) give about 1.43 million lakes of at least 10 ha and about 182 × 10³ km³ total volume (abstract-level figures; the paper text was unreadable here, sources quote 181.9, 182.9 and 187.9 × 10³ km³; reservoirs included). The model's baseline volume is 4.1 times that. No Earth target exists for the small-lake count at this grid size.

Rule check: the preregistered improvement rule (volume at least 25 % below base at steps 5 and 10, small-lake count no more than 25 % below) is met only by `et80` (−28 % at step 5, −27 % at step 10; small lakes −16 %). `et65` misses it narrowly (−24 % at step 5, −23 % at step 10). The aquifer rule: `local` and `transport` differ from `direct` by 0.0 % and −0.1 % in volume and by 0.0 % and −0.3 % in small-lake count, far below the 10 % threshold, so neither the store nor its transport matters. Predictions: baseline about 4× Earth (yes); no arm within a factor of 2 of Earth's volume (yes, best 552 × 10³ km³, 3.0×); small-lake count follows the total, highest in `uniform65`, lowest in `et65` and `et80` (yes); small lakes are most of the count (yes, 61–64 %); aquifer arms within 10 % of `direct` (yes).

Reading: the lake metrics separate the arms where Köppen did not, and what moves them is the share of rain that drains, not storage or transport of groundwater. About 63–67 % of the volume sits in the 28–50 lakes of more than 10 nodes, so total volume mostly tracks a few large basins and the small-lake count is a separate signal. Even the best arm holds 3 times Earth's volume, so ET forcing alone does not bring the lake volume to Earth's. Caveats: one world; a 71 km grid cannot hold Earth's small lakes; the step-3 dip is unexplained; the arms are diagnostics, not candidate designs; the compute budget was overridden by the user.
