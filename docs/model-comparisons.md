# How closely does Mantle-Bloom match Earth?

A planet can have Earth's average plate speed while the Pacific moves the wrong
way. It can also have the right area of ice in the wrong places. The comparisons
below check **where** the model gets the answer right as well as global totals.
[Related work](related-work.md) explains how the other models work.

## Climate on modern Earth

The Biome view assigned the same Köppen–Geiger class as
[Beck et al. (2023)](https://doi.org/10.6084/m9.figshare.21789074.v2) at
**15,915 of 47,637** land locations on settled ETOPO Earth v2. A class distinguishes
climates such as tundra and ice cap. A broad group counts both as polar.

| Map | Exact class | Broad group |
|---|---:|---:|
| [ETOPO Earth v2 after 3,200 water years](data/etopo-v2-koppen.json) | 33.41% | 63.01% |
| [Original ETOPO 2022 Earth at year zero](../analysis/issue1191/README.md) | 24.4% | 47.7% |
| [World Orogen, author's report](https://github.com/raguilar011095/planet_heightmap_generation/blob/main/plans/CLIMATE_REBUILD_REPORT.md) | 48.1% | — |

The two Mantle-Bloom runs used different builds and starting worlds. Their difference
cannot tell us how much settling helped. Both sampled 160,000 equal-area locations,
merged As into Aw and counted ocean predictions on reference land as misses. World
Orogen used its own heightmap and tuned settings against the score. We have not
rerun it, so the table gives context for the size of the errors.

For example, the v2 run put ice caps on about 10% of reference land, close to
the map's 9%. Yet it found only 70% of the reference ice-cap locations. The
[Biome experiment](simulation-model/biomes-resources-soil.md#how-closely-does-the-model-match-earths-climate)
shows the map, the effect of coastlines and the limits of the rainfall calculation.

## Plate motion on modern Earth

[Bird's PB2002 plate model](../analysis/issue958/earth-plate-speed.json) gives a
mean speed of **3.76 cm/year** after removing the common rotation of the whole
shell. Holding the Pacific still gives **6.06 cm/year** for the same plates.
The new velocity test removes that common spin from each field.

An [earlier run with slab forces](../analysis/rfc0023/stage3-calibration.md)
reported a mean crust speed of **3.47 cm/year** after 50 million years on
the original ETOPO Earth. This shows the model can reach a plausible speed.
It leaves open whether it can send each plate in today's direction.

The planned [initial motion test](../analysis/issue1191/plate-method.md) compares
velocity arrows at the same 20,000 locations on the globe. It switches off
the flow fitted to modern plate motions, then compares an Earth with empty
slab stores to one with slabs at reconstructed trenches. It checks whether
the remaining error is as small as the difference between two reconstructions.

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

The [Pangaea preset](../backend/app/real_plates.py) moves modern outlines on a
flat map. India starts attached to Eurasia, and the preset leaves out the
ancient ocean plates. Its starting flow uses approximate directions. Even a
well-placed Atlantic rift cannot recreate India's journey from that starting
point.

There are two useful experiments.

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
