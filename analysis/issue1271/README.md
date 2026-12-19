# Issue #1271 — RFC 0023 Stage 1a + Gate S1a Evaluation

- **Baseline:** `633d002b293f3543f6ac2c2bbdb290967234b6c2` (`origin/main`)
- **Development seed:** `591453549` (no held-out seeds or seed `1208867245` accessed)
- **Script:** `bin/debug/s1a_slab_eval.py`
- **Data:** `analysis/issue1271/s1a-evaluation.json`

## Summary Scorecard

| Metric | Baseline (`633d002b`) | Stage 1a (`f_seed = 0.20`) | Target | Status |
|---|---:|---:|---:|---|
| `t=0` state & front geometry/polarity parity | — | exact (`True` / `True`) | exact | Pass |
| 20 × 1 Myr state mismatches | — | `0 / 20` | `0` | Pass |
| Live `SlabLedger` max residual | — | `4.60e-16` | `≤ 1e-9` | Pass |
| `hm_ledger` cross-check rel diff | — | `1.43e-15` | `≤ 1e-9` | Pass |
| Unfronted share (`SlabLedger.routed_*`) | — | `0.92%` (`2.18%` default kwargs) | `≤ 5%` | Pass |
| 10 × 1 Myr v5 reload identity (incl. `jam_*`, `C`, `onset_*`) | — | `state/fronts/slabs = True` (`3.55e-16`) | exact | Pass |
| CMB assimilation (`assimilated_m3`) | — | `2.17e17 m³` (seeded 20-step run) | `> 0`, closes | Pass |
| Density-4 step time (3 steps, 1 pass after removing redundant `coalesce`) | `2.230s` med (`2.232s` mean) | `2.206s` med (`2.207s` mean) | `≤ +2.0%` | Pass (`-1.06%` med / `-1.13%` mean) |

## Not Run Here

- Full 5-seed `stage1` 200 Myr cohort sweep (incl. Syracuse & Abers arc–trench geometry report) and 3-seed interleaved density-4 A/B repeats (note: single-seed parity and timing above are within target; multi-seed cohort sweep remains open for Stage 2a readiness).
