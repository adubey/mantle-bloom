# RFC 0024 — Phase 1 reporting specification

This is the implementation contract for the [current decision](../0024-edge-river-channels.md).
Read [capture and replay](#capture-and-replay) first. Then check
[physical access](#access-to-the-outlet), [accounting](#reconciling-the-lake-log)
and [time bounds](#posting-time-and-release-time). The [implementation map](#implementation-map) lists code and tests.
The [fixtures](#routing-fixtures)
and [paired runs](#schedules-and-cohorts) test different failure modes.

An **outer call** advances the world once. The lake solver divides that
time into **slices**. It may visit a body several times in one slice.
These **passes** take no extra time. A **reach** is the river segment
that can store water between two nodes. **Settlement** is the point
where routed water leaves the river for a lake, a land sink or the sea.

## Reporting contract

A **posting** is a debit or credit in the native accounts. A **crossing**
is water that passed a verified outlet. The same water can appear in
several postings. Keep an ordered log of the postings and a separate
summary of the crossings. Use the [destination rules](diagnosis.md#destination-coverage)
to connect the two.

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
   Use before/after deltas for observed amounts. Use independent
   capacity, release and loss calculations to [freeze the amounts due](diagnosis.md#count-each-handoff-once).
   Include zero-posting intervals. Use sparse changes and running sums.
   This harness reads native state directly. It cannot use the reporting
   callbacks, their IDs, their event list or their inferred routes.
2. **Report.** Replay with the posting observations below, then join
   its results to the frozen reference by stable cell keys, activation
   and interval. Compare every identified transfer and residual.
   Deliberately suppress a posting and alter an owner in separate tests.
   Both mutations must fail with the reference unchanged.

Pin the source revision, compiled extensions and boundary signatures.
This plan assumes the Python body advances on the proposal revision.
If [#1422](https://github.com/adubey/mantle-bloom/issues/1422) batches
them in Rust first, require equivalent per-body pre/post state from
a replay-only adapter. Verify it against the shipped kernel on the
same snapshots. A missing boundary blocks the affected comparison.
When the kernel changes, repeat parity and any affected measurements
on a fresh matched baseline. No change to optimization is required.

Both passes use the existing solver. Agreement checks fidelity and
cannot rule out a shared physics error. Independently implement the
route and path tests below, and use small hand-computable fixtures
and a test-only Python oracle for hierarchy, catchments and volume
integration. Where a change inside one native call remains inseparable,
bound it or mark it unknown. Never use the report to fill a reference gap.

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
  enters coverage once at that hop. Never hide an unmapped origin.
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

### Access to the outlet

Check three things separately. Was enough liquid mobile? Could it
reach and cross this rim? Could the credited recipient receive it?
Keep the native entries even when a check fails.

#### How much could flow?

Capture opening liquid and remaining lake ice separately in metres
of water equivalent after the first glacier handoff. Use the liquid
argument to `_lake_cap_handoff_mask` and the cap after
`_transfer_lake_cap`. Check their sum against `lake_opening_column`.
Record wet precipitation and the frozen share passed to
`advance_lake_ice`. Keep snow already handed to the ice march out of
both. Route frozen and liquid shares to their actual recipients.

The native balance uses the combined column. For the physical check
use a **separate liquid budget** at each transfer. Start with mobile
liquid and add liquid receipts and independently dated thaw only up
to that event. Deduct evaporation, freezing and prior liquid outflows.
Sublimation consumes ice. Never infer thaw from clipping the closing
cap to the remaining column. Glacier coverage alone cannot establish
the state of lake ice.

Bound each share over allocations consistent with those stocks,
losses and times. For a posted volume V with liquid available to this transfer in
[L, U], at most min(V, U) can flow. The excess is proven blocked.
Only min(V, L) can qualify for verification if both path checks pass.
If the path is clear, keep the remainder unresolved. A proven
barrier blocks only the volume it can stop even after accounting for
[water that backs up](#where-does-the-blocked-water-go). Where phase or timing is unknown,
widen the bounds. Carry debits through mergers and splits. Competing
outlets must share the same stock. Only certify amounts supported
simultaneously, never the sum of competing maxima. Reject impossible
bounds for diagnosis. The later phase rewrite cannot repair the proof.

#### Where does the blocked water go?

A failed crossing changes **both** sides. Keep a separate physical
balance from the opening state through the accepted lake trial and both
river sweeps. Carry it across slices and passes. Keep the
native accounts unchanged.

For each feasible allocation follow the available supply as far as
it can travel. If 10 m³ reaches a ridge and only q m³ crosses, credit
q downstream and retain 10 − q at the last reachable location, before
further losses. If the ridge lies beyond the rim, that location may
be a hollow between lakes. Never put the same water on both sides.
An unsupported debit creates no water to retain. Ice stays ice unless
there is evidence of thaw.

Recompute head, storage, competing exits and connectivity as water
accumulates, including during the transfer being tested. A blockage
must hold over the full range of attainable levels for the portion
counted as blocked. Carry the resulting bounds forward. If backwater
could change a route or level and the effect cannot be bounded,
mark every dependent amount unresolved until independent evidence
restores a bound. Never reset to the native capped level mid-step.
See the [two-slice test](#ridges-on-either-side-of-a-transfer).

**Stop at the world-step boundary.** Start the next check from its
native opening state. For example, let an empty lake of capacity
10 m³ receive a blocked credit of 10 m³ and close full on paper.
Next step it gets 10 m³ of genuine inflow and exports 10 m³ through
a clear outlet. Require a blocked first receipt and a second export
verified **only given the recorded full opening**. Starting physically
empty would instead give zero spill across the two steps. Test that
the report makes no claim of verified delivery across those steps.

#### Can a blocked credit cause a second spill?

Keep the native accounts intact. In a separate physical calculation
carry admissible receipt bounds into **both storage and head** before
assessing the next exit. A blocked input contributes zero, a verified
one its proven amount and an unresolved one its feasible range.
Carry the same constraints through storage changes, splits and merges.
Recompute reachable level, available liquid and surplus from these
bounds, including losses and competing withdrawals. Reserve the
recorded closing stock before certifying any surplus. If the available
supply cannot cover that stock, record the shortfall and allow no
surplus for that allocation. Never let a native
credit alone raise the physical level to the sill. For unresolved
cycles or topology changes without safe bounds withhold verification.

Let B start with 100 m³ of liquid, 104 m³ capacity and no local supply
or loss. A posts 10 m³ to B over a barrier above every attainable
level, even if A retains all 10 m³. Preserve the 10 m³
credit and B's 6 m³ export. In the physical calculation B stays below
the sill. Both transfers are blocked. If A's contribution is instead
0–10 m³, B's possible overflow is 0–6 m³. Verify none of it. With
the full 10 m³ verified and a clear exit, verify all 6 m³.

Repeat with B opening and closing full and A posting 6 m³. A clear
exit and a lake full of liquid still prove no delivery if the receipt
is blocked or uncertain. Lower the ridge and verify all 6 m³.

#### Can water reach the selected rim?

Replay native routing on its original **directed** neighbor lists.
For physical access use the **undirected union** as in `lake_components`.
Include an edge if either endpoint lists the other. Compute each
passage from its original neighbors before taking the union. Use the
higher passage at the interface, raised to either glacier surface
where applicable. If the native interface array is absent use the
higher endpoint elevation. Report the volume using one-way entries separately.

Check lake ice on **every** transit cell on both sides, even a cell
that contributes no water. A glacier mask alone cannot rule out a
bed-frozen seal. Require evidence of a liquid path beneath or around
the ice, prior thaw or enough head to overtop it. With an intact
full-width seal across the only path, no thaw and no liquid underneath,
test a flat 1 m² transit cell at 0 m. At the native density ratio,
0.917 m³ water equivalent gives 1 m of ice. A head of 0.8 m cannot
pass. Repeat without ice and require access. On partial or uncertain
footprints mark access unresolved unless the path can be established
independently. Never infer seal geometry from a mean depth alone.

Start at the contributing wet cells and use the supported water
level. Flood only within the connected sending pool and independently
established transit cells. Test each interior pass at or below that
level. Remove the nominated exit from this search and test it last.
An ocean cell, entry to another receiving account or any earlier exit
ends the path. Never leave and re-enter the sender through such a
terminal. Catchment membership alone cannot supply a wet connection.

For a dry bypass use the local source surface, actual path, post-loss
flow and intervening storage. Require downhill or level access to the
near node and positive drop across the exit. Account for unfilled
depressions on the way. A zero-storage flag cannot establish that
a partly wet cell has no room below the sill. Without evidence of
a through path leave that share unresolved.

#### Can the water reach the credited pool?

From the far cell follow a connected route to the **actual receiving
water**, including every pass inside the receiving catchment. Start
with the available head at the crossing. Never regain lost head on
the way down. Require a lower receiving head, sufficient water to
fill intermediate storage, and no earlier settlement. A direct ocean
entry ends at that cell. A reach receipt proves entry to the river
only. Keep water still in transit distinct from final delivery.

For an ocean recipient compare the available exit head with the
**sea surface at routing time**, in the same datum. A deep seabed
cannot supply the drop. Keep the subsequent sea-level update separate.
If the surface is unknown, withhold verification. Test an isolated
outlet with water at 110 m and a submerged bed at 80 m. Hold the
path and mask fixed. With no earlier barrier, loss or alternative
exit, require positive drop at sea level 109 m. At 110 and 111 m
require no gravity-driven crossing while the source head stays fixed.

For an internal credit, `leaf_of_node[target]` identifies the recipient
the solver chose. It cannot prove that pool was reachable. Record
evidence for the rim and for receipt separately. Count only the whole
handoff in the [coverage score](diagnosis.md#count-each-handoff-once).
If every admissible path is blocked, classify the amount as blocked.
If evidence is incomplete, leave it unresolved. Split at a change of
head, ownership or connectivity. Never choose a substitute outlet to
make the test pass.

### Posting fields

| Field | Rule |
|---|---|
| Key | Outer call, accepted solve, slice, pass, sequence. Give boundary actions their own phase. Link holds and resolutions by ID. |
| Debit | Actual sending body at the handoff or original storage cell. A contributing leaf is optional. |
| Route | Selected outlet owner, near node and target from the same lookup, including any escalation. Record the actual receiving leaf, reach input, ocean cell or unresolved sink separately. |
| Crossing | Directed cell pair only for a verified hydraulic interface. Distinguish no crossing from an unresolved path. |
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

For startup also wrap the world step and its call to
`update_sea_level`. Record liquid inventories and masks by surface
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

### When a posting proves a crossing

Classify each hop after the slice settles.
A spill into a tier-capped receiver followed by export has two mechanisms,
even when the solver passes the same volume straight through. A valid
index or `is_spilling` alone proves neither flow direction nor volume.

- Require [access from the source](#access-to-the-outlet), a
  connected near/far pair at the selected owner's rim, head
  above the receiver, and an independent volume balance from opening
  and closing storage, capacity, sources, withdrawals and accepted inputs.
  Verify the head ordering over the claimed transfer. If the solver
  lacks this evidence report an unresolved direction or amount. Separate
  throughflow from net release of opening stock.
- A verified floor drain carrying current supply at zero storage is
  throughflow, with no storage release. A floor flag alone proves no
  edge. Bookkeeping, artificial cap disposal, round-off at or below
  `_SPILL_FLOOR_M3`, invalid targets and cycle breaks earn no crossing.
- For bodies that merge in the slice group opposing, deferred and
  reissued postings by their pooled component. Keep every posting.
  Classify returns as merge settlement unless independent levels and
  storage establish actual reversal. Where the directed volume cannot
  be separated, report it as unresolved, even if both targets are real
  neighboring rims. Never infer a transfer from the order of visits.

Report unresolved groups, posted gross volume and independently known
physical volume separately. Exclude unverified amounts from arrival
cohorts, synthetic surge and cutting power. Keep their uncertainty in
coverage. The physical summary must be invariant to traversal order
when the physical inputs and outcome are unchanged.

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

Preserve slice bounds, pass order and explicit boundary events in the
native log. Flushes add no time. A settled remainder spans its full
duration. The physical report gives the **outer call interval** for
a verified transfer, in seconds, with onset unknown. For blocked or
unresolved amounts report no physical time. A zero-duration bootstrap
has no physical discharge.

`compute_hydrology` spreads settled inputs over the outer duration.
Equal postings in successive slices therefore cannot establish steady
flow. Phase 1 makes no claim about a peak, active rate or finer arrival
time. The [later timing study](diagnosis.md#reach-timing-evidence)
asks what additional evidence would support such a claim.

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
the two live runs before scoring either offline replay.

Unless specified otherwise, every stepped comparison below covers
1 Myr in 100 × 10 kyr and 10 × 100 kyr steps. Compare at common ages from 100 kyr onward.
Also report step one, the mean at 260–300 kyr on the fine schedule and the 300 kyr endpoint on
both. Start with seeds 910211954, 447276134, 997271774 and 649658380 from [#1279](https://github.com/adubey/mantle-bloom/issues/1279), plus 24001,
24002 and 24003. Use terrain density 4, cratons first, synthetic relief,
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
saves. Freeze the manifest. Reserve 24101–24107, 24141–24147 and
24151–24157 exclusively for successive reporting attempts. Use the
next untouched block if any reserved result informed a revision.
Retire exposed cases even after an interrupted run.
Use the same scorer on both schedules. Add seven parity calls at
the shipped 1,000 yr slice setting, one 100 kyr call on each
development seed. Run the [startup pairs](diagnosis.md#startup-comparison)
separately with the settings resolved at load time.
Report these extra comparisons separately from matched coverage.

By world, mechanism and schedule show posted, verified, blocked and
unresolved volumes, unknown owners and recipients, one-way links and
call durations. Give paired maps for changed destinations. Report
median, p10–p90 and pass fraction across worlds in the
[scorecard format](../../.agents/skills/replay-ab/SKILL.md#scorecard-table).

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
equilibrium. Verify access independently of the injected target.

| Fixture | Required observation |
|---|---|
| Floor bypass | For 100 m³/yr at node 0 for one year through a parent outlet to ocean node 2 require 100 m³ exported once, unchanged stocks and zero lake supply or overflow. Suppress the source observation and fail. Repeat with loss, storage and an inaccessible rim. |
| Groundwater | With 100 m³ rain runoff, share 0.6 and no reach limit require 40 remaining and 60 emerging. Test land and ocean separately. Only the latter credits the ocean directly. Suppress the move and require failure. |
| Ice margin | Supply two ice sources and one off-ice source. Test land, sea and unreachable margin with known volumes. Remove one origin and fail even if the sum is preserved. |
| Balanced but missing release | Give a storing floor reach 100 m³ opening stock, no inflow or loss and duration τ. Expect 36.788 m³ left and 63.212 m³ released. Inject a native result that holds all 100 and routes zero. A faithful report passes accounts, flags the defect and includes this sender. With 90 m³ verified elsewhere require 90/153.212 ≈ 58.74% coverage. |
| Wrong recipient | A owes B 10 m³ but sends that debit to C over a verified path. Require a single 10 m³ candidate, all verified for physical access to C, and one routing defect. Alter the report alone to name B and fail accounts. |
| Hidden ridge | Preserve the posting in the example below. Count it as blocked, with zero verified volume. Lower the interior pass and repeat. |
| One-way rim | Let only the near node list the far node. Verify the downhill transfer over a clear pass and report it in the one-way subtotal. Repeat with a one-way interior link, then remove both directions and fail access. |
| Reload adjustment | Start with zero persisted stock, positive cached discharge and no forcing. Show Qτ initialized and its subsequent release. Without the cache require zero initialization. With positive persisted stock verify no second initialization. |
| Frozen lake | On 1 m² with a newly lowered 1 m³ capacity, open with 1.8 m³ liquid or 1.8 m³ water equivalent frozen to bed. Use a clear outlet, lower receiver and no glacier handoff, inflow, loss or thaw. Require the same 0.8 m³ native export in both runs. Verify only the liquid one. Count the frozen one as blocked. |
| Partial phase evidence | Against 10 m³ posted on an open path, bound mobile water at 4–7 m³. Require 4 verified, 3 blocked and 3 unresolved. Repeat with frozen wet precipitation and competing exits. |
| Classification | From 75 m³ verified, 20 blocked and 5 unresolved require 95% coverage, 75% verified and a high blocked share. Delete evidence for the barrier and require 75% coverage. |
| Dry fork | From 100 m choose between bare 90 m at 50 km and 95 m at 60 km with a 6 m channel. Native takes the second, grade the first. Require native fidelity to fail on a swapped report. Repeat at exactly 5 m channel depth and with equal elevations. |
| Later correction | Force land settlement subsequently booked to sea. Preserve both destinations in order. Reject an observer that shows only the ocean. |
| Missing spill | With 90 m³ certified and a separate 11 m³ due but absent, require 90/101 ≈ 89.1% coverage. If losses consume all 11 before spill, require 90/90. |
| Blocked spill | Post the same 11 m³ across a proven ridge. Require native E = O = 11, 100% reporting coverage and only 90/101 verified delivery. |
| Two hops | With 90 m³ known and 6 m³ unresolved at each of A → B and B → C, require 90/102 ≈ 88.24%. One hold and reissue instead gives 90/96 = 93.75%. |
| Artificial disposal | For 90 m³ hydraulic and 10 separate m³ disposed, require 100% hydraulic coverage and 10% affected. With 11 disposed flag high disposal. If 10 came from the 90, use 10/90. Retain known results. |

#### Ridges on either side of a transfer

**Sending side.** Use a line with elevations [100, 140, 180, 105, 0] m,
last cell ocean, channel depths [0, 6, 70, 0, 0] m and no ice.
Passages are [100, 134, 110, 105, 0] m. Native channel preference
routes 2 → 1 → 0. Supply only cell 0 at 110 m head. The chosen
2 → 3 rim at 110 m is inaccessible across 134 m. In the paired case
lower the interior passage to 110 m, holding the tested rim and path
fixed. Require access at equality with positive downstream drop.

**Two slices.** Keep the 134 m barrier. Give the sending pool
1 m² of flat storage, starting at 110 m, no other exit, no losses
and negligible transit storage. Add 20 m³ per slice. Keep both
native postings of 20 m³ at the 110 m rim. The first cannot cross.
Retaining it raises the pool to 130 m. Of the next 20 m³, 4 m³
fills the remaining space to the barrier. At most 16 m³ can pass.
With no evidence of how much of that remainder passed, require
24 m³ blocked and 16 m³ unresolved across the two postings. Verify
none. Reporting coverage for those postings is 60%.

**False shortcut.** Call the same cells S–I–N–R–O. Add S–X–O–Y–N
with X at 110 m and Y at 95 m, both unnotched. Use a stable order
with N first and R before Y in N's neighbors to test the same N → R
edge. Although the added path clears 110 m, the ocean O is terminal.
The water cannot re-enter N through Y. Keep the posting blocked until
the interior barrier I falls to 110 m.

**Receiving side.** Mirror the ridge. Use elevations
[90, 140, 180, 105, 80, 200, 0] m and channel depths
[0, 6, 70, 0, 0, 0, 0] m, last cell ocean. Cell 4 at 110 m
can supply 3 → 2. The solver credits the lake at 0, whose level
is 100 m. But 2 → 1 requires 134 m. Record accessible rim, blocked
receipt and zero verified delivery. Lower that pass to 110 m and
require delivery given sufficient supply, no losses and no earlier
settlement.

#### Floor storage

In the breached pair with ±10 m relief, a sill at the center elevation
leaves 2.5 m mean depth below it under the native relief curve. This
explains why an empty floor flag alone is insufficient. Keep the
100 m³ native bypass in the log. With no proof of a through channel
and unknown below-sill occupancy, leave its physical status unresolved.
In a separate flat, empty, zero-capacity case with a connected downhill
path and sufficient liquid, verify all 100 m³. Change no solver rule.

### Lake fixtures

| Fixture | Required observation |
|---|---|
| Merge permutation | Two 1 m² flat siblings at depths 1 and 0 m, saddle at 1 m, parent rim at 100 m, 10 m³ into the first, no losses. Swap IDs. Preserve gross postings of 19 versus 28 m³. Require identical 5.5 m³ closing stocks each, no export and no certified reversal. Mark inseparable amounts unresolved in both orders. |
| Rounding | Add 400 m³ to a dry 4 × 10⁹ m² flat cell at 1,000 m with rim 1,001 m. Reproduce about 399.9998625659 m³ and +0.0001374341 m³ native residual with no transfer. Detect a deliberately omitted posting independently. |
| Lifetime and phase | Merge, split and re-merge in one slice. Require two distinct activations of the parent. Change post-solve snow and cap handoff without changing the observed solve balance. |
| Throughflow and cascade | Zero-storage floor drain with verified gradient passes supply once. A separate rim → tier-capped body → ocean fixture retains rim origin on both hops and marks the second as cap disposal. |
| Opening excess | Displace 6 m³ into a full lake at opening, then add 4 m³ steadily with no loss. Record 10 m³ exported, no certified steady rate. Repeat just below, at and above capacity outside rounding uncertainty. |
| Concurrent posts | Same full body and outlet export 3,600 and 7,200 m³ in two passes over one hour from proven steady supplies. Require two postings and 10,800 m³ total. Publish no active rate. |
| Capped sibling pair at 1 and 4 slices | Extend `test_capped_pair_delivers_its_surplus_once_to_the_parent_outlet_owner` with a distinct parent rim. Each handoff exports once at that rim to node 4, totaling 10¹⁵ m³. No hydraulic child → 4 edge. Check sibling transfers separately. |
| Merged sender | Repeat with body 5 over cells 2 and 3 at −200 m above a −300 m saddle. Permute children. Require the same pooled sender, unknown leaf, parent outlet and volume even if the legacy representative changes. |
| Hold escalation | Keep `test_capped_pair_surplus_returns_to_the_flush_when_the_capped_body_splits` for escalation. Require the below-saddle parent to stay inactive and zero broken-cycle releases. |
| Broken hold | Seed a 7 m³ `_CycleSurplus` on an active merged sender. Replace it by its children with a surviving receiver and room to spare. Call `_release_broken_cycles` and the next flush. Require exactly one release, one 7 m³ deferred receipt, no internal increment and no second release. Suppressing the observation must fail. |
| River clock | Drain 1,000 m³ of prior stock with τ = 1 yr into a full lossless lake for 100 yr. Compare genuinely steady 10 m³/yr. Both post about 500 m³ per 50 yr slice. Preserve posting times. Use the full call for both physical bounds, including downstream. |
| Relief and evaporation | Test a partly wet one-cell quadratic and two unequal cells with evaporation, including an uncapped root and an early-converged level below the rim. Check both signed terms and the independently evaluated loss. Require finite arithmetic bounds and no false full-slice classification. Perturb loss alone to verify detection. |
| Buffer limits | Force memory exhaustion, scratch exhaustion and I/O failure separately. Require explicit invalidation, no partial report and identical simulation state. |
| Glacier displacement | Move 6 m³ from cell 0 via 1 to lake cell 2 at opening. Require one reclassification, no crossing and zero internal or external posting. Repeat after a rejected trial. |
| Exceptional exports | Force a sub-floor amount, a capped cycle break, a valid closed-root sink and an invalid final index. Check mechanism, disposition, no physical crossing and indexed versus total volume separately. |
| Empty forest and ordinary orphans | Mix land and ocean origins. Check depth × area per origin, ocean subset, absent crossing, zero years, empty arrays and a second reconciliation. |
| Changing physical outlet | Prescribe two directed pairs in sequence. Recover both owners and crossings even when closing arrays show only the last. |
| Clock and retries | For 3,600 m³ posted in a 1 h slice of a 24 h call preserve both intervals, labeling only the call as the physical bound. Repeat with a second pass and a settled remainder. Discard rejected trials. |

### Implementation map

Use `backend/app/hydroclimate/` and tests under `backend/unit_tests/`.

| Work | Existing code to exercise or change | Tests under `backend/unit_tests/` |
|---|---|---|
| Relocations | `groundwater_emergence`, `relocate_groundwater`, `meltwater_m3_per_yr` and `_route_glacier_water_to_margin` | `test_groundwater.py`, `test_hydrology_world.py` |
| Phase 1 lake observations | `hydroclimate/lakes.py` in `solve_lakes_prognostic`, `_receive_displaced_opening_water`, `_export_orphaned_storage`, `_empty_lake_solve_result`, `_settle_prognostic_slice`, `_advance_prognostic_body`, `_release_broken_cycles`, `_deliver_surplus_to_owner`, `_reroute_final_surplus`, `_export_final_surplus` and `_export_at_node`. In replay derive local `observer_node_ids` from the captured gather order and snapshot the accepted lake result before the phase rewrite. | `test_lakes.py`, `test_hydrology_world.py` |
| Phase 1 river observations | `floor_drain_targets`, `_route_external_water_sources`, both `route_river_reservoirs` sweeps in `compute_hydrology` and both sides of `_deliver_unowned_river_overflow_to_ocean`. Capture after the correction too. | `test_hydrology_routing.py`, `test_hydrology_world.py` |
