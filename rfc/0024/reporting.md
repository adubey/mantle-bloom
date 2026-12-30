# RFC 0024 — Phase 1 reporting specification

This is the implementation contract for the [current decision](../0024-edge-river-channels.md).
Read [capture and replay](#capture-and-replay) first. Then check
[physical access](#access-to-the-outlet), [accounting](#reconciling-the-lake-log)
and [time bounds](#posting-time-and-release-time). The [fixtures](#routing-fixtures)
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
by the wrapper, before phase rewrite. Capture the forest afresh for
each attempt. Never reconstruct its input from the final forest.
Rejected trials contribute only a count and capture cost.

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
   Use before/after deltas and independently calculated capacity and
   loss to [freeze the amounts due](diagnosis.md#count-each-handoff-once).
   Include zero-posting intervals. Use sparse changes and running sums.
   This harness reads native state directly. It cannot use the reporting
   callbacks, their IDs, their event list or their inferred routes.
2. **Report.** Replay with the posting observations below, then join
   its results to the frozen reference by stable cell keys, activation
   and interval. Compare every identified transfer and residual.
   Deliberately suppress a posting and alter an owner in separate tests.
   Both mutations must fail with the reference unchanged.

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
  [startup audit](diagnosis.md#startup-and-reversals) even below one year.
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

For both calls to `route_river_reservoirs` record the input graph and
effective targets after cycle handling, storage mask, order, τ in seconds,
forcing by class, losses, initialized opening stock and interval. Capture
inflow, gross outflow, evaporation, `routed_m3`, closing stock and
settlement. Reconcile each reach independently. Track the first
recipient before any correction. Keep river balances separate from the
lake account. Replay offline, with no additional solve in the simulation.

### Access to the outlet

A balanced debit at a real boundary proves neither access nor flow.
For **each proposed direction**, start from the contributing wet cells
at their supported head, not every cell assigned to the catchment.
Using the frozen native terrain, notches and ice, flood only across
mutual neighbors whose interface pass is at or below that head.
Include every interior barrier up to the selected near node and the
chosen near-to-far interface. Require access, positive drop to the
receiving head and the independent balance below. Split on changes
of head, connection or owner. If only some sources can reach the rim,
certify only their separable share. Keep blocked or unproved amounts
uncovered and preserve the native posting. This check never substitutes
another receiver.

For a dry bypass use the local source surface and actual routed path
instead of inventing a lake level. Require continuous downhill or level
access to the near node, no intervening pass above the available local
surface at each step, a positive drop across the exit, a verified
receiver and measured post-loss flow. For a jump to an ancestor's
rim require an explicit connecting path. Without that evidence report
the routed amount but leave the physical crossing unresolved.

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

In `hydrology.compute_hydrology` build a separate local read-only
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

Keep every pass index and actual parent slice interval.
Flushes add no elapsed time. A settled remainder spans its whole duration.
Only explicit boundary actions outside the slice have timestamps alone.

**Input timing limits the physical summary.** Before the lake solve,
`compute_hydrology` divides settled runoff, melt and prior river water
by the outer duration. Record that averaging boundary with each input.
A uniform rate in the resulting array proves no within-call uniformity.
Track the interval supported by the original supply or by the [reach calculation](diagnosis.md#reach-timing-evidence).
Report the fraction it resolves before testing any timing change. A truly constant supply requires proof of steady input,
equilibrium opening stock, invariant routing and losses along the path.

Propagate timing uncertainty through mixing, storage, holds and downstream
credits. Without independently separable shares use the enclosing interval
of all possible contributing inputs and releases, bounded below by known
causal constraints. When only a call total is supported, aggregate once
over the call. Withhold narrower physical bounds and active rates even
if every native slice has equal postings. For previously stored water
distinguish unknown age from the time of its present release. Publish
posting bounds and physical bounds separately. Carry the latter through
arrival, work and coverage tests. Never feed an inferred hydrograph back
into the simulation.

Wait for settlement before publishing any rates. Group by accepted call,
slice, sending body lifetime, outlet and recipient. Use one aggregate
of independently verified, nonduplicated physical volume. Never emit
rates per posting. Require all of the following for a full-slice rate.

1. Compare opening storage **before the first pass**, after any opening
   displacement, to capacity at that same cap. Require absolute difference
   no larger than a fresh arithmetic bound on opening storage and cap
   capacity evaluated at the known cap level. Uncertain head or capacity
   cannot establish a full opening. Exclude
   any identifiable opening excess. Withhold the rate for mixed opening
   dumps and ongoing supply. Do not manufacture a split from their sum.
2. Require stable membership, cap, recipient and outlet and positive
   continuous net supply throughout. Require uniform full-slice sources
   or upstream aggregates with the same proof. Resolve dependencies in
   acyclic order. Any unresolved pending amount, cyclic dependency,
   change of owner or unknown loss history prevents certification.
3. Sum simultaneous proven contributions before dividing once by elapsed
   seconds. Where only a physical total is known, label the result
   **slice mean, onset unknown**. If even that total is ambiguous, give
   bounds and posting volumes only. Infer no peak or arrival time.

## Verification

### Runtime and storage

Use the [two-checkpoint timing sample](diagnosis.md#timing-sample).
With capture enabled include copying all trials, serialization and I/O.
Require median elapsed time per call ≤110% of matched control at
each checkpoint and duration. With capture disabled require zero
snapshot allocation and median overhead no larger than the largest
absolute paired control-repeat difference. Compare the same build,
machine and settings. Require identical saves under the same codec,
metadata and cache policy. Check state after each step and reload.
Cross the legacy trace switch with capture on and off in fixtures.

Measure peak incremental RAM and scratch for both live capture and
each offline pass in the pilot. Target at most 128 MiB of additional
buffers and 2 GiB scratch per call per running process, including
keys, pending snapshots and indexes. Stream completed records. Process
one call at a time and retain compact results and representative inputs
by checksum. Budget retained disk separately before scaling up. If a
limit fails, redesign and repeat the pilot. Never truncate a report
to meet a limit. Force memory, disk and I/O failures independently.

### Schedules and cohorts

Use a dedicated detached `origin/main` control. Pin the SHA and run
matched control, capture disabled and capture enabled from identical
starts. Compare the control and disabled runs to the enabled run
before either offline replay.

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
saves. Freeze the manifest. Reserve 24101–24107 for reporting alone.
Use the same scorer on both schedules. Include the first 100 kyr at
the shipped 1,000 yr slice setting on all seven development seeds and
the [startup subset](diagnosis.md#startup-and-reversals) for parity.
Report these extra comparisons separately from matched coverage.

By world, mechanism and schedule report posted, certified and unresolved
volumes, unknown owners and recipients, and the share with resolved
duration. Give volume-weighted p50, p95 and maximum time uncertainty
in seconds and as a fraction of the call. Exclude boundary actions from
duration statistics and label empty groups. Give paired maps for
changed destinations and median, p10–p90 and pass fraction across
worlds in the [scorecard format](../../.agents/skills/replay-ab/SKILL.md#scorecard-table).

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
| Hidden ridge | Use the five cells below. Require a native posting, no certified crossing and the entire amount uncovered. Lower the barrier and retest. |
| Dry fork | From 100 m choose between bare 90 m at 50 km and 95 m at 60 km with a 6 m channel. Native takes the second, grade the first. Require native fidelity to fail on a swapped report. Repeat at exactly 5 m channel depth and with equal elevations. |
| Later correction | Force land settlement subsequently booked to sea. Preserve both destinations in order. Reject an observer that shows only the ocean. |
| Missing spill | With 90 m³ certified and a separate 11 m³ due but absent, require 90/101 ≈ 89.1% coverage. If losses consume all 11 before spill, require 90/90. |
| Two hops | With 90 m³ known and 6 m³ unresolved at each of A → B and B → C, require 90/102 ≈ 88.24%. One hold and reissue instead gives 90/96 = 93.75%. |
| Artificial disposal | For 90 m³ hydraulic and 10 separate m³ disposed, require 100% hydraulic coverage and 10% affected. With 11 disposed flag high disposal. If 10 came from the 90, use 10/90. Retain known results. |

For the ridge use a line with elevations [100, 140, 180, 105, 0] m,
last cell ocean, channel depths [0, 6, 70, 0, 0] m and no ice.
Passages are [100, 134, 110, 105, 0] m. Native channel preference
routes 2 → 1 → 0. Supply only cell 0 at 110 m head. The chosen
2 → 3 rim at 110 m is inaccessible across 134 m. In the paired case
lower the interior passage to 110 m, holding the tested rim and path
fixed. Require access at equality with positive downstream drop.

### Lake fixtures

| Fixture | Required observation |
|---|---|
| Merge permutation | Two 1 m² flat siblings at depths 1 and 0 m, saddle at 1 m, parent rim at 100 m, 10 m³ into the first, no losses. Swap IDs. Preserve gross postings of 19 versus 28 m³. Require identical 5.5 m³ closing stocks each, no export and no certified reversal. Mark inseparable amounts unresolved in both orders. |
| Rounding | Add 400 m³ to a dry 4 × 10⁹ m² flat cell at 1,000 m with rim 1,001 m. Reproduce about 399.9998625659 m³ and +0.0001374341 m³ native residual with no transfer. Detect a deliberately omitted posting independently. |
| Lifetime and phase | Merge, split and re-merge in one slice. Require two distinct activations of the parent. Change post-solve snow and cap handoff without changing the observed solve balance. |
| Throughflow and cascade | Zero-storage floor drain with verified gradient passes supply once. A separate rim → tier-capped body → ocean fixture retains rim origin on both hops and marks the second as cap disposal. |
| Opening excess | Displace 6 m³ into a full lake at opening, then add 4 m³ steadily with no loss. Record 10 m³ exported, no certified steady rate. Repeat just below, at and above capacity outside rounding uncertainty. |
| Concurrent posts | Same full body and outlet export 3,600 and 7,200 m³ in two passes over one hour from proven steady supplies. Require two postings and one 3 m³/s rate. Withhold that rate if either onset is unknown. |
| Capped sibling pair at 1 and 4 slices | Extend `test_capped_pair_delivers_its_surplus_once_to_the_parent_outlet_owner` with a distinct parent rim. Each handoff exports once at that rim to node 4, totaling 10¹⁵ m³. No hydraulic child → 4 edge. Check sibling transfers separately. |
| Merged sender | Repeat with body 5 over cells 2 and 3 at −200 m above a −300 m saddle. Permute children. Require the same pooled sender, unknown leaf, parent outlet and volume even if the legacy representative changes. |
| Hold escalation | Keep `test_capped_pair_surplus_returns_to_the_flush_when_the_capped_body_splits` for escalation. Require the below-saddle parent to stay inactive and zero broken-cycle releases. |
| Broken hold | Seed a 7 m³ `_CycleSurplus` on an active merged sender. Replace it by its children with a surviving receiver and room to spare. Call `_release_broken_cycles` and the next flush. Require exactly one release, one 7 m³ deferred receipt, no internal increment and no second release. Suppressing the observation must fail. |
| River clock | Drain 1,000 m³ of prior stock with τ = 1 yr into a full lossless lake for 100 yr. Compare genuinely steady 10 m³/yr. Both post about 500 m³ per 50 yr slice. Only the steady case can certify that rate. The recession delivers ≈1.93 × 10⁻¹⁹ m³ in the second half. Without finer evidence require call-wide physical bounds, including downstream. |
| Relief and evaporation | Test a partly wet one-cell quadratic and two unequal cells with evaporation, including an uncapped root and an early-converged level below the rim. Check both signed terms and the independently evaluated loss. Require finite arithmetic bounds and no false full-slice classification. Perturb loss alone to verify detection. |
| Buffer limits | Force memory exhaustion, scratch exhaustion and I/O failure separately. Require explicit invalidation, no partial report and identical simulation state. |
| Glacier displacement | Move 6 m³ from cell 0 via 1 to lake cell 2 at opening. Require one reclassification, no crossing and zero internal or external posting. Repeat after a rejected trial. |
| Exceptional exports | Force a sub-floor amount, a capped cycle break, a valid closed-root sink and an invalid final index. Check mechanism, disposition, no physical crossing and indexed versus total volume separately. |
| Empty forest and ordinary orphans | Mix land and ocean origins. Check depth × area per origin, ocean subset, absent crossing, zero years, empty arrays and a second reconciliation. |
| Changing physical outlet | Prescribe two directed pairs in sequence. Recover both owners and crossings even when closing arrays show only the last. |
| Clock and retries | For 3,600 m³ sustained for one proven 1 h slice within 24 h recover 1 m³/s active and 1/24 m³/s outer mean. Repeat with unknown onset, a downstream pass 2 and a long settled remainder. Require parent bounds and slice means only where unresolved. Discard rejected trials. |

### Implementation map

Use `backend/app/hydroclimate/` and tests under `backend/unit_tests/`.

| Work | Existing code to exercise or change | Tests under `backend/unit_tests/` |
|---|---|---|
| Relocations | `groundwater_emergence`, `relocate_groundwater`, `meltwater_m3_per_yr` and `_route_glacier_water_to_margin` | `test_groundwater.py`, `test_hydrology_world.py` |
| Phase 1 lake observations | `hydroclimate/lakes.py` in `solve_lakes_prognostic`, `_receive_displaced_opening_water`, `_export_orphaned_storage`, `_empty_lake_solve_result`, `_settle_prognostic_slice`, `_advance_prognostic_body`, `_release_broken_cycles`, `_deliver_surplus_to_owner`, `_reroute_final_surplus`, `_export_final_surplus` and `_export_at_node`. In replay use local `observer_node_ids` from `hydroclimate/hydrology.py` and snapshot the accepted lake result before the phase rewrite. | `test_lakes.py`, `test_hydrology_world.py` |
| Phase 1 river observations | `floor_drain_targets`, `_route_external_water_sources`, both `route_river_reservoirs` sweeps in `compute_hydrology` and both sides of `_deliver_unowned_river_overflow_to_ocean`. Capture after the correction too. | `test_hydrology_routing.py`, `test_hydrology_world.py` |
