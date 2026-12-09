# Longer rainout with a free troposphere

The two-region run with shallow vapor mixing brings global rain, vapor stock,
horizontal vapor flux and characteristic rainout distance close to the matched
ERA5 means. The dry subtropical belts shrink substantially. Rain is still
concentrated toward coasts, and the one-column control produces more rain deep
inland. This is a useful alternative to the one-column baseline for further
Earth experiments.

The [experiment plan](two-layer-longer-rainout-plan.md) applies the selected
one-column humidity-aware condensation rule to the previously tested QTCM2-inspired
boundary layer and free troposphere. It uses the same 100 hPa surface layer,
150 hPa tropopause, ERA5 winds and vertical transport rates as the earlier
two-region study. A prescribed share of the one-column saturation stock is
allocated to each region. It conserves the one-column condensation tendency
when both species are divided in the same proportion, and uses a prescribed effective
partition of saturation. Resolved exchange transports vapor and cloud. Shallow mixing adds
exchange of vapor. The prescribed temperature field and ocean–atmosphere energy
coupling do not evolve with the water reservoirs.
[QTCM2 reference](https://agupubs.onlinelibrary.wiley.com/doi/full/10.1029/2012MS000174)

## Earth comparison

Rain and evaporation are in mm/year. Rain is averaged on the model reporting
mask, with coastal land within 500 km of an ocean cell and deep inland
beyond 1,500 km. ERA5 uses the same June–December comparison as the
[one-column control](longer-rainout-results.md). Rainout distance is the local
ratio of net horizontal vapor flux magnitude to rain, with precipitation
weighting. SD describes spatial variation. The two fixed-source arms each
use the one-column control's exact evaporation maps.

| Run | Global rain | Ocean rain | Land rain | Coastal land | Deep inland | Ocean below 100 mm/year |
|:--|--:|--:|--:|--:|--:|--:|
| Earth (ERA5) | 1,078 | 1,168 | 849 | 898 | 464 | 2.88% |
| One-column longer rainout | 1,499 | 1,773 | 800 | 1,236 | 236 | 38.05% |
| Resolved exchange | 752 | 781 | 679 | 1,017 | 174 | 6.13% |
| Resolved + shallow mixing | 1,080 | 1,082 | 1,074 | 1,720 | 196 | 7.20% |
| Resolved, fixed evaporation | 1,499 | 1,762 | 827 | 1,282 | 183 | 3.55% |
| Shallow, fixed evaporation | 1,499 | 1,614 | 1,205 | 1,954 | 198 | 6.75% |

| Run | Vapor (kg/m²) | Vapor flux (kg/(m·s)) | Rainout (km, mean ± SD) | Depletion (days) | Open-ocean evaporation |
|:--|--:|--:|--:|--:|--:|
| Earth (ERA5) | 24.2 | 122 | 3,564 ± 4,371 | 8.19 | 1,395 |
| One-column longer rainout | 16.3 | 104 | 2,193 ± 8,396 | 3.96 | 2,071 |
| Resolved exchange | 19.3 | 96 | 4,032 ± 4,306 | 9.36 | 1,012 |
| Resolved + shallow mixing | 22.8 | 129 | 3,782 ± 5,609 | 7.72 | 1,482 |
| Resolved, fixed evaporation | 19.9 | 99 | 2,081 ± 2,843 | 4.85 | 2,071 |
| Shallow, fixed evaporation | 23.5 | 132 | 2,777 ± 4,720 | 5.73 | 2,071 |

## Köppen agreement

Scores use the [annual-input method from #1192](https://github.com/adubey/mantle-bloom/pull/1192).
Model temperature and sampling points are common. The Earth reference supplies observed
temperature and rainfall to the classifier and compares its classes to Beck.

| Run | Exact | Major group | Near match |
|:--|--:|--:|--:|
| Earth observed input | 55.82% | 77.78% | 89.00% |
| Production | 18.03% | 43.55% | 56.30% |
| One-column longer rainout | 20.28% | 46.69% | 58.25% |
| Resolved exchange | 20.68% | 45.16% | 61.69% |
| Resolved + shallow mixing | 18.88% | 40.66% | 57.69% |
| Resolved, fixed evaporation | 20.15% | 44.91% | 61.76% |
| Shallow, fixed evaporation | 18.41% | 40.38% | 57.75% |

## What the layers changed

- Compared with its resolved-only control, interactive shallow mixing raises
  deep-inland rain by 12.3% and reduces the ocean mean bias. Ocean area below
  100 mm/year rises by 1.08 percentage points, narrowly exceeding the
  preregistered 1-point allowance. About 86% of rain forms in the upper
  region with shallow mixing, compared with 28–30% with resolved exchange.
- The old shallow-mixing case had a 571 km rainout distance and 27 mm/year
  deep inland. With the new condensation treatment and the same pressure
  geometry and transport, these rise to 3,782 km and 196 mm/year. The latter
  is still below the one-column longer-rainout control's 236 mm/year.
- With the same prescribed evaporation, shallow mixing shifts rain from
  ocean to land. Coastal land gains 672 mm/year and deep inland gains
  15 mm/year. This confirms that coastward redistribution persists without
  a surface evaporation response.
- The 15–30° belts average 1,089 mm/year south and 994 north with interactive
  shallow mixing, against 818 and 757 in ERA5. These are much closer than
  the one-column control's 63 and 62. The zonal pattern still includes excess
  rainfall around the tropics and an overly long characteristic transport
  distance near 45–60°S (8,152 km versus 4,002).
- Shallow mixing improves global means while degrading exact and major-group
  Köppen agreement relative to either the one-column control or resolved-only
  exchange. Keep the one-column case as the established control and the
  two-layer shallow case as a comparison for coastal and inland delivery.

## Verification

The serial solve used commit `58be3cba` and the same age-zero ETOPO2022 save
as the longer-rainout experiment. All mass and finite-state checks passed.
Maximum air residual was 6.9e-13, maximum local reaction residual 3.3e-16,
maximum independent water residual 8.7e-8 and maximum global water ledger
residual 6.3e-9. Fixed evaporation matched the archived seasonal maps exactly,
and both runs reproduced the same annualized water input within 0.00001 mm/year.
Peak RSS was 1.07 GB. The serial Python diagnostic took 639 seconds alongside
other work under the approved compute override. These timings measure the
diagnostic, including capture and moisture scoring. Köppen scoring runs separately.

Reproduce with `bin/debug/issue1107_two_layer_rainout.py` and the inputs
defined in the plan. The capture records the save, rate and baseline
checksums, rainfall fields, full latitude tables and Köppen results.
