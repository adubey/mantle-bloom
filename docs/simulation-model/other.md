# 12. Limitations

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Maps and inspectors](maps-and-inspectors.md)

![Plumes view. Quiet on this imported Earth, because it carries no active plume heads.](../img/user-guide/plumes.png)

## What's left out

The first eleven pages follow rock and water through the planet. This page collects only what the model leaves out.

The model is a sketch of a planet, not the planet. It leaves out weather from day to day, so rain is a yearly average, not storms. Ice is settled into each step's climate, so marches shorter than a step do not show. Rivers keep to their downhill network and do not meander, flood sideways, or cut new channels across plains in the way real rivers do. Glaciers in the range world do not dig below their beds, so they leave no deep finger lakes.

Plates are treated as one shell of tiles, so some fine behaviour at boundaries is smoothed over. Old ocean crust gains its mantle layer as it cools by a simple rule rather than a full heat simulation. Sea ice is drawn smoothly on maps even where the stored edge is jagged.

None of this makes the model useless. It means you should trust its big patterns more than its small ones. A rain shadow in the right place is a real result. The exact year a particular valley floods is not.


## Related work

How this model compares with research climate models, plate reconstruction tools, and geodynamics codes is kept on its own page: [Related work](../related-work.md).

## The end of the tour

You now have the whole loop. Plates build the ground. Wind and rain weather it. Oceans move its heat. Rivers, lakes, and ice carry its crumbs downhill. The rock below floats, bends, and occasionally erupts. Accounts check that nothing was invented along the way. When a world surprises you, walk the loop in that order and the surprise usually names itself.
