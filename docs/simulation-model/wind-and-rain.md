# 4. Wind and rain

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Lakes and rivers](lakes-and-rivers.md) · Next: [Oceans](oceans.md)

![Precipitation view: dark blue is the wettest ocean air, green is moderate, and the tan land is mostly dry in this render.](../img/user-guide/rain.png)

*Precipitation render (`view=precipitation`, Behrmann) of `earth-etopo2022.bloom`, with the
wind field behind it:*

![Wind view: long white arrows trace the prevailing surface flow.](../img/user-guide/wind.png)

*Wind render (`view=wind`). Both views share the cached latitude–longitude `ClimateFields`.
The long arrows in both this and the current view are "super arrows": a smoothed
interpretation of the computed field drawn for legibility, not a plot of single cells. On
present-day Earth, 97% of current-arrow length in open water lies within 45 degrees of the
computed current, but only 48% inside the coastal band; the legend says so.*

## What you are seeing

Start with the wind. The solver resolves two solstice surface winds (or one solve at zero
tilt) from a balance of broad thermal pressure anomalies, latitude-dependent pressure belts,
roughness-dependent drag, and blocking by terrain, then averages and rotates them onto the
map grid. High ground blocks and deflects flow, and rough land drags it, so the wind you see
already knows where the mountains are.

Rain is what that wind carries. Open ocean supplies evaporation; the vapour and cloud columns
are solved for each solstice, and effective precipitation falls where the air is forced to
cool and condense — windward coasts and ranges first. The lee side of a range is left dry: the
rain shadow. That is why the same latitude can be green on one side of a range and desert on
the other, and why moving a range in [Plates](plates.md) eventually moves the deserts too.

Inland water talks back. Lake and channel depths give a wet fraction where the seasonal land
temperature is above freezing, and vegetation recycles part of the rain: the previous step's
rainfall sets Köppen classes that return fractions of 0.30, 0.18, 0.07, or 0 as new vapour.
The first solve has no moisture history and uses zero recycling.

## How the fields are made

Each step, climate samples the plate surface onto a latitude–longitude interface grid (360 ×
720 at the default density 4). Ocean currents and display fields use that grid, while the wind
and moisture solvers work on nested equal-area HEALPix grids (wind nside 128, moisture nside
64 at density 2 and above). The steps are:

1. Sample terrain and water depth, using hydrology's connectivity-aware ocean mask, so an
   enclosed basin below sea level stays land.
2. Apply heating and solar settings to the temperature baselines, with a 6.5 °C/km lapse rate
   over land and ice-age cooling on both baselines.
3. Solve the seasonal winds, then currents and sea-surface temperature (see
   [Oceans](oceans.md)).
4. Solve vapour, cloud, and effective precipitation per solstice; distribute rain from the
   moisture grid to its finer children and then to the interface grid by area.
5. Classify biomes from the combined fields.

Hydrology then receives annual effective rainfall in mm/year and owns the surface-water
stores — the hand-off is detailed in [Interfaces between layers](interfaces.md). Temperature,
humidity, precipitation, wind, and currents all render from the same cached snapshot, so the
maps cannot disagree with each other within a step.

## Reading the maps

- **Dark blue rain over ocean, tan over land** means the ocean air is wet but the land at
  that spot is wringing little out of it — look for a range upwind or a cold current offshore.
- **A wet windward strip backed by dry interior** is the rain-shadow signature; the range
  view in [Glaciers](glaciers.md) shows the same effect at 2 km scale, where moist air marched
  downwind loses more moisture every time it climbs.
- **Arrows that bend at a coastline** are partly the model's coastal rule, drawn over a wider
  band than the model applies it. Trust open-water arrows more than coastal ones.

## Detailed reference

- [Climate and atmospheric flow](climate.md) — the climate pipeline, moisture recycling and
  diagnostics, rendering, biomes, the surface-wind contract.
- Run `measure_climate_fields.py --myr 0` on a save to get annual rainfall over land, ocean,
  and globe, plus the per-season evaporation and rain ledger — see
  [Water and ice scripts](../debugging/scripts-water-ice.md#measure_climate_fieldspy).
