# Mountain-range view

`/range` shows a 1,000 km square where two continental plates collide and a mountain range
rises. It is a separate regional model with its own grid and state. Nothing is shared with
the planet simulation, and nothing is saved: the server holds one range in memory.

## Grid

A flat square, rows running south to north. Spacing is 500 m (2000 × 2000 cells), 1 km or
2 km. Tectonics, flexure and climate run on a 4 km grid; drainage, ice, river erosion and
sediment run at full resolution. Water, ice and sediment that reach a map edge are gone.

The north and south edges are fixed at 200 m, the base level their rivers run down to. The
range runs through the west and east edges, which erode as fast as the cells just inland.

The server keeps a rock-volume ledger: the change in volume equals crust added, less the
sediment carried off, the rock exchanged at the edges and the flexural deflection.

## One step

A step (5,000 to 50,000 years; the server refuses others) in `MountainRange.step` (`backend/app/range_model.py`):

1. **Collision** (`range_tectonics.py`). The southern plate underthrusts along a sinuous
   suture. Half of the converging 35 km crust (unevenly along the range, exactly half in total)
   thickens a wedge that widens as it grows,
   `W = sqrt(W0² + 216 km × shortening)`, 65% of it south of the suture. A fifth of the
   thickening goes to a frontal thrust, which builds foothills. The "Plate suture" toggle draws
   the suture (dashed red) and "Thrust faults" the frontal thrust (solid orange), both from the
   same traces the model uses (`suture_km`, `faults_km.frontal_thrust`).
2. **Precipitation** (`range_climate.py`). Moist air is marched downwind. Climbing ground
   removes moisture, which leaves less for the lee side. Rain on level ground evaporates back
   into the air, so flat lowland gets the chosen rainfall. Snowfall and melt come from a
   sinusoidal year with a 6.5 K/km lapse rate and a degree-day factor.
3. **Surface processes** (`backend/rust/src/range.rs`).
   - Drainage: priority-flood depression filling, then steepest descent with a fixed random
     roughness so channels don't run straight along the grid.
   - Glaciers: snow that can't melt flows downhill as a balance flux. Thickness inverts
     Glen's law for that flux and slope, spread over a valley-wide parabolic section.
     Abrasion is proportional to ice speed.
   - Rivers: implicit stream-power incision, `E = K Q^0.5 S`, and a hillslope limit.
   - Sediment: carried downstream up to a capacity proportional to discharge and slope.
     Lakes trap it, filling from their deepest point.
4. **Flexure and spreading.** The plate bends under the net change in load (elastic
   thickness 25 km), which gives foreland basins and erosional rebound. Crust standing
   above 5 km flows outward, conserving volume.

## Channels on screen

The page draws rivers per pixel from each cell's discharge and flow direction, with width
`w = 6 Q^0.5` metres (about 20 m at 10 m³/s and 200 m at 1,000 m³/s). Most channels are far
narrower than a screen pixel when the whole map is shown, so **Widen small channels** (on by
default) gives them a minimum width that still grows with discharge. Turn it off to see
widths to scale, with sub-pixel rivers faded.

## Sensitivity to step and grid

Seed 1 with default controls after 2 million years:

| | Highest point (m) | Mean height (m) | Glacier area (km²) | Biggest river (m³/s) |
|---|---|---|---|---|
| 2 km grid, 5,000-year steps | 5,652 | 433 | 14,400 | 14,170 |
| 2 km grid, 20,000-year steps | 5,598 | 435 | 14,550 | 14,170 |
| 2 km grid, 50,000-year steps | 5,527 | 442 | 16,720 | 14,380 |
| 4 km grid, 20,000-year steps | 5,250 | 422 | 12,160 | 8,590 |
| 1 km grid, 20,000-year steps | 6,414 | 446 | 8,450 | 9,060 |

Between 5,000 and 20,000-year steps these barely move; 50,000-year steps add 15% to the
glacier area and leave more shallow water in the foreland basins. Grid spacing has a large
effect on glacier area, peak height and the biggest river, so don't compare those numbers
between spacings.

## Limits

- Foreland basins sag a little each step before sediment refills them, so wide shallow water
  appears there, more with longer steps. The page fades in water between 8 and 40 m deep.
- Topography is not carried sideways with the plates; the wedge widens instead.
- Ice and rivers are in equilibrium with each step's climate. Glacial advances shorter than
  a step are not resolved.
- Glaciers don't overdeepen their beds, so there are no cirque or finger lakes.
- Rates are chosen to give Himalaya-like heights, rainfall and river sizes. They are not
  calibrated against a particular range.
- The routes are owner-only and are not proxied by the hosted app.
