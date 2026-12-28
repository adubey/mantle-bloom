# 11. Maps and inspectors

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Tuning a world and imaginary worlds](making-and-tuning.md) · Next: [Limitations](other.md)

![Combined map. This is the everyday view: living cover colours over shaded land height.](../img/user-guide/combined.png)

## Views at a glance

A planet is too much to take in at once, so the app cuts it into views. Each view answers one question. The combined view answers the everyday question: what does this world look like? Other views strip the world down to one thing at a time, such as rainfall, rivers, or plate boundaries.

Most flat maps are drawn on a wrapping map projection that keeps areas fair, so a desert's size on screen matches its share of the planet. The globe views instead draw the planet's own tiles as a turning ball that you can drag. Dragging or zooming never changes the world. It only changes where you stand to look at it.

## The main views

The **elevation** view shows height and depth with colour and shading. It is the best first map for new land, because drainage, coasts, and rain shadows all follow height. The **biome** view shows the living cover worked out from temperature and rain, and the **combined** view lays that cover over the shaded height. All three are drawn in the browser as a tessellated WebGL mesh; the old server-drawn 2D versions are gone. See [Biomes, resources, and soil](biomes-resources-soil.md).

On the tessellated **Biome** and **Elevation & Biome** maps, land colours blend gradually across climate boundaries. The renderer averages nearby land rainfall over about half a moisture cell and mixes the colours of the climate classes that fit each place. A small dry patch surrounded by wet forest can look greener than its label suggests. The inspector and legend highlighting still use the discrete classes derived from the original rainfall. Rivers, glaciers and the simulation use the same climate data as before.

The climate views show temperature, rain, wind, currents, and humidity one at a time. They all come from the same worked-out moment, so they agree with each other. The wind and current views draw a few long smooth arrows along the main flow instead of one stubby arrow per cell. Long arrows are easier to read, but they are a smoothed sketch of the true flow, so trust them most in open country and open ocean.

A world only has that moment while it works climate out. Turn **climate and biomes** off in Controls and the world keeps moving its plates and reshaping its land, but its weather stops, so the last weather no longer fits the land. The app then does not show it: the biome, combined, and climate views are unavailable (the app falls back to the elevation map, and says why), the point inspector leaves climate rows blank, and lakes, rivers, and oceans drawn from the old weather disappear from the maps. The land, plates, and glaciers keep drawing. Turning climate back on does not bring the old weather back. The world is marked as waiting, and one step with climate on works out weather for where the land is now.

## Finding the inspectors

Choose **Map View → Maps → Plates & Faults** to see where plates meet and where earthquakes occur. Choose **Rivers** in the same group to trace a river and check how much water it carries.

To open **Plate Inspector**, **Lake Inspector**, **Resources**, or **Soil Quality**, use an admin session and click **Debug...** in the sidebar. This adds `?deb` to the address and reveals **Map View → Debug**. The same group includes Cratons, Plumes, and maps that show where the land gained or lost height and which process last changed it.

![The Plate Inspector selected in the Map View control, with the inspector open beside it.](../img/user-guide/plate-inspector-ui.png)

*On this seed 42 world, the Map View control shows Plate Inspector selected from Debug.*

## The inspectors

Maps show patterns. Inspectors answer questions about one thing.

The **Plate Inspector** is covered in [Plates](plates.md#the-plate-inspector). The **River Inspector** lists and draws the river network and reports how much water each reach carries. The **Lake Inspector** shows each lake, its level, its spill point, and the family of lakes above and below it. The **Plates & Faults** view lays plate outlines over cracks inside plates and recent shakes, so you can see how boundary quakes and interior faults differ.

**Mantle cross-section** opens in **Model**. Choose a feature and use **Previous** or **Next**
to follow the white ring around the world. A–B on the local map runs left to right across the
section. One kilometre down has the same length as one kilometre across. The cut is 600 km
wide and reaches 300 km below sea level. A slab's tip can lie below the picture. Its dip
and depth come from the stored ribbon walk. The drawing estimates thickness from mean
mantle volume per area and incoming crust. The same tan crust and grey plate mantle
continue into the slab.

Click the local map or either size of world map to centre A–B on a new point. Drag the
section sideways to pan along that great circle. With keyboard focus on a map, use the
arrow keys to move by 50 km locally or 5° globally. Left and right move a focused section
by 50 km. **Custom** marks a cut you placed. **Previous** and **Next** resume the tour
from the last list position.

Teeth mark the upper plate when the lower plate is known. A dashed line marks a fault
inside a plate. A live plume tail has an axis marker. A head shows its emplacement radius when the original host is known.
**Learn** points out features of the cut and adds possible melt paths and sketches of
volcanic settings. On a custom cut, compare the crust thickness at the centre with its
thickness at A and B. The sketches do not add vents or change relief.

At a volcano stop, **Model** gives the sources recorded for the selected marker and
vent. A hotspot marker can move with its plate until it sits beside a trench. The
nearby setting changes while the recorded hotspot stays with the marker. **Unknown**
means the simulation has no record for at least one contribution, as on older saves.
A nearby plume, ridge or sinking plate cannot fill that gap.

## Reading maps well

Read in pairs. Height with rain explains deserts. A mantle cross-section through a high plateau shows how thick the crust is beneath it. Wind with currents explains warm and dry coasts. If two maps seem to disagree, check that the world has not been stepped between looks, because each step rewrites the weather while the ground barely changes.

Ice edges are smoothed on the maps so coasts and ice fronts read cleanly. That smoothing is drawing only. The stored ice in the world keeps its true jagged edge.

## Try it

Open one mountain belt in four views in this order: elevation, rain, mantle cross-section, combined. By the fourth map you should be able to say why the belt is high, which side is wet, and what lives there.
