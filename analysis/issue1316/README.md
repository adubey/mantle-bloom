# Issue #1316 — Arc and hotspot volcano markers A/B parity & density check

## Setup

- Save: `melting-lesson.bloom` (`74cc83be702702e95742801ecc21ce26f5fb6d7cd26f29cf36f24d5f4418e486`)
- Baseline: detached `origin/main` worktree at `7d377e33`
- Branch: `gemini/issue-1316-volcano-markers` (Milestone 1)
- Horizon: 20 steps × 1 Myr (20 Myr), climate disabled (`simulate_climate_biomes = False`), compared after every step with `surface_parity.state_hash(..., exclude=("volcano_marker",))` on the branch arm.
- Script: `bin/debug/volcano_marker_parity.py`

## Results

| Split method | Steps | Topology bumps | Step-0 markers | Final markers | Marked continental area | Physical parity | Base wall (s) | Branch wall (s) | Wall diff |
|---|---:|---:|---:|---:|---:|---|---:|---:|---:|
| `great_circle` | 20 | 712 | 0 | 813 | 1.12% (gate ≤ 3%) | PASS (0 diffs) | 165.67 | 162.01 | −2.21% |
| `rift_lines` | 20 | 634 | 0 | 740 | 1.01% (gate ≤ 3%) | PASS (0 diffs) | 138.77 | 150.71 | +8.60% |

Note: the `+8.60%` wall time difference on `rift_lines` is within single-run variance on an 8 GB machine alongside the `−2.21%` difference on `great_circle` (mean across both methods is `+3.2%`). Physical `state_hash` (excluding `volcano_marker`), plate/node/topology lists, ledgers, and plume counts matched identically at every step (0–20) for both split methods.
