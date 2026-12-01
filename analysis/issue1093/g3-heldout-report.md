# RFC 0022 G3 held-out evaluation

**Result: G3 does not pass.** The revised wet-land rain-shadow score passes at both densities, as do the open-ocean rainfall ratio, continental-interior ratio, water ledger, positivity, rain transfers, dynamic range, and the density-4 full-snapshot runtime. The expected warm-western versus cold-eastern current contrast is reversed on average in this cohort. One of six worlds falls below the 20 mm/year lower polar-land target at both densities.

## Frozen evaluation

- Six fresh generated worlds, each evaluated at climate densities 1 and 4; the sixth was added only because the initial five missed the preregistered density-4 low-elevation wet-land support minimum by one transect.
- Candidate: `strong_topographic_beta_single_layer`, with unchanged parameters from [`eval20-single-layer-params.json`](eval20-single-layer-params.json). The file SHA-256 and seed protocol are in [`g3-heldout-manifest.json`](g3-heldout-manifest.json).
- Seeds were drawn after freezing the parameters, revised scorecard and timing protocol. No parameter or scorecard tuning used these six seeds.
- Each world is newly generated at node density 1, climate density 1 and fluid density 0.5, with no tectonic steps. Densities 1 and 4 are paired on each world.
- Candidate runtime: one warm-up plus five measured full `ClimateFields` snapshots per world at density 4; the path includes terrain sampling, wind, currents, LFPM, water transfers, field classification and swells. Static grids/remap geometry are reused. Limit: strictly below 297.65 ms.
- Scorecard runs: one warm-up and three measured two-solstice samples per world and density.

## Rain-shadow result

Wet windward means at least 1,000 mm/year in the ridge run. Land-both-sides requires all six slope samples to be land. Mean elevation uses the crest and sampled slope land points; ocean depths are excluded. Terrain-added contrast is ridge windward-minus-lee contrast minus the matched control contrast with condensation terrain capped at 700 m. Each world contributes equally to the band-level wet fraction; medians are taken over the per-world median contrasts.

| Density | Category | Mean elevation | Transects (worlds) | Mean world wet fraction | Median of world raw contrasts (mm/yr) | Median of world terrain-added contrasts (mm/yr) | Primary gate |
|---:|---|---|---:|---:|---:|---:|---|
| 1 | land wet windward | >2,000 m | 52 (4) | 96.3% | 1911.9 | 729.5 | PASS |
| 1 | land wet windward | ≤2,000 m | 38 (5) | 95.3% | 1825.5 | 184.0 | PASS |
| 1 | land dry windward | >2,000 m | 538 (4) | 54.2% | 0.1 | -1.0 | Diagnostic |
| 1 | land dry windward | ≤2,000 m | 125 (6) | 69.4% | 47.0 | 1.5 | Diagnostic |
| 1 | other ocean sampled | >2,000 m | 293 (4) | 37.4% | -297.9 | 46.6 | Diagnostic |
| 1 | other ocean sampled | ≤2,000 m | 567 (6) | 55.2% | 294.9 | 0.0 | Diagnostic |
| 4 | land wet windward | >2,000 m | 55 (4) | 98.4% | 1892.7 | 776.2 | PASS |
| 4 | land wet windward | ≤2,000 m | 41 (5) | 100.0% | 2214.9 | 379.2 | PASS |
| 4 | land dry windward | >2,000 m | 537 (4) | 58.7% | 0.0 | -4.1 | Diagnostic |
| 4 | land dry windward | ≤2,000 m | 134 (6) | 70.5% | 29.9 | 0.1 | Diagnostic |
| 4 | other ocean sampled | >2,000 m | 304 (4) | 45.0% | -67.2 | 71.7 | Diagnostic |
| 4 | other ocean sampled | ≤2,000 m | 571 (6) | 62.1% | 545.7 | 0.1 | Diagnostic |

