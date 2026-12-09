# 8. Interfaces between layers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Lithosphere](lithosphere.md) · Next: [Ledgers](ledgers.md)

![Combined map. Colour shows the living cover, and shading shows the land height underneath.](../img/user-guide/combined.png)

*Every boundary in this picture is a place where two layers handed something to each other in the last step.*

## The cycle at a glance

No layer of the planet works alone. Plates make the ground. Climate reads that ground and makes wind and rain. Rain feeds rivers, lakes, and ice. Rivers and ice move rock and pile it up elsewhere. That moving load bends the crust, which changes the ground the plates carry. Then the cycle repeats.

This page names the hand-offs between layers. Most surprising behaviour comes from a hand-off, not from inside one layer, so this is the page to reread when a world does something odd.

## The main hand-offs

Plates hand ground height and water depth to climate. Climate works on wrapping map grids, so the plate ground is copied onto those grids first. Climate hands rain and temperature back to the land. Rivers, lakes, and ice take it from there and own the water while it is on land.

Ice and lakes trade water both ways. A lake freezes, its cap melts, or a glacier grows over the cap and takes it. Meltwater from ice joins the rivers. Nothing is allowed to sit in two stores at once, because that would count the same water twice.

The surface hands load back to the rock. Sediment piled in a basin, water in a lake, and ice on a range all weigh on the crust, and the crust bends a little under the weight. As the rock columns change thickness, the floating balance resets the ground height. See [Lithosphere](lithosphere.md).

The deep mantle hands force to the plates. Slow flow below drags plate bottoms, and plume heat thins columns from below. In return, plates that dive into the mantle hand their cold rock down as slabs.

The model hands everything to the maps. Each map view reads the same saved moment, so the rain map and the wind map cannot disagree within one step. The inspector views read the same moment in numbers and lists instead of colours.

## Rules that keep the hand-offs honest

Each job is done once and shared. River flow is worked out once per step, and rivers, lakes, and erosion all use that same answer. If each layer worked out its own flow, they could disagree and water could appear or vanish between them.

Stores ride with the plates. Water depth, ice depth, and river channels are written on plate tiles, so they travel as plates drift. A brand-new tile starts empty, because new ground has no past to inherit.

The word ocean means the same thing everywhere. Climate does not guess which low ground is sea. It asks the water layer, which knows which water joins the world ocean. A cut-off bowl stays a lake on every map at once.

Short-lived answers are not saved as facts. Flow direction and water speed are worked out fresh each step from that step's weather. Saving them would freeze yesterday's weather into the ground.

## A few code pointers

This page is the one place where naming code helps more than it hurts, because a reader chasing a hand-off needs to know where it lives. Climate sampling and the map grids live with the climate code (`hydroclimate/climate.py` and its wind and moisture companions). Rivers, lakes, and ice live in `hydroclimate/hydrology.py`, `lakes.py`, and `ice_sheet.py`. Column thickness and boundary change live in `lithosphere_plate.py` and `quad_tectonics.py`. Drawing lives in `render_image.py` and the inspector components. The accounts named on the next page are fields on the step's results, such as `lake_water_ledger` and `river_water_ledger`.

Read those names as addresses, not as explanations. The explanations are the pages around this one.

## When a hand-off is the problem

Rain falling on water that the map paints as land points at the sea-versus-lake decision. A river that survives on the wrong plate after a split points at how stores ride with tiles. Two maps that disagree in the same step point at drawing, not at the world, because the maps share one moment. The accounts in [Ledgers](ledgers.md) exist to catch the rest.

## Try it

Step a world once and switch between the rain, river, and elevation maps without stepping again. The wettest land, the biggest rivers, and the lowest basins should tell one consistent story.
