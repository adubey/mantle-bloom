# 3. Lakes and rivers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Glaciers](glaciers.md) · Next: [Wind and rain](wind-and-rain.md)

![Mountain-range view at low elevation: rivers drain both flanks of the range, and blue lakes fill the foreland basins where the slope dies.](../img/user-guide/range-rivers-lakes.png)

*`/range` model (seed 1, 2 km grid, warm and wet: +4 °C, 2 m/yr rainfall, 80 steps of
20,000 years). Blue lines are rivers above about 300 m³/s, blue areas are lakes, white is
ice. The biggest river reaches about 26,500 m³/s. On the planet, the same lowland drainage
looks like this:*

![Elevation view of an Earth-like world at low relief: shallow seas, inland lowlands and lake country are where rivers collect and lakes sit.](../img/user-guide/lakes-rivers-world.png)

*Elevation render (`view=elevation`) of `earth-etopo2022.bloom`. Low green lowlands and pale
shallow shelves are the terrain that hosts dense river and lake networks; high brown country
sheds water quickly.*

## What you are seeing

Water always runs downhill, so the low country tells the story. In the range screenshot the
range crest sheds short, steep streams on both flanks. On the north side they run almost
straight to the blue foreland lakes; on the south side they join into longer trunks that cross
the lowland before they end. The lakes sit exactly where the slope dies: the crust sags under
the range's load (flexure), the sag makes a basin, and the basin traps both water and sediment.

Mantle-Bloom routes this water over the terrain cells the plates already carry. Those cells
are not a rectangular grid, so the code connects each cell to its nearest neighbours
(`FLOW_NEIGHBOR_COUNT = 8`) and runs flow routing, lake filling, and downstream accumulation
on that graph. A **basin** is land that drains to one low area, a **spill point** is the lowest
route out of a filled basin, and a **catchment** is everything upstream of a point.
**Discharge** is recorded in cubic metres per second.

## Rivers

Rain and meltwater enter each cell, lose some to evapotranspiration and transit loss, and the
rest follows the lowest route downhill. Flow routing is computed once per step and shared by
the river fields and by erosion, rather than paid for twice. River water is persistent state
(`river_water_m` per cell): each reach holds water for a residence time set by its length and
an estimated mean velocity, then passes the rest on, so a river keeps flowing between rains
and a steady reach delivers the same discharge as plain routing. Lakes, sinks, and flow-cycle
nodes pass water on at once, so no volume sits in two stores at once.

The River Inspector draws this network from `GET /worlds/{world_id}/rivers` and reports
discharge reach by reach. In the range view, channel width grows with discharge
(`w = 6 Q^0.5` metres: about 20 m at 10 m³/s, 200 m at 1,000 m³/s); **Widen small channels**
is on by default because most channels are far narrower than a screen pixel.

## Lakes are a tree, not a puddle test

Below sea level, connected water is ocean only if it connects to the ocean; an enclosed
depression below sea level is still land with a lake in it. Lakes are explicit objects
(`lakes.py`) arranged in a hierarchy: a small basin fills, spills at its spill point into a
larger one, and so on down to the ocean or a terminal sink. Each lake tracks its own storage,
evaporation, ice cover, and inflow, and chained pits hand overflow downstream without losing
the wet-cell rain that fed them. The Lake Inspector (`GET /worlds/{world_id}/lakes`) shows
each basin, its spill, and its place in the tree. Numerical depth guards differ by lake size,
so a shallow pan and a deep rift lake do not get the same treatment.

Lake ice is a separate water-equivalent reservoir from the liquid depth. A frozen lake still
counts as a lake for rain, spill routing, and river reaches, and a cap frozen to its bed can
join the glacier that covers it — see [Glaciers](glaciers.md).

## Erosion and deposition

- **Rivers incise by stream power.** In the range model, incision follows
  `E = K Q^0.5 S` (discharge and slope), with a hillslope limit; on the planet, `erosion.py`
  reuses the same routed discharge. Fast, steep water cuts; it does not deposit.
- **Sediment travels up to capacity.** Capacity grows with discharge and slope, so when a
  river leaves the mountains for the lowland, capacity collapses and the load drops out. That
  one rule builds alluvial fans, floodplains, and coastal plains.
- **Lakes trap what rivers bring.** A lake fills from its deepest point and books the silt
  against its inflow, so lake country slowly levels itself. In the range model, sediment that
  reaches a map edge is gone, and the rock-volume ledger books it — see [Ledgers](ledgers.md).
- **Coasts are the end of the line.** What reaches the ocean feeds the shallow shelf; the
  `geomorph` debug view colours each cell by its net elevation change last step, which is the
  fastest way to see erosion and deposition separate along a shoreline.

## Detailed reference

- [Hydrology and glaciation](hydrology.md) — routing, the lake tree, lake-versus-sea tiers,
  River and Lake Inspectors, coastline.
- [Surface processes](surface-processes.md#erosion-erosionpy) — the erosion model that
  consumes the routed water; [Mountain-range view](../mountain-range.md#one-step).
