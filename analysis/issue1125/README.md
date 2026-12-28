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

Pending.
