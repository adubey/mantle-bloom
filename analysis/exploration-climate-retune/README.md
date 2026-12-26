# Climate retune after activating the HEALPix ocean solver

## Scope and method

This follows the #1207 Earth calibration (`analysis/issue1206/README.md`) after the
changes on `origin/main` that add the Rust HEALPix ocean solver (#1324), the fresh-world
groundwater / lake-capture / basin-fill defaults and the lake surface-temperature
iteration (#1294, #1320).

- **Ocean activation (#1324):** `climate.solve_ocean_climate` now drives the Rust
  finite-volume solver on the coarse HEALPix mesh (`nside = 16`, 180-day spin-up) from
  the annual wind, terrain bathymetry and radiative-equilibrium SST, then
  conservatively remaps surface currents and SST to the climate grid. The coupling
  settings are the validated nside-16 configuration from
  [`analysis/issue234/README.md`](../issue234/README.md): reduced gravity `0.04`,
  upper-depth cap 300 m, 120-day SST relaxation, `upwelling_coeff=0.10`,
  `ekman_surface_coeff=0.015`. The nside-32 validation configuration has slightly
  higher zonal SST-anomaly correlation but four times the spin-up cost; nside 16 is the
  production mesh and matches the ocean solver's validation at ~1 s spin-up.
- **Water-use / lake changes (#1294, #1320):** these are generation and hydrology
  changes already in the base tree. The climate calibration below is a fixed
  age-zero Earth snapshot solve; it does not step hydrology, so these changes are not
  separately identifiable from this scorecard. A stepped world exercises them together
  with the retuned climate defaults.
- **Search:** temperature/salinity moisture coefficients and the land-temperature
  calibration were tuned with the #1307 GP-EI ask-tell optimizer
  (`backend/app/optimize.py`) in two stages: a 17-parameter global screen (200
  evaluations) and a local refinement of 14 parameters around the selected basin
  (40 consecutive non-improving proposals or 200 evaluations cap; stopped after 77
  evaluations). Warm starts included the production point and targeted manual
  candidates. Feasibility constraints were near-Köppen > 75%, equal-weight regional
  rain error no worse than the post-activation baseline (13.81%), and improved major
  group. The selected point also keeps all three regional rain errors within ~7% of
  Earth, rather than trading one region against another.
- **Final verification:** the selected parameters were rounded and re-scored through
  the full production `climate.compute_climate` path with the saved-world
  `earth-etopo2022.bloom` (age 0, `climate_density=4`), the #1192 classifier and
  160,000 Fibonacci points against Beck 1991–2020. The compact record is
  [scorecard.json](scorecard.json); capture arrays and search logs live outside Git.

## Earth scorecard

All rain values are mm/year, area-weighted with the same regional definitions as
#1207 (ocean, near-coast land within 500 km of ocean, deep inland beyond 1500 km).

| Metric | Earth reference | Pre-ocean (#1207 defaults) | Ocean active, old defaults | Retuned final |
|---|---:|---:|---:|---:|
| Global rain | 1,078 | 977.1 | 961.1 | 1,038.4 |
| Ocean rain | 1,168 | 1,065.3 | 1,048.5 | 1,117.4 |
| Land rain | 849 | 752.3 | 738.4 | 837.1 |
| Near-coast land rain | 898 | 811.5 | 797.0 | 958.6 |
| Deep-inland rain | 464 | 566.9 | 556.5 | 449.7 |
| Equal-weight rain error (ocean/coast/inland) | — | 13.54% | 13.81% | **4.72%** |

| Köppen agreement | Earth observed-input reference | Pre-ocean (#1207 defaults) | Ocean active, old defaults | Retuned final |
|---|---:|---:|---:|---:|
| Exact | 55.82% | 21.04% | 20.91% | 30.60% |
| Major group | 77.78% | 48.57% | 48.70% | **62.78%** |
| Near match | 89.00% | 70.06% | 70.20% | **76.73%** |

At the final point the ocean, near-coast and deep-inland rain errors are
−4.3%, +6.7% and −3.1% respectively, and all three are below the pre-retune
regional errors. Near-Köppen rises 2.67 percentage points over the #1207 default
(and 6.53 points over the ocean-active old defaults); major-group rises 14.21 and
14.08 points respectively.

### Retuned production settings

Moisture (`MoistureParams`): `beta0=3.5`, `beta_min=0.35`, `h0_m=23822.1`,
`c_adv=0.8`, `d_bg=6679581.0`, `ld_m=5109.1`, `gamma_conv=2.4565`,
`gamma_sst=1.9642`, `ce=0.00017605`, `hmix_m=4059.9`, `tau_c_s=649.5`,
`tau_f_s=885.8`, `wind_speed_multiplier=2.4`.

Land-temperature calibration: `LAND_TEMP_MIN_C=-32.0`,
`LAND_TEMP_RANGE_C=68.085`, `LAPSE_RATE_C_PER_KM=7.5`,
`AIR_TEMP_DIFFUSION_ITERATIONS=1` (water-temperature calibration unchanged).

Layer structure and humidity closure remain at their #1207 defaults.

## Sea-ice gate side effect

The wider land temperature range and steeper lapse rate shift the D6 G5 zonal
sea-ice edges computed by `sea_ice.annual_balance`:

| Tilt (deg) | Historical #548 perennial / freezing edge | Retuned perennial / freezing edge |
|---:|---:|---:|
| 15.0 | 64.375° / 54.875° | 66.125° / 57.875° |
| 23.5 | 67.875° / 51.125° | 68.875° / 54.625° |
| 35.0 | 81.875° / 45.875° | 79.375° / 50.125° |

At Earth tilt the perennial edge moves poleward toward the observed ERA5 edge and
the seasonal edge moves poleward from ~51° toward the observed ~62–71° range;
`test_sea_ice.py` pins the new values. Historical #548 records remain unchanged.

## Limitations

- Single in-sample age-zero Earth snapshot; no held-out-world or evolved-world
  validation. Many tuned values sit at the edges of the chosen search bounds, and
  the optimizer's global stage is not a global-optimum proof.
- #1294 and #1320 affect generation/hydrology rather than the fixed-snapshot
  climate fields scored here; their interaction with the retuned climate belongs to
  stepped-world validation.
- The ocean solver is still a short-spun 1.5-layer upper ocean, not a fully coupled
  deep ocean; the activation changes the climate path and therefore the calibration,
  but does not change the solver's physical approximations.
- The committed prepared water-lesson datasets are stale after this climate change.
  A full `regenerate_lesson_worlds.py` attempt was made against a separate saves
  directory; Earth settlement reached 30,000 model years without satisfying the
  fixed lake window-swing tolerance (~0.6% versus 0.5%) and the build was not
  installed. The old lesson datasets and saves were left untouched; they need a
  rebuild once the lake settlement behavior is resolved.
