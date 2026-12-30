# 7. Lithosphere

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Biomes](biomes-resources-soil.md) · Next: [Interfaces between layers](interfaces.md)

![Side view of the lithosphere. A curved slice 3,000 kilometres long shows the surface, the crust, the mantle lithosphere beneath it, and the softer mantle below, down to 350 kilometres.](../img/user-guide/lithosphere-side.png)

*This is the lithosphere from the side. The slice is cut along a curve on the planet and depth is stretched so the layers can be seen. The top line is the surface. Below it sit the crust and then the mantle lithosphere, together forming the hard shell. The teal arrows show slow mantle flow beneath the shell. Labels mark 100 to 350 kilometres down.*

The rest of this page explains the two thicknesses in that slice, then shows them from above.

## The shell in cross-section

The **lithosphere** is the planet's hard outer shell. It is the part that breaks into plates. Under every patch of ground, the model keeps a column of rock with two thicknesses.

The first is **crust thickness**, the rocky outer layer. Land crust is thick and light. Ocean crust is thin and denser. Typical land crust starts near 35 kilometres thick, and mature ocean crust near 11 kilometres.

The second is **mantle-lithosphere thickness**, the strong top part of the mantle that is locked to the crust and moves with it. It is only the rigid skin of the mantle, not the whole mantle. Typical land columns carry about 100 kilometres of it, and ocean columns about 40 kilometres. Brand-new ocean crust starts with a thin mantle layer that thickens as it cools.

The line between crust and mantle has a name, the **Moho**. Cross-section views draw it, so you can see a mountain belt's crust bulge downward like the root of an iceberg.

## Why thickness sets height

Think of the columns as blocks of wood and metal floating in water. A thick block of light wood floats high. A thin dense block sits low. The crust is the wood and the mantle lithosphere is closer to metal. Add them together and you get how high that column floats.

That floating balance is called **isostasy**, and it is the main rule that sets elevation in the model. Thicken the crust in a collision and the land rises. Thin it in a rift and the land sinks. Load a column with ice, water, or sediment and it sags a little. Take the load away and it rebounds.

There is a cap on how thick the mantle layer may grow. Without a cap, a collision zone could keep piling dense mantle rock underneath until the column sank instead of rising. When the cap is reached, extra squeezing must go somewhere else: into thicker crust, into rock that breaks off and sinks away, or into sideways spreading. If a range stops gaining height while plates still push, this cap is the first thing to suspect.

## Hot spots from below: mantle plumes

Not all change comes from plate edges. A **mantle plume** is a column of hot rock rising slowly from deep below, like a blob in a lava lamp. Where a plume reaches the shell it can dome the land up, thin the column from below, and feed huge eruptions that flood the surface with lava. The cooled lava can become a plateau in the middle of a plate, far from any boundary.

A plateau is remembered as part of its column, together with the date it erupted. A column can only hold as much plateau rock as it is thicker than ordinary seafloor, and land columns hold none. When crust moves, the date goes with it, and the rock is kept nearby if anywhere nearby can hold it:

- **Sideways faults** shuffle the columns beside them. Rock that no longer fits where it landed goes to other columns along the same fault.
- **Faults that push columns up and down** move only the plateau rock a thinned column can no longer hold, into the columns that grew.
- **Plate merges** give each new cell its own rock first, then top it up with mixed-age rock from the rest of the absorbed plate.

On faults, whatever still has nowhere to go is dropped and written into the plateau account as lost. [RFC 0007](../../rfc/0007-mantle-plumes-and-plateaus.md) describes a plateau's whole life.

The plumes map shows where this heat reaches the surface. On this imported Earth the map is quiet. On a world grown by the model, hot spots mark active plumes and the plateaus they built.

### Mantle flow

Deep mantle flow also drags gently on the bottom of every plate. That drag is one of the forces that decides which way plates drift in [Plates](plates.md).

## Old strong cores, volcanoes, and cracks

Continents keep their oldest cores, called **cratons**, for billions of years. Craton rock is strong and hard to tear, so rifts and collisions tend to bend around it. In the craton map, red cratons are older than the run, orange ones formed during it, grey is ordinary land crust, and teal marks belts that were welded or torn and will not become craton.

Volcanoes add new crust where one plate dives under another, and at plume hot spots. Maps and cross-sections also place sparse volcano symbols at continental volcanic arcs and plume hot-spot trails to show where that melting happened without changing the terrain height or adding extra eruptions.

A plate carries these marks as it moves. The simulation records which process placed
each symbol and keeps a separate record for vents that can erupt. A vent can start
when thinning crust melts through, when a rift first thins past the ignition threshold,
or when magma supplies most of a new cell at an opening. If cells merge, the combined
cell keeps the sources from both. The record never changes when a vent erupts.

Faults are cracks inside a plate where the ground slips in small jumps. The Plates and Faults view collects those cracks and the shakes they cause. See [Maps and inspectors](maps-and-inspectors.md).

## The two thicknesses from above

![Crust thickness map. Yellow is thick crust under high land.](../img/user-guide/lithosphere-hc.png)

*Crust thickness from above. The thick yellow crust sits under plateaus and young ranges, and ocean crust stays thin.*

![Zoomed crust thickness at a mountain range meeting the ocean, on the west coast of South America. Thick yellow crust runs along the coast, with thin ocean crust offshore.](../img/user-guide/lithosphere-hc-zoom.png)

*Zoomed in where a range meets the ocean: thick crust along the coastal range, thin crust offshore, and the boundary between them is the plate edge. This is the dynamic place to compare with the elevation map.*

Crust is only the top of the column. The mantle layer underneath can thicken or thin on its own, and it often does not match the crust map, especially under old continents and young ocean floor.

![Mantle lithosphere thickness map.](../img/user-guide/lithosphere-hm.png)

*Mantle-layer thickness from above. The two maps together describe the full column at each place.*

## Reading the maps

Thick crust with low land usually means dense material underneath is holding it down, or erosion has already planed it flat. Thin mantle layer under land means weak shell that a future rift may follow. A round plateau with no plate edge nearby is a plume suspect, and it should shed rivers in all directions like water off an upturned bowl.

## Try it

Compare the crust map with the elevation map at one mountain belt. The yellow thick crust and the high land should match. Then find a place where they do not match, and use the mantle-layer map to explain the odd one out.
