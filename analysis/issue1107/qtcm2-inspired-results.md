# QTCM2-inspired two-region Earth results

The expanded pressure column substantially improved the resolved air exchange
against ERA5. Adding shallow vapor mixing improved inland rainfall relative to
the same two-region wind control, and increased ocean evaporation and rainfall
enough to miss the registered improvement screen.

The [plan](qtcm2-inspired-plan.md) borrows the boundary-layer depth, tropopause,
moisture profile ratio and shallow adjustment timescale from
[Lintner et al. (2012)](https://doi.org/10.1029/2012MS000174). We used prescribed
June and December ERA5 winds and a seasonal equilibrium moisture solve on HEALPix.
The shallow exchange is a linear approximation that relaxes the difference
between near-surface and interface vapor concentration. It omits QTCM2's
buoyancy gate, deep convection and heat feedback. Both regions retain the
production LFPM rainout law.

## Annual rainfall

| Run | Global | Ocean | Land | Coast <500 km | Inland >1,500 km |
|---|---:|---:|---:|---:|---:|
| Earth observed | 953 | 1,037 | 763 | — | — |
| Production baseline | 2,270.3 | 2,889.2 | 693.2 | 1,184.8 | 42.04 |
| Two regions, exchange off | 1,614.5 | 2,021.6 | 577.0 | 979.8 | 17.25 |
| Resolved exchange | 1,669.2 | 2,094.3 | 585.9 | 999.1 | 19.53 |
| Resolved exchange + shallow mixing | 1,999.7 | 2,504.9 | 712.1 | 1,207.7 | 27.14 |
| Fixed evaporation, resolved exchange | 2,270.3 | 2,857.4 | 774.2 | 1,322.5 | 21.86 |
| Fixed evaporation, resolved + shallow | 2,270.3 | 2,843.1 | 810.5 | 1,374.9 | 29.12 |

Rainfall is in mm/year. The Earth global/ocean/land row uses the annual GPCP
benchmark (953/1,037/763 mm/year), scored against the common model reporting
mask. It is a different source and period from the June/December ERA5 rows in
the later longer-rainout reports; do not compare values across those tables as
if they shared one Earth climatology. Source:
[GPCP benchmark](https://www.dwd.de/EN/ourservices/gpcc/reports_publications/Global_Precipitation_LB.pdf?__blob=publicationFile&v=2#page=18).
Coast-distance reference values are unavailable. The two-region exchange-off
control is a moisture knockout. The later rows share its region geometry and
winds. The earlier 235 hPa case used different pressure extent, flux projection
and evaporation conversion, so its rainfall differences are not attributable
to one of those changes alone.

- **Interactive evaporation.** Shallow mixing raised deep inland rain by 7.61
  mm/year (+38.9%) and moved land mean rain closer to Earth. Global rain rose by
  330.47 mm/year (+19.8%) and ocean rain by 410.62 (+19.6%), missing the 1% global
  increase limit. Ocean rain with mixing was still 2.42 times Earth's reference
  and inland rainfall still below the production baseline.
- **Fixed evaporation.** Shallow mixing raised deep inland rain by 7.26 mm/year
  (+33.2%), shifted 14.26 mm/year out of the ocean mean and added 36.35 mm/year
  to the land mean. Coastal rainfall rose by 52.37 mm/year. The near-equal absolute
  inland responses with and without interactive evaporation are consistent with
  a redistribution effect. The fixed pair holds water input constant by design.
- The fraction of rain formed in the upper region rose from 7–9% to about 44%.
  The maps show ocean and coastal anomalies well above the global mean
  differences. No arm created ocean cells below 1 mm/year on the native grid.

## Köppen agreement

This uses the annual-input classification from
[#1192](https://github.com/adubey/mantle-bloom/pull/1192) against the
[Beck 1991–2020 map](https://doi.org/10.6084/m9.figshare.21789074). The simulated
rows use the same temperature field and vary the rainfall. The Earth observed
row runs the classifier on observed annual temperature and rain.

| Run | Exact | Major group | Near match |
|---|---:|---:|---:|
| Earth observed inputs | 55.82% | 77.78% | 89.00% |
| Production baseline | 18.03% | 43.55% | 56.30% |
| Two regions, exchange off | 19.81% | 44.09% | 58.76% |
| Resolved exchange | 20.02% | 44.29% | 59.00% |
| Resolved exchange + shallow mixing | 18.85% | 41.54% | 57.50% |
| Fixed evaporation, resolved exchange | 19.74% | 44.31% | 59.28% |
| Fixed evaporation, resolved + shallow | 18.46% | 41.12% | 57.34% |

The resolved-only interactive arm had the highest exact agreement. Adding shallow
mixing reduced it by 1.16 percentage points and reduced major-group agreement
by 2.75 points. A better land mean and more inland rain did not ensure a better
spatial match in the resulting classifications.

## Vertical motion and validity

Over oceans within 60° of the equator, at the new pressure interface, model/ERA5
flux RMS was 96.8% in December and 99.3% in June. Spatial correlations were 0.938
and 0.926, and ascent/descent sign agreement was 95.3% and 93.2%. The correction
to the summed horizontal air flux was 1.10–1.59% RMS, versus 24–26% in the older
shallow-column result. Each ERA5 comparison uses its matching pressure interface
with the same moving-boundary approximation as the
[exchange audit](two-layer-exchange-audit.md). The check compares two seasonal
means drawn from the same reanalysis and does not measure transient moisture flux.

Worst normalized air residual was 2.55e−11, water ledger 2.38e−11, independent
local water residual 4.60e−10, and conservative rainfall transfer 2.56e−16. All
water remained finite and nonnegative. The six rainfall arms took 13.42 seconds
and 0.769 GB peak RSS with two other replays present and user-approved compute
override. That timing covers a serial diagnostic batch and is not an interactive
runtime benchmark.

The [compact results](qtcm2-inspired-results.json) include exact metrics and
input hashes. Reproduce with `issue1107_prepare_layer_winds.py --full-column`,
`issue1107_qtcm2.py`, and `issue1107_koppen_score.py --arms`. The scored maps,
ERA5 inputs and exact scripts are retained in the private capture.
