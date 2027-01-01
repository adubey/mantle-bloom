# 12. Limitations

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Maps and inspectors](maps-and-inspectors.md)

![Plumes view. Quiet on this imported Earth, because it carries no active plume heads.](../img/user-guide/plumes.png)

## What's left out

The first eleven pages follow rock and water through the planet. This page collects only what the model leaves out.

The model is a sketch of a planet, not the planet. It leaves out weather from day to day, so rain is a yearly average, not storms. Ice is settled into each step's climate, so marches shorter than a step do not show. Rivers keep to their downhill network and do not meander, flood sideways, or cut new channels across plains in the way real rivers do. Glaciers in the range world do not dig below their beds, so they leave no deep finger lakes.

Planet parameters are deliberately simple proxies: greenhouse is a grey optical depth rather than a composition or CO₂ model, star colour is a two-band blackbody split, surface pressure and gravity set a uniform [hydrostatic reference atmosphere](wind-and-rain.md#air-pressure-and-gravity) for wind and moisture, not a resolved one, and pressure also damps seasonal swings through a bounded proxy, [moons](making-and-tuning.md#moons-tides-and-wobble) drive wave erosion, an idealised equilibrium range and, above Earth's tide, a simple [vertical ocean mixing](oceans.md#tidal-mixing) proxy, and optional lunar coupling adjusts a single sinusoidal wobble. There is no orbital integration, precession or eccentricity. Radius and gravity scale geometry, areas/volumes, interior depths, explicit gravity terms and crust/mantle caps, and can be edited on a live world; rock strength and erosion coefficients stay Earth-calibrated.

Plates are treated as one shell of tiles, so some fine behaviour at boundaries is smoothed over. Old ocean crust gains its mantle layer as it cools by a simple rule rather than a full heat simulation. Sea ice is drawn smoothly on maps even where the stored edge is jagged.

None of this makes the model useless. It means you should trust its big patterns more than its small ones. A rain shadow in the right place is a real result. The exact year a particular valley floods is not.


## Data sources

Earth data and comparisons in this project come from these sources. Terms are each source's own; check them before redistributing data.

| Source | Used for | Terms |
|---|---|---|
| Bird (2003), PB2002, via Hugo Ahlenius and Nordpil's tectonicplates collection | Ridge and trench positions (shipped) | ODC-By 1.0; credit required |
| Argus, Gordon and DeMets (2011), NNR-MORVEL56, via the platemotion package | Earth plate outlines and motion (shipped) | Package is MIT; cite the paper |
| Natural Earth | Earth coastline (shipped) | Public domain |
| Bird's PB2002 files | Plate speed and boundary comparisons (downloaded) | Cite the paper |
| NOAA ETOPO 2022 | Building a realistic Earth save (downloaded) | Cite NOAA |
| ERA5, via WeatherBench 2 | Climate comparisons (downloaded) | CC BY 4.0 |
| [Beck et al. (2023), Köppen–Geiger maps and climate data](https://doi.org/10.6084/m9.figshare.21789074.v2) | [Earth climate classification test](biomes-resources-soil.md#how-closely-does-the-model-match-earths-climate), 1991–2020 | CC BY 4.0 |

## Related work

How this model compares with research climate models, plate reconstruction tools, and geodynamics codes is kept on its own page: [Related work](../related-work.md).

## The end of the tour

You now have the whole loop. Plates build the ground. Wind and rain weather it. Oceans move its heat. Rivers, lakes, and ice carry its crumbs downhill. The rock below floats, bends, and occasionally erupts. Accounts check that nothing was invented along the way. When a world surprises you, walk the loop in that order and the surprise usually names itself.

## Bibliography

Papers and projects cited in this guide. Paper entries link to the publisher's page for the paper.

- Beck, H. E., et al. (2023). High-resolution (1 km) Köppen-Geiger maps for 1901–2099 based on constrained CMIP6 projections. *Scientific Data*. [doi:10.1038/s41597-023-02549-6](https://doi.org/10.1038/s41597-023-02549-6)
- Braithwaite, R. J. (1995). Positive degree-day factors for ablation on the Greenland ice sheet. *Journal of Glaciology*. [doi:10.3189/S0022143000017846](https://doi.org/10.3189/S0022143000017846)
- Cook, S. J., et al. (2020). The empirical basis for modelling glacial erosion rates. *Nature Communications*. [doi:10.1038/s41467-020-14583-8](https://doi.org/10.1038/s41467-020-14583-8)
- Goelzer, H., et al. (2020). On calculating the sea-level contribution in marine ice-sheet models. *The Cryosphere*. [doi:10.5194/tc-14-833-2020](https://doi.org/10.5194/tc-14-833-2020)
- Herman, F., et al. (2015). Erosion by an Alpine glacier. *Science*. [doi:10.1126/science.aab2386](https://doi.org/10.1126/science.aab2386)
- Hock, R. (2003). Temperature index melt modelling in mountain areas. *Journal of Hydrology*. [doi:10.1016/S0022-1694(03)00257-9](https://doi.org/10.1016/S0022-1694(03)00257-9)
- Lambeck, K., et al. (2014). Sea level and global ice volumes from the Last Glacial Maximum to the Holocene. *PNAS*. [doi:10.1073/pnas.1411762111](https://doi.org/10.1073/pnas.1411762111)
- Peel, M. C., Finlayson, B. L., & McMahon, T. A. (2007). Updated world map of the Köppen-Geiger climate classification. *Hydrology and Earth System Sciences*. [doi:10.5194/hess-11-1633-2007](https://doi.org/10.5194/hess-11-1633-2007)
- Pollard, D., et al. (1990). Asynchronous coupling of ice-sheet and atmospheric forcing models. *Annals of Glaciology*. [doi:10.3189/S0260305500008685](https://doi.org/10.3189/S0260305500008685)
- Raymond, P. A., et al. (2012). Global river discharge and water temperature. *Biogeochemistry*. (Velocity relation used for river travel time.)
- [ASPECT](https://aspect.geodynamics.org/) — geodynamics code compared in Plates.
- [CESM](https://www.cesm.ucar.edu/) — research climate model compared in Wind and rain and Oceans.
- [GPlates](https://www.gplates.org/) — plate reconstruction tool compared in Plates.
- [World Orogen](https://github.com/raguilar011095/planet_heightmap_generation) and [WorldEngine](https://github.com/Mindwerks/worldengine) — world generators compared in Plates.
