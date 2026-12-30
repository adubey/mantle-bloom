# Gate S1b Evaluation — Zoomable Cutaway with Passive Slabs (#1272)

Evaluated on development seed `591453549` (`node_density=1.0`, `f_seed=0.20`, `50 × 1 Myr` plates-only steps) using `bin/debug/s1b_cross_section_eval.py`. Held-out seeds and seed `1208867245` were not touched. Option A parity wording follows the owner-settled plan ([#issuecomment-7865597765](https://github.com/adubey/mantle-bloom/issues/1272#issuecomment-7865597765)).

- **Result JSON:** [`s1b-evaluation.json`](s1b-evaluation.json)
- **Overall Gate S1b:** **PASS** (`overall_pass: true`, `latency_status: "pass"`)
- **Saved world SHA-256:** `79dec10520652a6e76e9a9b4258dbc725d6735754436d977405bc40f6a8163ca`
- **Baseline:** detached `origin/main` worktree at `07d197a6` (post-PR #1273 merge)
- **Command:**
  ```bash
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1b_cross_section_eval.py eval \
    --reuse-world --world-path ~/mantle-bloom-captures/issue-1272/world-591453549-50myr.mbworld \
    --baseline-dir <issue-1272-baseline> \
    --out-json analysis/issue1272/s1b-evaluation.json \
    --captures-dir ~/mantle-bloom-captures/issue-1272
  ```
- **Cost:** initial 50 Myr evolve + eval `76.72 s` (`peak_rss 390.7 MB`); `--reuse-world` re-eval `13.31 s` (`peak_rss 266.1 MB`).

## Data Pre-Check (before rendering)

| Population | Count | Total Volume (`m³`) |
|---|---|---|
| Attached fronts | 63 | — |
| `SlabRibbon` rows | 500 | `3.192e+17` |
| `SlabInventory` `0–660 km` | 294 | `1.941e+17` |
| `SlabInventory` `660–1,700 km` | 1,008 | `3.456e+18` |
| `SlabInventory` `1,700–2,890 km` | 407 | `4.798e+18` |
| `SlabInventory` total (max depth `2,875.5 km`) | 1,709 | `8.448e+18` |

Deep `≥ 1,700 km` parcels are present (`has_deep_1700_plus_data: true`), so all three pixel bands were required.

## Coverage Scan

Scanned `720` cuts (`120` arc positions × `6` plane angles: `0°, 30°, 60°, 90°, -30°, -60°`):
- Attached ribbons intersect **`208 / 720` (`28.9%`)** cuts. *(Lower bound on plane–slab intersections: trace-only intersection misses cuts passing through a slab footprint without crossing the trench trace; see `docs/api-reference.md`.)*
- Inventory parcels intersect **`590 / 720` (`81.9%`)** cuts.

## Image-Difference & Option A Parity (`1100×611`)

Attached ribbon and inventory parcel contributions are measured separately (`full vs. ribbons-empty` and `full vs. inventory-empty`) so parcels cannot mask missing ribbons.

| Depth (`km`) | Selected Cut | `\|cos θ\|` / Deepest | Band (`km`) | Ribbon Diff (`px`) | Parcel Diff (`px`) | Total Diff (`px`) | Parity Diff (`px`, bar `= 0`) | Status |
|---|---|---|---|---|---|---|---|---|
| `350` | `-30°`, pos `60` | `0.912` (`48` segs) | `[0, 350]` | `9,516` (`≥ 20`) | `3,086` | `12,534` | `0` | PASS |
| `1,000` | `-60°`, pos `66` | `0.979` (front `196` gap `331.18 km`) | `[560, 760]` | `174` (`≥ 20`) | `1,977` (`≥ 20`) | `2,151` | `0` | PASS |
| `2,890` | `30°`, pos `52` | `2,875.5 km` (`96` ≥ `1,700 km`) | `[1700, 2890]` | `0` | `15,989` (`≥ 20`) | `15,989` | `0` | PASS |

The `1,000 km` cut's `331.18 km` terminal sea-level-datum gap (front `196`) reflects the documented midpoint-line point-parcel transfer limit (`docs/api-reference.md`).

## Render Latency (`1100×611`, 5 warm renders/depth, cut `30°` pos `52`)

| Configuration | Median (`ms`) | Mean (`ms`) | Ratio vs. `origin/main` `350 km` |
|---|---|---|---|
| `origin/main` `350 km` baseline | `77.46` | `77.43` | `1.000×` |
| Branch `350 km` | `84.74` | `84.67` | `1.094×` |
| Branch `700 km` | `87.38` | `87.50` | `1.128×` |
| Branch `1,400 km` | `91.55` | `91.29` | `1.182×` |
| Branch `2,890 km` | `97.97` | `97.95` | **`1.265×`** (pass bar `≤ 1.500×`) |

**Prefetch-batch estimate:** shallow `120` frames ≈ `10.17 s`; deep (`depth_km > 400`) capped at `24` frames ≈ `2.35 s`.

## Visual Inspection Notes

Inspected `s1b-{350,1000,2890}km-slabs-on.png` (stored locally outside the repo in `~/mantle-bloom-captures/issue-1272/`). Initial inspection caught three polish defects that were fixed and re-verified before closing Gate S1b:
1. Replaced Unicode `×` (missing-glyph box in PIL's default bitmap font) with ASCII `x` in the subtitle.
2. Replaced per-row closed outlines inside attached slabs with continuous outer upper/lower edges (plus end caps).
3. Added a dark backdrop behind the `660 km transition zone` and `2,890 km CMB` labels so they remain legible across horizon lines and slabs.
