## Preregistered observed SST evaporation experiment

Requested by the owner after the water audit. This is causal exploration, not a production change or acceptance gate.

Input: Earth ETOPO2022, seed 1, age 0, climate density 4, save SHA256 a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7. Model base 504fac86fa4eca146dc4ecfdb4fbe990ac595bd1. Observation: NOAA OISST v2.1 monthly 1991–2020 climatology, SHA256 5bcb7c974b5e440466d477d209b02fa538a41f173cebe9611ab6e729c130c346.

Capture the unmodified production solver arguments and results. Replay the baseline interactive evaporation solve, then substitute only the ocean saturation column with saturation computed from December (negative declination) or June (positive declination) observed SST. Monthly climatology is a solstice approximation. Do not add the model seasonal temperature offset to observations, which already contain seasonality. Land saturation, evaporation coefficients, winds, transport including diffusion, beta including marine anomaly and convergence factors, condensation/fallout times, masks and remapping all remain at baseline. Evaporation responds interactively to solved vapor. Recycling is zero in this initial snapshot.

Sample the nearest valid observed ocean SST to each native moisture pixel on the sphere. Record coastal nearest-valid fill distances and masked-nearest-cell fraction. Keep ice-influenced SST values: this experiment tests temperature alone, with no new sea ice evaporation mask. Compare common native and interface regions without switching masks between arms.

Prediction: observed SST reduces global and ocean evaporation/rain by order 10–25%, with strongest fractional evaporation reductions at high latitudes; tropical rain remains excessive. Primary metric is percentage reduction in global rainfall relative to the interactive baseline. A reduction >=10% supports a material total-rain contribution from SST bias; explaining >=50% of the excess above 953 mm/year supports SST as a dominant contributor to global excess. Also report ocean rainfall relative to 1037 mm/year. Report all signs and threshold failures.

Measurements: global/land/ocean/coastal/deep-interior rain, native evaporation by region and absolute latitude, SST and saturation deficit by latitude, vapor/cloud stocks, turnover, solver tier and water ledgers. Preserve native forcings and interface rain maps.

Validity: baseline replay within 0.01 mm/year of production, nonnegative finite columns, relative water budget <1e-8 (S3) or <1e-10 (S1), parent/interface transfers <1e-12, global annual precipitation equal to realized evaporation within 1e-8. Require coefficients, rates and beta unchanged. Run baseline and substitution serially under compute-budget; record RSS and competing runs. One world is diagnostic evidence, not general validation.
