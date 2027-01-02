# 6. Biomes

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Oceans](oceans.md) · Next: [Lithosphere](lithosphere.md)

![Biome map. Dark green is wet forest, pale tan is dry land, and white is ice. Warm colours near the equator grade to cold poles and cold high ground.](../img/user-guide/biome.png)

*Dark green is wet forest, tan is dry country, and white is ice. Temperature, from [Wind and rain](wind-and-rain.md), together with rain decides which colour each place gets.*

## The living cover at a glance

A **biome** is a kind of living cover: desert, grassland, forest, tundra, and their kin. The model does not plant them by hand. It works each biome out from temperature and rain, the same two things that decide them on Earth. Hot and wet makes rainforest. Hot and dry makes desert. Cold makes tundra and ice, no matter how much snow falls.

Height sneaks in through temperature, because high ground is cold ground. That is why a tropical mountain can carry cold-country cover on its top while jungle laps at its foot. As plates move land into new latitudes, or lift it into colder air, the cover changes even if the rain stayed the same.

Forests also feed back into the weather. They breathe water vapour into the air, and some of that vapour falls again inland. A world that loses its forests can therefore get drier than its coasts alone would suggest.

## How closely does the model match Earth's climate?

![Earth's Biome view shows the Sahara in tan, tropical forests in dark green and a broad white patch of ice across high Asia.](../img/user-guide/biome-etopo-v2-settled.png)

*ETOPO Earth v2, seed 1, after 3,200 years of water and ice movement, in the Behrmann equal-area projection. Notice how far the white ice cover extends across the high ground north of the Himalayas.*

The **Köppen–Geiger** system groups climates by temperature, rainfall and how they vary through the year. On this Earth, the Biome view matched the full climate class at **15,915 of 47,637 land locations** on [Beck and colleagues' 1991–2020 map](https://doi.org/10.6084/m9.figshare.21789074.v2).

| What counts as a match? | Result |
|---|---:|
| Both maps give a location the same class, such as tundra (ET) | 33.41% |
| Both maps agree on the broad group. Tundra and ice cap both count as polar. | 63.01% |
| Similar warmth, moisture and seasonality earn partial credit | 75.09% of possible credit |

**How the experiment worked.** The model held Earth's bedrock fixed and let water adjust to the simulated climate in 100-year steps. As [glaciers](glaciers.md) and lakes gained or lost water, sea level changed. The model recalculated climate every 1,000 years.

After each step, the model looked back over the last 1,000 years. For glacier water and lake water separately, it checked both the net change and the gap between the highest and lowest totals. Both had to stay within 1% of the corresponding average.

The water stores first passed these tests after **3,200 years**. Glaciers held the equivalent of 16.37 million km³ of liquid water, and sea level stood 8.25 m above the model's zero.

The scorer then recalculated climate on that geography. It sampled 160,000 points spread evenly over the globe and scored every point the reference map marked as land. That includes 3,609 places the model showed as ocean, which counted as misses.

**Where the maps disagree.** The model labelled 10.09% of reference land as ice cap (EF), close to the reference map's 9.37%. Yet it found only 3,116 of the 4,462 reference ice-cap locations (69.83%). It showed 1,328 of the missing locations as ocean.

Outside the scorer's Greenland and Antarctica boxes, the Biome view labelled **1,445** points as ice cap. Beck's map labelled **42**, and the maps agreed at 38 of them. Of the 1,407 places where only the model showed ice cap, 948 were tundra on Beck's map.

The Biome view also assigns EF to glaciers and permanent lake ice. Of those 1,407 extra ice-cap labels, 1,399 fell on visible grounded ice. The [regional glacier study](../../analysis/exploration-etopo-v2-glacier-excess/README.md) measures how much of each cell ice covered and shows where the model grew too much ice.

**Limits.** The global water totals can settle while individual glaciers still move. The separate [rainfall recycling](wind-and-rain.md#where-rain-comes-from) calculation still fluctuated after eight passes. The average absolute change in rainfall across land was 2.44% of the previous pass's mean, above the 0.5% stopping threshold. The table reports that eighth pass on one Earth.

[Run settings and measurements](../data/etopo-v2-koppen.json) · [Map source and reproduction steps](../img/user-guide/README.md#settled-etopo-earth-v2)

Compare [these scores with the original ETOPO Earth run and World Orogen](../model-comparisons.md#climate-on-modern-earth).

## Resources

The resources view marks where useful materials sit. Volcanoes, old mountain belts, and craton edges are the kinds of places that concentrate them, because those are the places where rock was melted, squeezed, or cracked and fluids could move through it. Young flat plains usually have little to show.

Treat the map as a story about the rock's past. A rich patch in the middle of nowhere should make you ask what happened there. Usually the answer is an old collision or a plume that has since gone quiet, both of which you can check in [Lithosphere](lithosphere.md).

## Soil

The soil quality view shows how good the ground is for growing things. Soil is made by rock wearing down and living things mixing the crumbs. Old stable land has had time to build deep soil, but very old soil in wet tropics can be leached thin and poor. Fresh volcanic ground starts raw and improves. Steep ground loses its soil to erosion about as fast as it forms, which is why mountain farms cling to valleys.

Soil closes a loop. Good soil holds water and feeds denser cover. Denser cover returns more vapour to the air and protects the ground from hard rain. Strip the cover and the soil washes away, which thins the cover further.

On worlds with non-solar stars or edited vegetation albedos, usable photosynthetically active radiation (PAR, 400–700 nm) scales organic soil productivity once, after the riparian clip, using `vegetation_albedo_short`. Changing `vegetation_albedo_long` affects thermal absorption on covered land without changing PAR productivity.

## Reading the maps

A desert under wet winds means a rain shadow or a cold current, not a mistake. Green poles mean a warm world setting or land that drifted there in a hot age. Rich resources with no mountains nearby mean old mountains, now worn flat. Check the crust map to confirm.

## Sources and further reading

The climate classes behind the living cover follow the Köppen-Geiger scheme as mapped by [Peel, Finlayson, and McMahon (2007)](https://doi.org/10.5194/hess-11-1633-2007), the standard world map of those classes. See the [Bibliography](other.md#bibliography).

## Try it

Find the largest desert on the combined map. Use the wind and temperature maps to name its cause before you look anything up: sinking dry air, a rain shadow, a cold current, or cold itself.
