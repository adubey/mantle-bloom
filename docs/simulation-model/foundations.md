# Foundations and generation

[Back to the Simulation Model index](../simulation-model.md).

Mantle-Bloom stores terrain on cells that belong to plates. When a plate moves, its cells
move with it. A **cell** represents a small patch of the planet's surface, and a **plate** is
the connected region of crust that moves together in this model. The diagrams show the
curved cell mesh and the elevation carried by those cells. They are teaching schematics,
not output from a generated world.

![Conceptual oblique view of a plate's curved cell mesh beside an independently tiled neighbor.](../img/issue-514/plate-territory.svg)

*A plate carries its own surface cells. Neighboring plates can use different cell layouts,
so the model handles their meeting area as a moving boundary.*

![Conceptual oblique view of plate cells carrying lowlands and mountains.](../img/issue-514/plate-relief.svg)

*Elevation travels with the same cells as the plate. The vertical relief is exaggerated for
visibility.*

The terms **plate-local** and **world** name two coordinate frames: a plate-local position
stays fixed to its plate, while a world position describes where that point is on the shared
planet. This distinction lets ordinary plate motion preserve terrain without repeatedly
copying it onto a global grid.

**How to read this page:** a **lattice** is the regular pattern used to place cells; an
**adaptive mesh** makes some cells smaller where more detail is useful; a **frame** is the
rotation that places a plate's local coordinates onto the planet. **Generation** means
building a new world's starting plates and terrain. Those choices determine how the rest of
the simulation stores and moves its surface.

## Why not a grid

Mantle-Bloom does not store its simulated terrain on a single latitude-longitude grid. Such
a grid is easy to draw, but its cells become narrow near the poles and it would not move
with the plates. Pole cells need an artificial
full-clique patch to be mutually adjacent, falloff radii need a
[Dijkstra](https://en.wikipedia.org/wiki/Dijkstra%27s_algorithm) search weighted by real 3D
chord distance to correct for latitude-dependent cell size, and -- the significant one --
elevation/sediment carried by a rotating plate has to be resampled onto the fixed grid every
step via nearest-neighbor
[semi-Lagrangian](https://en.wikipedia.org/wiki/Semi-Lagrangian_scheme) backward-advection,
which doesn't conserve mass where a plate stretches or compresses.

Instead, each plate carries its terrain on its own
plate-local lattice of cells that rotates *exactly* with the plate (no resampling at all for
ordinary motion), and cells are only ever added or removed where a boundary actually creates
or destroys crust.

## Plate-local frames

Each plate has its own map coordinates that rotate with it. The model stores cells in those
coordinates, then uses the plate's orientation to place them on the planet. A point's local
coordinates stay the same when the plate moves; only its world position changes.

Each plate owns a rotation matrix `frame` (world = `frame @ local`, see
`geometry.plate_frame_from_seed`) defining its own local spherical coordinate system
`(phi, theta)`, with local `(phi=0, theta=0)` mapping to the plate's original seed point.
Terrain is stored as a sparse set of active cells (`PlateWithSparseQuadPatch`,
`sparse_quad_patch.py`) on an equiangular cube-sphere lattice laid out in that local frame:
six faces, each starting as an `n x n` grid whose cell edges are great-circle arcs, face 0
centred on the seed. The active surface is a sparse adaptive quadrilateral mesh: one node sits
at each leaf cell's centre, carrying every surface field (`surface_fields.SURFACE_FIELDS`)
for that cell's exact footprint. Refining a leaf replaces it with four children in a 2 x 2
arrangement; neighboring leaves are kept within one refinement level (2:1 balance).

**Conceptual diagram — each plate rotates its own cube-sphere lattice; overlaying those independently rotated lattices can create seams, overlaps and containment conflicts at plate boundaries.**

```mermaid
flowchart LR
    LA[Plate A local cube-sphere lattice] --> RA[Rotate with Plate A]
    LB[Plate B local cube-sphere lattice] --> RB[Rotate with Plate B]
    RA --> O[Overlay on the shared sphere]
    RB --> O
    O --> S[Boundary seams and double coverage]
    O --> C[Containment checks and cell deformation]
```

Each lattice stays internally aligned with its own plate. The seam appears only when the
independent cell sets are compared in world coordinates; boundary evolution reconciles those
sets rather than forcing both plates onto one shared grid.

- **Rotating a plate is exact.** Advancing `frame` by composing the incremental rotation
  from the plate's current Euler pole/rate ([Rodrigues'
  formula](https://en.wikipedia.org/wiki/Rodrigues%27_rotation_formula),
  `geometry.rotation_matrix_from_omega`) updates every node's world position automatically,
  with no interpolation and no lost material -- because ordinary rotation never resamples
  anything, there's no semi-Lagrangian resampling step to lose or duplicate mass in the
  first place.
- **Nearly uniform, and no pole singularity.** An equiangular cube-sphere cell's area varies
  by at most about 1.4x across a face, and `n` is chosen so cells are about
  `TARGET_LINE_SPACING_KM` (default 125 km) across -- avoiding the latitude distortion a
  fixed lat/lon grid has, where spacing narrows sharply toward the poles. A plate of any
  size, including one owning a pole, needs no special case. Every cell's area is exact, so
  area-weighted totals (crustal volume, land area) are exact too.
- **Territory is the cell set.** A plate owns exactly its active cells; boundary evolution
  (see below) adds or removes whole cells at the plate's edge, which is where irregular
  shapes should show up.

## Initial plate generation (`plates.py`)

World generation chooses a set of plate centers, divides the sphere into plate territories,
and gives those territories starting crust and elevation. The seed makes the random choices
repeatable: using the same seed and settings creates the same starting world.

When `num_plates` is omitted, the base plate count is drawn from the seed's own RNG stream
(`plates.MIN_AUTO_PLATES = 8` to `plates.MAX_AUTO_PLATES = 20`), so the world still tiles
itself the same deterministic way for a given seed without the caller having to pick a number.
In cratons-first random worlds, this count is the number of large/base plates before up to six
oceanic microplates are added; other generation modes use it as the total count. That many
*primary* seed points are scattered uniformly on the unit sphere (normalized Gaussian
samples), and each gets a plate-local frame built from its own seed
(`geometry.plate_frame_from_seed`).

A plate is not a single Voronoi cell, though: alongside the primaries,
`lithosphere_plate.build_plate_tiling` scatters `EXTRA_SITES_PER_PLATE = 2` extra sites per
plate and hands each one to a plate by Prim-style region growing (the still-unassigned site
angularly closest to any already-assigned site joins that site's plate). A plate's territory
is then the *union* of its own sites' Voronoi cells -- still a nearest-site lookup, so still
gap/overlap-free by construction, but the merged cells give lumpier, less convex outlines
than one-cell-per-plate did. `extra_sites_per_plate = 0` recovers the original tiling. Kept
modest deliberately: the more cells a plate fuses, the more concave its outline gets.

Three generation choices *are* user-facing -- the UI's "continental plates" and "initial
land" sliders, both 0 to 1 (percent in the UI), defaulting to
`DEFAULT_CONTINENTAL_FRACTION = 0.70` and `DEFAULT_LAND_FRACTION = 0.29`, plus a "point
density" choice (`NODE_DENSITY_CHOICES = (0.5, 1.0, 2.0, 4.0)`, see below).

- `continental_fraction`: on a [cratons-first](#cratons-first-layout-continent_layoutpy-plate_partitionpy) world, the
  continental share of the surface. Otherwise, when given, `round(continental_fraction * num_plates)` plates
  (`rng.choice`, without replacement) are made continental instead of the usual independent
  `CONTINENTAL_FRACTION = 0.4` coin flip per plate, and `num_plates` is bumped up if needed
  so there's still room for at least `MIN_OCEANIC_PLATES` of real ocean floor regardless of
  how high a fraction was requested.
- `land_fraction`: independently controls how much of the *whole sphere* -- not just of
  continental crust -- starts above sea level. This is a genuinely separate knob from
  `continental_fraction`, because continental crust from randomly-seeded Voronoi cells
  doesn't cover a *fixed* area fraction just because a *plate-count* fraction was requested
  (cells vary in size), and because not all continental crust needs to be dry land (compare
  real continental shelves). `_land_noise_threshold` does the work: a one-off whole-sphere
  sweep (independent of any plate's own lattice, at the coarser
  `LAND_FRACTION_SAMPLE_SPACING_KM = 150`, since this only needs to be a statistically
  representative sample) measures the *actual* continental area fraction, then finds the
  noise quantile that would put exactly the right sub-fraction of continental crust above
  sea level to hit the whole-sphere target (capped at 1.0 -- if there isn't enough
  continental area to reach the requested land fraction, every bit of it becomes land and
  that's as close as generation gets). Continental crust's elevation formula becomes
  `amp * (noise - threshold)` instead of the usual `BASE_CONTINENTAL_M + amp * noise` when a
  threshold is available; oceanic crust is untouched (its own base/amplitude make crossing
  sea level implausible regardless). Confirmed directly: at the defaults, measured land
  fraction across several seeds lands within about a percentage point of 29%.

The Random tab's Advanced setting **Keep land away from the poles** applies a single rigid
rotation after the starting relief and soil are settled, but before climate and atmosphere
bootstrap. It finds the pole axis with the greatest clearance from the initial land nodes and
rotates that axis to geographic north. When possible, both poles have 10° caps without initial
land (absolute latitude stays below 80°). If no axis can clear both caps, it samples candidate
axes and chooses the one with the fewest land nodes in the caps. The rotation moves plate
frames, plate angular velocities, mantle centers and pinned plate motions together;
plate-local terrain and material fields are unchanged. This preserves land area and every
pairwise surface distance. The setting defaults off and does not affect Human-made sketches or
Premade worlds.

Every starting cell gets a rock age that varies across its plate, read from the layout with no
random draw (#744, #747). Generation solves the first-step plate motions read-only and treats
oceanic cells at opening boundaries as ridges. Ocean then ages with spreading time, the distance
from its own plate's ridges over that plate's half-spreading rate, so a plate runs from zero at
its ridge toward its far margin. Measuring per plate is what makes age jump at a trench, where
two histories meet: one world-wide distance is continuous and ties converging contacts. A plate
with no ridge of its own reads the world's ridges at their median rate. Continental crust ages
with distance from cratons, or with depth inland on a world with none, giving old cores and
younger margins. Area-weighted rank maps each crust type onto a fixed distribution, so the
world's age shape is set while its pattern follows the layout. Ocean takes a triangular
distribution from 0 to 192.6 Myr with mode zero, giving the 64.2 Myr mean reported by
[Seton et al. (2020)](https://doi.org/10.1029/2020GC009214). Continental crust takes 33%
Archean, 43% Proterozoic and 24% Phanerozoic (the regional Laurentia split specified in #744),
uniform within each era. Distance is straight across the sphere. Newly formed crust keeps using its positive creation time.
`World.initial_rock_ages` records each plate's primary crust type and its youngest, mean and
oldest starting age, while `node_created_years` stores the ages as negative years. The `-1`
value remains reserved for old saves that predate age tracking.

Each plate's cells are populated by `PlateWithSparseQuadPatch.from_lattice`: sweep the plate's
whole cube-sphere lattice at `TARGET_LINE_SPACING_KM` resolution (or a finer one -- see
"Elevation point density" below), and for every candidate cell, keep it only if the
*nearest* site to its centre (`cKDTree` against all sites, primary and extra) is one this plate owns
-- the defining property of a spherical [Voronoi
diagram](https://en.wikipedia.org/wiki/Voronoi_diagram), computed directly rather than via
an explicit polygon-construction step. Every node ends up owned by exactly one plate, so the
initial tiling has no gaps and no overlaps *by construction* -- there's nothing to
separately verify. Kept nodes get a base elevation by crust type
(`BASE_CONTINENTAL_M = 200`, `BASE_OCEANIC_M = -3800`, continental overridden by
`land_fraction`'s threshold when given, see above) plus a smooth noise texture (`noise.py`,
a small sum of sinusoids with random frequency/phase -- not true gradient noise, just enough
texture to not look perfectly flat), swung by `CONTINENTAL_NOISE_AMPLITUDE_M`/
`OCEANIC_NOISE_AMPLITUDE_M` (2000/900, widened from an original, more timid 1200/500 so a
freshly generated world already shows real relief -- rolling hills and real ocean-basin depth
variation -- rather than a near-flat plain/seafloor waiting for tectonics to draw the first
contours). Confirmed directly across a couple of seeds: land elevation's own standard deviation
rose by roughly 50% (e.g. 306m -> 479m at one seed) and the deepest sampled ocean point got
several hundred meters deeper, without disturbing the land/sea split near sea level itself
(`BASE_CONTINENTAL_M`, or the `land_fraction`-derived threshold when one is given, is
untouched -- only how far the noise texture swings around whichever baseline is already used).

After all plates are assembled, `initial_terrain.apply_lowland_spherical_relief` adds one
world-seeded `SphereNoise` field to dry continental cells. Its three octaves use base
frequency 40, approximately 1000/500/250 km wavelengths on Earth. The signed field is
scaled by 225 m, smoothly fades in from sea level to 400 m elevation, stays at full strength
through 1.4 km, and fades to zero by 5 km. The coast taper and land-preserving lower bound
keep the initial coastline fixed; high mountains are unchanged. `back_elevation_gain_fields`
backs the perturbation with crustal thickness. This is a generation-time texture, not a
modeled tectonic process, and it does not change at later turns.

**Elevation point density.** The UI's "point density" choice (`node_density`, 4x default,
0.5x/1x/2x also available) scales `TARGET_LINE_SPACING_RAD` down via `plates.line_spacing_rad`
(halved at 4x -- node count for a fixed area scales with the *square* of resolution, so 4x the
nodes needs half the spacing, not a quarter; conversely 0.5x, the coarsest option, doubles the
spacing). Stored on `World.node_density`, set once at generation and
read for that world's entire life, not just at the moment it's generated: every later module
that builds new cells or derives a distance/count threshold from `TARGET_LINE_SPACING_RAD` --
the quad lattice size, `quad_tectonics.py`'s per-step advance/retreat thresholds (see [Plate
motion: shift and deform](tectonics.md#boundary-evolution)), `merge_split.py`'s plate-merge contact
distance, split-size floor, and defragmentation connect-radius / fragment-size floor -- calls
`line_spacing_rad(world.node_density)` (or scales its own reference constant by the same
ratio) instead of reading the bare module constant. Every distance-based threshold derived
from `TARGET_LINE_SPACING_RAD` scales linearly with the new spacing; every absolute
node-*count* constant tied to a fixed physical area (`merge_split.SPLIT_MIN_NODES`, etc.)
scales with `node_density` directly, not its square root, since it's already an area -- see
each constant's own comment for the exact reasoning. Genuine fixed physical distances
unrelated to sampling resolution (e.g. a real ~400km-wide collision belt) are deliberately
*not* scaled -- only thresholds explicitly defined as multiples of `TARGET_LINE_SPACING_RAD`
are. 4x density comes with a real, continuous performance cost, not just a one-time
generation cost -- several times slower per step -- which the UI surfaces as a short note when
4x is selected.

### Cratons-first layout (`continent_layout.py`, `plate_partition.py`)

Random worlds start by placing ancient continental cores, then build continents around them
and place plate boundaries. A **craton** is a long-lived, strong part of a continent's deep
foundation. This is the default ([RFC 0009](../../rfc/0009-craton-mosaic.md), #462;
`continent_layout.CRATONS_FIRST_DEFAULT = True`). Pass `cratons_first=False` to
`generate_plates`, `world.generate_world`, or `POST /worlds/{world_id}/generate` to select
the plate-first layout. The Generate World dialog exposes this choice in Advanced settings.
Sketch and premade worlds keep plates first, since their geography comes from a drawing or
data.

`lithosphere_plate.cratons_first_layout` builds the layout before any plate exists, on a
whole-sphere cell lattice at the world's node spacing (`layout_lattice.lattice`). Steps 1-3
are `continent_layout.build_geography`; the relief fields are drawn next and give the land
mask (continental crust whose relief sample clears the land threshold); steps 4-5 are
`plate_partition.partition_plates`, which reads that mask:

1. **Continents.** 6-10 centres (`CONTINENT_COUNT_RANGE`), Poisson-disc sampled
   `CONTINENT_SPACING_KM = 4000` apart. The production layout enforces a 300 km minimum gap
   while margins grow for half of the undirected nearest-neighbour pairs of centres. The
   selected pairs are sampled without replacement from a per-world deterministic seed.
   `continental_fraction` is a share of the surface here, clamped to 0.05-0.9 and defaulting
   to `plates.CONTINENTAL_AREA_FRACTION = 0.5`; a Dirichlet draw
   (`CONTINENT_SIZE_CONCENTRATION = 12`) splits that area between continents.
2. **Cratons.** Nuclei chain out from each continent's centre. Each new nucleus starts a new
   craton with probability `CRATON_CLUSTER_CONCENTRATION / (that + n)` (2, n the continent's
   nuclei so far); otherwise it joins an existing craton below `CRATON_MAX_AREA_KM2` (18 M km²),
   chosen in proportion to its nuclei, 0.8-1.3 of that craton's reach from one of its nuclei
   (`NUCLEUS_JOIN_STEP_RANGE`), so the disks overlap into one composite craton (a Chinese
   restaurant process, #470). Each craton draws a size scale from `CRATON_SIZE_SCALE_RANGE`
   (0.5-1) and reaches its scale times `CRATON_CORE_RADIUS_KM = 1000` from its nuclei, the
   distance perturbed by up to `CRATON_CORE_OUTLINE_NOISE_KM`, nearest nucleus winning. A new
   craton is placed `CRATON_CORE_SPACING_KM = 1500` times the two cratons' mean scale from
   other cratons' nuclei, growing outward from the assembly's edge. Points within
   `CRATON_BELT_WIDTH_KM / 2` (200 km) of the line halfway between two cratons are left out,
   so cratons are at least 400 km apart. Nuclei are added until the cratons can cover
   `CRATON_SHARE_OF_CONTINENT = 0.4` of the continent (at least two cratons when that share
   exceeds one 1,000 km disk; scales grow together if the continent runs out of room), then the
   radius is trimmed to hit the share. A continent smaller than one disk (about 3.1 M km²)
   gets no craton.
3. **Belts and margins.** Belt is each continent's non-craton points in the closure of its
   cratons (dilated, then eroded, by `BELT_CLOSURE_KM = 800`, over the whole sphere), or in the
   lens between two of them (distances to the two nearest summing to at most
   `BELT_LENS_BELT_WIDTHS = 2` belt widths), so the whole gap between neighbouring cratons is
   belt. The continent contains its cratons and belts, then grows from them until it reaches
   its area, in order of growth time: distance to the cratons plus
   `CONTINENT_CENTRE_PULL = 1` times the distance to the continent's centre, over a growth
   speed `exp(CONTINENT_GROWTH_SPEED_SIGMA × noise)` that varies smoothly at continent scale,
   plus outline noise. Cratons on a continent's far side, or where it grows slowly, end up near
   its coast. Continental points that aren't craton or belt are margin.
4. **Plates.** Sample 200 point sites without replacement from non-core lattice cells, weighted
   by cell area, so their distribution is uniform over the available surface. The first
   `num_plates` sites are plate roots; each remaining point and each craton polygon inherits
   the nearest root's label. Every craton core is also a polygon seed: all lattice cells in
   that core participate in nearest-seed distance, so the seed is the whole polygon rather
   than its centre. Each lattice cell takes the label of its nearest point or core-polygon
   seed. This keeps the requested plate count while allowing several cratons to seed one
   plate and point seeds to shape oceanic territory. Seed placements are redrawn if a plate
   is disconnected or below `merge_split.SPLIT_MIN_NODES * node_density` cells. Of
   `PARTITION_CANDIDATES = 8` valid draws, the one with the lowest `J` (below) is kept. If all
   50 draws are invalid, retry on the same geography with one fewer plate, down to 9 plates
   (#774). If the original count is
   already 9 or fewer, it is tried once without increasing it. Generation fails if the
   lowest count tried has no valid partition.
5. **Boundary refinement.** A boundary point moves to an adjacent plate while that lowers
   `J`, the summed length of plate-crossing links times the mean `PLATE_COST_*` of their two
   ends (ocean 0, belt 1, margin and core 3), plus `PLATE_COST_LAND_LINK = 10` per unit
   length where both ends are land. Each plate stays within 75-125% of its
   starting area and above the cell floor, cores never move, and a move must pass a
   simple-point check: the point's same-plate edge neighbours stay connected through its
   1-ring. Sweeps run in node order until one lowers nothing, or 20.

The land cost acts mainly through the choice between candidate partitions: refinement alone
stops at a local minimum, since a straight boundary across a continent's interior can't
move off it one cell at a time.

After refinement, up to six connected oceanic margin patches are carved from existing plates,
with target areas 0.65-0.9 million km². Each patch starts at an oceanic plate boundary; patch
sites are at least 1,200 km apart, and each patch leaves its host above the plate node floor.
This adds a small-plate tail to the generated oceanic plate population. Refinement metrics
describe the partition immediately before this carving.

`lithosphere_plate._generate_cratons_first` then builds each plate from the points labelled
with it (`PlateWithSparseQuadPatch.from_lattice`, a cell joining the plate of its nearest
lattice point). A plate's nominal `crust_type` is the type of most of its area, and its
other-type cells carry an explicit `crust_type_code`. Hc, Hm and relief come from each cell's
own type, and `land_fraction`'s noise threshold is taken over the continental mask
(`plates.land_noise_threshold_for_mask`). After the bathymetry pass, every core column is
raised to at least `cratons.CRATON_HOST_MIN_HC_M` and seeded as craton
([cratons](tectonics.md#cratons)). The layout measures over 40 seeds are in
[analysis/issue462](../../analysis/issue462/README.md).

For cratons-first worlds, `world.generate_world` solves all plates together with
`torque.solve_plates_quasistatic` for their first-step angular velocities without applying
the rotation. `initial_terrain.apply_predicted_orogens` finds above-sea-level continental
contacts that are converging, selects a relatively straight section up to 1,000 km long, then
places a short ridge on the less-cratonic plate (sections with more than 100 km RMS bend are
skipped). Its line is shifted inward by a half-normal
offset (90 km standard deviation, capped at 200 km) and rotated 2-10 degrees. Relief falls
off across a 65 km Gaussian width, peaks at up to 3.2 km, and is backed by crustal thickening;
stronger craton roots suppress the peak. This is a generation-time geometric approximation,
not a model of the evolving orogen. It follows design principle 7 by concentrating initial
shortening relief in weaker crust while keeping ridges available for later river and glacier
erosion. Generation keeps the plates at their original positions and elapsed time at zero.
After the atmosphere bootstrap,
`initial_terrain.initialize_river_channels` computes climate and one zero-duration hydrology
routing pass; it persists channels on routed river nodes, with depth scaled from 20 to 120 m
by discharge. The pass gives depression breaching and basin filling a drainage history of
`INITIAL_DRAINAGE_HISTORY_YEARS` (1 Myr, `compute_hydrology`'s `history_years`), since the
generated terrain stands for a history it never ran: with no time to carve or fill, every pit
ended a river (#218). Ice and every other rate still see a zero-length step. The breach
notches it cuts persist in `breach_notch_depth_m`, as a step's do. Its initial river mask and channel fields omit routes that stay within 10 degrees
of straight for more than 400 km. Cold land above 2,500 m receives a 150 m initial ice cap,
leaving the rest of the relief available to later erosion. This generation-only initialization
is implemented in `initial_terrain.py` (#477).

### Relief from a synthetic tectonic history (`synthetic_relief.py`)

A synthetic tectonic history gives the starting landscape traces of processes such as
mountain building, rifting, and sediment filling. It is a generated starting pattern, not a
step-by-step record of a world that the simulator has evolved.

A cratons-first world can replace its noise-shaped continental relief with relief drawn from
a synthetic tectonic history (#218). It is off by default
(`synthetic_relief.SYNTHETIC_RELIEF_DEFAULT = False`); `generate_world(...,
cratons_first=True, synthetic_relief=True)`, the `synthetic_relief` field of
`POST /worlds/{world_id}/generate`, or the Generate World dialog's Random tab, which
enables it by default alongside "Craton-first terrain" (both turn off only in Advanced
settings), turns it on. It has no effect without the cratons-first layout. `world.generate_world` builds the layout once, passes it to plate
generation, and then runs `apply_synthetic_relief` in place of
`initial_terrain.apply_lowland_spherical_relief` and `apply_predicted_orogens`. Initial soil,
rivers, ice and the craton and continental ledgers are seeded afterwards, on the new
coastline.

The pass reads the layout's cratons and continents and the first predicted plate motion
(`torque.solve_plates_quasistatic`, read-only), and sets a target elevation for every
continental-crust node:

- **Sutures.** Two cratons on the same continent are a pair when they are some node's two
  nearest and their distances there sum to at most `SUTURE_PAIR_MAX_KM` (2,400 km). Each pair
  draws from an rng keyed by the seed and the pair:
  - 30% of pairs have no belt (`SUTURE_DROP_PROBABILITY`);
  - the rest are young (p 0.25: 4.5 km peak, 180 km Gaussian sigma, plus a 3.5 km plateau out
    to ~300 km on one side), middle (p 0.35: 2.5 km, 120 km) or old (p 0.40: 0.9 km, 150 km)
    (`SUTURE_CLASSES`).

  A pair's belt follows the bisector, at signed distance (d_hi - d_lo) / 2 from the pair's
  two cratons, shifted by up to `SUTURE_WARP_KM` (300 km) of low-frequency noise so it curves.
  It is evaluated on every node and fades out where the pair's distances sum toward the
  maximum, and where a third craton is nearer than both (over
  `SUTURE_THIRD_CRATON_TAPER_KM`, 150 km). Each node takes the highest belt, so belts meet
  without cliffs. A plateau fades out over `CRATON_EDGE_FADE_KM` (150 km) before the craton
  it faces.
- **Active margins.** `leading_edge` scores each continental node by its velocity relative to
  the plate that owns its nearest oceanic-crust node, along the outward tangent toward that
  node, divided by the relative speed and scaled down below 3 cm/yr. Where that ocean is on
  the node's own plate the margin is passive and scores 0.
  - A positive score raises a cordillera of up to 4 km, peaking 200 km inland (sigma 90 km).
    Above 0.3 it also narrows the shelf to a quarter.
  - A negative score raises a rift-shoulder escarpment of up to 500 m, 250 km inland; a
    passive margin gets half of it (`PASSIVE_MARGIN_ESCARPMENT`).
  - Continental crust near another plate's continental crust that the predicted motion closes
    on raises a 4.2 km collision belt (sigma 160 km). "Near" is within 150 km, or 1.5 node
    spacings on coarse worlds.

  All belt relief is modulated by along-strike and ridged noise. It is halved on cratons,
  rising smoothly to full strength 150 km outside them (principle 7).
- **Coastline.** Land is the continental nodes with the highest land potential: distance
  inward from the continental-crust edge (km) times exp(0.6 x noise), plus 250 km x coastline
  noise, plus 0.12 km per metre of belt relief. The pass keeps the generated land node count,
  so `land_fraction` still holds, and oceanic crust never becomes land.
- **Land surface.** A coastal plain rises up to 400 m inland over a 600 km e-folding,
  scaled by regional noise. Interiors outside belts take one of four terrain types:
  - cratons split into exposed shields (±250 m hills) and covered platforms (±60 m, with
    basins to -150 m);
  - 35% of other interior land is hill country (±400 m on a 200 m lift);
  - the rest is plains (±100 m).

  Shields and lowlands poleward of 50° get glacial-scour pits up to 60 m deep. Interior relief
  fades out within 150 km of the coast.
- **Submerged continental crust.** A shelf deepens from 20 m to 150 m over a noise-varied
  80-300 km (narrowed on leading edges), then drops up to 1.8 km more over 400 km toward
  marginal-plateau depth. Within 100 km of the oceanic contact it slopes to -3.2 km.
- **Drainage.** `drain_land` then fills most of the large, low closed basins the land
  surface leaves between the coastal rise, the regional noise and the belts. A closed basin
  is found by a priority flood from the world ocean (`hydrology.connected_ocean_mask`) over
  the hydrology graph's 8 nearest neighbours, and its area sums the nodes' accounting areas.
  - A basin of at least `DRAIN_FILL_MIN_AREA_KM2` (80,000 km²) that spills below
    `DRAIN_KEEP_SPILL_M` (500 m) is raised until every node in it has a strictly lower
    neighbour leading to the sea, climbing `DRAIN_GRADIENT_M_PER_KM` (0.01 m/km) from where
    it drains.
  - A seeded random set of those basins stays closed, like the Caspian, Aral, Chad or Eyre
    basins: about `DRAIN_KEEP_LOW_SHARE` (1.7%) of land, within `DRAIN_KEEP_LOW_BAND`
    (0.5-1.5 times that). A basin holding a submerged hole enclosed by land counts toward
    it and always stays closed, since filling it would move the coastline.
  - Higher basins (intermontane and plateau basins) and smaller ones stay closed and drain
    to their own floor.
  - After drainage, an isolated below-sea continental component is capped at 371,000 km²
    and a floor of -1,050 m relative to generated sea level (#785). If its area exceeds the
    bound, generation keeps a connected patch around its deepest node, prioritizing nearby
    nodes by spherical distance, and raises the excess to `MIN_LAND_M` (5 m). This can
    increase initial land area. Ocean-connected water and oceanic crust are not changed.

  The river bootstrap's breach and water balance decide whether a closed basin holds a lake
  or spills. The fill is sediment: the crust it adds over the undrained surface is booked as
  `mobile_cover_m` (and its continental share), and a cratonic core's `craton_crust_m` stays
  below it. Without this pass, about twice Earth's land area lay in closed depressions,
  almost all in large low basins. The thresholds and the kept share follow Earth's basin
  sizes and spill levels at node scale (`bin/debug/measure_earth_depressions.py`).

All noise is `noise.IsotropicSphereNoise`, which sums 32 random-direction waves per octave.
`SphereNoise`'s single wave per octave draws parallel stripes across a continent.

**Columns.** Every continental column is backed: `back_columns` solves Hc from the target
with `lithosphere.crustal_thickness_for_elevation` on the column's own Hm (the generated
100 km reference lid), clipped to the Hc caps, and elevation is re-synced from Hc/Hm. Hm is
not changed:
- It moves elevation about 11 times less per km than Hc (-15 m/km against +169 m/km on dry
  land).
- The isostasy has no depleted, buoyant keel that would justify a thicker lid under shields.

Cratonic cores stay within the craton host window, `cratons.CRATON_HOST_MIN_HC_M` to
`CRATON_HOST_MAX_HC_M` (28-50 km), and `craton_crust_m` is reset to their new Hc, less any
basin fill on them. A core's
crust doesn't flow, melt or delaminate, so a thicker core would keep an orogenic plateau for
good. Young relief (young sutures, cordilleras, collision belts) starts with the
`moho_thermal_lag_c` of crust just buried from the reference column (`orogeny.bury_moho`),
scaled by the young share of the node's relief. Young belts therefore start with a cold Moho
and heat over `orogeny.THERMAL_RELAXATION_MYR`; older relief starts at steady state. Columns
thicker than `orogeny.COLLAPSE_ONSET_HC_M` (50 km, about 3-5% of land at node density 4) are
collapse-mobile from the first step.

**Limits.** Oceanic crust is left as generated. GDH1 age-depth bathymetry, ridges and trenches
need thermal buoyancy the column model does not have: an 11 km oceanic column floats no
shallower than about -4.4 km at the 2 km Hm floor, so a -2.6 km ridge cannot be backed.
Measured on seeds 447276134, 373936961, 910211954 and 374464662 at node density 4
(`analysis/issue218/`):
- land p50 is 365-513 m (Earth 423 m), and 5-8% of land is above 2 km (Earth 11%);
- lowland relief at 100 km is 139-141 m (Earth 166-173 m at node scale); filling basins
  flattens their floors;
- 9-14% of land lies in a closed depression deeper than 1 m and 3-5% deeper than 100 m
  (Earth 10% and 4%), and lakes cover 1.4-1.9% of land (Earth ~2%);
- 34-51% of unfrozen land drains to a closed basin rather than the sea (Earth ~19%
  endorheic), mostly in arid land: median land precipitation at t = 0 is 55-226 mm/yr.

At the default `continental_fraction` (0.5 of the surface), a third of the ocean is shallower
than 3 km (Earth 24%), because about 30% of the ocean floor is continental crust; 0.4 brings
it to about Earth's value. Generation takes 25-50% longer. `bin/debug/measure_initial_relief.py`
reports these measures against Earth, optionally after stepping; the exploration and its
probes are in #218 and [analysis/issue218](../../analysis/issue218/README.md).

## Painted worlds (`painted_world.py`)

The Generate World dialog's "Human-made" tab lets the user paint a planet (#1161): green land
over blue water on a 2:1 equirectangular canvas (`PlanetPainter.tsx`), with a round brush up
to 200 px wide (of 1,440) so a continent can be filled in, a water brush that paints the sea
back, a brown brush that paints land with mountains, undo and redo, and strokes that wrap
across the antimeridian. The generated world's land is the painting: after generation every
surface node is above sea level where the painting is land at that node's position, and below
it elsewhere.

- **Reading the map.** `painted_world.parse_painted_image` classifies each pixel: water where
  blue leads red and green by more than 8 (of 255), land otherwise, and brown land
  (red leads blue by more than 40, red at least green) as mountain. The grid is the canvas's
  own, `PAINT_GRID_W x PAINT_GRID_H` = 1440 x 720 (0.25 degree cells, about 28 km at the
  equator), finer than the default 125 km node spacing, so each node reads its own pixel. A
  map from another program is converted by `POST /worlds/paint/import`
  (`painted_world.import_image`) and opened in the painter. A region counts only if it
  survives a morphological opening 1/90 of the image height across (about 2 degrees), so
  thin strokes such as an outline's blue rivers never pass for a sea. With a blue region over
  at least 1% of the image, the same classifier applies (pale map seas such as `#aad3df`
  count as water). Otherwise, with a filled colored region (chroma above 40) over at least
  1%, near-white (every channel at least 200) is sea and the rest land. Otherwise the image
  is read as an outline sketch (below), a dark coastline or silhouette on a light background
  flood-filled from the corners.
- **Continents and plates.** `painted_world.painted_geography` puts the painting on the
  whole-sphere layout lattice (`layout_lattice.py`): each connected landmass is a continent,
  widened by a `PAINTED_SHELF_KM` = 150 km apron of submerged continental crust (about one
  default node spacing, so a coast isn't a continent/ocean crust contact), with no generated
  cores or belts. `lithosphere_plate.painted_layout` lays plates over it with the partition
  and microplate tail random worlds use (`plate_partition.py`), whose land-link cost keeps
  boundaries off painted land where it can.
- **Plates and relief.** `lithosphere_plate._generate_cratons_first` builds the mixed-crust
  plates. A node is continental if its nearest lattice point is or if it is painted land, and
  its continental Hc comes from `_sketch_continental_hc`, the formula the outline sketch path
  below uses: offsets well above or below sea level from the painting, the relief field's
  texture and uplift on top, and the mountain bonus on painted mountains. `land_fraction`,
  `continental_fraction`, `voronoi_points`, `synthetic_relief` and `keep_land_off_poles` don't
  apply.
- **Pinned coastline.** After the generation-time relief passes, `pin_painted_coastline`
  moves any node the noise or the passes left on the wrong side of sea level to 20 m above or
  below it, changing its crustal thickness through
  `lithosphere.back_elevation_gain_fields`. The relief formula rarely needs it; it is what
  makes the match a guarantee. `stress_tests/test_painted_world.py` checks the match on whole
  generated worlds, after river seeding and the stats baseline.
- **Cratons.** By default the continents' deep interiors become starting cratons through the
  usual generation seeding (`cratons.seed_initial_cratons`, `CRATON_SEED_MARGIN_KM` in from
  the continental edge). The tab's "Add cratons" box off books a zero starting craton volume,
  so `cratons.ensure_initialized` seeds none.

The painter's later steps (a wizard: Land, Plates, Motion, Crust) draw the plates, all
optional:

- **Drawn plates.** The Plates step draws boundary lines on their own layer (pen, eraser, or
  "Suggest plates", which fills the layer with the boundaries generation would lay out,
  `POST /worlds/paint/plates`). The frontend (`plateLabels.ts`) floods the regions between
  the lines, wrapping across the antimeridian; a region under 0.1% of the surface joins its
  neighbours, and with fewer than two plates nothing is drawn. The request carries a label
  map, a 1440 x 720 PNG whose red channel is each pixel's plate (`parse_plate_image`), and
  each plate's settings. `painted_world.drawn_partition` uses it as the plate partition in
  place of the random one: a lattice point takes its pixel's plate, a plate keeps its
  largest connected piece if that has `MICROPLATE_MIN_CELLS` (times the node density)
  points, and the rest joins neighbouring plates. No microplates are added.
- **Crust type.** Each drawn plate is "auto", "continental" or "oceanic". A continental
  plate keeps the 150 km shelf near land; on an oceanic plate all painted water is oceanic
  crust, right up to the coast. Auto is continental for a plate with painted land.
  Painted land is continental crust either way.
- **Motion.** The Motion step drags an arrow on a plate: its velocity at the arrow's tail
  (`PlateMotion`, up to the solver's 15 cm/yr cap), read as the rotation about the pole 90
  degrees from that point. `fit_plate_motions` adds 48 mantle centres, evenly spread, to the
  random ones. Their strengths are fitted (`mantle.fit_center_strengths`, the least-squares
  fit premade Earth uses) to the gap between the requested velocity and the random flow at
  48 points on each plate with an arrow. Plates follow the mantle by basal drag against the
  boundary forces, so they start near the request and then evolve. A centre's flow is
  radial about it (curl-free), so the fit cannot follow a large plate's rigid rotation
  everywhere. In `stress_tests/test_painted_world.py`, under the UI's default controls, each
  plate's first solved motion was within a factor of two of a 5 cm/yr request and pointed
  within 45 degrees of it. Slow requests (around 1 cm/yr) are dominated by boundary forces.

Without drawn plates or arrows, mantle convection centres are drawn at random, as for random
worlds. After generation the world follows the usual simulation rules, so coastlines move
from the first step on.

## Outline sketches (`worldsketch.py`)

The "Premade worlds" tab's built-in maps are outline sketches: a mostly-white image, the
coastline drawn as a near-black outline (strokes, not filled regions), with an optional
blue-ish river stroke and brown/orange-ish mountain stroke (`POST
/worlds/{world_id}/generate`'s `sketch.image_base64`). The painted-map importer also falls
back to this reading for an image with almost no blue in it. Land vs. sea is therefore never
painted directly -- `worldsketch.parse_sketch_image`
resolves it by flood-filling the white area on either side of the coastline, seeded from the
image's four corners as presumed ocean (a hand-drawn or loaded world map conventionally leaves
its corners as open ocean). Small pen gaps in the coastline are closed by a light dilation
first, so a rough, not-quite-closed sketch doesn't leak land into ocean or vice versa; a
landmass or ocean that wraps the antimeridian is kept as one connected region by padding the
working grid across that seam before labeling (latitude/the poles are not periodic and are
left unpadded). Everything is resampled onto a fixed working equirectangular grid
(`SKETCH_GRID_W x SKETCH_GRID_H`, 0.5 degree cells) independent of the source canvas/image's
own resolution or aspect ratio.

`lithosphere_plate.generate_plates`'s `sketch` parameter (a `worldsketch.SketchMasks`) then
replaces two independent pieces of the usual random generation:

- **Plate sites.** `worldsketch.sketch_plate_sites` -- not `build_plate_tiling`'s usual random
  scatter -- places plate seeds so boundaries fall in open ocean and across drawn landmasses,
  the "plate boundaries that fit the map" the feature is named for: `continental_fraction *
  num_plates` continental plate slots are divided across `worldsketch.landmasses` (connected
  components of the drawn land) by area share, each landmass's share placed via
  `scipy.cluster.vq.kmeans2` over its member cells (so a large hand-drawn continent assigned
  several plates is pre-partitioned into plausible sub-regions before Voronoi tiling ever
  runs, the way Earth's own continents straddle more than one plate); the remaining slots are
  oceanic sites, greedy farthest-point-sampled over every non-land cell so they spread out
  across open ocean instead of clustering. Every landmass is guaranteed at least one plate
  (an island never silently vanishes into a neighboring oceanic plate's territory), which can
  push the final plate count slightly above the requested one -- the same tolerance
  `generate_plates` already has for bumping plate count up to satisfy `MIN_OCEANIC_PLATES`.
  `build_plate_tiling` accepts these as an explicit `primary_sites` override (still growing
  the usual `EXTRA_SITES_PER_PLATE` extras onto them the normal Prim-style way, so outlines
  keep their usual lumpiness); `primary_sites=None`, every caller before this option existed,
  reproduces the exact same random placement as always.
- **Continental elevation.** Each continental plate's `hc_at` closure reads land/sea straight
  off `sketch.sample_land` instead of a noise-quantile `land_threshold` -- comfortably above
  or below the isostatic reference either way, so the sketch (not the noise field) decides the
  coastline -- while still layering `terrain_noise.ContinentalRelief`'s usual `sample()`
  texture (at reduced weight) and land-gated `uplift()` (orogenic belts/plateaus) on top for
  natural-looking local variation. A painted mountain stroke adds a flat extra uplift bonus on
  its land nodes; a painted river stroke carves a shallow, clipped-so-it-stays-on-land channel
  -- a hint for `hydrology.py`'s per-step flow routing to find once the world is stepped, not a
  persisted river (nothing about a river is a generation-time concept elsewhere in this
  codebase either -- see [Hydrology](hydrology.md#hydrology-rivers-and-lakes-hydrologypy)). `land_fraction` is ignored when a sketch is
  given (the drawing decides land extent directly); oceanic `hc_at` is untouched either way --
  sketch masks only ever bias continental crust, the same way `land_fraction` already only
  touches the continental formula.

## Mantle flow (`mantle.py`)

The deep mantle is not simulated as a full fluid here. Instead, the model places broad rising
and sinking flow regions beneath the plates. It samples those directions and estimates how
each plate would rotate in response.

A handful of upwelling/downwelling convection centers are placed via a **cubed-sphere
mapping**: a point on a cube face `(u, v, +-1)`, normalized to the unit sphere
(`mantle.cube_to_sphere`) -- "flow in a cube, projected to the sphere," chosen for even
coverage with no pole clustering. Each center contributes a tangential flow vector pointing
away from it (upwelling, positive strength) or toward it (downwelling, negative strength),
with Gaussian falloff by angular distance (`mantle.flow_at`). The field is static and independent of the
plates: the centres never move and no slab changes them. `World.mantle_flow_multiplier` scales its amplitude
everywhere it is read (`mantle.world_flow_at`, #998). What this field does and does not explain about plate
speeds and neighbour coherence, and why the UI's fresh-world default is flow x4 with the contact brake at 0.5,
is in [analysis/issue998/README.md](../../analysis/issue998/README.md).

**Exogenous warm-up pressure ([RFC 0023](../../rfc/0023-slabs-and-persistent-boundaries.md), #1175).** When
`World.slab_memory` is enabled and `World.warmup_centres` is non-empty, `mantle.world_flow_at` adds a fading
regional downwelling field after scaling the static centres by `World.mantle_flow_multiplier`, so flow x4 does
not amplify the warm-up. `mantle.build_warmup_centres` places one `ConvectionCenter` per seeded initial-slab
front, fixed in the world frame at the front's midpoint offset `WARMUP_OFFSET_M` (300 km) along the great circle
toward the overriding plate, with downwelling strength
`-k_warm * MANTLE_FLOW_REFERENCE_RATE * (length_m / WARMUP_REF_LENGTH_M)` (`WARMUP_K_DEFAULT = 1.0`,
`WARMUP_REF_LENGTH_M = 1,250 km`) and Gaussian falloff `WARMUP_FALLOFF_RAD` (0.25 rad, about 1,600 km).
`mantle.warmup_flow_at` evaluates those centres at unit weight, clips each point's speed magnitude to
`k_warm * WARMUP_CLIP_SPEED` (5 cm/yr in rad/yr, preserving vector direction), and multiplies by the
exponential decay weight from `mantle.warmup_weight` (`WARMUP_TAU_YEARS = 50 Myr`). During a step, the weight is
the step mean `(tau_warm / dt) * (exp(-t0 / tau_warm) - exp(-(t0 + dt) / tau_warm))`; clipping before applying
the linear weight keeps the accumulated impulse independent of step partitioning even where overlapping centres
bind against the speed cap. Callers outside a step (renders, cross-sections, generation's read-only solves) use
the instantaneous weight `exp(-elapsed_years / tau_warm)`. Worlds with `slab_memory` off, or with empty
`warmup_centres` (premade and painted worlds), skip the warm-up term and leave `world_flow_at` unchanged.

Every step, each plate samples this field at its own current footprint (every terrain node
plus its boundary loop -- already available, no separate sampling grid needed) and fits
the best-fit rigid rotation via ordinary least squares: minimize
`sum |omega x p_i - v_i|^2`, a linear problem in `omega` solved as one 3x3 system per plate
(`mantle.fit_euler_pole`). `omega`'s direction is the [Euler
pole](https://en.wikipedia.org/wiki/Euler_pole), its magnitude the rotation rate -- this is
the real plate-tectonics formalism, not a hand-set per-plate velocity vector. The new target
is blended with the plate's current `omega` (`VELOCITY_DAMPING = 0.3`, so a plate
accelerates smoothly rather than snapping) and clamped to a plausible speed range
(`MIN/MAX_PLATE_RATE`, equivalent to 0.5-15 cm/yr at `PLANET_RADIUS_KM = 6371`).

**Torque engine (`torque.py`), which actually drives `omega` now.** OLS-to-mantle-flow above
is v1; the running engine balances slab-pull / ridge-push / basal-drag / collision-friction
torques (spec section 3) and integrates the stiff drag terms implicitly (`integrate_omega`).
Two long-run corrections (2026-09):
- **Slab pull only acts on a genuinely *converging* subduction margin** (`subducting_boundary_
  mask`: oceanic self-plate, within `reach_rad` of a neighbour, closing rate past
  `TRANSFORM_RATE_THRESHOLD`). It used to apply to the whole near-neighbour band -- ridge and
  transform stretches included -- so an oceanic plate spreading on three sides still felt a
  full-perimeter pull.
- **The sunk slab is resisted by the deep mantle** (`slab_drag_coefficient_matrix`, viscous
  coupling over `SUBDUCTION_LSINK_M` at `SLAB_MANTLE_VISCOSITY_PA_S`, folded into the implicit
  `K`). Spec Eq. 8 gives slab pull with no matching resistance, so on its own it drove *every*
  subducting oceanic plate straight past `MAX_PLATE_RATE` and `clamp_rate` pinned them all
  there -- the "every oceanic plate railed at MAX" reading the `overlapAge` / long-run
  plate-geometry investigations kept hitting. With the drag term, oceanic speed
  self-regulates (median ~4-5 cm/yr, a few genuinely fast plates near the cap) instead of
  everything sitting on the clamp. `backend/unit_tests/test_torque.py` pins both.
- **Continental collisions resist with a real force** (`contact_drag_pa_s_per_m`, RFC 0008,
  #399). At contested continent-continent nodes a drag coefficient in Pa·s/m joins the
  implicit `K`, sized so a fully braked contact at 4 cm/yr resists with
  `CONTACT_RESISTANCE_N_PER_M` (5 × 10¹² N/m of trench, the Himalaya–Tibet force of Copley et
  al. 2010) across the `BOUNDARY_FORCE_REACH_MULTIPLIER`-spacing band, at any node density.
  Each node is braked by `g = max(relief factor, craton strength)`, in [0, 1]. The earlier
  reference stress (5 × 10⁷) multiplied the relative velocity in m/s, so it resisted with
  about 10⁻⁷ of basal drag's traction and slowed nothing.
- **Buoyant columns don't pull, and jam the contact** (RFC 0008 solution 1, #400). Each
  subducting node pulls with its column's net negative buoyancy (`column_buoyancy_pa`),
  `g [(ρ_m − ρ_a) Hm (1 − s) − (ρ_a − ρ_cc) Hc_cont]`, with Hc_cont its crust where
  continental-coded and s its craton strength: continental crust holds the column up, a
  full-strength cratonic keel is neutral (Jordan 1978), and ocean floor pulls as before. A
  buoyant node pulls nothing; before, a terrane or craton was dragged into the trench at
  full strength, and a keel pulled harder than ocean floor. Separately, a continental-coded
  node on the side forced down (behind its own plate's slab at that contact,
  `slab_attached_continent`, or on the lower plate of the last frozen polarized front,
  `forced_down_mask`; see [Per-node crust type](tectonics.md#per-node-crust-type)), in the band of a
  contact closing at ≥ −1 cm/yr
  (`jam_mask`), jams with `j = clip((Hc − 15 km) / (30 km − 15 km), 0, 1)` (Cloos 1993).
  j joins the contact drag's factor, `g = max(j, relief, craton)`, and the neighbour reads it
  at its nearest node (`contact_jam_factor`), so both plates feel one resistance. The band
  runs through zero closing so a contact the brake has stalled stays braked.

## Known simplifications

This list names major processes the model intentionally leaves out or represents with a
shortcut. These limits help readers judge what the simulation can and cannot explain.

Deliberate scoping decisions for v1 (elevation only), each an acceptable line to draw rather
than an oversight:

- **Plume heat is a countdown, not diffusing temperature.** Conductivity, advection of
  heat with the deforming lithosphere, and the plume's own thermal evolution are all
  folded into the `plume_heat_myr` halo and the `PLUME_CRATON_WEAKENING` factor (see
  [Mantle plumes](tectonics.md#mantle-plumes)), and a head arrival adds breakup stress
  as a lump `PLUME_HEAD_STRESS` rather than integrating a time-varying load;

- **Two plates' lattices can't tile a shared boundary exactly.** Each plate's cells sit in
  its own rotated frame, so whole cells leave a thin uncovered or doubly-covered margin where
  two plates meet; gap filling closes the uncovered side and the overlap stays bounded (see
  [Plate motion: shift and deform](tectonics.md#boundary-evolution) and
  [docs/surface-parity.md](../surface-parity.md)'s C3 gate).
- **Vegetation is a derived climate classification, not a persisted field.** Climate (see
  [Climate](climate.md#climate-climatepy)) feeds erosion, deposition, hydrology, and glaciation (see
  [Erosion](surface-processes.md#erosion-erosionpy), [Hydrology](hydrology.md#hydrology-rivers-and-lakes-hydrologypy), and [Glaciation](hydrology.md#glaciation-hydrologypy):
  rain/river/weathering/glacier erosion, downstream deposition, rivers, lakes, and glaciers,
  with glacier flattening as a mantle-bloom-original addition) and, since the moisture-
  recycling addition (see [Climate](climate.md#climate-climatepy)'s own "Moisture recycling" section), humidity's
  evapotranspiration term feeds back the other way too, sourced from `biomes.classify_biomes`.
  Vegetation still isn't a *persisted* per-node field anywhere, though (`biomes.py`'s
  classification, and climate.py's own transpiration weight derived from it, are both
  recomputed fresh from climate every call) -- so weathering's own vegetation boost
  (erosion.py) and soil formation's vegetation input (geology.py, which still falls back to a
  warmth/moisture `productivity` proxy) remain out of scope, since neither has a persisted
  field to read like hydrology.py's `lake_depth`/`channel_depth`.
- **No glacial eustatic sea-level coupling, no seasons.** Glaciation is purely local/per-node
  here -- see [Glaciation](hydrology.md#glaciation-hydrologypy).
- **Single in-memory world, no persistence.** See
  [World state](../architecture.md#world-state).
