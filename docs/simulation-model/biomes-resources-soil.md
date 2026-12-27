# 6. Biomes

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Oceans](oceans.md) · Next: [Lithosphere](lithosphere.md)

![Biome map. Dark green is wet forest, pale tan is dry land, and white is ice. Warm colours near the equator grade to cold poles and cold high ground.](../img/user-guide/biome.png)

*Dark green is wet forest, tan is dry country, and white is ice. Temperature, from [Wind and rain](wind-and-rain.md), together with rain decides which colour each place gets.*

## The living cover at a glance

A **biome** is a kind of living cover: desert, grassland, forest, tundra, and their kin. The model does not plant them by hand. It works each biome out from temperature and rain, the same two things that decide them on Earth. Hot and wet makes rainforest. Hot and dry makes desert. Cold makes tundra and ice, no matter how much snow falls.

Height sneaks in through temperature, because high ground is cold ground. That is why a tropical mountain can carry cold-country cover on its top while jungle laps at its foot. As plates move land into new latitudes, or lift it into colder air, the cover changes even if the rain stayed the same.

Forests also feed back into the weather. They breathe water vapour into the air, and some of that vapour falls again inland. A world that loses its forests can therefore get drier than its coasts alone would suggest.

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
