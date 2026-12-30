# RFC 0024 — Phase 1 reporting specification

Start with the [accepted ledger probe](diagnosis.md#first-decision).
For a probe-only release apply the applicable stock, source, identity
and parity checks to existing records. Detailed branch capture and
two-pass fixtures apply when escalating to the fallback.

Read [capture and replay](#capture-and-replay), [accounting](#reconciling-the-lake-log)
and the [startup comparison](diagnosis.md#startup-comparison).
The [implementation map](#implementation-map) lists the code and tests.

An **outer call** advances the world once. The lake solver divides that
time into **slices**. It may visit a body several times in one slice.
These **passes** take no extra time. A **reach** is the river segment
that can store water between two nodes. **Settlement** is the point
where routed water leaves the river for a lake, a land sink or the sea.

## Reporting contract

A **posting** is a debit or credit in the native accounts. Keep
every posting in order, including errors. Follow a transfer through
later accounts without counting it as new water. Whether the water
could make that journey belongs to [Phase 2A](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md).

## Capture and replay

Use a new `bin/debug/lake_river.py` with `capture`, `reference`,
`report` and `compare` modes. Follow the [existing capture example](../../bin/debug/capture_lake_solve_failure.py)
for local, trusted inputs. Keep captures private. Publish the revision,
dependency versions, manifest, checksums, commands and compact results in
`analysis/issue<N>/` for the reporting issue.

### What runs live

Use an external wrapper in a dedicated debug process, following
`capture_lake_solve_failure.py`. Install wrappers at the Python names
the caller resolves, before stepping, and restore them on exit. Run
one world at a time. Use the same application build without wrappers
as the control. This design adds no application switch or third run.

Wrap `compute_hydrology` and its stage calls. Capture the sea surface
`world.sea_level_m` used to form the routing mask, with its vertical
datum, at every scored call. Snapshot the gathered
plate keys and the arguments and results of `_lake_cap_handoff_mask`,
`_transfer_lake_cap`, `_lake_interface_pass`, `_downhill_flow_target`,
`build_lake_hierarchy` and `advance_lake_ice` as well as the
[water transfers](#where-to-observe-the-water). Reconstruct derived
values from these boundaries offline. If a required input cannot be
captured or reconstructed exactly, stop and document the missing
boundary before proposing any in-app hook.

At each boundary below, copy the exact arguments **before** mutation.
Preserve array precision, order, shared references, node and neighbor
order, forest state, physical constants and resolved switches. Include
terrain, pass inputs, cell keys, previous channel depths, positions,
areas, prior stocks, climate and any saved discharge used at startup.
Store live comparison values or exact serialized field bytes before later
writers change them. Include final outputs, ledgers, all transfer
arrays and mutated inputs used downstream.

In `_solve_lakes_self_consistent_temp` retain just the latest candidate
input image and result identity. Replace both on each invocation of
`solve_lakes_prognostic`. Commit only the image whose result is returned
by the wrapper, before phase rewrite. Save the static hierarchy once
per call as a flat table of parent and ordered child indices, leaf
members and scalar fields. Avoid recursive pickling. Reconstruct
iteratively, preserving aliases and exact member order. Stream any
extra ordering data needed for exact reconstruction. Check static
fields for changes and start a new version if they differ. Before
each trial snapshot the mutable fields, including
`current_water_elevation` and `is_spilling`. Never infer them from
the final forest. Retain only the accepted trial, retry count and cost.
Before the pilot round-trip a 3,500-level chain and check exact
membership, ordering, aliases and peak memory. Report the deepest
observed hierarchy and capture size in the pilot.

No live per-body log, extra solve or change to ordering, arithmetic,
random draws, legacy traces or caches. Publish a complete call snapshot
atomically after final accounting. A failed copy, missing boundary,
identity mismatch or incomplete write invalidates that capture.
Finish the original computation unchanged.

### Two offline passes

Use fresh copies from the same immutable snapshot with the same build
and runtime. For every captured stage compare returned fields, array
bits, post-call mutations and source-to-target totals to the live record.
Check joins between stages as well as each stage in isolation. Reject
a wrong revision or any mismatch. No replay writes back to the world.

1. **Reference.** Replay the native routines with a separate test
   harness. At the entry and return of each body advance and settlement
   pass, read the active leaves, slice bounds, stocks, capacity inputs,
   wet area, accrued loss, pending and held balances, credits and export
   arrays. Record transitions at splits, mergers and releases of holds.
   Read these values before and after the transition, even inside a
   single pass. Check aggregate sums against the captured live outputs.
   Use before/after deltas and an independent check of each
   [body balance](#body-balance-in-m³) for observed amounts.
   Include zero-posting intervals. Use sparse changes and running sums.
   This harness reads native state directly. It cannot use the reporting
   callbacks, their IDs, their event list or their inferred routes.
2. **Report.** Replay with the posting observations below, then join
   its results to the frozen reference by stable cell keys, activation
   and interval. Compare every identified transfer and residual.
   Deliberately suppress a posting and alter an owner in separate tests.
   Both mutations must fail with the reference unchanged.

The detailed **report replay** uses an instrumented copy of the
pinned Python function in an isolated process. Insert read-only
observations immediately after the effective target, `route_source`
and hold or defer choice are known, before any early return. Strip
the inserted calls and require the same syntax tree as the original.
Compare every exit, mutated buffer and returned value with the
unmodified reference, including held and deferred fixtures. Never
patch the live run. If a branch cannot be observed this way, stop.

Pin the source revision, compiled extensions and boundary signatures.
This plan assumes the Python body advances on the proposal revision.
If [#1422](https://github.com/adubey/mantle-bloom/issues/1422) batches
them in Rust first, require equivalent per-body pre/post state from
a replay-only adapter. Verify it against the shipped kernel on the
same snapshots. A missing boundary blocks the affected comparison.
When the kernel changes, repeat parity and any affected measurements
on a fresh matched baseline. No change to optimization is required.

Both passes use the existing solver. Agreement checks fidelity.
Use hand-computable fixtures and an independent calculation of
the local volume and loss terms below. If a native transfer cannot
be separated, preserve its aggregate and label the allocation unknown.
Do not use the report to fill gaps in the reference.

### Where to observe the water

Use one call ID, a stage and a pass on every record. Capture the
following inputs and outputs live. Derive the detailed entries offline.

**Before surface routing**

- For `groundwater_emergence` and `relocate_groundwater` capture the
  original rain runoff, share, reach limit, emergence index, ocean mask
  and relocated arrays. For each eligible land source with a different
  destination multiply its original rate by share and elapsed years.
  Debit the origin once. Credit land emergence to the first sweep or
  direct ocean discharge to its named ocean cell outside both sweeps.
  Reconcile all moved volume to `LandWaterLedger.groundwater_bypass_m3`
  and its ocean subset to `groundwater_to_ocean_m3`. The subset is
  already in the total. Do this before adding bare snowmelt.
- Capture integrated ice release and bare snowmelt before conversion,
  their converted rates, rain on ice, ice mask, heads, targets and
  output of `_route_glacier_water_to_margin`. Replay by source to
  margin, direct ocean receipt or unresolved sink. Compare summed
  deliveries with the native output, keeping off-ice sources in place.
  Trace bare snowmelt separately on the dry path. Apply the
  [startup audit](diagnosis.md#startup-comparison) even below one year.
- Report both relocations separately in m³. Neither relocation itself
  is a hydraulic outlet. A later floor or lake handoff of that water
  gets its own linked posting. Never hide an unmapped origin.
  Missing a known relocation fails P1-accounts.

**River and lake sequence**

1. **Source routing.** In `compute_hydrology` capture the downhill
   graph, the effective owner, rim and target chosen by `floor_drain_targets`,
   and the first river sweep. Include precipitation routed outside the
   reservoirs with its own loss and settlement rules. A dry sink can use
   an ancestor's outlet here. Count its actual post-loss throughflow once.
   Only settled supply enters the lake account. Never invent a lake debit.
2. **Lake solve.** In the report replay, copy scalar values and indices
   at the native branches. Use the accepted input snapshot only.
   Link credits and exports to the two river passes.
3. **Overflow routing.** Capture the rebuilt graph, overflow inputs and
   settlement before `_deliver_unowned_river_overflow_to_ocean` changes
   land entries. Record the correction separately. Preserve direct
   exports to ocean cells. Finalize the report only after this step.
   For zero-duration bootstrap label bypassed steps and nominal rates.
   Count no elapsed volume from a nominal year.

Identify the two **physical** calls to `route_river_reservoirs` by
their caller and purpose. The two sweeps inside `_meltwater_source_ledger`
are attribution checks. Mark them separately and exclude them from all
physical totals. Never infer the pass from its ordinal number.

For each physical sweep record the input graph and
effective targets after cycle handling, storage mask, order, τ in seconds,
forcing by class, losses, initialized opening stock and interval. Capture
inflow, gross outflow, evaporation, `routed_m3`, closing stock and
settlement. Reconcile each reach independently. Track the first
recipient before any correction. Keep river balances separate from the
lake account. Replay offline, with no additional solve in the simulation.

#### The river at reload

Before the first sweep record persisted river depth × area, actual
initialized volume and their signed difference per cell in m³. A
positive-duration call with no positive prior stock can initialize
from cached discharge or, without a usable cache, computed runoff.
Record the chosen source, reach eligibility, discharge Q and residence
time τ. Reconcile initialized stock to Qτ on storing reaches. Count
the adjustment once as initialization, never as fresh runoff or a
release of persisted water. Track drowned stock separately. The
overflow sweep starts with zero prior stock.

#### Snow on a wet slope

After removing snow already handed to the glacier march, preserve
two locations for each remaining wet snowfall input. The combined
column follows `wet_settled` to the drainage sink. The ice partition
uses `frozen_wet_snow_mm` at the original cell. Record the phase
increment and any clipping at that cell. Join both records to one
source. Flag a mismatch even if world totals agree. Never add that
snow twice or silently relocate it to close a local account.

### Posting fields

| Field | Rule |
|---|---|
| Key | Outer call, accepted solve, slice, pass, sequence. Give boundary actions their own phase. Link holds and resolutions by ID. |
| Debit | Actual sending body at the handoff or original storage cell. A contributing leaf is optional. |
| Route | Selected outlet owner, near node and target from the same lookup, including any escalation. Record the actual receiving leaf, reach input, ocean cell or unresolved sink separately. |
| Interface | Record the chosen near and far cells where known. Preserve missing or invalid indices. Leave hydraulic access to Phase 2A. |
| Mechanism | Record both origin and current hop. Distinguish rim, floor, tier, ice-only, closed, merge settlement, round-off, cycle break, displacement, orphan and mask change. Keep the chain of posting IDs. |
| Disposition | Pending or deferred credit, hold, release, export, or reclassification. Record m³, time bounds and the native posting, if any. |

### Lake accounting boundary and identity

Balance only the combined liquid and lake-ice
column in one accepted `solve_lakes_prognostic` call. Start with
`lake_opening_column` after the opening cap handoff. Copy closing values
before `advance_lake_ice` and the in-place phase rewrite. Reconcile cap
transfers, snowfall, subsequent ice partition, sea level and between-call
remaps separately in the startup study. This within-solve account cannot
establish conservation across a world step.

For startup record the map from each old surface key to its successor
keys, transferred areas and water shares at remapping, gather and
scatter. Capture the actual mask inputs, ownership and sea-level
thresholds at each gather. Log ambiguous joins. Wrap the world step
and its call to `update_sea_level`. Record liquid inventories and masks by surface
key before and after each boundary, the trapped volume actually
supplied to the sea-level calculation and partial fills. Reconcile
storage changes separately from threshold changes. On 1 m² a fall
from 1.01 to 0.99 m removes 1.01 m³ from the trapped total at the
1 m cutoff. Storage fell by only 0.02 m³. Neither figure alone proves
delivery to the sea.

From the snapshot build a separate local read-only
`observer_node_ids` from surface key and plate ID in gather order.
Keep `trace_node_ids` and cached `lake_trace_node_ids` under the legacy
switch alone. Never cache the observer mapping. Key a leaf by its sink cell,
requiring unique keys within the solve. Use explicit fixture keys in
standalone tests. Fail identity coverage on collisions. Intern each
sorted set of leaf keys once. Reference it by ID plus an activation
counter scoped to the call. A lifetime starts on first activation and
ends on disappearance or solve end. Every split or merger closes the
departing bodies. Reappearance increments that set's counter, including
a re-merge in the same slice. Unchanged bodies keep their identity.

Capture the sender at each deposit into
`cycle_surplus`, even if native code aggregates on one receiving leaf.
Carry its identity through release or escalation. `trace_source` can
be the first enumerated leaf of a pooled sender. Keep that representative
only for legacy parity. Unless independent shares exist, leave the pooled
contribution by leaf unknown. Never pair a child's rim with a parent target.

### Reconciling the lake log

Follow each posting once, including intermediate hops
through an already full receiver. Use the lake solver ledger before river
routing, with separate totals for the following accounts.

- For each export set the new log field `native_overflow_node` equal to the actual array
  index after fallback (outlet target, sink or orphan origin). Reconcile
  valid indices to `overflow_m3`, their ocean subset to the solver's
  `overflow_to_ocean_m3`, and valid plus unindexed exports to
  `overflow_out_m3`. Log an invalid index separately with no invented
  recipient. Flag it for diagnosis. Observe bulk orphan writes per cell
  in both orphan paths. An empty forest exports prior depth × area only
  for nonempty cells and positive elapsed years. Otherwise preserve it.
- Compare only booked internal credits with `internal_transfer_m3`.
  Pending or deferred consumption does not earn a second credit. At a
  hold put volume in transit. Resolve it once to the chosen account.
  A broken cycle releasing into deferred storage without a native posting
  belongs in a separate unbooked transfer total.
- At opening record water displaced by a glacier from its old cell to
  the first receiving lake **before** orphan export. Itemize this and
  other mask reclassifications outside both transfer totals. Retain
  unmatched origins until their actual disposition is known.

### Body balance in m³

For each lifetime compute the signed raw
residual R = opening + supply + credits − debits − net losses − closing.
Use changes in charged losses on repeated passes. Carry actual cell
stocks between lifetimes on a split or merge. Balance pending, deferred
and held accounts separately. Require empty transit accounts at successful
settlement and one receiving credit or closing balance per debit.

For each update capture the native values before and after the depth
write. Let A be available water including restored prior losses. Let
(V, L, O, h) be the returned volume, booked loss, overflow and level.
Let S be the area integral of written depth. Preserve two signed terms.

    integration residual = A − V − L − O
    write-back residual  = V − S

Compute R independently of those terms. Require
|R − Σ(integration residual + write-back residual)| ≤ ε per lifetime,
where ε = 10⁻⁹ × max(1 m³, gross throughput, opening stock). Include
the signed sum of measured input accumulation and reduction rounding
if needed, itemized separately against a high-precision sum of the
same operands. Never use R as a correction. Require each native amount
and residual reproduced to ε or better. For the 400 m³ fixture ε is
4 × 10⁻⁷ m³ **on the difference**, while R remains +0.0001374341 m³.
Keep the raw residual and the following physical checks visible.

### Numerical checks

Use a read-only offline calculation
on the captured operands. No additional level solve or Rust search
state is needed. Compare V and S at fixed h. Bound only arithmetic
rounding in their conversions, using outward rounding at each operation
in the actual precision, including casts, fused operations and reduction
order. Enclose alternative floating-point branches at a threshold.
Use the sum of both absolute conversion bounds as B in |V − S| ≤ B.

- For a flat cell include rounding of the analytic level construction
  (area times the level uncertainty) and the subtraction of bed from
  level, clipping and area product.
- For one cell with relief include the returned-volume and level
  formulas from the same solved wet fraction, then the independent
  piecewise depth write. Capture the scalar fraction where used.
- For multiple cells compare both implementations of mean depth at
  the returned level against a high-precision area sum, including
  glacier exclusions. Do not include root-finding tolerance in B.

Separately evaluate loss E(h) using the unscaled wet-area rates in
`_loss_by_node`, including shallow boost, sublimation and slice duration.
Report L − E(h) and V + E(h) + O − A. Below cap, Rust can absorb level
error into L even with zero integration residual. For a smooth interior
multi-cell solution with positive slope J = d(V + E)/dh and wet area U,
compare the absolute equation discrepancy to

    J × max(level_floor, _LEVEL_SOLVE_STORAGE_TOLERANCE × max(1 m³, V) / U)

plus the evaluated arithmetic bound. Use the native level floor of eight
binary64 epsilons times the largest of 1 m and absolute finite endpoint
levels. This is a diagnostic scale from the stopping test, not certified
head precision. At dry limits report unmet potential loss separately.
At cap check the actual surplus equation. Flag nonpositive slopes,
zero U, discontinuities and missing bounds for independent diagnosis.
Never broaden the opening-cap test by an inverse-solver tolerance.

A physical error or excess residual reproduced in the unmodified
control is a native defect. It prevents physical certification of that
case. A faithful observer can still pass P1-accounts. Changed state, missing
postings, hidden discrepancies and unexplained observer error fail P1-accounts.

### Posting time and release time

Record the outer call, slice bounds, pass order and boundary events.
Flushes add no elapsed time. A settled remainder spans its full
duration. A zero-duration bootstrap has no physical discharge.
`compute_hydrology` spreads settled inputs over the step. Neither
the posting time nor the total proves arrival or even the amount
available at a later outlet before the step ends. See the
[two-reach example](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md#when-averaging-creates-a-spill).

## Verification

### Runtime and storage

Use the [two-checkpoint timing sample](diagnosis.md#timing-sample).
With capture enabled include copying all trials, serialization and I/O.
Target ≤110% of control time at each checkpoint and duration.
Use measured overhead to update the worker-hour projection. Missing
this target alone does not fail parity. Use the median of the three paired
time ratios and report their range. Compare on the same machine with
identical settings. Require identical saves under the same codec,
metadata and cache policy. Check state after each step and reload.
In fixtures compare capture and control with the legacy trace on,
then again with it off.

Measure peak incremental RAM and scratch for both live capture and
each offline pass in the pilot. Target at most 128 MiB of additional
buffers and 2 GiB scratch per call per running process, including
keys, pending snapshots and indexes. Stream completed records. Process
one call at a time and retain compact results and representative inputs
by checksum. Budget retained disk separately before scaling up. If a
storage or memory limit fails, redesign and repeat the pilot. Never truncate a report
to meet a limit. Force memory, disk and I/O failures independently.

### Schedules and cohorts

Use a dedicated detached `origin/main` control. Pin the SHA and run
the original control and the wrapped build from identical starts.
Set `MANTLE_BLOOM_RIVER_ARM=off` and verify `river_substeps.ARM.mode`
is `off` so no later river march reroutes the captured water. Compare
the two live runs before scoring either offline replay. For probe parity use the same
trace setting in both arms to isolate readout overhead. Also compare
trace on and off for physical fields and random state. Strip only
documented diagnostic-only fields when comparing different trace modes.

Use seed 910211954 for the generated sample, one 10 kyr call
and one 100 kyr call from identical starts. Repeat the 100 kyr call
with the shipped 1,000-year lake setting. For this generated world
use terrain density 4, cratons first, synthetic relief,
glacier march and rift lines on, `contact_drag_multiplier=0.5` and Earth
parameters. For matched schedules override the shipped 1,000 yr lake
setting with 50 yr to isolate outer-step sensitivity. Pin `lake_step_years=50`, `lake_stop_mode="resolve"`,
`glacier_step_years=250`, `glacier_stop_mode="resolve"`,
`keep_land_off_poles=False`, `climate_density=4` and `ocean_nside=16`.
Record resolved settings after generation and load.

For the production comparison enable `slab_memory`, `slab_pull_enabled`,
`slab_couplings_enabled` and `slab_flow_enabled` with `slab_f_seed=0.20` and
`mantle_flow_multiplier=0`. Verify Stage 3 slabs initialized and the startup guard
passes. Report a missing driver as invalid.
Use `basin_fill=True`, `groundwater_share=0.6`, `lake_sediment_capture=True`
and both deposition multipliers at 1 except in named ablations. Measure the full
runoff seen by the breach screen before groundwater relocation separately from the
actual supply reaching lakes. Keep load-time settings on historical
saves. Freeze the manifest. Test the [startup pairs](diagnosis.md#startup-comparison)
separately. Publish the settings and posting discrepancies by call.
There is no validation cohort or physical coverage gate in Phase 1.

### Routing fixtures

Use two levels for the floor test. First run the breached pair at
zero floor depth and 10 m relief through the native lake and river
kernels in order. For the full `compute_hydrology` test use a padded
world with at least nine valid nodes. Match every array and the
forest to that size. Isolate padding as inert ocean away from the
active path. Supply the prescribed forest at `build_lake_hierarchy`,
the test targets at `_downhill_flow_target` and fixed rain runoff at
the dry source boundary before relocation. Keep `floor_drain_targets`,
both sweeps, lake solve and ledger assembly real. Disable groundwater,
melt and losses for this case. Set explicit opening river storage to
equilibrium. Check that capture records the actual injected target.

| Fixture | Required observation |
|---|---|
| Floor bypass | For 100 m³/yr at node 0 for one year through a parent outlet to ocean node 2 require 100 m³ exported once, unchanged stocks and zero lake supply or overflow. Suppress the source observation and fail. Repeat with loss, storage and an inaccessible rim. |
| Groundwater | With 100 m³ rain runoff, share 0.6 and no reach limit require 40 remaining and 60 emerging. Test land and ocean separately. Only the latter credits the ocean directly. Suppress the move and require failure. |
| Ice margin | Supply two ice sources and one off-ice source. Test land, sea and unreachable margin with known volumes. Remove one origin and fail even if the sum is preserved. |
| Reload adjustment | Start with zero persisted stock, positive cached discharge and no forcing. Show Qτ initialized and its subsequent release. Without the cache require zero initialization. With positive persisted stock verify no second initialization. |
| Later correction | Force land settlement subsequently booked to sea. Preserve both destinations in order. Reject an observer that shows only the ocean. |
| Wet snow | Cell A drains to B. With 1 m³ of frozen wet precipitation at A, no glacier handoff or transit loss, require one 1 m³ input at B, the snow argument at A, both keys, an explicit location discrepancy and no second supply. |
| Two sources at one outlet | A newly drained lake releases 11 m³ of opening water while 7 m³ of runoff bypasses its floor. Keep both debit accounts, including when the lake exports directly at sea. Count 18 m³ once at the final destination. Suppress either posting and fail. |

### Lake fixtures

| Fixture | Required observation |
|---|---|
| Merge permutation | Two 1 m² flat siblings at depths 1 and 0 m, saddle at 1 m, parent rim at 100 m, 10 m³ into the first, no losses. Swap IDs. Preserve gross postings of 19 versus 28 m³. Require identical 5.5 m³ closing stocks each, no export and no certified reversal. Mark inseparable amounts unresolved in both orders. |
| Rounding | Add 400 m³ to a dry 4 × 10⁹ m² flat cell at 1,000 m with rim 1,001 m. Reproduce about 399.9998625659 m³ and +0.0001374341 m³ native residual with no transfer. Detect a deliberately omitted posting independently. |
| Lifetime and phase | Merge, split and re-merge in one slice. Require two distinct activations of the parent. Change post-solve snow and cap handoff without changing the observed solve balance. |
| Throughflow and cascade | Zero-storage floor drain with a downhill target passes supply once. A separate rim → tier-capped body → ocean fixture retains rim origin on both hops and marks the second as cap disposal. |
| Opening excess | Displace 6 m³ into a full lake at opening, then add 4 m³ steadily with no loss. Record 10 m³ exported, no certified steady rate. Repeat just below, at and above capacity outside rounding uncertainty. |
| Concurrent posts | Same full body and outlet export 3,600 and 7,200 m³ in two passes over one hour from proven steady supplies. Require two postings and 10,800 m³ total. Publish no active rate. |
| Capped sibling pair at 1 and 4 slices | Extend `test_capped_pair_delivers_its_surplus_once_to_the_parent_outlet_owner` with a distinct parent rim. Each handoff exports once at that rim to node 4, totaling 10¹⁵ m³. No hydraulic child → 4 edge. Check sibling transfers separately. |
| Merged sender | Repeat with body 5 over cells 2 and 3 at −200 m above a −300 m saddle. Permute children. Require the same pooled sender, unknown leaf, parent outlet and volume even if the legacy representative changes. |
| Hold escalation | Keep `test_capped_pair_surplus_returns_to_the_flush_when_the_capped_body_splits` for escalation. Require the below-saddle parent to stay inactive and zero broken-cycle releases. |
| Broken hold | Seed a 7 m³ `_CycleSurplus` on an active merged sender. Replace it by its children with a surviving receiver and room to spare. Call `_release_broken_cycles` and the next flush. Require exactly one release, one 7 m³ deferred receipt, no internal increment and no second release. Suppressing the observation must fail. |
| River clock | Drain 1,000 m³ of prior stock with τ = 1 yr into a full lossless lake for 100 yr. Compare genuinely steady 10 m³/yr. Both post about 500 m³ per 50 yr slice. Preserve posting times. Do not infer physical arrival times downstream. |
| Relief and evaporation | Test a partly wet one-cell quadratic and two unequal cells with evaporation, including an uncapped root and an early-converged level below the rim. Check both signed terms and the independently evaluated loss. Require finite arithmetic bounds and no false full-slice classification. Perturb loss alone to verify detection. |
| Buffer limits | Force memory exhaustion, scratch exhaustion and I/O failure separately. Require explicit invalidation, no partial report and identical simulation state. |
| Glacier displacement | Move 6 m³ from cell 0 via 1 to lake cell 2 at opening. Require one reclassification, no crossing and zero internal or external posting. Repeat after a rejected trial. |
| Exceptional exports | Force a sub-floor amount, a capped cycle break, a valid closed-root sink and an invalid final index. Check mechanism, disposition, no physical crossing and indexed versus total volume separately. |
| Empty forest and ordinary orphans | Mix land and ocean origins. Check depth × area per origin, ocean subset, absent crossing, zero years, empty arrays and a second reconciliation. |
| Changing physical outlet | Prescribe two directed pairs in sequence. Recover both selected owners and interfaces even when closing arrays show only the last. |
| Clock and retries | For 3,600 m³ posted in a 1 h slice of a 24 h call preserve both intervals, without inferring the time of arrival. Repeat with a second pass and a settled remainder. Discard rejected trials. |

### Implementation map

Use `backend/app/hydroclimate/` and tests under `backend/unit_tests/`.

| Work | Existing code to observe | Tests under `backend/unit_tests/` |
|---|---|---|
| Relocations | `groundwater_emergence`, `relocate_groundwater`, `meltwater_m3_per_yr` and `_route_glacier_water_to_margin` | `test_groundwater.py`, `test_hydrology_world.py` |
| Phase 1 lake observations | `hydroclimate/lakes.py` in `solve_lakes_prognostic`, `_receive_displaced_opening_water`, `_export_orphaned_storage`, `_empty_lake_solve_result`, `_settle_prognostic_slice`, `_advance_prognostic_body`, `_release_broken_cycles`, `_deliver_surplus_to_owner`, `_reroute_final_surplus`, `_export_final_surplus` and `_export_at_node`. In replay derive local `observer_node_ids` from the captured gather order and snapshot the accepted lake result before the phase rewrite. | `test_lakes.py`, `test_hydrology_world.py` |
| Phase 1 river observations | `floor_drain_targets`, `_route_external_water_sources`, both `route_river_reservoirs` sweeps in `compute_hydrology` and both sides of `_deliver_unowned_river_overflow_to_ocean`. Capture after the correction too. | `test_hydrology_routing.py`, `test_hydrology_world.py` |
