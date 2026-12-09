# 11. Maps and inspectors

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Tuning a world and imaginary worlds](making-and-tuning.md) · Next: [Limitations](other.md)

![Combined map. This is the everyday view: living cover colours over shaded land height.](../img/user-guide/combined.png)

## Views at a glance

A planet is too much to take in at once, so the app cuts it into views. Each view answers one question. The combined view answers the everyday question: what does this world look like? Other views strip the world down to one thing at a time, such as rain alone, crust thickness alone, or plates alone.

Most flat maps are drawn on a wrapping map projection that keeps areas fair, so a desert's size on screen matches its share of the planet. The globe views instead draw the planet's own tiles as a turning ball that you can drag. Dragging or zooming never changes the world. It only changes where you stand to look at it.

## The main views

The **elevation** view shows height and depth with colour and shading. It is the best first map for new land, because drainage, coasts, and rain shadows all follow height. The **biome** view shows the living cover worked out from temperature and rain, and the **combined** view lays that cover over the shaded height. See [Biomes, resources, and soil](biomes-resources-soil.md).

The climate views show temperature, rain, wind, currents, and humidity one at a time. They all come from the same worked-out moment, so they agree with each other. The wind and current views draw a few long smooth arrows along the main flow instead of one stubby arrow per cell. Long arrows are easier to read, but they are a smoothed sketch of the true flow, so trust them most in open country and open ocean.

Deeper views show one hidden thing at a time: plates, crust thickness, mantle-layer thickness, plumes, cratons, resources, and soil quality. The lithosphere page explains the rock views. Debug views exist too, such as one that colours each patch by whether it gained or lost height last step, and one that colours it by which process last touched it. Those two are the fastest way to see erosion and mountain building pull in opposite directions.

## Finding the inspectors

The inspectors are not in the main Map View list, and they are not available to every reader. They need an **admin session** — the owner's own signed-in session, as on a local instance — plus the debug flag. With an admin session active, add `?deb` to the end of the page address, then open **Map View → Debug**, where Plate Inspector, Rivers, Lake Inspector, and Plates & Faults live alongside the diagnostic views. Without an admin session the Debug group never appears, no matter what the address says, and the inspectors appear to be missing. That gate is the most common confusion with them.

![The Plate Inspector selected in the Map View control, with the inspector open beside it.](../img/user-guide/plate-inspector-ui.png)

*The Map View control reads "Plate Inspector" once it is chosen from the Debug group.*

[add image here: dropdown-debug-inspectors.png — capture in a desktop browser (the open menu is drawn by the operating system, so headless browsers cannot photograph it open). Steps: start the app with ./bin/restart.sh --port <free port>, open http://127.0.0.1:<port>/?deb signed in as admin (local loopback is admin), create or load any world so Map View enables, click the Map View select, and capture the open menu with "Plate Inspector", "Rivers", "Lake Inspector", and "Plates & Faults" all visible in the "Debug >" group at about 1400x900, save as docs/img/user-guide/dropdown-debug-inspectors.png, and place it here above the Plate Inspector screenshot.]

## The inspectors

Maps show patterns. Inspectors answer questions about one thing.

The **Plate Inspector** is covered in [Plates](plates.md#the-plate-inspector). The **River Inspector** lists and draws the river network and reports how much water each reach carries. The **Lake Inspector** shows each lake, its level, its spill point, and the family of lakes above and below it. The **Plates and Faults** view lays plate outlines over cracks inside plates and recent shakes, so you can see how boundary quakes and interior faults differ.

The cross-section view cuts the planet along a great circle and shows the rock columns under the line: surface, crust, mantle lithosphere, and the softer mantle below. It is the best companion to [Lithosphere](lithosphere.md), because it turns the two thickness maps into one picture you can point at.

## Reading maps well

Read in pairs. Height with rain explains deserts. Crust thickness with height explains odd flat highlands. Wind with currents explains warm and dry coasts. If two maps seem to disagree, check that the world has not been stepped between looks, because each step rewrites the weather while the ground barely changes.

Ice edges are smoothed on the maps so coasts and ice fronts read cleanly. That smoothing is drawing only. The stored ice in the world keeps its true jagged edge.

## Try it

Open one mountain belt in four views in this order: elevation, rain, crust thickness, combined. By the fourth map you should be able to say why the belt is high, which side is wet, and what lives there.
