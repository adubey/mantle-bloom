# Issue #1451 — Shelf grounding cap replay analysis

## Preregistration (committed before any replay execution)

- **Baseline commit (`origin/main`):** `b11f374caa22a04ec573dc59102b0a4c6cd5da50`
- **Experiment branch:** `gemini/issue-1451-shelf-grounding-cap` (implementation through `5027680a`, diagnostic `probe_1451_grounding.py`)
- **Rule under test:** Connected-ocean glacier grounding eligibility capped at `GLACIER_MAX_GROUNDING_WATER_DEPTH_M = 500.0 m` (relative to sea level and unloaded bed), deep-ocean wall beds evaluated at the wall midpoint clamped to `-500 m` below sea level, `deep_ocean_wall_d_max` extended to `phi[i] + 0.5 * length[e]`, and `< 3`-node coastal uniform bodies bounded by `coastal_half_edge_max_depth`.

### Source saves (verified SHA-256)

| World | Elapsed (yr) | Sea level (m) | Nodes | SHA-256 |
|---|---:|---:|---:|---|
| `997271774` | 87,400,000 | −408.15 | 132,407 | `07971ee25cdbc364cd887ea8f4fffc69ceed49b1933d09ea38e3864ea95328b8` |
| `910211954` | 220,400,000 | −898.71 | 133,489 | `8a51374c6b95335db7642be356b064d8237b2262909c3b4771fffa5cb8de43ed` |
| `439372461` | 63,970,000 | −763.21 | 128,216 | `9be3827715a9fdce8ac3fa1efb0574cb0a43e59aea950a54dc30cadb1736ca1b` |
| Earth (`etopo2022-settled`) | 0 | +21.02 | 124,564 | `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a` |

### Load-only connected-ocean bathymetry (unloaded bed, area-weighted)

| World | Depth bin | Global area (M km²) | Share | North polar ≥60°N (M km²) | South polar ≤−60°S (M km²) | Opening glacier ice (km³) |
|---|---|---:|---:|---:|---:|---:|
| `997271774` | 0–200 m | 5.92 | 1.6% | 0.11 | 0.42 | 0.06 |
| `997271774` | >200–500 m | 4.50 | 1.2% | 0.22 | 0.69 | 0.00 |
| `997271774` | >500–1,000 m | 6.85 | 1.9% | 0.39 | 0.86 | 0.00 |
| `997271774` | >1,000 m | 344.23 | 95.2% | 30.13 | 18.08 | 0.00 |
| `910211954` | 0–200 m | 3.75 | 1.1% | 0.25 | 0.00 | 0.00 |
| `910211954` | >200–500 m | 3.10 | 0.9% | 0.22 | 0.00 | 0.02 |
| `910211954` | >500–1,000 m | 4.95 | 1.4% | 0.41 | 0.00 | 4.14 |
| `910211954` | >1,000 m | 333.34 | 96.6% | 9.55 | 34.06 | 0.00 |
| `439372461` | 0–200 m | 5.43 | 1.7% | 0.72 | 0.37 | 633,001.99 |
| `439372461` | >200–500 m | 13.39 | 4.2% | 1.04 | 0.53 | 227,400.25 |
| `439372461` | >500–1,000 m | 41.65 | 13.0% | 1.87 | 6.38 | 416,763.59 |
| `439372461` | >1,000 m | 259.72 | 81.1% | 27.58 | 22.43 | 230,318,198.70 |
| Earth | 0–200 m | 29.93 | 8.0% | 6.48 | 1.51 | 137,663.34 |
| Earth | >200–500 m | 11.06 | 3.0% | 3.21 | 3.50 | 13,148.33 |
| Earth | >500–1,000 m | 10.13 | 2.7% | 0.96 | 4.10 | 0.00 |
| Earth | >1,000 m | 320.77 | 86.3% | 6.88 | 18.35 | 0.00 |

Ocean area removed from former eligible domain (`>500–4,585 m`): `997` 199.60 M km², `910` 284.66 M km², `439` 244.71 M km², Earth 205.38 M km². Maximum bin-area residual: `6e-8 km²`.

### Replay matrix (18 arms + 2 shared warm-ups)

- `997271774` (100 kyr from shared 10-day warmed bytes): `d2` 250 yr, `approx-pred-tight` 250 yr base, `d2` 125 yr.
- `910211954` (100 kyr from shared 10-day warmed bytes): `d2` 250 yr, `approx-pred-tight` 250 yr base.
- `439372461` (untouched save, plate motion active, 4/4/1 densities): `d2` 250 yr (first step), `approx-pred-tight` 100 kyr.
- Earth (`etopo2022-settled`, untouched save, plate motion off, 1 kyr): `d2` 250 yr, `approx-pred-tight` 250 yr base.

