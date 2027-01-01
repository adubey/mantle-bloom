# Candidate 2 at 1 and 2 Myr steps (#1172)

**Run on:** 2026-12-31. **Code:** commit `5c2e9cb5`. **Seeds:** 106533960, 1097624328, 1397817354, 1629738962, 591453549. **Arm:** Candidate 2,
plates only, 200 Myr. **Script:** [`trench_age_diagnostic.py`](trench_age_diagnostic.py), with `--step-myr 1` or `2`.

Medians over the five seeds. The last column is the range of each seed's own 2 Myr minus 1 Myr difference.

| Metric | Myr | 1 Myr steps | 2 Myr steps | Change in median | Per-seed difference |
|---|---|---|---|---|---|
| S2 | 50 | 0.471 | 0.570 | 21% | -0.140 to +0.574 |
| S2 | 100 | 0.502 | 0.614 | 22% | -0.160 to +0.390 |
| S2 | 150 | 0.698 | 0.603 | 14% | -0.241 to +0.614 |
| S2 | 200 | 0.642 | 0.624 | 3% | -0.470 to +0.165 |
| S1 | 50 | 0.242 | 0.243 | 0% | -0.083 to +0.055 |
| S1 | 100 | 0.257 | 0.257 | 0% | -0.096 to +0.078 |
| S1 | 150 | 0.229 | 0.246 | 8% | -0.053 to +0.034 |
| S1 | 200 | 0.299 | 0.226 | 24% | -0.114 to +0.152 |
| Established-slab age (Myr) | 50 | 41.0 | 28.0 | 32% | -20.0 to +2.0 |
| Established-slab age (Myr) | 100 | 51.0 | 52.0 | 2% | -23.0 to +19.0 |
| Established-slab age (Myr) | 150 | 54.0 | 44.0 | 19% | -28.0 to +16.0 |
| Established-slab age (Myr) | 200 | 41.0 | 48.0 | 17% | -21.0 to +29.0 |
| Mean crust speed (cm/yr) | 50 | 3.23 | 3.68 | 14% | -0.09 to +0.55 |
| Mean crust speed (cm/yr) | 100 | 3.21 | 3.20 | 0% | -0.76 to +0.10 |
| Mean crust speed (cm/yr) | 150 | 2.38 | 2.57 | 8% | -0.73 to +0.65 |
| Mean crust speed (cm/yr) | 200 | 3.81 | 3.02 | 21% | -0.95 to -0.23 |

- 6 of the 16 medians differ by more than the 15% that RFC 0023's step check then allowed.
- Single worlds differ far more than that, mostly in both directions, so five worlds can't separate a step-size effect
  from histories that have diverged.
- The exception is crust speed at 200 Myr, where all five worlds are slower at 2 Myr. With 16 comparisons, one such
  pattern can also arise by chance.
