# Issue #1100 lever 1: bound the glacier march's distance search at 2,000 km

Principle #2 (keep the planet moving at a useful pace). This change moves results, by owner
decision (option 1 on #1100, 2026-12-01).

**Change.**
- `_march_glacier` now passes the march's `MarchCost` to `step_ice`. It never had before, so
  `dijkstra_limit_m` was inert in every march.
- The production `trend-1k` preset gets `dijkstra_limit_m = 2,000 km`. A body member the
  bound would cut off, or one past half of it, still falls back to the unlimited search.
- The bound also limits each body's domain, which the plastic solve sweeps. The one-step
  probe (lever 1 in this directory's `README.md`, PR #1105) measured mature `step_ice` at
  18.7 → 9.4 ms per call, with a 0.25% mean ice-depth change.

## Pre-registered replay (committed before any run)

- **Saves.** The G3 deciding saves, as in `analysis/issue973`:
  - `mantle-bloom-seed649658380-6400000y.bloom`, SHA-256
    `06167cb4e45fac7141e98df2cf091999ffc40b36be4c0da3bd94703b6b31131f` (6.4 Myr);
  - `mantle-bloom-seed997271774-87400000y.bloom`, SHA-256
    `07971ee25cdbc364cd887ea8f4fffc69ceed49b1933d09ea38e3864ea95328b8` (87.4 Myr).
- **Script.** `bin/debug/gate_g3_glacial_erosion.py <local-save> --arm cook2020 --steps S
  --myr M --out <scratch-output>`, with abrasion multiplier 1 and the save's own ice-age
  setting. The baseline arm imports the `origin/main` backend at `dca4034a`, whose model code
  is identical to this branch's base `2e58de6b` (only README commits between them), via
  `MANTLE_BLOOM_BACKEND`.
- **Arms, per save** (one at a time, each after a `compute_budget.py` check):
  - 1 Myr × 10 steps: baseline, this branch, and a noise control (baseline with opening ice
    scaled by 1 + 1e-12, `--opening-ice-jitter 1e-12`);
  - 0.25 Myr × 40 steps: baseline and this branch.

  The saves are deterministic, so the noise control stands in for replicate runs: it shows
  how far an arbitrarily small change drifts over 10 Myr.
- **Primary metric.** Replay wall time (`elapsed_s`) and mean march substeps per step.
  Expected direction: faster on both saves, by about 10–30% of total step time (the march
  is roughly half a mature step, and its ice solves should take about half as long). No
  pass threshold; runtime is the reason for the change.
- **Model metrics** at the end of each replay: closing ice volume, closing land ice area,
  sea level, closing land volume above sea, and cumulative applied glacial abrasion.
  Expected: differences from baseline of the order of the noise control's.
- **Decision rule.** Call a model metric's change **material**, and raise it with the owner
  before merge, when the branch's difference from baseline is both:
  - larger than 5% (ice volume, land ice area, applied abrasion), 0.5% (land volume) or 1 m
    (sea level); and
  - more than 3× the noise control's difference on the same save and schedule.

  Otherwise report it as consistent with the bound's expected margin-scale effect.
- Peak RSS is reported per run. Full JSON stays in the private capture directory; a compact
  summary is checked in here.
