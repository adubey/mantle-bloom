# 2. Glaciers

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Plates](plates.md) · Next: [Lakes and rivers](lakes-and-rivers.md)

![Glacier march in the mountain-range view. As the temperature drops, small snow patches join into one sheet of ice that spills down the valleys.](../img/user-guide/glacier-march.gif)

*Watch the white patches. At first only the highest peaks hold ice. As the air gets colder, the patches join along the crest, and then tongues of ice march down the valleys toward the blue lakes. Ice covers about 9,000 square kilometres in the warm frame and about 37,000 in the cold frame.*

## Ice on the march

This is the mountain-range view, a separate small world that shows one range where two plates collide. It is a 1,000-kilometre square, and you can change its temperature with one slider. That makes it the easiest place to watch glaciers work.

A **glacier** is a river of ice. Snow falls on high ground, and in a cold year not all of it melts. The snow that stays gets buried by next year's snow, packs down into ice, and slowly flows downhill under its own weight. The front of the glacier, where ice arrives faster than it melts, is said to advance or march.

As the temperature drops in the animation, the line above which snow survives moves downhill. Ice that was stuck on separate peaks joins into one sheet. The sheet then flows, because thick ice flows faster than thin ice, so the front pushes into valleys that get no extra snow at all.

## How ice wears the land down and builds it up

Moving ice is a powerful tool for wearing land away. Ice scrapes the bed it slides over, and rocks frozen into its base act like teeth on a file. The fastest ice, under the thick middle of the glacier, does the most scraping. Slow thin ice at the edges does very little. This is why glaciated valleys are often wide with steep sides, like a bathtub rather than a V.

A glacier does not destroy the rock it scrapes up. It carries the rubble along and drops it where the ice melts or slows. Meltwater streams then sort that rubble and spread it out. Where a valley meets flat ground, the water slows, drops its load, and builds a fan of gravel and sand. Lakes trap even more of it.

The weight also matters. A thick sheet of ice is heavy, and the crust bends down a little under it. When the ice melts, the crust slowly springs back up. So a glaciated land can rise after the ice leaves, even with no plate push at all.

## Why glaciers need their own clock

A geological step in this model lasts thousands to millions of years. A glacier answers a cold snap in years to centuries. If ice were marched forward in geological steps, each step would smear centuries of advance and retreat into one jump, and the ice would always be wrong for the climate that made it.

So glaciers run on a faster clock inside the step. The step hands ice a climate, ice settles toward the shape that climate would maintain, and the settled ice is what the rest of the step sees. The range world makes the settling visible: step it cold and the ice does not teleport to its new size. It thickens, flows faster, and the front marches.

## What convergence means here

Settling raises a question: when is the ice done settling? The answer used here is **convergence**. The ice calculation repeats its passes, and after each pass it asks how much changed. While the change is large, it keeps going. When the change per pass falls below a small limit, it calls the ice converged and stops. Converged does not mean exact. It means further passes would change the picture by less than the limit, so the remaining error is smaller than other errors already accepted.

Even a nearly settled sheet can still gain snow. If no ice melts, breaks off or spills away to balance that snow, the model keeps advancing the ice so the new snow has somewhere to go. This can take more passes than the limit chosen in Time settings.

The same idea appears in the lake and river settling in the next page. Fast systems converge inside the step; slow systems, like the plates themselves, simply take the step.

## How this compares with other models

Dedicated ice-sheet models march ice forward in small time steps of their own, tracking temperature inside the ice and how the bed bends and rebounds over thousands of years. They resolve advances and retreats that this model smooths away.

Landscape models often skip flowing ice and treat glaciers as extra erosion in cold places. Mantle-Bloom sits between the two: ice really flows downhill and its thickness comes from that flow, but it is settled to each step's climate rather than marched year by year.

## Ice on the whole planet

The same story runs on the full planet, in a simpler form. Snow that survives the summer becomes ice, ice flows toward lower ground, and meltwater joins the rivers. Lakes can freeze over in winter. A frozen lake still counts as a lake, and its ice cap can join a glacier that grows over it. Cold poles grow ice caps, and when the planet cools, those caps march toward the equator just as the range ice marches downhill.

Snowfall and melt on a glacier depend on the air at its surface.
[Climate sampling](../../backend/app/hydroclimate/erosion.py) uses the
atmospheric temperature estimate over a wet climate cell, even when the
water below is warmer. That matters on a grounded marine sheet and where
a coarse grid misses a headland. Over a dry cell it uses the local air
temperature, which blends in neighboring water temperatures. That blending
can warm a dry cell even when grounded ice covers its wet neighbors.
The model corrects from the sampled height to the actual bed
at 7.5 °C per kilometre, then accounts for the change in bed deflection
and the thickness of the ice. Lakes have a separate correction to their
water surface. On bare ground the rain and snow split uses the corrected
air temperature. Evaporation and river losses still use the climate
cell's temperature. This can matter on steep terrain.
[Sea ice](oceans.md) has its own balance.

