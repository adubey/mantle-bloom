# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Approve measurement only. Follow water through
the existing solver and report which outlet carried it, how much passed
and what we can tell about the time of release. Leave water, terrain,
erosion and saved worlds unchanged.

A dry lake bed can send 100 m³ to sea before the lake solver even runs.
Its lake balance then closes perfectly at zero. To tell a dry outlet
from a missed river, observe all three steps of the same call.

| Step in one hydrology call | What to look for |
|---|---|
| 1. Route incoming water | Did a floor drain bypass the lake? What stayed in the river or evaporated? |
| 2. Fill and spill lakes | Which outlet did the accepted solve use? Was water released from storage or just passing through? |
| 3. Route exported water | Where did the water first settle? Did a later correction change the recorded destination? |

**G0** is the diagnosis. **Phase 1** adds the optional report that makes
it possible. Release requires [three checks](#reporting-release).
G1 checks the accounts on known examples. G7 checks that observing a
world leaves it unchanged. G0 checks that the report identifies enough
destinations to be useful.

| If you want to… | Start here |
|---|---|
| Trace a source issue or check the evidence | [Nine questions](#work-carried-forward) · [Results so far](#what-the-experiments-say) |
| Review the current decision | [Reporting contract](#reporting-contract) · [Coverage calculation](0024/diagnosis.md#destination-coverage) · [Release tests](#reporting-release) |
| Plan a run | [Schedules](#schedules-and-cohorts) · [Run budget](0024/diagnosis.md#run-budget) · [Code and tests](#detailed-design-provisional-touchpoints) |
| Review future experiments | [Sequence](#delivery-sequence) · [Water](0024/water.md) · [Outlets](0024/outlets.md) · [Rock and cover](0024/material.md) · [River shape, coasts and sediment](0024/refinements.md) |

Stages 1a–4 and the three follow-ups each need a separate owner decision
after the relevant results are published. A failed experiment leaves
the last passing behavior in place.

## Problem

**When a lake spills, which river gets the water, when does it arrive, and what happens to the outlet?**
Today a lake can lose the right volume while a different basin receives it. The sill that decides
whether the lake spills can disappear on the next terrain update. A one-off release can also look
like a steady river for the entire step.

Follow one catchment from its first wet cell to its terminal lake or ocean mouth. Give the lake
hierarchy, river routing and erosion the same crossing height. Carry releases in cubic metres and
let only water that crossed the outlet drive its incision. Start with a fixed map to separate
geometry from evolving terrain. A better Earth import alone cannot establish a rule for new planets.

### Work carried forward

Closing the nine source issues consolidated the work. The open
[proposal checklist](https://github.com/adubey/mantle-bloom/pull/1268)
tracks each question during review. The proposal author owns the list
even if review stalls. Keep it visible on the project board. Before
parking or closing the draft without acceptance, transfer every unresolved
row to an open issue or reopen its source with the outstanding evidence.

At acceptance mark the RFC and index **Accepted (G0 and Phase 1 only)**
and transfer the list to the tracking issue. If a stage stops, return
each unresolved question to an open issue using the same rule.
Keep the tracker open until each row has a result or an open successor.

| Source | Question to settle | Decision |
|---|---|---|
| [#1274](https://github.com/adubey/mantle-bloom/issues/1274) | Which passes connect across a cell, and do the same hollows trap ice? | G0 geometry, G2 ice |
| [#1279](https://github.com/adubey/mantle-bloom/issues/1279) | Why do lakes regrow after generation fills basins? | G0 attribution, G3–G4 generation |
| [#935](https://github.com/adubey/mantle-bloom/issues/935) | Can a river leave the grid axes without changing its destination? | G0 receiver comparison, R1 |
| [#855](https://github.com/adubey/mantle-bloom/issues/855) | How should a one-off release enter a reach and its reported discharge? | G1 volume and timing |
| [#856](https://github.com/adubey/mantle-bloom/issues/856) | What makes a lake drop on the same call after load at different step lengths? | G0 startup, G1 |
| [#754](https://github.com/adubey/mantle-bloom/issues/754) | Which reversals survive the lake-ice fixes, and are glaciers involved? | G0 history, G2 ice |
| [#1264](https://github.com/adubey/mantle-bloom/issues/1264) | Which terrain writer creates the deep Malawi cells and the other inland pits? | G0 terrain provenance |
| [#835](https://github.com/adubey/mantle-bloom/issues/835) | Why can an exposed coastal sill stay closed after sea level falls? | R2 coastal exchange |
| [#367](https://github.com/adubey/mantle-bloom/issues/367) | Can transport and cover determine when a river fills its own valley? | R3 sediment |

Keep behavior-preserving optimization ([#1422](https://github.com/adubey/mantle-bloom/issues/1422) and [#1419](https://github.com/adubey/mantle-bloom/issues/1419)), the watershed lesson ([#1223](https://github.com/adubey/mantle-bloom/issues/1223)),
lesson data packaging ([#1448](https://github.com/adubey/mantle-bloom/issues/1448)) and trench recycling ([#304](https://github.com/adubey/mantle-bloom/issues/304)) independent. The last question
starts downstream of our offshore sediment handoff. A change to how plates create crust
also needs its own decision after the [#1264](https://github.com/adubey/mantle-bloom/issues/1264) diagnosis.

### What the experiments say

The [historical comparisons](0024/diagnosis.md#historical-evidence)
explain why each release has a separate test.

- On Earth, guarded crossings cut wet area outside the reference lakes from
  13.29 to 5.09 million km² compared with depth burn alone. Several rivers
  overshot their references. Adjacent wet cells cannot establish shared
  lake ownership. The later [Earth v2 experiment](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-8212991311)
  preserved branches with external transfers and repeated forcing.
- On generated terrain, using existing beds alone increased lake area by
  0.6% at 1 Myr with 10 kyr steps. The shipped fill already reduced early
  lake coverage. Test added benefit against that baseline.
- A [routing change](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041)
  diverted 12.57 million km² to two pits while ocean export rose 0.24%.
  The [clock study](../analysis/issue811/README.md) also found releases
  tied to calls. The overflow spike was visible at short steps and absent
  at the default 100 kyr step. Test production impact independently.

These failures test [principles](../docs/design-principles.md) 3 (integrate across steps),
4 (cells have area), 5 (distinguish rates and stocks), 6 (one material owner), 8 (ice,
water and sediment have different drivers) and 9 (verify destination as well as balance).

## Proposed solutions

A basin may lose its supply to evaporation, fill to a sill, or spill into another basin.
Spillover and subsequent incision connected formerly closed basins along the Salt and Verde
rivers [[Larson et al., 2020]](#ref-larson2020). This regional example motivates a process,
without prescribing a global incision rate. A depression hierarchy can distribute water through
successive filling, overflow and merger [[Barnes et al., 2021]](#ref-barnes2021).
Upscaling drainage while preserving downstream connections has precedent
[[Yamazaki et al., 2009]](#ref-yamazaki2009). A moving surface adds the problem of losing endpoints.

| Option | Benefit | Failure to test |
|---|---|---|
| A. Fixed Earth cuts alongside native channels | Smallest import, reproduces a known intervention | Drift as plates move and beds erode |
| B. Lower whole cells or fill more basins | Uses existing terrain and flow rules | Changes mean relief, crust and storage across thousands of km² |
| C. A crossing floor shared by the two cells, with direction chosen separately | Can lower one outlet while keeping an adjacent divide | Needs stable endpoint identity and a connected path through intermediate cells |
| D. One valley-bottom passage per cell | Cheaper state, already promising on Earth | Opens unrelated sides of the cell and can merge distinct lakes |

**Recommend C where the observations distinguish crossings.** Compare D under identical guards
first. Keep the ordinary downhill network in the first release. A crossing says where water
*can* pass. The lake level and downstream path determine whether it does. Keep A as an
Earth-only fallback. Retain the current fill as the control for B. Treat sediment transport
as a later change so its effects remain measurable separately.

## Design

### Delivery sequence

| Stage | Scope | Required checks before release |
|---|---|---|
| **Phase 1. Minimum Viable Solution (MVS)** | Report committed transfers, time bounds and rates where resolved | G1 fixtures, G7 parity, G0 reporting coverage |
| 1a. Delivery | Compare slice means, timed inputs and interleaving at fixed speed. Limit surge to active spill time | Entry screen, G1 delivery, G2 paired and ice, G7 timing |
| 1b. Speed experiment | Compare storage-dependent travel times to 1a | G1 nonlinear, G2 paired, G7 timing |
| 1c. Erosion forcing | Test removing the erosion surge independently of timing | G0 factorial, G1, G2 paired, G7 timing |
| 2. Fixed outlets | Compare C and D on a frozen Earth | G1, G2 paired, G5, G7 fixed |
| 3a. Persistence | Carry imported outlets through motion, burial and retirement without managed incision | Budget prerequisite, G1, G2 live balances, G5, G6, G7 |
| 3b. Incision | Allow powered cuts only after the G0 power screen and surge decision | All 3a checks plus G2 cutting |
| 4. Generated planets | Test persistence first, then only eligible additions | G1–G4, G6, G7 |

The budget prerequisite is **Reconcile the #1285 live rock residual**.
At acceptance open and assign this separate issue to the G0 budget investigation
and link it from the tracker. Require the [audit](0024/diagnosis.md#control-validity)
before 3a. A stalled audit defers both 3a and 3b and their dependent
experiments, leaving reporting and Stages 1–2 eligible. A passing audit closes the question without a repair. Stage 1a
requires the [benefit and feasibility screen](0024/diagnosis.md#entry-to-stage-1a).
Stage 1b is optional. Stages 2 and 3a can use 1a only after G7 passes
with the actual surge included. Stage 3b requires 1c to pass on managed
paths. Stage 4 may stop at persistence. Generation and initial fill
stay unchanged through Stage 3. Record proceed, stop or revise separately
for every row. Later stages retain all applicable invariants.

<a id="g0-diagnosis-before-implementation"></a>

### G0. Diagnosis before physical changes

**Sequence after acceptance.** Freeze the control, fixtures, scorer
and sampling plan. Build the read-only Phase 1 observer first. Run
G1 fixtures and G7 development parity before relying on its output.
Use those runs for G0 reporting coverage and the required startup
comparisons. Freeze the observer, then run reserved parity and coverage
once. Release only after the [three checks](#reporting-release) pass.
The longer reversal history, noise panels, physical prototypes and
Earth comparisons do not gate reporting. See the [run budget](0024/diagnosis.md#run-budget).

G0 authorizes measurement only. For a native defect publish the first
failing handoff and file a linked issue. Any repair needs a separate
owner decision and matched before/after evidence. If one lands, freeze
a new control, repeat affected parity and noise measurements and
reserve fresh validation cases before scoring affected arms.

Run the three diagnosis strands separately. Use offline prototypes for geometry and
a read-only trace for timing and terrain. A strand can support a later decision
after its findings are recorded. Moving outlets require all three. Reserve held-out
scores until the complete implementation is frozen.

Use a new `bin/debug/lake_river.py` with modes named in the protocol. First publish the inputs, controls,
commands, checksums, compact historical tables with source links and new results under `analysis/issue<N>/` for the gate issue. Use a
dedicated detached `origin/main` control, record its SHA, and run the same scorer on both
arms. Where the original save or scratch script is missing, reconstruct and label a new
baseline. Leave historical replication inconclusive until matched. No thresholds are fitted
to replacements. All gates start at **0 of 3 iterations** each. One change and cohort rerun
uses one iteration. Noise repeats are free. Review a failed or exhausted gate before another
change. Fallbacks apply only within a stage once it is authorized.

#### Schedules and cohorts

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
Record resolved settings after generation and load. Reserve the two density 2 repeats
and solver exhaust runs for extended diagnosis. Neither gates reporting.
For those repeats change only terrain spacing. For each development seed
also replay one 10 kyr and one 100 kyr interval in exhaust mode for
each solver separately. Report settling error and runtime. Never mix
stop modes within a pair.

For the production comparison enable `slab_memory`, `slab_pull_enabled`,
`slab_couplings_enabled` and `slab_flow_enabled` with `slab_f_seed=0.20` and
`mantle_flow_multiplier=0`. Verify Stage 3 slabs initialized and the startup guard
passes. Report a missing driver as invalid. Reproduce the historical 4× random
mantle run only as a separate control with `mantle_flow_multiplier=4.0`,
those four flags off and `slab_f_seed=0`.
Use `basin_fill=True`, `groundwater_share=0.6`, `lake_sediment_capture=True`
and both deposition multipliers at 1 except in named ablations. Measure the full
runoff seen by the breach screen before groundwater relocation separately from the
actual supply reaching lakes. Gate in-step cutting on the latter. Keep load-time
settings for historical saves. Freeze all controls in a manifest. Repeat the first
two seeds at density 2. Compare changes within density.
Use these seven for development. Reserve 24011–24017 untouched for Stage 4.
Reserve disjoint seven-seed blocks starting at 24101, 24111, 24121, 24131,
24211, 24311 and 24321 for reporting, 1a, 1b, 1c, 2, 3a and 3b respectively.
Use each only where generated fixtures apply. Freeze code, scorer,
defaults and all sensitivity choices before each block. Run both schedules as one
acceptance comparison. Never tune on these results.
Report both per-world results and median, p10–p90 and pass fraction in the
[scorecard format](../.agents/skills/replay-ab/SKILL.md#scorecard-table), with paired maps
and masks for changed destinations. For fixed-geometry tests use the schedules in the protocol.

The [diagnosis protocol](0024/diagnosis.md#required-measurements) is part
of G0. Publish the [control audit](0024/diagnosis.md#control-validity) and
[feasibility measurements](0024/diagnosis.md#feasibility) before selection.

| Strand | Decision |
|---|---|
| [Startup and reversals](0024/diagnosis.md#startup-and-reversals) | Trace the accepted lake solve, ice, mask and reload. Identify and document the first failing handoff. Require a reproducible timing defect before 1a and the [surge comparison](0024/diagnosis.md#timing-and-surge) before 1c. |
| [Geometry and receivers](0024/diagnosis.md#geometry-and-receivers) | Compare C and D at fixed receivers, then vary receivers alone. Prefer D among G5 development passes if it preserves as many destinations and ≥85% of C's area benefit. Reserve disjoint uninspected drainage basins for G5. |
| [Regrowth and terrain](0024/diagnosis.md#regrowth-and-terrain-provenance) | Separate runoff, pass closure and newly created pits. Only test gradual cutting where existing outlets fail to progress under positive supply. |

## Phase 1. Minimum Viable Solution (MVS)

An **outer call** advances the world once. The lake solver divides that
time into **slices**. It may visit a body several times in one slice.
These **passes** take no extra time. A **reach** is the river segment
that can store water between two nodes. **Settlement** is the point
where routed water leaves the river for a lake, a land sink or the sea.

### Reporting contract

A **posting** is a debit or credit in the native accounts. A **crossing**
is water that passed a verified outlet. The same water can appear in
several postings. Keep an ordered log of the postings and a separate
summary of the crossings. Use the [destination rules](0024/diagnosis.md#destination-coverage)
to connect the two.

#### Where to observe the water

Capture the following without changing solver order, arithmetic, random
draws or state. Use one call ID and label the pass on every record.

1. **Source routing.** In `compute_hydrology` capture the downhill
   graph, the effective owner, rim and target chosen by `floor_drain_targets`,
   and the first river sweep. Include precipitation routed outside the
   reservoirs with its own loss and settlement rules. A dry sink can use
   an ancestor's outlet here. Count its actual post-loss throughflow once.
   Only settled supply enters the lake account. Never invent a lake debit.
2. **Lake solve.** Copy scalar values and indices at existing branches in
   `hydroclimate/lakes.py`. Buffer each temperature trial separately.
   Keep only the accepted trial, copying its closing state before ice
   partition. Link supply and exports to the two river passes.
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

#### Buffer size and failure behavior

Before fixing the encoding, count updates and postings by trial and
slice on the first development seed at both step sizes. Measure bytes
per event, indexing cost, sustained write rate and on/off runtime.
Project the cost of 2,000 slices with no early exit and validate it on
a recorded stream. At 150 bytes per update, 2 GiB fits about 7,150
updates per slice before indexes or other events. If the pilot cannot
fit, compact the representation and repeat before scaling up. Changing
the limits requires review.

With reporting off allocate neither output. With it on, limit all
buffers, keys and working summaries to 128 MiB per call and scratch
to 2 GiB per call across all passes. Stream ordered chunks, discard
rejected trials and publish atomically. Include I/O in G7. On exhaustion
or write failure finish the solve unchanged and discard the entire
report. An unexpected failure blocks release. Test each failure path.
Keep both outputs out of the world, caches, legacy trace and saves.

#### Posting fields

| Field | Rule |
|---|---|
| Key | Outer call, accepted solve, slice, pass, sequence. Give boundary actions their own phase. Link holds and resolutions by ID. |
| Debit | Actual sending body at the handoff or original storage cell. A contributing leaf is optional. |
| Route | Selected outlet owner, near node and target from the same lookup, including any escalation. Record the actual receiving leaf, reach input, ocean cell or unresolved sink separately. |
| Crossing | Directed cell pair only for a verified hydraulic interface. Distinguish no crossing from an unresolved path. |
| Mechanism | Record both origin and current hop. Distinguish rim, floor, tier, ice-only, closed, merge settlement, round-off, cycle break, displacement, orphan and mask change. Keep the chain of posting IDs. |
| Disposition | Pending or deferred credit, hold, release, export, or reclassification. Record m³, time bounds and the native posting, if any. |

#### Lake accounting boundary and identity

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

#### When a posting proves a crossing

Classify each hop after the slice settles.
A spill into a tier-capped receiver followed by export has two mechanisms,
even when the solver passes the same volume straight through. A valid
index or `is_spilling` alone proves neither flow direction nor volume.

- Require a connected near/far pair at the selected owner's rim, head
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

#### Reconciling the lake log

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

#### Body balance in m³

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

#### Numerical checks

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
control is a G0 finding. It prevents physical certification of that
case. A faithful observer can still pass G1. Changed state, missing
postings, hidden discrepancies and unexplained observer error fail G1.

#### Posting time and release time

Keep every pass index and actual parent slice interval.
Flushes add no elapsed time. A settled remainder spans its whole duration.
Only explicit boundary actions outside the slice have timestamps alone.

**Input timing limits the physical summary.** Before the lake solve,
`compute_hydrology` divides settled runoff, melt and prior river water
by the outer duration. Record that averaging boundary with each input.
A uniform rate in the resulting array proves no within-call uniformity.
Track the interval supported by the original supply or by the [reach calculation](0024/diagnosis.md#reach-timing-evidence).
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

## Acceptance criteria

### Reporting release

These checks have not run. Test passive observation against the
unmodified solver. Run the fixtures first, then development parity
and coverage, then the reserved cases once. The [physical gates](#provisional-physical-gates)
apply only to later decisions.

- [ ] **G1. Can the report account for every transfer?** Match the
      [lake accounts](#reconciling-the-lake-log) and both river sweeps
      to the control. Preserve signed residuals. Limit observer error per
      balance to 10⁻⁹ × max(1 m³, gross throughput, opening stock).
      Show numerical discrepancies separately. Require correct owners,
      time classifications and zero omitted or duplicate events in
      the fixtures. Even a posting smaller than the tolerance must appear.
- [ ] **G7. Does observation leave the world unchanged?** Compare logging
      off and on to the original after each call and reload. Require
      identical physical fields, inventories, random state, caches and
      legacy trace. Test all four combinations of observer and legacy
      trace on fixtures against the matching controls. Keep the report
      out of saves. Include emission in [cost limits](#fallback-ladder-cost-and-saves).
      With logging off require zero log allocation and median overhead
      within the largest absolute paired control-repeat difference.
- [ ] **G0. Can we identify the destination?** Apply the [coverage rules](0024/diagnosis.md#destination-coverage)
      separately to each generated cohort and schedule. Require ≥90%
      certified hydraulic volume and ≤10% affected by artificial
      disposal, using its upper bound. If either test fails or cannot
      be measured, publish just the diagnostic log and the shortfall.
      Missing an independently identifiable outlet or recipient fails
      G1 regardless of coverage.

Use both schedules on the seven development seeds and 24101–24107.
Include the first 100 kyr at the shipped 1,000 yr slice setting in
resolve mode on each development seed and the [startup subset](0024/diagnosis.md#startup-and-reversals)
for G7 and diagnostic tables. Keep these extra runs separate from the
two matched schedules. Publish settings, overhead and failures.

For each mechanism and schedule report posted, certified and unresolved
volumes, unknown owners and recipients, and the fraction with resolved
duration. Give p50, p95 and maximum time uncertainty in seconds and as
a share of the call, weighted by volume. Separate posting times from
physical times. Exclude boundary actions from duration statistics and
label empty groups. Coarse bounds can pass Phase 1. Insufficient
[timing evidence](0024/diagnosis.md#reach-timing-evidence) stops 1a.

#### Routing fixtures

| Fixture | Required observation |
|---|---|
| Floor bypass | Exercise `compute_hydrology` with the breached pair at zero floor depth and 10 m relief, parent outlet to ocean node 2, 100 m³/yr dry runoff at node 0 for one year, equilibrium stocks and zero loss. Require one 100 m³ routed export, zero lake supply, credit or overflow and unchanged stocks. Remove the source observation and require failure. Repeat with loss and storage. |
| Dry fork | From 100 m choose between bare 90 m at 50 km and 95 m at 60 km with a 6 m channel. Native takes the second, grade the first. Require native fidelity to fail on a swapped report. Repeat at exactly 5 m channel depth and with equal elevations. |
| Later correction | Force land settlement subsequently booked to sea. Preserve both destinations in order. Reject an observer that shows only the ocean. |
| Missing spill | With 90 m³ certified and a separate 11 m³ due but absent, require 90/101 ≈ 89.1% coverage. If losses consume all 11 before spill, require 90/90. |
| Artificial disposal | With 90 m³ of hydraulic exits and 10 m³ of separate tier disposal require 100% hydraulic coverage and 10% affected. With 11 m³ disposal withhold the summary. If all 10 instead came from the 90, the affected share is 10/90. |
| Opening pulse | A verified release into an empty lossless reach starts the [work window](0024/diagnosis.md#work-test) even if the lake immediately stays full. Check the downstream recession offline. |

#### Lake fixtures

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

## Provisional experiments

The proposal above ends with a report. The experiments below would
change the simulation. First test **when** water arrives at a given
speed. Only then test **how fast** the river should carry it.
Use the [physical gates](#provisional-physical-gates) to decide whether
each change earns its additional cost.

### G1. Release volumes and the two clocks

#### Stage 1a. When does the water arrive?

The [water handoff](0024/water.md) defines execution order,
accounts, source audits, closed sinks and event consumers. From here on
G1 describes physical routing. Use the simplest passing event solver
from the [entry screen](0024/diagnosis.md#entry-to-stage-1a).
If the pass boundary fails, interleave lakes and reaches upstream first
within each affected drainage component. Contract only connected pools at equal head. Credit a neighboring
pool immediately only across a shared wet interface with no intervening reach.
A dry tributary belonging to another lake's catchment is still a reach.
Replace the hierarchy's direct leaf credit there. Debit the source once,
route the time series through each reach and use delivery after losses as
the receiving lake's time-dependent input. Remove the same volume from the
old mean settlement and overflow passes. Immediate ocean credit applies
only at the actual ocean interface. Split and rebuild at a change of graph
or head direction. Reject loops before committing a transfer.

As a check, send V through one empty lossless reach with τ = 24 h to a lake
with V/2 free capacity, no other supply or evaporation. It first spills at
24 ln 2 ≈ 16.64 h. At 24 h the reach retains V/e, the lake gained V/2 and
(0.5 − 1/e)V crossed its rim. Test hourly, daily and reload at 12 h. Compare
arrival, residual stocks and downstream work. First-day averaging would
delay the spill to about 18.98 h.

**When does spill start?** For constant positive net supply I and free space
C, first contact takes C/I seconds. With varying inputs or losses integrate
dV/dt = I(t) − E(h(V),t) up to the rim, with E the combined withdrawals.
Use the hypsometric inverse at each stage of a bounded implicit midpoint
solve. Compare a full step with two half steps, refining the trajectory
from opening stock as well as bracketing contact. A root of a biased
single backward-Euler step is insufficient. Split at exhaustion, loss of
spill, reversal, merger, outlet change, transit access h = a or any
zero-relief cell threshold. At a jump from E₋ to E₊, if E₋ ≤ I ≤ E₊,
pin h at the threshold and charge exactly I against available supply.
For a strictly positive jump allocate (I − E₋)/(E₊ − E₋) of each
incremental loss at the wet side's rates. Scale the computed fluxes
rather than reapplying the shallow-water boost to a reduced area. This effective exposure for withdrawals
does not create any stored water. Resume below or above when supply leaves
the band. Require successive refinements
to agree within one tenth of the G1 time, volume and work tolerances.
For E = kV and initial zero stock use the exact time −ln(1 − kC/I)/k for
0 < kC < I. Test against variable-area evaporation under finer integration
too. Jump a settled remainder only with bounds excluding transitions.

Use half-open [start,end) intervals. A boundary pulse belongs on the right.
Leave it with its source at an outer end, including across reload. Integrate
uniform releases as V × overlap/duration over disjoint intervals totaling V.
A zero-time reconciliation moves existing excess without work. Repeating it
must be idempotent. Reconcile orphans, grounded ice and ocean masks once.
Never initialize a saved dry reach from cached discharge.

#### Travel times in Stage 1a

Prescribe the [frozen travel times](0024/diagnosis.md#common-reference)
for the pass-order comparison. In a coupled prototype derive the same
table from a disposable native predictor at each outer opening with
the same forcing. Discard its physical outputs. Include its full cost
in G7. Within the interval keep τ fixed across subdivisions and retries.
At fixed forcing also hold the table fixed across outer partitions for
the analytic tests. Repeat G7 with the operational predictor recomputed
at every outer opening, including the first one after reload.
If a path has no predictor entry, recompute the affected predictor before
timed routing or use the bounded fallback. Do not infer speed from
the timestep chosen to observe the release.

Use the bounded native law τ = clip(L/(0.19 Q_ref^0.29), 1 s, 1 yr),
with L in metres and Q_ref in m³/s. For steady 1,000 m³/s on 60 km
require τ ≈ 11.83 h and equilibrium S ≈ 0.0426 km³. Test shutoff, a
10⁻⁶ m³/s trickle, a one-minute taper and reload with the same table.
On a dry reach shorten a uniform 1 km³ release from 1 h to 10 min to
1 min. Require convergence to the pulse below, with one-day delivery
and W within 1% for the shortest release.

#### Why a one-day average fails

A one-day exponential mean of inflow can
decay while most water is still present. After a pulse V, R starts
at V/T and decays as exp(−t/T). At the upper τ clip the fraction
remaining for an initially unclipped reach is

    exp(−T (1 − τ₀/τ_max)/(0.29 τ₀))

For V = 10⁵ m³ and T = 24 h this leaves about 38%, 63% and 80% on
60, 125 and 250 km links respectively. Do not add a saved speed field.
In G0 compare this discarded assumption with fixed τ and the optional
storage law at densities 2 and 4, using one, two and four equal links
over the same length. Preserve total volume, path length and forcing.
Repeat at T = 12 and 48 h and V = 10⁷ m³. Report clip stock, cumulative
delivery, W and arrival by common age. A change in the selected arm
under subdivision defers the speed decision.

For a prescribed constant travel time τ, pre-existing stock S,
instantaneous pulse V, interval Δ seconds and steady inflow I, the reference is

    S₀ = S + V
    S₁ = S₀ exp(−Δ/τ) + I τ (1 − exp(−Δ/τ))
    gross out = S₀ + I Δ − S₁
    delivered = gross out × (1 − loss fraction)

A 1 km³ pulse over an hour averages 277,778 m³/s if entirely delivered. At
τ = one day, no background or losses, only 1 − exp(−1/24) ≈ 4.1% leaves in
one hour. The remainder stays in `river_water_m`. Feeding that exponential
outflow into a second identical reach delivers the fraction 1 − (1+x) exp(−x)
by x = Δ/τ. Use these exact answers to test the cascade.

#### Stage 1b. Speed from storage

Replace the prescribed travel time of 1a with a
storage-dependent outflow. Solve S = Q τ(Q) for total instantaneous stock S in m³ and gross outflow Q in m³/s.
Use the current bounded τ = clip(L / (0.19 Q^0.29), 1 s, 1 yr), L in metres,
with Q(0) = 0. This product increases strictly with Q, including on both
constant-time branches. The velocity fit is for streams and small rivers
[[Raymond et al., 2012]](#ref-raymond2012). Using its inverse on a transient
flood is an extrapolation. The velocity fit has R² = 0.49. It supplies no
validated flood-speed limit for this application. At 60 km, 1 km³ gives initial
Q ≈ 85,200 m³/s, τ ≈ 3.26 h. With no inflow the unclipped branch gives
S(t)/S₀ = (1 + a t/τ₀)^(−1/a), a = 0.29/0.71, hence a half-time of
2.61 h. Split at either clip. These are numerical checks, not flood forecasts.

For zero input before the next clip or event use the exact recession
above. Put u = 1 + a t/τ₀ and p = (1 + a)/(2a). Gross delivery is S₀ − S(t)
and gross square-root work is √Q₀ τ₀ (1 − u^(1−p))/(a(p−1)). Multiply
work by √(1 − loss) for constant fractional loss. Feed downstream solvers
the trajectory. Never jump a downstream threshold using only the integral.

Exercise both time clips with synthetic lengths and stock just above and
below each breakpoint. Compare extrapolation with velocity frozen at its
100 and 1,000 m³/s values above those respective flows. Treat both bounds as extrapolations beyond
the small-stream calibration domain. On the unclipped branch dQ/dS =
1/(0.71 τ), so small perturbations travel at about 1.41 times the mean
velocity in this reservoir approximation. Score arrival of the perturbation
separately from residence time. Report time, volume and W affected by
each clip. Require improved median absolute log travel-time error versus
Stage 1a on independent observed flood arrival pairs with known path length,
with no increase in p90 error, under both speed bounds. Publish the input
series, alignment and uncertainty before selection. No dataset has
been selected. The G0 timing investigator must identify paired measured
rising limbs, surveyed distances and regulation history, reserve independent
events and freeze the arrival definition before testing. If such observations
are unavailable or conclusions differ, keep Stage 1a.

#### Routing shared by both experiments

Solve dS/dt = I(t) − Q(S) with Q = S/τ in
Stage 1a. Use one trajectory for total stock including coincident pulses.
Persist one extensive full-loss share M of river volume S. Overflow and
glacier melt enter M. Runoff, bare snowmelt and legacy prior enter the
complement. Native `kept_prior` charges all prior water dry loss. Keeping
M through storage is a separate physics change subject to the G0 loss
comparison. At each time with S > 0
gross outflow of M is Q M/S, the remainder Q(1 − M/S). Both vanish at S = 0.
Apply `transit_loss` and `dry_transit_loss` respectively, each bounded in
[0,1]. Debit gross shares, propagate surviving classes to the next reach
and book losses once. Water reissued by a lake starts as overflow. Retain
M across calls and reload. Every writer that splits, remaps, drowns,
resets or removes S must transfer M in the same proportion. Assert
0 ≤ M ≤ S after every writer. M is included in S.

Use exact exponential updates on fixed-τ constant-input segments.
For varying inflow and the nonlinear arm use adaptive integration.
Use an implicit, nonnegative volume update in downstream order with step
doubling and fluxes common to both ends. Keep a short transient window, growing
the interval as it settles. For a long constant-input tail, bound the remaining
stock difference from steady flow at each reach including upstream deviations.
Only jump over that tail if the maximum omitted delivery and hydraulic work
fit within 0.1% of their respective event totals. Carry remaining mass in stock
or deliver it by the balance, never discard a tail. If the bound is unavailable,
continue adaptive integration. Reject a trial after 4,096 accepted subdivisions
or 32 consecutive halvings per affected component per temperature trial. Use the
[bounded fallback](#fallback-ladder-cost-and-saves) on exhaustion. Test half and double those numerical budgets
on development cases. No hourly loop across geological time is authorized.

#### How discharge drives erosion

The physical output `discharge_m3_s` remains
delivered volume divided by elapsed seconds. Integrate W = ∫√Q dt for
each reach after losses and at each actual spill edge before downstream
loss. On a moving sill keep this diagnostic separate from the
[throughflow that can cut it](0024/material.md#water-released-by-cutting).
At constant slope and exposure the equivalent square-root forcing
is (W/Δ)². With Q in m³/s and time in seconds W has units m³ᐟ² s¹ᐟ².
W is an integrated erosion forcing. It has no energy or water balance.
Dividing by elapsed seconds and squaring recovers an equivalent m³/s
for the square-root term only. On managed sills use the integral
of √Q_drive for this conversion. In segments of fixed slope and exposure
without surge, pass this equivalent to the `discharge_m3_s` argument of
`stream_power_demand_m` and zero to `breach_surge_accum`. The function
converts to reference m/yr then applies `RIVER_FLOW_EXPONENT = 0.5`.
Where surge exists evaluate the function along the trajectory with
instantaneous physical Q and concurrent surge in mm/yr, integrating
each duration once in Myr. Do not add surge to an equivalent already
including it. Test both paths against time subdivision. Keep physical
discharge for water and actual m³/yr for R3. For a lossless fixed-τ
pulse the exact integral is
2√(Vτ)(1 − exp(−Δ/(2τ))). Integrate coincident flows together and changing
factors along the trajectory. See [erosion, deposition and geology](0024/water.md#downstream-consumers)
for the separate synthetic surge and non-square-root responses.

### Provisional Stages 2–4

The [outlet appendix](0024/outlets.md) describes three later decisions.

- [Stage 2](0024/outlets.md#stage-2-fixed-outlets) tests fixed paths on Earth.
- [Stage 3](0024/outlets.md#stage-3-moving-outlets) tests persistence before powered incision.
- [Stage 4](0024/outlets.md#stage-4-generated-planets) tests whether the same mechanisms prevent regrowth on generated worlds.

### Independent follow-ups

The [companion experiments](0024/refinements.md) retain R1 river shape,
R2 coastal sills and R3 sediment transport. R3 adapts SPACE
[[Shobe et al., 2017]](#ref-shobe2017) with the same physical area for
entrainment and settling. None is required for the timing release.

### Fallback ladder, cost and saves

1. Stop any stage that fails water, ice, material or acyclicity checks.
   Preserve successful earlier stages. If neither C nor D passes, test paired
   ports only for demonstrated branch loss. Otherwise keep the native graph.
2. If motion fails, restrict geometry to verified fixed Earth preparation.
   If powered cutting fails, keep passing 3a. If a generated addition
   fails, retain the simplest preceding arm passing G3 and G4 or shipped fill.
   Record the failed scope even when a narrower stage succeeds.

**Bounded fallback during a run.** On solver exhaustion discard the
component's private trial. Retry once with fixed geometry, no managed
incision and the passing 1a routing. If that solver itself exhausted,
roll back and use one native whole-interval water solve on the original
component with no active managed overlay. First hand any retained channel
stock to local native storage, preserving total volume and loss shares.
Extend the native fallback sweep to split released prior stock by M/S
**before** loss and downstream credit. Carry surviving shares onward.
For 100 m³ released with 2% full and 1% dry loss require delivery of
98 m³ for pure M and 99 m³ for its complement, including through reload.
Keep the [closed-source and melt audits](0024/water.md) active on every
fallback. Intercept all unowned exports before the native ocean helper.
Suppress work on unresolved releases and reconcile shares from actual
transfers. If isolation cannot be proven,
roll back the entire interval and use this last fallback globally. Replay
outer writers from the opening snapshot exactly once in the committed
result. Never retry recursively. An invariant violation even there is a
hard error. Log affected volume, timings, cause and component. Force this
path in tests, including reload. Outside forced tests require zero global
fallbacks and <1% of total physical spill volume on degraded components
per world and schedule (zero fallback events if no spills). Count every
degraded event in all other scores. Reject a stage that needs more.

For N cells, E neighbor links and M records, budget O(E) to assemble passes,
O(M log N) for batched key lookup and O((N + E) log N) for a heap flood.
Price each affected chain sweep by its reaches times accepted and rejected
substeps. Count repeated lake and temperature solves, including failed segment
trials and any global rebuilds. Reuse unchanged geometry. Measure incremental
time and peak memory on fixed, coupled and optional river-march runs. Compare
three paired unprofiled repetitions on fresh and mature worlds, on both schedules.
Require median elapsed time per outer step ≤110% of matched control and
compressed save size ≤105% at each stage relative to unmodified control.
Compare bytes from `persistence.save_world_bytes` using
`npz_save.save_world_v5` with the default profile, compression enabled
(ZIP DEFLATE level 6), identical runtime, cache policy and checkpoint age.
Report offline import and generation separately. Disable an over-budget arm
pending redesign.

Four int64 keys, a float64 floor and two int32 fields cost 48 bytes per C
record. Five float64 fields for area, cover, substrate and their two
continental shares bring 20,000 records to 1.76 MB before indexing.
Include equivalent R3 partitions. Budget 8 N bytes each for loss share
and retained inventory if dense. Add sparse
lake-origin tuples (two int64 IDs and float64 volume, 24 bytes each)
and retained footprint keys. Count boundary records and any pending
ownership transfers in memory and save budgets. Budget another 16 bytes
for total and full-loss stock per overlay reach plus its route keys.
Include indexing, active logs, remapping and trial copies in memory
measurements. Version optional tables, shares, presence flags and enabling
settings in both `.mbworld` and `.bloom`. Preserve old notches, bypass, capture
and actual water. Missing crossing state means native routing. Distinguish an
uninitialized legacy inventory from a saved zero using an explicit version or
initialization flag. Perform legacy initialization once. Keep event scratch
out of saves and commit only completed intervals. Test step, split, merge,
deletion, load and reload against uninterrupted evolution. Any later notch
retirement must migrate plate dictionaries and cached hydrology separately.

### Knobs and sensitivity

Use `bin/debug/lake_river.py` on the seven G0 development seeds and named
development imports. Hold controls fixed and vary one row's parameter at a
time. Inherited settings are model choices. Only the velocity fit below
comes from measurements. Keep starting values unless a named comparison
selects another arm. If a plausible sensitivity changes a release verdict,
report it and defer that mechanism. Never select by validation score.

| Parameter and starting value | Basis | Mode, variation and decision |
|---|---|---|
| Velocity 0.19 Q^0.29 m/s, Q in m³/s | [[Raymond et al., 2012]](#ref-raymond2012), small rivers | `events`, optional 1b, cap velocity at Q = 100 and 1,000, test arrival error |
| Rejected speed memory T = 1 day | G0 negative control only | `events`, 12 and 48 h, compare arrival and storage under link subdivision |
| Full-loss class for glacier melt and overflow only | New for stored prior | `events`, compare native dry prior, persistent classes and full-loss runoff, report delivered fraction and loss |
| Surge 4,000 mm/yr per connected wet cell | Native erosion calibration | `terrain`, whole-call, active-time and zero crossed with routing, vary 100 kyr reference to 50 and 200 kyr |
| τ bounds 1 s and 1 yr, 50 yr lake slices | Native clips and controlled slice experiment | `events`, exercise both clips, halve and double slices, check shipped 1,000 yr setting at 100 kyr, require G1 |
| 4,096 subdivisions, 32 halvings, 64 restarts, 0.1% tail tolerance | Numerical design | `events`, half and double each, report convergence, fallback volume and runtime |
| Burn 10 m, line and outlet radii 20 and 30 km, dense import 10,000 km² | Import assumptions | `outlets`, half and double, score false transfers and G5 |
| 100 m strip, half link, 2,000 m relief ceiling | Design footprint, inherited depth limit | `terrain`, 50 and 200 m, measured and full link, halve depth limit and count binding cases |
| 5 m native preference, 1 Myr synthetic history, 100–300 and 1,000 m/Myr ceilings | Inherited settings and proposed history | `terrain`, half and double, opening time, G3 and G4 |
| Marine share 0.5, ±45 m band, nominal attack 400 m/Myr | Inherited coast calibration | `coast`, half and double within bounds, compare R2 opening and placement |
| Reference width W₀ = 62.5 km, slope distance ℓ | G2 and R3 rate alternatives | `terrain` and `sediment`, local versus reference rate, half and double W₀ and ℓ separately, check integrated load, local cover and limits |
| H* 1 m, V 8 m/yr, width 1 km, cover contrast 5 | R3 design choices | `sediment`, 0.1× and 10× H* and V, half and double width and contrast, test cover and outlet load |

Other thresholds below are proposed decision tolerances, fixed before
seeing candidate results. Report actual runtime and sensitivity costs.

## Detailed design (provisional touchpoints)

Paths are relative to `backend/app/`. Hydrology, routing, lakes, groundwater,
breaching and river substeps are under `hydroclimate/`. `hydro_inspector.py` and
`basin_fill.py` are at the app root. Include the hierarchy in
`backend/rust/src/lakes.rs`. For hierarchy, catchment roots and multi-cell
volume integration write a new independent test-only Python oracle. The
production wrappers require Rust. Reuse existing Python routing comparisons.

| Work | Existing code to exercise or change | Tests under `backend/unit_tests/` |
|---|---|---|
| Phase 1 lake observations | `hydroclimate/lakes.py` in `solve_lakes_prognostic`, `_receive_displaced_opening_water`, `_export_orphaned_storage`, `_empty_lake_solve_result`, `_settle_prognostic_slice`, `_advance_prognostic_body`, `_release_broken_cycles`, `_deliver_surplus_to_owner`, `_reroute_final_surplus`, `_export_final_surplus` and `_export_at_node`. Pass local `observer_node_ids` from `hydroclimate/hydrology.py` and snapshot the accepted lake result before the phase rewrite. | `test_lakes.py`, `test_hydrology_world.py` |
| Phase 1 river observations | `floor_drain_targets`, `_route_external_water_sources`, both `route_river_reservoirs` sweeps in `compute_hydrology` and both sides of `_deliver_unowned_river_overflow_to_ocean`. Publish after the correction. | `test_hydrology_routing.py`, `test_hydrology_world.py` |
| Generation and cell provenance | `world.finish_generation`, `synthetic_relief.drain_land`, `basin_fill.fill_overflowing_basins`, `initial_terrain.initialize_river_channels`, `gaps.py`, `quad_tectonics._open_rift` | `test_basin_fill.py`, new writer trace |
| Crossings | New table and resolver, `hydroclimate/breaching.channel_passage_elevation`, `interface_pass_elevation`, `least_climb_to_ocean`, `breach_depressions`, `hydroclimate/hydrology._lake_interface_pass`, `_spill_path`, `hydroclimate/river_substeps.py`, `hydro_inspector.py` | `test_breaching.py`, `test_river_substeps.py`, new connected-valley fixtures |
| Catchment and water | `hydroclimate/hydrology.compute_hydrology`, `_solve_lakes_self_consistent_temp`, `hydroclimate/hydrology_routing._downhill_flow_target`, `_compute_flow_direction`, `route_river_reservoirs`, `hydroclimate/lakes.build_lake_hierarchy`, `_catchment_roots`, `_acyclic_spill_outlets`, `_export_orphaned_storage`, `solve_lakes_prognostic`, `hydroclimate/groundwater.py` | `test_hydrology_routing.py`, `test_hydrology_world.py`, `test_lakes.py`, Python/Rust parity via `hydroclimate/_routing_rust.py`, `hydroclimate/_lakes_rust.py`, `hydroclimate/_spill_path_rust.py` and `backend/rust/` |
| Ice, coast and sediment | `hydroclimate/ice_sheet.py`, `hydroclimate/glacier_erosion.abrasion_depth_m`, `hydroclimate/eustasy.update_sea_level`, `hydroclimate/erosion.apply_erosion`, `hydroclimate/river_incision.stream_power_demand_m`, `hydroclimate/mobile_cover.strip_cover`, `hydroclimate/geology.py` | `test_erosion.py`, `test_eustasy.py`, `test_glacier_rust.py` |
| Identity and saves | `world.py`, `surface_fields.py`, `sparse_quad_patch.py`, `quad_merge.py`, `quad_tectonics._retreat`, `_carve_interior`, `_open_rift`, `gaps.py`, `merge_split.py` (split, merge, defragmentation and defunct plates), `faults._apply_plate_fault_shear`, `persistence.py`, `npz_save.py`, `saved_fields.py` | `test_persistence.py`, new moving-boundary tests |

For 1a–b add a Rust component solver under `backend/rust/src/`.
Pass flat arrays of topology, sources, events, tags and opening stocks
once per trial. Keep adaptive subdivisions, tail integrals and event
checks inside Rust. Python owns closure, trial orchestration, rollback
and the independent small-case oracle. Charge marshaling, rejected
substeps and all six possible trials to cost.

Add a common pre/post writer audit for elevation, crust and mobile
cover in `hydroclimate/volcanism.py`, `plumes.py`, `magma_transport.py`,
`orogeny.py`, `rheology.py`, `crust_transfer.py`, `lithosphere.clamp_column_caps`
and the world, fault and remap paths above. Trace applied motion, burial,
partition debits and invalidations. Test that an unclassified writer
fails the audit. Split hydrology preparation before retries. Update
`other_trapped_water_volume_m3`, `_occupied_liquid_floor`,
`water_inventory_readout`, `_march_glacier` and `step_world_progress`
together per the [sea-level contract](0024/water.md#sea-level-and-step-order).

Extend `bin/debug/build_earth_save.py` for the import. Reuse `replay_timescale_sweep.py`,
`measure_lake_step_budget.py`, `measure_erosion_budget.py` and `render_ab_maps.py` in
`bin/debug/` as appropriate. Update [architecture](../docs/architecture.md),
[lakes and rivers](../docs/simulation-model/lakes-and-rivers.md), [save compatibility](../docs/save-compatibility.md)
and [API units](../docs/api-reference.md) with implementation.


## Assumptions and uncertainty

- Conditioned drainage and raw relief answer different questions. A minimum ETOPO
  sample cannot demonstrate a connected exit. HydroRIVERS long-term discharge is
  modeled, and lake depth estimates do not resolve the controlling sill.
- Victoria, Great Bear, Great Slave and other previously inspected lakes
  are development cases. A wet fraction gives no subcell location. Use the
  independent terminal sample to test drainage and report the limits of
  what this can show about real lakes.
- The full-loss and dry-loss split is a model assumption. In particular,
  bare snowmelt follows dry runoff. Compare alternate assignments before
  attributing a delivery change solely to travel time.
- Water flux and duration constrain incision. The conversion from mean removal
  to local relief is uncertain. Compare footprint widths and intermittent versus
  sustained spill before attributing regrowth to insufficient work.
- A fixed forcing experiment isolates routing. It cannot establish sustained capture
  in evolving climate. Separate precipitation, melt, outlet release and catchment
  change on the Mackenzie, Nile, Yellow, Yukon, Indus, Ob, Amur and Columbia with
  one forcing held fixed per comparison. Report sea-level drift and ice replacement
  separately. Do not tune a channel to absorb a rain bias.

## Provisional physical gates

Use the [stage table](#delivery-sequence) only for future decisions.
Require each applicable check separately on both schedules. Publish
matched controls, budget audits and first-writer traces for each G0
strand. Record an outcome per source issue. A missing positive fixture,
baseline or independent sample is inconclusive. Freeze the candidate
before one reserved comparison. Publish failures too.

- [ ] **G1 — delivery from 1a.** For each step and whole run, close each lake, river, land
      and ice ledger to 10⁻⁹ relative to max(1 m³, opening stock, gross inputs).
      Keep stricter existing checks. Cancel internal transfers. Require zero new
      cycles, stranded overflow, unowned settlement, unlocated ocean export or
      storage on ocean nodes. Test reverse spill, merge, split, cap, orphan, dry
      start, zero-time flush, boundary pulses and straddling finite releases.
      For one isolated pulse require delivery + loss + stock change = V to
      10⁻¹² relative. Compare single and two-reach fixed-τ delivery and single
      reach W with the analytic solutions. Require the entry screen, finite-pulse and recession
      tests and 16.64 h fixture, with
      arrival within 0.1% of reference. Test proportional losses and evaporation
      against the analytic examples and a variable-area reference. In Stage 1b
      also check dry half-time, initial Q, clips, overlapping sources and the
      independent arrival-time comparison.
      Require positive delivery and W within 1% of references at common elapsed
      times with 1 h, 1 day and 100 kyr outer steps, sampling the internal
      trajectory for early checkpoints. Compare whole intervals too. Preserve
      release time and duration under repartition and reload. Never smear a
      short pulse over an outer step. Double the outer step at fixed internal
      resolution and require unchanged event-interval discharge (delivery
      divided by that interval's duration) to rounding. For a straddling
      release require cumulative injected volume exactly V to rounding even
      after a second zero-time reconciliation.

      With 49 years of capacity at constant net input, a 50-year slice must
      spill just the final year's input for one year. Repeat down three lakes
      and inside a settled remainder against 50 × 1 year. Require event times
      within 0.1% of active duration and volumes and work within 1%, exact zero
      for inactive intervals. Publish the [#811](https://github.com/adubey/mantle-bloom/issues/811)
      replay table and resolve or isolate every call-locked release.
      Require the [handoff tests](0024/water.md) for wetting, temperature
      retries, closed surplus, attribution, both loss classes, partial ocean
      fill and the boundary fallback, with and without a live cache. Require
      exact account closure within the ledger tolerance and delivery
      within 1% of analytic or refined results. Apply the same tests on
      forced fallback for accounting and destination, reporting timing
      degradation separately. Require 1c to pass the surge comparison.

- [ ] **G2 — rock and ice.** Audit total and continental material independently
      per step and cumulatively in m³. Normalize absolute residual by gross
      throughput with a 1 m³ floor. At Stages 1–2 require each pathway and
      total ≤ max(10⁻⁹, matched control residual) on the same schedule.
      Require no new error source and publish paired absolute differences.
      From Stage 3 require ≤10⁻⁹ even if control needs prior repair. At
      every stage allow no new discarded rock or unplaced volume. Use the
      existing counters. `deposited_m3` excludes independent lake silt, so exclude
      terminal silt too. Reconcile the silt source to final placement and terminal
      silt separately.

          removed_m3 + ocean_deposition_knob_m3 =
              deposited_m3 + hc_cap_overflow_terminal_m3
              − hc_cap_overflow_lake_silt_terminal_m3
          continental_removed_m3 = continental_deposited_m3
              + continental_overflow_terminal_m3 + continental_discarded_m3

      From 3a audit the live columns after clip, remap and actual
      placement. Compare area-integrated final minus opening crust with
      signed applied inputs, removals and true sinks. Reconcile the change
      of `continental_ledger.balance_error_m3` and
      `mobile_cover.balance_error_m3` against their opening values.
      Require ≤10⁻⁹ of respective throughput for each balance, gross
      absolute per-cell clip volume, `hc_clip_residual_m3` and
      `continental_unplaced_m3` separately. Test a clipped receiver
      whose pre-clip flux ledger closes but live stock does not. Include
      motion, burial, dry retirement and the closing-capacity fixture in 3a.
      Require the [area and provenance tests](0024/material.md#local-material)
      on each affected pathway from 3a and on R3 corridors.

      For powered cuts in 3b and Stage 4 include the changing-capacity, finite-strip, ice-load
      and exhaustion tests. Verify vanishing incision with vanishing
      throughflow under both rate laws. Require local depth, placement and integrated
      work within 1% of the analytic or refined solution on each schedule.
      For each managed cut reconcile P X to its unique accepted river volume,
      provenance and destination. Test internal and skipped rims, ownership
      changes, dry bank erosion, uplift, infill, competing demands and an
      untouched divide through reload. Require no cut below base or without
      work, positive lowering under sustained power, and less under a trickle
      at equal duration, slope and material with caps inactive. Test the
      reverse work ordering at equal volume under the square-root law. In the 49-year fill fixture at a binding 300 m/Myr
      ceiling and sufficient power allow only 0.3 mm of lowering, never 15 mm.
      With ice speed, thickness, rock and slope fixed, match control abrasion
      and scour to rounding. Require positive warm sliding abrasion, zero at
      zero sliding, delivered till, a surviving trough after retreat and the
      higher pass under a glacier dam. Report coupled differences by basin.

- [ ] **G3 — generated response.** Report persistence alone. For Stage 4 require
      the selected arm, including persistence alone, to achieve positive **net** reduction (C − T − P)/C
      in ≥6/7 worlds and median of the **paired per-seed margins** ≥25%
      at 1 Myr on **each** of
      the 10 and 100 kyr schedules. Apply separately on development and reserved
      seeds. For powered arms on development repeat the frozen G3 and G4 decisions at 50 and
      200 m strip widths. Require both to agree with 100 m. Apply the [noise protocol](0024/diagnosis.md#noise-controls).
      Publish all seven differences, median, IQR and maximum for G3,
      G4 and G7. Defer G3 at median noise ≥25% or unresolved outlier
      dependence. Report total area and closed-basin changes without a global quota.

- [ ] **G4 — cause.** Compare G4a against persistence, then G4b against G4a.
      Require the chosen arm to pass G3 against shipped fill and reduce regrowth
      in lake share of land from 100 kyr to 1 Myr. For positive control growth
      require median paired (control growth − candidate growth)/control growth
      ≥50%. Elsewhere require no increase over control growth. If no control
      grows, keep generation unchanged. Apply to both cohorts and schedules
      separately. Raise no more land by fill and add no more fill volume than
      control. Compare persistence to shipped fill, G4a to persistence
      and G4b to G4a. Add a mechanism only if on **each** schedule its
      median net reduction improves and its median lake-share regrowth
      decreases versus the immediate predecessor beyond the corresponding
      control perturbation (paired median absolute difference). If persistence
      improves regrowth by 70% and G4a by 55%, reject G4a and skip G4b.
      Prefer the simplest passing arm. If none pass retain shipped fill.
      Lock the sequence before validation. A failed validation defers the
      change without choosing another arm on that sample.

- [ ] **G5 — Earth.** Score destinations at density 4 only. Any density-2
      map is descriptive. Report its errors in km and in 125 km spacings.
      Apply identical rules to C and D versus paired burn-only
      control at 20 kyr (5 and 10 kyr steps) and 1 Myr (both common schedules).
      Require ≥10% reduction in fractional wet area outside reference polygons,
      exceeding the largest relative change across three identical control runs.
      Require no new false transfers between reference basins or false shared
      lake ownership. Check actual levels and transfers separately from wet-cell
      adjacency. Retain ≥80% of paired inside wet area in each wet control among
      Victoria, Tanganyika, Great Bear, Great Slave, Erie, Michigan, Huron,
      Superior, Ontario and Baikal. Report dry controls. Mask reserved
      drainage areas during selection. For each frozen validation source covered by
      the active import under the [line test](0024/diagnosis.md#geometry-and-receivers)
      trace the downstream graph on the scoring map, following connected
      spill paths at first overtopping to an ocean interface or a closed
      sink. Use no transit loss or clock in this topology test. Require
      ≥90% correct ocean destinations within 62.5 km (one nominal density-4
      spacing) of the mapped outlet and no decrease over burn-only by
      count. Require ≥20 covered cases per set. Score Natural Earth with
      its Nile bridge and HydroRIVERS imports separately. Publish uncovered
      destinations separately without an absolute threshold.
      Unresolved routes, loops and lost endpoints are misses. On separate
      frozen copies inject a tracer for 100 years at 1 and 0.5 yr steps.
      Report travel time, exited destinations, losses and remaining stock.
      Censor undelivered tracer without changing the topology score.

      On the 26 development rivers integrate unique upstream land area
      draining to each mouth with the same graph, assigning each area
      once. Compare to HydroRIVERS `UPLAND_SKM`. Require lower median
      max(area/ref, ref/area), no newly missed mouths and no fewer
      within a factor of two than burn-only. A missing mouth has infinite
      error. Report every >1.5× worsening in raw discharge error and repeat
      at fixed basin runoff. Attribute each to routing, climate, storage
      or loss. Raw discharge alone cannot veto a correct destination.
      Report actual mouths and historical near-reach maxima separately.
      The historical 6 million km² outside, 0.70 million km² inside, 14/26
      and 34,000 km³/yr remain comparisons only.

- [ ] **G6 — motion.** Freeze opening endpoint pairs, class and area for
      both C and D, even when D stores just a node. Track continuous lineage
      for 1 Myr on both schedules. Require 100% on rigid fixtures. On the
      first three development and corresponding validation worlds require
      ≥95% retention by count and initial area separately for within-plate
      and cross-plate intact pairs. Report G0 displacement bins too. Determine eligibility independently of record survival by replay
      of physical edits and mutual adjacency at every update. Any exclusion
      requires documented physical separation, deletion, shear, ambiguous
      remap or measured filling. Implementation invalidations and immediate
      replacements on intact pairs count as losses. Report all original
      pairs, turnover by cause and survival against the G0 ceiling. Empty
      strata require additional positive fixtures.

      For G6 and G7 also replay the mature #811 saves for 997271774
      at 87.4 Myr and 910211954 at 220.2 Myr. Use paired 1 Myr runs
      on both schedules. Extend to 5 Myr if turnover or displacement
      beyond one spacing is absent. Include synthetic large shifts,
      splits and merges for any remaining gaps. Report mature survival,
      retained drift, record growth and save ratios separately. Apply
      G7 costs on mature checkpoints too.

      At each physical turnover with surviving source, compare the first
      subsequent spill destination against an independent reconstruction
      on the new terrain. Require agreement on ≥95% by count and area.
      Also report changes from the original terminal, dry cases and lost
      sources. Require zero stale links or invented connections through
      refinement, coarsening, split, merge, shear, removal and key reuse.

- [ ] **G7 — schedules and cost.** Check the runtime and save limits on every
      stage. From 1a also check fallback, deterministic reload and legacy
      saves. With fixed forcing
      compare cumulative delivery and W over 1 Myr between schedules within
      5%. Include a 1 kyr spill entirely inside a 100 kyr step, repeating
      with 10 kyr steps and a 100 yr reference. Require both to match the
      reference within 5%. From 1a include total integrated river demand
      **with** any surge and actual applied rock transfer on the affected
      paths in both comparisons. Include the one-year surge test in the
      [consumer contract](0024/water.md#downstream-consumers). Add
      integrated floor lowering when evolving outlets. Normalize differences by the
      larger magnitude, with two zeros agreeing exactly.

      **Operational predictor.** Repeat the 5% comparisons for 1a
      with recomputed τ. Include an isolated 1 km³ opening pulse into
      an empty 60 km reach with no other flow. Averaging the volume
      over 10 versus 100 kyr gives τ ≈ 19.4 versus 37.8 days. Since
      W approaches 2√(Vτ), the difference is about 28%. This predictor
      fails even if both frozen-table runs pass. Defer it unless a
      common physical reference window independent of outer duration
      passes the same tests, including runtime. Do not tune that window
      on the reserved cohort.

      For 1a, 1b and 1c compare each generated cohort with its matched
      control on each schedule. Isolate [inventory effects](0024/water.md#sea-level-and-step-order)
      before interpreting the paired timing difference. Use time means of the same ten 100 kyr
      endpoints for areas and p95 minus p5 land elevation. Use integrated
      export and erosion over 1 Myr. Require median absolute paired
      differences ≤5% in land area, relief and cumulative river erosion
      and ≤10% in wet lake area, after subtracting the corresponding
      [control noise](0024/diagnosis.md#noise-controls), floored at zero.
      If noise reaches a tolerance, defer that comparison. Publish raw
      values, noise and release-path erosion separately. A measured
      timing effect exceeding a bound requires review before adoption.

      For Stage 2 use fixed tests and G5. From Stage 3 require the same
      direction of G5 or G3 improvement at both step sizes. In all coupled
      runs compare cohort medians of mean lake area and integrated ocean
      export between schedules. Require each normalized gap ≤ matched
      control gap plus the larger schedule's noise, capped at 25% for
      area and 5% for export. For a single Earth replay estimate noise
      on that map with both perturbations and the identical repeat before scoring.

**Refinement targets.** Track R1, R2 and R3 independently with the [companion tests](0024/refinements.md).
Publish a pass, failure or reason for deferral for each before closing the workstream.
Tighter Earth calibration is follow-up work.

## Falsification criteria

| Observation in the same diagnostics | Consequence |
|---|---|
| Both schedules meet the coverage and disposal limits on generated terrain. All certified destinations agree with the native reconstruction | Reject a routing mismatch for the certified subset only. Require 100% coverage to extend the negative result to the cohort. Publish the negative result. Pursue only independently demonstrated reporting, timing or terrain defects. Earth scores cannot substitute for that evidence. |
| The native and diagnostic totals agree but a known owner, transfer or parent interval is lost | Fail reporting. Repair the observation point and repeat the independent fixture. |
| Destination coverage falls below 90%, artificial disposal affects more than 10%, or either measure is unknown | Withhold the physical summary and report the shortfall. Keep the posting log diagnostic only. |
| Timing coverage falls below the independent 95% threshold or a volume-only change improves the timing score | Withhold any timing conclusion and stop 1a pending a valid comparison. |
| The operational travel-time predictor fails the 5% comparison while frozen travel times pass | Reject that predictor. Retain the fixed-table result only as a test of pass order. |
| The simpler node passage keeps destinations and meets the G0 comparison | Edge identity adds insufficient value. Use D for that scope. |
| Correcting the rim changes little at fixed forcing, but receiver choice moves whole basins | Reject a sill explanation there. Trace catchment assignment before changing incision. |
| New pits or rain explain regrowth while existing outlets remain open | Stop accumulating cuts as a general cure. Address the attributed writer or forcing. |
| Call-locked drops vanish when ice and masks are fixed, with the same spill chain | Reject one-hop-per-call propagation as the cause of those drops. Document the failing handoff and open a separate issue. |
| Lowering a sill requires deleting sediment, or disconnected valleys must share water | Reject that mechanism. Keep the native result until there is a conservative connected alternative. |
| With caps inactive and equal duration, a trickle cuts as deeply as a flood, or changing width changes the implied rock debit without changing the ledger | Reject the gorge rule. Recheck the forcing integral and volume conversion before calibration. |
| Realistic delivery occurs only with v2's artificial transfers or ice replacement | Limit the claim to map preparation. Do not enable it in the evolving model. |

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
