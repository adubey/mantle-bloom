# Related work

Mantle-Bloom overlaps with three kinds of Earth-science software: climate models, plate
reconstruction tools and geodynamics codes. This page compares it with one widely used
example of each, so readers can judge what Mantle-Bloom can and cannot explain.

Mantle-Bloom evolves an invented or Earth-like planet's surface, with plates, climate,
water, ice and erosion acting on one another over geological time. It trades physical
detail in each part for coupling and interactive speed. Projects closer to it in purpose are
listed under [Similar tools](#similar-tools), with a closer look at
[World Orogen](#world-orogen).

| | [CESM](https://www.cesm.ucar.edu/) | [GPlates](https://www.gplates.org/) | [ASPECT](https://aspect.geodynamics.org/) | Mantle-Bloom |
|---|---|---|---|---|
| Question | How does climate respond to forcing? | Where were the plates in the past? | How do the mantle and lithosphere flow and deform? | How might a planet's surface evolve? |
| Method | Coupled fluid dynamics and thermodynamics | Kinematic reconstruction from supplied data | Finite-element solution of flow and heat | Plate force balance plus reduced climate and surface models |
| Plate motion | None; geography is an input | Input | Solved from the flow, or imposed at the surface | Solved from forces over a prescribed mantle flow |
| Main users | Climate researchers | Geoscientists, teachers, some world builders | Computational geodynamicists | Educators, students, world builders, enthusiasts |
| Typical hardware | Computing cluster | Desktop | Workstation or cluster | Browser, laptop or desktop |

## CESM

The Community Earth System Model, developed around NCAR, couples component models of the
atmosphere, ocean, sea ice, land, rivers and land ice. It solves temperature from the
planet's energy budget, so it can estimate the response to greenhouse gases. It runs for
years to millennia on a fixed geography. Deep-time studies run it as separate snapshots,
each with its own reconstructed geography.

Mantle-Bloom's [climate](simulation-model/climate.md) is much simpler. Temperature starts
from set baselines adjusted for sunlight, elevation and ice age, with no greenhouse-gas
input. Surface wind and moisture are solved for the two solstices, and ocean currents are
diagnostic. In exchange, the climate follows moving continents and feeds erosion, rivers,
lakes and ice, which in turn reshape the terrain.

Intermediate-complexity climate models such as PlaSim and ExoPlaSim sit between the two.

## GPlates

GPlates reconstructs and displays plate motion through time. The user supplies shapes such
as coastlines and plate boundaries, and rotation files giving each plate's position
relative to another plate at certain ages. Researchers build those from evidence such as
seafloor magnetic anomalies, palaeomagnetism and matching rocks.

GPlates interpolates rotations on the sphere, combines chains of relative motion, and
reassembles plate polygons at any age in the data. It derives velocities, and strain in
regions marked as deforming. It does not model forces, a mantle or rock strength, and does
not predict motion beyond the data. pyGPlates and GPlately give Python access.

GPlates is more faithful about Earth's past because it is anchored to data. Mantle-Bloom
can run forward on a world that has no data.

## ASPECT

ASPECT solves mantle convection and lithosphere deformation in two or three dimensions,
with temperature, composition and complex rock behaviour on an adaptive mesh. Users write
parameter files and can add physics as plugins. It can couple to the FastScape landscape
model, and can take GPlates velocities as a surface boundary condition.

Mantle-Bloom does not solve mantle flow. Its
[mantle](simulation-model/foundations.md#mantle-flow-mantlepy) is a set of fixed upwelling
and downwelling centres that sinking slabs do not change, so it cannot show how convection
reorganises or how a supercontinent's own insulation helps break it up.
[RFC 0023](../rfc/0023-slabs-and-persistent-boundaries.md) proposes slab-driven flow.

## Similar tools

These open-source projects are closer to Mantle-Bloom in purpose or audience. The
descriptions come from each project's own pages and have not been tested here. Licences and
activity were checked on GitHub in December 2026.

| Project | What it offers | Licence | Last push |
|---|---|---|---|
| [World Orogen](https://github.com/raguilar011095/planet_heightmap_generation) ([site](https://orogen.studio/)) | Browser tools for world builders: tectonic history, seasonal climate, rivers, lakes, ice, rocks and heightmap import | GPL-3.0 | 2026-11 |
| [WorldEngine](https://github.com/Mindwerks/worldengine) | World map generator using plate simulation, rain shadow and erosion | MIT | 2026-11 |
| [Demiurge](https://github.com/owenyuwono/demiurge) | Browser prototype in which plates drive uplift, erosion and climate | MIT | 2026-08 |
| [Tectonics.js](https://github.com/davidson16807/tectonics.js) | 3D plate tectonics in the browser | CC BY 4.0 | 2020-08 |
| [goSPL](https://github.com/Geodels/gospl) | Research model of global landscape and sediment evolution, driven by supplied tectonics and climate | GPL-3.0 | 2026-12 |
| [plate-tectonics](https://github.com/Mindwerks/plate-tectonics) | C++ plate simulation library with Python bindings, used by world generators | LGPL-3.0 | 2025-11 |
| [Geoplanetary Simulator](https://github.com/dahinojosa/geoplanetary-simulator) | Small command-line project coupling tectonics, climate, hydrology and biomes with a history simulator | MIT | 2026-12 |
| [Tectonic Explorer](https://tectonic-explorer.concord.org/) | Browser app for education from the Concord Consortium, used in its [plate tectonics module](https://learn.concord.org/resources/1405/plate-tectonics-module) for grades 5–12 and higher education. Subduction, uplift, erosion and crust thickness are set by rules, not a convection solver | App not stated; the module is CC BY-NC-ND 3.0 | Not found |

## World Orogen

World Orogen is the closest peer, covering a similar chain from plates to climate and water.
The two aim differently: World Orogen is geared toward world building, and Mantle-Bloom
toward science education, with world builders as a secondary audience. This comparison comes from reading World Orogen's design notes and main
source files (commit `ed466f9`); neither was run against the other.

| | World Orogen | Mantle-Bloom |
|---|---|---|
| Plate motion | Force balance with relative coefficients | Force balance, largely in physical units |
| Slabs | Trenches persist and pull harder as crust goes down | Pull is recomputed each step; [slab memory](../rfc/0023-slabs-and-persistent-boundaries.md) is off by default |
| Supercontinent cycle | Steered, with forced rifts and speed limits | No imposed cycle; plates that stay heavily overlapped are force-merged, and new UI worlds scale up mantle flow |
| Height | Mountain belts drawn from history profiles, with fixed wear times | Set by each cell's crust and mantle-lithosphere thickness |
| Temperature | Seasonal energy balance | Set baselines adjusted for sunlight, elevation and ice age |
| Ocean | Wind-driven gyres, upwelling and overturning that feed temperature | Diagnostic currents that carry sea temperature |
| Surface feedback | River and height records do not feed back into the history | Climate drives erosion, which changes crust thickness |

World Orogen's climate has more physics, and it reports its
[Köppen match against observations](https://github.com/raguilar011095/planet_heightmap_generation/blob/main/plans/CLIMATE_REBUILD_REPORT.md).
Mantle-Bloom couples terrain, tectonics and surface processes more closely.

## Licences

| Software | Code licence |
|---|---|
| Mantle-Bloom | [GPL-3.0](../LICENSE) |
| ASPECT | [GPL version 2 or later](https://github.com/geodynamics/aspect/blob/main/LICENSE) |
| GPlates | [GPL version 2](https://gplates.sourceforge.net/download.html) |
| CESM | [Mostly public domain, with listed components under their own terms](https://www.cesm.ucar.edu/models/cesm2/package_copyright.html) |

Data has its own terms. GPlates sample data is mostly
[CC BY, with listed exceptions](https://www.earthbyte.org/webdav/ftp/earthbyte/GPlates/SampleData/LICENSE.txt).
Check each dataset before redistributing it.

## Data sources

Mantle-Bloom's Earth data and comparisons use these sources.

| Source | Used for | Terms |
|---|---|---|
| Bird (2003), [PB2002](https://doi.org/10.1029/2001GC000252), via Hugo Ahlenius and Nordpil's [tectonicplates](https://github.com/fraxen/tectonicplates) | Ridge and trench positions (shipped) | [ODC-By 1.0](https://opendatacommons.org/licenses/by/1-0/); credit required |
| Argus, Gordon and DeMets (2011), NNR-MORVEL56, via [platemotion](https://pypi.org/project/platemotion) | Earth plate outlines and motion (shipped) | Package is MIT; cite the paper |
| [Natural Earth](https://www.naturalearthdata.com/) | Earth coastline (shipped) | Public domain |
| Bird's PB2002 files | Plate speed and boundary comparisons (downloaded) | Cite the paper |
| [NOAA ETOPO 2022](https://www.ncei.noaa.gov/products/etopo-global-relief-model) | Building a realistic Earth save (downloaded) | Cite NOAA |
| ERA5, via WeatherBench 2 | Climate comparisons (downloaded) | CC BY 4.0 |
