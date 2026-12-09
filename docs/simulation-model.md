# Simulation Model

This guide explains how Mantle-Bloom builds and changes a planet, in plain language. Each page starts with a picture from a real run and then explains the system behind it, in depth.

The short version: plates of rock drift and collide to build the ground. Wind and rain weather it. Rivers, lakes, and ice carry the crumbs downhill. Oceans move heat around. Underneath, the rock floats, bends, and sometimes erupts. Account books check that no rock or water was invented along the way.

![A conceptual planet with callouts for moving plates, mountain building, climate, surface water, and the mantle.](img/issue-514/simulation-model-overview-annotated.svg)

*This overview drawing is a teaching picture, not a rendered world. The twelve pages below lead with real renders instead.*

## The twelve pages

| # | Page | What it covers |
|---|---|---|
| 1 | [Plates](simulation-model/plates.md) | How tectonic plates are represented, and how geological processes work in Mantle-Bloom |
| 2 | [Glaciers](simulation-model/glaciers.md) | How ice marches and reshapes land, on its own faster clock |
| 3 | [Lakes and rivers](simulation-model/lakes-and-rivers.md) | How rain becomes rivers and lakes, on its own faster clock |
| 4 | [Wind and rain](simulation-model/wind-and-rain.md) | How yearly and seasonal wind and rain patterns arise, and how they differ from research climate models |
| 5 | [Oceans](simulation-model/oceans.md) | How currents loop and carry heat, and how that differs from research climate models |
| 6 | [Biomes](simulation-model/biomes-resources-soil.md) | How living cover, resources, and soil follow from climate and rock history |
| 7 | [Lithosphere](simulation-model/lithosphere.md) | The hard shell from the side: crust, mantle lithosphere, plumes, and floating balance |
| 8 | [Interfaces between layers](simulation-model/interfaces.md) | What each layer hands to the next, with a few code pointers |
| 9 | [Ledgers](simulation-model/ledgers.md) | The account books that prove no rock or water was created from nothing |
| 10 | [Tuning a world and imaginary worlds](simulation-model/making-and-tuning.md) | Birth choices, painted and sketched worlds, tuning knobs, loading and saving |
| 11 | [Maps and inspectors](simulation-model/maps-and-inspectors.md) | How to read each view and ask about one place |
| 12 | [Other topics](simulation-model/other.md) | What's left out |

Pictures and how to remake them are in [img/user-guide/README.md](img/user-guide/README.md). Pages for builders of the program — architecture, the interface reference, and debugging guides — sit alongside this guide in the docs folder.

Read in order the first time. After that, jump in wherever your world surprises you.
