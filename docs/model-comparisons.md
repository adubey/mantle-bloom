# How closely does Mantle-Bloom match Earth?

A planet can have Earth's average plate speed while the Pacific moves the wrong
way. It can also have the right area of ice in the wrong places. The comparisons
below check **where** the model gets the answer right as well as global totals.
[Related work](related-work.md) explains how the other models work.

## Climate on modern Earth

On [settled ETOPO Earth v2](simulation-model/biomes-resources-soil.md#how-closely-does-the-model-match-earths-climate),
the Biome view matched the Köppen–Geiger class at **15,915 of 47,637 land
locations** on [Beck and colleagues’ 1991–2020 map](https://doi.org/10.6084/m9.figshare.21789074.v2).
An exact match distinguishes tundra from ice cap. A broad match counts both
as polar. The last column awards partial credit for similar warmth, moisture
and seasonality.

| Map | Exact class | Broad group | Share of possible credit |
|---|---:|---:|---:|
| [ETOPO Earth v2 after 3,200 years of water and ice movement](data/etopo-v2-koppen.json) | 33.41% | 63.01% | 75.09% |
| [Original ETOPO 2022 Earth at year zero](../analysis/issue1191/README.md) | 24.4% | 47.7% | 58.5% |
| [World Orogen, author's report](https://github.com/raguilar011095/planet_heightmap_generation/blob/main/plans/CLIMATE_REBUILD_REPORT.md) | 48.1% | — | — |

Both Mantle-Bloom runs sampled 160,000 points spread evenly over the globe,
merged As into Aw and counted ocean predictions on reference land as misses.
The v2 run showed ocean at 3,609 of those land locations. The two runs used different
builds and starting worlds, so their scores cannot isolate the effect of
settling. World Orogen used its own heightmap and tuned settings against
the score. We have not rerun it.

**Where the ice appears matters.** The v2 Biome view labelled 10.09% of
reference land as ice cap (EF), close to Beck’s 9.37%. Yet it found only
3,116 of the 4,462 reference ice-cap locations. A glacier or permanent lake
ice can give a whole cell the EF label.

The [glacier comparison](../analysis/exploration-etopo-v2-glacier-excess/README.md)
measured the fraction of each cell covered by grounded ice. In matching
inventory regions outside Greenland and Antarctica, the same run had
**8.06 times** the glacier area in the Randolph Glacier Inventory. High
Mountain Asia accounted for 52% of the excess. The climate score counts
locations, while the glacier comparison measures square kilometres.

## Plate motion on modern Earth

**The seeded slabs in ETOPO Earth v3 get much of the direction right but
produce only 43% of the mean speed.** The Pacific is the clearest example.
Its median direction error is just 7.7°, yet it moves at 1.20 cm/year
where the reconstruction gives 6.45. Africa moves slowly and mostly the
wrong way, with a median error of 138°.

We compared year-zero motion at 20,000 evenly spread locations with
[Merdith and colleagues’ reconstruction](https://zenodo.org/records/13635864)
over the last five million years. We removed the whole shell's rotation
from each field. Direction scores cover the 19,113 locations where the
reference moves at least 1 cm/year. A stationary prediction misses.

| Earth at year zero | Mean speed (cm/year) | Within 30° | Median angle error | Vector error (cm/year) |
|---|---:|---:|---:|---:|
| Merdith reference | 3.77 | 100% | 0° | 0 |
| v2 with its fitted flow | 2.46 | 31.9% | 44.1° | 3.43 |
| v3 settings with slabs removed | 0.00 | 0% | — | 4.45 |
| **v3 with seeded slabs** | **1.62** | **59.9%** | **21.7°** | **3.53** |
| v3 with v2 flow switched back on | 3.63 | 37.9% | 35.3° | 3.18 |
| **v3 with recalibrated flow** | **3.26** | **77.9%** | **11.5°** | **1.70** |

Vector error is the root mean square distance between the tips of the
predicted and reference arrows. It captures errors in speed and direction
together. Seeding slabs cuts it by **20.7%** compared with the empty
control. Both runs have the fitted background flow switched off. The
remaining error far exceeds the **0.09 cm/year** gap between Merdith and
[Müller and colleagues](https://zenodo.org/records/17142287). Those two
reconstructions share source data.

### Can mantle convection improve the fit?

Switching the old v2 flow back on gets the average speed close to Earth's,
but directional agreement falls from 59.9% to 37.9%. Refitting the strengths
of the same 91 convection centres with the slabs in place **cuts vector
error by 51.9%** relative to v3. Mean absolute speed error falls from
2.58 to 0.80 cm/year. No plate velocity is locked.

The Pacific speeds up from 1.20 to 5.57 cm/year. Africa’s median direction
error drops from 138° to 13°. Some regions lose ground. In North America
the share within 30° falls from 23.4% to 7.9%.

We used the same modern velocities to fit and score the flow. This measures
how well we can calibrate the starting world. The original v3 remains the
test of what the slabs can do without that help. The separate
[calibrated save](../analysis/issue1191/plates.md#calibrated-mantle-flow)
reproduced the fitted velocities on reload.

The [full comparison](../analysis/issue1191/plates.md#velocity-test) includes
a second check against NNR-MORVEL56, regional scores and the
[criteria fixed before scoring](../analysis/issue1191/plate-method.md).
These results test initial motion. They cannot tell us how long the plates
will keep moving this way.

## How different was Earth at breakup?

| [Merdith et al.](https://zenodo.org/records/13635864) | Trench length | Mid-ocean ridge length |
|---|---:|---:|
| Today | 61,298 km | 68,125 km |
| 200 million years ago | 60,815 km | 43,617 km |

The total length of trenches changed by less than 1% between these dates,
while the ridge system was 36% shorter at the earlier date. The size of
the disagreement between references matters too. PB2002 maps 51,309 km of
subduction today, nearly 10,000 km less than Merdith. The [source inventory](../analysis/issue1191/plates.md)
explains what each table counts.

## What can we put into an Earth save?

A reconstruction gives the position of a trench and, when its
[polarity is recorded](https://www.gplates.org/docs/pygplates/sample-code/pygplates_sample_intra-plate_strain_rates_at_subduction_zones),
which plate lies on top. Those are enough to choose places where the simulator
can start a slab. The shape, age and weight of the buried rock still matter.
All 41 modern subduction records in Merdith's recent boundary file give
polarity. Only 14 include a zone age.

For a teaching Earth, [USGS Slab2](https://doi.org/10.5066/F7PV6JNV) supplies
a separate check on depth and dip around active margins. It does not locate
every detached slab deep in the mantle.

Hotspots need another input. For example, a [published list of hotspot
locations](https://doi.org/10.1029/2006GC001409) could place a plume under
Hawaiʻi. The [plume model](../backend/app/plumes.py) also needs the event's
age, duration and magma supply. A mature hotspot should already be in its
long-lived tail stage. Starting a new plume head would simulate a fresh eruption
of the large volume associated with its arrival. For the
[melting lesson](https://github.com/adubey/mantle-bloom/issues/1317), check that
a cross section shows a dipping slab beneath an arc and that Hawaiʻi sits over
a separate active source.

## Could Pangaea split into today's continents?

**The Atlantic landmarks ended closer together than they started.**
After 200 million years, land overlap with modern Earth was **18.4%**.
That beats the old sketch's 14.7% endpoint but falls below the
reconstructed starting map's 19.7%.

| Time elapsed | Land overlap | North America to Iberia | South America to Africa |
|---|---:|---:|---:|
| Reconstructed start | 19.7% | 3,244 km | 1,437 km |
| 60 million years | 21.2% | 5,693 km | 1,437 km |
| 110 million years | **22.1%** | 5,285 km | 1,437 km |
| 200 million years | 18.4% | 2,643 km | 1,346 km |
| Modern Earth | 100% | 6,412 km | 6,342 km |

The distances are between inland landmarks. The northern pair spread apart
for 60 million years, then moved back together. The southern pair started
on the same plate. Even after they ended up on separate plates late in
the run, they never got more than 1,573 km apart at a checkpoint.
Across all 15 landmarks the mean distance from their modern locations
rose from 4,071 km to 7,399 km.

![The reconstructed start and the final map against modern Earth, with land overlap and Atlantic landmark distances over time.](data/pangaea200.png)

### What changed in the starting map?

The **Pangaea (200 Ma)** preset starts with the [Merdith et al. reconstruction](https://zenodo.org/records/13635864).
Filling the coastline polygons restored the missing continental interiors.
All 15 landmarks start on land, up from 11 in the old sketch. The new map
also places the ocean plates and tells the model where one plate dives
under another. The amount of slab already underground and the weakness of
the mapped rifts are estimates.

![The 12 reconstructed plates, trenches, rifts and the centres of the 46 contacts that received slabs.](data/pangaea200-start.png)

We let the plates move freely for 200 million years. The simulation used
no later plate positions or fitted mantle flow. Every 10 million years
we compared 100,000 locations with modern Earth. Overlap is the area where
both maps show land divided by the area where either map shows land.
Matching ocean earns no credit.

The [run and measurements](../analysis/issue1191/pangaea200.md) use seed 6,
a coarse grid, one-million-year steps and no climate updates. We changed
the map, plate boundaries, slabs and rifts together. A single run cannot
tell us how much each change contributed.

### Does a weaker South Atlantic margin keep the Atlantic opening?

**Work in progress.** With a weaker margin and tuned mantle flow, the
southern landmarks first appeared on separate plates after 20 million
years. In the control that took 170 million years. Both pairs then
spread too far and moved back together during the final 50 million years.

| Run | Best land overlap | Overlap at 200 million years | Northern separation at end | Southern separation at end |
|---|---:|---:|---:|---:|
| Reconstructed control | 22.1% | 18.4% | 2,643 km | 1,346 km |
| Weak margin and fitted flow | 32.7% | 18.1% | 11,095 km | 7,856 km |
| Modern Earth | 100% | 100% | 6,412 km | 6,342 km |

The fitted run looked closest to modern Earth after 120 million years.
Even a close match in distance can hide a large error in position.
At 100 million years the southern separation was within 64 km of today's,
but the African landmark had travelled to 80° S.

![Land overlap and landmark separation for the reconstructed control and the full-strength Atlantic experiment.](data/atlantic.png)

We projected a younger boundary onto the 200 Ma map and used the
control run to [tune one fixed mantle flow](data/atlantic-flow.png).
The simulator chose where to split the plate. The same seed, one-million-year
steps and coarse resolution apply to both runs. The
[experiment and continuation instructions](../analysis/issue1191/atlantic.md)
include a half-strength test that reached 80 million years. It has no
endpoint score yet.

### When did the continents diverge?

**Land overlap with GPlates fell below 50% after 30 million years in
both runs.** At the [170 Ma checkpoint](data/pangaea-ages/170.png),
overlap had dropped from 91.3% to 47.1% in the control and 46.6% in the
tuned Atlantic experiment. The tuned run's
best match to modern Earth came 120 million years into the run. At that
point Earth was [80 million years from the present](data/pangaea-ages/080.png).
Overlap with the reconstructed coastlines for that age was **18.0%**,
compared with 32.7% against today's map.

We followed seven inland sites per continent and three in India, which
we tracked separately from the rest of Asia. We flagged divergence when
the median distance to the corresponding GPlates positions reached
**1,000 km at two consecutive checkpoints**. The table gives the first
of those two ages in millions of years before today (Ma). Smaller errors
were already visible after 10 million years. At that point the mean error
across all 52 sites was 360 km in the control and 289 km in the tuned run.

| Region | First divergence, control | First divergence, tuned | Control error today | Tuned error today |
|---|---:|---:|---:|---:|
| North America | 170 Ma | 180 Ma | 5,670 km | 3,840 km |
| South America | 170 Ma | 170 Ma | 9,065 km | 1,929 km |
| Africa | 150 Ma | 160 Ma | 10,860 km | 7,596 km |
| Europe | 170 Ma | 170 Ma | 6,795 km | 7,148 km |
| Asia | 170 Ma | 170 Ma | 5,148 km | 5,927 km |
| India | 180 Ma | 170 Ma | 5,546 km | 5,860 km |
| Australia | 180 Ma | 170 Ma | 2,504 km | 3,349 km |
| Antarctica | 180 Ma | 170 Ma | 7,906 km | 5,784 km |

Tuning delayed the flag by 10 million years in Australia, Antarctica and
India. It brought it forward by the same amount in North America and
Africa. South America crossed at the same age in both runs despite the
earlier opening of the South Atlantic. Its sites still finished much closer
to their targets, with a median error of **1,929 km instead of 9,065 km**.

Every region stayed above 1,000 km once it crossed. The differences in
timing span at most one sampling interval. In Europe the tuned median
was only 1,002 km at 170 Ma.
The [site distances and alternative thresholds](../analysis/issue1191/ages.md)
show how the dates depend on the size of the error we count.

![Land overlap drops sharply in the first 40 million years. The regional heatmaps mark the first sustained 1,000 km errors in both runs.](data/pangaea-ages/history.png)

![At 80 Ma, both simulations put much of their land outside the reconstructed outlines. Orange marks extra land and blue marks missing land.](data/pangaea-ages/080.png)

#### Compare the maps at each age

Select an age to see both reconstructions and both simulations. The
[GPlates model from Merdith and colleagues](https://zenodo.org/records/13635864)
moves modern coastline shapes back in time. [Scotese and Wright’s
PaleoDEMs](https://www.earthbyte.org/paleodem-resource-scotese-and-wright-2018/)
estimate which land stood above sea level. The last column compares
the two reference maps with each other. At 200 Ma they overlap by just
54.7%, so the choice of reference matters.

| Earth age (map) | Elapsed Myr | GPlates control | GPlates tuned | PaleoDEM control | PaleoDEM tuned | Two references |
|---|---:|---:|---:|---:|---:|---:|
| [200 Ma](data/pangaea-ages/200.png) | 0 | 91.3% | 91.3% | 54.7% | 54.7% | 54.7% |
| [190 Ma](data/pangaea-ages/190.png) | 10 | 69.7% | 71.7% | 57.0% | 57.5% | 55.6% |
| [180 Ma](data/pangaea-ages/180.png) | 20 | 56.5% | 56.7% | 51.4% | 51.7% | 54.8% |
| [170 Ma](data/pangaea-ages/170.png) | 30 | 47.1% | 46.6% | 41.0% | 39.5% | 48.5% |
| [160 Ma](data/pangaea-ages/160.png) | 40 | 39.6% | 38.5% | 33.9% | 30.9% | 44.7% |
| [150 Ma](data/pangaea-ages/150.png) | 50 | 32.1% | 29.5% | 32.9% | 30.2% | 49.2% |
| [140 Ma](data/pangaea-ages/140.png) | 60 | 28.4% | 26.6% | 28.5% | 25.0% | 50.7% |
| [130 Ma](data/pangaea-ages/130.png) | 70 | 24.7% | 22.6% | 25.1% | 21.4% | 52.4% |
| [120 Ma](data/pangaea-ages/120.png) | 80 | 22.3% | 19.2% | 20.6% | 16.9% | 50.6% |
| [110 Ma](data/pangaea-ages/110.png) | 90 | 20.5% | 18.5% | 19.8% | 16.5% | 50.2% |
| [100 Ma](data/pangaea-ages/100.png) | 100 | 19.5% | 19.3% | 17.4% | 16.7% | 47.6% |
| [90 Ma](data/pangaea-ages/090.png) | 110 | 17.2% | 19.4% | 16.0% | 16.2% | 47.9% |
| [80 Ma](data/pangaea-ages/080.png) | 120 | 15.2% | 18.0% | 12.8% | 15.2% | 46.9% |
| [70 Ma](data/pangaea-ages/070.png) | 130 | 13.9% | 17.5% | 13.1% | 17.5% | 54.7% |
| [60 Ma](data/pangaea-ages/060.png) | 140 | 13.4% | 17.2% | 12.3% | 16.6% | 51.6% |
| [50 Ma](data/pangaea-ages/050.png) | 150 | 12.7% | 17.8% | 9.5% | 15.8% | 48.9% |
| [40 Ma](data/pangaea-ages/040.png) | 160 | 13.3% | 17.5% | 13.0% | 18.6% | 53.1% |
| [30 Ma](data/pangaea-ages/030.png) | 170 | 14.2% | 17.6% | 14.1% | 18.3% | 57.9% |
| [20 Ma](data/pangaea-ages/020.png) | 180 | 15.7% | 17.2% | 16.1% | 18.9% | 62.2% |
| [10 Ma](data/pangaea-ages/010.png) | 190 | 17.4% | 16.7% | 17.8% | 18.0% | 67.1% |
| [0 Ma](data/pangaea-ages/000.png) | 200 | 18.2% | 17.9% | 17.1% | 17.0% | 90.3% |

Both references favour the control from 170 to 100 Ma and the tuned run
from 90 to 20 Ma. The tuned run finishes slightly behind the control
against both references. We used the same seed 6 runs and one-million-year
steps as above. Here we weighted half-degree cells by area. The starting
terrain is coarser than the reference grid. The 0 Ma scores differ slightly
from the earlier comparison with Natural Earth at 100,000 points.

### Can a guided search follow GPlates for 50 million years?

**At 150 Ma the guided run put 52 inland sites an average of 234 km
from their reconstructed positions.** The matched control missed by
2,684 km. Land overlap more than doubled, from 33.6% to **68.4%**.
Keeping the 200 Ma GPlates outlines stationary would give 42.9% overlap
and a 1,773 km site error.

We started from the same seed 6 world and took one-million-year steps.
Every 10 million years we used the next GPlates positions to fit a new
mantle flow. We tried three combinations of flow, resistance to rifting
and slab pull from each surviving world. One option also deferred random
collision mergers. The two histories with the best combined scores for
site positions, motion, land and plate boundaries continued. The table
follows the eventual winner through all five intervals.

| Age | Control error | Fixed Atlantic error | Guided error | Control overlap | Fixed Atlantic overlap | Guided overlap |
|---|---:|---:|---:|---:|---:|---:|
| 190 Ma | 360 km | 289 km | 39 km | 69.6% | 71.7% | 80.8% |
| 180 Ma | 898 km | 759 km | 31 km | 56.7% | 56.7% | 77.3% |
| 170 Ma | 1,468 km | 1,364 km | 91 km | 47.1% | 46.6% | 74.2% |
| 160 Ma | 2,025 km | 1,960 km | 134 km | 40.6% | 38.5% | 72.5% |
| 150 Ma | 2,684 km | 2,703 km | 234 km | 33.6% | 29.5% | 68.4% |

![At 150 Ma the guided simulation keeps most of the continents near the reconstructed land. The control and fixed Atlantic flow have already moved them far apart.](data/pangaea-beam.png)

The winner used four times the starting rift capacity and a
quarter of the original slab pull fraction throughout. The solver chose
plate velocities. The two South Atlantic sites stayed 1,437 km apart,
as they did in GPlates. The northern pair ended 149 km too far apart.

**Did steering random decisions matter?** The winning path deferred
a merger of plates 2 and 4 twice. Replaying the same five fitted fields
and physical settings with ordinary draws let them merge after 24 million
years. Final overlap barely changed, to 68.1%, and mean site error was
233 km. The bigger difference was in the boundaries.

**Plate boundaries remain the largest visible mismatch.** The guided
world had 12 plates at 150 Ma, compared with 23 on the sampled GPlates
map. Boundary F1, which checks how much of each map's plate
edges lie within 3° of the other map's edges, was 40.3% with the
deferrals and 36.5% without them. All eight
regional median site errors stayed below 1,000 km. The separate
PaleoDEM dry-land map, which played no part in the search, gave 50.8%
overlap for the guided run and 33.3% for the control.

This is a calibration using future positions at every interval. The
fitted mantle flow reached 38.6 cm/year locally. We haven't established
whether these flows are realistic or how long the continents would stay
close without guidance.
We reran the control on the search build with the same checkpoint
reloads, so its numbers differ slightly from the older control above.
The [search record and replay instructions](../analysis/issue1191/beam.md)
include all 27 candidates and the five fitted fields on the winning path.

### Does guidance keep Pangaea on course through today?

**The guided run finished with 42.9% land overlap and a mean position
error of 990 km.** The matched control reached 22.5% and missed by
5,986 km. The search used the next GPlates map every 10 million years
throughout the full 200 million years. The simulator still chose plate
velocities. These results measure how closely we could fit a known
history on one seed.

| Present-day measure | Matched control | Fixed Atlantic flow | Guided search |
|---|---:|---:|---:|
| Land overlap with GPlates | 22.5% | 17.9% | **42.9%** |
| Land overlap with PaleoDEM | 21.4% | 17.0% | **42.0%** |
| Mean error across 52 sites | 5,986 km | 5,025 km | **990 km** |
| Last 10 million years’ velocity vector error | 5.69 cm/yr | 5.23 cm/yr | **2.88 cm/yr** |
| Plate boundary F1 within 3° | 35.9% | 30.5% | **39.1%** |

![The guided world recovers much more of the modern land map. The yellow South Atlantic markers finish close together on a large misplaced landmass.](data/pangaea-beam200.png)

**The North Atlantic opened, but the southern landmarks moved together.**
The North American and Iberian sites finished 7,242 km apart against 6,412 km in
GPlates. The northern transect crossed 3,621 km of submerged oceanic
crust. The South American and African sites finished just **531 km** apart against
**6,342 km**. Their transect crossed no submerged oceanic crust. These
measurements describe two pairs of inland sites. They cannot establish
the history of a whole basin.

The guided path stayed above 50% land overlap through 90 Ma and first
fell below it at 80 Ma. Only Africa and India crossed the sustained
1,000 km regional threshold, at 100 Ma and 60 Ma respectively. The
other six regions stayed below it. Plate geometry remained a problem.
The simulation finished with 95 plates versus 46 distinct plate IDs
on the sampled GPlates map.

![The guided search keeps site errors lower throughout the run. The southern separation diverges as the reference Atlantic opens. The heatmap marks sustained regional errors for Africa and India.](data/pangaea-beam200-history.png)

We retained both paths from the 50 Myr experiment and continued with
the same scoring rule. The eventual winner ranked second at three
checkpoints. One of 117 candidates failed a numerical solve twice and
received no score. The [full record and replay instructions](../analysis/issue1191/beam200.md)
include the alternatives and all 20 scored ages.

### Earlier runs with the sketch

The [original sketch experiment](../analysis/issue1191/pangaea.md) used
the same generated slabs for three choices of background mantle flow.
The sketch rearranged modern continental outlines on a flat map, left
India at its modern coordinates and omitted ancient ocean plates. All
three runs ended below their starting overlap of 17.9%.

| Background mantle flow | Best overlap | Time to best sample | Overlap at 200 million years |
|---|---:|---:|---:|
| Off, as in the old preset | 22.9% | 40 million years | 14.7% |
| Built-in flow switched on | **26.0%** | 40 million years | 11.6% |
| Fitted once to 15 modern destinations | 19.6% | 60 million years | 11.6% |

At the closest match, the northern Atlantic markers were 6,569 km apart,
close to their modern separation of 6,412 km. The southern pair stayed
just 861 km apart against a modern 6,342 km. The northern match alone
would give a misleading picture of breakup.

![Starting land and three outcomes after 200 million years. Teal shows shared land. Most of Eurasia and Africa is missing from all three outcomes.](data/pangaea.png)

## Which comparisons are still open?

[Li et al. (2022)](https://doi.org/10.6084/m9.figshare.19920662.v1) provide 55
CESM climate snapshots spanning 540 million years. The first check is how far
the present snapshot differs from ERA5 on a common grid. Then hold each
snapshot's terrain fixed and compare latitude patterns after subtracting the
global mean, spatial correlation, land rainfall by latitude and wind direction.
The simulations constrain global temperature. Surface skin temperature and
winds at 1,000 hPa also differ from near-surface air temperature and 10 m winds.

A separate test with [ASPECT](related-work.md#aspect) would compare flow
direction, reach and speed around the same sinking slab in two dimensions.
[Issue #1191](https://github.com/adubey/mantle-bloom/issues/1191) tracks both
comparisons. Neither has a score here.
