# Can inherited weakness and mantle flow sustain Atlantic opening?

## Test before stepping

Use the [free 200 Ma run](pangaea200.md) as the control. Restart from its
year-zero save and change only inherited strain along a projected younger
margin and the static convection field. Keep the 200 one-million-year steps,
seed 6, density 1, contact drag 0.5, slab history and disabled climate updates.
No plate is split by hand. No positions, forces or rifts are updated from
the reconstruction after the start.

The primary test is whether both Atlantic landmark pairs finish closer
to today's spacing than at the start **and** increase their separation
over the last 50 Myr. Report reversals between 10 Myr samples separately.
For each pair report the fraction of the original distance deficit
closed. Also compare land intersection over union against the control's
18.41% endpoint, and mean position error for all 15 sites. A five-point
land gain is the same useful signal as in the previous test. A local gain
can coincide with a worse global map. Report the endpoint regardless of
the best intermediate sample.

This is a calibration. We use younger geology to place a weak zone, modern
pair distances as opening targets and saved control states to tune the
field. Neither the relative motion nor the land score is an independent
validation of Earth's history. A one-seed comparison of two simultaneous
changes cannot identify which intervention caused the difference.

## What changed at the start

The [200 Ma control](pangaea200.md) has no mapped rift between these South
American and African landmarks. The closest weak lines were 2,312 and 3,715 km
away. Both sites rode the same plate through the 160 Myr sample.

### Inherited weakness

The [Merdith et al. (2021) v1.2.4 archive](https://zenodo.org/records/13635864)
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) gives South America
its own resolved boundary against Africa at 145 Ma. This boundary is absent
at 150 Ma in the same model. The [extraction](../../bin/debug/atlantic_extract.py)
takes the non-Pacific side of plate 201 shared with plates 701, 714 and
28900. The seven sections include the projected ridge, hinge, transform
and deformed southern margin. A later plate boundary is only a hypothesis
about earlier weaknesses.

We move those sections back with South America's finite rotation from 145 Ma
to 200 Ma. The nearest parts now pass 553 and 210 km from the two inland
landmarks. We change only continental nodes on the original plate 701.
Within 125 km the inherited strain is at least 1, the saturation scale for
permanent softening. From there the minimum falls linearly to zero at 250 km.
Existing stronger strain survives. This increases strain at 316 nodes, 156
of which reach saturation. Saturation reduces local strength by up to 40%
before spatial averaging. The failure strain is 2. We make no cut and
add no warm strain. The slabs, terrain and plate boundaries stay in place.

### Fixed mantle flow

The [fit](../../bin/debug/atlantic_flow.py) uses seven possible upwellings
along the Atlantic and eight possible downwellings on its flanks, each
with a 0.55 radian falloff. At five saved states from the **control** we
solve for the instantaneous change in marker spacing with each centre
active in turn. We use signed velocities along the great circle between
the markers. A rigid plate cannot change its own internal distances, so
we omit a pair from the velocity fit while both sites share a plate.

The target rates are the initial separation deficits divided by 200 Myr,
1.58 cm/year in the north and 2.45 in the south. At seven latitudes we
also request 8 cm/year of differential basal flow across two longitudes
8° to either side of the axis. This supplies tension across the still
intact southern plate. It is an assumed forcing, not a measured spreading
rate. An initial fit left strong common drift. Before stepping we added
penalties for shared east–west flow at those latitudes and north–south
plate motion at the four landmarks at 0 and 60 Myr. We penalise large
centre strengths, constrain their signs and scale the whole field to
at most 16 cm/year on 20,000 equal-area samples. This limit applies to
the sampled background field, excluding slab-driven flow.

The final fit improves the northern opening rate on the 110 Myr control
snapshot from −0.27 to +0.16 cm/year but still predicts convergence at
160 and 170 Myr there. It also raises the initial rate from 3.75 to
6.72 cm/year, well above the target. These are instantaneous calculations
on the old geography. The new run carries a single set of fixed centres
from year zero, with no later calibration.

## Additional checks

The [transect diagnostic](../../bin/debug/atlantic_sections.py) follows
the shorter great-circle arc connecting each pair. It divides the arc
into equal intervals no longer than 25 km. Each midpoint samples its
nearest terrain node. We count submerged nodes with oceanic crust,
reporting total length and longest uninterrupted stretch. The mesh
limits accuracy even when samples are closer together. This check can
distinguish water over continents from water over oceanic crust. It
cannot establish whether the ocean floor is new or identify the basin.
As the markers drift, the transect can move out of the Atlantic entirely.

The [section records](atlantic-sections.json) include the latitudes and
longitudes of the four sites, in pair order, and zero-based indices of
submerged sites in the [15-site list](../../bin/debug/pangaea_sites.py).
We added this diagnostic after seeing the divergence in the marker tracks.
The primary test stays unchanged.

## Reproduce

First run the [unmodified reconstruction](pangaea200.md#reproduce).
Set `CONTROL` to its `reconstructed` subdirectory, `DATA` to the directory
holding the source archive and `OUT` to a new empty directory outside Git.
Use the [separate pyGPlates environment](plates.md#reproduce) for extraction.
Check the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before each run and keep the saves, full rasters and GIF local.

```sh
.venv-plates/bin/python bin/debug/atlantic_extract.py "$DATA/Merdith.zip" "$OUT/margin.npy"
export PYTHONPATH=backend
backend/.venv/bin/python bin/debug/atlantic_flow.py fit --control "$CONTROL" --out "$OUT"
backend/.venv/bin/python bin/debug/atlantic_flow.py run --control "$CONTROL" --out "$OUT"
backend/.venv/bin/python bin/debug/atlantic_figure.py "$CONTROL" "$OUT" \
  --scores analysis/issue1191/atlantic.json --png docs/data/atlantic.png --gif "$OUT/atlantic.gif"
backend/.venv/bin/python bin/debug/atlantic_sections.py "$CONTROL" "$OUT/atlantic" \
  --out analysis/issue1191/atlantic-sections.json
```

## Lower amplitude follow-up

At 130 Myr in the fitted run both pairs had overshot their modern
distances. Before seeing its endpoint, we chose a second 200 Myr run
with the same inherited damage and all centre strengths multiplied
by 0.5. Use the same test for both runs. This is a sensitivity check
chosen in response to the first trajectory. It does not establish an
optimal field.
