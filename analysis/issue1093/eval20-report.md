# RFC 0022 single-layer evaluation on 20 worlds

This evaluation uses the frozen steeper terrain candidate from the previous tuning tables. The 20 seeds were drawn after freezing the exact parameters and all draws were retained. Each world is a newly generated snapshot at node density 1 with no tectonic steps. Each seed runs at climate densities 1 and 4 with a matched four-season control and a flattened condensation control. The two densities are paired measurements of the same world.

**Rain-shadow fallback:** 6/20 worlds meet both thresholds at both densities. **Coastal currents:** 3/20 have the expected positive contrast at both densities. **Joint result:** 1/20 worlds pass both of these criteria at both densities.

## Threshold coverage

Density columns give pass / fail / unscored. The paired column counts worlds that pass at both densities. Missing qualifying geography is unscored.

| Criterion | Density 1 | Density 4 | Pass at both |
|---|---:|---:|---:|
| Rain shadow primary (≥75%, >150 mm/yr) | 2 / 18 / 0 | 1 / 19 / 0 | 1/20 |
| Rain shadow fallback (≥65%, >100 mm/yr) | 7 / 13 / 0 | 6 / 14 / 0 | 6/20 |
| Equatorial/subtropical ratio ≥1.8 | 20 / 0 / 0 | 20 / 0 / 0 | 20/20 |
| Warmer western currents are wetter | 4 / 16 / 0 | 4 / 16 / 0 | 3/20 |
| Interior/coast ratio ≤0.45 | 20 / 0 / 0 | 20 / 0 / 0 | 20/20 |
| Interior/coast ratio ≤0.55 | 20 / 0 / 0 | 20 / 0 / 0 | 20/20 |
| Polar land 20–250 mm/yr | 17 / 3 / 0 | 16 / 4 / 0 | 16/20 |
| At least one pixel <100 and one ≥2,500 mm/yr | 20 / 0 / 0 | 20 / 0 / 0 | 20/20 |

## Spread across worlds

Cells give median [minimum, maximum] · sample standard deviation over scored worlds. Each world contributes one value per density, regardless of the number of eligible transects.

| Measure | Density 1 | Density 4 |
|---|---:|---:|
| Windward wetter (%) | 53.7 [44.9, 86.4] · 11.8 | 56.2 [45.2, 88.8] · 11.0 |
| Median windward minus lee (mm/yr) | 0 [-7, 1,108] · 264 | 0 [-20, 1,202] · 272 |
| Warm western minus cold eastern (mm/yr) | -266 [-1,444, 513] · 424 | -268 [-655, 504] · 316 |
| Equatorial/subtropical open-ocean ratio | 3.835 [3.624, 3.976] · 0.091 | 2.773 [2.370, 3.021] · 0.163 |
| Interior/coast rainfall ratio | 0.044 [0.005, 0.206] · 0.055 | 0.034 [0.004, 0.203] · 0.060 |
| Deep-interior rain (mm/yr) | 42 [4, 190] · 51 | 36 [4, 197] · 54 |
| Polar land rain (mm/yr) | 129 [54, 357] · 86 | 155 [64, 386] · 89 |
| Global rain mean (mm/yr) | 2,031 [1,616, 2,581] · 243 | 2,250 [1,797, 2,809] · 260 |
| Highest annual pixel (mm/yr) | 14,635 [12,198, 17,193] · 1,540 | 34,133 [18,936, 44,764] · 6,711 |
| Area above 6,000 mm/yr (%) | 7.2 [4.7, 9.9] · 1.5 | 9.0 [6.2, 13.3] · 1.9 |
| Annual vs. four-season RMSE (mm/yr) | 185 [140, 222] · 24 | 365 [328, 421] · 23 |
| Median prototype runtime per case (ms) | 18.4 [17.6, 19.3] · 0.4 | 214 [205, 246] · 8 |

The rain-shadow fallback disagrees between densities on 1 of 20 worlds scored at both. The current contrast changes sign on 2 of 20 worlds scored at both. It is negative at both densities on 15 worlds. The typical within-world density difference in windward-wetter fraction is 2.5 percentage points (median absolute change), compared with a 11–12 percentage-point standard deviation across worlds. The rain-shadow pass/fail result is mostly a world-to-world difference in this sample.

Across 320 seasonal solves, the worst atmospheric ledger residual was 1.15e-11 and the worst rain transfer residual was 3.65e-16. All vapor and cloud columns were nonnegative. At density 4, 19/20 worlds stayed below 297.65 ms in all three warmed prototype samples. The slowest sample was 323.4 ms on seed `1552487416`, whose other two samples took 208.9 and 210.2 ms. These samples time the standalone solver path with prepared surface and grid data. They leave full production climate runtime unverified.

