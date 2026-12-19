# Gate S1b Evaluation — Zoomable Cutaway with Passive Slabs (#1272)

Evaluated on development seed `591453549` (`node_density=1.0`, `f_seed=0.20`, `50 × 1 Myr` plates-only steps) using `bin/debug/s1b_cross_section_eval.py`. Held-out seeds and seed `1208867245` were not touched.

- **Result JSON:** [`s1b-evaluation.json`](s1b-evaluation.json)
- **Overall Gate S1b:** **PASS** (`overall_pass: true`)
- **Baseline:** detached `origin/main` worktree at `07d197a6` (post-PR #1273 merge)
- **Command:**
  ```bash
  PYTHONPATH=backend backend/.venv/bin/python bin/debug/s1b_cross_section_eval.py eval \
    --baseline-dir <issue-1272-baseline> \
    --out-json analysis/issue1272/s1b-evaluation.json \
    --captures-dir ~/mantle-bloom-captures/issue-1272
  ```
- **Cost:** initial 50 Myr evolve + eval `76.72 s` (`peak_rss 390.7 MB`); `--reuse-world` re-eval `13.32 s` (`peak_rss 261.8 MB`).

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
- Attached ribbons intersect **`208 / 720` (`28.9%`)** cuts.
- Inventory parcels intersect **`590 / 720` (`81.9%`)** cuts.

## Image-Difference & Option A Parity (`1100×611`)

| Depth (`km`) | Selected Cut | `\|cos θ\|` / Deepest | Band (`km`) | Total Diff (`px`) | Band Diff (`px`, bar `≥ 20`) | Parity Diff (`px`, bar `= 0`) | Status |
|---|---|---|---|---|---|---|---|
| `350` | `-30°`, pos `60` | `0.912` (`48` segs) | `[0, 350]` | `12,561` | `12,534` | `0` | PASS |
| `1,000` | `-60°`, pos `66` | `0.979` (660-gap `331.3 km`) | `[560, 760]` | `8,143` | `2,151` | `0` | PASS |
| `2,890` | `30°`, pos `52` | `2,875.5 km` (`96` ≥ `1,700 km`) | `[1700, 2890]` | `27,800` | `15,989` | `0` | PASS |

The `1,000 km` cut's `331.3 km` in-plane gap between the ribbon's deep end and the nearest sub-660 parcel reflects the documented midpoint-line point-parcel transfer limit (`docs/api-reference.md`).

## Render Latency (`1100×611`, 5 warm renders/depth, cut `30°` pos `52`)

| Configuration | Median (`ms`) | Mean (`ms`) | Ratio vs. `origin/main` `350 km` |
|---|---|---|---|
| `origin/main` `350 km` baseline | `76.81` | `76.85` | `1.000×` |
| Branch `350 km` | `80.81` | `80.75` | `1.052×` |
| Branch `700 km` | `83.68` | `83.72` | `1.089×` |
| Branch `1,400 km` | `87.70` | `87.90` | `1.142×` |
| Branch `2,890 km` | `94.17` | `94.32` | **`1.226×`** (pass bar `≤ 1.500×`) |

**Prefetch-batch estimate:** shallow `120` frames ≈ `9.70 s`; deep (`depth_km > 400`) capped at `24` frames ≈ `2.26 s`.

## Visual Inspection Notes

Inspected `s1b-{350,1000,2890}km-slabs-on.png` (stored locally outside the repo in `~/mantle-bloom-captures/issue-1272/`). Initial inspection caught three polish defects that were fixed and re-verified before closing Gate S1b:
1. Replaced Unicode `×` (missing-glyph box in PIL's default bitmap font) with ASCII `x` in the subtitle.
2. Replaced per-row closed outlines inside attached slabs with continuous outer upper/lower edges (plus end caps).
3. Added a dark backdrop behind the `660 km transition zone` and `2,890 km CMB` labels so they remain legible across horizon lines and slabs.
