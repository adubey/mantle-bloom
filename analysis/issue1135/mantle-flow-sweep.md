# Mantle-flow amplitude at contact brake 0.25

## Protocol recorded before the runs

The [brake sweep](contact-brake-sweep.md) raised the median relative boundary speed to 1.55 cm/yr at brake 0.25 and 20 Myr. Slab pull covered more plates as the brake weakened, so this comparison tests a separate driver with the brake held fixed. Design principle 8 calls for varying the prescribed mantle flow and measuring how both plate speed and slab pull respond.

- Use seeds 7, 11 and 2024 from the same margin trial and simulation revision (`f499c56d`). The generator runs at its ordinary settings. Set `contact_drag_multiplier = 0.25` and `mantle_flow_multiplier` to 1.0, 1.5 or 2.0 after generation. Reuse the 1.0 arm from the brake sweep. The multiplier scales the same flow vectors at all positions. The 1.5 and 2.0 settings correspond to raising the existing 4 cm/yr mantle reference amplitude to 6 and 8 cm/yr. That amplitude is distinct from the plate speeds. All arms step without climate and biomes.
- Keep the same 0.5 Myr sampling through 5 Myr and 2.5 Myr sampling through 20 Myr. Record length-weighted median boundary speed, the global no-net-rotation RMS, plate RMS speed percentiles, boundary length with under 1 cm/yr of normal motion, positive slab pull by plate, and the paired solve with slab pull disabled at the same state. Default isotropic drag keeps slab resistance the same in the paired solve.
- Predict that doubling the flow amplitude raises the initial median relative speed by at least 50% in all three seeds before any slab pulls. By 5 Myr, expect more positive-pull length than at 1.0 and a larger paired contribution to median relative speed in at least two seeds. A mixed response would show that faster flow alone is a weak predictor of where pull becomes active.
- At 20 Myr, compare Earth’s 2.99 cm/yr boundary median, 4.39 cm/yr global RMS, 45.3% of boundary length under 1 cm/yr of normal motion, and 35 of 52 plates with subduction along under 5% of their perimeter. These comparisons are diagnostic benchmarks. Check that initial fingerprints match, both solves converge with small torque residuals, and paired predictions agree where no slab pull acts.

## Results

The first relative boundary speed scaled with the flow amplitude on all three seeds. Plates started at rest and had no active slab pull when that motion was solved. Doubling flow raised the across-seed median initial relative speed from 1.23 to 2.46 cm/yr. Each arm showed positive pull by the first 0.5 Myr checkpoint. The temporal sampling can locate activation only within that first interval.

The table shows medians across the three seeds at 20 Myr. Each speed is measured on the unscaled motions from the torque solve. Earth’s low-pull count is from mapped subduction along its plate perimeters. The trial counts positive pull in its own boundary band.

| Mantle flow | Relative boundary speed (cm/yr) | Global surface RMS (cm/yr) | Boundary under 1 cm/yr normal motion | Plates under 5% pulled |
| ---: | ---: | ---: | ---: | ---: |
| 1× | 1.55 | 1.96 | 56.0% | 38.1% |
| 1.5× | 1.49 | 2.78 | 50.5% | 36.7% |
| 2× | 1.94 | 3.32 | 46.0% | 21.7% |
| Earth | 2.99 | 4.39 | 45.3% | 67.3% |

At 1.5×, the global RMS increased on all three seeds. Relative boundary speed increased on two seeds and fell from 1.55 to 1.39 cm/yr on seed 2024. At 2×, both measures increased on all three seeds, and the median relative speed was still about two-thirds of Earth’s. The low-normal-motion share was close to Earth in seeds 7 and 2024 at 46.5% and 46.0%. Seed 11 reached 32.9%. The 2× arm left only 6/32, 5/23 and 8/30 plates under 5% pulled. [PB2002 comparison](../issue995/earth-boundary-shares.json) · [NNR-MORVEL56](https://doi.org/10.1029/2011GC003751)

The feedback prediction was only partly met. At 5 Myr, the 2× arm had more positive-pull band length on every seed. In the paired solves at that age, however, slab pull added more relative speed than at 1× on only one seed. At 20 Myr, the median speed attributable to slab pull was +0.68, +0.22 and +0.62 cm/yr at 1×, 1.5× and 2×. Stronger prescribed flow spread the pull across more plates without a consistent increase in the immediate boost from pull at fixed geometry and resistance.

Initial fingerprints matched for each seed. All 306 paired-state solves converged across 153 checkpoints. The maximum relative torque residual was 1.69 × 10⁻¹⁴, and the paired predictions agreed at zero active pull. [All sampled states](mantle-flow-sweep.json)

## Reproduction

From the issue worktree, check the compute budget before each run and run the arms sequentially. The brake sweep already recorded the first arm.

```sh
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.25 --mantle-flow 1.0 --out /tmp/flow-10.json
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.25 --mantle-flow 1.5 --out /tmp/flow-15.json
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.25 --mantle-flow 2.0 --out /tmp/flow-20.json
```
