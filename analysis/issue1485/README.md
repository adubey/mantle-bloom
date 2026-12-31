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
| 0, cooling only | 11.93 / 12.70 / 14.18 | 9.32 / 11.24 / 17.42 |
| G² = 0.190 | 8.87 / 11.85 / 14.18 | 5.79 / 9.16 / 17.42 |
| 2G/π = 0.278 | 7.06 / 11.42 / 14.18 | 4.27 / 8.48 / 17.42 |
| G = 0.436 | 3.15 / 10.49 / 14.18 | 1.47 / 7.39 / 17.42 |
| 0.5 | 1.50 / 10.09 / 14.18 | 0.46 / 6.95 / 17.42 |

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

## Why the land corrections need one another

Thickness and the 5 m filter use paired source elevations. A limit on
crustal thickness can lower a reconstructed summit, so subtracting model
bed from measured surface could create ice on bare terrain. Connectivity,
flotation and the 500 m limit use the bed the model actually solves on.
The builder
checks connectivity, keeps deep enclosed basins, and tests flotation
before handing off the inventory. Surface minus bed alone cannot identify
every shelf cavity. Initialization keeps the imported columns, including
bare terrain, without a zero-time plastic solve. It balances the shoreline
against the opening water budget. These corrections affect supplied ice.
A procedurally generated world still seeds mountain ice.

The import passes 2.957 million km³ in Greenland, 20.364 in Antarctica
and 188 km³ elsewhere. No ice is invented or shed during routing. Water
equivalent is 21.385 million km³. Sea level rises 1.895 m, leaving a
64.3 million m³ residual within a 4,096 million m³ tolerance. This shift
leaves 5,409 km³ ungrounded pending the next step. The tables exclude it.
The solver checks the shelf limit at its own closing shoreline, before
each water update. The probe separately records displaced ice after
that update in `ungrounded_km3`.

In the control, 3.616 of 3.675 million km³ of Antarctic surface loss in
the first century occurs on ocean nodes. The alternative covered-area
weighting puts first-century Greenland net export at 311,566 km³, within
0.2% of the 312,086 km³ rate estimate. The two estimates bracket a
sensitivity to the choice of weights, not a confidence interval.

### Successive 100-year experiments

All volumes below are physical million km³. The first loss column is
surface melt on ocean nodes in the first century. The last three are
grounded stocks at each arm's own settlement.

| Last change | Year | Wet melt | Calving, first century | Greenland | Antarctica | Other |
|---|---:|---:|---:|---:|---:|---:|
| Control, 3a1a4802 | 3500 | 4.063 | 0.005 | 1.603 | 7.683 | 4.349 |
| Inventory, 4ce12d15 | 3600 | 6.253 | 0.058 | 1.508 | 7.717 | 4.405 |
| Bed air, 084363f7 | 8600 | 0.162 | 5.515 | 4.102 | 18.249 | 27.347 |
| Exclude bare sea snow, 18b25cef | 9800 | 0.134 | 5.517 | 4.099 | 18.202 | 27.369 |
| Only already grounded, 61dfb12e | 11700 | 1.297 | 4.441 | 4.090 | 18.200 | 27.383 |
| Full ocean forcing at every front, 00db7826 | 3200 | 5.785 | 0.249 | 1.587 | 8.808 | 4.422 |
| Raw open fraction, fc8aafea | 24400 | 2.246 | 3.632 | 3.459 | 16.631 | 24.035 |
| Straight front, b02d3184 | 3100 | 3.704 | 2.282 | 1.762 | 12.044 | 4.837 |
| Paired source heights and water endpoint, f13395a0 | 3100 | 3.704 | 2.282 | 1.761 | 12.042 | 4.740 |

Preserving the opening stock mostly delays the loss. Replacing warm water
with cold air throughout the marine domain trades much of the initial
Antarctic melt for calving. Snowfall on bare sea in a glacier's prospective
domain was also entering its balance. Excluding that source reduces first
century accumulation from 1.552 to 1.351, but fails to stop the spread of
northern ice over the shallow shelf. Applying the correction only to existing
grounded ice delays this expansion. Using water forcing wherever even one
neighbor is open ocean swings too far in the opposite direction.

