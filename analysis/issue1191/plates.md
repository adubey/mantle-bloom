# Plate reconstructions and Earth motion

The two reconstructions contain enough information to choose a trench and its
overriding side. Reconstructing a **slab** takes an additional assumption about
how much ocean floor has passed through that trench and where it went. The
[measurement protocol](plate-method.md) fixes that assumption for a first
test. No simulation parameters or acceptance gates change here.

## What the files contain

[Source inventory and SHA-256 checksums](plate-sources.json) from the recent
boundary file in each archive. Ma means millions of years before present.
Each cell counts feature records whose validity interval includes that time.

| Reconstruction | Ma | Subduction records | With polarity | With zone age | Continental rift records |
|---|---:|---:|---:|---:|---:|
| Merdith | 0 | 41 | 41 | 14 | 1 |
| Müller | 0 | 42 | 42 | 14 | 1 |
| Merdith | 200 | 21 | 21 | 6 | 4 |
| Müller | 200 | 21 | 21 | 6 | 4 |

Several records can describe one trench. Some lines extend past where two
plates meet, and a feature may have no explicit activity flag. A zone age
does not date the oceanic crust going down the trench. Use the resolved,
shared segments before placing slabs. Treat the backfilled history as synthetic.

[Published Merdith tables SM3a and SM3b](https://zenodo.org/records/13635864)
give these lengths, rounded to the nearest kilometre from the unsmoothed rows.

| Ma | Subduction (km) | Mid-ocean ridges (km) |
|---|---:|---:|
| 0 | 61,298 | 68,125 |
| 200 | 60,815 | 43,617 |

At 0 Ma the published subduction length exceeds
[PB2002's 51,309 km](../issue995/earth-boundary-shares.json) by 9,989 km
(19.5% of PB2002). This is a difference between the published inventories.
Segmentation, feature definitions and model resolution may all contribute.
The protocol's five-point tolerance applies to **shares** after sampling.
These totals alone cannot establish whether it passes.

## Velocity test

[Earlier Earth run](../rfc0023/stage3-calibration.md), Candidate 2, 50 Myr
after loading the original ETOPO Earth, reported 3.47 cm/yr mean crust speed.
That run checked whether a premade world remained usable. It did not measure
the vector error at today's plate locations.

The unstepped v2 save matches the [documented source checksum](../../docs/data/etopo-v2-koppen.json).
Its manifest lists zero slab opening volume, no mantle plumes, slab pull and
slab flow off, and a prescribed flow multiplier of one. The [builder](../../bin/debug/build_earth_save.py)
fits that flow using real plate motions. A fit to the target could hide weak
slab forcing. The paired solves remove that input, keep ridge push and drag,
and change only whether reconstructed trenches receive slabs. The standalone
saved-world solve gives context. None of these solves advances the clock.

The protocol measures coverage separately because the simulator splits
some Earth plates into land and ocean pieces. Proximity and polarity can
still select a nearby unrelated contact. Inspect uncovered margins and
the model's total seeded length before attributing errors to slab forces.
The two reconstructions also share source material. Their disagreement
gives a comparison scale, not an independent estimate of observational error.

## Reproduce

Keep archives, expanded files and sampled fields outside Git. Set `DATA` to
the issue's local data directory. Both Zenodo records use
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The inventory
selects ages, counts records and rounds lengths from the following sources.

* [Merdith et al. (2021), v1.2.4](https://zenodo.org/records/13635864).
  Save `Merdith_etal_2021_ESR_v1.2.4.zip` as `Merdith.zip`, and keep
  `Stats_SM3.zip` under its original name.
* [Müller et al. (2025), v1.3, based on Cao et al. (2024)](https://zenodo.org/records/17142287).
  Save `Cao_etal_2024_1.8_Ga_mantle_ref_frame.zip` as `Muller.zip`.
  Use the two optimized rotation files recommended in the archive README.

Run from the repository root. Compare the digests against the checked-in
inventory before using the inputs.

```sh
OUT=analysis/issue1191
backend/.venv/bin/python bin/debug/plate_source_inventory.py --data "$DATA" --out "$DATA/inventory.json"
diff "$OUT/plate-sources.json" "$DATA/inventory.json"
unzip -qn "$DATA/Merdith.zip" -d "$DATA/Merdith"
unzip -qn "$DATA/Muller.zip" -d "$DATA"
M="$DATA/Cao_etal_2024_1.8_Ga_mantle_ref_frame"
python3.14 -m venv .venv-plates
.venv-plates/bin/pip install pygplates==1.1.0 numpy==2.6.0
```

Run these three commands separately, checking the
[compute budget](../../.agents/skills/compute-budget/SKILL.md) before each.
The first two resolve plate boundaries. The third uses the project environment
and the first command's sampled field.

```sh
.venv-plates/bin/python bin/debug/plate_reconstruction.py \
  --rotations "$DATA"/Merdith/Rotations/*.rot --topologies "$DATA"/Merdith/Topologies/*.gpml \
  --present "$DATA/merdith.npz" --out "$OUT/merdith.json"
.venv-plates/bin/python bin/debug/plate_reconstruction.py \
  --rotations "$M"/optimisation/*_rotfile_20240725.rot \
  --topologies "$M"/[0-9]*.gpml "$M/TopologyBuildingBlocks.gpml" \
  --present "$DATA/muller.npz" --compare "$DATA/merdith.npz" --out "$OUT/muller.json"
PYTHONPATH=backend backend/.venv/bin/python bin/debug/earth_trench_motion.py \
  --save "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
  --present "$DATA/merdith.npz" --out "$OUT/earth-motion.json"
```

## Scope

Repeat the vector comparison after changes to slab forcing or Earth initialization.
Retain direction, speed, coverage and the no-slab control together. The three
solves address only initial motion. Multi-seed histories, separation by crust
type, continental clustering and assembly intervals remain separate work
under [#1191](https://github.com/adubey/mantle-bloom/issues/1191).
