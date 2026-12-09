# 2. Glaciers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Plates](plates.md) · Next: [Lakes and rivers](lakes-and-rivers.md)

![Glacier march in the mountain-range view: as the temperature shift goes from +2 °C to −3 °C to −8 °C, isolated snow patches join into one icefield that spills down the valleys.](../img/user-guide/glacier-march.gif)

*Glacier march, `/range` model (seed 1, 2 km grid, 60 steps of 20,000 years, hillshaded
render of the frame arrays). White is ice thicker than 5 m. Ice area grows from about
9,300 km² at +2 °C to about 19,500 km² at −3 °C and about 37,400 km² at −8 °C, while the
range crest stays near 4,200–4,800 m. Stills: [warm](../img/user-guide/glacier-warm.png) ·
[cold](../img/user-guide/glacier-cold.png).*

## What you are seeing

The range runs east–west across the middle of the square. In the warm frame only the highest
crests hold ice, as separate white patches. As temperature falls the patches grow, join along
the crest, and then march downhill: ice fills the heads of valleys and pushes tongues toward
the foreland lakes (blue) on both sides. Rivers (thin blue lines) still drain the lowland, but
near the range they now start from ice margins instead of open slopes.

This is the separate mountain-range model behind `/range` (`range_model.py`). It shares
nothing with the planet simulation and saves nothing; the server holds one range in memory.
Its grid is a 1,000 km square (500 m, 1 km, or 2 km spacing), and tectonics, flexure and
climate run on a coarser 4 km grid while drainage, ice, river erosion and sediment run at full
resolution.

## The glacier march

Snowfall and melt come from a sinusoidal year with a 6.5 K/km lapse rate and a degree-day
factor (`range_climate.py`). Snow that cannot melt in a year flows downhill as a balance flux.
The model inverts Glen's law for that flux and the surface slope to get ice thickness, spread
over a valley-wide parabolic section, all inside the Rust surface step
(`backend/rust/src/range.rs`). That is why cooling does more than whiten the peaks: thicker
ice flows faster and farther, so the margin advances even where no new snow fell directly.

Two limits matter when you read the GIF. Ice and rivers are in equilibrium with each step's
climate, so an advance shorter than one step (5,000–50,000 years) is not resolved. Glaciers
also do not overdeepen their beds, so there are no cirque or finger lakes behind the margin.

## Erosion and deposition by ice

- **Abrasion is proportional to ice speed.** Fast ice at the bed planes and quarries the
  valley floor and walls; slow, thin ice near the margin barely touches them. Erosion is
  therefore strongest under the thick trunk ice, not at the snout.
- **Meltwater moves the debris.** Subglacial and marginal melt joins the river system, which
  carries sediment downstream up to a capacity proportional to discharge and slope. Where the
  slope dies at the valley mouth or in a lake, the load drops out: that is the deposition that
  builds outwash plains and fills foreland basins.
- **The crust answers the load.** Each step the plate bends under the net change in load —
  new crust, minus what ice and rivers carried away, plus what they left behind — with an
  elastic thickness of 25 km. Loading sags the foreland into basins; unloading rebounds it.
  Crust standing above 5 km also spreads outward under its own weight, conserving volume.

On the planet itself, glaciation lives in `hydrology.py` with the ice-sheet sweeps in
`hydroclimate/_glacier_rust.py`. Frozen water is tracked in physical units: the interim
glacier account (`World.glacier_water_account_m3`, `glacier_water_ledger`) books frozen
precipitation and releases in cubic metres of water, and each body's ice ledger closes
accumulation against surface and basal melt, calving, and overflow — see [Ledgers](ledgers.md).
Lake caps can hand their ice to a glacier by mass, and the lake and glacier ledgers book the
same volume on both sides of the transfer.

## Try it

Open `/range`, set **Temperature shift** to +2 °C, step about 1.2 million years, then lower it
in two jumps to −3 °C and −8 °C, stepping the same span each time. Watch the crest patches
join first, then the valley tongues. The panel's **Glaciers** readout gives the ice area in
km²; compare it with the biggest river, because meltwater discharge peaks later than the ice
area does.

## Detailed reference

- [Mountain-range view](../mountain-range.md) — grid, one step, channel widths, sensitivity
  to step and grid, limits.
- [Hydrology and glaciation](hydrology.md#glaciation-hydrologypy) — planet-scale ice, lake
  ice, and the handoff between lake caps and glaciers.
