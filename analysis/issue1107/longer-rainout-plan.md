# Longer-rainout Earth experiment baseline

The ETOPO2022 production climate has a 695 km characteristic rainout distance,
against 3,564 km in the 1990–2019 June–December ERA5 comparison. Start a separate
experimental baseline for #1107 and layer individual perturbations on it. The
aim is to improve seasonal aggregate transport under design principle 3 while
preserving the atmospheric and remapped water budgets under principle 6.

## Baseline screen

Use the same age-zero, seed 1, density 4 Earth ETOPO2022 save and two seasonal
states as the earlier runs. Match the production winds, terrain, diffusivity,
SST, evaporation, fallout timescale and column bookkeeping. The production
control must reproduce the previously archived field within 0.01 mm/year.

Use the humidity-aware closure with an effective cloud temperature 3.25°C
below the surface (the archived 0.5 km reference) and the prior 10% uniform
subcell humidity spread. Add a weak background branch for unresolved lifting.
Blend its signed vapor–cloud transfer with the humidity-dependent transfer.
The background branch is the production linear reversible exchange. Each
branch conserves vapor plus cloud locally. The blend uses fixed weights of
1% and 3% in this order. The weights are exploratory and lack a measured
interpretation as cloud or storm fractions.

Expected result is a longer transport scale, higher inland rainfall and less
open-ocean evaporation than production. The background branch should reduce
the nearly rain-free area recorded for the earlier hard-threshold closure.
Keep the first case meeting these screens as the common experiment control.

- Global characteristic rainout distance at least 1,390 km and deep-inland
  rain at least 125 mm/year, representing at least 2× and nearly 3× production.
  Keep 3,564 km and 464 mm/year as Earth targets for subsequent comparisons.
- Global rain and open-ocean evaporation below production. Less than 10% of
  native ocean area below 1 mm/year, and less than 1% of native ocean area above
  the surface evaporation saturation column in either season.
- Finite nonnegative water, atmospheric and interface budgets closed at the
  inherited solver tolerances. Report the remaining area below 100 mm/year and
  distance by latitude. The global distance screen alone cannot identify the
  correct geographic distribution.

## Perturbations relative to the selected control

Each arm reuses the selected control's exact exchange and cloud-temperature
settings, with one additional change. Run the arms in series.

1. Scale only the ocean bulk evaporation rate coefficient by 0.7, leaving
   terrestrial evaporation, surface saturation and the energy treatment
   unchanged. Expect lower ocean evaporation and global rain, with the
   inland response measured.
2. Allow a colder cloud reference in convergent flow. Add up to 0.5 km to the
   cloud-temperature offset, linearly increasing with diagnosed seasonal
   low-level convergence up to 10⁻⁵ s⁻¹. This is a proxy for ascent, with bounds
   declared before running. Expect more rain in convergent regions. Measure
   whether ocean rainfall or the coastal concentration rises and whether
   inland delivery improves.

Withhold the stacked arms if neither control passes the screen. Compare the
valid arms with Earth, the production control, and their shared experimental
control. Measure global, ocean, land, coastal and deep-inland rain, vapor,
rainout distance by latitude, ocean evaporation and dry area, excess vapor,
and the annual-input Köppen score where comparable. The ETOPO2022 case
provides exploratory evidence for annual averages.
