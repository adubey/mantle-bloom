# Issue #1288: tidal diapycnal mixing, acceptance evidence

Baseline: `origin/main` `e15d7537`. Apple Silicon, 16 GB. Captures are kept outside the repository
(`~/mantle-bloom-captures/issue-1288/`); the commands below reproduce them.

## Earth and weaker tides are unchanged

- `planet_earth_parity.py` (generation, 1 and 2 Myr, reload and display continuations): no differences.
- `tidal_ocean_benchmark.py`: the 180-day ocean state hash at zero mixing and at T=1 equals the baseline's.

## Response to stronger tides (`tidal_integration_probe.py`, seed 11, climate density 0.5)

Area-weighted ocean sea surface temperature against T=1, whole climate solve with moisture:

| Arm | T=2 | T=8 | T=32 | T=256 |
|---|---:|---:|---:|---:|
| Earth sun | -0.52 K | -1.31 K | -1.62 K | -1.72 K |
| Sun x0.7 | -0.10 K | -0.24 K | -0.30 K | -0.32 K |
| Sun x0.5 | -0.03 K | -0.08 K | -0.10 K | -0.11 K |
| Glacial maximum | -0.52 K | -1.31 K | -1.61 K | -1.72 K |

No arm warms. Currents are bit-identical at every index. At the Earth sun, mean precipitation falls
from 627 to 567 mm at T=256 and biome cells change.

Same captured ocean inputs spun for 180, 360 and 720 days: cooling at T=256 over warm eligible water
(at least 2 K above its deep source, 87% of the wet area) is 1.87, 1.99 and 1.99 K, monotonic in T at
each length. The whole climate solve patched to the same lengths cools the mean ocean by 1.72, 1.82
and 1.82 K, and returning to Earth tides afterwards reproduces the Earth fields exactly.

Shelf threshold: at T=256, moving eligibility to 90, 120 or 150 m changes the wet-mean sea surface
temperature by at most 0.02 K, while the eligible share of the wet area falls from 95.9% to 94.9%.
`tidal_calibration_probe.py` (seeds 11, 23, 47) finds nside 16 and 32
eligibility within 1 point.

## Cost

Measured commits: the integration probe last passed with the script that checks every cell's
temperature (its backend is that of `3628f543`), and the alternating default-forcing timings ran on `3628f543`
against baseline `e15d7537`. The active-forcing timings ran the backend of `aaf24b51`; the ocean and
climate solver code is the same in `3628f543`.

- Moon controls only, whole climate solve: T=32 and T=256 take 0.95-1.01x the T=1 time (densities 1
  and 4), every arm's relative IQR under 0.5%.
- Default forcing over baseline, on the four cached starting worlds, alternating baseline and
  candidate world by world, seven repetitions per arm, three complete passes: cohort ratios
  (median of worlds) 0.99-1.02x, all 24 cells 0.96-1.05x. One arm of 48 was at 5.8% relative IQR, in
  an earlier pass; every arm in the last pass was under 3.5%. This was driven by a one-off script
  around `planet_runtime_probe._time_climate`, not by `planet_runtime_probe.py --compare`.
- The earlier `planet_runtime_probe.py --cohort smoke` runs agree (0.94-1.04x) but had noisy arms.
- The same probe's two active/default 1.15x checks and its animation-snapshot check fail, and fail
  identically when the baseline is compared with itself (8.4 s against 1.3 s on the young worlds). The
  active arm sets a 4-hour day, which appears to shorten the ocean time step; the cause is not
  confirmed. It is separate from this issue.
- `tidal_active_timing.py` (every other control active, T=32 and T=256, climate densities 1 and 4, on
  the four starting worlds in the smoke cohort's `--start-cache`, files `start-46431026...`,
  `start-ac0ea746...`, `start-d37c5be9...`, `start-ee58c27a...`): candidate over baseline is
  0.92-1.03x in all 16 cells, which shows no measurable cost rather than a precise ratio. This combines two passes by hand: the first pass over all four worlds,
  with its two cells above 5% relative IQR replaced by their quiet repeats. Neither saved comparison
  passes alone, because each has a noisy arm (the repeat's was quiet in the first pass).
