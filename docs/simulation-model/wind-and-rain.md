# 4. Wind and rain

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Lakes and rivers](lakes-and-rivers.md) · Next: [Oceans](oceans.md)

![Rain map of an Earth. Dark blue over the ocean is wet air, and the paler land shows where less rain falls.](../img/user-guide/rain.png)

*Dark blue is the wettest air. Much of it sits over warm ocean. A lot of that water never reaches deep into the land, and the maps below explain why.*

![Wind map. Long white arrows show the main surface winds.](../img/user-guide/wind.png)

## Wind and rain at a glance

The white arrows are the planet's main winds. Winds blow because the sun heats the equator more than the poles. Warm air rises near the equator, spreads toward the poles high up, sinks in the dry belts, and flows back along the ground. The planet's spin bends these flows sideways, which is why the arrows curve.

Mountains push back. Air that meets a range must climb, spill around the ends, or slow down. Rough land also drags on the wind more than smooth ocean does. So the wind map already knows where your mountains are, even before any rain falls.

The model works out the winds for the two opposite seasons of the year and blends them. A tilted planet gets different summer and winter patterns. A planet with no tilt gets one steady pattern instead.

## Where rain comes from

Air over warm ocean picks up water vapour, the invisible gas form of water. Vapour alone is not rain. Air must cool for the vapour to turn back into droplets and fall. The surest way to cool air is to make it climb, because air cools as it rises.

That is why coasts facing the wind are wet, and why the windward side of a range is wettest of all. Air climbs the range, cools, and drops its water. By the time the air crosses the crest and sinks down the far side, it has little water left, and sinking air warms and dries further. The dry land in the lee of a range is called a **rain shadow**. Move a range with plate motion, wait, and the desert moves too.

Plants give some water back. Forests breathe water vapour into the air, and that vapour can fall again further inland. The model counts this recycling, so a large wet forest can help keep land wet far from the sea.

The moisture calculation represents each grid cell with a lower air reservoir and an upper
reservoir. Each holds water vapour and cloud water. The lower reservoir holds 42.5% of the
air column, which on Earth is 4,871.88 kg/m² (an equivalent mixing depth of 4,059.9 m at
1.2 kg/m³). Ocean evaporation enters it; both layers use the same seasonal wind direction,
scaled to 0.7 below and 1.6 above. The calibrated moisture calculation multiplies the input
wind speed by 2.4 before applying those layer scales, including for evaporation. A
column-continuity correction balances their combined horizontal flow before water is
exchanged vertically. A 100,000-second
shallow-mixing time moves vapour between layers; cloud water moves with vertical air flow
but does not participate in shallow mixing. Rain from both layers is added before it is
passed to rivers, lakes and glaciers.

The amount that condenses depends on how close the local vapour is to saturation. The model
estimates a uniform humidity range within each grid cell, with half-width equal to 10% of
saturation or the cell-average vapour, whichever is smaller. A 1% background exchange lets a
small amount condense even when the cell average is dry. The calibrated condensation
timescale is 649.5 seconds and cloud fallout takes 885.8 seconds. Because rainout changes
with humidity,
the solver repeatedly linearizes the rule near its current estimate and solves a sparse
transport system for the correction. It uses a step that keeps vapour and cloud water
nonnegative, and stops when the original rainout rule and the global water ledger both
balance. This is a sequence of linear solves for a nonlinear atmosphere; it does not require
a single dense nonlinear solve. The positive relaxation fallback applies to a Newton
correction system; if the nonlinear closure itself fails its line search, iteration limit or
ledger check, the climate calculation returns an error rather than falling back to the former
linear-only closure.

The solver reuses the previous climate step's humidity as a starting guess. It checks that
guess against the current forcing and closure before accepting it; incompatible or malformed
cached state falls back to a cold start. Saves without cached humidity, including older saves,
also start cold. The warm start changes how quickly the solve reaches the answer, not the
rainout rule or water-balance checks. Two-layer coarse starts also keep the lower-boundary and
free-troposphere layers separate, including at the coarsest HEALPix resolution.

### Air pressure and gravity

The world's surface pressure and gravity set a simple atmosphere: a dry ideal gas, in
hydrostatic balance, at one temperature (about 294 K, chosen so Earth keeps 1.2 kg/m³).
From it follow four numbers the solvers use:

- **Air density**, proportional to pressure. Air is pushed toward low pressure with an
  acceleration equal to the pressure gradient divided by density, and drag and the planet's
  spin balance that push to give the wind. The model's pressure belts and warm-and-cold
  patches scale with the surface pressure, so at fixed gravity the two cancel: thicker air
  alone does not make stronger winds. Gravity does change how much a warm patch pushes.
