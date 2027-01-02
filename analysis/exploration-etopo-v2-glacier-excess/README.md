# Where ETOPO Earth v2 grows excess ice

**Outside Greenland and Antarctica, ETOPO Earth v2 simulates 8.06 times the inventoried glacier area in matching regions.** High Mountain Asia accounts for 52% of the excess and Arctic Canada for another 19%. Inner Tibet alone contributes 901,448 km². Very wet high ground and thickening ice stand out in Tibet. In several northern regions, the simulated summer barely reaches freezing even at ground level. These observations explain why ice persists and suggest different routes to its formation.

## Where the excess lies

After 3,200 years of glacier settlement on fixed terrain, the model has **3,891,392 km²** of grounded glacier cover in the matched regions against **482,825 km²** in the [Randolph Glacier Inventory 7 regional summary](https://rgidata.org/user_guide/appendix/regions.html). A further 92,594 km² lies outside those polygons in the Canadian Arctic, bringing the total outside the excluded regions to 3,983,986 km². The table shows the largest regional differences.

| Region | Model km² | Inventory km² | Excess km² |
|---|---:|---:|---:|
| High Mountain Asia (13–15) | 1,870,364 | 99,467 | 1,770,897 |
| Arctic Canada (03–04) | 794,283 | 145,908 | 648,375 |
| North Asia (10) | 366,906 | 2,642 | 364,264 |
| Alaska (01) | 289,360 | 86,707 | 202,653 |
| Western Canada and US (02) | 146,047 | 14,522 | 131,525 |
| Scandinavia (08) | 123,675 | 2,948 | 120,727 |

Zooming in gives the following ranking. These subregions overlap the totals above. The [regional data](regions.json) include the other regions, including zero modeled ice in Central Europe and New Zealand.

| Subregion | Model km² | Inventory km² | Excess km² |
|---|---:|---:|---:|
| Inner Tibet | 909,669 | 8,221 | 901,448 |
| North Alaska | 196,163 | 364 | 195,799 |
| Southeast Tibet | 180,800 | 4,357 | 176,443 |
| Central Siberia | 160,840 | 64 | 160,776 |
| East Kun Lun | 161,219 | 3,212 | 158,007 |
| Hengduan Shan | 153,091 | 4,102 | 148,989 |
| North Scandinavia | 123,675 | 1,430 | 122,245 |

The Köppen comparison helps separate the map display from physical glacier coverage. Of 1,407 extra EF (ice-cap) predictions outside the scorer's Greenland and Antarctica boxes, 1,399 land on visible grounded ice and 948 are tundra in Beck. The [display rule](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/app/render_image.py#L914) assigns EF to the whole sampled cell at 10 m mean glacier depth. It can magnify marginal ice, yet 971 false positives have over 95% glacier coverage. The area estimates above use fractional cover. EF is a climate label and cannot by itself measure glacier area.

## Why the ice persists

Values below are weighted by modeled glacier area on terrestrial cells with matching [Beck 1991–2020 climate data](https://doi.org/10.6084/m9.figshare.21789074.v2). Paired columns give model / reference. The model peak is the maximum of the annual temperature cycle at terrain elevation. The reference uses the warmest monthly mean. The next column estimates the peak at the raised ice surface. The last column measures the area with zero recorded surface melt during the final 100 years.

| Region | Precipitation mm/yr | Annual mean °C | Summer peak °C | Ice peak °C | No surface melt |
|---|---:|---:|---:|---:|---:|
| Inner Tibet | 2,321 / 378 | −12.6 / −3.7 | 8.5 / 7.3 | −3.5 | 85% |
| Southeast Tibet | 2,798 / 702 | −9.9 / −1.4 | 8.4 / 8.6 | 2.1 | 40% |
| Arctic Canada | 629 / 232 | −14.4 / −16.4 | 0.0 / 4.4 | −5.6 | 92% |
| North Alaska | 665 / 294 | −12.3 / −9.1 | 2.6 / 10.9 | −2.5 | 84% |
| Central Siberia | 320 / 350 | −14.6 / −13.8 | 0.5 / 7.6 | −4.3 | 92% |
| North Scandinavia | 582 / 762 | −11.3 / −0.4 | 2.8 / 11.9 | −1.5 | 75% |

**Inner Tibet receives too much precipitation, and elevation protects the ice.** The initial climate already supplied 1,997 mm/yr across the eventual footprint. In the reference about 81% of precipitation there falls in months averaging above 1°C. The [snow calculation](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/app/hydroclimate/ice_sheet.py#L278) distributes precipitation uniformly through the year, so the cold part of the year receives a large share. A monthly mean cannot identify individual snow events. The timing bias is plausible but its size remains uncertain.

By year 3,200 ice averages 2,046 m thick. The ice surface is about 12°C colder than the terrain estimate after allowing for load deflection. This takes a summer peak near +8.5°C down to −3.5°C. Ice volume in Inner Tibet grew from 440,464 to 1,859,437 km³, and 445,466 km² of its final cover began ice-free. Separate [saved Earth runs](../issue1485/README.md#remaining-glacier-error) began with zero ice in Inner Tibet and settled at 878,186 and 877,218 km² there when measured with the same boundaries. The build and input differ, so these runs only show that inherited ice is unnecessary for similar expansion.

**The northern regions have too little summer warmth.** In Central Siberia the annual mean is within 1°C of the reference, yet the seasonal peak is 7.1°C low. Arctic Canada has a warmer annual mean than the reference but a colder summer. Both implicate the [seasonal temperature range](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/app/hydroclimate/biomes.py#L396). Northern Scandinavia has a cold annual mean as well. Siberia and Scandinavia both receive less precipitation than the reference. Reducing snowfall everywhere would miss that distinction.

## Where ice can start locally

Of the 3.89 million km² in the matched regions, 3.01 million km² began ice-free. For the subset that started dry, with no lake or ocean, the table compares annual snowfall with the [snow melt capacity](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/rust/src/climate.rs#L190) from the initial saved climate. The calculation uses the fraction of the year below 1°C and 4 mm of snow water equivalent per positive degree-day. It describes potential local survival under the saved forcing. The actual march also changes surface height and redistributes mass.

| Eventual glacier footprint on initially dry ground | Area km² | Area where snowfall exceeded melt capacity |
|---|---:|---:|
| Inner Tibet | 428,800 | 21% |
| Southeast Tibet | 164,674 | 17% |
| Arctic Canada | 369,491 | 61% |
| North Alaska | 193,387 | 39% |
| Central Siberia | 159,413 | 84% |
| North Scandinavia | 117,226 | 57% |

This is the strongest reason to examine spreading in Tibet alongside precipitation. Most new Tibetan ice occupies ground where the initial climate could melt the local snowfall. The [solver](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/app/hydroclimate/ice_sheet.py#L1) balances the volume of each connected body and shapes it with a plastic profile. One body contains all but about 210 km² of the modeled High Mountain Asia ice. In Arctic Canada, 755,833 km² (95%) shares a body with Greenland through marine nodes. Connectivity allows redistribution. It does not establish how much ice crossed any boundary or in which direction.

The most informative next measurement would separate local accumulation, melt, and redistribution as the Tibetan margin advances. In Siberia, compare the modeled seasonal range and positive degree-days with observations before changing melt rates. Both checks address [design principle 3](../../docs/design-principles.md#3-model-fast-processes-in-aggregate-over-long-steps), preserving the effects of seasonal thresholds and spatial variation on coarse grids. The saved states cannot assign causal shares to the climate, geometry and elevation feedback.

## Measurement details

The [regional measurements](regions.json) use first-order region numbers in `regions` and second-order codes in `subregions`. The two sets of polygons differ in coverage. Use `matched` for the overall comparison. The `Outside` climate summary includes the unassigned Canadian Arctic area where reference data exist.

- Used the existing ETOPO v2 run at `bb74b352`, seed 1, density 4. Terrain stayed fixed, sea level moved, hydrology stepped 100 years and climate refreshed every 1,000 years. Global glacier and lake stores first met the settlement criterion of at most 1% change and swing over 1,000 years after 3,200 years. Regional changes continued. The body centered on northern Alaska grew 4.1% by volume in the last century while the one in northern Scandinavia shrank 4.2%.
- Assigned 124,564 node centers to [GTN-G 2023 polygons](https://www.gtn-g.ch/data_catalogue_glacreg/) at each region level separately. Summed node area times saved fractional cover where ice is grounded. Excluded Greenland (05), Antarctic and subantarctic islands (19) and Antarctica (20). Compared with the [circa-2000 inventory](https://nsidc.org/data/nsidc-0770/versions/7) by summing its rounded subregion areas. Borders and small glaciers are approximate at roughly 65 km node spacing. The unassigned area lies at 69.5–74°N, 101.3–90.4°W. Global area times mean depth, converted to water equivalent, recovers 16.365 million km³.
- Used the settlement climate cache for the [terrain and seasonal forcing](https://github.com/adubey/mantle-bloom/blob/bb74b3520029f8b16f00debc9248c39154ba8990/backend/app/hydroclimate/erosion.py#L895). Estimated final ice-surface peaks with the solver's load adjustment and 7.5°C/km lapse rate. These are snapshot estimates. Surface melt comes directly from the saved ledger. The 1° monthly reference averages different terrain and omits some coastal cells. Climate comparisons exclude marine nodes, including grounded marine ice that contributes to the area totals.
- Matched the separate 160,000-point Köppen score to the nearest terrain node at the sampled Biome pixel center, using the 0.1° reference classes. Its geographic boxes differ from the inventory polygons.
- Input SHA-256 `c6d1eef6f54ae704292fc17e823aa1975eee9a51a870d3b21de8884463fb758a`. Settled SHA-256 `26a0ccce9197512bada849fe039ee565b44784e25444776715cd1b1e6c188d07`.
