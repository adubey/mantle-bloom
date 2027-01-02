# ETOPO Earth v3

**ETOPO Earth v3** adds attached slabs and deeper sinking material to the
year-zero v2 Earth. The [version record](version.json) identifies this build
as `etopo-7566cadeea264789` and pins the parent, reconstruction, extracted
geometry and output by SHA-256. The display name is `ETOPO Earth v3` and
the filename is `earth-etopo-v3.bloom`. The save format stays at v5.

Use **Premade worlds → ETOPO Earth** with the file in the standard local
save directory, or load the file directly. To return to v2, set
`MANTLE_BLOOM_EARTH_SAVE` to the v2 path before starting the server.
The version uses the [Earth ID calculation](../../bin/debug/lesson_earth_inputs.py).
It belongs to the simulator. The [lesson registry](../../docs/lessons.md#versioned-earth-inputs)
requires a separate settled save and measured water history. All lesson pins
stay unchanged.

## Where the slabs came from

[Merdith et al. (2021), v1.2.4](https://zenodo.org/records/13635864)
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)) supply the present
trench traces and the overriding side. We resolved the 0 Ma shared subduction
segments and subdivided them into 3,312 arcs of at most 0.18°. The resulting
traces span 61,326 km. We used no plate velocities from the reconstruction.

Of 277 model contacts, 236 had an oceanic candidate. For each we compared
the contact midpoint with the nearest arc midpoint. We kept contacts within
200 km whose direction toward the overriding plate agreed within 60°. This
allows for the coarse contact mesh while rejecting reversed polarity. It
selects **29 contacts spanning 32,464 km**. A contact can be much longer
than its nearby trench segment. The ratio of the two lengths does not
measure geographic coverage. Some margins have no matching contact.

Each selected front received the model's median 66 Myr of convergence at
5 cm/year. These assumptions determine how much material to place at depth.
The model computes dip and separates attached material from deeper parcels
at 660 km. We enabled the [Stage 3 generation settings](../../backend/app/world.py)
including slab pull, coupling and slab-driven flow. The fitted v2 mantle
centres remain stored with their flow multiplier set to zero. V3 has no
added hotspots. The [melting lesson exploration](https://github.com/adubey/mantle-bloom/issues/1317)
also asks about hotspot positions, which require another source.

## Checks

[Principle 9](../../docs/design-principles.md#9-verify-the-implementation-validate-the-model-and-show-uncertainty)
distinguishes a working initialization from evidence that it reproduces Earth.
The reload produced 579 attached slices and 1,056 deeper parcels. The opening
slab volume was 2.977 × 10¹⁸ m³. The absolute relative ledger residual was
3.44 × 10⁻¹⁶. The instantaneous force solve gave finite angular velocities
for all 66 plates. Agreement with measured velocities remains untested.

The conversion took 10.1 seconds including verification and used 542 MB peak
resident memory with other simulations running. The seed stayed 1, both
densities stayed 4, and neither clock nor terrain advanced. Comparing the
two archives showed byte-identical plate arrays. Outside the new contact
and slab data, the only array that changed was the cached biome classification.
The [v2 load migration](../../backend/app/persistence.py) updated 31,556 ocean
cells and zero land cells. The simulation did not run another climate step.

## Reproduce

Use the project setup from `main` at `7a46d219` with the scripts on this
branch. Set `SAVES` to the standard save directory and `DATA` to an empty
directory outside Git. Save the Zenodo file
`Merdith_etal_2021_ESR_v1.2.4.zip` there as `Merdith.zip`. Keep the original
[unsettled v2 input](../../docs/data/etopo-v2-koppen.json) in `SAVES`.

```sh
python3.14 -m venv .venv-plates
.venv-plates/bin/pip install pygplates==1.1.0 numpy==2.6.0
.venv-plates/bin/python bin/debug/etopo_trenches.py "$DATA/Merdith.zip" "$DATA/trenches.npy"
python3 bin/compute_budget.py check --run sim --gb 3
```

Follow the [compute budget](../../.agents/skills/compute-budget/SKILL.md)
before building. Set `OUT` to an empty directory for a reproduction, or to
`SAVES` for the first installation. The builder refuses to replace a save.

```sh
PYTHONPATH=backend backend/.venv/bin/python bin/debug/build_etopo_v3.py \
  --source "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
  --trenches "$DATA/trenches.npy" --out "$OUT/earth-etopo-v3.bloom" > "$DATA/version.json"
```

Archive timestamps can change the output hash and ID on a rebuild. Retain
the original file to reproduce the exact version.
