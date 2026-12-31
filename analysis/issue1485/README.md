# Polar ice on ETOPO Earth (#1485)

## Preregistration

Compare detached control `3a1a4802` with the issue branch. Build NOAA ETOPO 2022
60″ seed 1, node and climate density 4, Earth composition at 400 ppm with no
ice ages. Use identical bed, geography, orbit and climate settings in both arms.
Advance only water on the fixed bed with normal shoreline updates, 100 and 250
year chunks and matching glacier step ceilings, damped climate refreshed each
1,000 years. Require ≤1% change and swing in both lake and glacier stores over
1,000 years (`settle.is_settled`, limit 30 kyr). Measure initialization, first
chunk, settlement and another 1,000 years at the same cadence. Report failures
and regional drift. Use input-matched diagnostic climates without feeding them
back. Probe the supplied seed 535129001 at 12.71 Myr and live generated seed 42.

* Charge one open-water cooling requirement per orbit, 120 days × positive
  transported SST excess above −1.8 °C, against unadvected atmospheric freezing
  degree-days. Compare cooling alone with an ocean-moderated summer if missing
  thaw dominates. Expect a several-million km² contraction in winter extent
  and smaller perennial contraction. Warming cannot increase ice. Compare
  perennial, half-year and any-season area in each hemisphere against #548 ERA5
  1990–2019 (15% concentration, both coastal treatments), allowing 15% beyond
  the nearest bound. Show native and shared ocean masks without grounded ice
  and observed shelves, and compare seasonal extremes with the Sea Ice Index.
* Separate import, seeding, zero-time reshaping and calving, precipitation,
  summer and basal melt, redistribution and shelf rejection. Expect preserving
  imported columns and correcting atmospheric forcing to retain at least
  1 million km³ more physical ice in the two sheets combined at settlement.
  Compare Greenland and Antarctica separately with BedMachine (grounded area
  ±20%, physical volume ±25%), and remaining area with RGI7 excluding regions
  05 and 19 (±35%). Use cell accounting area × fractional cover for area,
  mean depth × area for volume. Exclude floating shelves and lake ice.
* Preserve #1451 (no connected-ocean ice deeper than 500 m at solve closure),
  normalized ice and glacier-water ledger errors ≤1e−10 and the sea-level
  solver tolerance. Check generated-world water stores and old saves.

At fixed forcing expect numerical scatter below 0.1% for the same deterministic
inputs. Treat smaller differences as inconclusive pending replication. Report
interval spread separately from run noise and coastal mask sensitivity. Investigate
reversals and document every missed observational aim.

## Inputs and reproducibility

The Earth uses the two NOAA files from [build_earth_save.py](../../bin/debug/build_earth_save.py)
at native 60″ followed by the builder's 3×3 block average. Use the filenames in
that script. Store them and the following inputs under `$DATA`. SHA-256 hashes
are in [inputs.txt](inputs.txt). No source rasters or saves are in Git.

