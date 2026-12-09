# 7. Interfaces between layers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Lithosphere](lithosphere.md) · Next: [Ledgers](ledgers.md)

![Combined view: biome colours over elevation shading. Every boundary in this picture is a place where two layers exchanged information this step.](../img/user-guide/combined.png)

*Combined render (`view=combined`, Behrmann) of `earth-etopo2022.bloom`.*

## What you are seeing

No layer in Mantle-Bloom works alone. The combined map only looks the way it does because, in
one step, the plates handed terrain to climate, climate handed rain to hydrology, hydrology
and ice handed sediment and load back to the lithosphere, and rendering handed all of it to
the projections. This page names those hand-offs, because most surprising behaviour lives at
a seam rather than inside a layer.

## The main seams

| Seam | What crosses | Where |
|---|---|---|
| Plates → climate | Terrain and water depth sampled onto a 360 × 720 latitude–longitude interface grid; ocean mask from hydrology connectivity | [Climate](climate.md#climate-climatepy) |
| Climate grids ↔ each other | Wind on HEALPix nside 128, moisture on nside 64, rain remapped to finer children and then to the interface grid by area; SST transferred by wet overlap | [Wind and rain](wind-and-rain.md#how-the-fields-are-made) |
| Climate → hydrology and erosion | Annual effective rainfall (mm/year), land air temperature; hydrology owns the surface-water stores from there | [Lakes and rivers](lakes-and-rivers.md) |
| Hydrology ↔ ice | Meltwater joins runoff; lake caps freeze, melt, and hand mass to glaciers; both sides book the transfer | [Glaciers](glaciers.md), [Ledgers](ledgers.md) |
| Surface → lithosphere | Erosion, deposition, ice, and water loads bend the crust (flexure, 25 km elastic thickness in `/range`); isostasy resets elevation from Hc and Hm | [Lithosphere](lithosphere.md), [Surface processes](surface-processes.md) |
| Lithosphere → plates | Mantle flow drags plate bases; plume heat thins columns; boundary forces enter the coupled plate-motion solve | [Plates](plates.md#how-plates-move-and-change) |
| Model → map | Plate cells are resampled through projections; tessellated views draw the node mesh in WebGL, inspectors draw raw JSON client-side | [Rendering and inspectors](rendering-and-inspectors.md) |
| Model → save | Per-cell surface fields ride their plate through rotation, split, and merge by remap class; atmospheric solver state is discarded on load | [Save compatibility](../save-compatibility.md) |

## Rules that keep the seams honest

- **One routing, many users.** Flow routing is computed once per step and shared by rivers,
  lakes, and erosion. Two layers never pay for, or disagree about, the same drainage.
- **Persistence comes for free on plates.** Because terrain cells rotate with their plate,
  per-cell fields (channel depth, lake depth, glacier depth, silt) follow the crust with no
  advection scheme. New cells start at field defaults; there is no history to invent.
- **Derived fields are not saved as truth.** Flow targets, accumulated discharge, and river
  speed are recomputed each step from that step's climate and cached only for rendering.
- **Masks are shared, not copied.** Climate uses hydrology's ocean mask on both grids, so
  "ocean" means the same connected water in currents, rain, and rendering.
- **Every transfer that moves mass or water is booked** on both sides, which is what makes
  the [Ledgers](ledgers.md) able to close.

## When a seam is the bug

If rain falls on a lake that the map shows as land, suspect the ocean-mask seam. If a river
survives a plate split in the wrong plate, suspect the surface-field remap. If the maps
disagree with each other within one step, suspect the render cache, because the climate views
share one snapshot. The debug views exist to isolate seams: `geomorph` shows only the
surface-process hand-off, `elevReason` shows which layer last touched each cell, and
`overlapAge` shows where plate territory reconciliation is stuck.

## Detailed reference

- [Architecture](../architecture.md) — request flow, module map, render pipeline.
- [Foundations](foundations.md#why-not-a-grid) — why plate-carried fields need no advection;
  [Climate](climate.md) — grid transfers and the moisture remap.
