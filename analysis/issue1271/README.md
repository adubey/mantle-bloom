# Issue #1271 — RFC 0023 Stage 1a + Gate S1a Evaluation

- **Baseline:** `633d002b293f3543f6ac2c2bbdb290967234b6c2` (`origin/main`)
- **Development seed:** `591453549` (no held-out seeds or seed `1208867245` accessed)
- **Script:** `bin/debug/s1a_slab_eval.py`
- **Data:** `analysis/issue1271/s1a-evaluation.json`

## Summary Scorecard

| Metric | Baseline (`633d002b`) | Stage 1a (`f_seed = 0.20`) | Target | Status |
|---|---:|---:|---:|---|
| `t=0` state & front parity | — | exact (`True` / `True`) | exact | Pass |
| 20 × 1 Myr state mismatches | — | `0 / 20` | `0` | Pass |
| Live `SlabLedger` max residual | — | `4.60e-16` | `≤ 1e-9` | Pass |
| `hm_ledger` cross-check rel diff | — | `1.43e-15` | `≤ 1e-9` | Pass |
| Unfronted share (`SlabLedger.routed_*`) | — | `0.92%` (`2.18%` default kwargs) | `≤ 5%` | Pass |
| 10 × 1 Myr v5 save/reload identity | — | `state/fronts/slabs = True` (`3.55e-16`) | exact | Pass |
| CMB assimilation (`assimilated_m3`) | — | `2.17e17 m³` (seeded 20-step run) | `> 0`, closes | Pass |
| Density-4 step time (3 steps, 1 pass) | `2.230s` med (`2.232s` mean) | `2.319s` med (`2.298s` mean) | `≤ +2.0%` | Follow-up (`+4.00%` med / `+2.95%` mean) |

## Density-4 Profile Notes

One density-4 step (`n_ribbons = 695`, `n_inventory = 1,175`) spends ~29 ms inside 356 unbatched
`slabs.coalesce` / `_weighted_mean_column` calls (`~1.3%` of step time). `advance_inventory` is
`< 1 ms`, `_build_plate_jam_lookup` is `1.4 ms`, `freeze_dips_and_transfer_660` is `1.4 ms`, and
`walk_ribbon_geometry` is `1.3 ms`. Batching ribbon coalescing across fronts once per commit
will reclaim that ~29 ms without changing results.

## Not Run Here

- Full 5-seed `stage1` 200 Myr cohort sweep and 3× interleaved density-4 A/B repeats (left to
  owner/follow-up before Stage 2a activation).