### Frozen acceptance gates

| Metric | Gate |
|---|---|
| Closing ice on connected ocean >500 m (experiment, every solve) | Exactly 0 km³ |
| Excluded deep-ocean nodes in body/domain ownership | 0 |
| Ice ledger normalized residual | ≤ `1e-10` |
| Glacier-water ledger normalized residual | ≤ `1e-10` |
| Integrated depth vs ledger closing rel. err. | ≤ `1e-10` |
| Per-node vs ledger calving rel. err. | ≤ `1e-10` |
| `997` production vs fixed 250 yr | ≤ 5% absolute |
| `997` fixed 125 vs 250 yr | ≤ 5% absolute |
| `910` production vs fixed 250 yr | ≤ 5% absolute |
| `910` land volume vs baseline | ≤ 5% absolute |
| Land nodes at 5,000 m cap (closing and peak) | No increase vs baseline |
| `439` tropical abyssal ice (after first solve) | 0 km³ |
| `439` first-substep opening rejection rel. err. | ≤ `1e-10` |
| Earth Antarctica & Greenland-region volume (1 kyr) | Within ±10% of baseline |
| Earth polar grounded shelf area (1 kyr) | ≥ 80% of baseline |

## Results

**Conclusion:** All **16/16** preregistered hard acceptance gates **PASS**. Capping grounded marine ice eligibility at 500 m (with midpoint-evaluated deep-ocean wall beds, extended `deep_ocean_wall_d_max`, and bounded coastal uniform islands) eliminates the abyssal ocean ice runaway across all four worlds, collapses the `997271774` `approx-pred-tight` vs `d2` gap from **−31.4%** to **−0.26%**, collapses the fixed `125 yr` vs `250 yr` gap from **+18.4%** to **+2.49%**, calves **230.735 M km³** (`first-250`) / **230.481 M km³** (`production`) of legacy abyssal ice on `439372461` with **0.0** relative opening-rejection error, preserves Earth's Antarctica (**−0.13%** prod vs 7.942 M km³ control), Greenland-region (**+0.69%** prod), and polar shallow-shelf grounded area (**98.84%** prod / **96.73%** d2-250; Antarctic shelf **95.64%** d2-250), and speeds up the `997271774` replays **1.8×–5.3×**.

*Solve-time vs post-step state:* The `0.0` deep-ocean ice gate is measured at every glacier solve. After `eustasy.update_sea_level` raises sea level (~45 m) following the `439` `first-250` solve, `final.deep_ocean_vol_km3` is 3,103 km³ (cells pushed past 500 m by that end-of-step sea-level rise; they calve on the next solve).

*Polar shallow-shelf retention across all four worlds:* On Earth (where control had no abyssal runaway), polar shelf retention is **98.84%** (`production`) and **96.73%** (`d2-250`). On the three synthetic worlds, control shelf ice was contiguous with the runaway abyssal sheet, so `final.polar_shelf_grounded_covered_km2` drops sharply once the abyssal sheet is removed: `910` `production` 251,048 → 111,260 km² (**44%**), `910` `d2-250` 249,069 → 190,006 km² (**76%**), `997` `production` 108,590 → 69,806 km² (**64%**), `997` `d2-250` 334,615 → 72,578 km² (**22%**), `997` `d2-125` 349,898 → 67,250 km² (**19%**), `439` `first-250` 228,492 → 14,844 km² (**6%**), `439` `production` 235,190 → 998 km² (**0.4%**).

### Scorecard

