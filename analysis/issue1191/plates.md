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

## Reference checks

The [Merdith](merdith.json) and [Müller](muller.json) samples assigned all
20,000 locations at each of the nine ages. These are area-weighted speeds
and length-weighted shares at 0 Ma. A subduction segment can be in any of
the three motion classes. Sections missing velocity on either side drop
out of the denominator (112 km for Merdith and 28 km for Müller).

| Reference | Mean (cm/yr) | RMS (cm/yr) | Converging | Diverging | Sliding | Subduction |
|---|---:|---:|---:|---:|---:|---:|
| PB2002 | 3.76 | 4.39 | 30.7% | 34.1% | 35.2% | 19.7% |
| Merdith | 3.77 | 4.45 | 31.8% | 36.7% | 31.5% | 23.7% |
| Müller | 3.77 | 4.45 | 32.2% | 36.5% | 31.3% | 23.7% |

Both clear the [PB2002 screens](plate-method.md#reference-checks). The largest
difference in shares is 4.0 percentage points. The two reconstructions differ
by 0.092 cm/yr RMS in their velocity vectors. They share source material,
so their agreement cannot establish observational uncertainty.

## Velocity test

**The seeds produce a measurable signal but fall short of recovering modern
motion.** On [the original v3](https://github.com/adubey/mantle-bloom/blob/d49a4613/analysis/issue1317/README.md),
vector error falls 20.7% from the empty control, clearing the 10% threshold.
The remaining 3.53 cm/yr exceeds the reconstructions’ gap. Mean speed falls
2.13 cm/yr short of PB2002, outside the 0.5 cm/yr allowance.

[Results for all three solves](earth-motion.json) use seed 1, density 4,
year zero and identical nearest-plate assignments. The 66 model plates
include separate land and ocean pieces. The v2 [builder](../../bin/debug/build_earth_save.py)
fits mantle flow to plate motion. We keep that solve for context. The
empty control applies the v3 force settings to the v2 parent with no
slabs and zero fitted flow. It yields zero speed. V3 keeps fitted flow
off and includes slab pull, coupling and slab-driven mantle flow.

| Compared with Merdith | Mean speed | RMS speed | Mean absolute speed error | Vector RMSE | Within 30° | Median error | Over 90° |
|---|---:|---:|---:|---:|---:|---:|---:|
| v2 as saved | 2.46 | 2.92 | 1.98 | 3.43 | 31.9% | 44.1° | 14.1% |
| Empty control | 0 | 0 | 3.77 | 4.45 | 0% | — | — |
| v3 as saved | 1.62 | 2.05 | 2.58 | 3.53 | 59.9% | 21.7° | 16.8% |

Speeds and vector errors use cm/yr. The angle cutoff excludes 887 slow
reference points. All 19,113 eligible locations count as misses for the
stationary control. Its direction is undefined. Scoring v3 against Müller
gives 3.53 cm/yr vector RMSE and 60.0% within 30°. For the 18,179 locations
inside the 16 [NNR-MORVEL56 polygons](../../backend/app/real_plates.py),
we also computed velocities from the published Euler poles and removed spin
on that subset. V3 scores 3.45 cm/yr vector RMSE, 65.2% within 30° of
16,666 eligible directions and 19.4° median error.

The v3 ledger closes to a relative residual of −3.44 × 10⁻¹⁶. Its 29 seeded
contacts span 32,464 km. Just **16.3%** of the 61,326 km of oriented arcs
lie within 200 km of a seeded contact midpoint. This conservative measure
misses the ends of long contacts. The v3 builder tessellates shared arcs
directly. The velocity sampler separately counts 56,426 km of oriented
trench from its boundary statistics. The two samplings serve different
purposes. Incomplete seeding, synthetic slab ages and geometry all limit
what we can infer about the forces from this single experiment.

## Regional results

These rows group the same spin-corrected velocities by NNR-MORVEL56 polygon.
Each speed averages all sample points in that polygon, in cm/yr. Angles use
the same reference cutoff as the global score. The comparison uses Merdith
velocities, even where a polygon crosses several reconstruction plates.

| Region | Merdith | v3 | Median angle error | Within 30° |
|---|---:|---:|---:|---:|
| Pacific | 6.45 | 1.20 | 7.7° | 98.8% |
| North America | 1.80 | 0.66 | 64.4° | 23.4% |
| South America | 1.34 | 3.23 | 68.7° | 0.0% |
| Africa | 2.95 | 0.24 | 138.1° | 0.4% |
| Somalia | 3.21 | 0.90 | 15.5° | 100.0% |
| Eurasia | 2.37 | 2.46 | 10.8° | 98.0% |
| India | 5.55 | 4.15 | 17.3° | 97.9% |
| Australia | 6.42 | 2.42 | 23.9° | 80.0% |
| Antarctica | 1.26 | 0.83 | 25.7° | 65.3% |
| Nazca | 8.36 | 4.90 | 4.7° | 99.7% |
| Cocos | 7.35 | 1.95 | 37.9° | 45.6% |
| Caribbean | 1.56 | 3.72 | 163.8° | 0.0% |
| Philippine Sea | 3.72 | 2.95 | 22.2° | 62.5% |
| Arabia | 4.69 | 1.33 | 5.3° | 99.5% |
| Juan de Fuca | 2.61 | 0.79 | 69.2° | 0.0% |
| Scotia | 1.19 | 0.99 | 90.1° | 0.0% |

## Reproduce

The simulator code was at `7a46d219`. The two reconstructions took about
three seconds each. The three Earth solves together took 7.1 seconds with
491 MB peak resident memory. Other simulations were running, so these
figures describe resource use only.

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

Run the following commands separately, checking the
[compute budget](../../.agents/skills/compute-budget/SKILL.md) before each.
The first two resolve plate boundaries. The third uses the project environment
and both sampled fields. Use the original unstepped v2 and v3 files.
Copy the oriented arc file from the [v3 preparation](https://github.com/adubey/mantle-bloom/blob/d49a4613/analysis/issue1317/README.md#reproduce)
to `$DATA/trenches.npy`. The diagnostic checks the three SHA-256 digests
before loading them.

```sh
.venv-plates/bin/python bin/debug/plate_reconstruction.py \
  --rotations "$DATA"/Merdith/Rotations/*.rot --topologies "$DATA"/Merdith/Topologies/*.gpml \
  --present "$DATA/merdith.npz" --out "$OUT/merdith.json"
.venv-plates/bin/python bin/debug/plate_reconstruction.py \
  --rotations "$M"/optimisation/*_rotfile_20240725.rot \
  --topologies "$M"/[0-9]*.gpml "$M/TopologyBuildingBlocks.gpml" \
  --present "$DATA/muller.npz" --compare "$DATA/merdith.npz" --out "$OUT/muller.json"
PYTHONPATH=backend backend/.venv/bin/python bin/debug/earth_trench_motion.py \
  --v2 "$(bin/b2_saves.py resolve earth-etopo-v2.bloom)" \
  --v3 "$(bin/b2_saves.py resolve earth-etopo-v3.bloom)" --trenches "$DATA/trenches.npy" \
  --merdith "$DATA/merdith.npz" --muller "$DATA/muller.npz" \
  --fields "$DATA/velocity-fields.npz" --out "$OUT/earth-motion.json"
```

## Scope

Repeat the vector comparison after changes to slab forcing or Earth initialization.
Retain direction, speed, coverage and the no-slab control together. The three
solves address only initial motion. Multi-seed histories, separation by crust
type, continental clustering and assembly intervals remain separate work
under [#1191](https://github.com/adubey/mantle-bloom/issues/1191).
