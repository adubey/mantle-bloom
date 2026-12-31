# 5. Oceans

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Wind and rain](wind-and-rain.md) · Next: [Biomes](biomes-resources-soil.md)

![Ocean currents map. Teal arrows are broad slow flows, red arrows are warm fast flows along coasts, and blue arrows are cold flows.](../img/user-guide/ocean-currents.png)

*The arrows curl into big loops called gyres. Red marks the warm fast limbs along western coasts, and blue marks cold returns.*

## Currents at a glance

Ocean water moves. Wind drags the surface, the planet's spin bends the flow, and continents block it. The result is a set of huge slow loops, one or more in each ocean basin. Water crawls across the middle of a gyre, then races back along the western edge of the basin in a narrow fast current, the way water jets along one side of a stirred bowl.

The famous pattern on Earth is the Gulf Stream in the Atlantic and its twin in the Pacific. They carry warm tropical water toward the poles. The cold flows that complete each loop bring chilly water back toward the equator.

## When does the ocean freeze?

A warm annual mean can hide a freezing winter. The sea must first lose the heat
stored above the freezing point of seawater (−1.8 °C). Warm currents delay
freeze-up. A cold current can give ice a head start, even if snow on the
neighbouring coast melts every summer. Ice on land has its own
[accumulation and flow](glaciers.md).

[Sea ice](../../backend/app/hydroclimate/sea_ice.py) is a seasonal estimate.
It changes the appearance and biome of the ocean without moving water between
stores. Each orbit supplies freezing degree-days from sea-level air with
maritime seasons and the climate snapshot's ice-age cooling. Subtract the
positive sea surface temperature excess above −1.8 °C times the ocean's
120-day relaxation time once, limited to the days the moderated cycle spends
above seawater freezing. Water that never warms has no annual heat charge
to pay. Currents enter through the sea surface temperature.
Remaining degree-days drive Stefan growth, which scales with their square root.

Summer over ice uses an approximation to the influence of nearby open water.
The positive difference between local equilibrium water and air temperature
is multiplied by the response of a first-order reservoir to seasonal heating,
`1 / sqrt(1 + (2π × 120 / days_per_orbit)²)`, and the mean of a positive
half-sine, `2/π`. The peak increment is capped at one seasonal amplitude.
Adding half the increment to both the mean and the swing for the melt
calculation keeps the winter low fixed. This estimate does not resolve heat
storage through successive years or drift of sea ice.

Ice is perennial when growth exceeds exposed-ice melt above 0 °C plus basal
melt from 2 W/m². Otherwise the model estimates time under ice from the
remaining fraction of winter cooling and the share of the warm season needed
to melt the ice. Basal melt acts from freeze-up onward. The remaining
ice melts under both surface and basal heat, with surface melt spread
uniformly across the time outside winter. Time
above zero in the moderated cycle is reserved for thaw. When the cold season
lasts all year, basal melt alone limits seasonal duration. Half a year of
coverage qualifies for the polar sea-ice biome. The map can soften the edge.
Grounded ice takes precedence. A marine glacier keeps its ocean connection
for the water budget, but the climate cache and Stats exclude it from the
Polar Sea Ice class. New solves test grounding at the climate snapshot,
including the correction for bed deflection. When [loading older saves](../save-compatibility.md),
the model uses the saved plates for grounding and keeps the cached ocean mask.

## Why currents matter for the land

Currents carry heat, and heat changes weather. Warm water offshore evaporates more, warms the air, and often makes the coast wetter and milder. Cold water offshore chills the air and can leave a coast dry even with ocean right there. Some of Earth's driest coasts sit next to cold currents.

The model solves surface currents and sea-surface temperature on the planet's ocean cells and uses that temperature in its rain and temperature maps. So if you change the shape of an ocean basin, you change the currents, and then the rain on nearby land changes too. The ocean is not a blue backdrop. It is part of the weather machine in [Wind and rain](wind-and-rain.md).

