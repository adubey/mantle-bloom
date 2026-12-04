# Rift-line grid on 10 seeds (#1135)

Written for: the #1135 thread and the owner. Method and caveats are at the end.

## Question

Does the rift-line splitter (RFC 0018, the app's default) change the Earth mismatch found with great-circle splitting? Which early and late flow/brake schedules come closest to Earth's relative boundary speed (2.99 cm/yr), global RMS speed (4.39 cm/yr), and the share of plates with under 5% positive pull (about 67%)?

## Setup

- Grid: early flow 8×, 4×, 2×, 1×; early contact brake 1, 0.5, 0.25, 0 (craton part at default); late flow 4×, 3×, 2×, 1×; late brake 0.5, 0.25, 0. That is 192 schedules.
- Seeds 7, 11, 2024, 1, 2, 3, 5, 13, 42, 99. Each early schedule runs 5 Myr, then branches into the 12 late schedules to 20 Myr from the same saved state. Climate and biome stepping are off.
- `split_method = "rift_lines"`. Per-plate recording on.
- Base: origin/main `2f85fdf5` plus this branch's probe scripts.
- All 1,920 branches (16 warm-ups × 10 seeds × 12 late schedules) reached 20 Myr. All solves converged (max relative torque residual 1.3e-14).

## Schedules closest to Earth

Distance is the log-ratio distance from Earth's speed and RMS, which weights both equally.

| Early flow / brake | Late flow / brake | Speed | RMS | Low-pull |
|---|---|---|---|---|
| 8× / 0 | 4× / 0.25 | 2.99 | 4.58 | 8% |
| 4× / 0 | 4× / 0.25 | 3.11 | 4.74 | 10% |
| 4× / 1 | 3× / 0.25 | 2.88 | 4.05 | 8% |
| 1× / 1 | 4× / 0.5 | 2.74 | 4.29 | 11% |
| 1× / 1 | 3× / 0.25 | 2.88 | 4.04 | 10% |
| 1× / 0.5 | 3× / 0.25 | 2.90 | 3.99 | 11% |

No schedule reaches Earth's low-pull share.

## Highest low-pull share

| Early flow / brake | Late flow / brake | Speed | RMS | Low-pull |
|---|---|---|---|---|
| 8× / 0 | 1× / 0.5 | 0.93 | 1.46 | 43% |
| 1× / 1 | 1× / 0.5 | 1.08 | 1.59 | 43% |
| 1× / 0.5 | 1× / 0.5 | 1.03 | 1.57 | 43% |
| 4× / 0 | 1× / 0.5 | 1.02 | 1.56 | 40% |
| 1× / 0 | 1× / 0.5 | 1.10 | 1.54 | 38% |

Every high-low-pull schedule has late speed near 1 cm/yr, about a third of Earth's.

## Early schedule has little effect

At three late settings, speed, RMS and low-pull across the 16 early schedules:

**Late 3× / 0.25** (cells: speed / RMS / low-pull)

| Early flow | brake 1 | brake 0.5 | brake 0.25 | brake 0 |
|---|---|---|---|---|
| 8× | 2.75 / 4.05 / 10% | 2.73 / 3.95 / 8% | 2.67 / 3.90 / 10% | 2.48 / 3.77 / 10% |
| 4× | 2.88 / 4.05 / 8% | 2.67 / 4.00 / 11% | 2.73 / 4.04 / 10% | 2.67 / 3.97 / 10% |
| 2× | 2.80 / 3.99 / 11% | 2.81 / 3.98 / 11% | 2.82 / 4.01 / 12% | 2.78 / 3.93 / 12% |
| 1× | 2.88 / 4.04 / 10% | 2.90 / 3.99 / 11% | 2.82 / 4.02 / 12% | 2.86 / 3.98 / 10% |

**Late 4× / 0.5** (cells: speed / RMS / low-pull)

| Early flow | brake 1 | brake 0.5 | brake 0.25 | brake 0 |
|---|---|---|---|---|
| 8× | 2.67 / 4.31 / 11% | 2.52 / 4.07 / 10% | 2.56 / 4.16 / 14% | 2.41 / 4.01 / 16% |
| 4× | 2.69 / 4.37 / 11% | 2.61 / 4.22 / 11% | 2.63 / 4.19 / 11% | 2.48 / 4.04 / 12% |
| 2× | 2.60 / 4.19 / 13% | 2.66 / 4.19 / 11% | 2.69 / 4.26 / 14% | 2.62 / 4.09 / 11% |
| 1× | 2.74 / 4.29 / 11% | 2.71 / 4.26 / 12% | 2.61 / 4.16 / 11% | 2.63 / 4.23 / 12% |

**Late 1× / 0.5** (cells: speed / RMS / low-pull)

| Early flow | brake 1 | brake 0.5 | brake 0.25 | brake 0 |
|---|---|---|---|---|
| 8× | 1.07 / 1.54 / 33% | 1.06 / 1.54 / 37% | 1.03 / 1.53 / 38% | 0.93 / 1.46 / 43% |
| 4× | 1.12 / 1.59 / 33% | 1.10 / 1.57 / 35% | 1.12 / 1.56 / 36% | 1.02 / 1.56 / 40% |
| 2× | 1.09 / 1.59 / 38% | 1.15 / 1.59 / 36% | 1.11 / 1.56 / 36% | 1.12 / 1.55 / 37% |
| 1× | 1.08 / 1.59 / 43% | 1.03 / 1.57 / 43% | 1.13 / 1.57 / 34% | 1.10 / 1.54 / 38% |

## Plate sizes

Mean per seed at 20 Myr, late 3× / 0.25: about 4.3 plates ≥40M km², 10 plates 10–40M km², 21 plates total, for every early schedule checked. Earth has about 7 large plates and about 42 small or micro plates. Rift-line splitting keeps large plates intact. Great-circle splitting on the same kind of schedule gives about 1.5 large and 23 medium plates (`analysis/issue1135/plate-detail-great-circle.json`). The model still has too few small plates.

## Interpretation

1. The late setting controls the result. Late 3× / 0.25 and 4× / 0.25 are the best matches to Earth's speed and RMS.
2. Early flow and early brake have no detectable effect by 20 Myr.
3. Low-pull share stays far below Earth's 67%. The highest value is 43%, and only at speeds near 1 cm/yr.
4. The remaining mismatch is the plate-size distribution and how slab pull is spread across plates, not the flow or brake schedule.

## Method and caveats

- Schedule summaries come from `bin/debug/summarize_mantle_warmup.py`; plate-size classes from `bin/debug/analyze_plate_detail.py`.
- Great-circle comparisons are from the earlier 20-seed plate-detail pair, which used a different warm-up set.
- The regression models in `regressions.json` were fit before this grid and have not been refit.
- Raw outputs and checksums are in `~/mantle-bloom-captures/issue1135/rift-grid-10seeds/`, not in the repository.
