# RFC 0023 Stage 3 Calibration Report & Gate S3 Triage (#1277)

- **Branch / Worktree:** `gemini/issue-1277-slab-forces-flow`
- **Selected Stage 3 Candidate (`i2_c3_z400_f0.6`):**
  `k_suction_scale = 1.0` (`1.2847832592769849e-28 rad/yr/N`), `z_att_m = 2,000 km`,
  `mantle_flow_multiplier = 0.0` (Flow Rung 1), `z_pull_m = 400 km`, `slab_pull_fraction = 0.6`,
  `slab_drag_scale = 1.5`, `slab_init_l_m = 150 km`, `slab_init_r_peak_n_per_m = 2.5e12 N/m` (Pull Rung 2),
  `slab_attached_flow = "split"`, `f_seed = 0.20`, `T_dead = 10 Myr`.
- **Gate S3 Verdict:** **FAIL** on the 20 development seeds after the pre-registered 3-iteration search budget.
  Per RFC 0023 Checkpoint 2 discipline, `heldout-seeds.json` and full-stepping seed `1208867245` were **not** run; stopping at Checkpoint 2 with the 5-way Gate Failure Triage below.
- **Compact data:** [stage3-calibration.json](file:///Users/adubey/Projects/Mantle-Bloom/worktrees/rfc-0023-issue-1277/analysis/rfc0023/stage3-calibration.json)

---

## 1. 20-Seed Development Confirmation (`i2_c3_z400_f0.6` vs. Paired `A0_20`)

All metrics are medians over 20 development seeds (`1 Myr` steps; counts over 20).

| Metric | Gate S3 Target | A0 (100 / 150 / 200) | Winner (50 / 100 / 150 / 200) | Status |
|---|---|---|---|---|
| `S1` (pulling share, once) | `0.10–0.30` | `0.399 / 0.382 / 0.393` | `0.354 / 0.367 / 0.382 / 0.365` | **FAIL** (`> 0.30`) |
| `two_sided_share` | `<= 0.20` | `0.431 / 0.457 / 0.480` | `0.003 / 0.005 / 0.002 / 0.004` | **PASS** |
| `S2` (plates <10% pulled area) | `>= max(0.35, A0+0.15)` (`0.384/0.363/0.428`) | `0.234 / 0.213 / 0.278` | `0.246 / 0.263 / 0.169 / 0.361` | **FAIL** (`+0.029 / -0.044 / +0.083`) |
| `mean_crust_speed` (cm/yr) | `3.0–5.0` | `3.09 / 2.73 / 2.97` | `3.06 / 2.82 / 2.91 / 3.45` | **FAIL** (`< 3.0` at 100/150) |
| `#998` accepted | `>= 10/20` at 50 Myr (reported 150, 200) | `8 / 10 / 9 / 11` | `4/20 / 3/20 / 7/20 / 7/20` | **FAIL** |
| `fastest / slowest` ratio | `<= 3.0` | `3.45 / 4.79 / 4.99` | `3.09 / 2.81 / 2.69 / 2.07` | **PASS** (at 100/150/200) |
| `slab_flow_saturation_share` | `<= 0.10` | `0.000` | `0.000 / 0.000 / 0.000 / 0.000` | **PASS** |
| `trench_age_all_median` (Myr) | `>= A0` (`9.0 / 9.5 / 9.0`) | `9.0 / 9.5 / 9.0` | `6.0 / 6.0 / 5.5 / 5.0` | **FAIL** (`p90 = 31–39`, `p1 = 35.5–40.2`) |
| `trench_age_fresh_median` (Myr) | `>= 30.0` at 150, 200 | `9.0 / 9.5 / 9.0` | `5.0 / 6.0 / 5.5 / 5.0` | **FAIL** |
| `fresh_trench_share` | `>= 0.30` at 200 | `1.000` | `0.977 / 1.000 / 1.000 / 1.000` | **PASS** |
| `plates` | `0.67–1.5× A0` (`18.8–42 / 25.5–57 / 31.8–71`), `<= 80` | `28.0 / 38.0 / 47.5` | `20.0 / 18.5 / 18.0 / 21.5` (`splits=16`) | **WATCH** (`12–35` w/ `splits>0`) |
| `non_attached_consumed_share` | Watch `<= 0.35` | `0.437 / 0.436 / 0.434` | `0.430 / 0.403 / 0.389 / 0.376` | **FLAGGED** (`> 0.35`) |
| `unfronted_routed_share` | `<= 0.05` | `0.018 / 0.018 / 0.018` | `0.011 / 0.015 / 0.017 / 0.017` | **PASS** |

- **Initial-inventory flow forcing share (20 seeds):** `0.332` at `50 Myr`, `0.129` at `100 Myr`, `0.042` at `150 Myr`, `0.003` at `200 Myr`.

---

## 2. Iterations 1–3 Screening Scorecard (`dev10`, `100 / 150 / 200 Myr`)

Matched 10-seed A0 baseline (`A0_10`): `S1 = 0.390 / 0.368 / 0.387`, `S2 = 0.296 / 0.213 / 0.278` (requires `0.446 / 0.363 / 0.428`), `age = 8.0 / 8.0 / 7.5 Myr`, `spd = 3.17 / 3.45 / 3.44 cm/yr`, `plates = 31.0 / 41.0 / 52.0`.

| Arm | `S1` (100/150/200) | `S2` (100/150/200) | `age_all` | `spd` (cm/yr) | `plates` | Notes |
|---|---|---|---|---|---|---|
| **Iter 1** | | | | | | |
| `c1_rung1_k1_z1000` | `0.400 / 0.371 / 0.359` | `0.220 / 0.273 / 0.372` | `2.5 / 2.0 / 2.0` | `3.18 / 2.94 / 2.68` | `20 / 24.5 / 32` | Slows `<3.0` |
| `c2_rung1_k2_z1000` (2 seeds) | `0.383 / 0.358 / 0.366` | `0.422 / 0.405 / 0.553` | `1.5 / 1.5 / 1.5` | `4.95 / 5.22 / 5.71` | `26 / 40 / 59` | Stopped early: `52%` sat (`>10%`) |
| `c3_rung1_k1_z2000` (I1 win) | `0.363 / 0.366 / 0.354` | `0.347 / 0.355 / 0.404` | `3.5 / 3.5 / 3.0` | `3.86 / 3.83 / 5.38` | `22 / 23 / 31.5` | Triggers Pull Rung 2 (`S1>0.30`, `S2<0.428`) |
| `c4_rung2_k1_z1000_bg1` | `0.357 / 0.373 / 0.381` | `0.280 / 0.237 / 0.256` | `4.5 / 4.5 / 3.5` | `3.32 / 3.16 / 3.15` | `21 / 25 / 27.5` | Random `bg=1` degrades `S2` |
| **Iter 2** (under `c3` flow) | | | | | | |
| `i2_c1_rung2` (1 seed) | `0.353 / 0.367 / 0.380` | `0.310 / 0.200 / 0.429` | `9.0 / 3.0 / 5.0` | `4.94 / 4.53 / 5.37` | `28 / 31 / 48` | Pruned: `#998=0/1`, `spd=5.37` |
| `i2_c2_rung2_damped` (`f=0.7,d=1.5`) | `0.365 / 0.358 / 0.350` | `0.271 / 0.366 / 0.374` | `5.0 / 5.0 / 4.5` | `3.64 / 3.32 / 3.87` | `20.5 / 22 / 24.5` | Late speed `ratio = 4.24 > 3.0` |
| **`i2_c3_z400_rung2`** (`z=400,f=0.6,d=1.5`) | `0.349 / 0.378 / 0.373` | `0.387 / 0.294 / 0.397` | `5.5 / 5.0 / 4.5` | `3.18 / 3.13 / 3.59` | `21.5 / 21.5 / 22.5` | **Selected winner**: `spd in [3.1,3.6]`, `ratio<=2.84` |
| `i2_c4_flat_rung3` (1 seed) | `0.356 / 0.334 / 0.402` | `0.320 / 0.342 / 0.347` | `5.0 / 5.0 / 4.0` | `3.43 / 4.06 / 4.93` | `33 / 54 / 71` | Pruned: fragments to `71` plates |
| `i2_c4_fpull05_drag20` | `0.342 / 0.372 / 0.384` | `0.307 / 0.289 / 0.290` | `5.0 / 6.5 / 7.0` | `3.24 / 2.77 / 2.92` | `20 / 20 / 17.5` | Too slow (`<3.0`) & shrinking plates |
| **Iter 3** (under `i2_c3` pull+flow) | | | | | | |
| `i3_c1_tdead20_f020` | `0.365 / 0.376 / 0.385` | `0.315 / 0.306 / 0.245` | `5.5 / 7.0 / 6.0` | `3.35 / 2.93 / 3.19` | `21 / 22 / 21` | `S2` drops at 200 Myr |
| `i3_c2_tdead20_f010` | `0.366 / 0.374 / 0.366` | `0.276 / 0.326 / 0.300` | `4.5 / 5.0 / 6.0` | `3.03 / 2.91 / 3.04` | `20.5 / 23 / 21.5` | Slower & lower `S2` |
| `i3_c3_tdead20_f030` (1 seed) | `0.347 / 0.382 / 0.375` | `0.306 / 0.324 / 0.206` | `4.0 / 6.0 / 5.0` | `3.37 / 2.51 / 3.18` | `28 / 32 / 36` | Pruned: low `S2=0.206` |
| `i3_c4_f000_bg1_tdead20` | `0.387 / 0.397 / 0.392` | `0.271 / 0.236 / 0.250` | `7.0 / 5.0 / 6.0` | `3.35 / 3.19 / 3.25` | `21 / 21 / 23` | Best `#998` (`6/4/7/4`), low `S2` |

---

## 3. Attribution, Mechanism Decomposition & Attached-Flow Arms (`dev10`)

| Arm | `S1` (100/150/200) | `S2` (100/150/200) | `2-sided` | `spd` (cm/yr) | `plates` | Role / Finding |
|---|---|---|---|---|---|---|
| `i2_c3` Winner (`dev10`, `split`) | `0.349 / 0.378 / 0.373` | `0.387 / 0.294 / 0.397` | `0.002–0.005` | `3.18 / 3.13 / 3.59` | `21.5 / 21.5 / 22.5` | Reference winner |
| `w_attr_amp_random` (`8.41 cm/yr`) | `0.423 / 0.422 / 0.435` | `0.197 / 0.194 / 0.152` | — | `2.73 / 2.37 / 2.18` | `23.5 / 26.0 / 30.0` | **Attr PASS**: `+0.100 / +0.245` (`>=+0.05`) |
| `w_attr_scrambled` | `0.447 / 0.437 / 0.414` | `0.124 / 0.162 / 0.279` | — | `2.46 / 2.48 / 2.68` | `27.5 / 32.0 / 39.5` | **Attr PASS**: `+0.132 / +0.118` (`>=+0.05`) |
| `w_pull_only` (`bg=4`) | `0.401 / 0.416 / 0.436` | `0.230 / 0.353 / 0.152` | `0.002–0.005` | `3.90 / 3.86 / 3.49` | `28.0 / 31.0 / 36.0` | Slab pull fixes `2s`, loses late `S2` |
| `w_couplings_only` (`bg=4`) | `0.428 / 0.446 / 0.463` | `0.133 / 0.203 / 0.242` | `0.43–0.47` | `4.09 / 4.14 / 4.90` | `32.0 / 41.5 / 48.0` | Couplings alone match A0 chaos |
| `w_flow_only` (legacy pull) | `0.347 / 0.316 / 0.317` | `0.319 / 0.408 / 0.433` | `0.40–0.42` | `2.83 / 2.86 / 3.15` | `30.5 / 32.5 / 47.0` | Flow concentrates `S2`, leaves `2s=0.42`, `pl=47` |
| `w_attached_pull_only` | `0.366 / 0.389 / 0.360` | `0.348 / 0.296 / 0.326` | `0.002–0.006` | `3.21 / 2.97 / 2.75` | `20.5 / 20.0 / 24.5` | Slower (`<3.0`) & weaker `S2` vs `split` |
| `w_attached_all` (control) | `0.355 / 0.322 / 0.344` | `0.231 / 0.225 / 0.269` | `0.002–0.005` | `3.46 / 3.58 / 3.72` | `20.5 / 20.5 / 29.5` | Double-counting hurts `S2` & splits plates |
| `c3_attr_amp_random` (`11.29 cm/yr`) | `0.394 / 0.418 / 0.409` | `0.301 / 0.203 / 0.290` | `0.002–0.005` | `3.88 / 3.59 / 3.47` | `25.0 / 29.0 / 34.5` | Beats `c3` amp random (`+0.152 / +0.114`) |
| `c3_attr_scrambled` | `0.410 / 0.414 / 0.399` | `0.185 / 0.205 / 0.373` | `0.003–0.004` | `3.60 / 3.40 / 4.03` | `25.5 / 31.5 / 40.5` | Beats `c3` scrambled at 150 (`+0.150`), +0.031 at 200 |
| `c3_attr_a1m_closing` (no Stage 2a pull) | `0.289 / 0.261 / 0.274` | `0.539 / 0.617 / 0.636` | `0.16–0.19` | `2.79 / 2.61 / 2.59` | `24.5 / 28.5 / 32.5` | **Key diagnostic**: closing-gated pull hits `S1<=0.29`, `S2>=0.54` |

---

## 4. Development Step, Full-Stepping & Premade Checks

- **2 Myr vs. 1 Myr (5 dev seeds, `50 / 100 / 150 / 200 Myr`):**
  - `S1`: `0.361 / 0.377 / 0.386 / 0.378` vs `0.362 / 0.360 / 0.377 / 0.397` (**PASS**, `<= 4.8%` diff).
  - `mean_crust_speed`: `3.68 / 2.97 / 3.18 / 3.54` vs `3.54 / 2.80 / 2.95 / 3.49` (**PASS**, `<= 7.9%` diff).
  - `S2`: `0.355 / 0.368 / 0.386 / 0.416` vs `0.328 / 0.334 / 0.312 / 0.371` (`+23.8%` at 150 Myr > `15%` watch).
  - `trench_age_all`: `6.0 / 4.0 / 6.0 / 4.0` vs `8.0 / 7.0 / 5.0 / 5.0` (`-43%` at 100 Myr > `15%` watch).
- **50 Myr full-stepping (`seed = 106533960`, `simulate_climate_biomes = True`):**
  - `S1 = 0.369` vs `0.368` (plates-only); `S2 = 0.520` vs `0.328` (`|ΔS2| = 0.192 > 0.10`, higher concentration under full stepping); `plates = 26` vs `23`, `land_fraction = 0.330`, `speed = 4.52` vs `3.54 cm/yr`.
  - `SlabLedger` conservation relative error: **`1.17e-15`** (`<= 1e-9`).
- **Premade watch (`earth-etopo2022.bloom`, pull-only `50 Myr`):**
  - All finite, zero crashes (`plates = 77`, `fronts = 299`, `S1 = 0.555`, `two_sided = 0.0`, `S2 = 0.410`, `mean_crust_speed = 1.28 cm/yr`, `slab_ledger_rel_err = 7.13e-16`).

---

## 5. 5-Way Gate S3 Failure Triage (For Checkpoint 2 Decision)

1. **Hypothesized physics is wrong or missing a term (`S1 > 0.30` and `S2 < 0.428`) — PRIMARY ROOT CAUSE FOR `S1` & `S2`:**
   Across all 3 iterations (`f_pull` `0.5–1.0`, `z_pull` `212–400 km`, `L_init=150 km / R_peak=2.5e12`, `flat-rung3`, `T_dead` `10–20 Myr`, `f_seed` `0.0–0.30`), `S1` remained tightly pinned at `0.34–0.40`. Meanwhile, **`c3_attr_a1m_closing`** (closing-gated subduction under the *identical* `c3` slab flow) achieved **`S1 = 0.289 / 0.261 / 0.274` (`<= 0.30`) and `S2 = 0.539 / 0.617 / 0.636`**!
   The structural difference is `torque.subducting_boundary_mask` under `slab_pull_enabled=True`, which uses `_jam_contact` (`closing >= -TRANSFORM_RATE_THRESHOLD`) instead of requiring positive convergence (`closing > +TRANSFORM_RATE_THRESHOLD` or ramping across slow/transform contacts). Transform and near-zero-closing attached segments remain counted in `pull_n > 0` and pull until `T_dead`, keeping `S1` ~`0.08–0.10` above `a1m_closing` and pulling large plates (`S2` depressed).
   *Also note `non_attached_consumed_area_share_cum = 0.376–0.403` (`> 0.35` watch):* ~38–40% of oceanic subduction occurs on the non-attached side without triggering flip or double-sided pull.
2. **A fixed knob blocks tuning (`T_dead` / chunk persistence / `_jam_contact` vs. pre-registered 3-iteration grid):**
   In addition to `_jam_contact`, `trench_age_all_median_myr` (`5–6 Myr`) and `trench_age_fresh_median_myr` (`5–6 Myr`) stay far below `30 Myr` even though **`p1_site_median_age_myr = 35.5–40.2 Myr`** and **`trench_age_all_p90_myr = 31–39 Myr`**. During Stage 3 we fixed cross-pair triple-junction matching, opposing-front hysteresis, and pre-attachment offline-proxy resets in `OfflineFrontTracker`, leaving genuine model detachments (`T_dead = 10–20 Myr` after young transient consumption pauses) and rapid turnover of weak oceanic contacts as the driver of the short median (`5–6 Myr`) despite long-lived P1 subduction zones (`36–40 Myr`).
3. **Scorer defect:** Partially observed and repaired during Stage 3 (`5434a63e` + Stage 3 `OfflineFrontTracker` same-pair / hysteresis fix); remaining `5–6 Myr` episode median is real intermittent attachment turnover vs. P1 spatial persistence (`36–40 Myr`), NOT missing P1 longevity.
4. **Target (`30 Myr` fresh median / `S2` / `#998 = 10/20` at `50 Myr`) needs owner calibration:** Even post-#1261 **`A0_20` baseline** itself only reaches `trench_age_all_median_myr = 9.0 / 9.5 / 9.0 Myr` (`<< 30 Myr`) and `#998 = 8/20` (`< 10/20`) at `50 Myr` (`9/20` at `150 Myr`). Requiring `trench_age_fresh_median >= 30 Myr` on chunked episode medians (when `A0` is `9 Myr`) and `#998 >= 10/20` at `50 Myr` (when `A0` is `8/20`) may exceed what un-tuned episode survivorship and 50 Myr startup transients allow without changing detachment/closing rules or revising the metric to P1 persistence.
5. **Owner triage options at Checkpoint 2:**
   - **Option A (Targeted Stage 2a revision via `/edit-rfc`):** Gate active `slab_pull_enabled` boundary nodes on closing convergence (e.g. closing-rate ramp / `closing > +TRANSFORM_RATE_THRESHOLD`, testing whether `S1 <= 0.30` and `S2 >= 0.45` from `a1m_closing` transfer directly while preserving `two_sided <= 0.01`), and review `non_attached_consumption = 38–40%` (`> 35%`).
   - **Option B (Accept slab flow geometry + revise Gate S3 targets):** `i2_c3_z400_f0.6` already passes the causal Attribution Gate (`S2` beats `amp_random` by `+0.10/+0.24` and `scrambled` by `+0.13/+0.12`), eliminates two-sided pull (`0.48 -> 0.003`), stabilizes plate count (`21.5` vs `47.5`), and passes `P1 >= 35 Myr` (`35.5–40.2 Myr`), so the owner could accept it or adjust `S1`/`trench_age`/`50 Myr #998` targets before paired held-out evaluation.
   - **Option C (Flow / Pull fallback ladder):** `w_flow_only` (`slab_flow` + legacy pull) got `S2 = 0.408 / 0.433` (`plates = 47`, `two_sided = 0.42`) or step down to Rung 3 flow with owner revision.

---

## 6. Iteration 4 (Closing-Gate Fix) -> Candidate 2 (`2e_f072_d140_thr`)

Following Checkpoint 2 triage Option A, replacing `_jam_contact` (`closing >= -1 cm/yr`) in `subducting_boundary_mask` with `slab_pull_closing_gate="threshold"` (`closing > +TRANSFORM_RATE_THRESHOLD`, matching `A0` while leaving `jam_mask` on `_jam_contact`) strips transform/stalled pull without destabilizing continental collision jams.

- **Candidate 2 (`2e_f072_d140_thr`) config:** identical to Candidate 1 (`z_pull=400 km`, `L_init=150 km`, `R_peak=2.5e12 N/m`, `k_suction=1.0`, `z_att=2,000 km`, `mantle_flow_multiplier=0.0`, `f_seed=0.20`), plus `slab_pull_closing_gate="threshold"`, `slab_pull_fraction=0.72`, `slab_drag_scale=1.40` (re-centering speed after stripping transform pull).
- **Seed-1 screen (`106533960`, `50 / 100 / 150 / 200 Myr`):**
  - `2a_cand1_threshold` (`dev10`): `S1 = 0.233 / 0.253 / 0.251 / 0.237`, `S2 = 0.559 / 0.538 / 0.510 / 0.612`, `plates = 22.0 / 18.0 / 18.5 / 21.5`, `speed = 3.66 / 3.52 / 3.20 / 2.86` (200 Myr dipped `-0.14` below `3.0`).
  - `2b_c3pull_threshold_s1` (`f=1.0, z=212, d=1.0`): `S1 = 0.312 / 0.250 / 0.245 / 0.246`, `S2 = 0.272 / 0.342 / 0.440 / 0.478`, `speed = 5.60 / 4.47 / 4.94 / 4.93` (too fast).
  - `2c_bal_threshold_s1` (`f=0.85, z=400, d=1.2`): `S1 = 0.322 / 0.262 / 0.262 / 0.337`, `S2 = 0.576 / 0.558 / 0.567 / 0.431`, `speed = 4.60 / 4.35 / 4.43 / 5.71`, `plates = 47` at `200 Myr`.
  - `2d_f068_d145_thr_s1`: `S1 = 0.307 / 0.273 / 0.236 / 0.311`, `S2 = 0.451 / 0.647 / 0.701 / 0.479`, `speed = 4.08 / 3.81 / 3.35 / 3.87`, `plates = 21 / 21 / 25 / 34`.
  - `2e_f072_d140_thr_s1`: `S1 = 0.262 / 0.207 / 0.217 / 0.302`, `S2 = 0.464 / 0.719 / 0.852 / 0.746`, `speed = 4.26 / 3.73 / 3.85 / 3.81`, `plates = 23 / 26 / 28 / 30`.
  - `2f_f075_d135_thr_s1`: `S1 = 0.270 / 0.227 / 0.247 / 0.287`, `S2 = 0.423 / 0.567 / 0.702 / 0.724`, `speed = 4.78 / 3.55 / 3.45 / 3.49`, `plates = 22 / 23 / 29 / 31`.
- **20-Seed Dev Confirmation (`2E dev20` vs `A0_20` & Candidate 1, `50 / 100 / 150 / 200 Myr`):**
  - **`S1`** (`0.10–0.30`): **`0.230 / 0.221 / 0.228 / 0.250`** (**PASS all 4**, vs Candidate 1 `0.354–0.382`, `A0_20` `0.382–0.426`)
  - **`S2`** (`>= max(0.35, A0+0.15)` = `0.350 / 0.384 / 0.363 / 0.428`): **`0.555 / 0.572 / 0.569 / 0.617`** (**PASS all 4 by +0.19 to +0.21**)
  - **`two_sided_share`** (`<= 0.15`): **`0.003 / 0.003 / 0.004 / 0.004`** (**PASS**)
  - **`mean_crust_speed`** (`cm/yr`): `3.16 / 3.26 / 2.75 / 3.40` (vs `A0_20` `3.45 / 3.09 / 2.73 / 2.97`, Candidate 1 `3.06 / 2.82 / 2.92 / 3.45`)
  - **`#998` accepted (`2-sided`)**: **`4 / 7 / 7 / 8`** (`26/80`, vs Candidate 1 `21/80`; `A0_20` `8 / 10 / 9 / 11`)
  - **`plates`**: **`20.0 / 16.5 / 16.5 / 19.0`** (flat Earth-like, vs `A0_20` `21.5 -> 47.5`)
  - **`land_fraction`**: `24.7% -> 25.7% -> 25.6% -> 25.7%` (paired `dev20` median delta vs `50 Myr`: **`-0.06 / -0.10 / +0.15 pp`**, vs Candidate 1 `+0.14 / +0.07 / +0.73 pp`)
  - **`trench_age_fresh_median_myr`**: `5.0 / 5.0 / 5.5 / 6.0 Myr` (`0` saturated); **`slab_flow_saturation_share = 0.0205`** (`82 / 4,000` steps)
- **Attribution (`dev10`, `50 / 100 / 150 / 200 Myr`):**
  - Real `2E`: `S1 = 0.242 / 0.218 / 0.231 / 0.257`, `S2 = 0.526 / 0.597 / 0.646 / 0.703`, **`speed = 3.86 / 3.57 / 3.56 / 3.38`**, `plates = 22.5 / 20.5 / 18.0 / 23.0`, `#998 = 0 / 5 / 5 / 4`
  - `amp_random` (`match_rms = 9.9267 cm/yr`): `S1 = 0.281 / 0.283 / 0.274 / 0.290`, `S2 = 0.368 / 0.406 / 0.598 / 0.650`, **`speed = 3.63 / 3.34 / 2.87 / 2.43`** (drops `< 3.0`), `plates = 22.0 / 23.5 / 23.0 / 24.5`
  - `scrambled-slab`: `S1 = 0.234 / 0.272 / 0.292 / 0.278`, **`S2 = 0.598 / 0.499 / 0.362 / 0.446`** (`-0.28` late), **`speed = 2.76 / 2.94 / 2.74 / 3.09`**, `plates = 21.5 -> 29.5`
- **Dev Checks (`2E`):**
  - **`2 Myr` vs `1 Myr` (`5` seeds):** `S1 = 0.243 / 0.236 / 0.290 / 0.314` vs `0.261 / 0.221 / 0.217 / 0.302`; `S2 = 0.570 / 0.614 / 0.603 / 0.655` vs `0.537 / 0.579 / 0.678 / 0.674`; `speed = 3.79 / 3.40 / 3.11 / 4.02` vs `3.23 / 3.21 / 3.51 / 3.81`; `plates = 20 / 20 / 23 / 28` vs `23 / 21 / 23 / 28`
  - **`50 Myr` full-stepping (`106533960`, `simulate_climate_biomes=True`):** `S1 = 0.311` (plates-only `0.262`), `S2 = 0.632` (`0.464`), `two_sided = 0.007`, `plates = 23`, `land_fraction = 0.329`, `speed = 4.75 cm/yr`, `slab_ledger_rel_err = 4.53e-35`
  - **Premade Earth (`earth-etopo2022.bloom`, `50 Myr`):** `plates = 66` (vs Candidate 1 `77`), `fronts = 283`, `S1 = 0.357` (vs `0.555`), `two_sided = 0.000`, `S2 = 0.435`, **`speed = 3.47 cm/yr`** (vs `1.28`), `land_fraction = 0.307`, `slab_ledger_rel_err = 6.80e-34`, `finite_all = True`

---

## 7. Frozen Held-Out Confirmation (`Candidate 2`, `20` Seeds + `1208867245` Full-Step)

Evaluated strictly after committing `5c2e9cb5` and freezing [stage3-freeze-manifest.json](file:///Users/adubey/Projects/Mantle-Bloom/worktrees/rfc-0023-issue-1277/analysis/rfc0023/stage3-freeze-manifest.json) (`sha256: 3beb7a4bc0a40b14ce10300629899834f04ec406e53564b82f144cb878d8cda3`), with zero post-freeze tuning (`50 / 100 / 150 / 200 Myr` medians):

- **S1** (`0.10–0.30`): **`0.223 / 0.228 / 0.245 / 0.255`** (dev20: `0.230 / 0.221 / 0.228 / 0.250`)
- **S2** (`>= max(0.35, dev A0 + 0.15)`): **`0.551 / 0.617 / 0.524 / 0.501`** (dev20: `0.555 / 0.572 / 0.569 / 0.617`)
- **Two-sided** (`<= 0.15`): **`0.000 / 0.004 / 0.004 / 0.002`**
- **Mean crust speed** (`cm/yr`): **`3.330 / 2.860 / 3.244 / 3.495`**
- **`#998` accepted (`2-sided`)**: **`10 / 7 / 8 / 9`** (`34 / 80` total)
- **Plates**: **`17.0 / 16.5 / 17.0 / 16.0`** · **Speed ratio**: `2.808 / 2.000 / 2.217 / 2.938`
- **Fresh trench age**: `4.5 / 5.5 / 6.0 / 7.0 Myr` (`0` fail-closed seeds); **Flow saturation**: **`0.00875`** (`35 / 4,000` steps)
- **Land % stability**: `27.1% -> 27.9% -> 28.2% -> 28.4%` (`100/150/200 vs 50 Myr` paired median Δ: **`-0.20 / -0.00 / +0.27 pp`**, `max |Δ| = 1.99 / 3.48 / 4.35 pp`)
- **Held-out `50 Myr` full-stepping (`seed = 1208867245`, `simulate_climate_biomes = True`):**
  - `S1 = 0.212` (`0.218` plates-only), `S2 = 0.643` (`0.488`, `|Δ| = 0.155`), `two_sided = 0.000`, `age_all = 4.0 Myr`, `plates = 24` (`23`), `land_fraction = 0.179` (`0.168`), `speed = 3.16 cm/yr` (`3.11`), `slab_ledger_rel_err = 2.19e-35`.
