# RFC 0023 Gate G0: Held-out freeze, slab scorer, and A0 baseline (#1173)

**Design principle & invariant (`docs/design-principles.md`):** #8 (*Let each process follow its own physics*) & #10 (*Design for a planetary history, not one favorable interval*). G0 establishes the single offline yardstick (`bin/debug/slab_scorer.py`) and pre-rotation solve capture (`torque.SOLVE_CAPTURE`) that every later RFC 0023 arm (Phases 1–3) is judged against.

## 1. Held-out seed freeze (`analysis/rfc0023/heldout-seeds.json`)

Generated and verified with:

```bash
python3 bin/debug/freeze_rfc0023_heldout.py
python3 bin/debug/freeze_rfc0023_heldout.py --check
```

- **20 held-out seeds** derived from SHA-256 of `mantle-bloom/rfc0023/v1/heldout/{index:02d}` (first 4 bytes big-endian uint32 masked with `0x7fffffff`), excluding `0`, repeats, `analysis/issue797/g2-seed-preregistration.json`, `analysis/issue958/development-seeds.json`, and `analysis/issue958/heldout-seeds.json`.
- **50 Myr full-stepping acceptance seed:** `1208867245` (`mantle-bloom/rfc0023/v1/fullstep`, index `15`).

## 2. Fixed physical constants: x1 and x4 random flow RMS (`analysis/rfc0023/flow-rms.json`)

Measured across the 20 development seeds on the `nside=16` (3,072 equal-area pixel) HEALPix grid:

```bash
backend/.venv/bin/python bin/debug/slab_scorer.py flow-rms \
    --seeds-file analysis/issue958/development-seeds.json \
    --out analysis/rfc0023/flow-rms.json
```

| Quantity | Pooled over all 20 x 3,072 pixels | Mean over 20 seeds | Median over 20 seeds |
|---|---|---|---|
| **x1 random field RMS** | **3.874 cm/yr** | 3.780 cm/yr | 3.840 cm/yr |
| **x4 random field RMS (cap)** | **15.495 cm/yr** | 15.118 cm/yr | 15.359 cm/yr |

## 3. P1 regression validation (`analysis/rfc0023/p1-validation.json`)

Regenerated from the 5 RFC 0018 stage-1 seeds (`106533960`, `1097624328`, `1397817354`, `1629738962`, `591453549`) at `flow4-brake0.5`, 200 Myr, 1 Myr steps (~7 min/seed, ~35 min total for 5 seeds; run as part of the 20-seed queue below):

- **Trajectory equivalence:** `p1_site_median_age_myr` matches `analysis/issue1170/trench-persistence.json` (`site_median_age_myr`) **exactly** on all 20/20 seed-samples.
- **S1 (`s1_pulling_share_once`):** lies inside P1's `[pulling_share_once_lower, pulling_share_once_upper]` interval on **20/20** seed-samples.
- **Trench age saturation:** `trench_age_all_median_myr` spans **3–17 Myr** across all 20 samples (no saturation at elapsed time, unlike P1's track-birth metric at 49/99/149/199 Myr).
- **S2 (`s2_area_share_plates_pulled_under_10pct`):** matches P1 within `±0.02` on 13/20 seed-samples (`diff = 0.0001–0.0192`) and differs by `0.0211–0.0961` on 7/20 samples (`106533960@150`, `1397817354@50/100/150`, `1629738962@50/150/200`) because `SOLVE_CAPTURE` records the **pre-rotation** solve of step `t` (`elapsed = t - 1` Myr) whereas P1's `trench_persistence.py` queried `boundary_inputs` **after** step `t` (`elapsed = t` Myr).

## 4. A0 20-seed 200 Myr baseline (`analysis/rfc0023/g0-baseline.json`)

Command (~7 min/seed, ~2.5 h sequential for all 20 development seeds):

```bash
backend/.venv/bin/python bin/debug/slab_scorer.py queue \
    --settings analysis/issue1170/settings.json --setting flow4-brake0.5 \
    --seeds-file analysis/issue958/development-seeds.json --years 200 --step-myr 1 \
    --pb2002-steps ~/mantle-bloom-captures/rfc0023/pb2002/PB2002_steps.dat.txt \
    --out ~/mantle-bloom-captures/rfc0023/a0

backend/.venv/bin/python bin/debug/slab_scorer.py summarize \
    --runs ~/mantle-bloom-captures/rfc0023/a0 \
    --flow-rms analysis/rfc0023/flow-rms.json \
    --p1 analysis/issue1170/trench-persistence.json \
    --out analysis/rfc0023/g0-baseline.json
```

**Scorer overhead:** `142.1 ms/step` median (`6.81%` of `417.1 s` median 200-Myr simulation time).

### A0 Cohort Medians (20 development seeds, `flow4-brake0.5`)

| Metric | 50 Myr | 100 Myr | 150 Myr | 200 Myr |
|---|---|---|---|---|
| **S1** (pulling share, once) | 0.434 | 0.416 | 0.409 | 0.388 |
| **S1w** (force-weighted) | 0.514 | 0.455 | 0.461 | 0.445 |
| **Two-sided share** (intersection/union) | 0.432 | 0.452 | 0.471 | 0.502 |
| **S2** (area share on plates <10% pulled) | 0.173 | 0.129 | 0.205 | 0.243 |
| **Uncovered perimeter share** | 0.024 | 0.027 | 0.039 | 0.039 |
| **Trench age, all fronts (median)** | 12.0 Myr | 10.0 Myr | 8.0 Myr | 10.5 Myr |
| **Trench age, P1 per-site (median)** | 29.0 Myr | 28.0 Myr | 32.5 Myr | 36.0 Myr |
| **Smearing watch** (no consumption in 10 Myr) | 0.008 | 0.008 | 0.005 | 0.006 |
| **Non-attached consumption share (cum.)** | 0.458 | 0.452 | 0.441 | 0.433 |
| **Unfronted routed volume share (cum.)** | 0.013 | 0.017 | 0.017 | 0.016 |
| **Plates** | 23.0 | 32.5 | 47.5 | 57.0 |
| **Splits / Merges per 100 Myr** | 14.0 / 4.0 | 19.5 / 5.0 | 24.7 / 4.7 | 27.0 / 4.5 |
| **Land fraction** | 0.252 | 0.258 | 0.266 | 0.270 |
| **Craton area (M km^2)** | 102.1 | 103.4 | 105.5 | 105.7 |
| **Mean crust speed (cm/yr)** | 3.54 | 3.05 | 3.53 | 3.49 |
| **Fastest / slowest speed ratio** | 2.84 | 2.91 | 4.58 | 4.32 |
| **Composed flow peak (cm/yr)** | 41.27 | 41.27 | 41.27 | 41.27 |
| **Composed flow along-trench / overriding trenchward** | 6.73 / -1.01 | 6.87 / -0.02 | 7.17 / -0.76 | 6.99 / -1.47 |
| **#998 accepted (amended / one-sided v1)** | **12/20** (17) | **13/20** (16) | **9/20** (12) | **9/20** (13) |

*(At t=0: #998 accepted = 6/20 amended, 16/20 one-sided v1.)*
