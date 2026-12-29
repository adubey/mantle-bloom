# Issue #838: buoyant crust under strike-slip and other transport

`plateau_crust_m` (P) is the share of a column's crustal thickness that a plume head
emplaced. `buoyant_crust_time_m_yr` (M) is the sum of thickness × emplacement time, so M/P is
the material's volume-weighted emplacement time. Both live fields are extensive
([RFC 0007](../../rfc/0007-mantle-plumes-and-plateaus.md), lifecycle table). On oceanic
columns `0 ≤ P ≤ max(Hc − 11 km, 0)`; on continental columns P = 0.

## Defects found on `b11f374c` (all three fixed here)

1. **Shear restores P and M separately.** `_conserve_sheared_extensive_fields` bounds P by
   the column's excess but restores M's whole integral. In the example below the surviving
   plateau's emplacement time moves from 100 Myr to 127.3 Myr, and the lost volume is booked
   nowhere: the later phase audit sees a plateau already within bounds.
2. **Fault relief moves Hc without the tracers.** A donor can be left over its bound while a
   receiver has room.
3. **The merge remap restores P and M by separate ratios** (`quad_merge._transfer`), so
   partial coverage can give a new cell an emplacement time no contributor had.

### Shear example

Two oceanic cells with areas (1, 2), Hc (17, 8) km, P (6, 0) km emplaced at 100 Myr. Their
columns swap. Measured on `b11f374c` by calling `_conserve_sheared_extensive_fields`
directly (volumes are thickness × area in km × area unit):

| Quantity | Before | After, on `b11f374c` |
|---|---:|---:|
| Hc, km | 17, 8 | 6.286, 13.357 |
| P × area | 6.000 | 4.714 |
| M / P, Myr | 100 | 127.3 |

With the fix the same 4.714 survives at 100 Myr. The other 1.286 is reported as clipped.

### Relief and merge examples (by hand)

- **Relief.** Two equal oceanic columns, Hc 17 km and P 6 km each; 1 km of Hc moves from one
  to the other. Untouched tracers leave the donor 1 km over its 5 km bound while the
  receiver has 1 km of room. A whole-column share, as continental material uses, would leave
  it 0.65 km over. Fixed: P becomes (5, 7) km with nothing clipped.
- **Merge.** Two new cells of equal area, A half covered and B fully, both with P 6 km,
  emplaced at 0 and 100 Myr. Restoring P by its own ratio (0.75) and M by another (1.0)
  dates B at 133.3 Myr. Fixed: B tops A up by 1.5, giving dates of 33.3 and 100 Myr with
  both integrals conserved.

## Capacity matrix (strike-slip shear)

| Case | Result | Test in `backend/unit_tests/test_faults.py` |
|---|---|---|
| Zone has room | All P kept | `test_shear_keeps_plateau_volume_when_the_zone_has_capacity` |
| Zone partly short | Excess clipped, date kept | `test_shear_keeps_the_surviving_plateaus_date` |
| Columns end below 11 km | All clipped, M = 0 | `test_shear_clips_everything_or_nothing_below_the_oceanic_reference` |
| Slip under a node spacing | Nothing moves | `test_shear_moves_plateau_only_once_slip_reaches_another_node` |
| Overlapping or separate faults | No transfer between zones | `test_shear_keeps_plateau_within_its_own_fault_zone` |
| Continental hosts in the footprint | P moved off them, within the zone | `test_shear_moves_plateau_off_continental_hosts_within_its_zone` |

## Writer inventory

| Writer | How it treats the pair | Action |
|---|---|---|
| `plumes._deposit_on_plate` | Source: oceanic heads add P and P × time | None |
| `faults` shear | Separate restoration | Couple, per local zone |
| `faults` relief | Tracers untouched | Move the displaced share with Hc |
| `quad_merge._transfer` | Separate ratios | Couple |
| `quad_merge._place_stacking_overflow` | Shared share and placed fraction | Test only |
| `quad_tectonics` column update, stretch, rift, consumption, accretion, docking, conversion | Shared fractions | Test only |
| `crust_transfer` column transfer and underthrust | Partitions both together | Test only |
| `sparse_quad_patch` refine, coarsen, split, failed rift | Shared weights | Test only |
| `rift_strength`, `rift_damage` flank transfer | Shared weights and retained shares | Test only |
| `gaps` frontier growth | Delegates to the rift pathway | None |
| `magma_transport`, `hydroclimate/volcanism` | Change Hc only; column audits apply | None |
| `terranes.apply_phase_audit`, `audit_world` | Scaled both, kept M when P was already 0, skipped plates holding only M | Clear the orphan moment |

## Accounting decision

No new sink. Unplaceable volume is booked to `clipped_m3` through
`terranes.record_clipped_by_phase`, attributed to `fault_shear` or `fault_relief`, and a
`fault_relief` phase audit runs straight after `update_faults`. A post-fault audit alone
could not work: shear has already removed the volume by then.

## Out of this issue

Two defects in the topology bracket of `world.step_world_progress` were found in plan review
and are not fixed here ([#1453](https://github.com/adubey/mantle-bloom/issues/1453)): a failed rift's `thinned_m3` booking is counted again in
`topology_removed_m3`, and merge remapping can leave P above the column's excess with no
audit until erosion.

## Replay (registered before running)

`bin/debug/fault_buoyant_replay.py`, five 1 Myr steps of `melting-lesson.bloom` (120 Myr,
5,280 plateau cells), on `b11f374c` and on the branch.

- Expected: on `main`, plateau volume changes across `update_faults` with nothing booked, or
  its mean date moves. On the branch the unbooked change is zero to 1e-9 of the volume.
- Primary metric: unbooked volume change across fault processing. Threshold: 1e-9 of the
  plateau volume on the branch.
- Secondary: mean emplacement date, docked volume, median step time (investigate over 5%).
- Trajectories may differ afterwards, because the docking draw keys on the date.

### Results

Save SHA-256 `74cc83be702702e95742801ecc21ce26f5fb6d7cd26f29cf36f24d5f4418e486`; branch at
`99b502bd` plus the script's whole-run totals, `main` at `b11f374c`; four runs per arm. Ledger
and volume figures repeated exactly across runs.

| Five 1 Myr steps | `main` | branch |
|---|---:|---:|
| Plateau cells changed by faults, per step | 0 | 52–94 |
| Unbooked volume change across the fault phase, m³ | 0 | ≤ 2 (of 1.6e16) |
| Clipped as `fault_relief`, m³ | — | 3.2e6 |
| Clipped as `capped`, m³ | 4.53e13 | 3.26e13 |
| Clipped as `tectonic`, m³ | 1.61e13 | 1.54e13 |
| End plateau, m³ | 1.61504e16 | 1.61629e16 |
| End mean date, Myr | 64.815 | 64.847 |
| Docked over the run, m³ | 8.55e13 | 8.60e13 |
| Median step, s (four runs) | 4.37–4.69 | 4.44–4.78 |

- **The expectation for `main` was wrong.** Nothing changed inside its fault phase: relief
  leaves the tracers where they are. The columns it overfills are clipped later, which is why
  `main` books 1.27e13 m³ more under `capped` and ends with that much less plateau.
- **The threshold was met on the branch:** unbooked change is about 1e-16 of the volume.
- **Only relief was exercised.** On `main`, where shear is the one fault path that writes the
  tracers, no plateau cell changed, so no shear copied plateau in this run. Shear is covered
  by unit tests only.
- **Runtime:** the first pair differed by 6%; three repeats overlap, so no slowdown is shown.

