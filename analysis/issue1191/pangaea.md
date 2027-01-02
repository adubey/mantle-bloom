# How close can the Pangaea preset get to Earth?

This report covers the original sketch. For the current preset see
[the free run from 200 Ma](pangaea200.md).

## Test fixed before running

Use the built-in sketch at commit `6be73c50` and seed 6
with 2,000 sites, automatic plate count, density 1, rift-line splitting
and generated slab seeds. Advance the plates for 200 one-million-year
steps with climate updates disabled. Compare the same starting world
with background flow off (preset), on (stored strengths), and fitted
once to move interior landmarks toward their modern positions over
200 Myr. Keep the same centre locations and widths. Do not correct
plate positions or refit velocities during the run.

Every 10 Myr, sample 100,000 equal-area points and compare above-sea-level
land against the bundled Natural Earth mask in fixed geographic coordinates.
Primary score is land intersection divided by union (IoU). Also show the
fraction of today's land recovered, simulated land fraction, and distances
between interior tracers across the Atlantic. Report the end and best sampled
time separately. Count a gain of at least five percentage points over the
starting IoU as clear progress in this screen. We expect smaller changes
in the unaided run because the starting map already places Eurasia and
Africa at their modern coordinates. This is a descriptive single-seed
comparison. Sampling noise should be below a point, but mesh and trajectory
sensitivity could be larger. There is no historical date attached to the sketch.

## Results

**None of the three runs was closer to modern Earth after 200 Myr.** The
[full time series](pangaea.json) shows a temporary improvement. At 40 Myr
the stored flow gives 26.0% overlap, up 8.1 percentage points from 17.9%.
The preset peaks at 22.9% at 40 Myr, only 5.05 points above the start,
too close to the five-point screen to draw a strong conclusion. The fitted
run peaks at 19.6% at 60 Myr. No run clears the screen at the end.

| Snapshot | Land on globe | Modern land recovered | Overlap | North pair (km) | South pair (km) | Mean site error (km) |
|---|---:|---:|---:|---:|---:|---:|
| Modern target | 29.1% | 100% | 100% | 6,412 | 6,342 | 0 |
| Start, all three | 28.1% | 29.7% | 17.9% | 3,186 | 861 | 2,392 |
| Stored, 40 Myr | 28.8% | 41.0% | 26.0% | 6,569 | 861 | 2,829 |
| Preset, 200 Myr | 24.5% | 23.6% | 14.7% | 2,121 | 861 | 5,553 |
| Stored, 200 Myr | 20.7% | 17.8% | 11.6% | 1,538 | 840 | 6,989 |
| Fitted, 200 Myr | 19.9% | 17.5% | 11.6% | 3,246 | 119 | 6,077 |

At the best overlap the simulated globe has about the right amount of land.
Yet the mean distance of the 15 tracers from their destinations has grown by
437 km. The northern pair passes through today’s separation and later comes
back together. The southern pair never approaches today’s separation.
The fitted flow targets starting velocities. As plates move, merge and
split, the same mantle field acts on different material.

The [maps at 200 Myr](../../docs/data/pangaea.png) also show an important
starting error. On the half-degree display grid, the parsed sketch covers
only 15.9% of modern land in the Eurasian plate polygon, where the preset
uses the identity transform. The generated world covers 16.1%. These
cosine-weighted numbers use the bundled plate grid and Natural Earth.
This suggests checking the sketch’s coastline closure before tuning more
forces. Actual reconstructions would also need dated ocean plates, weak
margins and trench geometry.

## What was measured

The [diagnostic](../../bin/debug/pangaea_motion.py) uses the same sketch parser
as the app. On the `7a46d219` simulator the new world has 21 plates, 36
convection centres and 376 attached slab slices. Generation uses 70%
continental plates, 29% target land, 23.44° axial tilt and density 1 for
both nodes and climate. After generation we turn off climate updates, set
contact drag to 0.5 and use rift lines. This is a coarse tectonic experiment,
with much longer steps than the interactive default. Sea level still responds
to terrain. No later reconstruction slices, forced rotations or edited rifts
enter the simulation.

* **Preset** uses the generated slabs with background mantle flow at zero.
* **Stored** turns the preset's directional mantle flow back on at full strength.
* **Fitted** keeps the slab forces and selects new signed strengths at the
  same 36 centres. For each site we divide the shortest surface distance to
  its modern location by 200 Myr and use the initial tangent toward it.
  We approximate each centre’s effect with a separate year-zero solve and
  [fit the residual](../../bin/debug/fit_earth_flow.py) with the same strength
  bounds and penalty as for Earth v3. Sites already at their destination
  request zero speed. This gives the fitted run information about the answer
  at the start. The solver decides how the plates move from then on.

### Geography and tracers

We use the nearest plate node's elevation relative to that step's sea level,
and the [bundled Natural Earth land mask](../../backend/app/real_plates.py).
Only land counts toward overlap. Shared ocean earns no credit. Each snapshot
also reports how much modern land it recovers and the fraction of the globe
above sea level. We do not rotate the final maps to improve their scores.

The preset applies [planar transforms](../../backend/app/real_plates.py) to
modern coordinates. We apply them to 15 sites and carry each with its nearest
plate's rotation, finding its carrier again at the next step. The North
Atlantic pair targets 80°W 37°N and 4°W 40°N. The South Atlantic pair
targets 43°W 10°S and 15°E 10°S. Distances are great-circle separations
between points, so they include inland distances. They cannot measure ocean
width or prove that a spreading ridge appeared. Transfers across plate edges
can change which plate a tracer follows.

Only 11 of the 15 sites start above sea level. The generated map puts two
Eurasian sites, one Indian site and one southern South American site under
water. The sketch also leaves India in its modern position and uses a
simplified Antarctica. Even a good fit to these targets could not demonstrate
historical reconstruction of continental breakup.

## Checks

The starting saves have byte-identical arrays. Within the world manifest
only the mantle multiplier and fitted centre strengths differ. We checked
all 63 maps against their 100,000-point scores using a second, cosine-weighted
half-degree grid. Each agreed within one percentage point.

Replaying the stored-flow arm from its year-zero file reproduced the
40 Myr land raster, all tracer coordinates and the scores exactly. Reloading
`pangaea-stored-40.bloom` reproduced the land score. The local replay file
has SHA-256 `173c08bc28d8f6ce4ad3048e785d71bbca021f838b4dfc73b8e730f5f29407de`.
A new archive can have a different timestamp and digest.

The three runs took 631, 755 and 707 seconds respectively, with peak
resident memory of 2.52, 1.78 and 1.74 GB. Other simulations were running,
so these times are only a guide to resource use.

## Reproduce

Use the project environment with `DATA` pointing at a new directory outside
Git. Check the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before each simulation and run them in sequence. Each run saves the world
every 50 Myr and samples the map every 10 Myr. The stored-flow run also
keeps the 40 Myr world. Keep the saves and GIF local.

```sh
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/pangaea_motion.py preset --out "$DATA"
backend/.venv/bin/python bin/debug/pangaea_motion.py stored --out "$DATA"
backend/.venv/bin/python bin/debug/pangaea_motion.py fitted --out "$DATA"
backend/.venv/bin/python bin/debug/pangaea_figure.py "$DATA" \
  --png docs/data/pangaea.png --gif "$DATA/pangaea.gif" --scores analysis/issue1191/pangaea.json
```
