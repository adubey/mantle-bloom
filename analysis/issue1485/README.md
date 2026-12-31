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

The table uses **observed, loaded** beds and control connectivity.
The threshold applies to the **unloaded** bed. With corrected opening
connectivity, 5.718 million km³ of Antarctic ice still lies below −500 m
on connected beds. Reversing the model's equilibrium load on each
grounded BedMachine sample reduces that estimate to **0.750 million km³**
(2.9% of observed volume on 0.429 million km²). For Greenland the
corresponding estimates are 641 and 130 km³. See `reference` and
`unloaded` within each sheet's records in [the fix](fix.json).
These are estimates of depth exposure. The true unloaded bed and
connectivity after rebound are unknown. Some samples marked grounded
can float by the model's density criterion. Those get zero rebound.

The 500 m rule still blocks ice spreading across the abyss. Of 1.533
million km² of observed Antarctic shelf, 0.462 million km² maps to
nodes with some corrected import. The reference excludes shelves.
Surface minus bed can span both floating ice and the cavity below, so
the model may count some of this as grounded. The area is a nearest-node
overlap, not a measurement of the excess volume.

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
2.47 / 1.18 / 1.16 GB respectively, alongside another replay. The rebuilds ran alongside other work. See the JSON records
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
bed from measured surface could create ice on bare terrain. Connectivity
and initial flotation use the reconstructed **loaded** bed. The builder
estimates the unloaded height under accepted ice and records the difference
as deflection. This gives the same initial elevation without a second
warming when the march solver recomputes the load. A connected bed at
−1,500 m carrying 3,500 m of ice would stand at −132.4 m in equilibrium
without that ice. It passes the unchanged 500 m test. With 1,750 m of
ice the same bed stays too deep. Enclosed depressions keep their ice.

For the inversion at sea level zero, multiply the loaded elevation by
3,250 kg/m³ above water or 2,250 below. Add 917 kg/m³ times the measured
ice thickness. Divide this support by 3,250 if positive. If negative,
divide by 2,250 in an inland basin or 1,250 on connected ocean, since
displaced seawater also reduces the net load. Floating ice cannot
supply rebound. The model assumes equilibrium without a time lag.

Of the raw Antarctic column, the corrected import drops 147 km³ at
≤5 m, 0.628 million km³ at flotation and 1.068 million km³ at the shelf
limit. No accepted load exceeded the crustal cap. The separate `deep`
and `shallow_rejected` totals group rejected columns by source elevation
only. The builder preserves 2.957 million km³ in Greenland, 25.630 in
Antarctica and 188 km³ elsewhere. No ice is invented or shed during
initial routing. Generated worlds still seed mountain ice.

