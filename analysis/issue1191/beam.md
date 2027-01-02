# Can guided mantle flow follow the first 50 Myr of breakup?

## Test fixed before running

Start at the same reconstructed seed 6 save as the [age comparison](ages.md).
Run five intervals of ten 1 Myr steps. Retain two histories after each
interval. From each survivor try three settings for the fitted mantle
flow, rift strength and slab pull. Allow one setting to defer stochastic
collision mergers. Keep the seed, timestep, terrain resolution, contact
drag, slab inventory at the start and climate settings matched. No
prescribed rotations, land editing or position resets.

Minimise the sum over all checkpoints of four equally weighted losses.
Use the mean great-circle error of 52 sites divided by 1,000 km, the
mean norm of the 10 Myr displacement-vector error divided by 500 km,
one minus area-weighted land intersection over union, and one minus
boundary F1 within 3 degrees. Use 3D chord differences in the fixed
Earth frame for the vector term, equivalent to a scale of 5 cm/year.
Report all components and compare to the reconstructed control and
the earlier tuned Atlantic experiment. Count a win over both only if
the cumulative loss, final mean site error and final land mismatch
all improve. This is a calibration against known destinations.
