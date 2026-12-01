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

## Results (2026-12-01)

Ten pre-registered arms, plus two noise controls at 0.25 Myr that I added afterwards. The
plan put noise arms only at 1 Myr, but the decision rule compares against a control on the
same schedule. All runs used the 16 GB / 10-core host, one run at a time, except as noted.
Full JSON with `SHA256SUMS` is in the private capture directory; the compact per-run summary
is [`reach.json`](reach.json).

| Save | Schedule | Arm | Wall time | March substeps | Closing ice volume | Land ice area | Applied abrasion | Land volume | Sea level |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|
| 6.4 Myr | 1 Myr × 10 | baseline | 372 s | 12,410 | — | — | — | — | −104.26 m |
| | | **2,000 km reach** | **218 s (−42%)** | 12,939 | −2.2% | +2.9% | +5.8% | +0.03% | +0.10 m |
| | | noise control | 360 s | 11,847 | −7.0% | −0.6% | +4.5% | +0.03% | +0.33 m |
| 6.4 Myr | 0.25 Myr × 40 | baseline | 585 s | 17,065 | — | — | — | — | −100.66 m |
| | | **2,000 km reach** | **375 s (−36%)** | 17,922 | −0.3% | +0.4% | +5.7% | −0.12% | +0.54 m |
| | | noise control* | 596 s | 17,033 | +16.3% | +7.5% | +7.0% | +0.25% | −2.13 m |
| 87.4 Myr | 1 Myr × 10 | baseline | 514 s | 14,290 | — | — | — | — | −519.80 m |
| | | **2,000 km reach** | **334 s (−35%)** | 13,746 | +17.4% | +10.3% | +1.3% | −0.02% | −2.38 m |
| | | noise control | 515 s | 14,538 | +16.6% | +14.3% | −1.7% | +0.04% | −2.95 m |
| 87.4 Myr | 0.25 Myr × 40 | baseline | 730 s | 17,687 | — | — | — | — | −521.67 m |
| | | **2,000 km reach** | **522 s (−28%)** | 17,867 | −10.8% | −3.0% | −0.6% | −0.04% | +1.65 m |
| | | noise control* | 705 s | 17,109 | −11.3% | −4.6% | −1.5% | −0.02% | +1.53 m |

Model columns are differences from that row group's baseline at the end of 10 Myr. Peak RSS
was 1.05–1.31 GB in every run. \* Added after the plan; these ran beside a Rust build and a
unit-test run, so their wall times are not clean (wall time isn't compared for noise arms).

**Runtime.** The bound makes the whole replay 28–42% faster, more than the pre-registered
10–30% guess. That guess counted only the cheaper Dijkstra; the bound also shrinks every
domain the plastic solve sweeps. Baseline and reach arms here predate PRs #1105 and #1106,
which this branch now includes, so on today's `main` the step-time gain will be somewhat
smaller: #1105 already cut the domain-build share that the bound also shrinks.

**Model.** By the decision rule nothing is material. Each difference past its size threshold
(ice volume and land ice area on the 87.4 Myr save, applied abrasion on the 6.4 Myr save, sea
level on the 87.4 Myr save) is within about 1.3× the noise control on the same save and
schedule. One ratio exceeds 3×: land ice area on the 6.4 Myr save at 1 Myr steps, +2.9%
against the noise control's −0.6%. That is under the 5% size threshold. These 10 Myr replays are
chaotic: scaling the opening ice by 1 + 1e-12 moves the closing ice volume by up to 16% and
sea level by up to 3 m. The bound's own effect is a margin-scale perturbation of the same
kind, and it is hidden in that spread by the end of the horizon.

One difference is visible before that: the bound perturbs sooner than tiny changes do. On
the 87.4 Myr save at 1 Myr steps, after the first step the bound has moved ice volume −18%
where the noise control has moved −0.7%. By step 2 they are at +1% and +9%, and over the 10
steps the baseline's own ice volume swings by up to 35% between steps. So the bound changes
which trajectory the march takes, but not the spread of trajectories it lies in.

**Run notes.** The baseline arms import `dca4034a`. The 87.4 Myr 0.25 Myr reach arm records
HEAD `24a63d4d`, because `origin/main` (with #1105 and #1106) was merged into this branch
while that arm was waiting in the queue. Its Rust extension was still the pre-merge build,
and the merge changed only those two bit-identical levers and a docstring, so it ran the same
code as the other reach arms. No run was discarded.
