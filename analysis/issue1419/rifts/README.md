# Rift pass cost (#1419)

Base: origin/main 797411b8. Save: `Kappa Ceti e - 1436114b - 3900000y.bloom` (125,839 nodes, 20 plates,
3.9 Myr, `rift_lines`). 16 GB Mac mini with another agent's run going, so timings carry noise.

## Where the time goes

`damage_pass` took 0.69–0.71 s on a frozen state and 0.69–0.81 s during 100 real steps (#1419 reports 0.61 s).
cProfile shares of one pass (755 ms under the profiler):

| Part | ms | Share |
|---|---|---|
| Plate loads (`force_inputs`): boundary inputs 179, force field 91, boundary classes 78, jam and other 65 | 413 | 55% |
| Stress on straight cuts (`cut_tensor`) | 101 | 13% |
| Finding the line (`section_profile`, `_choose_line`) | 90 | 12% |
| Softening disk matrix (`disk_average_matrix`) | 46 | 6% |
| Strain integration | 44 | 6% |
| Rest | 61 | 8% |

Calling `damage_pass` without `slabs.begin_slab_step_caches` rebuilds the slab-flow snapshot once per plate
and reads about 1.4 s. That is a probe artifact; a world step builds it once.

## Skipping quiet plates

The unit has to be a plate: the pull across a cut is a plate-wide balance, so single cells can't be skipped.
100 steps of 100 kyr, climate off. A line strains only when load over strength (λ) exceeds `lam_grow` = 0.3.

- λ: median 0, 90th percentile 0.09, 99th 0.247. Change per step: 99th percentile 0.115, largest 2.2.
- 6 of 1,960 plate-passes strained, all on one 134-cell plate.

Replayed offline on those records: a plate with no damage, no plume heat and λ below the limit is skipped for
the next k−1 passes.

| k (passes of 100 kyr) | λ limit | Plate-passes skipped | Cells skipped | Missed strain |
|---|---|---|---|---|
| 2 | 0.15 | 42% | 46% | 0 |
| 5 | 0.15 | 68% | 74% | 0 |
| 10 | 0.15 | 76% | 83% | 0 |

Limits: one quiet world, 10 Myr, **no plume heat in the window**, no live skipping. λ has jumped by up to 2.2
in one step, so zero misses here is not a guarantee. The cadence should be set in years, not steps.

## Screening for opposing pulls

`pull_screen.py`, same save, 100 steps of 100 kyr. Each plate's forces have net force and torque removed, then:

- **Cut score:** largest pull across any straight cut leaving at least 15% on each side, over plate width times
  median strength. 2.0 ms per plate. To catch every pass with λ ≥ 0.15 it flags 24% of plate-passes (37% of cells).
- **Force-moment score:** largest eigenvalue of Σ position ⊗ force. 0.2 ms, but no threshold separates the hot
  plates: it flags every pass.

The threshold is fitted on the run it is scored on, so these are optimistic. The score needs the plate forces
(55% of the pass). The motion solver gathers boundary inputs for every plate earlier in the step
(`torque._solve_plates_quasistatic_impl`); reusing them is untested.

## Scoring from the motion solver's boundary inputs

`solver_screen.py`, 100 steps of 100 kyr on the 3.9 Myr save and on `made-up-seed1789257378-settled.bloom` (31k
cells, `split_method` set to `rift_lines`, plume heat present). The score reuses the solver's boundary inputs and
classes, rebuilds the force field from them, and is compared with λ from the rift pass later in the same step.

- **Staleness is small.** Solver score over fresh score, median 1.00; 10th–90th percentile 0.75–1.18 and 0.93–1.05
  with the newly solved plate velocities, 0.65–1.35 and 0.91–1.09 with the starting ones.
- **Thresholds don't carry across worlds.** The λ ≥ 0.15 limit fitted on the first save misses 0 of 118 there and
  16 of 280 on the second (fresh score: also 16). The misses are score error, not staleness.
- **Fitted on both, always computing damaged or plumed plates** (18% of passes, 7% of cells):

| Catch every λ ≥ | Score limit | Passes computed | Cells computed |
|---|---|---|---|
| 0.15 | 0.068 | 47% | 43% |
| 0.2 | 0.171 | 27% | 25% |
| 0.3 | 0.275 | 20% | 9% |

- **Cost:** 9.3 ms per plate on the first save, 2.5 ms on the second, about 0.19 s per step on the first. Estimated
  pass with the λ ≥ 0.2 limit: 0.19 s screen plus a quarter of 0.71 s, about 0.36 s (not measured with skipping live).

Limits: two worlds, 10 Myr each, limits fitted on the data they are scored on.

## Assessment

- **Skip quiet plates:** largest saving. At 74% of cells it would be about 0.5 s of a 6.8 s step, if cost
  follows cell count (not measured). It can delay the onset of a rift, and #1419 asks for failure criteria
  every step, so it needs the owner's approval. Before adopting: a mature world and one with plumes, with
  an exact comparison of rift state against the control.
- **Rust port of the line search:** not worth it alone (12%, and its Dijkstra is already compiled in SciPy).
- **Exact savings, no behaviour change:** build the softening matrix only when a plate has damage (up to 6%);
  port `_line_resultants` under `cut_tensor` to Rust (up to 13%). Neither is measured.
- **Not tried:** computing plates in parallel threads (the pass reads everything before writing).

## Reproduce

    backend/.venv/bin/python analysis/issue1419/rifts/prof_rift.py SAVE
    backend/.venv/bin/python analysis/issue1419/rifts/lam.py SAVE lam.json 100 100000
    backend/.venv/bin/python analysis/issue1419/rifts/an.py lam.json
    backend/.venv/bin/python analysis/issue1419/rifts/pull_screen.py SAVE screen.json 100 100000
    backend/.venv/bin/python analysis/issue1419/rifts/solver_screen.py SAVE solver.json 100 100000
    backend/.venv/bin/python analysis/issue1419/rifts/solver_screen_report.py A.json B.json