The [plan amendment](https://github.com/adubey/mantle-bloom/issues/1485#issuecomment-8246754060)
tests partial marine exposure between these limits. Intermediate commits
also span revisions to the display-only sea ice calculation. The grounded
solver never reads sea ice. Using the open fraction directly assumes
that a straight ice front facing the sea is only half exposed. That
left 12.838 million km² of ice outside the sheets and lowered sea level
to −50.45 m. The next test normalizes exposure by half the neighborhood
so a straight front gets full water forcing, an embayment gets less and
the interior gets none. This proxy depends on node spacing and geometry.
It approximates frontal loss through the existing melt calculation. It
does not introduce an independent calving or undercutting law.

Review caught two sampling errors. The capped summit case described
above did not materially affect this Earth’s opening stock. Where a wet
node samples a dry climate pixel, the final arm uses the ocean field
(the equilibrium ocean estimate in that pixel) for the water end of the
mixture. The previous version could interpolate toward cold air on a
mountain. Both final intervals were repeated with the corrected engine. A further
review found overlap between the cached Polar Sea Ice class and grounded
ice. The final paired records use the same updated wrapper in both trees
and correction 913a9480. Physical totals and the plotted maps are unchanged.

### Reproduction of the joint checks

The comparison verifies matching observation, probe and input hashes,
interval provenance and follow-up length. It tests exact equality of
node latitude, longitude, unloaded bed and accounting area at every
paired checkpoint. Run the following from the issue tree after both
arms finish. The maps need matplotlib as well as numpy and scipy.

```sh
backend/.venv/bin/python bin/debug/polar_compare.py "$DATA" "$OUT"
backend/.venv/bin/python bin/debug/polar_generated.py 42
backend/.venv/bin/python bin/debug/polar_restart.py "$OUT"
python bin/debug/polar_maps.py "$DATA" "$OUT"
cp "$OUT/control/100/settled.bloom" "$OUT/control.bloom"
cp "$OUT/fix/100/settled.bloom" "$OUT/experiment.bloom"
PYTHONPATH=backend backend/.venv/bin/python bin/debug/render_ab_maps.py \
  --control "$OUT/control.bloom" --experiment "$OUT/experiment.bloom" \
  --out "$OUT/ab_maps.png" --view plates --view temperature --width 650
```

`polar-{100,250}-{start,settled,later}.png` uses each run's own ice
classifications. Orange traces the filled ERA5 perennial contour, purple
the grounded BedMachine outline. Smoothing is only for the reference
lines. Colors show the nearest glacier node with any cover over the
climate grid. The change panel orders ice-free, short seasonal, long
seasonal, perennial then grounded. A higher class can reflect a change
of ice type. Use the area tables for fractional margins and volumes.
The additional renderer check `ab_maps.png` uses the new display code
on both saves. It checks geography and spatial changes in stored fields.
It cannot recover the old engine's sea ice.

## Joint results

Both intervals reduce perennial sea ice and retain more grounded ice.
Five of the six native sea-ice totals meet the ERA5 aims, but the
southern total hides a large **shortfall over observed ocean**. Only
Greenland area meets its land target.

| Metric (units) | Control (100 yr @ 3a1a4802) | Experiment (100 yr @ 913a9480) | Δ | Variability / Noise (250 yr C / E) | Gate / Target | Earth / Paper Ref | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| N perennial (M km²) | 12.30 | 6.93 | -5.37 | 12.30 / 6.92 | ±15% | ERA5 5.84–6.98 | `PASS` |
| N ≥ half year (M km²) | 15.16 | 11.03 | -4.14 | 15.16 / 11.00 | ±15% | ERA5 8.94–12.15 | `PASS` |
| N any season (M km²) | 23.25 | 13.64 | -9.62 | 23.25 / 13.60 | ±15% | ERA5 10.92–15.28 | `PASS` |
| S perennial (M km²) | 10.08 | 3.67 | -6.41 | 10.07 / 3.68 | ±15% | ERA5 3.03–3.80 | `PASS` |
| S ≥ half year (M km²) | 21.05 | 7.67 | -13.38 | 21.05 / 7.65 | ±15% | ERA5 12.79–14.50 | `FAIL` |
| S any season (M km²) | 40.98 | 16.34 | -24.65 | 40.99 / 16.30 | ±15% | ERA5 18.54–20.32 | `PASS` |
| Greenland area (M km²) | 1.60 | 1.63 | +0.03 | 1.62 / 1.73 | ±20% | BedMachine 1.804 | `PASS` |
| Greenland volume (M km³) | 1.60 | 1.76 | +0.16 | 1.66 / 1.92 | ±25% | BedMachine 2.990 | `FAIL` |
| Antarctica area (M km²) | 6.64 | 8.06 | +1.42 | 6.73 / 8.11 | ±20% | BedMachine 12.286 | `FAIL` |
| Antarctica volume (M km³) | 7.68 | 12.04 | +4.36 | 7.99 / 12.00 | ±25% | BedMachine 25.996 | `FAIL` |
| Other area (M km²) | 3.97 | 4.20 | +0.23 | 3.94 / 4.13 | ±35% | RGI7 0.483 | `FAIL` |

Status requires meeting the stated tolerance at both intervals. The
variation column gives paired 250-year results to show step sensitivity.
Deltas use unrounded numbers. No independent repeat measured noise.
Both intervals use the same inputs and model, so these tests show
numerical sensitivity and cannot estimate climate variability.

### Trajectories

Water is glacier water equivalent. Sheet and other entries pair grounded
area in million km² with physical volume in million km³. Native N and S
columns list perennial, at least half-year and any-season sea ice in million
km². Rows in each block show initialization, first step, settlement and
another millennium. [Control](control.json) and [correction](fix.json)
record the full-precision values.

| Run, yr | Year | Sea level, m | Water, M km³ | Greenland | Antarctica | Other | N ice | S ice |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Control 100 | 0 | 0.00 | 17.402 | 2.124 / 2.417 | 10.950 / 15.570 | 1.102 / 0.991 | 11.72 / 14.29 / 22.19 | 7.46 / 17.44 / 37.37 |
| Control 100 | 100 | 18.12 | 14.613 | 1.851 / 1.986 | 8.845 / 12.694 | 1.510 / 1.251 | 12.22 / 15.08 / 23.14 | 8.67 / 19.27 / 39.20 |
| Control 100 | 3500 | 20.97 | 12.504 | 1.595 / 1.603 | 6.640 / 7.683 | 3.974 / 4.349 | 12.30 / 15.16 / 23.25 | 10.08 / 21.05 / 40.98 |
| Control 100 | 4500 | 20.78 | 12.580 | 1.597 / 1.607 | 6.638 / 7.708 | 4.031 / 4.404 | 12.26 / 15.13 / 23.22 | 10.08 / 21.06 / 40.99 |
| Control 250 | 0 | 0.00 | 17.402 | 2.124 / 2.417 | 10.950 / 15.570 | 1.102 / 0.991 | 11.72 / 14.29 / 22.19 | 7.46 / 17.44 / 37.37 |
| Control 250 | 250 | 20.12 | 13.416 | 1.782 / 1.925 | 7.911 / 11.181 | 1.756 / 1.507 | 12.32 / 15.20 / 23.28 | 9.41 / 20.22 / 40.15 |
| Control 250 | 3250 | 20.22 | 12.818 | 1.619 / 1.661 | 6.727 / 7.989 | 3.942 / 4.328 | 12.30 / 15.16 / 23.25 | 10.07 / 21.05 / 40.99 |
| Control 250 | 4250 | 19.94 | 12.926 | 1.619 / 1.661 | 6.727 / 8.019 | 4.024 / 4.416 | 12.27 / 15.12 / 23.20 | 10.07 / 21.04 / 40.97 |
| Fix 100 | 0 | 1.89 | 21.385 | 1.910 / 2.957 | 10.221 / 20.358 | 0.009 / 0.000 | 7.14 / 11.33 / 13.83 | 2.98 / 6.42 / 14.60 |
| Fix 100 | 100 | 13.43 | 16.881 | 1.770 / 2.959 | 10.477 / 15.161 | 0.599 / 0.282 | 7.18 / 11.53 / 14.26 | 3.07 / 6.50 / 14.29 |
| Fix 100 | 3100 | 10.05 | 17.004 | 1.628 / 1.761 | 8.064 / 12.042 | 4.201 / 4.740 | 6.93 / 11.03 / 13.64 | 3.67 / 7.67 / 16.34 |
| Fix 100 | 4100 | 9.72 | 17.113 | 1.638 / 1.781 | 8.017 / 11.990 | 4.311 / 4.892 | 6.91 / 10.97 / 13.57 | 3.71 / 7.72 / 16.39 |
| Fix 250 | 0 | 1.89 | 21.385 | 1.910 / 2.957 | 10.221 / 20.358 | 0.009 / 0.000 | 7.14 / 11.33 / 13.83 | 2.98 / 6.42 / 14.60 |
| Fix 250 | 250 | 12.14 | 17.004 | 1.871 / 3.175 | 9.999 / 14.725 | 1.039 / 0.641 | 7.16 / 11.49 / 14.23 | 3.20 / 6.73 / 14.70 |
| Fix 250 | 3250 | 9.90 | 17.047 | 1.729 / 1.921 | 8.105 / 12.000 | 4.132 / 4.669 | 6.92 / 11.00 / 13.60 | 3.68 / 7.65 / 16.30 |
| Fix 250 | 4250 | 9.92 | 17.013 | 1.735 / 1.927 | 8.000 / 11.856 | 4.234 / 4.768 | 6.91 / 10.97 / 13.57 | 3.72 / 7.73 / 16.41 |

The two sheets gain 4.517 / 4.272 million km³ over their matched controls,
exceeding the preregistered +1. Greenland's 100 / 250 year volume deficits
are 41 / 36%, Antarctica's 54 / 54%. Antarctic area falls short by
34% in both. Over the extra millennium Greenland volume changes by
+1.1 / +0.3%, Antarctica by −0.4 / −1.2%, and the remaining glaciers
by +3.2 / +2.1%. The global 1% criterion does not imply regional equilibrium.

### Grounding and the saved climate

The native and shared area measurements always excluded grounded cells.
The cached biome used by Stats previously included them. In the control
the Polar Sea Ice class overlapped 2,322 / 2,321 grounded marine cells
at settlement, or 1.028 / 1.010 million km². The control and corrected
shorelines differ. In a separate check on the earlier corrected engine
at f13395a0 the overlap was 4,916 / 4,919 cells.

In the final correction the overlap and the mismatch with the diagnostic
half-year classification are both zero in **all eight** corrected snapshots.
The probe verifies that settlement and follow-up retain the same biome
IDs on reload. Grounding changes eligibility for sea ice while the cell
remains ocean for water accounting.

### Common ocean and seasonal extremes

The [paired comparison](paired.json) requires both model masks and the
ERA5 mask at each centre and removes observed grounded ice and shelves
as above. These are settled million km², in the same seasonal order.

| Chunk, yr | Side | Control | Corrected | ERA5 unfilled | ERA5 coast filled |
|---|---|---:|---:|---:|---:|
| 100 | north | 11.30 / 13.88 / 21.85 | 6.24 / 10.71 / 12.94 | 5.79 / 8.87 / 10.83 | 6.59 / 11.32 / 14.16 |
| 100 | south | 4.65 / 15.26 / 32.94 | 0.40 / 3.47 / 11.90 | 3.02 / 12.79 / 18.53 | 3.72 / 14.26 / 20.06 |
| 250 | north | 11.29 / 13.87 / 21.85 | 6.23 / 10.70 / 12.94 | 5.79 / 8.87 / 10.83 | 6.59 / 11.32 / 14.16 |
| 250 | south | 4.65 / 15.26 / 32.94 | 0.40 / 3.47 / 11.90 | 3.02 / 12.79 / 18.53 | 3.72 / 14.26 / 20.06 |

The northern improvement survives the common mask. The southern result
does not. The full southern model ocean includes high-latitude water where
observations show grounded ice and shelves. Removing those mismatches
and sampling at ERA5 centres reduces 3.67 to 0.40. That is 87% below the
shared lower bound and a larger absolute error than the control.
Half-year coverage is 40% below the native lower bound and 73% below
on the shared ocean. Even the winter union there is 36% low. The map
shows a nearly zonal seasonal boundary and persistent ice inside the
observed Antarctic outline. The simple seasonal calculation lacks ice drift
and current-driven redistribution of ice. Matching the native totals alone
does not establish a realistic Southern Ocean.

The [1990–2019 Sea Ice Index](../issue548/README.md#observed-reference)
monthly summer minimum and winter maximum are 5.66 / 15.07 north and
3.09 / 18.59 south. At 100 years the corrected native proxies differ
by +22% / −10% north and +19% / −12% south. At 250 years these differences
round to the same percentages. The perennial intersection and annual
union do not measure simultaneous monthly extents.

### Remaining glacier error

| Area, M km² | RGI7 | Control 100 | Corrected 100 | Control 250 | Corrected 250 |
|---|---:|---:|---:|---:|---:|
| North America | 0.247 | 1.265 | 1.508 | 1.230 | 1.520 |
| High Asia | 0.099 | 1.900 | 1.869 | 1.908 | 1.785 |
| Southern | 0.029 | 0.078 | 0.075 | 0.077 | 0.072 |
| Other | 0.108 | 0.731 | 0.749 | 0.726 | 0.755 |

These rough groups use the sheet exclusions above. North America takes
30°N and up from 170°W to 30°W (RGI 01–04), High Asia takes
25–50°N and 65–110°E (13–15), Southern is below 25°S (17–18).
The last row covers everything else. Boundaries differ from RGI polygons.
The total is 8.7 / 8.6 times the reference and worsens from control,
mostly in North America. High Asia alone covers over three times the
entire RGI target in both engines. The map also shows a gap inside
Greenland and ice spreading into the Canadian Arctic. A coarse plastic
profile can move mass across the regional divide and spread a single
accumulation zone over many cells. These results leave that error open.

### What changed the budgets

In the corrected opening climate, 0.691 million km² of eligible Antarctic
marine nodes are insulated interior. Using water temperature there would
warm them by 18.98 °C on average. The applied excess over bed air is zero.
Over 2.617 million km² of marine front, the correction reduces the excess
from 18.24 to 12.64 °C. At 100-year settlement 0.505 million km² of
interior avoids a 20.43 °C excess, while 1.179 million km² of front
retains 12.04 of 19.21 °C. These estimates use the saved climate.
The `forcing` records in each run describe the sampled field before
exposure weighting. Use `opening_marine` and `settled_marine` in the paired
comparison for the applied field.

The following global fluxes are cumulative physical million km³ from
initialization. Bare snowmelt never entered the glacier. The calving
column includes rejection at opening. Lake transfer adds less than 0.002
in each row. The 5 km thickness guard sheds zero in all Earth runs.

| Chunk | Through year | Accumulation | Bare snowmelt | Surface melt | Basal melt | Calving | Closing |
|---|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 1.258 | 1.406 | 3.884 | 0.004 | 2.282 | 18.408 |
| 250 | 250 | 3.211 | 3.475 | 7.918 | 0.010 | 0.059 | 18.543 |
| 100 | 3100 | 46.468 | 36.963 | 46.626 | 2.202 | 2.418 | 18.543 |
| 250 | 3250 | 49.026 | 38.995 | 51.559 | 2.074 | 0.124 | 18.590 |

The split between calving and melt is highly step-sensitive. Most of
that swing occurs on the first Antarctic solve. At 100 years the sheet
accumulates 0.887, releases 3.801 and calves 2.282. At 250 it accumulates
2.184, releases 7.760 and calves 0.059. A longer step allows more melt
before the plastic margin reaches the domain bound. Do not infer a stable
calving rate from the similar closing totals. Of the first discharge,
0.050 deep and 0.005 floating ice face rejection after the opening
shoreline update. Accumulated deep rejection through settlement is
0.150 / 0.097, flotation rejection 0.010 / 0.008.

Through year 3100, Antarctic accumulation of 25.721 falls short of
31.626 released and 2.416 calved. Of 30.205 surface melt, 29.381 occurs
on wet nodes. Greenland gains 4.779 and releases 3.657 but exports
2.317 (2.171 by covered area). At 250 years per step net export is 2.207
(2.197 by area). Other terrain receives that export as well as its own
snow. For the corrected solver the regional estimator removes the bare
marine contribution using the ocean mask at each substep. The control
keeps its historical weights. This refinement changes the 100-year
Greenland export estimate by only 36 km³ through settlement.
Both weightings use the actual solved accumulation and agree on the
direction of transfer.

Three approximations remain important. Dry-cell air blends in neighboring
SST even if those wet neighbors lie under grounded ice. The lapse audit
uses this same air, so it cannot detect that warming. At 100 years per
step only 0.824 million km³ of Antarctic surface melt occurs on dry nodes.
The frontal proxy uses annual water temperature even where the separate
sea-ice diagnostic is perennial. That can overstate melting on exposed
fronts and may help explain the remaining Antarctic deficit. Exposure
is fixed at the start of each hydrology step through all internal substeps.
A retreat can expose new ice that stays cold until the next step. The two
short intervals test this sensitivity only over their own range.

### Stability and generated world

The corrected engine also ran from the depleted control's 100-year
settlement. After 2,900 more years Greenland and Antarctica held
1.839 and 9.721 million km³, then 1.824 and 9.827 another millennium
later. Antarctic recovery is partial and its settled volume is 19% below
the fresh run. Starting inventory matters even with the same solver.

The largest absolute normalized ledger error in all four main trajectories
was below 5×10⁻¹⁶. All post-step water residuals stayed within solver
tolerance (maximum ratio 0.986). No deep marine ice survived solve closure.
Neither corrected settlement had floating ice pending rejection.
The final control took 27.0 s to build, then 73 / 54 s at peak RSS
2.54 / 1.19 GB. The correction took 30.5 s to build and 70 / 54 s
at 2.71 / 1.18 GB. Each first peak includes the build. Other simulations
and serial checks overlapped these timings. They do not measure a speedup.

[Robustness records](robustness.json) include the depleted run and seed 42.
The generated checks used 3a1a4802 and f13395a0, before the reporting-only
change to cached biome IDs.
Run the generated probe from each engine directory, passing the absolute
issue-tree script path. A live 10,000-year step with glacier march enabled
closed at 118.38 / 105.78 million km³ of physical ice for control / fix.
Both reached the thickness cap, shedding 17,124 / 17,484 km³, and both
logged lake overflow. Corrected peak deflection was 1,903 m with 937
lake and 1,350 river nodes. An earlier run at b02d3184 had a source
without a route to a margin. After correcting the water endpoint in dry
climate pixels, unresolved flow was zero in both engines. The probe
checks that the routing step preserves total water. Both inventories, land, ice and glacier
water ledgers passed, as did deep rejection, finite deflection and
glacier depth after reload. This single seed checks accounting and
compatibility only.

The renderer sheet shows changes above 8 RGB levels in 0.46% of plate
pixels and 1.79% of temperature pixels. Changes cluster around shorelines,
ice and high terrain. The polar diagnostic maps and raw checkpoint saves
stay with the local captures.
