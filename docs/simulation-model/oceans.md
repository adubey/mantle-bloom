# 5. Oceans

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Wind and rain](wind-and-rain.md) · Next: [Lithosphere](lithosphere.md)

![Ocean currents view: teal arrows are the broad gyre flow, red arrows are warm western-boundary-style currents, and blue arrows are cold flow.](../img/user-guide/ocean-currents.png)

*Ocean currents render (`view=oceanCurrents`, Behrmann) of `earth-etopo2022.bloom`. Arrows
are super arrows traced from the computed annual current field; see the coastal caveat in
[Wind and rain](wind-and-rain.md).*

## What you are seeing

The arrows organise into gyres: broad, slow turning in the ocean basins, with fast, narrow
flow where a gyre runs against a western coastline. The red arrows are the warm, fast limbs
(the Gulf Stream and Kuroshio pattern); the blue arrows are cold returns. Continents steer
everything — there is no current through a landmass, and a basin that a continent closes off
gets its own circulation.

Currents matter beyond the map because they move heat. The model advects baseline sea-surface
temperature upstream along the currents, then hands that temperature field to the moisture
solve and to the temperature map. A warm current offshore keeps the coast wet and mild; a
cold current dries and chills it. This is the ocean's half of the rain shadows in
[Wind and rain](wind-and-rain.md).

## What counts as ocean

Ocean is not "below sea level". A cell is ocean only when its water connects to the world
ocean through other ocean cells; an enclosed depression below sea level is land carrying a
lake (see [Lakes and rivers](lakes-and-rivers.md)). Hydrology owns that connectivity mask,
and climate uses it on both of its grids, so a newly flooded basin changes the currents only
when it truly joins the sea. The wind grid calls a pixel ocean at 50% overlap; the coarser
moisture grid takes the majority of its wind pixels and resolves ties as ocean.

## Bathymetry, sea level, and ice

The seafloor is part of the same rock columns as the land: young oceanic crust near a ridge
sits high, old crust subsides as it cools, and isostasy sets the depth from crust and
mantle-lithosphere thickness (`bathymetry.py`). Eustatic sea level (`eustasy.py`) then moves
the shoreline over that floor as ocean volume changes. Sea ice smooths and softens at its edge
on the maps; temperature over perennial ice shows ice-surface temperature rather than water
temperature.

Because currents are computed from the current coastline and bathymetry, they are downstream
of tectonics: open a gateway between basins in [Plates](plates.md) and the gyres reorganise
next step. Deposition from rivers (see [Lakes and rivers](lakes-and-rivers.md#erosion-and-deposition))
shallows the shelf meanwhile, and the `geomorph` view shows where the coast is gaining or
losing ground each step.

## Reading the map

- **A gyre with no fast limb** usually means the basin is wide open with no western boundary
  to squeeze against.
- **Arrows crossing a coastline** are the coastal drawing band, not flow over land; the model
  terminates a current streamline where the valid (ocean) fraction drops below one half.
- **Warm arrow, dry coast** points upwind: check for a range between the current and the
  interior before blaming the ocean.

## Detailed reference

- [Climate](climate.md#climate-climatepy) — current computation and SST advection in the
  climate pipeline.
- [Surface processes](surface-processes.md) — bathymetry, isostasy, and eustatic sea level;
  [Hydrology](hydrology.md#which-water-below-sea-level-is-ocean) — the ocean mask.