- `BedMachineAntarctica_v02.nc` from [this archive](https://zenodo.org/records/14134008).
  Morlighem, M. (2020), [MEaSUREs BedMachine Antarctica, Version 2](https://doi.org/10.5067/E1QL9HFQ7A8M),
  NASA NSIDC DAAC. Use bed, thickness and mask 2 for grounded ice. Mask 3
  identifies floating shelves. Exclude Lake Vostok. Sample every fifth 500 m
  centre in both dimensions.
- `Greenland.nc` from the [UPSY 1.2 km reduction of BedMachine Greenland v5](https://github.com/UPSY-group/data/blob/0aa0ded2d8330275f5227a279b7db74a52afd653/topography/Greenland/BedMachineGreenland_v5_1.2km.nc),
  [Morlighem et al.](https://doi.org/10.1002/2017GL074954). Sample every second
  centre. The reduction omits the categorical mask. Use positive surface, >5 m
  ice and flotation with the file's densities of 917 and 1,023 kg/m³. Smoothing
  can shift the boundary. Correct both products for polar stereographic area
  distortion. Nearest Earth nodes assign connectivity, so a deep reference bed
  can fall in an inland cell and an elevated reference bed in a wet cell.
- `rgi.csv` is the [RGI 7 regional summary](https://rgidata.org/user_guide/_downloads/2856bc99939906aba8b7aeab29b60d9a/RGI2000-v7.0-G-o2region-summary.csv).
  Exclude Greenland periphery and Antarctic islands (05 and 19), leaving
  482,825 km² summed over rounded entries. The model uses a strait-bounded
  Greenland polygon and all terrain south of 60°S. Peripheral islands and
  smoothed shorelines give a small domain mismatch.
- Under `era5/` copy the latitude, longitude and sea_ice_cover Zarr arrays
  from [#548's climatology](../issue548/era5_sea_ice_climatology.json) and
  land_sea_mask from its mask source, including each .zarray descriptor.
  [The preprocessing script](../../bin/debug/polar_observations.py) verifies
  the complete #548 statistics with and without coastal infill.
- The motivating generated save is seed 535129001, 12.71 Myr, SHA-256
  `7e439c3d343b82cc48379fe0bd0db7a625f1ef24e679a54b9aa13a8be7548fe6`.

Run the observation reader separately with numpy, scipy, pyproj, netCDF4 and
numcodecs. Run each engine command from its own tree with its own built extension.
Set `$ISSUE` to the issue checkout and use a fresh output directory per revision.

```sh
python "$ISSUE/bin/debug/polar_observations.py" "$DATA"
# In the detached control tree, then in the issue tree with ARM=fix
ARM=control
backend/.venv/bin/python "$ISSUE/bin/debug/probe_polar_ice.py" --data "$DATA" --out "$OUT" run --arm "$ARM" --interval 100
backend/.venv/bin/python "$ISSUE/bin/debug/probe_polar_ice.py" --data "$DATA" --out "$OUT" run --arm "$ARM" --interval 250
```

### What the 500 m limit costs

| Observed sheet | Grounded million km² | Million km³ | Below −500 m, connected million km³ | Below −500 m, inland million km³ |
|---|---:|---:|---:|---:|
| Greenland | 1.804 | 2.990 | 0.00056 | 0.00357 |
| Antarctica | 12.286 | 25.996 | 5.718 | 0.205 |

The connected deep Antarctic basins account for 22% of measured volume, almost
the entire 25% allowance. The cap protects generated worlds from spreading ice
across the abyss. Ice remaining on shallower terrain would have to make up any
further shortfall. Of 1.533 million km² of Antarctic shelf, 0.508 million km²
maps to nodes with some imported ice. This is potential contamination, since
surface minus bed spans both floating ice and the cavity under it.

### Control initialization

The raw Antarctic surface-minus-bed column sums to 27.326 million km³. The
importer's depth filter removes 6.984 million km³, including shelf cavities.
Across all regions 23.288 million km³ reaches initialization. The cold mountain
seed adds 0.464 million km³, including 0.462 on bare terrain. No column shrank
in seeding on this grid. The zero-year glacier call then calves 4.776 million
km³, only 0.060 from opening flotation rejection, with no 5 km thickness guard loss. Cells gain
3.314 and lose 8.090 million km³ in the reshaping. This leaves 18.977 million
km³ and a 4.945 million km³ water-equivalent inventory residual before the
first timed step. The inventory also changes from an elevation-only shoreline
to a connected one at bootstrap.

### Timed control

| Interval, yr | Settlement, yr | First surface melt | First snowfall entering ice | First basal melt | First calving | Settled Greenland | Settled Antarctica | Settled elsewhere |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 | 3,500 | 4.299 | 1.267 | 0.004 | 0.005 | 1.603 | 7.683 | 4.349 |
| 250 | 3,250 | 7.523 | 3.191 | 0.007 | 0.007 | 1.661 | 7.989 | 4.328 |

Volumes are million km³ physical ice. First-chunk flux columns are totals
over unequal durations (surface melt rates of 42,992 and 30,091 km³/yr). At 100 years Antarctic surface melt alone
is 3.675. Grounded marine beds there see a mean 18.87 °C excess over the model's
land-atmosphere estimate lapsed to bed, affecting 2.446 million km² of nodes.
A further 0.013 million km² floated at the updated shoreline and is excluded.
Only 0.009 million km² of Antarctic land maps to wet climate cells. The mean
absolute cell-to-bed correction on its remaining glaciated land is 0.036 °C.
The lapse term measures the difference from cell height (including the zero
clamp) to bed, not the correction through the ice thickness.
These are exposure diagnostics from a fresh checkpoint climate. They motivate
testing marine atmospheric forcing separately from coastal or lapse corrections.

Through year 3,500, starting from 18.977, accumulation adds 51.821, surface melt
removes 54.963, basal melt 2.108 and calving 0.091 (0.035 depth rejection and
0.007 flotation). Lake cap handoffs add 0.001 and the thickness guard removes
zero, leaving 13.636. Another 41.007 of bare snow melts before joining the ice.
Regional changes are −0.813, −7.887 and +3.359. In the first 100 years
Greenland gains 0.154 from snow and releases 0.271. Net export of 0.312
to the rest of the northern hemisphere explains the remaining deficit.
Antarctica has zero net export. Elsewhere, 0.302 of snow and 3.68 km³
of lake ice join the stock and 0.354 is released.

The regional budget uses every solved body's actual accumulation, apportioned
across a boundary by its local snowfall rates and final fractional cover.
That split is approximate where the root solver rescales a profile. Net import
is stock change minus accumulation and lake transfers plus releases and calving.
The probe checks regional inputs against the global ledger each step and
requires net transfers to sum to zero within 0.0001 km³. Summed node balance flux
measures internal throughput and counts repeated travel across cells. It is
not an additional loss. Both intervals close the post-step water inventory
within tolerance and normalized ice, land and glacier-water errors below 5e−16.
The live shoreline solve uses partial fill. An initial diagnostic call failed
before stepping because the grid builder was imported from the wrong module.
The first corrected control took 29 s to build and 70 / 46 s to run, peak RSS
2.47 / 1.18 / 1.16 GB respectively, alongside another replay. The final
rebuild ran alongside a replay and cohort evaluation. See the JSON records
for elapsed seconds and peak process RSS in bytes for the final intervals.

Settled native perennial, half-year and any-season sea ice (million km²) is
12.30 / 15.16 / 23.25 north and 10.08 / 21.05 / 40.98 south at 100 years.
All six are within 0.01 at 250 years. On the intersection with the ERA5 ocean
mask at 100 years, southern perennial coverage falls to 4.67 against 3.73
observed with coastal infill. The southern winter union is still 32.98 against 20.10 with infill.
A portion of the apparent southern excess therefore reflects where grounded
ice and shelves should be.

### Control regional checks

Each entry pairs grounded area (million km²) with volume (million km³). At both
intervals Greenland passes the area aim but misses volume, Antarctica misses
both, and the other glaciers exceed the RGI7 area by a factor of eight at
settlement. Those glaciers grow while the sheets shrink. A pooled change
would conceal this error. At 100 years per step the settled volume deficits
are 46% and 70% for Greenland and Antarctica. Changing the step to 250 years
adds 0.36 million km³ across the two sheets, about 4%, so compare like intervals.

| Interval | Checkpoint | Greenland | Antarctica | Elsewhere |
|---|---|---:|---:|---:|
| Observed | BedMachine and RGI | 1.804 / 2.990 | 12.286 / 25.996 | 0.483 / — |
| Both | Start | 2.124 / 2.417 | 10.950 / 15.570 | 1.102 / 0.991 |
| 100 | First | 1.851 / 1.986 | 8.845 / 12.694 | 1.510 / 1.251 |
| 100 | Settled | 1.595 / 1.603 | 6.640 / 7.683 | 3.974 / 4.349 |
| 100 | +1,000 | 1.597 / 1.607 | 6.638 / 7.708 | 4.031 / 4.404 |
| 250 | First | 1.782 / 1.925 | 7.911 / 11.181 | 1.756 / 1.507 |
| 250 | Settled | 1.619 / 1.661 | 6.727 / 7.989 | 3.942 / 4.328 |
| 250 | +1,000 | 1.619 / 1.661 | 6.727 / 8.019 | 4.024 / 4.416 |

Both sheet volumes change by less than 0.5% in the next millennium. Elsewhere
ice continues growing (1.3–2.0% by volume). Global settlement can hide that drift.

The shared ocean is the intersection of the ERA5 mask and wet model cells
without modeled grounding at ERA5 centres. It also excludes a centre within
half a sample diagonal (allowing 4% polar scale distortion) of a grounded or
floating BedMachine sample. Near the margin this is a centre test on a sparse
sample, not fractional shelf coverage. These 100-year settled results
are million km². Each row lists perennial / half-year / any-season.

| Hemisphere | Model | ERA5 unfilled | ERA5 coast filled |
|---|---:|---:|---:|
| North | 11.55 / 14.14 / 22.16 | 5.82 / 8.92 / 10.88 | 6.72 / 11.59 / 14.43 |
| South | 4.67 / 15.30 / 32.98 | 3.02 / 12.79 / 18.53 | 3.73 / 14.30 / 20.10 |

[Control records](control.json) include every checkpoint, both coastal treatments
and solver hashes. The first diagnostic pass used a pre-update shoreline for
checkpoint measurements. Both runs were repeated with the shoreline refreshed
on a copy. These replace the earlier measurements. The trajectories themselves
were unchanged. The final build assigns thin columns first, then deep ones.
Both replays check the builder revision, probe, Rust library, raster and start
hashes. To change any of them, use a fresh directory or rebuild with
`--build-only`. Settlement and follow-up saves carry the diagnostic climate.
The probe reloads each to check wet cells and SST against its paired grid.

## Separating ocean heat storage and thaw

Run on the **same** fresh climate in both calculations, before changing
land physics. The cooling charge alone removes most excess winter ice but
cannot remove enough perennial ice. In three near-polar rows the land-derived
air cycle supplies little or no summer melt. The table compares median
Stefan growth over wet cells with total summer and basal loss in metres,
and the positive degree-days contributing to the surface part.

| Latitude | Growth, cooling only / maritime | Cooling only, thaw / loss | Maritime summer, thaw / loss |
|---|---:|---:|---:|
| 70.25°N | 1.568 / 1.477 | 80.6 / 0.909 | 520.6 / 4.748 |
| 72.25°N | 1.865 / 1.721 | 6.1 / 0.259 | 377.1 / 3.496 |
| 76.25°N | 2.382 / 2.185 | 0 / 0.206 | 166.6 / 1.659 |

The cooling charge covers at most 120 days, limited by the days the
moderated cycle spends above the seawater freezing point. This bounds
recharging on short orbits and makes growth sensitive to summer warmth.
The summer estimate uses the unadvected water–air equilibrium difference.
Let G be the amplitude response of a 120-day first-order reservoir at the
orbital frequency. Applying the mean positive half-wave (2/π) times G to
the warm peak approximates open-water influence during thaw. The peak
increment cannot exceed the maritime seasonal swing, so a constant climate
keeps its constant temperature. The chosen weight is a model approximation
selected using this control. These comparisons are calibration evidence.
There is no independent held-out Earth in this study.

| Peak weight | North perennial / half / any | South perennial / half / any |
|---|---:|---:|
| 0, cooling only | 11.93 / 12.69 / 14.18 | 9.32 / 11.21 / 17.42 |
| G² = 0.190 | 8.87 / 11.87 / 14.18 | 5.79 / 9.18 / 17.42 |
| 2G/π = 0.278 | 7.06 / 11.44 / 14.18 | 4.27 / 8.50 / 17.42 |
| G = 0.436 | 3.15 / 10.53 / 14.18 | 1.47 / 7.46 / 17.42 |
| 0.5 | 1.50 / 10.12 / 14.18 | 0.46 / 7.01 / 17.42 |

Values are native million km² at the 100-year control settlement. Five of
six meet the proposed ERA5 limits at 2G/π. The southern half-year area falls
34% below the lower bound. A uniform melt-season rate ignores the delay
before the summer peak. Some cells whose water cools late also thaw quickly.
Changing peak heating alone does little to repair this miss.

```sh
PYTHONPATH=backend backend/.venv/bin/python bin/debug/polar_seasons.py "$OUT/control/100/settled-sea.npz"
# Run once per checkout with the same unmodified save
backend/.venv/bin/python "$ISSUE/bin/debug/polar_coast.py" "$ARCTIC"
```

### The motivating Arctic coast

The cached climate loaded in both engines. In the absence of a marked site,
use all 84 bare, lake-free nodes at least 60°N and 0–500 m above sea level
with open ocean among their eight nearest neighbours. Classify the nearest
such ocean node. Values weight the adjacent **land** by accounting area (km²).
Half-year overlaps the first two columns.

| Sampling | Perennial | Seasonal | Ice-free | At least half a year |
|---|---:|---:|---:|---:|
| Control smooth | 157,511 | 187,611 | 0 | 317,058 |
| Corrected smooth | 0 | 249,693 | 95,429 | 122,802 |
| Control nearest | 174,661 | 170,461 | 0 | 317,058 |
| Corrected nearest | 0 | 253,177 | 91,945 | 122,802 |

Globe and map perennial flags agree at the same nodes in both sampling
modes. Inspector state, fraction and biome agree at representative smooth
points. Nearest and smoothed SST need not classify the same marginal cell.
The 345,122 km² land sample and −378.61 m sea level are unchanged.
This is a read-only check. It cannot tell whether this particular world
would grow additional grounded ice after a long run.
