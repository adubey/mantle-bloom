# Issue #838: buoyant crust under strike-slip and other transport

`plateau_crust_m` (P) is the share of a column's crustal thickness that a plume head
emplaced. `buoyant_crust_time_m_yr` (M) is the sum of thickness × emplacement time, so M/P is
the material's volume-weighted emplacement time. Both live fields are extensive
([RFC 0007](../../rfc/0007-mantle-plumes-and-plateaus.md), lifecycle table). On oceanic
columns `0 ≤ P ≤ max(Hc − 11 km, 0)`; on continental columns P = 0.

## Defects found on `b11f374c`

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
columns swap. Measured by calling `_conserve_sheared_extensive_fields` directly:

| Quantity | Before | After |
|---|---:|---:|
| Hc, km | 17, 8 | 6.286, 13.357 |
| P × area | 6.000 | 4.714 |
| M / P, Myr | 100 | 127.3 |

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
| `terranes.apply_phase_audit` | Scales both; keeps M when P is already 0 | Clear the orphan moment |

## Accounting decision

No new sink. Unplaceable volume is booked to `clipped_m3` through
`terranes.record_clipped_by_phase`, attributed to `fault_shear` or `fault_relief`, and a
`fault_relief` phase audit runs straight after `update_faults`. A post-fault audit alone
could not work: shear has already removed the volume by then.

## Out of this issue

Two defects in the topology bracket of `world.step_world_progress` were found in plan review
and are not fixed here: a failed rift's `thinned_m3` booking is counted again in
`topology_removed_m3`, and merge remapping can leave P above the column's excess with no
audit until erosion.
