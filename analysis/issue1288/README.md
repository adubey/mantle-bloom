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

Same captured ocean inputs spun for 180, 360 and 720 days: cooling over warm eligible water at
T=256 is 1.95, 2.06 and 2.06 K (monotonic in T; it does not fade). Area between 90 and 150 m depth,
the only cells a different shelf threshold could move, is 0.97% of the wet area.
`tidal_calibration_probe.py` (seeds 11, 23, 47) finds nside 16 and 32 eligibility within 1 point.

## Cost

- Moon controls only, whole climate solve: T=32 and T=256 take 0.96-0.99x the T=1 time (densities 1 and 4).
- `planet_runtime_probe.py --cohort smoke --max-worlds 2` (0 and 30 Myr, density 1): candidate over
  baseline 0.98-1.07 on default and active arms.
- Not run: the 30 Myr density-4 and 200 Myr smoke worlds (no corpus saves on this machine).
- RFC 0025's 1.15x active/default budget fails at about 6x **on the baseline too** (8.4 s against
  1.3 s). The active arm sets a 4-hour day, which appears to shorten the ocean time step; the cause is
  not confirmed. It is separate from this issue.