The seven failed polar cases across the two densities were all above 250 mm/yr. Although each case had both a dry and a wet pixel, density-4 maximum pixels ranged from 18,936 to 44,764 mm/yr. The simple dynamic-range check does not capture those excessive peaks.

## Per-world comparisons

Shadow cells show the windward-wetter fraction and median windward-minus-lee difference in mm/yr. A check mark indicates both fallback thresholds were met. Current contrast is warm western minus cold eastern rainfall in matched latitude bands, in mm/yr. Positive is the expected sign.

| Seed | D1 transects | D1 shadow | D1 current | D1 bands | D4 transects | D4 shadow | D4 current | D4 bands |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `56829169` | 237 | 47.7% / -1.1 | -713 | 3.84 | 248 | 45.2% / -20.3 | -302 | 2.73 |
| `1873573782` | 342 | 49.7% / -0.0 | -203 | 3.83 | 347 | 47.8% / -0.0 | -311 | 2.80 |
| `446766310` | 354 | 45.8% / -0.0 | -230 | 3.72 | 414 | 55.6% / +0.0 | -25 | 2.72 |
| `480411407` | 353 | 75.6% / +379.1 ✓ | +57 | 3.85 | 389 | 69.7% / +147.3 ✓ | -15 | 2.98 |
| `308721696` | 464 | 55.0% / +0.0 | -217 | 3.96 | 427 | 57.4% / +0.0 | -250 | 2.96 |
| `222313171` | 257 | 67.3% / +123.7 ✓ | +85 | 3.90 | 257 | 70.0% / +271.7 ✓ | +504 | 2.81 |
| `454789835` | 239 | 51.9% / +0.0 | -594 | 3.76 | 255 | 54.1% / +0.0 | -455 | 2.67 |
| `1154095371` | 286 | 74.5% / +267.1 ✓ | -109 | 3.71 | 306 | 71.2% / +216.8 ✓ | -307 | 2.47 |
| `932086567` | 191 | 86.4% / +1107.6 ✓ | -1,444 | 3.88 | 206 | 88.8% / +1202.0 ✓ | -319 | 2.73 |
| `2079579731` | 222 | 49.5% / -0.0 | +192 | 3.76 | 238 | 58.8% / +0.7 | +486 | 2.66 |
| `119905188` | 407 | 57.2% / +0.2 | -302 | 3.86 | 446 | 54.3% / +0.0 | -286 | 2.80 |
| `1223733276` | 281 | 46.6% / -0.1 | -655 | 3.88 | 313 | 46.3% / -0.0 | -655 | 2.81 |
| `1552487416` | 170 | 66.5% / +277.2 ✓ | -666 | 3.88 | 187 | 62.6% / +102.9 | -518 | 2.79 |
| `612738670` | 185 | 44.9% / -7.1 | -826 | 3.89 | 207 | 45.4% / -0.0 | -547 | 2.91 |
| `1666787721` | 388 | 48.7% / -0.1 | -221 | 3.62 | 402 | 48.8% / -0.0 | -78 | 2.63 |
| `146696251` | 386 | 55.4% / +0.0 | +513 | 3.78 | 396 | 54.8% / +0.0 | +24 | 2.75 |
| `1470943448` | 280 | 52.5% / +8.2 | -599 | 3.77 | 321 | 50.8% / +0.1 | -16 | 2.98 |
| `80957953` | 429 | 68.1% / +241.1 ✓ | -345 | 3.98 | 412 | 65.0% / +103.7 ✓ | -387 | 3.02 |
| `606147683` | 328 | 67.7% / +310.3 ✓ | -426 | 3.75 | 340 | 66.8% / +198.2 ✓ | -155 | 2.75 |
| `281418712` | 526 | 52.5% / +0.0 | -198 | 3.71 | 519 | 56.8% / +0.0 | +248 | 2.37 |

## Reproduction

The [manifest](eval20-manifest.json) identifies the starting code commit and records seeds in draw order. The [parameter file](eval20-single-layer-params.json) makes every setting explicit. The raw output contains per-case wake profiles, area-weighted seasonal comparisons, water residence times, ocean evaporation and rain shares, and Köppen land shares. Density-1 and density-4 annual precipitation maps use the same displayed scale.

Raw output SHA-256: `3d307e179111db5e8aac1943ea3648dfea8d76b7630018532d2cb766ab54d364`.

```bash
eval_seeds="$(python3 -c 'import json; print(",".join(map(str, json.load(open("analysis/issue1093/eval20-manifest.json"))["seeds"])))')"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 backend/.venv/bin/python \
  bin/debug/rfc0022_g3_worlds.py --phase heldout --seeds "$eval_seeds" \
  --params analysis/issue1093/eval20-single-layer-params.json \
  --out full-results.json --maps-dir maps --timing-samples 3
```