Both wet-windward land elevation bands meet the primary thresholds at densities 1 and 4. Dry-windward and ocean-sampled transects remain diagnostic categories; their weak or mixed response does not count against the rain-shadow gate. The old all-transect aggregate (retained in the raw JSON) misses the fallback on most worlds, consistent with mixing dry and ocean-crossing cases into the wet land-to-land population.

## Other G3 criteria

| Criterion | Density 1 | Density 4 | Threshold / outcome |
|---|---|---|---|
| Open-ocean equatorial/subtropical rainfall ratio | 3.83–4.00; 6/6 pass | 3.83–4.02; 6/6 pass | ≥1.8; pass |
| Matched warm-western minus cold-eastern coastal rain | equal-world mean −359.3 mm/yr; positive in 1/6 | equal-world mean −124.4 mm/yr; positive in 2/6 | Expected positive asymmetry; fail at both densities |
| Deep-interior / near-coast rain ratio | maximum 0.155; 6/6 pass | maximum 0.113; 6/6 pass | ≤0.45 primary; pass |
| Polar land mean precipitation | cohort mean 129.7; range 17.6–248.8; 5/6 worlds in range | cohort mean 118.4; range 16.0–211.3; 5/6 worlds in range | 20–250 mm/yr; cohort means pass, one world falls below 20 at both densities |
| Dynamic range | 6/6 pass | 6/6 pass | Every world has a pixel <100 and a pixel ≥2,500 mm/year; pass |
| Atmospheric water closure | maximum 1.71e−14 | maximum 1.71e−14 | <1e−10; pass |
| Parent/annual transfer closure | maximum 2.43e−16 | maximum 2.43e−16 | <1e−12; pass |

## Density-4 full-snapshot timing

| Seed | Candidate median (ms) | Candidate max (ms) | Legacy `compute_climate` median (ms) | Gate |
|---:|---:|---:|---:|---|
| 2050752511 | 278.54 | 280.97 | 178.25 | PASS |
| 1826929100 | 255.33 | 256.57 | 149.04 | PASS |
| 1552694311 | 267.60 | 271.20 | 166.92 | PASS |
| 148405064 | 260.25 | 262.62 | 151.96 | PASS |
| 178061193 | 273.01 | 275.76 | 167.61 | PASS |
| 809290276 | 273.00 | 279.69 | 167.69 | PASS |

Worst candidate sample: 280.97 ms; strict limit: 297.65 ms. All six held-out worlds pass this timing check.

## Four-season comparison, wake and water diagnostics

| Density | Annual two-solstice vs four-season RMSE (median [min, max], mm/yr) | Median wake deficit vs capped-terrain control at 900 / 1,350 / 1,800 / 2,250 km | Median residence time (days) | Median ocean evaporation share | Median ocean precipitation share |
|---:|---:|---|---:|---:|---:|
| 1 | 166.2 [142.2, 188.7] | 2.4% / -0.1% / 0.1% / -0.1% | 1.16 | 98.4% | 93.3% |
| 4 | 230.1 [190.0, 269.5] | 3.8% / 0.8% / 0.1% / 0.1% | 1.16 | 98.4% | 93.8% |

Each case’s full annual/solstice/four-season area-weighted bias and RMSE, downwind profiles, seasonal residence times and ocean water shares are in the raw results JSON. The per-world Köppen land shares are also included there. The annual map is generated for every world-density pair at the same 0–6,000+ mm/year display scale; high values clip at the scale ceiling. The twelve PNGs are packaged in the private held-out maps archive linked from the run handoff.

## Per-world scorecard