Currents also need a joined-up ocean. Water that is cut off in a basin below sea level is a lake, not sea, and no current runs through it. See [Lakes and rivers](lakes-and-rivers.md#how-lakes-work).

## The sea floor and sea level

The floor under the ocean is the top of the same rock columns that make the land. New ocean floor near a spreading gap sits high, because it is hot. As it ages and cools it sinks, so old deep basins are far from the places where new floor is made. Thick light crust floats high and thin dense crust sits low, which is the main reason continents stand above the sea at all. That balance is explained in [Lithosphere](lithosphere.md).

Sea level itself can rise and fall for the whole planet at once, for example when ice caps grow and lock up water on land. A falling sea can join islands to a continent and turn shallow sea into dry plains. A rising sea can drown low coasts and cut new straits, which then reroutes the currents.

When the global ocean reaches a low pass (sill) into a dry or partly filled closed basin below sea level, the connected ocean capacity jumps at that sill. During step evolution, if the ocean's available water falls inside that jump and there is enough free room above any existing lake water, ice, and river water in the receiving basin, the model holds the open ocean just below the sill and tracks the spill water as an end-of-step shoreline fill (`partial_ocean_fill`). It is cleared at the start of the next sea-level solve rather than transferred into inland lake storage, so it does not alter climate maps or lake ledgers; once enough water arrives to fill the basin to the sill, the basin joins the connected ocean normally. If an inland lake in the receiving basin already fills or exceeds the sill cavity, the solver refuses to double-count that volume and leaves the residual visible.

## How this differs from other climate models

In research climate models such as **CESM** the ocean is a full partner. It is divided into boxes like the air, stepped forward in time, and allowed to store heat for centuries, surge, and mix warm surface water with cold deep water. Currents there are an outcome of the whole coupled calculation.

Here the ocean is a thin upper layer of water on the planet's coastal-grid cells, driven by the winds and spun up for a short season (about half a year) on the current basins. The solver conserves water, lets the planet's spin turn the flow (the wind's drag on the water uses a fixed air density, whatever the planet's surface pressure), includes bottom drag and lateral mixing, carries surface heat with the currents, and relaxes temperature toward the latitude baseline while upwelling brings cooler deep water to the surface. It does not carry a full deep circulation or remember heat from past centuries; currents and sea temperature are rebuilt from the present surface and winds.

While the world is stepping, not every step pays for the full spin-up. Coasts move far less than
one ocean cell in a few thousand years, so most steps start from the last step's currents and sea
temperature and let them adjust for 10 simulated days. Once a million years have passed, one step
lets them adjust for the full half year instead, still starting from where they were, so the
currents don't lurch. The ocean is only spun up again from still water if more than 5% of its cells
have flooded or dried, a strait has opened or closed, or the winds or sunshine have changed much.
A single step of a million years or more always gets the full half year.

The reason is the same bargain as in [Wind and rain](wind-and-rain.md): the basins themselves are being rebuilt by plate motion, so the currents must be cheap enough to redraw whenever a strait opens or a sea closes. The spin-up is kept short and runs on an equal-area grid like the winds and rain so a moving world can still afford to resolve it. That ocean grid is coarser than the map you see, so its currents and sea temperature are smoothly blended onto the climate grid rather than drawn as coarse blocks. A higher-resolution ocean solver is available as a birth choice in the Generate World dialog; it resolves sharper coastal currents at a higher solve cost.

If the ocean grid is too coarse to connect any water cells, the model tries the finer
moisture grid. If no two ocean cells share an edge there either, the water stays still
and the sea surface keeps its local baseline temperature.

## Tidal mixing

Earth's own tides are already built into how the ocean is tuned. If a world has
stronger tides than Earth (more, bigger or closer [moons](making-and-tuning.md#moons-tides-and-wobble)),
the solver also stirs some deep water into the surface layer. That cools the sea
surface most where warm water sits over cold, and hardly at all near the poles.

For the tidal index `T`, the extra mixing strength (a diffusivity, in m²/s) is
`κ = κ₀ × 3x/(3 + x)`, with `x = max(T − 1, 0)` and `κ₀ = (60 m)² / 720 days`
(about 5.8 × 10⁻⁵ m²/s). It never passes three times `κ₀`. This is a tuned stand-in
chosen to give a modest cooling, not a calculation of tidal energy: the model has
no layered deep ocean to say where that energy goes.

Each ocean cell at least 120 m deep (two 60 m surface layers) exchanges heat with
the fixed temperature of the water below, or with the cell's own equilibrium surface
temperature if that is colder. So tides never pull a cell above its equilibrium
temperature; a cell that currents have left colder than that can warm toward it, and
the tally records heat coming up as well as going down. Without sunlight
or currents, the difference shrinks as `e^(−κ t / h²)`, where `t` is time and `h`
is the 60 m layer. Shallow shelves are left alone. The solver keeps a tally of the
heat handed downward, so nothing disappears unrecorded. There is still no deep
circulation, and tides here move no water.

## Reading the map

A gyre with no fast red limb usually means a wide open basin with no coast to squeeze against. Arrows that seem to cross a coastline are a drawing aid near coasts, not water flowing over land. Real currents stop at land. If a warm current flows past a dry coast, look inland for a mountain wall before blaming the ocean.

## Try it

Pick an ocean basin and trace one full loop with your finger. Note where the loop runs fast and warm, and which coast that warms. Then check that coast on the rain map.
