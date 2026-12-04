# Contact brake and slab pull

This sweep tests whether contact resistance directly slows newly generated plates and whether that effect is amplified by the default slab gate. The gate uses the stored motion from the previous step. A boundary must be closing faster than 1 cm/yr and be on the down-going side before it can supply pull. The model assigns pull only where the column has negative buoyancy. This follows design principle 8 by testing the contact resistance and slab force independently.

## Protocol recorded before the runs

- Use the #1135 margin trial on `f499c56d`, with six seeded microplates, 50% continental crust, 29% land, density 1 and seeds 7, 11 and 2024. Generate with the default forces, retain the same geometry, rock ages and mantle centers per seed, then set `contact_drag_multiplier` to 1.0, 0.5 or 0.25 for the motion experiment. Keep `craton_drag_multiplier` and `mantle_flow_multiplier` at 1.0, keep the default slab gate and isotropic slab drag, and switch off climate and biomes during steps.
- Sample the initial snapshot, step in 0.5 Myr increments through 5 Myr, then step in 2.5 Myr increments through 20 Myr. Sample after each step. Measure the length-weighted median relative boundary speed, the planet-wide surface RMS and per-plate RMS percentiles in a no-net-rotation frame, and the currently active positive-pull length and its distribution by plate. Count plates whose positive pull covers less than 5% of their own boundary band. Use Earth’s 2.99 cm/yr relative median and 35/52 low-pull plates for context.
- Run a second, read-only solve on each snapshot with `slab_pull_fraction = 0`. Leave the stored rates and isotropic slab drag in place. The difference in relative speed between the paired solves measures the instantaneous contribution of slab pull at that state. At age zero the plates start at rest and neither solve should have active pull. Differences between brake settings at age zero therefore measure the direct effect of the brake.
- Prediction for the brake. Compared with 1.0, reducing it to 0.25 should increase relative boundary speed by at least 0.25 cm/yr at age zero in at least two of the three seeds. If it only raises speeds after the first few steps, test whether contact geometry or slab activation appeared before the change.
- Prediction for the feedback. With the brake at 0.25, expect pull on at least 5% of total band length by 5 Myr and a same-snapshot increase of at least 0.25 cm/yr in median relative speed on at least two seeds by that age. Across steps, the raw speed can still fall if the same slabs increase drag or if forces oppose one another. Keep null and mixed results.
- Validate matched initial layouts and mantle centers by fingerprint, check both solves for convergence and relative torque closure, and verify that turning off the pull gives the same speed when the positive-pull length is zero.

## Results

The direct brake effect and the feedback both met their predictions. At age zero, moving from brake 1.0 to 0.25 increased the boundary median by 0.60, 0.48 and 0.66 cm/yr on seeds 7, 11 and 2024. All nine worlds had zero positive pull then and active pull by the first 0.5 Myr checkpoint. The sampling interval limits the onset timing to that interval.

Each table entry is the median across the three seeds. The speed columns first calculate the length-weighted median boundary speed for each seed. The slab contribution is the median of the per-seed paired differences at the same snapshot.

| Brake multiplier | Initial relative speed (cm/yr) | Relative speed at 5 Myr (cm/yr) | Slab contribution at 5 Myr (cm/yr) | Relative speed at 20 Myr (cm/yr) | Slab contribution at 20 Myr (cm/yr) | Band with positive pull at 20 Myr |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1.0 | 0.57 | 0.59 | +0.07 | 0.55 | +0.03 | 9.1% |
| 0.5 | 0.91 | 1.00 | +0.27 | 0.84 | +0.22 | 13.1% |
| 0.25 | 1.23 | 1.24 | +0.40 | 1.55 | +0.68 | 16.3% |

At 5 Myr with the brake at 0.25, positive pull covered 15.4%, 16.3% and 18.8% of the three boundary bands. On those same snapshots, the paired solves put the speed added by slab pull at +0.14, +0.71 and +0.40 cm/yr, respectively. By 20 Myr it ranged from +0.17 to +0.81 cm/yr. The response is consistently positive at these checkpoints, and seed 7 shows how much weaker the feedback can be on one layout.

Even the 0.25 arm reached only 1.21–1.69 cm/yr at 20 Myr, compared with Earth’s 2.99 cm/yr. Its global no-net-rotation RMS was 1.93–2.33 cm/yr against 4.39 cm/yr in NNR-MORVEL56. At this setting, the fraction of plates with positive pull on under 5% of their band fell to 13/28, 7/21 and 8/21 across the three seeds. Earth has 35/52 below 5% of mapped perimeter subducting. Weaker resistance speeds the plates up and activates pull on a larger share of them. The distribution of pull therefore limits the value of weakening the brake further. [PB2002 boundary comparison](../issue995/earth-boundary-shares.json)

Initial fingerprints matched for all three arms of each seed. All 306 paired-state solves converged. The maximum relative torque residual was 2.12 × 10⁻¹⁴, and the paired predictions agreed at all snapshots with zero positive pull. The comparison covers 20 Myr with climate and biomes disabled. [All sampled states](contact-brake-sweep.json)

## Reproduction

From the issue worktree, check the compute budget before each run. Run the three arms sequentially.

```sh
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 1.0 --out /tmp/brake-1.json
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.5 --out /tmp/brake-05.json
backend/.venv/bin/python bin/debug/probe_contact_brake.py --brake 0.25 --out /tmp/brake-025.json
```
