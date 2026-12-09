# 1. Plates

[Back to the Simulation Model index](../simulation-model.md) · Next: [Glaciers](glaciers.md)

![Plates view of an Earth-like world: each colour is one tectonic plate. Oceanic plates are the large blue areas; continental plates carry the landmasses.](../img/user-guide/plates.png)

*Plates render (`view=plates`, Behrmann projection) of the imported Earth world
(`earth-etopo2022.bloom`, 66 plates). This is the same plate data the Plate Inspector shows:
the Inspector (`PlateInspector.tsx`) draws it client-side from `GET /worlds/{world_id}/plates`
instead of a baked PNG. Open it with Map View → Plate Inspector (needs `?deb`).*

## What you are seeing

Every colour is one plate. A plate is a flexible sheet of four-sided cells on a sphere, not a
fixed grid tile: a large cell can split into four smaller cells where more detail is needed.
Each cell carries a vertical rock column (see [Lithosphere](lithosphere.md)), and the surface
height comes from that column, so when you look at a normal elevation map you are looking at
the tops of these plates.

Things to notice in the screenshot:

- **Plate size varies a lot.** A few oceanic plates cover whole ocean basins, while
  continental areas are broken into more, smaller plates. Plate count is chosen automatically
  from the seed at generation; it is not a user slider.
- **Boundaries are where the action is.** Where two colours meet, plates push together, pull
  apart, or slide past each other. That contact thickens or thins the rock columns, builds
  mountains and ocean basins, and feeds volcanoes and faults.
- **Plates carry their terrain with them.** Terrain cells rotate exactly with their own plate,
  so fields stored per cell (elevation, lake depth, glacier depth, channels) need no advection
  scheme to follow the crust. See [Interfaces between layers](interfaces.md).

In the Plate Inspector itself, clicking a plate reports its `speed_cm_per_yr` (shown red when
railed at `mantle.MAX_PLATE_RATE`), its Euler pole, median elevation and submerged fraction
(red when a continental plate is more than half under water), which plates it overlaps and
since when, and any active collision timers. Concentric rings, one plate's dots sitting inside
a neighbour's outline, or a long straight sawtooth chord across open ocean are the visual
signs of pole winding, overlap, and an over-extended lattice. The full field walkthrough is in
[Debug map views](../debugging/map-views.md#plate-inspector-fields).

## How plates move and change

Each step first rotates every plate, then reconciles territory. The motion phase runs once
for the whole world through `torque.shift_plates_quasistatic(world, years)`: it gathers force
inputs from the same pre-step geometry, assembles a coupled drag system, solves all angular
rates at once, and only then rotates the plates. After rotation, `Plate.deform` checks each
plate's footprint against the sphere minus every other plate's territory. Overlap means crust
is being overridden or compressed; open space is where a boundary may advance. Deformation
still runs once per plate in a freshly randomised order each turn.

At the boundary, the rock columns change by contact type:

- **Push together:** continental crust and its mantle lithosphere thicken, building mountains.
  Oceanic crust usually subducts; where it sinks under a continent, melting adds volcanic-arc
  crust.
- **Pull apart:** crust and mantle lithosphere thin, and if the crust gets thin enough, melting
  adds new oceanic crust at the opening.
- **Slide past:** a small local surface uplift, with no column-thickness change from that term.

Plates also merge, split along rift lines, heal gaps, and host cratons, faults, mantle plumes
and volcanism. Those live in [Lithosphere](lithosphere.md) and the detailed reference.

## Where plates come from

A new world starts from a cratons-first layout (`continent_layout.py`, `plate_partition.py`):
stable continental cores are placed first, plates are partitioned around them, and a synthetic
tectonic history paints starting relief (`synthetic_relief.py`). You can also paint a world
(`painted_world.py`) or sketch an outline (`worldsketch.py`). Because the cells are not a
latitude–longitude grid, the model avoids pinching cells at the poles; each plate keeps its
own local frame.

## Detailed reference

- [Tectonics and lithosphere](tectonics.md) — boundary evolution, quad deformation, merge and
  split, gap filling, cratons, plumes, volcanism, faults.
- [Foundations and generation](foundations.md) — why not a grid, plate-local frames, initial
  generation, painted and sketched worlds, mantle flow, known simplifications.
- [Rendering and inspectors](rendering-and-inspectors.md#plate-inspector) — Inspector layout
  and the bounding-ellipse fit; [Fault inspector](rendering-and-inspectors.md#fault-inspector).
