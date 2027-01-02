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

**The closest sampled map came after 40 million years.** With the preset’s
built-in mantle flow switched on, land overlap with today’s Earth rose from
17.9% to 26.0%. By 200 million years all three runs were farther from
modern geography than the starting map.

We ran the same seed 6 world with its generated slabs and three choices
of background flow. Every 10 million years we checked 100,000 locations.
Overlap measures the area where both maps show land divided by the area
where either map shows land. Matching ocean earns no credit.

| Background mantle flow | Best overlap | Time to best sample | Overlap at 200 million years |
|---|---:|---:|---:|
| Off, as in the preset | 22.9% | 40 million years | 14.7% |
| Built-in flow switched on | **26.0%** | 40 million years | 11.6% |
| Fitted once to 15 modern destinations | 19.6% | 60 million years | 11.6% |

At the closest match, the northern Atlantic markers were 6,569 km apart,
close to their modern separation of 6,412 km. The southern pair stayed
just 861 km apart against a modern 6,342 km. The northern match alone
would give a misleading picture of breakup.

![Starting land and three outcomes after 200 million years. Teal shows shared land. Most of Eurasia and Africa is missing from all three outcomes.](data/pangaea.png)

The [experiment and measurements](../analysis/issue1191/pangaea.md) use
coarse plates, one-million-year steps and no climate updates. The
[Pangaea preset](../backend/app/real_plates.py) rearranges modern outlines
on a flat map. It leaves India at its modern coordinates and omits ancient
ocean plates. Even before stepping, most of the Eurasian interior is
underwater. These results describe this preset and its generated slabs.
They leave open what a dated starting map with reconstructed slabs and
rifts could do.

### What would a dated reconstruction add?

* **Show Earth's history.** Use the rotations and changing plate boundaries
  from a dated reconstruction at each time. The reconstruction supplies the
  route to the present.
* **Test breakup driven by forces.** Start from a dated slice near 200 million
  years ago, including the ocean plates, trench polarity, ocean-floor ages
  and weak continental margins. Release the plates and hold back the later
  rotations for scoring. First measure separation across the central Atlantic
  after 10 and 20 million years. Then check the order of South Atlantic
  opening and India's northward travel, and the distances between matching
  continental landmarks. Repeat with different plausible slab histories.
  Continually correcting the positions would turn this into a guided replay.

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
