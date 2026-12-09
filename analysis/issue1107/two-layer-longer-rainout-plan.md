# Two-layer Earth diagnostic with longer rainout

Use the selected 1% background-exchange case from the
[longer-rainout study](longer-rainout-results.md) as the one-column control.
Reuse the [QTCM2-inspired pressure regions, ERA5 winds and interface rates](qtcm2-inspired-plan.md).
The lower region occupies the lowest 100 hPa above terrain. The upper region
spans the remaining free troposphere up to 150 hPa. Keep the age-zero ETOPO2022
save, June and December states, HEALPix transport grid and annual reporting
grid. Preserve seasonal aggregation and water conservation under principles 3
and 6. This is an Earth diagnostic using prescribed winds.

## Transfer the same condensation rule to both regions

Apply the existing humidity-aware exchange, 10% subcell humidity spread,
1% background branch, and production fallout time in each region. Split
the archived single-column cloud saturation stock between the regions.
Give the boundary layer its existing effective air-mass share (boundary
layer air mass divided by 2,400 kg/m²) and the free troposphere the remaining
share. Thus when vapor is divided in the same proportions, both layers
have the same cloud saturation ratio as the unsplit control and their two
condensation terms add to the single-column term. This is a controlled
partition of the effective saturation capacity, with a drier free
troposphere per kilogram of air. It does not calculate a new temperature
profile or predict deep convection. It applies the common rainout rule
under the archived vertical transport closure.

Surface evaporation supplies the lower layer. In interactive runs reuse the
prior QTCM2 conversion of the captured coefficient and saturation stock
to the boundary layer. Each fixed-source run uses the selected one-column
baseline's exact seasonal evaporation map. Run resolved exchange and
resolved plus shallow vapor mixing for each evaporation treatment, serially.
Use the same archived pressures, advective rates, diffusion and vertical
exchange coefficients for all four cases. Shallow vapor mixing acts without
additional mixing of cloud water.

## Measures and interpretation

The primary comparison is shallow mixing relative to the same-geometry
resolved control, with interactive evaporation. Expect at least 10% more
deep-inland rain if enhanced vertical transfer carries more vapor past
coastal sinks. An improvement requires this gain, no increase in the ocean
rain bias and no more than one percentage point additional ocean area
below 100 mm/year. Compare both arms to the longer-rainout one-column
control as well. The fixed pair tests redistribution at equal water input.
Report open-ocean evaporation, bulk vapor stock, vapor flux and characteristic
rainout distance by latitude, upper-layer rain fraction, ocean, land,
coastal and deep-inland rain, and Köppen agreement with fixed temperature.
Use matched ERA5 June–December rainfall and #1192's observed-input Köppen
values. The archived two-region runs with the original condensation
law provide an additional same-geometry comparison.

Check analytic reduction of split local exchange and numerical reproduction
of the fixed-column exchange using identical vapor and cloud fractions.
Require finite and nonnegative state, local reaction conservation below
1e-12 relative to represented water, independent state residual below 1e-7
relative to global-mean source, water and fixed-source closure below 1e-8,
air balance below 1e-8 and conservative remapping below 1e-12. Store all
completed cases and any failures. Retain the ETOPO2022 geometry and keep
the output separate from production defaults.