| Metric (units) | Control (`b11f374c`) | Experiment (`ae71915d`) | Gate / Target | Status |
|---|---:|---:|---|---|
| Experiment max deep-ocean closing ice (any solve, km³) | 584,967,074 | **0.0** | `== 0` | **PASS** |
| Excluded deep-ocean nodes in body/domain ownership | — | **False** | `False` | **PASS** |
| Max normalized ice residual | — | **5.99e-16** | `<= 1e-10` | **PASS** |
| Max normalized glacier-water residual | — | **8.35e-17** | `<= 1e-10` | **PASS** |
| Max closing integrated vs ledger rel. err. | — | **1.65e-16** | `<= 1e-10` | **PASS** |
| Max per-node vs ledger calving rel. err. | — | **5.47e-15** | `<= 1e-10` | **PASS** |
| `997` production vs `d2-250` (%) | −31.4% | **−0.26%** | `<= 5% abs` | **PASS** |
| `997` fixed `d2-125` vs `d2-250` (%) | +18.4% | **+2.49%** | `<= 5% abs` | **PASS** |
| `910` production vs `d2-250` (%) | −6.8% | **+1.48%** | `<= 5% abs` | **PASS** |
| `910` land volume vs baseline (%) | — | **+3.45%** | `<= 5% abs` | **PASS** |
| `439` tropical deep-ocean ice (any solve, km³) | 90.70 M (tropical peak; 232.3 M global peak) | **0.0** | `== 0` | **PASS** |
| `439` opening rejection rel. err. | — | **0.0** | `<= 1e-10` | **PASS** |
| Land nodes at 5,000 m cap (closing & peak) | 9 matched arms | **0 increases** | 0 increases | **PASS** |
| Earth Antarctica volume (1 kyr, prod vs baseline) | 7.942 M km³ | **−0.13%** | within ±10% | **PASS** |
| Earth Greenland-region volume (1 kyr, prod vs baseline) | — | **+0.69%** | within ±10% | **PASS** |
| Earth polar grounded shelf area retained (1 kyr, prod / d2-250) | 507,971 km² (prod) | **98.84% / 96.73%** | `>= 80%` | **PASS** |

### Full 18-arm matrix

| World | Revision | Arm | Total (M km³) | Land (M km³) | Shelf (M km³) | Solve-max deep (M km³) | Land cap (end / peak) | Wall (s) | Peak RSS (MB) |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| `997` | control | `d2-125` | 603.346 | 21.372 | 0.444 | 584.967 | 0 / 1 | 215.8 | 1,368.9 |
| `997` | control | `d2-250` | 509.708 | 21.324 | 0.417 | 487.869 | 0 / 0 | 91.3 | 1,467.1 |
| `997` | control | `production` | 349.739 | 20.124 | 0.213 | 329.381 | 0 / 1 | 32.8 | 1,580.3 |
| `997` | experiment | `d2-125` | 17.786 | 17.720 | 0.030 | 0.000 | 0 / 1 | 40.5 | 1,171.5 |
| `997` | experiment | `d2-250` | 17.354 | 17.288 | 0.033 | 0.000 | 0 / 0 | 25.8 | 1,235.8 |
| `997` | experiment | `production` | 17.308 | 17.242 | 0.032 | 0.000 | 0 / 0 | 18.5 | 1,110.9 |
| `910` | control | `d2-250` | 53.277 | 47.513 | 0.169 | 9.319 | 4 / 7 | 78.6 | 1,017.9 |
| `910` | control | `production` | 49.671 | 47.276 | 0.191 | 9.486 | 2 / 7 | 48.1 | 1,107.3 |
| `910` | experiment | `d2-250` | 48.396 | 48.126 | 0.101 | 0.000 | 2 / 5 | 53.0 | 1,116.1 |
| `910` | experiment | `production` | 49.114 | 48.908 | 0.048 | 0.000 | 2 / 6 | 34.1 | 1,243.3 |
| `439` | control | `first-250` | 234.032 | 2.478 | 0.299 | 230.851 | 0 / 0 | 13.7 | 1,277.3 |
| `439` | control | `production` | 235.208 | 2.495 | 0.299 | 232.303 | 0 / 1 | 46.3 | 1,126.7 |
| `439` | experiment | `first-250` | 2.055 | 1.918 | 0.004 | 0.000 | 0 / 0 | 13.2 | 1,251.7 |
| `439` | experiment | `production` | 1.542 | 1.463 | 0.000 | 0.000 | 0 / 0 | 21.6 | 1,231.4 |
| Earth | control | `d2-250` | 14.175 | 13.921 | 0.242 | 0.010 | 0 / 0 | 10.2 | 1,089.3 |
| Earth | control | `production` | 14.210 | 13.963 | 0.234 | 0.010 | 0 / 0 | 10.3 | 1,079.8 |
| Earth | experiment | `d2-250` | 14.208 | 13.977 | 0.228 | 0.000 | 0 / 0 | 10.0 | 1,171.5 |
| Earth | experiment | `production` | 14.192 | 13.962 | 0.227 | 0.000 | 0 / 0 | 10.1 | 1,152.0 |

### Execution notes

- Matrix ran with the project owner's explicit budget override for concurrent host work; all 18 arms ran strictly serially in fresh backend-isolated worker processes.
- Control `997` `.bloom` outputs were deleted after JSON capture to free disk space before restart; compact JSON summaries are checked in at `analysis/issue1451/comparison.json`, and raw capture hashes are recorded in `SHA256SUMS` in the private capture directory.
- Prepared lesson regeneration (`water_lesson.json`, `water_lesson_made_up.json`, `ice_sea_lesson.json`) is handled separately in Milestone 4 / noted in the PR body.
