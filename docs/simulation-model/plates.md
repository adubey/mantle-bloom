# 1. Plates

[Back to the Simulation Model index](../simulation-model.md) · Next: [Glaciers](glaciers.md)

![Plates view of Earth. Each colour is one tectonic plate.](../img/user-guide/plates.png)

*This is Earth, divided into the plates the model gives it. Each colour is one plate. The big blue plates sit under the oceans, and the smaller plates carry most of the land. This world has 66 plates.*

## The plates at a glance

The hard outer shell of a planet is broken into huge slabs called **plates**. The plates float on hotter, softer rock below, and they drift very slowly. Mantle-Bloom builds its whole world out of plates.

Each plate is made of many small four-sided patches joined together like tiles on a curved roof. Each tile holds a column of rock, and the top of that column is the ground you see on an elevation map. Where tiles need more detail, such as along a busy coast, one big tile can split into four small ones.

[add image here: a single quad tile and its four children after a split, drawn large enough that the four-sided shape and the rock column under it can be seen]

Two things are worth noticing in the picture. First, plates come in very different sizes, and that is normal. Second, almost everything interesting happens where two plates meet. Plates meet in three ways, and each way makes a different landscape.

## Where plates push, pull, and slide

When two plates **push together**, the land can crumple up into mountains. If one plate is under the ocean, it usually dives under the other plate instead. That diving can melt rock below, and the melt can rise and build a line of volcanoes.

When two plates **pull apart**, the ground thins and sinks. A valley can open on land, and if the pulling goes on long enough, a new ocean can fill the gap. New ocean floor is made in the middle of that gap.

When two plates **slide past** each other, the ground mostly shakes and cracks along the line where they grind. The land may lift a little, but it does not grow tall mountains the way a head-on push does.

Over millions of years, plates can also join into one plate, split into two, or slide so far that one sits on top of another. The planet fixes these messes as it goes. It fills gaps with new tiles, removes tiles that get swallowed, and keeps the shell covered with no holes.

## How a plate is represented

![Zoomed elevation points over western South America. At this scale the individual points and the plate boundary between them can be seen.](../img/user-guide/elevation-points-zoom.png)

*Zoomed in, the points become visible. Each dot is one tile's true height, coloured by height, and the coloured line is a plate boundary. The smooth maps elsewhere are filled in from these points. Where the points look ragged along an edge, the plate edge itself is ragged. The full-globe points view is `elevation-points.png` in the image folder for this guide.*

A plate is not a solid sheet in the model. It is a crowd of tiles that agree to move together. Each tile knows its own place on the sphere, its height, its crust and mantle-layer thickness, and what is stored on it, such as water, ice, channels, and soil. When a tile is swallowed at a boundary, its stores are handed on or written into the accounts in [Ledgers](ledgers.md). When plates merge, their tiles simply change allegiance. When a plate splits, its tiles divide between the two children, which is why a river written on tiles can survive a split on the correct side.

Each tile also knows what kind of crust it holds: young ocean crust, old ocean crust, ordinary land crust, or craton, the old strong core described in [Lithosphere](lithosphere.md). That kind decides how the tile answers a squeeze or a stretch, so two tiles at the same boundary can behave differently.

Geological processes, in this model, are what happens tile by tile at the edges and inside the shell. Collisions thicken columns and raise land. Diving plates melt at depth and feed volcano lines. Rifts thin columns and can tear a plate along its weakest line. Cracks inside a plate slip as faults. Hot plumes thin the shell from below. Erosion then planes down whatever tectonics built. No single process draws the map. The map is the sum of all of them, step after step.

## How this compares with other models

Reconstruction tools such as **GPlates** work backwards. Given shapes and motions measured from real rocks, they put Earth's plates back where they were at a chosen age. They are faithful to Earth's past, but they cannot run a planet that has no measurements, and they do not work out forces.

Geodynamics codes such as **ASPECT** work from the bottom up. They solve how hot rock flows and deforms, in great detail and at great cost. A serious ASPECT run wants a workstation or a computing cluster, and a full climate model such as **CESM** wants a supercomputer. Mantle-Bloom borrows their force-balance idea but keeps the deep flow simple: fixed rising and sinking centres that sinking slabs do not change. It cannot show convection reorganising itself, and it runs on a laptop instead.

World generators such as **WorldEngine** and **World Orogen** work from the top down, drawing believable mountains and climates from rules and noise. Mantle-Bloom shares their audience but ties its surface more tightly to its plates: height comes from rock columns, and climate feeds back into erosion, which changes the columns.

The bargain, then, is detail for coupling and speed. Each part is simpler than the specialist tool for that part. In exchange, every part can push on every other part, on a laptop, while you watch.

## Why the world is not drawn on graph paper

Many planet models use a fixed grid of squares, like graph paper wrapped around a ball. That causes trouble near the poles, because the squares get squeezed into thin wedges there.

Mantle-Bloom does not use a fixed grid. Each plate carries its own tiles, and the tiles move with the plate. A lake, a glacier, or a river channel written on a tile stays on that tile as the plate drifts. Nothing needs to be redrawn onto a new grid each step, and the poles work the same as everywhere else.

## The Plate Inspector

[add image here: screenshot of the Map View drop-down menu with Plate Inspector highlighted]

The Plate Inspector shows this same plate data in a form you can click. Pick a plate and it tells you how fast the plate moves, which way it is turning, how high its land sits on average, and how much of it is under water. It also shows which neighbours the plate is sitting on top of, and for how long.

Three patterns are worth learning to spot there. Rings like ripples can mean a plate's turning is drawn badly. One plate's dots sitting inside another plate's outline means the plates overlap. A long straight saw-tooth edge across open ocean means a plate has stretched too far and needs a closer look.

## Try it

Open the Plate Inspector and click the biggest ocean plate you can find. Note its speed. Then click a small plate next to a mountain belt and compare. Small plates near busy edges usually move and change faster than huge quiet ocean plates.
