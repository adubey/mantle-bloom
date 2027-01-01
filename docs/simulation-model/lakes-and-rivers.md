# 3. Lakes and rivers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Glaciers](glaciers.md) · Next: [Wind and rain](wind-and-rain.md)

![The mountain-range view at the start, before any step. The land is low and rolling, with no rivers or lakes yet.](../img/user-guide/range-initial.png)

*The range view starts like this: low rolling land, no range yet, and no water moving. Rivers and lakes only appear once the world is stepped and rain has somewhere to go. Everything below is what grows from this flat start.*

## Rivers and lakes at a glance

Water always runs downhill, so look at the low ground first. Short steep streams pour off the range on both sides. On flat ground they join into fewer, bigger rivers. Where the ground dips into a bowl, water stops and makes a lake. The lakes in the picture sit in the flat ground next to the range, because the crust there sags under the range's weight and makes a bowl.

Three words help with everything that follows. A **basin** is all the land that drains into one low spot. A **catchment** is all the land upstream of a point on a river. **Discharge** is how much water passes a point each second, like counting buckets per second on a huge scale.

## How rivers work

Rain falls, some soaks away or dries back into the air, and the rest starts downhill. Each patch of ground sends its water to a lower neighbour, and the amounts add up as streams join. A trickle on a hillside can become a great river by the time every side stream has joined it.

Rivers also hold water back for a while. A long slow reach acts like a wide pipe full of water, so the river keeps flowing after rain stops. Fast steep reaches pass water on quickly.

The River Inspector draws this whole network and reports how much water each reach carries. On screen, big rivers are drawn wider than small ones, and small streams are widened on purpose so you can see them at all. At true scale most would be thinner than one pixel.

![Flat lowland after stepping, cropped so no mountains are in frame. Rivers cross the flat land and end in lakes.](../img/user-guide/lakes-flat.png)

*Later, the same lowland carries rivers and lakes. This crop of the stepped range view keeps mountains out of frame on purpose: on flat land, slope is tiny, so water spreads, joins slowly, and stops in every dip.*

## Why lakes and rivers need their own clock

Rivers answer rain in hours to years. Lakes fill and spill in years to centuries. A geological step is far longer than either. If rivers were advanced one geological step at a time, a river would have to carry a million years of rain in a single lurch, and lakes would fill and empty without ever showing the level between.

So water, like ice, runs on a faster clock inside the step. The step hands down a year's worth of average rain, and the rivers and lakes settle toward the pattern that rain would maintain: channels carrying their settled discharge, lakes at their settled levels, spills running where they must. The planet step then works with the settled pattern.

## What convergence means here

The settling repeats passes over the network, moving water downhill, filling basins, and spilling what overflows. After each pass the calculation asks how much the stored water changed. When the change per pass falls below a small limit, the network is called **converged** and the passes stop. Converged water is not perfectly still. It means what is left unsettled is smaller than the limit, and far smaller than the water actually moving.

This is also why a freshly loaded world can look briefly odd. Its saved rivers describe the last settled pattern, and one step is needed to settle them against the current rain again.

## How this compares with other models

River-routing tools for real landscapes usually work from a fixed height map and compute flow once, in fine detail. They do not have plates moving under the rivers. Earth-system models run rivers on weather time steps of hours to days, at enormous cost, and cannot afford geological spans.

Mantle-Bloom trades both extremes away. Its rivers are cruder than a dedicated routing tool's and its weather is a yearly average, but its rivers live on moving plates for millions of years, and lakes are tracked as real stored bodies whose filling and spilling the erosion model can spend.

## How lakes work

A lake is not just blue paint on low ground. Each lake is tracked as its own body with its own water level. Rain and rivers fill it, the sun dries it, and when it fills to its lowest rim it spills out at that one low point, called the **spill point**.

Lakes join into families. A small high lake spills into a bigger one below, which may spill again, until the water reaches the sea or a bowl with no exit. A lake with no exit usually turns salty and shrinks in dry climates, because water leaves only by drying into the air.

Not all water below sea level is sea. If a bowl is cut off from the ocean, it holds a lake even if its floor is below sea level. It only becomes sea when water can flow in from the ocean.

![Elevation view of Earth. Low green lowlands and pale shallow coasts are where rivers gather and lakes sit.](../img/user-guide/lakes-rivers-world.png)

*On a whole planet the pattern repeats: lowlands collect drainage, highlands shed it.*

## Rain that goes underground

Not all rain runs over the surface. About 60% of the water in an average river arrived as groundwater first: it soaked in, moved slowly through the ground, and seeped into a river further on. Because groundwater does not follow the surface, a closed basin does not collect all of its catchment's runoff. Much of it passes underneath and comes up past the rim.

The model sends a share of each land node's rain runoff (60% in a new world) straight to the first node downstream of every closed basin, the point where the ground drains to the sea. Rivers there receive it, and the basin's lakes see less supply. The water is moved, not removed: it still reaches the sea or evaporates from the rivers. Where a basin's rim opens straight onto the sea, the water comes back as submarine groundwater discharge. The share is the "Rain that bypasses surface transport" slider in the Controls window; loaded saves keep it at 0% until you raise it. Snowmelt and glacier melt keep their surface routes.

Lakes also keep the sediment that rivers bring them. With lake sediment capture on (the default for new worlds), a lake traps all of the mud and sand that reaches it, instead of letting part of it pass to the sea.

## How water wears land down and builds it up

Fast water carries more rock waste than slow water. A steep mountain stream can move gravel, while the same water spread across a flat plain can barely move sand. So rivers cut where the land is steep and drop their load where the land flattens. That one rule explains a lot of the map.

In the mountains, rivers saw down into the rock and carve valleys. At the mountain foot, the load drops and builds a fan of sediment. Across plains, dropped sediment raises the flat land bit by bit. In lakes, fine mud settles to the bottom, so lakes slowly fill in and turn into flat lake beds. At the coast, the last of the load spreads into shallow water and can push the shoreline out.

Steep high ground also fails in landslides, more often where earthquakes have shaken it. Taking rock off a mountain lets the crust under it float back up, so much of the steepness survives to fail again. The model therefore works through a long step in slices of at most 10,000 years, shrinking each slope as rock leaves it and debris piles at its foot. It spreads each earthquake's fading effect over the years it actually covers. This keeps one long step close to many short ones, though not identical, because debris that slides a second time within a step is not followed.

Ice melt, rain, and slope all feed this system, so a colder or wetter world usually moves more rock. See [Glaciers](glaciers.md) for how ice does the same job with different tools.

The sea works on the land too, and on its own floor, with two limits that keep it realistic. A coast is only a thin line across a map cell about 100 km wide. Waves and frost cut back the cliffs on that line, so averaged over the whole cell they lower it by only tens of metres in a million years. Under the sea, mud and sand lie still on gentle ground. The floor only slides and wears away where it is steeper than about 2 km of drop from one cell to the next, such as the edge of a continent or a young volcanic range.

For scale, Earth's rivers and ice carry somewhere around 8 to 10 cubic kilometres of rock into the sea each year.

## Sources and further reading

River speed in the model follows the measured relation in [Raymond et al. (2012)](../simulation-model/other.md#bibliography), which links a reach's mean velocity to its discharge. How rain splits between runoff and drying follows the Budyko framework, in the form given by Fu, which balances available water against available energy. The full range picture behind the crop above is `range-rivers-lakes.png` in this guide's image folder.

## Try it

Open the Lake Inspector and pick a lake. Find its spill point, then follow the chain of lakes below it to the sea. Then open the River Inspector at the same spot and watch discharge grow as you move downstream.
