# Rift pass cost (#1419)

Base: origin/main 797411b8. 16 GB Mac mini (M-series, 10 cores). Climate and biomes off, `split_method =
"rift_lines"`.

## Where the time went before the change

Kappa Ceti save (125,839 cells, 20 plates, 3.9 Myr), one pass of 755 ms under cProfile (these passes ran one after
another on the same world, so the state advanced slightly between them; the script now copies it for each)
(`bin/debug/profile_rift_pass.py`):

| Part | ms | Share |
|---|---|---|
| Plate loads (`force_inputs`): boundary inputs 179, force field 91, boundary classes 78, jam and other 65 | 413 | 55% |
| Stress on straight cuts (`cut_tensor`) | 101 | 13% |
| Finding the line (`section_profile`, `_choose_line`) | 90 | 12% |
| Softening disk matrix | 46 | 6% |
| Strain integration | 44 | 6% |
| Rest | 61 | 8% |

A probe must call `slabs.begin_slab_step_caches` first, as a world step does. Without it the slab-flow snapshot
is rebuilt for every plate and the pass reads about twice as long.

## Change: sweep the straight cuts in Rust

`cut_tensor` and `section_profile` each sorted the same positions in the same six directions. `rust/src/rift.rs`
sorts each direction once, in parallel, and returns the running sums both need. The line search is not ported.

`bin/debug/compare_rift_runs.py`, 100 steps of 100 kyr, baseline then branch for each save:

| Save | Cells / plates | Digests differing | Median pass, main → branch |
|---|---|---|---|
| Kappa Ceti 3.9 Myr | 126k / 20 | 0 of 100 | 0.668 → 0.583 s (−13%) |
| `made-up-seed1789257378-settled` | 31k / 16 | 0 of 100 | 0.193 → 0.169 s (−12%) |
| `earth-etopo2022-settled` | 125k / 70 | 0 of 100 | 1.400 → 1.312 s (−6%) |

The digest covers each plate's rift damage, column thicknesses, elevation and rotation. Over the three saves the
pass total fell by 6–13%, about 1–3% of the plates-only step. One run per arm, and another agent's tests were
running for part of the time, so treat the timings as rough. The step times in that fraction also include the
script's own digest of each step, which the script no longer counts. The full step with climate was not measured.

## Trial, not adopted: screen out quiet plates

A plate was skipped when it had no damage and no plume heat and the largest pull across any straight cut, over
plate width times median strength, was under 0.17. The pull came from the motion solver's boundary inputs. A
skipped plate was computed again after 1 Myr. The limit was fitted on the first two saves below
(`bin/debug/score_rift_screen.py`). The code that applies the screen is not in this change; it is on the branch
`claude/issue-1419-rift-screen`, which the table below needs to be reproduced.

| Save | Plate-passes skipped | Rift state against no screen | Net saving per step |
|---|---|---|---|
| Kappa Ceti (fitted) | 1,358 of 1,960 | identical | 0.25 s |
| made-up (fitted) | 987 of 1,600 | identical | 0.06 s |
| Earth (not fitted) | 4,879 of 6,780 | differs from step 10; 1,110 strained cells against 721 | 0.12 s |

On the Earth save, computing every plate and only recording the screen's verdict left all 100 digests equal to
the unscreened run, so the screen has no side effects. Three would-be-skipped passes strained, on plates of 43,
80 and 287 cells. The worst scored 0.0006 while its load ratio was 0.52, so no useful limit catches it. Always
computing small plates might, but that rule would be chosen after seeing the only unfitted save.

The screen also costs 2.5–9 ms per plate, which on 70 plates is 0.55 s of the 0.66 s it saves in the pass.

## Not tried

Computing plates in parallel (the pass reads everything before writing); reusing the solver's force field rather
than rebuilding it.
