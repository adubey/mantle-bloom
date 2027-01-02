# A free run from reconstructed Pangaea

## Test fixed before stepping

Compare the Merdith et al. v1.2.4 reconstruction at 200 Ma against the
[original sketch experiment](pangaea.md). Use seed 6, density 1, 0.5× contact
drag, rift lines and 200 one-million-year steps without climate updates.
Keep the original 100,000 equal-area points, 10 Myr sampling, fixed geographic
frame and Natural Earth target. The primary result is land intersection over
union at 200 Myr. Report the best sampled map separately and also compare
with this run's own starting score. A five-point improvement over the old
14.74% endpoint is a useful signal. The corrected starting land and plate
map could improve the endpoint by several points, but there is no guarantee
that the free motion will preserve the improvement. Sample uncertainty should
be below one point. One resolution and seed cannot establish trajectory
uncertainty.

Apply the 200 Ma rotation of each site's present static polygon to place
the same 15 tracers. Follow simulated plates only from that point. Measure
the northern and southern Atlantic pairs against today's distances, and
mean great-circle error across the sites. The starting coastlines already
use reconstructed modern outlines. Keep the modern scoring data separate
from the simulation. Do not fit flow, force plate rotations, or adjust
the reconstruction during the run.

## Results

**The endpoint improved by 3.67 percentage points over the old sketch,
short of the five-point target.** It lost 1.33 points relative to its own
start. The [21 samples](pangaea200.json) and [comparison plot](../../docs/data/pangaea200.png)
show different times for the best land overlap (110 Myr), closest northern
Atlantic spacing (60 Myr) and smallest average site error (30 Myr).

| Elapsed Myr | Land on globe | Modern land recovered | Overlap | North pair (km) | South pair (km) | Mean site error (km) |
|---|---:|---:|---:|---:|---:|---:|
| 0 | 27.0% | 31.7% | 19.74% | 3,244 | 1,437 | 4,071 |
| 60 | 31.0% | 36.0% | 21.16% | 5,693 | 1,437 | 4,013 |
| 110 | 30.4% | 36.9% | 22.06% | 5,285 | 1,437 | 4,689 |
| 200 | 27.5% | 30.2% | 18.41% | 2,643 | 1,346 | 7,399 |
| Old preset at 200 | 24.5% | 23.6% | 14.74% | 2,121 | 861 | 5,553 |
| Modern Earth | 29.1% | 100% | 100% | 6,412 | 6,342 | 0 |

The North America and Iberia sites move apart to 3,648 km after 10 Myr
and 4,110 km after 20 Myr. That opening reverses after 60 Myr.
South America and Africa start on plate 701. The nearest mapped rifts
are 2,312 and 3,715 km from the two inland sites. Both still ride model
plate 17 at 160 Myr. By 170 Myr they ride plates 137 and 17. Their
separation peaks at 1,573 km at 180 Myr, then shrinks. Even with 96
plates at the end, the simulation fails to create sustained separation
in either pair. All 15 sites remain on land at the sampled times.

One follow-up would test whether inherited weakness inside plate 701
allows a sustained South Atlantic opening under the same forces.
A weak zone inferred from younger reconstruction slices would supply
extra information about the outcome. Keep that experiment separate
from this 200 Ma starting condition.

## Building the starting world

The old sketch put only 11 of 15 landmarks on dry land. The new world
starts with all 15 on land. All terrain nodes agree with the source mask
after relief generation. The global dry fraction is 27.0%.

![Reconstructed coastlines, plate boundaries, trenches and rifts with the seeded model contacts marked](../../docs/data/pangaea200-start.png)

