# Mountain transects by terrain and windward rainfall

The corrected single-layer model was run on the same 20 seeds and frozen parameters as the earlier evaluation. Each run uses the existing rain-shadow transect eligibility. A transect samples rain at 225, 450 and 675 km on either side of a crest.

- Land on both sides means all six sampled slope points are on land. Other means at least one sampled slope point is ocean.
- Wet windward means the three windward points average at least 1,000 mm/year in the ridge run. Dry windward means below the cutoff.
- The elevation split uses the mean elevation of the crest and sampled land points. Ocean depths are excluded.
- Statistics pool the eligible transects. Multiple transects can cross parts of the same mountain. The world count indicates geographic coverage.
- The contrast is calculated on each transect before taking the median. The terrain-added contrast subtracts the corresponding contrast in a control with condensation terrain capped at 700 m, holding the winds, evaporation settings and vegetation fixed.

## Climate density 1

| Terrain and windward rain | Mean elevation | Transects (worlds) | Median windward | Median lee | Median paired contrast | Windward wetter | Median terrain-added contrast |
|---|---|---:|---:|---:|---:|---:|---:|
| Land on both sides, wet windward | >2,000 m | 280 (17) | 2,516.6 | 58.9 | +2,213.8 | 96.8% | +847.0 |
| Land on both sides, wet windward | ≤2,000 m | 223 (19) | 2,351.7 | 593.4 | +1,700.4 | 96.0% | +431.9 |
| Land on both sides, dry windward | >2,000 m | 1,748 (20) | 0.5 | 0.9 | ≈0 | 51.5% | -0.1 |
| Land on both sides, dry windward | ≤2,000 m | 508 (20) | 106.4 | 28.9 | +16.1 | 69.3% | +0.1 |
| Other (at least one ocean sample) | >2,000 m | 1,489 (20) | 1,019.3 | 1,009.8 | -153.6 | 47.7% | +110.2 |
| Other (at least one ocean sample) | ≤2,000 m | 2,116 (20) | 1,421.8 | 1,132.1 | +200.0 | 56.5% | ≈0 |

All rainfall values are in mm/year.

## Climate density 4

| Terrain and windward rain | Mean elevation | Transects (worlds) | Median windward | Median lee | Median paired contrast | Windward wetter | Median terrain-added contrast |
|---|---|---:|---:|---:|---:|---:|---:|
| Land on both sides, wet windward | >2,000 m | 262 (17) | 2,659.7 | 30.1 | +2,360.7 | 98.5% | +899.0 |
| Land on both sides, wet windward | ≤2,000 m | 205 (20) | 2,376.1 | 467.7 | +1,911.2 | 98.5% | +388.0 |
| Land on both sides, dry windward | >2,000 m | 1,822 (20) | 0.1 | 0.1 | ≈0 | 52.1% | -0.1 |
| Land on both sides, dry windward | ≤2,000 m | 510 (20) | 66.2 | 9.6 | +7.1 | 72.9% | ≈0 |
| Other (at least one ocean sample) | >2,000 m | 1,489 (20) | 757.2 | 656.4 | -11.8 | 49.5% | +94.8 |
| Other (at least one ocean sample) | ≤2,000 m | 2,151 (20) | 1,487.8 | 1,071.1 | +282.2 | 59.6% | ≈0 |

All rainfall values are in mm/year.

The wet class uses observed windward rain, which also enters the raw contrast. Use the terrain-added column to compare how much of the contrast is caused by mountain forcing.

## Reproduce

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_mountain_categories.py --out analysis/issue1093/mountain-categories.json
```

[Per-world and pooled results](mountain-categories.json)
