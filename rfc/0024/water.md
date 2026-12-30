# RFC 0024 — Water handoff

This is the delivery contract for [Stage 1a and later](../0024-edge-river-channels.md#delivery-sequence).
The reporting release only observes committed results. All transfers below are
in m³. Stock fields expressed as depths use the owner's actual cell area.

## One advance

1. Reconcile topology, ocean mask and prior storage by lineage. Resolve a
   genuinely orphaned stock against the new connected graph. Snapshot land,
   ice, lake, reach and retained surplus inventories. Freeze forcing and the unmanaged breach result.
2. Use RFC 0015's opening wet fraction once. Before ET or phase changes
   require wet precipitation + ice snow + ice rain + bare snow + bare
   rain = imposed precipitation per cell. Freeze these allocations, the
   glacier march, dry ET, dry runoff, opening dry fraction for transit
   loss and groundwater relocation including direct ocean supply. Route
   bare snowmelt in the dry class after relocation. Track glacier input
   separately. Each boundary flux belongs to one component.
3. Partition sources and reach stocks **before** calling either native sweep.
   Mark the complete upstream and downstream closure of each timed path,
   including tributaries, receiving lakes, storage and potential reversals.
   Merge intersecting components. Use native settlement and overflow passes
   only on independent unmarked components. Never feed a marked event into
   their source arrays. Rewind and expand the closure if a new connection
   crosses it. Check disjoint ownership by source, path, event and time.
4. Inside each trial of `_solve_lakes_self_consistent_temp`, restore both lake
   and reach opening stocks, loss shares, tags and prior temperatures from
   the snapshot. Apply the trial temperature field. Run the selected two-pass or interleaved
   solve on marked components, updating evaporation, transit loss
   and actual delivery at each event. Changing masks affect storage
   and receivers. Never repartition the frozen sources mid-trial.
   Compute updated temperatures for the next trial. Charge up to the
   current six complete routing trials to G7, including discarded work.
   If the convergence criterion fails, use the bounded fallback.
5. Keep only the accepted trajectory. Combine its disjoint contributions
   with the untouched native results. Build silt inputs, source audits,
   erosion forcing, discharge and storage changes from those same transfers.
   Where incision is enabled the entire coupled trial remains private until
   the [material update](material.md) also passes. Follow the
   [outer sequence](#sea-level-and-step-order) through sea level and stats.

With 100 m³ of bare snowfall fully melted locally, wetting halfway through
cannot add another 50 m³ of wet precipitation. Count the snow once, melt
as a transfer and zero new precipitation at wetting. Repeat with a rejected
trial and two calls. In split calls recompute from each opening mask and
close against the same total forcing, even if the partition changes.

For the partition test, let N be all native sources, X the marked subset
and T the inputs to the timed solve. Require T = X by source and the sum
of physical inputs = (N − X) + T. The two paths can deliver **different**
volumes in one interval. Check the difference against storage and losses.
With 100 m³ debited by A, 30 m³ left in the connecting reach and 5 m³ lost,
require exactly 65 m³ added to B. A native shadow credit of 100 m³ to B
must contribute zero. Repeat with a rejected first temperature trial and
an independent native tributary, then verify no credit leaks across trials.

## Transfer accounts

| Movement | Debit | Credit |
|---|---|---|
| Direct wet interface | Sending lake | Receiving lake, internal transfer once |
| Lake to reach | Lake `overflow_out_m3` | River `input_m3`, identified within it by `lake_overflow_m3` |
| Reach to lake | River `land_settlement_m3` | Lake `external_supply_m3` at receiving leaf |
| Reach loss | Gross reach outflow | River `evaporation_m3` |
| Reach to sea | River `ocean_export_m3` | Named ocean mouth |
| Lake directly to sea | Lake overflow | Named ocean interface, no reach input |

Lake-origin water reaching the ocean is a diagnostic subset. Never add
it again to export. Cancel transfers only across the ledgers they join.
Close each reach from opening stock + inputs − gross out − closing stock,
with gross out split among downstream delivery and loss. Distinguish
direct precipitation, groundwater and ice inputs from transferred water.

For `_final_body_silt_supply` separate the routed lake-origin share from
ordinary external water. Use its actual delivered volume once as a transfer
between original and receiving leaf, excluding it from the external **silt**
subtotal. Preserve native cancellation of same-final-body and cyclic
transfers. Carry sparse source-leaf shares on in-transit lake releases
through mixing, loss and reload until first settlement. Map them through
the same lineage as storage. A vanished source with no successor is an
external silt input at first arrival. Never count the original gross spill
or the same delivery again. These shares are annotations within M.

## Changes of owner

Use the native whole-cell reach condition on the current state
`~is_ocean & (lake_depth + lake_ice_m <= 1.0) & (source_targets >= 0)`
(depths in m). Where eligible, reach stock is distinct from any shallow
lake stock. Wet area alone transfers nothing. Split when depth exceeds
1 m, credit the entire remaining reach and tags once as lake settlement
without further loss, then route incoming water to the lake. On exposure
initialize an empty reach. A lost target triggers topology reconciliation.
Apply the same rule to local overlay stock. Test 0.99 → 1 → 1.01 → 1 m,
partial wetting, mixed stock and reload at every transition. This cutoff
governs routing only.

A closed, capacity-limited basin can have **no** physical outlet. Give its
unplaceable liquid a named, persistent local inventory in m³, keyed by
source footprint, including beneath grounded ice. This is unresolved ponded
water, a separate part of total land water. It has no resolved surface,
evaporation or erosive work. Include it once in the land subtraction used
for sea level. Report its volume, age and area separately. A persistent
increase across consecutive common checkpoints requires investigation
before rollout. It cannot count as successful drainage in G3 or G5.

Divert cap excess to this inventory by an explicit lake-to-retained
transfer **before** sending anything to a land sink. Add corresponding
transfer terms to both residuals. Preserve source tags at transfer.
At opening and each geometry or capacity change, restore storage up to available
capacity first. Route any remainder only through a verified connected
exit, or credit a newly inundating ocean cell once. Treat this as delayed
settlement with no artificial incision. Keep the balance if still closed.
On splits distribute by surviving overlap, on merges sum, and on endpoint
loss use the parent water remapper before key deletion. With no successor
or ocean interface retain the geographic footprint until resolved.
Forbid the unlocated ocean helper on this path, including native fallback.

Test the ice-only closed root (10¹⁰ m³) and capped siblings without a
parent outlet through the river solve and sea-level update. Require a
single local owner, zero ocean export and unchanged total water through
repeated reconciliation, forced fallback and reload. Then thaw, provide
half-capacity and finally open a verified outlet. Recover every m³ once.
Legacy saves have no retained stock or source tags. Persist both in both
formats. Trace all parent writers and bound each tagged sum by its stock.

## Sea level and step order

From 1a share one inventory between `other_trapped_water_volume_m3`,
`_occupied_liquid_floor` for partial ocean fill, `water_inventory_readout`
and the glacier march's `lakes_trapped`. Include all positive lake liquid
(even below 1 m), lake ice in water equivalent, native river, overlay
and retained stock once each. Use physical cell areas and distribute
extensive records over their actual footprints. Add glaciers separately
once under existing ice conventions. Exclude all nested tags. Debit the
same non-glacial volume from available ocean water and occupy that
much cavity space using equivalent depth in Branch B. Version this
change. On first opt-in from legacy state preserve every stock, report
the formerly omitted shallow volume and recompute sea level against the
same planetary total. Never repeat the adjustment on reload.

In `step_world_progress` keep erosion, resource input capture, unloading
faults, volcanism, resource formation, tracking, column clamps and craton
update in order. After each geometry writer update the affected records.
After the last writer reconcile capacity and all boundary transfers before
`update_sea_level(partial_fill=True)`. Immediately afterwards, before stats
or save, settle only newly ocean-owned inland water at its named cells.
Transfer lake liquid, lake ice equivalents, native river, overlay and
retained stocks. Leave `glacier_depth` under RFC 0015 D6, including
marine ice. Transfer only cells classified as ocean by the solved mask.
Keep the remaining land share of spanning records. Reduce occupied volume
and increase available ocean volume together. Recheck the partial-fill
solution from the pre-transfer snapshot with the proposed ownership.
Iterate masks without advancing time, applying only the final transfer
set. Require stable ownership and G1 closure within 16 solves. A cycle or
exhaustion rejects the step. No extra runoff, surge, work or ocean input.

Commit a boundary record keyed by step, cell and source inventory.
Include late capacity transfers as well as final drowning. Post the
signed change to each affected closing stock and matching transfer or
ocean credit once. Rebuild `hydrology_cache` closing fields and lake,
river and land ledgers from the accepted flow plus these records before
`record_stats`. Cancel internal moves in the land balance. Preserve
the pre-boundary flow ledger for diagnosis. Never count drowning as
spill or add it again to discharge. Require cached and live stocks,
ice, sea-level inventory and step residuals to agree before save and
on reload, including a submerged cell with persistent marine ice.

Thaw 5 × 10⁹ m³ of retained water over 10,000 km² into 0.5 m of liquid.
Repeat across 1 m at fixed total with the balance in reach or retained
stock. Require unchanged ocean residual and free cavity at fixed terrain
through conversion, overlay routing and reload. Then drown part of the
footprint after a final clamp. Require the exact paired credit, unchanged
global water, no inland stocks on ocean cells and idempotent reconciliation.

## Meltwater audits

The two loss classes determine attenuation. They cannot identify origin.
Track interval glacier input and bare snowmelt separately inside the
accepted solve. Include upstream ice transfers and direct ocean input.
Advect each tag at its fraction of mixed stock, then apply its class loss.
Stop a tag at its **first** settlement, including transfer into retained
storage. Keep this as a named settlement category in the audit. A later
spill starts as lake water. Reconcile each input to direct and routed ocean
delivery, land settlement, loss and the interval's surviving river stock.
Opening stock is excluded from new-input tags. For a cross-step tracer
test carry the original cohort separately from the per-step totals.
Replace the independent constant-input `_meltwater_source_ledger` sweep
on marked components. Apply tags to actual fallback fluxes as well.

Send steady input I through two initially empty lossless reaches with
equal fixed τ for one τ. Require delivery (3/e − 1) Iτ ≈ 0.10364 Iτ,
first stock (1 − 1/e) Iτ and second stock (1 − 2/e) Iτ. Passing an
interval mean would give 0.13534 Iτ. Repeat for each tag and coincident
overflow with distinct class losses. Check each against actual receiving
volumes and a refined integration, also under 1b when enabled.

## Downstream consumers

The velocity reference is a physical assumption. In 1a use the bounded
native τ = clip(L/(0.19 Q_ref^0.29), 1 s, 1 yr), with the upper bound for
a zero reference. Use prescribed τ instead for the analytic fixtures.
Keep the current loss fractions for a single traversal. Apply them once
to exiting volume, never to the surviving stock on every subdivision.

Use the same resolved hydrograph for optional river marching or explicitly
disable that combination. Never add synthetic erosion forcing to real water.
Native `breach_surge` uses `lake_component_size` (node count, about
4× as large at density 4 versus 2 for equal area), step-scaled
`river_evap_fraction` and whole-call forcing if `should_spill` fires even
once. Keep that behavior only in the control. In 1a and 1b apply the
4,000 mm/yr per wet node calibration at the sink and again at a distinct
rim **only during verified positive physical spill**. Split on start,
stop and wet-count change. For this synthetic signal alone fix attenuation
with `river_transit_loss_fraction` at
`RIVER_TRANSIT_LOSS_REFERENCE_YEARS` (100,000 yr), independent of outer
duration. Retain native ocean, spilling-source and rim exclusions.
At 25 °C on 100 non-excluded hops require 0.98¹⁰⁰ ≈ 13.26% survival.
Repeat at 50 and 200 kyr with per-hop losses of 1% and 4%. Route the
signal separately. Integrate √(physical accumulation + routed signal)
in common rate units over each active interval, including physical flow
alone outside it. Never take the root of an outer mean. This can increase
native river demand and its actual rock debit. It contributes nothing
to discharge, W, managed cutting power or managed `applied_river`.
Book all extra native removal and sediment in the rock ledger.
Require 1c to remove that influence throughout the managed chain,
including upstream signal, before 3b. Compare one year of spill in
1, 10,000 and 100,000 years of otherwise quiescent conditions. Require
identical integrated synthetic forcing, demand and applied rock at fixed
geometry and nonbinding limits.

For equal duration the larger Q does more work. For fixed volume V over
duration T, W = √(VT) under uniform flow. One year gives just 1% of the
work over 10 kyr. A threshold or a superlinear discharge law could instead
favor outbursts. Such a change requires separate evidence and a decision.

Split at both deposition limits and changes of slope or source. Evaluate
`water_accum_m > DEPOSITION_MIN_FLOW_M` and
`river_speed < DEPOSITION_SPEED_THRESHOLD` together at each time. Route
accepted sediment and continental material for that interval with the
existing clipped retention fraction (0 to 0.95) only while both hold,
then apply lake capture. Use the actual incoming and detached loads for
that segment, distributing steady sources by elapsed time. Sum deposited
and outgoing volumes. A mean retained fraction, when reported, is weighted
by incoming load. Test a pulse below, within, above and back through the
window with irregular sediment input. Preserve zero-flow and terminal
behavior on native paths.

Integrate the shelf response clip(Q/Qref, 0, 1) over time before applying
the oil and gas rate and storage cap. Two equal halves at Q/Qref = (0, 2)
give mean 0.5, while (0.5, 1.5) give 0.75. Integrate riparian productivity
only for depositing time with qualifying land conditions. Update the
soil response in chronological order across the switches. Test both
against split calls. Display means never drive these event calculations.