* **Land and plates.** The [extractor](../../bin/debug/pangaea_extract.py)
  samples filled coastline polygons and resolved plate ownership separately
  on a half-degree grid. It uses [Merdith et al. (2021), version 1.2.4](https://zenodo.org/records/13635864)
  under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
  These are modern outlines rotated back to 200 Ma. Inland seas, relief
  and the extent of continental shelves remain uncertain. The
  [preset](../../backend/app/pangaea.py) uses the painted-world layout so
  a plate can carry land and ocean. The mesh keeps the largest connected
  piece of each label and assigns small fragments to neighbours. All 12
  resolved regions survive, including ocean plates 902, 919 and 926.
* **Trenches.** We use only arcs shared by two resolved plates with known
  subduction polarity. A model contact needs the same pair of plate IDs,
  a midpoint within 200 km of a sampled arc and a normal within 60° of
  the trench normal in either direction. The sign identifies the diving
  side. We exclude diverging contacts and require oceanic material on
  that side. At density 1 this leaves 46 seeded contacts. A model contact
  can span several source arcs, so this count cannot measure trench length.
* **Slab history.** The reconstruction supplies geometry and polarity.
  For each selected contact we assume 66 Myr of prior subduction at
  5 cm/year, using the same [backfill](../../backend/app/slab_seeding.py)
  as Earth v3. The simulator generates ocean floor ages. The opening
  slab volume is 6.086 × 10¹⁸ m³ across 831 attached slices and 1,710
  deeper parcels. The relative ledger residual is −1.7 × 10⁻¹⁶.
* **Rifts.** The six shared continental rift sections supply locations.
  We initialise 199 continental nodes with strain that peaks at half
  the model's softening scale and falls linearly to zero at 125 km.
  We leave oceanic nodes untouched. The model decides where a new plate
  breaks away. We add no later rifts or motion targets.

The [tracers](../../bin/debug/pangaea_sites.py) start at their present
static polygons' rotated positions. At each step we carry them with their
current plate and reassign by proximity after the step. A change of carrier
at a boundary can affect these distances. For the map score we use the
nearest terrain node's elevation relative to the moving sea level. Shared
ocean earns no credit. This comparison changes the starting geography,
plate network and inherited forces together. It cannot isolate the effect
of slabs alone.

## Checks

Commit `9546e16d` records the test before stepping. The run used the
preset in `8c7a009b` with rift lines selected explicitly. Regenerating
the start reproduced the land score, source IDs, seeded contacts, strain
count and slab inventory summary. All seeded fronts have the mapped
downgoing side. The 200 steps took 772 seconds with 0.95 GB peak RSS.

We checked all 21 overlap scores on a second, cosine-weighted half-degree
grid. Each agreed within one percentage point. Reloading the 0, 110, 160,
170 and 200 Myr saves reproduced their equal-area land scores exactly
and the slab ledger closed in each. In a separate start and reload at
Standard resolution (density 4), all 12 regions survived, the coastline
had zero node mismatches, 47 contacts had slabs and 889 nodes had rift
strain. Only the coarse run advanced 200 Myr.

SHA-256 for the local run files (save timestamps can change on regeneration)

| File | SHA-256 |
|---|---|
| `pangaea200.npz` | `2438ef01bc5ba7f182a3d15a046a6d747963cd91bf11b0039111106ae0b41375` |
| `pangaea-reconstructed-0.bloom` | `b9dc4819b2c5447ed71fbd4d76b0315942aa26020db8c1ff72e59dce8da2ed1a` |
| `pangaea-reconstructed-200.bloom` | `d5aadadbb914ac1817291ad44e566c944ce95372b4832638a446f833d327a7f2` |

## Reproduce

Use the [archive and separate pyGPlates environment](plates.md#reproduce)
and an empty output directory in `OUT`. The app needs only the bundled
grid. The site file, checkpoints every 10 Myr and animation stay local.
Check the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before each run.

```sh
.venv-plates/bin/python bin/debug/pangaea_extract.py "$DATA/Merdith.zip" \
  --map backend/app/data/pangaea200.npz --sites "$OUT/sites.npz"
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/pangaea_motion.py reconstructed \
  --sites "$OUT/sites.npz" --out "$OUT"
backend/.venv/bin/python bin/debug/pangaea_figure.py "$OUT" --reconstructed \
  --initial docs/data/pangaea200-start.png --png docs/data/pangaea200.png \
  --scores analysis/issue1191/pangaea200.json --gif "$OUT/pangaea200.gif"
```