At a marine ice front, water can melt the exposed face. The model has
no separate calculation for that face. It estimates the effect by mixing
the usual water forcing into the glacier temperature at the beginning
of a hydrology step. An exposed straight front faces open water on half
its sides. At that share of open neighbors or more, the model uses the
full water forcing. A wet node that falls in a dry climate pixel
still uses that pixel’s ocean temperature estimate as the water end
of this mixture. A sheltered inlet gets proportionately less. Ice
surrounded by grounded ice or land uses air alone. Ice advancing into
open water feels the full water forcing for the rest of that step.
A retreating front likewise leaves newly exposed ice on its previous
forcing until the next step. The ocean estimate is annual, even under
floating sea ice. Both approximations can affect retreat. The model
also treats that water temperature as if measured at the bed. It applies
the full ice thickness when cooling the mixture up to the surface. On
a bed 400 m below sea level, this makes a fully exposed front 3 °C
colder than starting the water contribution at sea level. That can
underestimate melt on deep fronts.
Snow falling on uncovered sea never adds to the glacier.

Land glaciers can push onto shallow ocean shelves down to **500 m of water**, measured from sea level to the seafloor before the ice weighs it down, as long as the ice is thick enough to rest on the bottom. In deeper ocean, grounded glaciers stop and break off as icebergs (**calving**) instead of marching across the deep seafloor. Small islands surrounded by deep water have a lower thickness limit so they cannot pile up unrealistically tall slabs of ice; any extra snow breaks off into the sea.

The 500 m limit is a simplified shelf edge suited to the planet grid: real grounding lines can sit deeper in narrow troughs, and floating glacier shelves are not modeled as moving ice. Low inland basins that are cut off from the ocean can still hold grounded ice, and floating sea ice is tracked separately. Older saved worlds that already contain ice on the deep ocean floor calve it cleanly on their next glacier step.

Where does rain or meltwater go on a glacier? Where the ice is frozen to its bed, water follows the slope of the ice surface. In a hollow it first tries the ground’s drainage route. Where the bed has thawed, water can flow beneath the ice. There, both the height of the bed and the pressure from the ice above it drive the flow.

If a hollow or a flat patch still traps water on cold ice, the model looks for the lowest pass out. It works back from the glacier’s edge and from routes that already drain, keeping those routes intact. It measures each pass by the highest surface along the way, using bed height plus local ice thickness up to the edge or a draining thawed bed. On a flat, each new cell points to one that already has a way out. This prevents loops.

The model assumes the water crosses the pass within the step. It does not calculate how long a pool on the ice would take to fill or how much might freeze again. At the edge, water joins [ordinary drainage](lakes-and-rivers.md), where lakes can hold it until they fill. A low point on ice resting on the seabed can also deliver water to the ocean. If there is no route, the water enters ordinary drainage where it fell or melted. The [drainage diagnostics](../../backend/app/hydroclimate/hydrology.py) report that volume as `unresolved_m3`.

Surface melt allocates positive degree-days snow-first: snow melts at **4 mm water-equivalent per degree-day** scaled by the snow spectral melt gain (`snow_melt_gain`, derived from `snow_albedo_short` and `snow_albedo_long`), and any remaining degree-days melt exposed ice at **8 mm water-equivalent per degree-day** scaled by the ice spectral melt gain (`ice_melt_gain`, derived from `ice_albedo_short` and `ice_albedo_long`). Bare lake ice and sea ice use `ice_melt_gain` directly (lake ice uses a single lumped melt rate with no separate snow-first allocation for snow retained on the cap). When both snow albedos are set to `1.0` (`snow_melt_gain = 0`), snow stops melting and shields any underlying ice from surface ablation until snow is absent; exposed ice with no snow cover continues to melt using `ice_melt_gain`.

One limit is worth knowing. The model treats ice as settled into each step's climate, so a march shorter than one time step will not show. Glaciers also do not dig below their own bed level in the range model, so the deep finger-shaped lakes that real glaciers leave behind do not appear there.

## Sources and further reading

Snow and ice melt here follow the degree-day idea reviewed by [Hock (2003)](https://doi.org/10.1016/S0022-1694(03)00257-9) and measured by [Braithwaite (1995)](https://doi.org/10.3189/S0022143000017846): melt is counted from warm days above freezing, scaled by a factor fitted to real glaciers. How fast ice erodes its bed follows the field evidence collected by [Cook et al. (2020)](https://doi.org/10.1038/s41467-020-14583-8), with an Alpine case in [Herman et al. (2015)](https://doi.org/10.1126/science.aab2386). Settling fast ice inside a slow climate step follows the asynchronous coupling idea of [Pollard et al. (1990)](https://doi.org/10.3189/S0260305500008685). Sea-level bookkeeping for marine ice follows [Goelzer et al. (2020)](https://doi.org/10.5194/tc-14-833-2020), and the great ice-age volumes are [Lambeck et al. (2014)](https://doi.org/10.1073/pnas.1411762111). Full entries are in the [Bibliography](other.md#bibliography).

## Try it

In the range view, set the temperature shift to a warm value and run the world forward. Then lower the temperature in two steps and run the same span again. Compare the glacier area readout with the biggest river. The river often peaks later, because it takes time for a bigger glacier to melt more water.