| Seed | Density | Eligible transects | Wet land >2,000 m (n / wet %, terrain-added mm/yr) | Wet land ≤2,000 m (n / wet %, terrain-added mm/yr) | Rain bands | Current Δ (mm/yr) | Interior ratio | Polar land (mm/yr) | Dynamic range |
|---:|---:|---:|---|---|---|---:|---:|---:|---|
| 148405064 | 1 | 126 | N/A | 8 / 87.5% / -0.2 | 3.99 | 229.7 | 0.060 | 248.8 | pass |
| 148405064 | 4 | 111 | N/A | 5 / 100.0% / -0.0 | 4.02 | 70.4 | 0.032 | 211.3 | pass |
| 178061193 | 1 | 246 | 3 / 100.0% / 319.0 | 9 / 88.9% / 184.0 | 3.94 | -437.5 | 0.155 | 129.9 | pass |
| 178061193 | 4 | 246 | 2 / 100.0% / 236.0 | 12 / 100.0% / 416.9 | 4.00 | -167.3 | 0.113 | 118.3 | pass |
| 809290276 | 1 | 377 | 18 / 88.9% / 1139.9 | 6 / 100.0% / 1365.2 | 3.90 | -547.7 | 0.012 | 162.7 | pass |
| 809290276 | 4 | 404 | 16 / 93.8% / 1519.1 | 12 / 100.0% / 379.2 | 3.94 | -413.7 | 0.011 | 151.9 | pass |
| 1552694311 | 1 | 390 | 28 / 96.4% / 1307.4 | 6 / 100.0% / 752.3 | 3.83 | -212.5 | 0.023 | 17.6 | pass |
| 1552694311 | 4 | 415 | 34 / 100.0% / 877.9 | 6 / 100.0% / 402.4 | 3.83 | -140.9 | 0.022 | 16.0 | pass |
| 1826929100 | 1 | 145 | N/A | 9 / 100.0% / 75.5 | 4.00 | -705.8 | 0.000 | 137.0 | pass |
| 1826929100 | 4 | 134 | N/A | 6 / 100.0% / -15.3 | 4.00 | -166.2 | 0.000 | 133.2 | pass |
| 2050752511 | 1 | 329 | 3 / 100.0% / 274.1 | N/A | 3.83 | -481.9 | 0.081 | 82.1 | pass |
| 2050752511 | 4 | 332 | 3 / 100.0% / 674.5 | N/A | 3.86 | 71.1 | 0.084 | 79.8 | pass |

## Artifacts and reproduction

- Frozen seed and protocol: [`g3-heldout-manifest.json`](g3-heldout-manifest.json).
- Full per-world metrics, seasonal diagnostics, water shares, Köppen shares and category rows: [`g3-heldout-results.json`](g3-heldout-results.json).
- Full-snapshot timing samples: [`g3-heldout-full-snapshot-timing.json`](g3-heldout-full-snapshot-timing.json).
- Map archive: twelve annual maps, six worlds × two densities; retained outside the repository per the project large-output policy.
- SHA-256: results `0f21dd7c4797a8ed90857eb9c90cfcb4d3043606d3bfe20e717298a9da03c0fd`; timing `c707a3e514166d236086e0eaa082668d72a30620712a24234bc39022feaa80da`; map archive `b6baeadcc533e8cf36486574cc8894809d5f27f07a7a498eb9aba81410d25d8e`.

Commands used (run from repository root):

```bash
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_worlds.py --phase heldout \
  --seeds 2050752511,1826929100,1552694311,148405064,178061193 \
  --params analysis/issue1093/eval20-single-layer-params.json \
  --out /private/tmp/rfc0022-g3-heldout/heldout-worlds.json \
  --maps-dir /private/tmp/rfc0022-g3-heldout/maps --timing-samples 3

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_worlds.py --phase heldout_extension --seeds 809290276 \
  --params analysis/issue1093/eval20-single-layer-params.json \
  --out /private/tmp/rfc0022-g3-heldout/heldout-extension.json \
  --maps-dir /private/tmp/rfc0022-g3-heldout/maps --timing-samples 3

OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_full_snapshot.py --phase heldout \
  --seeds 2050752511,1826929100,1552694311,148405064,178061193,809290276 \
  --params analysis/issue1093/eval20-single-layer-params.json \
  --out analysis/issue1093/g3-heldout-full-snapshot-timing.json
```