- **Air mass in the moisture column**, which is what the humid lower atmosphere weighs. It
  grows with pressure, falls with gravity, and never exceeds the whole atmosphere (pressure
  divided by gravity).
- **Saturation.** The saturation vapour pressure `e` depends on temperature only. Together
  with the surface pressure `p` it gives the specific humidity, `0.622 e / (p − 0.378 e)`,
  and multiplying by the column's air mass turns that into water. In cool air, well below
  boiling, pressure nearly cancels: a thick atmosphere reports a much smaller humidity in
  g/kg but holds about the same water. `e` is capped at 90% of the surface pressure, so
  near boiling a thick atmosphere holds far more water than a thin one.
- **Evaporation**, the bulk exchange of the humidity deficit with that air.

Weathering was calibrated against the water in the column, so it rescales humidity by the
air mass; the change of units does not erode anything. The humidity map keeps its Earth
colour scale, so thin atmospheres can run off its top.

What this leaves out: air mass that varies from place to place, a moist lapse rate,
latent heat, convection, cloud radiation, ice-phase saturation, and gas constants that
depend on composition. Seasonal swings are still damped by a separate
[heat-capacity proxy](making-and-tuning.md), and ocean wind stress does not see air density.

For high-resolution winds (nside 128), the two-layer moisture solve runs on nested nside 32
parents, each representing 16 wind pixels. Surface inputs are area-averaged to those parents;
solved rainfall is distributed back to the 16 children using inverse-beta weights. Each
parent's mean rainfall is preserved before the field is area-remapped to the climate map.

The two-layer calculation and its Earth-tuned coefficients are evaluated on one saved Earth
snapshot. The selected rain-error candidate keeps near-Köppen agreement just above 70%, but
does not establish performance on evolved worlds or independent Earth data. The rainfall
comparison, Earth reference values and tuning limits are in
[analysis/issue1206](../../analysis/issue1206/README.md).

## Temperature

Temperature ties wind and rain together. High ground is colder than low ground at the same latitude, by about 6.5 degrees Celsius for each kilometre of height. That steady drop with height is why snow sits on tropical mountains. A colder planet-wide setting lowers temperatures everywhere, which grows ice at the poles and on peaks.

The temperature map mixes three readings. Over land it shows air temperature. Over open ocean it shows water temperature carried by currents. Over ice it shows the ice surface temperature. So a sharp colour change at a coast is expected, not an error.

## How this differs from other climate models

Research climate models such as **CESM**, and lighter ones such as **PlaSim**, divide the air into boxes stacked many layers high and step the weather forward minutes at a time, solving how air, water, and heat move and interact. Given enough computing, they can grow storms, seasons, and responses to changing gases. A single CESM run can take a supercomputer, and the ground under them stays fixed.

No model stepping minutes at a time can run for a million years. Mantle-Bloom therefore does not simulate weather at all. It computes the *pattern* weather averages into: winds for the two opposite seasons, blended into a yearly picture, and rain as a yearly average. There are no individual storms, no rainy weeks, and no year-to-year variation. Temperature comes from set baselines adjusted for sunlight, height, and effective grey optical depth (from either manual pressure/optical depth or the composition CO₂ proxy). On land, spectral absorption blends bare ground and vegetation using each cell's sampled vegetation cover (zero on ocean, lakes, visible glaciers, and bare soil), and the moisture solve restricts cover with land-only weighting so ocean children never dilute coastal land.

What it buys with that simplicity is a moving planet. Because one climate solve is cheap, the climate can be re-solved on new geography every geological step, and its rain can be spent by rivers, lakes, and ice that reshape the ground the next solve will read. The specialist models are better climates. This one is a climate that can keep up with its own mountains.

## Reading the maps

If land is dry under wet ocean air, look upwind for a range or a cold current. If one side of a range is green and the other is desert, you have found a rain shadow. Short bent arrows right at a coast are drawn for readability over a wider band than the model uses, so trust the open-ocean arrows most.

Rain is handed to the rivers and lakes each step, so it drives [Lakes and rivers](lakes-and-rivers.md). What falls as snow instead feeds [Glaciers](glaciers.md).

To see how well temperature and rainfall together reproduce Earth's climate zones, see the [Köppen–Geiger test on ETOPO Earth v2](biomes-resources-soil.md#how-closely-does-the-model-match-earths-climate).

## Try it

Find a range on the rain map and compare its two sides. Then check the wind map to see which side faces the wind. The wet side should face the incoming arrows.
