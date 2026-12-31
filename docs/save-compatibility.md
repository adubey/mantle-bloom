# Save compatibility and legacy line-backed worlds

Issue #248 (Phase 5b of #228). This document is the compatibility policy for `.mbworld` saves
across the plate surface's move from `PlateWithLines` (latitude rows of nodes) to
`PlateWithSparseQuadPatch` (cube-sphere cells), which #251 completed by retiring the line
surface. It covers which saves load, what happens to a line-backed save, and what a
conversion is allowed to change.

Code: [`persistence.py`](../backend/app/persistence.py) (envelope, versions, re-exported errors),
[`save_errors.py`](../backend/app/save_errors.py) (dependency-free error hierarchy shared by
`persistence`, `npz_save` and `sparse_quad_patch.__setstate__`, #1341),
[`legacy_conversion.py`](../backend/app/legacy_conversion.py) (the converter; its module
docstring describes the method in detail). Tests: `backend/unit_tests/test_persistence.py`,
`backend/unit_tests/test_legacy_conversion.py`.

## 1. Decision

**Line-backed saves move to sparse quads by a one-way conversion.** A converted world is an
ordinary quad world: it saves as one, steps as one, and keeps no line state. On the nine
representative saves in §5, conversion loses no field or provenance and passes every
invariant audit. It keeps crust volume within 1.2% and land within about 1 pp; seven saves
meet every tolerance and two miss one narrowly. There is no quad-to-line path, and no
long-lived line loader for legacy saves after #251.

Since #251 the line classes no longer exist. `persistence.load_world_bytes` unpickles every
save through `legacy_conversion.legacy_unpickler`, which loads the retired line classes
(`PlateWithLines`, `LithospherePlate`, `ElevationLine`, and `_RowLookup`, the cached row index
a line plate pickled once its containment fast path had run) as inert `LegacyRecord`s, and converts
a line-backed world before anything else reads it. There is no opt-in and no way to load a
line world as one. The converter reads line state structurally (§3), never through line-class
methods, so it never depended on those classes. `legacy_conversion.py`, `LegacyRecord` and
`legacy_unpickler` are the only code that still knows line state.

## 2. Save format

A save is a versioned envelope. `persistence.SAVE_FORMAT_VERSION` is 5: new saves are a
zip of `.npy` arrays plus a JSON manifest (see `npz_save.py`), versions 1-4 still load
through the pickle path.

| version | shape | loads? |
|---|---|---|
| 1 | a bare pickled `World` (every save before the envelope existed) | yes; a line world converts on load |
| 2 | `{"format": "mantle-bloom-world", "version": 2, "world": World}` | yes |
| 3 | v2 plus `"surface": "lines" \| "quad" \| "empty"`, checked against the unpickled plates | yes; this build writes only `quad` or `empty`, and a `lines` save converts on load |
| 4 | v3 plus climate, hydrology, and surface-process classes under `app.hydroclimate` | yes; old module paths are mapped while loading |
| 5 | a zip of `.npy` arrays plus a JSON manifest (see `npz_save.py`); user saves drop the erosion cache plus unserializable derived scratch, replay records keep the erosion cache too, compact saves additionally drop the step-read caches (see §8) | yes; this build writes only v5 |
| > 5 | written by a newer build | no: `UnsupportedSaveVersionError` |

Each `PlateWithSparseQuadPatch` also versions its own state
(`QUAD_SURFACE_FORMAT_VERSION`, now 2); a v5 save records it per plate and refuses a plate
from a newer build the same way. A quad plate from a newer build makes the whole save
`UnsupportedSaveVersionError`.

| quad version | change | loads? |
|---|---|---|
| 1 | plate age is `_age_steps`, a count of `step_world` calls | yes; age converts to years on load |
| 2 | plate age is `_age_years` (#358) | yes |

**Plate age in steps.** Before #358 a plate counted its age in steps, which the split
cooldown read regardless of step length. `persistence._migrate_plate_ages` (and the line
conversion) multiplies the step count by the world's mean step length,
`elapsed_years / steps_taken`. A save from before `steps_taken` existed reads 0 steps, so it
assumes 10 kyr per step (`legacy_conversion.FALLBACK_YEARS_PER_STEP`, the UI's shortest
step). Either way an age is capped at `elapsed_years`. A negative or fractional step count
is a `CorruptSaveError`.

**Glacier water.** `World.glacier_water_account_m3` is a whole-world scalar in m³ of water
(RFC 0016, #732). A save without the scalar loads with value `None`. Its first hydrology
interval converts opening glacier ice to water-equivalent volume using `RHO_ICE / RHO_WATER`
(RFC 0015 D1, #789), marked as `initialized_from_ice` in the step ledger. A save with a balance
round-trips it. The account stays outside `eustasy.trapped_water_volume_m3`.

**Cached glacier ledger.** RFC 0015 D5 (#991) retires three diagnostics from the old
conversion of liquid water into glacier ice. The loader drops those fields from cached
ledgers in earlier v5 manifests and trusted legacy pickles. The remaining ledger fields
and the persistent glacier and lake state still load with their saved values.

**River water.** RFC 0016 (#725) added the persistent surface field `river_water_m`. A save
from before it loads with the field's zero default, and the next step with an interval sets each
routed reach to its saved `discharge_m3_s` times its residence time (`hydrology.compute_hydrology`),
as initial state rather than interval input, so sea level moves by that small inventory on the
first step. A hydrology cache saves `river_water_m` and its ledgers but never its per-reach
readouts (`river_water_inflow_m3` and the like), which only the current step's diagnostics use.

**Rift lines.** RFC 0018 (#846) added `World.split_method`, `World.rift_line_params` and the
surface fields `rift_strain`, `rift_warm_strain` and `rift_broken`. A save from before them loads
on the `"great_circle"` method with empty overrides and zero damage, so it steps as it did.
`World.rift_runtime` is per-step scratch and is never saved.

**Volcano markers.** Issue #1316 added the display-only Boolean surface field
`volcano_marker` (`RemapClass.BOOLEAN_PROVENANCE`, default `False`). Older v5 and legacy saves
load with no additional markers, and subsequent continental arc or hotspot-tail emplacement
populates them without changing `is_volcano`, eruption lifetimes, crust thickness, or relief.
Forward compatibility: a save written after `volcano_marker` is materialized should not be
opened on an older build whose `SURFACE_FIELDS` registry does not know the field (topology
operations index `SURFACE_FIELDS[name]`); rolling back requires either keeping the field
registered or explicitly dropping it on load.

**Ocean memory.** Issue #1421 added `ClimateFields.ocean_memory`, the last ocean solution and
the inputs of the last full solve, so a reload continues the same refresh schedule. A save from
before it loads with `None`, and its first step solves the ocean in full. Compact saves omit the
climate cache and rebuild it with a full solve, so their first steps only approximate an
uninterrupted run.

**Contact fronts and slab ribbons.** RFC 0023 Phase 1a (#1174) added `World.contact_fronts`,
`World.slab_ribbons`, `World.slab_inventory`, `World.slab_ledger`, `World.warmup_centres`,
`World.slab_memory` (default `False`), `World.slab_diagnostics` (default `False`),
`World.slab_phase` (default `0`), `World.slab_attached_flow` (`"split"`), and
`World.next_contact_front_id` (`0`). Issue #1261 makes `ContactFront` creation, matching,
aging and topology re-homing unconditional, and unifies `CollisionFront` onto
`ContactFront.polarity` (`CollisionPolarity`), retiring `World.collision_fronts` and
`World.next_collision_front_id`. Pre-#1261 v5 saves carrying 23-field `ContactFront`s
backfill `polarity=None` on load (`npz_save._BACKFILL_DCLIST_FIELDS`), and legacy saves with
`collision_fronts` migrate onto `ContactFront`s in `persistence._migrate_legacy_collision_fronts`
(splitting conflicting overlaps and remapping `parent_id` and `collision_polarity_frame`
IDs). Saves predating RFC 0023 load with `slab_memory=False`, `slab_phase=0`, empty fronts,
and empty slab tables so they step cleanly (`contact_fronts.ensure_fronts` populates fronts on
demand). Issue #1271 (RFC 0023 Stage 1a) adds `SlabRibbon` geometry columns
(`down_dip_length_m`, `dip_shallow_rad`, `dip_deep_rad`), `ContactFront` jam-history columns
(`jam_break_age_years`, `last_jam_years`), and Stage 2/3 consumer flags (`slab_pull_enabled`,
`slab_couplings_enabled`, `slab_flow_enabled`, `slab_pull_closing_gate`, and Stage 2/3 knobs).
Legacy v5 saves backfill missing `ContactFront` columns via `npz_save._BACKFILL_DCLIST_FIELDS`,
and both v5 and pickled legacy saves backfill missing `SlabRibbon` geometry attrs/columns via
`slabs.backfill_ribbon_geometry` before `_migrate_legacy_collision_fronts`. Newly generated
worlds adopt RFC 0023 Stage 3 Candidate 2 defaults (`#1277`, `slab_phase=3`, `slab_memory=True`,
`slab_flow_enabled=True`, `mantle_flow_multiplier=0.0`, `z_pull_m=400_000`, `slab_pull_fraction=0.72`,
`slab_drag_scale=1.40`, `slab_init_l_m=150_000`, `slab_init_r_peak_n_per_m=2.5e12`,
`slab_pull_closing_gate="threshold"`, `z_att_m=2_000_000`, `slab_seeding.F_SEED_DEFAULT = 0.20`);
pre-Stage-1 saves remain at `slab_phase=0` (unseeded) and grow passive slabs organically, while
Stage 1 and Stage 2 saves preserve their stored flags and continue cleanly. `World.slab_step`,
`World.slab_solve_cache`, and `World.slab_flow_snapshot` are step-scoped scratch (`_DERIVED_SCRATCH`)
and are never saved.

**Cached humidity without units.** Before #522 the pickled `World.climate_cache` held
`humidity`, a unitless index. `persistence._migrate_climate_humidity_units` renames it to
`humidity_g_kg` and multiplies it by `climate.HUMIDITY_INDEX_G_KG` (12.3), the factor the
index's constants were converted by. The cache isn't dropped, because the next step's transpiration
source reads its precipitation. The converted humidity is only drawn until that step
recomputes it.

**Cached biome classes.** On loading a legacy pickle, RFC 0015 D6 (#1014) classifies the
saved climate fields again so the first Stats or cross-section readout uses the half-year
sea-ice coverage rule. For a retained v5 climate predating #1485, only ocean classes
are refreshed. Both paths exclude grounded marine glaciers from the Polar Sea Ice
class using ice thickness and the bed before ice loading. The connectivity mask stays
intact. For grounding, the loader takes elevation, ice depth and depression
together from the saved plates. These can be newer than the cached ocean
mask, so a moving margin can still differ from the original climate snapshot.
The cached terrain, SST, precipitation and moisture history remain available
to the next step.
New snapshots store `ClimateForcing.ice_age_depression_c` including explicit zero. A missing
value defaults to `None` and uses the world's glacial phase.

**Stranded-basin records.** Issue #1341 split `StrandedBasin` and `StrandedBasinTrack` into
`app.hydroclimate.stranded_basin_tracking`, following the #1193 natural-module convention:

| Serialized or imported path | Behavior |
|---|---|
| `app.stranded_basins.<Class>` | Older pickle path; resolves via `legacy_conversion.MOVED_MODULES` and the re-export. |
| `app.hydroclimate.stranded_basins.<Class>` | Historical pickle and v5 path; resolves via explicit compatibility re-exports. |
| `app.hydroclimate.stranded_basin_tracking.<Class>` | Natural path written by newly saved v5 manifests and pickles. |

One-way consequence: builds predating #1341 cannot read newly written saves that contain a
nonempty `stranded_basin_tracks` list (`npz_save._resolve` raises `CorruptSaveError` for the
unrecognized class path).

**Errors.** `load_world_bytes` raises one of two `SaveFormatError`s (a `ValueError`) and never
loads part of a save:

- `CorruptSaveError`: not a readable mantle-bloom save. That covers bytes neither pickle
  nor zip can read (garbage, truncation, a class this build doesn't have), another
  program's envelope or manifest, anything other than a `World` inside, a declared surface
  that doesn't match the plates, a world mixing line and quad plates, a v5 save missing a
  referenced array or holding an unknown tag, or a quad plate whose cells break the
  leaf-topology invariants. A line-backed save whose state the converter refuses (§3) is
  also a `CorruptSaveError` ("line-backed save can't be converted").
- `UnsupportedSaveVersionError`: an envelope version outside 1–5 (including a non-integer), or
  a quad plate in another surface format version.

On upload routes (`POST /worlds/import` and `POST /worlds/{world_id}/load`), the v5 loader
checks ZIP central-directory sizes before reading any member (`enforce_size_limits=True`).
Total declared uncompressed size is capped at 512 MiB, and `manifest.json` at 128 MiB; local
and debug loaders leave those expansion bounds off. Default saves are deflated to about 30%
of stored size, while exact saves are stored; representative worlds are documented as
100–400 MB stored in `persistence.save_world_bytes`, leaving headroom below the cap.
`World.stats_history` is packed into columnar `.npy` array members
(`a/world/stats_history.*.npy`) rather than repeated JSON dicts so `manifest.json` stays
small on mature worlds (#936). Dataclass names in the manifest must resolve under `app.`
before Python imports them. A saved HEALPix grid must use a positive power-of-two `nside`
no larger than 512. Imported saved names longer than 100 characters are ignored as advisory
metadata, matching the explicit import-name limit without letting a tampered label block an
otherwise valid world load. These bounds keep uploads and manifest metadata from allocating
beyond the save format's supported range (#925, #936).

`POST /worlds/{world_id}/load` returns `400` with `invalid or incompatible world file: <reason>` for
either.

**Fields a save predates.** A `World` field added after a save was written is backfilled on
load (`persistence._backfill_added_fields`: a `default_factory` field gets its empty default;
a plain-default field falls through to the class attribute). The RFC 0007 plume state
backfills the same way: `mantle_plumes`/`plume_stream` to empty, `plume_heads_emplaced`
to 0, and `plume_heat_myr` to its zero surface-field default, so a pre-plume save loads
plume-free and its first steps schedule heads exactly as a fresh world would. A line field the save predates
reads as its `surface_fields.SURFACE_FIELDS` default, the value the retired `ElevationLine`
backfilled lazily. The eustatic water budget, if missing or in its pre-#257
units, is re-snapshotted from the save's own hypsometry and sea level, so the shoreline
doesn't move; saves already carrying `ocean_water_volume_m3` from before #917 re-solve on
their first step under the flotation-aware ice debit (shifting sea level by the old
over-debit, `≤ 0.08 m` on the diagnosis saves). Attributes an older build set on `World` that this build no longer declares
(found in real saves: `gap_fill_algorithm`, `volcanic_field_plate_ids`, the old
`ocean_water_column_m`, the line engine's `corner_notch_log`) are inert. All but
`volcanic_field_plate_ids` are dropped on load, so a loaded world and its next save carry no
line state.

The per-plate `initial_rock_ages` record added in #744 backfills to an empty mapping on older
saves. Existing `node_created_years` values, including the `-1.0` pre-tracking sentinel, are
left unchanged on load; only newly generated worlds receive negative starting ages. To date
an existing save anyway, run `bin/debug/date_saved_world.py` (#747), which writes a separate
copy with ages read from the ridges and cratons at the save's time.

**Planet parameters.** RFC 0025 adds plain-scalar `World` fields with Earth defaults
(`planet_radius_km`, `surface_gravity_m_s2`, `atmosphere_pressure_bar`,
`greenhouse_optical_depth`, `water_inventory_multiplier`, `reference_water_volume_m3`,
`star_temperature_k`, `obliquity_wobble_deg`, `obliquity_wobble_period_years`,
`last_step_years`, `moon_count`, `moon_size_earth_moons`, `moon_distance_km`,
`moon_wobble_coupling`, `day_length_hours` and
`year_length_earth_years`). Older saves fall through to the class defaults.
Missing lunar distance and coupling mean 384,400 km and 0 (off), preserving the original
tides and independent wobble even with custom moons. The v5 manifest stores both inputs.
A climate snapshot records the tidal ocean mixing it was solved with
(`ClimateForcing.tidal_diffusivity_m2_s`, #1288). Zero is not written, so worlds at or below
Earth's tide keep identical saves and replay fingerprints, and an absent value reads as zero.
A retained snapshot whose value differs from the world's current one (for example an older
save with strong tides) is solved again once on load.
Range and adjusted wobble are derived on demand. A save without
`reference_water_volume_m3` backfills it from its loaded total water budget so multiplier 1.0
keeps the saved shoreline; a saved zero reference stays zero, and new saves carry the
generation-time snapshot. `solar_multiplier` now scales the calibrated sea-level temperature
through the fourth-root radiative factor in Kelvin rather than the old linear heating-index
multiply, so saves with a non-default sun step under the new convention; a pre-RFC-0025
cached climate at non-default solar is rebuilt eagerly on load with its saved rainfall kept
as the lagged recycling input (a load-time cost only for those saves), while default-Earth
caches stay valid. Pre-RFC saves carrying a finite but out-of-range legacy scalar (for example
a negative `solar_multiplier` accepted by the old controls route) are clamped to the nearest
supported bound on load. `water_inventory_multiplier` scales the reference budget at
generation and is live-editable through `/controls`; live reductions below trapped water are
rejected. Changing only distance or coupling preserves the original water initialization.
For non-default original RFC 0025 parameters, bootstrap ice seeded during generation is
folded into the conserved budget immediately, so its t=0 shoreline can differ slightly from a
default Earth world whose first step performs that rebalance. Issue #1290 adds
`ClimateForcing.year_length_earth_years` (default `None` sentinel on load) and scales
`sea_ice.annual_balance` per orbit (Stefan growth follows the square root of residual freezing degree-days after open-water cooling), so saved
worlds with `year_length_earth_years != 1.0` see updated sea-ice diagnosis. On load,
`persistence._backfill_climate_forcing` populates the missing forcing field from the
validated `world.year_length_earth_years` and refreshes `climate_cache.biome_ids` when
`P != 1.0`, while leaving #1295 pending/climate-off saves untouched. It also adds
`World.eccentricity` (default `0.0`), `World.perihelion_longitude_deg` (default `282.9`),
and matching `ClimateForcing` fields (`eccentricity=0.0`, `perihelion_sin_mean=0.0`), so
older circular-orbit saves load and stay bit-identical. Out-of-range legacy scalars clamp via
`planet.clamp_field` (including huge integers without overflowing).

**Fields a build retires.** A v5 save rebuilds each saved dataclass, such as the hydrology
cache, from its saved fields, so a field this build no longer declares would fail the load.
`npz_save._RETIRED_FIELDS` lists such fields by class, and the loader drops them before
rebuilding the class. It holds `HydrologyFields.lake_ice_trace`, a transient per-node lake-ice
trace removed in #757, plus the retired `IceLedger` cache fields `frozen_lake_m3`,
`frozen_river_ice_m3` and `frozen_river_capped_m3` (#991). Any other field the class lacks still
makes the save a `CorruptSaveError`.

**Fields from a newer build.** A save from a newer build has a newer envelope version and is
refused. Conversion separately refuses line state it doesn't recognise (§3) instead of
dropping it.

## 3. What conversion keeps, drops and recomputes

| state | conversion |
|---|---|
| plate id, frame, omega, nominal crust type, internal stress | kept exactly |
| age (`_age_steps`, a step count) | converted to years, as for a version 1 quad plate (§2) |
| every `SURFACE_FIELDS` field | transferred by its `RemapClass` (§4) |
| line positions (`phi`, `theta` per row) | replaced by cells; topology is now the cell set |
| `_leading_row_retreat_years` (a row-end retreat tracker, in 33 of 51 real saves) | dropped: it has no quad meaning |
| topology/geometry revisions, outline/row-lookup/KD-tree caches | dropped (derived) |
| `collision_progress`, `overlap_progress`, `pinned_omegas` (plate-id keyed) | kept |
| faults and fault systems (plate id + plate-local trace) | kept: frames are unchanged |
| collision evidence and front records (plate id + plate-local points) | kept: evidence frames are unchanged; legacy `collision_fronts` migrate onto `World.contact_fronts` |
| `collision_polarity_frame` (this step's per-node masks) | dropped; the next step's prepass rebuilds it |
| magma parcels, earthquakes, gap/stranded-basin tracks, removed-points log (world-space) | kept |
| `corner_notch_log` (line-row events) | dropped on load, from every pre-#251 save |
| `stats_history`, `phase_budget`, `events` | kept; the conversion is logged as an event |
| climate, hydrology, erosion and node-index caches | dropped; recomputed on the next use |
| `ocean_water_volume_m3` | re-snapshotted against the converted hypsometry at the same sea level |
| `World.surface_conversion` | new: the conversion summary, kept through later saves |

**Refused rather than dropped.** A plate attribute or line field not in the tables above,
non-finite field values or line coordinates, field arrays whose length disagrees with their
line, and malformed plate motion (a frame that isn't a finite proper rotation, a non-finite
or misshapen omega, a non-finite internal stress, a negative or fractional age, an unknown
crust type) all raise `ValueError`. That's the "no silent field loss" guarantee for state added by a build this
converter predates.

**Not carried, by design.** The line engine's random streams are keyed by line index
(docs/plate-surface-baseline.md §4.4), so a converted world's future differs from the line
world's even where its state matches. Comparisons are statistical, as in #247/#249.

## 4. Method

`legacy_conversion.py`'s docstring has the detail. In short:

- **Node areas.** Each node stands for the nominal footprint at the world's spacing, shared
  with the same-plate nodes stacked within half a spacing of it (issue #230's stacked rows).
  These deduplicated areas weight every average and are the reference for volume deltas.
- **Territory.** Each plate gets a level-0 lattice in its own frame at the world's spacing. A
  cell is active when its centre lies in some node's footprint (0.6 spacings), or in a
  pinhole enclosed by nodes on every side within 1.5 spacings. The plate must also win the
  area-weighted vote of the 8 nearest nodes of any plate. So no cell centre is claimed twice,
  interleaved overlap rows don't fragment into salt-and-pepper cells, edges facing open sphere
  move by about half a cell either way, and real gaps stay gaps.
- **Fields.** A node goes to its own cell when that is active, otherwise to the nearest
  active cell. A cell combines its own plate's nodes by remap class, with the same rules
  `coarsen_cells` uses: area-weighted mean for extensive thicknesses and intensive values,
  votes for categories (structural `elev_change_reason` codes win ties), OR for volcano
  provenance, max for countdowns and channel depth, and earliest for history. Elevation is
  isostasy from the new column plus the carried residual. A cell no node reaches copies its
  nearest node, but not its volcano.
- **Overlaps.** A node whose target cell is on another plate is crust the line world held
  twice. It stacks onto that cell the way `quad_merge` stacks a suture, every field by its
  remap class. Volume adds and provenance and history combine as above. Composition is voted
  by crust volume, and other categories by area with ties keeping the cell's own. Intensive
  and clock fields blend by area (soil contents by soil depth, channel width by channel
  depth), and so does the elevation residual.
- **Caps.** Thickness that stacking pushes past the Hc/Hm caps diffuses outward across the
  receiving plate's cells, through full ones, for up to 12 rings (~750 km at the default
  density), so a converted collision thickens a belt instead of one column. Hc/Hm are then
  clamped into their caps (the suture-accretion limit), shifting elevation isostatically.
  This clamp is the only place volume leaves. It also clamps any column a pre-#256 save
  holds past the caps, which the line engine itself does at the end of its next step (#262);
  the report separates the two (`source_over_cap` versus `clamped`).

## 5. Tolerances and results

`ConversionReport` (in `World.surface_conversion` as a summary, in full from
`convert_world_to_quad`) records each quantity below. `bin/debug/convert_legacy_saves.py`
converts saves, audits the result with the #247 hard-invariant audit, round-trips it, steps
the converted world, and checks these tolerances:

| check | tolerance | why |
|---|---|---|
| Hc transfer delta: quad volume against the line volume clipped to the caps, not counting suture delamination | ≤ 1% | crust is the conserved quantity |
| Hm transfer delta, same basis | ≤ 1.5% | Hm sits at its caps more often |
| suture delamination: Hc (Hm) the clamp removes beyond the save's own over-cap volume | ≤ 1% (1.5%) | overlap crust stacked past the cap even after spreading |
| worst plate Hc volume, plates ≥ 500 nodes not touched by an overlap (< 1% of nodes stacked to or from) | ≤ 5% | each edge moves up to half a cell; an overlap legitimately moves crust between plates |
| land share of the covered sphere at the save's sea level, sampled | ≤ 1 pp | |
| continental share of the covered sphere, sampled | ≤ 1 pp | |
| uncovered sphere, quad minus line | ≤ +0.5 pp | conversion must not open gaps; measured in the #248 runs below, while the line plates' own containment test still existed |
| multiply-covered sphere (quad) | ≤ 2.0% (warn above 1.5%) | rotated lattices overlap at edges by construction; the #247 harness's C3 levels |
| sea level at conversion | unchanged | the water budget is re-snapshotted |
| #247 hard-invariant audit, at conversion and after each step | no violations | |
| save/load round trip | identical authoritative state hash | |
| provenance: every volcano node's cell is a volcano, every active countdown is kept, no creation time gets later | 0 violations | write-once and provenance fields |

Volumes use the deduplicated node areas of §4. Area shares are sampled the same way on both
sides (each of 200k sphere points reads its nearest node or cell centre within 1.5
spacings): per-node area sums would count a line overlap twice.

Exact on the synthetic shapes in `test_legacy_conversion.py` (isolated plates with a hole, a
concave notch, the antimeridian, a pole, and two disconnected fragments): every point well
inside a shape converts to its own plate, everything more than 2.5 spacings from a node stays
open, the hole, both fragments and both polar and antimeridian plates survive, nothing is
stacked or clamped, and crust volume is within 2%.

### Representative saves

Nine of the 51 real saves, chosen to span age (0–1,064 Myr), density (one at 0.5, the rest
at 4), fragmentation (the 352.4 Myr #228 reproducer and the most fragmented save, 363 Myr with
10,947 lines) and legacy damage (saves holding up to 7.6% of their crust past today's caps).
Each converted world was audited, round-tripped and stepped twice (100 kyr) beside its line
original, before #251 retired the line engine. Results are in [`analysis/issue248/`](../analysis/issue248/): the inventory of all
51 saves, one JSON per conversion, `summary.md`, and before/after renders.

| save | Myr | line nodes | quad cells | Hc Δ | Hm Δ | Hc over cap in save | Hc delaminated | worst untouched plate Hc Δ | stacked nodes | land line→quad | continental line→quad | uncovered line→quad | multiply covered line→quad | sea level after steps, line / quad | result |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|---|---|---|
| seed745352920-0y | 0.0 | 130578 | 129210 | +0.00% | +0.00% | 0.00% | 0.00% | 0.08% | 0.11% | 0.290 → 0.289 | 0.766 → 0.766 | 0.85% → 0.30% | 1.52% → 0.31% | -0 / -3 | pass |
| seed125087475-11600000y | 11.6 | 130649 | 124570 | -0.01% | +0.11% | 0.00% | 0.01% | 0.56% | 0.66% | 0.331 → 0.332 | 0.655 → 0.655 | 1.98% → 0.99% | 0.26% → 0.52% | -222 / -258 | pass |
| seed19335323-33200000y | 33.2 | 16557 | 15386 | -0.63% | -0.36% | 0.29% | 0.63% | 0.32% | 2.04% | 0.251 → 0.254 | 0.292 → 0.293 | 5.09% → 1.60% | 1.17% → 1.57% | -871 / -874 | pass (warn: multiply_covered) |
| seed343559903-104700000y | 104.7 | 110465 | 104430 | -1.15% | -0.16% | 0.14% | 1.15% | 0.22% | 3.00% | 0.204 → 0.211 | 0.698 → 0.698 | 20.80% → 20.49% | 2.25% → 0.75% | -327 / -1082 | FAIL: crust_delamination |
| seed331006609-239700000y | 239.7 | 163177 | 130845 | -0.18% | -0.12% | 3.85% | 0.17% | 0.42% | 0.97% | 0.269 → 0.279 | 0.368 → 0.370 | 1.96% → 0.77% | 0.34% → 0.55% | -1943 / -2036 | FAIL: land_fraction_delta |
| seed804913535-352400000y | 352.4 | 158589 | 129602 | -0.04% | -0.06% | 0.00% | 0.04% | 0.48% | 1.14% | 0.329 → 0.331 | 0.420 → 0.421 | 2.32% → 0.83% | 0.47% → 0.71% | -820 / -816 | pass |
| seed875551829-363100000y | 363.1 | 229650 | 129889 | +0.00% | +0.02% | 0.03% | 0.00% | 0.13% | 1.20% | 0.132 → 0.134 | 0.042 → 0.042 | 4.21% → 1.64% | 0.12% → 1.03% | -3256 / -3251 | pass |
| seed579428537-626500000y | 626.5 | 222068 | 130346 | +0.04% | +0.08% | 7.62% | 0.00% | 0.27% | 1.45% | 0.195 → 0.196 | 0.043 → 0.043 | 4.28% → 2.01% | 0.24% → 1.03% | -3161 / -3158 | pass |
| seed896200538-1063700000y | 1063.7 | 151091 | 126176 | -0.39% | -0.01% | 1.61% | 0.39% | 1.33% | 1.90% | 0.136 → 0.138 | 0.177 → 0.177 | 11.55% → 4.13% | 0.57% → 0.89% | -2486 / -2475 | pass |

Every save passes the exact checks: no audit violations at conversion or after either step,
identical round trips, and no provenance violations. Sea level is unchanged at conversion. It
then tracks the line world within a few tens of metres, except at 104.7 Myr: that save is 20%
open sphere, which quad gap filling covers with new ocean floor on the first step (§6).

Two saves miss a tolerance, narrowly, and they are recorded as failures rather than
re-tuned away:

- **104.7 Myr, Hc delamination 1.15% (limit 1%).** 3% of this save's nodes sit in overlaps,
  the most of any save, and their crust lands on columns already near the cap. The overflow
  spreads 12 rings before the rest is removed.
- **239.7 Myr, land share +1.03 pp (limit 1 pp).** The per-plate conservation ratio thins
  or thickens a few small plates by up to 7.5%, which moves coasts. Crust volume itself is
  within 0.2%.

The policy decision does not depend on these: conversion keeps every save's crust within
1.2% and its land within about 1 pp, with no field or provenance lost.

Rerun the conversion checks (since #251 the script steps only the converted world, so the
line-side columns above can't be regenerated):

```sh
backend/.venv/bin/python bin/debug/convert_legacy_saves.py SAVE.mbworld [...] --out analysis/issue248/conversions --steps 2 --render --jobs 3
backend/.venv/bin/python bin/debug/convert_legacy_saves.py --out analysis/issue248/conversions --recheck   # after a tolerance change
```

### Inventory of real saves

All 51 `.mbworld` files on hand (`analysis/issue248/save_inventory.json`, written by an
inventory script #251 removed with the line classes) are version 1 (bare pickles) and hold
only `LithospherePlate`s; 20 of them also pickle a `_RowLookup` cache. All of them load and
convert in this build; every `.mbworld` on hand (54 files, these 51 included) loads. Older ones lack up to 44
`World` fields (all backfilled) and up to four line fields (`crust_type_code`,
`node_created_years`, `elev_change_reason`, `overlap_onset_years`; all defaulted). No line
carries a field this build doesn't know. The only line-only plate state is
`_leading_row_retreat_years` (33 saves), which conversion drops (§3).

## 6. Known limits

- Edges move by up to half a cell, so small plates (long edges for their area) see larger
  relative area changes than big ones.
- A notch or channel narrower than about three spacings is enclosed by nodes on both sides,
  so it fills. In line saves these are almost always row stubs, the artefact #228 removes.
- Where line plates overlapped, the overlap is resolved at conversion: the vote picks one
  owner and the other plate's crust stacks onto it, capped. Plates deep in an overlap can
  gain or lose a large share of their own crust that way, though the world total is kept.
- Real voids in a line save stay voids, and the quad engine's every-step gap filling (#259)
  fills them on the first step. A save with a large void will see sea level move on that
  step as new ocean floor appears. The report's `coverage.after.uncovered` shows how much to
  expect.

## 7. Multi-world registry metadata (#563)

The registry's world identity and management metadata (id, name, visibility, timestamps)
live in `worlds.json` beside the per-world checkpoints, outside the saved `World`. The
record name additionally rides in the v5 manifest as advisory metadata
(`persistence.save_world_bytes(..., name=...)`, read back with
`persistence.load_world_name`): `POST /worlds/import` names the new record from it, so a
saved planet reloads under its own name (#652). Visibility is never carried. A
replace-load into an existing record (`POST /worlds/{world_id}/load`) keeps that record's
name and visibility, and importing a legacy one-world checkpoint creates a new record.
The name key is ignored on read, so older builds load named saves and just drop the name;
pre-v5 pickles carry no name and import under an explicit or generated one.

## 8. Version 5 saves

A v5 save is `manifest.json` plus one `.npy` array per entry under `a/` (see
`backend/app/npz_save.py`), loaded with `allow_pickle=False` -- no code runs on load.
The manifest holds the envelope (`format`, `version`, `surface`), the world's scalars
and small containers, one entry per plate (header scalars, cell keys, frames, and the
`SURFACE_FIELDS` arrays), and packed ragged array columns for dataclass lists (fault
traces, magma parcels, quakes). Anything else in a world fails the save loudly instead
of being dropped silently.

All three profiles preserve the optional `volcano_sources` uint8 array (#1415).
Bits 0–2 record continental arc, hotspot tail and unknown marker history.
Bits 3–6 record decompression melting, early rift ignition, magmatic opening and
unknown vent history. Missing arrays on v5 or pickle loads default to zero.
`volcano_sources.history` gives each existing flag with no evidence its own unknown
bit before inspection, a new observation or a union with known history. When both
inputs lack the array the flags alone still encode unknown. No format bump is needed.

Three profiles share the codec with different drop sets. The default
(`save_world_bytes` -- what File > Save, checkpoints and diagnostics write) drops
only the erosion cache and derived scratch: the erosion cache is overwritten whole
by every erosion call, and the k-d trees, HEALPix index, land tree and
boundary-search scratch rebuild lazily. Default and exact saves retain the climate
and hydrology caches and the polarity frame for exact same-build continuation (H9).
Exact saves also retain the erosion cache for debug views. Compact saves drop the
step caches and rebuild them for approximate continuation. Compact-loaded worlds
use annual air-temperature diffusion, the same calculation as in-memory worlds.
Older releases used a nearest-ocean maritime blend for diagnostic compact worlds.
Loading discards legacy atmospheric CFD state in pickles and v5 saves. The climate
cache retains its saved fields. The loader converts a legacy unitless humidity index
to g/kg.

**Climate revision (#1295).** `World.climate_cache_step` records the `steps_taken` at which the
climate cache was solved; the cache describes the current plate geometry only while it equals
`steps_taken`. A save writes the cache and the revision only for a world whose climate is current;
a world with climate off, or one whose cache is behind, saves neither (a null revision), and the
save leaves the in-memory world alone. On load, `persistence._settle_climate` decides before any
migration reads the cache:

| Save evidence | Decision |
|---|---|
| Climate off, whatever the save holds | Discard; never solve. |
| Revision present and null, or unequal to `steps_taken` | Discard; an enabled world that has stepped is pending. |
| Revision equal to `steps_taken`, fields present | Keep. |
| Revision equal to `steps_taken`, fields omitted (compact) | Reconstruct from the current geometry. |
| No revision (an older save), routing step or moisture-history time contradicts the cache | Discard; the contradiction wins. |
| No revision, routing step equals `steps_taken` | Keep, or reconstruct omitted fields. |
| No revision, never stepped (`steps_taken` and elapsed time zero) | Keep. |
| No revision, anything else (including a matching time alone) | Discard; time equality cannot prove the geometry after zero-length steps. |

A cache with no recorded revision in memory (a hand-built world) is taken as current, as the
routing is; a save of such a world writes `steps_taken` as its revision. A revision that is not a non-negative integer is a `CorruptSaveError`. An enabled world that has
stepped and has no climate is `pending`: reads refuse it with `409` and one step solves it. The save
format version is unchanged.

**Compression.** `save_world_bytes` (File > Save, checkpoints, diagnostics) deflates its zip
entries at level 6, which leaves a save at about 30% of its stored size (27-33% across a young
world, a mature one and a 355 MB one). `save_exact_bytes` (replay-log records, written before
every logged step) and `save_compact_bytes` stay stored. The loader reads either method per
entry, so saves written before this change, stored, load unchanged.

User-facing saves are named `*.bloom`. Loading sniffs the content, never the
extension: `persistence.save_kind` reports `"v5"` for a zip-manifest save and
`"pickle"` for a legacy pickled save, and `load_world_bytes` reads both. The v1-v4
pickle loaders stay so `bin/debug` diagnostics and old scripts keep reading old
saves; nothing new is ever written as a pickle.


## Issue #1286: Spectral albedo, composition, and `ClimateForcing` convention

- New `World` scalars (`atmosphere_mode="manual"`, `co2_ppm=400.0`, `background_pressure_bar=1.0128447`, and the ten `{ground,vegetation,ocean,snow,ice}_albedo_{short,long}` defaults) are plain dataclass defaults, so older pickles and v5 manifests load seamlessly with manual Earth defaults.
- **Legacy vs v5 validation:** Legacy pickles fall back from an invalid `atmosphere_mode` to `"manual"` with a warning log and clamp out-of-range numeric fields. v5 saves validate newly added #1286 fields (`atmosphere_mode`, `co2_ppm`, `background_pressure_bar`, albedos, and combined composition pressure) strictly and raise `CorruptSaveError` on invalid or tampered values.
- **`ClimateForcing` snapshot schema:** Appends `forcing_convention: int = 1` and optional `None`-defaulted `ground_spectral_gain`, `vegetation_spectral_gain`, `ocean_spectral_gain`, `ocean_radiative_factor`, `snow_melt_gain`, and `ice_melt_gain` with `resolved_*` fallback accessors (`is None` check so explicit `0.0` is preserved). Malformed or unsupported future `forcing_convention` values raise `CorruptSaveError`. M2 writes convention `1`; M3 activates convention `2`; M4 activates convention `3`.
- **Convention `4` (#1287):** adds `effective_pressure_bar` and `surface_gravity_m_s2`, both
  `None` on older snapshots and required from `4` on. A retained cache older than `4` in a
  non-Earth atmosphere is rebuilt once on load from a cold humidity start, keeping its rain
  as the recycling input; Earth caches are untouched. A cached humidity state seeds the next
  solve only when its pressure and gravity match (an unrecorded one seeds only an Earth
  solve). The native extension's `API_VERSION` is `4`: rebuild it after updating.
  "Earth" means exactly 1.01325 bar and 9.81 m/s². The live gravity slider cannot land on
  9.81 again after an edit (its nearest stop sends 9.812), so a slider-edited world is not an
  Earth. **Reset to Earth** on the Planet tab sends the exact default, if the geometry edit is
  accepted.
