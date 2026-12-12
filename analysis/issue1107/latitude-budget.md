# Earth moisture budget by latitude

The production Earth run holds 29% as much vapor as ERA5 and carries 41% as
much horizontal vapor flux. Its characteristic rainout distance is one-fifth
of Earth's despite a slightly higher global mean effective transport speed.
The two-region experiments bring transport speed closer to ERA5 over the
Southern Ocean, but carry less vapor globally than production and retain the
short rainout scale. All three models evaporate too much water over the open
ocean, including in the Southern Ocean where production has weak vapor
transport.

## Comparison basis

- **Earth** is ERA5 for 1990–2019, with June and December weighted equally to
  match the model's two seasonal states. Vapor, precipitation and latent heat
  flux use the WeatherBench 2 ERA5 climatology at 1.5°. The transport reference
  uses the vertically integrated eastward and northward vapor fluxes from
  ARCO ERA5. It uses 120 hourly snapshots per month across 30 years, four evenly
  spaced dates in each month, with sampling hours rotated across years. The
  monthly mean vectors retain the wind–vapor covariance in the sampled fields.
  [WeatherBench 2 climatology](https://weatherbench2.readthedocs.io/en/latest/data-guide.html#era5-climatology) ·
  [ARCO ERA5](https://github.com/google-research/arco-era5/blob/main/README.md)
- **Production** is the archived #1107 ETOPO2022 LFPM baseline.
  **Resolved exchange** and **Resolved + shallow mixing** are the interactive
  evaporation arms from the latest QTCM2-inspired experiment. The two arms
  share ERA5-derived air transport and the production rainout law.
  [Two-region experiment](qtcm2-inspired-results.md)
- Statistics use 49,152 equal-area HEALPix cells in 15° bands. SD is the
  population standard deviation across cells within a band. Rainout distance
  and depletion time are precipitation-weighted. Other statistics are
  area-weighted. The seasonal average suppresses some of Earth's variability
  and uses only two months. The sampled transport adds uncertainty in regions
  with intermittent storms.
- **Vapor** is the column water vapor inventory. One kg/m² equals one mm of
  precipitable water. **Effective speed** is the average of the two seasonal
  magnitudes of net horizontal vapor flux, divided by the two-season vapor
  inventory. It measures vapor transport after cancellation between layers
  and within each monthly mean. Model flux vectors are fitted from advective
  shared-face vapor fluxes, excluding explicit diffusion.
- **Rainout distance** is the mean flux magnitude divided by the local rain
  rate. Equivalently it is effective speed times the local vapor depletion
  time, given by vapor divided by rain rate. The metric estimates the
  distance vapor could travel over its local depletion time. It has no
  source-to-sink trajectory information. Local dry regions can have a long
  characteristic distance, which accounts for the right-skewed distribution.
  Moisture recycling studies use related characteristic lengths.
  [Van der Ent and Savenije (2011)](https://acp.copernicus.org/articles/11/1853/2011/)
- **Open-ocean evaporation** uses cells classified as ocean in the model
  with ERA5 land fraction below 50% and ERA5 sea ice cover below 15% in both
  months. The southernmost band has no such cells and the northernmost has 22.
  ERA5 evaporation is derived from upward latent heat using 2.5 MJ/kg and
  model evaporation comes from the saved rates. Reported mm/year values
  annualize the June–December mean rate.
  [ERA5 surface flux and sea-ice fields](https://confluence.ecmwf.int/display/CKB/ERA5%3A+data+documentation)

## Atmospheric water vapor

Mean ± SD in kg/m².

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 24.2 ± 14.5 | 6.9 ± 5.4 | 5.6 ± 4.0 | 6.8 ± 5.1 |
| 90–75°S | 1.5 ± 1.1 | 1.7 ± 1.2 | 1.3 ± 0.9 | 1.5 ± 1.1 |
| 75–60°S | 5.2 ± 2.2 | 3.9 ± 1.5 | 3.2 ± 1.0 | 3.7 ± 1.3 |
| 60–45°S | 10.8 ± 2.1 | 7.2 ± 1.7 | 5.0 ± 0.8 | 6.0 ± 1.0 |
| 45–30°S | 18.0 ± 3.0 | 6.7 ± 2.4 | 5.5 ± 1.5 | 6.7 ± 1.7 |
| 30–15°S | 26.7 ± 7.4 | 6.8 ± 4.0 | 7.4 ± 4.1 | 9.8 ± 5.5 |
| 15°S–0° | 40.4 ± 9.1 | 12.3 ± 6.1 | 7.9 ± 4.2 | 9.4 ± 5.4 |
| 0°–15°N | 44.6 ± 7.6 | 12.0 ± 6.0 | 8.4 ± 4.5 | 9.5 ± 5.4 |
| 15–30°N | 28.7 ± 9.6 | 5.6 ± 4.3 | 6.6 ± 4.3 | 8.6 ± 5.7 |
| 30–45°N | 18.3 ± 6.4 | 4.1 ± 3.7 | 3.6 ± 3.0 | 4.1 ± 3.5 |
| 45–60°N | 12.8 ± 2.7 | 3.4 ± 3.8 | 2.4 ± 2.5 | 2.8 ± 2.9 |
| 60–75°N | 8.6 ± 2.1 | 1.7 ± 1.7 | 1.3 ± 1.3 | 1.6 ± 1.4 |
| 75–90°N | 5.9 ± 1.1 | 2.5 ± 0.9 | 2.0 ± 0.7 | 2.5 ± 0.8 |

## Effective horizontal vapor transport speed

Mean ± SD in m/s.

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 5.5 ± 3.4 | 6.2 ± 3.4 | 5.3 ± 3.2 | 6.3 ± 4.4 |
| 90–75°S | 4.2 ± 1.6 | 3.0 ± 1.3 | 4.3 ± 1.7 | 3.5 ± 1.5 |
| 75–60°S | 5.2 ± 2.6 | 2.0 ± 2.0 | 4.6 ± 2.4 | 5.4 ± 2.9 |
| 60–45°S | 12.3 ± 2.8 | 4.4 ± 2.0 | 9.8 ± 2.0 | 13.1 ± 2.5 |
| 45–30°S | 8.4 ± 3.6 | 4.7 ± 2.2 | 5.1 ± 2.6 | 9.7 ± 3.0 |
| 30–15°S | 3.2 ± 1.5 | 8.0 ± 3.6 | 4.4 ± 2.1 | 4.0 ± 3.2 |
| 15°S–0° | 4.3 ± 1.7 | 8.3 ± 3.0 | 5.3 ± 2.0 | 3.9 ± 1.3 |
| 0°–15°N | 5.0 ± 2.1 | 8.0 ± 2.9 | 5.0 ± 2.4 | 4.0 ± 1.7 |
| 15–30°N | 4.0 ± 1.8 | 7.8 ± 3.5 | 5.1 ± 2.3 | 4.9 ± 3.9 |
| 30–45°N | 6.2 ± 2.9 | 5.1 ± 2.4 | 6.0 ± 5.1 | 9.5 ± 6.1 |
| 45–60°N | 4.9 ± 2.4 | 5.2 ± 2.1 | 5.7 ± 3.6 | 7.5 ± 3.5 |
| 60–75°N | 3.0 ± 1.1 | 3.4 ± 2.2 | 3.1 ± 2.4 | 4.1 ± 2.4 |
| 75–90°N | 2.6 ± 1.3 | 3.1 ± 1.7 | 1.9 ± 1.2 | 2.3 ± 1.3 |

## Characteristic distance before rainout

Mean ± SD in km.

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 3,564 ± 4,371 | 695 ± 472 | 578 ± 348 | 571 ± 442 |
| 90–75°S | 1,398 ± 1,098 | 274 ± 202 | 365 ± 273 | 305 ± 232 |
| 75–60°S | 1,530 ± 817 | 173 ± 149 | 499 ± 383 | 629 ± 529 |
| 60–45°S | 4,002 ± 1,179 | 501 ± 248 | 1,049 ± 388 | 1,410 ± 517 |
| 45–30°S | 4,299 ± 1,588 | 593 ± 283 | 619 ± 363 | 1,111 ± 491 |
| 30–15°S | 3,267 ± 3,784 | 1,194 ± 551 | 648 ± 344 | 393 ± 217 |
| 15°S–0° | 3,613 ± 5,163 | 664 ± 429 | 508 ± 237 | 360 ± 121 |
| 0°–15°N | 3,463 ± 3,589 | 621 ± 415 | 470 ± 291 | 373 ± 194 |
| 15–30°N | 5,071 ± 9,883 | 1,170 ± 554 | 701 ± 360 | 460 ± 207 |
| 30–45°N | 3,765 ± 1,854 | 642 ± 304 | 518 ± 223 | 870 ± 404 |
| 45–60°N | 2,250 ± 1,146 | 555 ± 268 | 409 ± 228 | 631 ± 354 |
| 60–75°N | 1,431 ± 670 | 329 ± 225 | 185 ± 108 | 265 ± 169 |
| 75–90°N | 1,580 ± 809 | 316 ± 261 | 173 ± 110 | 222 ± 130 |

## Evaporation over open ocean

Mean ± SD in mm/year.

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 1,395 ± 539 | 3,181 ± 1,511 | 2,313 ± 892 | 2,800 ± 1,099 |
| 90–75°S | — | — | — | — |
| 75–60°S | 390 ± 92 | 1,198 ± 199 | 913 ± 203 | 1,127 ± 175 |
| 60–45°S | 566 ± 199 | 1,808 ± 408 | 1,409 ± 335 | 1,734 ± 371 |
| 45–30°S | 1,212 ± 320 | 2,259 ± 420 | 1,730 ± 319 | 2,077 ± 367 |
| 30–15°S | 1,788 ± 292 | 4,018 ± 1,520 | 2,592 ± 795 | 3,191 ± 1,036 |
| 15°S–0° | 1,714 ± 312 | 4,093 ± 1,346 | 3,145 ± 561 | 3,773 ± 790 |
| 0°–15°N | 1,630 ± 280 | 3,995 ± 1,370 | 3,114 ± 550 | 3,682 ± 779 |
| 15–30°N | 1,836 ± 218 | 4,051 ± 1,614 | 2,623 ± 862 | 3,207 ± 1,096 |
| 30–45°N | 1,323 ± 453 | 2,435 ± 461 | 1,809 ± 326 | 2,213 ± 415 |
| 45–60°N | 707 ± 252 | 1,958 ± 451 | 1,513 ± 363 | 1,896 ± 413 |
| 60–75°N | 707 ± 171 | 1,303 ± 232 | 1,047 ± 237 | 1,227 ± 218 |
| 75–90°N | 650 ± 146 | 1,176 ± 99 | 807 ± 126 | 1,021 ± 98 |

## Vertically integrated horizontal vapor transport

Mean ± SD in kg/(m·s).

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 122 ± 85 | 50 ± 53 | 31 ± 28 | 36 ± 31 |
| 90–75°S | 5 ± 4 | 5 ± 4 | 5 ± 4 | 5 ± 4 |
| 75–60°S | 29 ± 24 | 6 ± 5 | 15 ± 10 | 21 ± 16 |
| 60–45°S | 134 ± 40 | 34 ± 19 | 50 ± 15 | 80 ± 25 |
| 45–30°S | 145 ± 54 | 34 ± 22 | 30 ± 19 | 65 ± 29 |
| 30–15°S | 85 ± 44 | 61 ± 53 | 36 ± 29 | 29 ± 16 |
| 15°S–0° | 168 ± 59 | 102 ± 60 | 44 ± 28 | 36 ± 22 |
| 0°–15°N | 223 ± 95 | 94 ± 56 | 44 ± 33 | 39 ± 29 |
| 15–30°N | 122 ± 78 | 51 ± 51 | 36 ± 31 | 30 ± 23 |
| 30–45°N | 119 ± 81 | 24 ± 28 | 16 ± 17 | 33 ± 33 |
| 45–60°N | 67 ± 43 | 20 ± 26 | 10 ± 13 | 18 ± 24 |
| 60–75°N | 26 ± 14 | 6 ± 7 | 3 ± 3 | 4 ± 5 |
| 75–90°N | 15 ± 5 | 8 ± 5 | 3 ± 1 | 5 ± 2 |

## Atmospheric vapor depletion time

Mean ± SD in days.

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 8.19 ± 11.89 | 1.12 ± 0.43 | 1.23 ± 0.43 | 1.25 ± 0.43 |
| 90–75°S | 4.36 ± 2.63 | 1.11 ± 0.58 | 1.07 ± 0.57 | 1.09 ± 0.58 |
| 75–60°S | 3.18 ± 0.77 | 1.27 ± 0.65 | 1.24 ± 0.64 | 1.25 ± 0.64 |
| 60–45°S | 3.75 ± 1.05 | 1.24 ± 0.34 | 1.23 ± 0.34 | 1.22 ± 0.34 |
| 45–30°S | 6.17 ± 2.60 | 1.34 ± 0.41 | 1.34 ± 0.42 | 1.31 ± 0.42 |
| 30–15°S | 11.93 ± 9.12 | 1.54 ± 0.43 | 1.55 ± 0.41 | 1.55 ± 0.44 |
| 15°S–0° | 10.08 ± 11.14 | 0.93 ± 0.28 | 1.05 ± 0.29 | 1.07 ± 0.29 |
| 0°–15°N | 8.00 ± 6.44 | 0.91 ± 0.27 | 1.04 ± 0.30 | 1.06 ± 0.31 |
| 15–30°N | 13.84 ± 31.96 | 1.50 ± 0.45 | 1.51 ± 0.45 | 1.52 ± 0.45 |
| 30–45°N | 6.69 ± 5.34 | 1.27 ± 0.39 | 1.31 ± 0.38 | 1.27 ± 0.41 |
| 45–60°N | 5.00 ± 2.24 | 1.11 ± 0.42 | 1.13 ± 0.42 | 1.11 ± 0.43 |
| 60–75°N | 5.36 ± 2.26 | 1.06 ± 0.52 | 1.08 ± 0.50 | 1.07 ± 0.50 |
| 75–90°N | 7.47 ± 2.12 | 1.20 ± 0.56 | 1.22 ± 0.55 | 1.21 ± 0.55 |

## Evaporation across all matched ocean cells

Mean ± SD in mm/year.

| Latitude | Earth (ERA5) | Production | Resolved exchange | Resolved + shallow mixing |
|:--|--:|--:|--:|--:|
| Global | 1,289 ± 606 | 3,110 ± 1,614 | 2,272 ± 982 | 2,731 ± 1,191 |
| 90–75°S | 201 ± 41 | 948 ± 213 | 768 ± 215 | 897 ± 182 |
| 75–60°S | 258 ± 102 | 1,191 ± 284 | 940 ± 282 | 1,123 ± 249 |
| 60–45°S | 564 ± 201 | 1,805 ± 416 | 1,409 ± 343 | 1,730 ± 379 |
| 45–30°S | 1,213 ± 325 | 2,295 ± 449 | 1,762 ± 350 | 2,106 ± 387 |
| 30–15°S | 1,775 ± 322 | 4,115 ± 1,565 | 2,656 ± 836 | 3,261 ± 1,063 |
| 15°S–0° | 1,673 ± 327 | 4,142 ± 1,388 | 3,176 ± 600 | 3,794 ± 817 |
| 0°–15°N | 1,600 ± 288 | 4,087 ± 1,445 | 3,180 ± 630 | 3,742 ± 832 |
| 15–30°N | 1,793 ± 261 | 4,247 ± 1,661 | 2,760 ± 925 | 3,351 ± 1,132 |
| 30–45°N | 1,288 ± 453 | 2,467 ± 467 | 1,874 ± 364 | 2,247 ± 417 |
| 45–60°N | 658 ± 243 | 2,007 ± 468 | 1,578 ± 386 | 1,922 ± 413 |
| 60–75°N | 402 ± 290 | 1,323 ± 320 | 1,067 ± 265 | 1,227 ± 261 |
| 75–90°N | 140 ± 128 | 974 ± 184 | 738 ± 180 | 884 ± 163 |

## Interpretation

- In the band at 0–15°N, Earth has 44.6 kg/m² of vapor. Production has
  12.0 kg/m² and the two-region variants have 8.4–9.5 kg/m². Production
  transports the vapor it has at 8.0 m/s, compared with 5.0 m/s on Earth.
- At 45–60°S, production does have weak transport. Two-region resolved
  exchange and shallow mixing reach 9.8 and 13.1 m/s, respectively,
  compared with 12.3 m/s on Earth. Vapor transport in the shallow case
  reaches 80 of Earth's 134 kg/(m·s). Its rainout distance reaches
  1,410 of Earth's 4,002 km.
- Global precipitation-weighted depletion is 1.12–1.25 days across the model
  runs versus 8.19 days in ERA5. Global annualized rain is 2,270 mm/year
  in production, 1,669 in resolved exchange, and 2,000 with shallow
  mixing versus 1,078 in this ERA5 two-month comparison. The matched
  ERA5 rain rate uses the same comparison period as the vapor and flux
  fields. Earlier experiment scorecards use a separate annual GPCP reference.
- The fast depletion and excessive evaporation coexist in all three runs.
  A globally slow wind cannot explain the short length scale. The regional
  speed errors remain relevant for where the available vapor can travel.

## Reproduction

Use `bin/debug/issue1107_era5_latitude_inputs.py` to prepare the climatological
scalars and sampled vapor flux. Use
`bin/debug/issue1107_latitude_budget.py --capture ISSUE1107_CAPTURE --era5 ERA5_NPZ --ice SEA_ICE_NPZ --out RESULTS`
to evaluate the archived model states. The ice file holds June and December
ERA5 mean ice fractions in December–June order on the same 1.5° lat/lon
grid as the scalar climatology, in a `sea_ice` array. The compact run output
records the SHA-256 hashes of both ERA5 inputs and the model captures. Its
own SHA-256 is `a26c09d598400ca5f552759b28d211f7fd44f16bb7cd6eaa4e2f4f7cdaecd153`.

## Rainout distance in the earlier retention runs

Rescored the archived marine-retention and 1 km cloud-reference runs against
the same June–December ERA5 reference. The native transport rates and ocean
masks are identical across the rescored model runs. The 1 km run changes
humidity-dependent vapor–cloud exchange independently of marine retention.

| Run | Rainout distance (km) | Vapor depletion (days) | Open-ocean evaporation (mm/year) | Coastal land rain (mm/year) | Deep-inland rain (mm/year) |
|:--|--:|--:|--:|--:|--:|
| Earth (ERA5) | 3,564 | 8.19 | 1,395 | 898 | 464 |
| Production | 695 | 1.12 | 3,181 | 1,185 | 42 |
| 2× marine retention | 1,083 | 1.94 | 2,753 | 1,453 | 43 |
| 4× marine retention | 1,559 | 3.28 | 2,387 | 1,715 | 44 |
| 8× marine retention | 2,091 | 5.49 | 2,126 | 1,948 | 44 |
| Humidity-aware exchange, 1 km cloud reference | 2,019 | 3.56 | 2,169 | 1,317 | 223 |

Coastal land is within 500 km of ocean. Deep-inland land is beyond 1,500 km.
The two regional metrics use the same ETOPO2022 land and coast-distance masks
for both ERA5 and the model, area-weighted on the 0.5° reporting grid. ERA5
rain is interpolated from the 1.5° climatology and annualized from June and
December. Area weighting reproduces the archived model rain scorecard.

The 8× experiment nearly triples the global rainout distance and reduces
open-ocean evaporation, but deep-inland rainfall rises just 2 mm/year while
coastal rainfall rises 763 mm/year. Native ocean vapor exceeded the slab's
surface evaporation saturation column in 11–12% of cells. The humidity-aware
experiment gives a similar global distance and 223 mm/year inland, but leaves
50% of native ocean area below 1 mm/year. Its local distance estimates in
nearly rain-free bands are unstable as a measure of actual moisture travel.

The two experiments distinguish longer global rainout distance from delivery
past coastal rain belts. A useful next test would isolate how condensation
depends on ascent and humidity over both land and ocean. Track characteristic
distance by latitude, the fraction of ocean-sourced rain reaching deep
inland, coastal and ocean rainfall, saturation and the closed water budget.
Use conservative vapor–cloud exchange and evaluate the ocean dry belts and
Köppen agreement alongside the global means.
