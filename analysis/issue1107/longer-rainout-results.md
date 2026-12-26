# Longer-rainout baseline on Earth

The humidity-aware case with 1% background exchange passed the
[preregistered screen](longer-rainout-plan.md). Use it as the common control
for longer-rainout experiments. It extends the global characteristic rainout
distance from 695 to 2,193 km and raises deep-inland rain from 42 to
236 mm/year. Earth reaches 3,564 km and 464 mm/year with the matched metrics.
The control was selected against that screen on the same ETOPO save and ERA5
reference used for these scores. The gains are in-sample diagnostics, not
held-out validation; strong subtropical dry belts remain.

The baseline uses the prior 0.5 km cloud-temperature reference and 10%
subcell humidity spread. It blends 99% of that humidity-aware transfer with
1% of the production linear vapor–cloud exchange. The prespecified 3%
fallback was unnecessary. Lower ocean evaporation and convergence-dependent
cloud cooling each change one input relative to the selected control.
Neither follow-on uses the other follow-on's changes.

## Rainfall and moisture budget

Rain and evaporation are in mm/year. Earth rows use the 1990–2019 ERA5 June
and December mean, equally weighted and annualized by 365.25 days, then
interpolated to the same land and ocean reporting mask as the model. Model
rows use the same two seasonal weights. Earlier scorecards use annual GPCP
references (953/1,037/763 mm/year globally/ocean/land) and a different period
and climatology. Coastal land is within
500 km of ocean. Deep inland is beyond 1,500 km. The ocean evaporation
comparison uses the matched open-ocean mask from the
[latitude budget](latitude-budget.md).

| Metric | Earth (ERA5) | Production | New baseline | Lower ocean evaporation | Convergence-dependent cooling |
|:--|--:|--:|--:|--:|--:|
| Rainout distance (km, mean ± spatial SD) | 3,564 ± 4,371 | 695 ± 472 | 2,193 ± 8,396 | 2,305 ± 9,284 | 2,074 ± 8,131 |
| Column vapor (kg/m²) | 24.2 | 6.9 | 16.3 | 14.2 | 15.6 |
| Vapor depletion (days) | 8.19 | 1.12 | 3.96 | 4.32 | 3.69 |
| Global rain | 1,078 | 2,270 | 1,499 | 1,202 | 1,542 |
| Ocean rain | 1,168 | 2,889 | 1,773 | 1,422 | 1,833 |
| Land rain | 849 | 693 | 800 | 642 | 799 |
| Coastal land rain | 898 | 1,185 | 1,236 | 974 | 1,239 |
| Deep-inland rain | 464 | 42 | 236 | 216 | 234 |
| Open-ocean evaporation | 1,395 | 3,181 | 2,071 | 1,668 | 2,130 |
| Ocean area below 1 mm/year | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% |
| Ocean area below 100 mm/year | 2.9% | 0.0% | 38.0% | 47.8% | 38.0% |

The new baseline moves global and inland rain toward the matched ERA5 values, and
no native ocean cell exceeds its surface evaporation saturation column.
Although the background branch eliminates near-zero ocean cells under
1 mm/year, the 15–30° north and south bands each receive only about
60 mm/year over land and ocean combined. Their local characteristic
rainout length exceeds 40,000 km because the denominator is very small.
The equatorial bands remain too wet and too short-ranged. Rainout ratios are
precipitation-weighted and strongly right-skewed; their mean ± spatial SD is
descriptive, not an uncertainty interval. The global distance and dry-area
score should be monitored together: a longer distance can reflect a weaker
rain sink rather than better delivery.

Reducing ocean evaporation 30% at the coefficient improves global and
coastal rain totals and open-ocean evaporation. Mean vapor stock falls 12%.
Deep-inland rain falls 8% and the area of ocean below 100 mm/year increases
9.8 percentage points. The longer characteristic distance in this arm
reflects a smaller rain sink and coexists with weaker delivery inland.
Convergence-dependent cooling adds 60 mm/year of ocean rain, changes inland
rain by −2 mm/year and shortens the global rainout distance by 119 km.

## Köppen agreement

The [#1192 annual-input classifier](https://github.com/adubey/mantle-bloom/pull/1192)
uses the same model temperature and sampling points across the model arms.
The Earth row uses observed temperature and rain as inputs to the classifier
and compares its classes to the Beck reference.

| Run | Exact | Major group | Near match |
|:--|--:|--:|--:|
| Earth observed temperature and rain | 55.82% | 77.78% | 89.00% |
| Production | 18.03% | 43.55% | 56.30% |
| New baseline | 20.28% | 46.69% | 58.25% |
| Lower ocean evaporation | 20.00% | 45.91% | 57.24% |
| Convergence-dependent cooling | 20.22% | 46.39% | 58.09% |

## Verification and reproduction

The driver at commit `555f76fd` ran the age-zero ETOPO2022 seed 1 save,
density 4. Save SHA-256 is
`a707bbd6ab0f07d61fede1350f67f6723fffd6af18d2e5bf8b4b1dd8c49a25b7`.
Production reproduced the archived field within 0.01 mm/year. The atmospheric
water ledger residual was at most 2.1e-10 across the experimental seasons.
Positivity, local reaction conservation, and remapping checks passed. The
serial run took 106.6 seconds with peak RSS 0.88 GB. The memory budget found
no competing simulations at launch.

The case is reproducible with `bin/debug/issue1107_longer_rainout.py` using
the inputs specified in its usage. The private capture holds the new
control and both perturbation maps, detailed latitude scores, and Köppen
output. The run summary SHA-256 is
`747d8f1d35be946dab23866085113e208a7656d436eba787010ffb24ed251fb6`.