Water equivalent is 26.214 million km³. Sea level rises 1.906 m, leaving
a −2,061 million m³ residual within a 4,096 million m³ tolerance. This shift
leaves 1,168 km³ ungrounded pending the next step. The tables exclude it.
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
| Record existing bed depression, 11d97459 | 15100 | 1.247 | 0.019 | 2.516 | 24.761 | 4.691 |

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
ice. That correction at 913a9480 left physical totals unchanged.
[Whole-change review](https://github.com/adubey/mantle-bloom/issues/1485#issuecomment-8259630494)
then identified the missing initial depression. Both intervals in both
arms were rerun with a common probe and corrected importer at 11d97459.

### Reproduction of the joint checks

The comparison verifies matching observation, probe and input hashes,
interval provenance and follow-up length. It tests exact equality of
node latitude, longitude, loaded elevation and accounting area at every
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
All three northern sea-ice measures meet the ERA5 aims. All three
southern measures undershoot them. Both sheets pass the volume test.
Antarctic area passes and Greenland area passes only at 100 years.
Glaciers elsewhere still cover far too much terrain.

| Metric (units) | Control (100 yr @ 3a1a4802) | Experiment (100 yr @ 11d97459) | Δ | Variability / Noise (250 yr C / E) | Gate / Target | Earth / Paper Ref | Status |
|---|---:|---:|---:|---:|---:|---:|---|
| N perennial (M km²) | 12.30 | 6.81 | -5.49 | 12.30 / 6.82 | ±15% | ERA5 5.84–6.98 | `PASS` |
| N ≥ half year (M km²) | 15.16 | 10.54 | -4.62 | 15.16 / 10.53 | ±15% | ERA5 8.94–12.15 | `PASS` |
| N any season (M km²) | 23.25 | 12.86 | -10.39 | 23.25 / 12.79 | ±15% | ERA5 10.92–15.28 | `PASS` |
| S perennial (M km²) | 10.08 | 2.04 | -8.04 | 10.07 / 1.99 | ±15% | ERA5 3.03–3.80 | `FAIL` |
| S perennial, shared (M km²) | 4.56 | 0.38 | -4.17 | 4.53 / 0.39 | ±15% | ERA5 3.02–3.64 (100 yr) | `FAIL` |
| S ≥ half year (M km²) | 21.05 | 4.90 | -16.15 | 21.05 / 4.79 | ±15% | ERA5 12.79–14.50 | `FAIL` |
| S any season (M km²) | 40.98 | 12.89 | -28.10 | 40.99 / 12.69 | ±15% | ERA5 18.54–20.32 | `FAIL` |
| Greenland area (M km²) | 1.60 | 2.01 | +0.42 | 1.62 / 2.19 | ±20% | BedMachine 1.804 | `FAIL` |
| Greenland volume (M km³) | 1.60 | 2.52 | +0.91 | 1.66 / 3.37 | ±25% | BedMachine 2.990 | `PASS` |
| Antarctica area (M km²) | 6.64 | 11.63 | +4.99 | 6.73 / 11.82 | ±20% | BedMachine 12.286 | `PASS` |
| Antarctica volume (M km³) | 7.68 | 24.76 | +17.08 | 7.99 / 24.84 | ±25% | BedMachine 25.996 | `PASS` |
| Other area (M km²) | 3.97 | 4.15 | +0.18 | 3.94 / 4.10 | ±35% | RGI7 0.483 | `FAIL` |

Status requires meeting the stated tolerance at both intervals.
The shared southern row uses each interval’s own reference bounds
listed below. The remaining sea-ice rows use native masks. The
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
| Fix 100 | 0 | 1.91 | 26.214 | 1.910 / 2.957 | 12.267 / 25.629 | 0.009 / 0.000 | 7.14 / 11.33 / 13.83 | 1.77 / 4.59 / 12.55 |
| Fix 100 | 100 | 0.30 | 26.219 | 1.874 / 2.927 | 11.958 / 25.324 | 0.664 / 0.341 | 7.13 / 11.26 / 13.74 | 1.94 / 4.75 / 12.63 |
| Fix 100 | 15100 | -9.74 | 29.314 | 2.011 / 2.516 | 11.629 / 24.761 | 4.154 / 4.691 | 6.81 / 10.54 / 12.86 | 2.04 / 4.90 / 12.89 |
| Fix 100 | 16100 | -9.81 | 29.379 | 2.009 / 2.514 | 11.731 / 24.834 | 4.155 / 4.689 | 6.81 / 10.52 / 12.84 | 2.01 / 4.86 / 12.81 |
| Fix 250 | 0 | 1.91 | 26.214 | 1.910 / 2.957 | 12.267 / 25.629 | 0.009 / 0.000 | 7.14 / 11.33 / 13.83 | 1.77 / 4.59 / 12.55 |
| Fix 250 | 250 | -1.44 | 26.631 | 1.997 / 3.146 | 11.843 / 25.190 | 1.099 / 0.705 | 7.12 / 11.23 / 13.70 | 1.96 / 4.79 / 12.72 |
| Fix 250 | 3500 | -11.68 | 30.097 | 2.192 / 3.370 | 11.819 / 24.838 | 4.098 / 4.612 | 6.82 / 10.53 / 12.79 | 1.99 / 4.79 / 12.69 |
| Fix 250 | 4500 | -12.18 | 30.258 | 2.206 / 3.376 | 11.757 / 24.920 | 4.183 / 4.701 | 6.81 / 10.49 / 12.73 | 2.00 / 4.82 / 12.75 |

The two sheets gain 17.990 / 18.559 million km³ over matched controls,
exceeding the preregistered +1. Greenland's volume differs from observed
by −16% / +13%. Area is 11% / 21.5% high, above tolerance at 250 years.
Antarctic volume and area both lie within 6% of their targets.
Greenland accounts for most of the difference between intervals.
The first solve exports similar amounts (0.177 / 0.185 million km³),
but accumulation before that redistribution is 0.151 / 0.385, so the
longer step already grows the sheet while the shorter one shrinks it.

The two runs reach the settlement criterion at very different ages.
In the shorter-step run the lake depth guard routes overflow repeatedly,
and ice swings from 30.996 to 31.652 million km³ between years 5000
and 6000. This exceeds the 1% limit. Both runs eventually pass without
relaxing the test. In the next millennium volume changes by −0.04% /
+0.16% in Greenland, +0.30% / +0.33% in Antarctica and −0.05% / +1.91%
elsewhere. This checks short-term drift, not long-term uniqueness.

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
| 100 | north | 10.86 / 13.39 / 21.21 | 6.15 / 10.36 / 12.48 | 5.78 / 8.80 / 10.75 | 6.47 / 10.81 / 13.58 |
| 100 | south | 4.56 / 15.06 / 32.71 | 0.38 / 3.39 / 11.68 | 3.02 / 12.77 / 18.51 | 3.64 / 14.07 / 19.86 |
| 250 | north | 10.83 / 13.35 / 21.14 | 6.16 / 10.35 / 12.34 | 5.78 / 8.79 / 10.74 | 6.46 / 10.75 / 13.51 |
| 250 | south | 4.53 / 15.02 / 32.67 | 0.39 / 3.36 / 11.65 | 3.02 / 12.78 / 18.52 | 3.61 / 14.03 / 19.83 |

The northern improvement survives the common mask. The southern result
does not. The full southern model ocean includes high-latitude water where
observations show grounded ice and shelves. Removing those mismatches
and sampling at ERA5 centres reduces 2.04 to 0.38. That is 87% below the
shared lower bound and a larger absolute error than the control.
Half-year coverage is 62% below the native lower bound and 73% below
on the shared ocean. Even the winter union there is 37% low. The map
shows a nearly zonal seasonal boundary and persistent ice inside the
observed Antarctic outline. The simple seasonal calculation lacks ice drift
and current-driven redistribution of ice. Matching the native totals alone
does not establish a realistic Southern Ocean.

The [1990–2019 Sea Ice Index](../issue548/README.md#observed-reference)
monthly summer minimum and winter maximum are 5.66 / 15.07 north and
3.09 / 18.59 south. Corrected native proxies at 100 years differ
by +20% / −15% north and −34% / −31% south. At 250 years the differences
are +21% / −15% and −36% / −32%. The perennial intersection and annual
union do not measure simultaneous monthly extents.

### Remaining glacier error

| Area, M km² | RGI7 | Control 100 | Corrected 100 | Control 250 | Corrected 250 |
|---|---:|---:|---:|---:|---:|
| North America | 0.247 | 1.265 | 1.527 | 1.230 | 1.513 |
| High Asia | 0.099 | 1.900 | 1.652 | 1.908 | 1.642 |
| Southern | 0.029 | 0.078 | 0.074 | 0.077 | 0.076 |
| Other | 0.108 | 0.731 | 0.902 | 0.726 | 0.867 |

These rough groups use the sheet exclusions above. North America takes
30°N and up from 170°W to 30°W (RGI 01–04), High Asia takes
25–50°N and 65–110°E (13–15), Southern is below 25°S (17–18).
The last row covers everything else. Boundaries differ from RGI polygons.
The total is 8.6 / 8.5 times the reference and worsens from control,
mostly in North America. High Asia alone covers over three times the
entire RGI target in both engines. The map also shows ice spreading
into the Canadian Arctic. A coarse plastic
profile can move mass across the regional divide and spread a single
accumulation zone over many cells. These results leave that error open.

### What changed the budgets

In the corrected opening climate, 3.404 million km² of eligible Antarctic
marine nodes are insulated interior. Using water temperature there would
warm them by 17.21 °C on average. The applied excess over bed air is zero.
Over 1.960 million km² of marine front, the correction reduces the excess
from 16.78 to 10.76 °C. At 100-year settlement 3.367 million km² of
interior avoids a 17.14 °C excess, while 1.608 million km² of front
retains 9.98 of 16.42 °C. These estimates use the saved climate.
The `forcing` records in each run describe the sampled field before
exposure weighting. Use `opening_marine` and `settled_marine` in the paired
comparison for the applied field.

The following global fluxes are cumulative physical million km³ from
initialization. Bare snowmelt never entered the glacier. The calving
column includes rejection at opening. Lake transfer adds less than 0.002
in each row. The 5 km thickness guard sheds zero in all Earth runs.

| Chunk | Through year | Accumulation | Bare snowmelt | Surface melt | Basal melt | Calving | Closing |
|---|---:|---:|---:|---:|---:|---:|---:|
| 100 | 100 | 1.361 | 1.404 | 1.332 | 0.004 | 0.019 | 28.592 |
| 250 | 250 | 3.491 | 3.467 | 3.008 | 0.011 | 0.019 | 29.041 |
| 100 | 15100 | 257.749 | 178.134 | 237.714 | 16.531 | 0.126 | 31.968 |
| 250 | 3500 | 57.175 | 42.487 | 50.049 | 2.868 | 0.024 | 32.821 |

The first Antarctic solve accumulates 0.984 / 2.451 and releases
1.272 / 2.872 through melt. Of that, 1.247 / 2.807 is surface melt
on wet nodes. Both runs calve 0.019 at opening, including 17,420 km³
on newly excluded deep beds and 1,168 km³ at flotation after the
sea-level update. Through settlement deep rejection stays at 17,420 km³
while flotation rejection reaches 18,410 / 1,168 km³. Compare these
cumulative totals with care given the different settlement times.

Through year 15100, Antarctic accumulation of 148.925 falls short of
149.745 released and 0.050 calved. Of 137.641 surface melt, 135.420 occurs
on wet nodes. Greenland gains 25.020 and releases 19.173 but exports
6.288 (5.751 by covered area). At 250 years per step through year 3500
net export is 1.990 (2.110 by area). Other terrain receives that export
as well as its own snow. For the corrected solver the regional estimator
removes the bare marine contribution using the ocean mask at each substep.
The control keeps its historical weights. Both weightings use the actual
solved accumulation and agree on the direction of transfer.

On bare terrain the rain and snow split uses the lapsed temperature
while evaporation and river losses use the cell value. This mismatch
can grow on steep slopes.

Dry-cell air blends in neighboring
SST even if those wet neighbors lie under grounded ice. The lapse audit
uses this same air, so it cannot detect that warming. At 100 years per
step only 2.221 million km³ of Antarctic surface melt occurs on dry nodes.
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
later. Antarctic recovery is partial and its settled volume is 61% below
the fresh run. The old control also lacks the opening ice deflection,
so this comparison cannot isolate the effect of initial mass.

The largest absolute normalized ledger error in all four main trajectories
was below 5×10⁻¹⁶. All post-step water residuals stayed within solver
tolerance (maximum ratio 0.999). No deep marine ice survived solve closure.
The 250-year settlement had 32.5 km³ floating after the water update,
excluded from the grounded totals and gone by the next checkpoint.
The 100-year settlement had none.
The final control took 25.9 s to build, then 68 / 51 s at peak RSS
2.93 / 1.21 GB. The correction took 24.7 s to build and 202 / 57 s
at 3.47 / 1.23 GB. Each first peak includes the build. Other simulations
overlapped these timings. The longer corrected run has more steps.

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

The renderer sheet shows changes above 8 RGB levels in 1.32% of plate
pixels and 4.90% of temperature pixels. Changes cluster around shorelines,
ice and high terrain. The polar diagnostic maps and raw checkpoint saves
stay with the local captures.
