# RFC 0022 Phase 2 moisture verification

The legacy diagnostic moisture path uses humidity proxies without a closed
atmospheric water budget. Principles 4 and 6 require area-weighted transfers and
material accounting from evaporation through effective rainfall. Phase 2 verifies
those properties on the production HEALPix path. Phase 3 owns the integration
into the world climate pipeline.

## Reproduction

```bash
backend/.venv/bin/python bin/debug/rfc0022_phase2_moisture.py --out analysis/issue1111/phase2.json
```

The probe generates registered tuning seed `910211954` at node density 1 and
fluid density 0.5, without stepping. Both comparisons use the frozen
[G3b parameters](../issue1093/g3b-params.json), the diagnostic experiment's
projected SST, ocean mask and lagged recycling, and the same two declinations.
The production solve uses the Phase 1 wind module. The reference calls
`WorldExperiment.run(..., full_fields=True)`. Geometry and flux remapping
primitives are shared. The reference keeps its own forcing and seasonal
orchestration. See the [raw measurements](phase2.json).

| Climate density | Peak absolute rain difference (mm/year) | Maximum seasonal water ledger residual | Maximum parent transfer residual | Annual remap residual |
| --- | ---: | ---: | ---: | ---: |
| 1 | 1.82e-11 | 9.81e-15 | 0 | 0 |
| 4 | 1.16e-10 | 6.24e-15 | 1.92e-16 | 0 |

The rain differences are at most 2.56e-15 of peak rainfall. Both solstices
converged in S1 at each density. The smallest vapor and cloud columns were
positive, the independent water budget residual was below 8.59e-16 and both
global prolongation residuals rounded to zero.

A zero-tilt synthetic aquaplanet with 23 °C SST and calm winds also passed at
densities 0.5, 2 and 8. The interface shapes were `45×90`, `180×360` and
`720×1440`, with positive rainfall and a maximum interface residual of
1.72e-16.

## Density 4 runtime

Five alternating samples per path after warmup on the same 10-core arm64 Mac.
Both paths reuse static geometry. Phase 2 includes moisture forcing, seasonal
solves, and conservative rainfall transfers. The
[G3 full snapshot](../../bin/debug/rfc0022_g3_full_snapshot.py) also resamples
terrain, computes wind, currents and SST, and constructs all climate fields.
The timings describe the cost of those two scopes.

| Measured scope | Median (ms) | Min (ms) | Max (ms) |
| --- | ---: | ---: | ---: |
| Production Phase 2 moisture | 189.93 | 150.04 | 231.01 |
| G3 full climate snapshot | 430.18 | 349.04 | 537.80 |
