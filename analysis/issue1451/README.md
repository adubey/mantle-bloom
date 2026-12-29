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

*Pending replay execution (waiting for `compute_budget.py` `RUN`).*
