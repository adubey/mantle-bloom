# 12. Other topics

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Making and tuning a world](making-and-tuning.md)

![Plumes view. Quiet on this imported Earth-like world, because it carries no active plume heads.](../img/user-guide/plumes.png)

## What is left

The first eleven pages follow rock and water through the planet. This page collects what does not belong to one layer: what the model leaves out, how worlds are stored, and where to go next.

## What the model leaves out

The model is a sketch of a planet, not the planet. It leaves out weather from day to day, so rain is a yearly average, not storms. Ice is settled into each step's climate, so marches shorter than a step do not show. Rivers keep to their downhill network and do not meander, flood sideways, or cut new channels across plains in the way real rivers do. Glaciers in the range world do not dig below their beds, so they leave no deep finger lakes.

Plates are treated as one shell of tiles, so some fine behaviour at boundaries is smoothed over. Old ocean crust gains its mantle layer as it cools by a simple rule rather than a full heat simulation. Sea ice is drawn smoothly on maps even where the stored edge is jagged.

None of this makes the model useless. It means you should trust its big patterns more than its small ones. A rain shadow in the right place is a real result. The exact year a particular valley floods is not.

## Saving and loading worlds

A saved world keeps the plates, their tiles, and everything written on the tiles: height, water, ice, channels, and more. Weather answers are worked out again after loading, so a freshly loaded world needs one step before its rivers and ice look fully alive again.

Old saves keep working as the model grows. New fields start at sensible empty values in old worlds rather than breaking the load. If an old world looks strangely empty of lakes or ice at first open, step it once before judging it.

## Around the model

The architecture guide explains how the program is put together. The application programming interface reference lists every address the front end calls. The debugging guides cover the offline tools and the diagnostic map views. Release notes, hosting, and packaging notes sit alongside them in the docs folder. Those pages are written for builders of the program, while these twelve pages are written for readers of the planet.

## The end of the tour

You now have the whole loop. Plates build the ground. Wind and rain weather it. Oceans move its heat. Rivers, lakes, and ice carry its crumbs downhill. The rock below floats, bends, and occasionally erupts. Accounts check that nothing was invented along the way. When a world surprises you, walk the loop in that order and the surprise usually names itself.
