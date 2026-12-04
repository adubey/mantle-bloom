# Fast initial mantle flow

## Protocol recorded before the runs

The [constant-flow sweep](mantle-flow-sweep.md) found that faster mantle flow accelerated new worlds and spread their active slab pull across more plates. This sweep asks whether an early episode of stronger mantle flow can establish trenches that keep driving plates once the prescribed flow changes.

- Use the same 50% continental-crust margin trial at density 1, with seeds 7, 11 and 2024 on `f499c56d`. Generate at the default settings, then set contact brake 0.25 and choose an early mantle-flow multiplier of 1, 2, 3 or 4. Keep the default gate and isotropic slab drag and step without climate and biomes. Sample every 0.5 Myr until 5 Myr.
- At exactly 5 Myr, save the world with `save_exact_bytes` and load that same in-memory snapshot for all three late branches. Set late mantle flow to 1, 1.5 or 2, sample both sides of the switch, and step each branch for six 2.5 Myr steps to 20 Myr. Run the full grid of 12 combinations, including unchanged and increasing schedules. Hold the brake and the unscaled mantle centers fixed through both phases.
- Record median relative boundary speed, global no-net-rotation RMS, plate speed percentiles, low-normal-rate boundary length, positive pull length and its distribution by plate. Repeat the solve at each state with the pull term removed and isotropic slab resistance retained. This measures its immediate speed contribution on that same snapshot. In the two samples at the switch the active slab band should match, because neither solve changes the stored plate motion.
- Compare early flows with the **same** late multiplier. Evidence of persistent speed-up would be a 20 Myr relative-speed increase of at least 0.25 cm/yr on at least two seeds for a 3× or 4× warm-up versus 1×. Expect an early-speed advantage to diminish when the imposed flow drops. Check whether any advantage at 20 Myr comes with greater positive pull or a larger paired slab contribution, and whether it leaves fewer plates below 5% pulled. Earth’s 2.99 cm/yr relative boundary median, 4.39 cm/yr global RMS and 35/52 plates under 5% pulled are comparators.
- Verify that the starting fingerprints match, the exact snapshot is shared across the three branches for each seed and early setting, and the 1→1 and 2→2 controls match the earlier constant-flow run. Check convergence, torque closure and agreement of paired solves at checkpoints with zero active pull.

## Results

The strong warm-up initiated more pull while it was running. At 5 Myr, the median positive-pull share of the boundary band rose from 16.3% at 1× to 20.6%, 25.0%, and 28.6% at 2×, 3×, and 4×. In the 4→1 schedule, median relative boundary speed immediately fell from 3.19 to 1.16 cm/yr at the switch. The paired samples used the same stored plate motion and active slab band. By 20 Myr the 4→1 band with active pull had fallen to 16.5%, close to 16.3% in the 1→1 schedule.

Each table entry is the median over the three seeds at 20 Myr. The slab contribution is the median of the same-snapshot speed difference with and without pull. The low-pull plate fraction counts plates with positive pull on less than 5% of their own boundary band.

| Initial flow | Flow after 5 Myr | Relative boundary speed (cm/yr) | Global RMS speed (cm/yr) | Slab contribution (cm/yr) | Plates under 5% pulled |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1× | 1× | 1.55 | 1.96 | +0.68 | 38% |
| 1× | 1.5× | 1.71 | 2.93 | +0.44 | 36% |
| 1× | 2× | 1.72 | 3.11 | +0.28 | 17% |
| 2× | 1× | 1.21 | 2.01 | +0.42 | 36% |
| 2× | 1.5× | 1.44 | 2.82 | +0.16 | 31% |
| 2× | 2× | 1.94 | 3.32 | +0.62 | 22% |
| 3× | 1× | 1.51 | 2.07 | +0.69 | 27% |
| 3× | 1.5× | 1.51 | 2.61 | +0.46 | 32% |
| 3× | 2× | 1.69 | 3.36 | +0.23 | 18% |
| 4× | 1× | 1.46 | 2.01 | +0.60 | 32% |
| 4× | 1.5× | 1.45 | 2.58 | +0.26 | 28% |
| 4× | 2× | 1.75 | 3.37 | +0.42 | 24% |

None of the 3× or 4× warm-ups met the preregistered persistence test. The largest gain on any seed versus the 1× start with the same late flow was +0.29 cm/yr for 3→1 on seed 2024. The other two seeds in that comparison lost 0.14 and 0.19 cm/yr. Starting at 1× gave the highest ending median among schedules that finished at either 1× or 1.5×.

Steady 2× had the highest relative boundary median at exactly 20 Myr. Averaging each seed’s three checkpoints at 15, 17.5 and 20 Myr before taking the across-seed median gave 2.01 cm/yr for 1→2 and 1.71 cm/yr for 2→2. Both rankings favor schedules that retain a stronger flow late, and both remain below Earth’s 2.99 cm/yr boundary median. Even the most slab-poor schedule had fewer than 40% of plates below 5% pulled, against Earth’s 67%. [Earth comparison](../issue995/earth-boundary-shares.json)

All 36 branches reached 20 Myr. The 1→1 and 2→2 controls matched the earlier constant-flow results within the recorded JSON precision. All 768 diagnostic solves converged across 384 sampled states, with a maximum relative torque residual of 1.69 × 10⁻¹⁴. [All sampled states](mantle-warmup-sweep.json)

## Reproduction

Run each early-flow arm from the issue worktree after checking the compute budget. Each command branches to all three late settings.

```sh
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 1 --out /tmp/warmup-1.json
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 2 --out /tmp/warmup-2.json
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 3 --out /tmp/warmup-3.json
backend/.venv/bin/python bin/debug/probe_mantle_warmup.py --warmup-flow 4 --out /tmp/warmup-4.json
```
