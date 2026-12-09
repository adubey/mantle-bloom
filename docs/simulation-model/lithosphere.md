# 6. Lithosphere

[Back to the Simulation Model index](../simulation-model.md) · Previous: [Oceans](oceans.md) · Next: [Interfaces between layers](interfaces.md)

![Crust thickness (Hc) view: yellow is thick crust. The Tibetan Plateau and the Andes stand out; ocean crust stays thin and blue.](../img/user-guide/lithosphere-hc.png)

*Crust thickness (`view=hc`, Behrmann) of `earth-etopo2022.bloom`. The matching
mantle-lithosphere thickness (`view=hm`) is below. On a generated world these two fields vary
far more than on this imported Earth, where they are initialised from elevation.*

![Mantle-lithosphere thickness (Hm) view.](../img/user-guide/lithosphere-hm.png)

## What you are seeing

Every terrain cell hides a vertical rock column with two thicknesses:

- **Hc — crust thickness.** The outer rocky layer: continents and ocean floor.
- **Hm — mantle-lithosphere thickness.** The strong uppermost mantle that rides with the
  crust as part of the plate. It is only the rigid top of the mantle, not the whole mantle.

A typical continental column starts near 35 km of crust over 100 km of mantle lithosphere. A
mature ocean-floor column starts near 11 km over 40 km, and very young crust at a mid-ocean
ridge starts with thin mantle lithosphere that grows as it cools. The crust–mantle boundary
is the **Moho**.

In the Hc screenshot, thick yellow crust sits exactly under the high ground: Tibet and the
Andes. That is not a coincidence drawn for the map. The two thicknesses set the column's
buoyancy — thick, light crust raises the surface, dense mantle lithosphere lowers it — and
isostasy recomputes elevation whenever either changes. Mountains are high because their
columns are thick, and ocean basins are deep because theirs are thin and dense.

![Conceptual convergent mountain-belt cross section showing thickened crust and mantle lithosphere, with Hc, Hm, the Moho and lithosphere base marked.](../img/issue-514/lithosphere-cross-section.svg)

*Conceptual cross-section (not a render). The app's own Mantle Cross-Section view cuts a real
world along any great circle and shows the same layers from saved columns.*

## Hm max, and why caps exist

Because Hm adds dense load, unchecked thickening would sink a collision zone instead of
raising it. The model therefore caps mantle-lithosphere thickness — the **Hm max** you will
meet in tuning and diagnostics — and routes the excess into the behaviours that relieve it:
crustal thickening, delamination, and surface uplift through isostasy. When you see a mature
range stop gaining height while convergence continues, Hm saturation is the first suspect:
the column can no longer store the shortening underneath, so the work shows up as crust,
erosion feed, or sideways spreading instead. Check the `hm` view first, then the
`elevReason` debug view, which colours each cell by the process that last moved it.

## Mantle plumes

![Plumes view: heat and plateau signatures over the plate backdrop.](../img/user-guide/plumes.png)

*Plumes render (`view=plumes`) of the Earth world — quiet here, because this imported world
carries no active plume heads. On a generated world, hot spots mark rising plume material.*

A mantle plume is a column of hot material rising from deep in the mantle (`plumes.py`,
`terranes.py`). Where it reaches the lithosphere it can dome the surface, thin the column
from below, feed flood volcanism, and weld new terranes onto a plate. Plumes are the main
exception to "everything happens at plate boundaries": a plume can build a plateau in the
middle of a plate, and that plateau then erodes, sheds rivers, and loads the lithosphere like
any other high ground. Mantle flow beneath the plates (`mantle.py`) also drags plate bases,
which is part of the force balance that moves plates in [Plates](plates.md).

The rest of the lithosphere cast: cratons are the old, strong continental cores that resist
reworking (red in the `craton` view predates the run, orange formed during it, teal is belt
crust that never cratonises); faults slip inside plates (`faults.py`); volcanism adds crust at
arcs and hot spots. Every one of those processes books its gains and losses — see
[Ledgers](ledgers.md).

## Reading the maps

- **Thick Hc, low elevation** means dense or thin Hm is holding the surface down, or erosion
  has already planed it — compare `hc` with `elevation` before concluding anything.
- **Thin Hm under a continent** is rift-prone crust; plates prefer to split there.
- **A plume plateau with no boundary nearby** should show radial drainage in
  [Lakes and rivers](lakes-and-rivers.md); if it does not, the world has not been stepped
  since the uplift.

## Detailed reference

- [Tectonics and lithosphere](tectonics.md) — Hc and Hm rules, boundary evolution, merge and
  split, gap filling, cratons, plumes, volcanism, faults.
- [Surface processes: isostasy](surface-processes.md#isostasy) and
  [Foundations: mantle flow](foundations.md#mantle-flow-mantlepy).
