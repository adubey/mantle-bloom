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
temperature by at most 0.02 K. `tidal_calibration_probe.py` (seeds 11, 23, 47) finds nside 16 and 32
eligibility within 1 point.

## Cost

- Moon controls only, whole climate solve: T=32 and T=256 take 0.92-0.97x the T=1 time (densities 1
  and 4).
- `planet_runtime_probe.py --cohort smoke` (0, 30 and 200 Myr): default forcing is 1.04x (density 1)
  and 1.02x (density 4) the baseline, within tolerance.
- The same probe's two active/default 1.15x checks and its animation-snapshot check fail, and fail
  identically when the baseline is compared with itself (8.4 s against 1.3 s on the young worlds). The
  active arm sets a 4-hour day, which appears to shorten the ocean time step; the cause is not
  confirmed. It is separate from this issue.
- `tidal_active_timing.py` (every other control active, T=32 and T=256, climate densities 1 and 4,
  young worlds): candidate over baseline, on the starting worlds in the smoke cohort's
  `--start-cache` (digests 46431026, ac0ea746, d37c5be9, ee58c27a; the re-timed two are the first two). A first pass over four worlds had 13 of 16 cells within
  1.15x and three at 1.16-1.41x, taken while other jobs loaded the machine. Re-timing the two affected
  worlds twice, alternating backends, gave 0.93-1.04x in all 16 cells.
