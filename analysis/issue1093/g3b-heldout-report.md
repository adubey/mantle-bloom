# RFC 0022 G3b held-out evaluation

**Result: G3 accepted for the MVP by the project owner** ([RFC revision note](../../rfc/0022-annual-climate-wind-and-lfpm.md#2026-11-30--owner-mvp-acceptance-of-g3)). Under the written criteria it misses one item: density 4 passes every G3 item. Density 1 passes every item except the warm-western minus cold-eastern coastal rain contrast, whose equal-world mean is −127.9 mm/yr (3 of 5 worlds positive). Runtime was not gated on this host (see below).

## Frozen evaluation

- Candidate: the previous held-out candidate with one change, γ_sst 0.25 → 2.5 ([`g3b-params.json`](g3b-params.json)). γ_sst was chosen on the registered tuning seeds only; see the [README](README.md#coastal-current-contrast-after-the-held-out-result).
- Scorecard: RFC 0022 including the 2026-11-30 polar cohort revision, scored by [`rfc0022_g3_cohort_score.py`](../../bin/debug/rfc0022_g3_cohort_score.py). Re-scoring the previous held-out results with this scorer reproduces [that report](g3-heldout-report.md) exactly.
- Parameters, scorecard, scorer and harness were frozen and pushed (commit `e00920ca`) before the seeds were drawn (commit `fedf54fe`). The seed protocol and file checksums are in [`g3b-heldout-manifest.json`](g3b-heldout-manifest.json).
- Five fresh worlds (`1507826597, 1143232884, 1966914777, 2030510787, 544583729`), generated at node density 1, climate density 1 and fluid density 0.5 with no tectonic steps, each scored at climate densities 1 and 4. Both wet-land rain-shadow bands were supported at both densities, so no extension seed was drawn.

## Cohort result

| Item | Density 1 | Density 4 | Rule |
|---|---|---|---|
| Wet-land rain shadow, >2,000 m | 39 transects (4 worlds); 100.0% wet; raw +1794; terrain-added +911 | 30 (3); 100.0%; +1678; +869 | ≥75%, both medians >+150 — **pass** |
| Wet-land rain shadow, ≤2,000 m | 54 (5); 97.9%; +1359; +418 | 55 (5); 95.7%; +1119; +319 | **pass** |
| Equatorial/subtropical open-ocean ratio | 3.66–3.89; 5/5 | 3.62–3.89; 5/5 | ≥1.8 each world — **pass** |
| Warm-western minus cold-eastern coastal rain | equal-world mean **−127.9**; 3/5 positive | **+397.4**; 4/5 positive | equal-world mean >0 — **fail at density 1**, pass at density 4 |
| Deep-interior / near-coast ratio | max 0.138; 5/5 | max 0.137; 5/5 | ≤0.45 each world — **pass** |
| Polar land, cohort mean | 121.7 (per world 42–173) | 124.3 (34–181) | 20–250 — **pass**; every world also in range |
| Dynamic range | 5/5 | 5/5 | **pass** |
| Water ledger / positivity / transfers | max 2.58e−14; pass; pass | same run | **pass** |

Contrasts are in mm/yr. The density-1 miss is driven by seed 1507826597 (−1,235 mm/yr). At density 1 that world matches only two coast bands, 50–55°N and 55–60°S, and the 55–60°S band alone is −2,435 mm/yr. At density 1 the five worlds match 2–8 bands each; at density 4 they match 7–14.

**Post-hoc diagnostic, not a gate result:** restricted to the 20–40° bands, the equal-world mean is +42.4 mm/yr at density 1 (3 of 4 scored worlds positive) and +356.2 mm/yr at density 4 (5 of 5). These seeds are now exposed, so a band-scope change would need a new cohort.

## Per-world scorecard

| Seed | Density | Current Δ | Ratio | Interior | Polar | Wet >2 km / ≤2 km transects |
|---:|---:|---:|---:|---:|---:|---|
| 544583729 | 1 | +348 | 3.66 | 0.138 | 42 | 10 / 8 |
| 544583729 | 4 | +158 | 3.62 | 0.137 | 34 | 6 / 4 |
| 1143232884 | 1 | +87 | 3.82 | 0.102 | 173 | 8 / 28 |
| 1143232884 | 4 | +388 | 3.86 | 0.137 | 166 | 9 / 27 |
| 1507826597 | 1 | −1235 | 3.87 | 0.070 | 163 | 0 / 10 |
| 1507826597 | 4 | −112 | 3.88 | 0.063 | 181 | 0 / 14 |
| 1966914777 | 1 | −305 | 3.89 | 0.045 | 93 | 19 / 6 |
| 1966914777 | 4 | +641 | 3.88 | 0.049 | 92 | 15 / 7 |
| 2030510787 | 1 | +466 | 3.86 | 0.022 | 137 | 2 / 2 |
| 2030510787 | 4 | +913 | 3.89 | 0.006 | 149 | 0 / 3 |

## Runtime

This host has 6 cores and 8 GB of memory. The worst density-4 scorecard sample was 391 ms. The project owner directed that the runtime gate not be applied on this machine, which runs legacy `compute_climate` about 1.6× slower than the previous held-out host. A paired same-host full-snapshot test on tuning seed 507012855 gave candidate medians of 428 ms (γ_sst 0.25) and 437 ms (γ_sst 2.5). The previous candidate passed on the reference host at 280.97 ms worst case. Re-measure on the reference host before G3 is recorded as passed.

## Map observations (not scored)

On the annual maps, land beyond a few hundred kilometres of the coast is close to rainless on every world. The interior-ratio test passes partly because interiors are near zero; it has no lower bound. Open ocean also shows blocky texture and straight seams along HEALPix face boundaries. Both predate this change. The map title's en dash renders as a missing glyph.

## Artifacts and reproduction

- Per-world results: [`g3b-heldout-results.json`](g3b-heldout-results.json) (SHA-256 `77f54544410bfa5139ca2d04356b67e708b57ee793a7b7f897bb780e836a5c9e`); cohort score: [`g3b-cohort-score.json`](g3b-cohort-score.json).
- Ten annual maps in `g3b-heldout-maps.zip`, SHA-256 `b11167d2911a2601e5404890cea714d6760d96241e44f24b16f1baa9fc4b6e92`, kept outside the repository (B2 object `g3b-heldout-maps.zip`).

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py \
  --phase heldout --seeds 1507826597,1143232884,1966914777,2030510787,544583729 \
  --params analysis/issue1093/g3b-params.json --out g3b-heldout-worlds.json --maps-dir maps --timing-samples 3
backend/.venv/bin/python bin/debug/rfc0022_g3_cohort_score.py g3b-heldout-worlds.json --out g3b-cohort-score.json
```
