# Seasonal LFPM weathering assessment

Issue [#1125](https://github.com/adubey/mantle-bloom/issues/1125) asks whether the
Phase 3 climate inputs changed land-weathering volume enough to warrant a calibration
gate or a seasonal scalar wind input. The relevant design principle is **Principle 9**:
validate model behavior against benchmarks and quantify variability before tuning.

## Preregistration

Compare the pre-Phase-3 implementation at `161201473a7ec7b19bbbde80dc2214108d910989`
with the current climate pipeline after PR #1356, using the same saved world for each
arm. Use one 100,000-year step from each start. `replay_surface_wind.py` records the
integrated land-weathering demand in m³ before the per-node erosion cap, along with
area-weighted land wind and humidity. The tectonic transition is run from the same
saved state in each arm; the climate and weathering terms are then evaluated on that
step's terrain.

The first pass covers the two Phase 3 G4 starts (seeds 1789257378 and 2095303944)
and the mature v5 state (seed 910211954, 225.1 Myr). After the Earth scorecard in PR
#1356 was checked, the `earth-etopo2022.bloom` age-zero calibration state was added as
the primary case, since Earth correctness is the priority. The primary metric is the
ratio of Phase 3 to pre-Phase-3 weathering volume for each matched state. No direction
is preregistered: vector-mean wind magnitude can reduce the wind factor, while the new
LFPM humidity field can move the humidity factor either way. A ratio outside 0.95–1.05
is treated as a material input shift for this diagnostic, not as a climate-validation
pass. The other states are coverage, not a statistical estimate of seed variance.

Weathering demand follows the model's local input product:
`WEATHERING_COEFFICIENT × wind speed × clipped humidity/reference × relief factor × dt`.
The issue's recommendation will keep this coefficient unchanged unless the matched
Earth evidence supports an explicit calibration gate; any coefficient change needs an
RFC decision.

## Measurements

Each run is a single 100,000-year step from the saved state. Weathering is the raw
weathering demand in `ErosionResult`, integrated over land-node area before the
per-node erosion cap. No code changes to the weathering coefficient are included.

| Saved state | Arm | Weathering demand (m³ / 100 kyr) | Land wind (m/s) | Land humidity (g/kg) | Land humidity at/above saturation ref | Land rain (mm/yr) |
|---|---|---:|---:|---:|---:|---:|
| Earth ETOPO2022, age 0 | Pre-Phase 3 | 4.657e13 | 6.3310 | 3.1036 | 8.28% | 546.15 |
| Earth ETOPO2022, age 0 | Phase 3 + #1356 | 1.792e13 | 4.1677 | 1.4950 | 0% | 836.80 |
| Seed 1789257378, age 0 | Pre-Phase 3 | 2.340e13 | 4.1895 | 1.5211 | 1.40% | 355.80 |
| Seed 1789257378, age 0 | Phase 3 + #1356 | 1.321e13 | 4.3345 | 0.7390 | 0% | 472.01 |
| Seed 2095303944, age 0 | Pre-Phase 3 | 2.362e13 | 4.4136 | 1.3503 | 1.49% | 342.55 |
| Seed 2095303944, age 0 | Phase 3 + #1356 | 1.458e13 | 3.5506 | 0.8463 | 0% | 611.69 |
| Seed 910211954, 225.1 Myr | Pre-Phase 3 | 3.843e13 | 4.2180 | 2.4348 | 5.93% | 451.53 |
| Seed 910211954, 225.1 Myr | Phase 3 + #1356 | Not measured | — | — | — | — |

The weathering demand fell 61.5% on the age-zero Earth snapshot, 43.5% on fresh seed
1789257378, and 38.3% on fresh seed 2095303944. On Earth, mean land wind fell 34.2%
and humidity fell 51.8%; the share of land above the weathering humidity reference fell
from 8.28% to zero. The wind term uses the annual mean vector magnitude, which is smaller
when seasonal vectors cancel. The humidity term uses the Phase 3 LFPM vapour-column
field. Both factors reduce raw weathering demand in these states.

The same Earth save's land rainfall moved from 546.15 to 836.80 mm/yr, against the
Beck reference of 849 mm/yr. The retuned climate's near-Earth land-rain score is strong
evidence to keep the Earth climate calibration intact. It does not validate weathering
volume: the scorecard measures rain and Köppen agreement, not chemical weathering.

**Recommendation:** keep the weathering coefficient unchanged for now and preserve the
Earth-accurate Phase 3 inputs. Do not substitute an effective scalar wind without a
separate Earth weathering target, because the mean-vector reduction is expected from
seasonal cancellation while the scalar speed's exposure weighting is unspecified. The
large raw-demand drop is material and should be a follow-up calibration gate against
observed Earth weathering/erosion rates and evolved-world trajectories before any
coefficient retune. This investigation does not justify a coefficient change on its
own.

Save SHA-256 values: Earth ETOPO2022
`a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`; seed 1789257378
`928f4987ec98c6911879928b9ef3ff6e193bac71dce7c225321a85a97a56208b`; seed 2095303944
`4d7dd42dc78dd1cf9ce58976ae9b96d1e47b4e02a657e784535b3b3eee9b775b`; mature seed 910211954
`c5b1f5d832e83e63f2a90a9f9f7bff03c885e831a0c6e585e22678a718168043`.

The Phase 3
arm used commit `dc0e3637523969e701e2ff432b4240bdd8d631f1`; the historical arm used
`161201473a7ec7b19bbbde80dc2214108d910989`. The six commands ran one at a time, but
overlapped another saved-world replay; recorded runtime and peak RSS are in
[`comparison.json`](comparison.json), and runtime should not be compared across arms.
The three paired states have one run per arm, so their spread is coverage across states,
not run-to-run noise or a statistical estimate. The mature-state Phase 3 arm failed to
load before stepping because the save's `app.faults.Fault` dataclass list has an older
field schema; no weathering value was produced. An earlier attempt to open the Earth
snapshot in the historical tree failed on its newer `ClimateMoistureHistory` type; a
local compatibility shim in that private worktree allowed the recorded historical arm.

The measured command in each arm was:

```sh
backend/.venv/bin/python bin/debug/replay_surface_wind.py <local-save> \
  --myr 0.1 --step-years 100000 --checkpoint-myr 0.1 --out <scratch-output>
```
