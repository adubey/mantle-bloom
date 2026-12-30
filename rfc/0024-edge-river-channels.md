# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Accept G0 diagnosis and the reporting-only Phase 1.
The immediate question is which outlet the solver used and how tightly
it bounds the release time. Reporting must preserve the simulation. The [reporting contract](#reporting-contract)
and [three release checks](#reporting-release) define that decision.

**All physical changes remain provisional.** Stages 1a–4 are experiments
and decision criteria. Proceed to each only after publishing the relevant
results and recording the owner's decision. A failed experiment leaves the
last passing behavior in place. See the [sequence](#delivery-sequence).
[River shape, coasts and sediment](0024/refinements.md) stay in this RFC as
independent follow-ups.

[Issue map](#work-carried-forward) · [Evidence](#what-the-experiments-say) ·
[Diagnosis](0024/diagnosis.md) · [Design](#design) ·
[Acceptance](#acceptance-criteria)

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

These nine issues move here. Closing their individual discussions records consolidation.
At acceptance mark the RFC and index **Accepted (G0 and Phase 1 only)**
and put each unresolved row on the tracker. If the proposal is withdrawn
or a stage stops, reopen each affected source issue with the outstanding
question and evidence unless another open issue already owns that work.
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

| Stage | Decision after the relevant G0 diagnosis | Required checks before release |
|---|---|---|
| **Phase 1. Minimum Viable Solution (MVS)** | Report committed transfers, time bounds and rates where resolved | G1 reporting and G7 parity |
| 1a. Delivery | Compare native two-pass timing with interleaving only if needed. Limit surge to active spill time | Entry screen, G1 delivery, G2 paired and ice, G7 timing |
| 1b. Speed experiment | Compare storage-dependent travel times to 1a | G1 nonlinear, G2 paired, G7 timing |
| 1c. Erosion forcing | Test removing the erosion surge independently of timing | G0 factorial, G1, G2 paired, G7 timing |
| 2. Fixed outlets | Compare C and D on a frozen Earth | G1, G2 paired, G5, G7 fixed |
| 3a. Persistence | Carry imported outlets through motion, burial and retirement without managed incision | Budget prerequisite, G1, G2 live balances, G5, G6, G7 |
| 3b. Incision | Allow powered cuts only after the G0 power screen and surge decision | All 3a checks plus G2 cutting |
| 4. Generated planets | Test persistence first, then only eligible additions | G1–G4, G6, G7 |

The budget prerequisite is **Reconcile the #1285 live rock residual**.
At acceptance open and assign this separate issue to the G0 budget investigation
and link it from the tracker. Require the [audit](0024/diagnosis.md#control-validity)
before 3a. A passing audit closes the question without a repair. Stage 1a
requires the [benefit and feasibility screen](0024/diagnosis.md#entry-to-stage-1a).
Stage 1b is optional. Stages 2 and 3a can use 1a only after G7 passes
with the actual surge included. Stage 3b requires 1c to pass on managed
paths. Stage 4 may stop at persistence. Generation and initial fill
stay unchanged through Stage 3. Record proceed, stop or revise separately
for every row. Later stages retain all applicable invariants.

### G0. Diagnosis before implementation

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

**Schedules and cohorts.** Unless specified otherwise, every stepped comparison below covers
1 Myr in 100 × 10 kyr and 10 × 100 kyr steps. Compare at common ages from 100 kyr onward.
Also report step one, the mean at 260–300 kyr on the fine schedule and the 300 kyr endpoint on
both. Start with seeds 910211954, 447276134, 997271774 and 649658380 from [#1279](https://github.com/adubey/mantle-bloom/issues/1279), plus 24001,
24002 and 24003. Use terrain density 4, cratons first, synthetic relief,
glacier march and rift lines on, `contact_drag_multiplier=0.5` and Earth
parameters. For matched schedules override the shipped 1,000 yr lake
setting with 50 yr to isolate outer-step sensitivity. Pin `lake_step_years=50`, `lake_stop_mode="resolve"`,
`glacier_step_years=250`, `glacier_stop_mode="resolve"`,
`keep_land_off_poles=False`, `climate_density=4` and `ocean_nside=16`.
Record resolved settings after generation and load. Keep density 2 runs
identical except for terrain spacing. Replay one 10 and one 100 kyr
development interval per seed in exhaust mode for each solver separately
to quantify settling error and runtime. Never mix stop modes within a pair.
For the production comparison enable `slab_memory`, `slab_pull_enabled`,
`slab_couplings_enabled` and `slab_flow_enabled` with `slab_f_seed=0.20` and
`mantle_flow_multiplier=0`. Verify Stage 3 slabs initialized and the startup guard
passes. Report a missing driver as invalid. Reproduce the historical 4× random
mantle run only as a separate control with those four flags off and zero seeding.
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
| [Startup and reversals](0024/diagnosis.md#startup-and-reversals) | Trace the accepted lake solve, ice, mask and reload. Correct the first failing handoff. Require a reproducible timing defect before 1a and the [surge comparison](0024/diagnosis.md#timing-and-surge) before 1c. |
| [Geometry and receivers](0024/diagnosis.md#geometry-and-receivers) | Compare C and D at fixed receivers, then vary receivers alone. Prefer D among G5 development passes if it preserves as many destinations and ≥85% of C's area benefit. Reserve disjoint uninspected drainage basins for G5. |
| [Regrowth and terrain](0024/diagnosis.md#regrowth-and-terrain-provenance) | Separate runoff, pass closure and newly created pits. Only test gradual cutting where existing outlets fail to progress under positive supply. |

### Phase 1. Minimum Viable Solution (MVS)

#### Reporting contract

Observe the native solver at each route choice. Report **what moved,
who owned it, and what the clock can establish**. Keep the log opt-in
and private to each temperature trial. Emit only the accepted trial.
Preserve the existing trace, caches, solver calls and save formats.

| Field | Rule |
|---|---|
| Key | Outer call, accepted solve, slice, pass, sequence. Give boundary actions their own phase. Link holds and resolutions by ID. |
| Debit | Actual sending body at the handoff or original storage cell. A contributing leaf is optional. |
| Route | Selected outlet owner, near node and target from the same lookup, including any escalation. Record the actual receiving leaf, reach input, ocean cell or unresolved sink separately. |
| Crossing | Directed cell pair only for a verified hydraulic interface. Distinguish no crossing from an unresolved path. |
| Mechanism | Rim spill, floor drain, tier cap, ice-only cap, round-off, cycle break, glacier displacement, orphan or mask change. Preserve the originating mechanism through holds. |
| Disposition | Pending or deferred credit, hold, release, export, or reclassification. Record m³, time bounds and the native posting, if any. |

**Identity.** Key cells by stable plate and cell IDs and bodies by
their sorted member leaf keys plus topology epoch. Store local indices
for reconciliation. Capture the sender at each deposit into
`cycle_surplus`, even if native code aggregates on one receiving leaf.
Carry its identity through release or escalation. `trace_source` can
be the first enumerated leaf of a pooled sender. Keep that representative
only for legacy parity. Unless independent shares exist, leave the pooled
contribution by leaf unknown. Never pair a child's rim with a parent target.

Record an actual crossing only when the routing owner, adjacent near/far
pair and active spill agree at that transfer. Require positive physical
overflow at the actual rim level. A missing or invalid final index
cannot establish a crossing. A floor bypass alone, cap
disposal, cycle break, reclassification or export at or below
`_SPILL_FLOOR_M3` earns no crossing or work. A later physical spill needs
its own evidence. An external write targeting a sibling is still a native
export. Preserve the route even when no physical edge exists.

**Reconciliation.** Follow each posting once, including intermediate hops
through an already full receiver. Use the lake solver ledger before river
routing, with separate totals for the following accounts.

- For each export use `native_overflow_node` equal to the actual array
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

Independently balance each body over its lifetime. Opening storage plus
supply and credits minus debits and net evaporative and sublimation losses
must equal closing storage. Use actual changes in charged losses on
repeated passes. At splits and merges carry the same cell stocks across
the boundary without inventing a spill. Balance pending, deferred and
held volumes as separate temporary owners. Match each sending debit
to one credit or closing balance, including any held amount rerouted
more than once. Require empty transit accounts after successful settlement.

**Clock.** Record the actual parent slice bounds in seconds on every
pass. Zero input time on later flush passes prevents duplicate forcing.
It does not date a spill. A settled remainder is one interval of its
actual length. Only out-of-slice boundary actions such as opening
displacement have a timestamp and volume alone.

Report a full-slice mean active rate only if the body starts at the cap,
keeps the same cap, membership and outlet, and has demonstrably positive
continuous net supply throughout. Require uniform full-slice sources
or upstream flows with the same proof, with no unresolved pending
volume. Otherwise report volume and bounds, labeling volume divided by
slice duration **slice mean, onset unknown**. Never substitute that mean
for a measured peak or arrival time. Keep inferred times in the offline
prototype only.

### Provisional experiments

#### G1. Release volumes and the two clocks

**Stage 1a.** The [water handoff](0024/water.md) defines execution order,
accounts, source audits, closed sinks and event consumers. From here on
G1 describes physical routing. Use the simplest passing prototype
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
Use (I − E₋)/(E₊ − E₋) of the incremental wet-area loss, sharing
coincident jumps proportionally. This effective exposure for withdrawals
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

**Travel times in 1a.** The first native pass uses runoff and melt.
The second uses `runoff_q_m3_s + overflow_q_m3_s` averaged over the call.
Preserve the steady reference. Use actual concurrent inflow I(t) including
upstream delivery after losses. Use active duration for uniform spills.
For the speed reference R,
use a running mean with response time T = 86,400 s. For t seconds
from the opening use

    R(t) = R₀ exp(−t/T) + ∫₀ᵗ I(u) exp(−(t−u)/T) du / T
    τ(t) = clip(L/(0.19 R(t)^0.29), 1 s, 1 yr)

At zero use the upper bound. A pulse of V m³ adds V once to stock
and V/T to R. A steady input approaches R = I over time, so startup
is slower than with an instantaneous rate. Save R across calls and
reload. Start new empty paths at zero. Initialize inherited stock S
without a reference at S/T. This memory is a design assumption.

For steady 1,000 m³/s on 60 km require equilibrium τ ≈ 11.83 h and
S ≈ 0.0426 km³. Compare cessation with residual rates tending to zero
and smooth tapers tending to shutoff. Require one-day cumulative delivery
and W within 1% of shutoff for 10⁻⁶ m³/s and a one-minute taper, hourly,
daily and on reload. On the same dry reach shorten a uniform 1 km³
release from 1 h to 10 min to 1 min. Require convergence to a pulse
(R immediately after injection ≈11,574 m³/s) and agreement within 1%
in R at release end against the pulse at that time for the shortest
release. Require its one-day cumulative delivery and W within 1% too. Repeat across a save boundary.

On recession R decays even as the reach drains. Between clips at zero
input the exact remaining fraction is

    S(t)/S₀ = exp(−T (1 − exp(−0.29 t/T))/(0.29 τ₀))

Split at both clips. A constant-τ exponential applies only where τ is
constant. Exercise 10⁵ m³ pulses on 60, 125 and 250 km paths at T = 12,
24 and 48 h. Report remaining stock at the one-year travel-time clip,
arrival and W against refined integration. At T = 24 h expect about 38%,
63% and 80% still stored respectively. These tails are a risk to assess
against observed delivery, even if the integrator is accurate. Apply G1 to each case and
defer adoption if sensitivity changes the entry verdict.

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

**Stage 1b only.** Replace the prescribed reference of 1a with a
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

**Shared routing contract.** Solve dS/dt = I(t) − Q(S) with Q = S/τ in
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

**Work and timing.** The physical output `discharge_m3_s` remains
delivered volume divided by elapsed seconds. Integrate W = ∫√Q dt for
each reach after losses and at each actual spill edge before downstream
loss. At constant slope and exposure the equivalent square-root forcing
is (W/Δ)². With Q in m³/s and time in seconds W has units m³ᐟ² s¹ᐟ².
W is an integrated erosion forcing. It has no energy or water balance.
Dividing by elapsed seconds and squaring recovers an equivalent m³/s
for the square-root term only. Pass that discharge directly to
`stream_power_demand_m`. Its internal conversion to equivalent m/yr
uses the reference area. Apply elapsed Myr once. R3 uses actual flow in m³/yr. For an isolated lossless fixed-τ pulse the exact integral is
2√(Vτ)(1 − exp(−Δ/(2τ))). Integrate coincident flows together and changing
factors along the trajectory. See [erosion, deposition and geology](0024/water.md#downstream-consumers)
for the separate synthetic surge and non-square-root responses.

### Stage 2. Fixed outlets

#### One outlet and a connected path

All elevations are metres in the terrain datum. For a mutual neighbor pair use
B = max(pᵢ,pⱼ) from native passages, then min(B,F) for an accepted crossing F,
then the maximum with any glacier surface on either side. Use sea level as a
separate boundary head in the same datum. Never add a sea-level shift to F.
Require finite heights and membership in **both** directed neighbor lists for
a new cut. Fill both array entries identically, including padded duplicates.
Retain native treatment on one-sided links and report the lost opportunities.
For example, passages 140 and 150 m, floor 120 m and ice surface 165 m give
a pass of 165 m. Retreat restores 120 m. At a sea head of 125 m the outlet
still needs at least 125 m of upstream head for seaward flow.
For D lower each mapped node passage once, then take the higher adjacent
passage. Test every incident side against the same connectivity constraints as C.

**Which sill controls?** A connected line alone is insufficient. From the wet
source to a receiving pool or the sea, minimize the **maximum** encountered pass
over admissible paths. Include the receiving head for flow direction. Use a
priority flood from actual inlet or pool seeds with search cost
max(cost so far, next pass), keeping predecessor edges and a stable key tie-break.
Do this before collapsing downhill catchments. The current Rust hierarchy
unions each catchment first and then looks only at its boundary. For affected
components replace that shortcut with a pass-ordered flood across interior
edges too. Merge only inundated components that connect at that height, and
retain the actual limiting edge even when it lies inside an old catchment.
If a candidate cannot supply such a route, reject that cut and recompute.
Recheck after infill, motion, ice change or a change in receiving head.
The ordinary receiver graph still descends strictly as in [#1265](https://github.com/adubey/mantle-bloom/issues/1265).
Only a lake transfer can reverse over a symmetric pass, and only from higher
water head to lower. At equality pool connected bodies or stop transfer.
Verify acyclicity after collapsing pools and adding spills, before accumulation.
Reject cyclic proposals even when a control fallback succeeds.

**One storage hierarchy.** Retain the native downhill roots as catchment
labels and potential pool seeds. Sort interior and boundary passes together
in a separate connectivity sweep. A transit vertex adds a connection, never
a leaf just because it is visited. Create storage leaves only for actual
depressions with positive connected capacity. Attach ordinary uphill
members to their seed with the minimum access level required to wet them.
At each wet union create a parent at the connecting height. Set child
`max_depth` and parent `min_depth` to that height in the common datum.
Use the leaf floor for leaf `min_depth`, the limiting exit for an open
root and no maximum for a closed root. Cache limiting edges separately
from outlet targets. Never duplicate shared member area.

For a non-leaf transit cell of area A with mean-depth curve D(h) and
access a, truncate its subcell topography from below at a. Use
A max(0, D(h) − D(a)), zero wet area through a and the derivative
above a. This approximation excludes hidden low pockets on transit
slopes. Preserve the full curve for actual depression seeds. Reconcile
any prior displaced water by the capacity rule. Use the same continuous
sum for saddle volumes in `_active_bodies`, bracketed level inversion,
single-level depth write-back, evaporation and wet fractions. Test cell
1 at 140 ±20 m with access 130 m. Exclude 1.25 m mean depth at contact.
Expect zero there from either side and 1.5625 m mean depth at 135 m.
Round-trip volume through the inverse across both thresholds. At 130 m
the right wet fraction jumps to 0.25. With total loss rates of 2 and
6 m³/s on the two sides and supply 3 m³/s require a pinned level, 3 m³/s
loss and zero spill. Change supply to 1 then 7 to test departure on each
side from contact. Repeat with zero relief, split steps and reload.

Keep `root.members` equal to the union of complete downhill catchments,
including transit cells. For groundwater set `root.outlet_target_idx`
to the first external node on the escape path whose downhill flow
cannot return. Preserve chained bypass, the `reach_km` limit and local
retention on closed roots. Keep the hydraulic edge and route separate.
Pass the same forest to `_acyclic_spill_outlets`, the temperature solver
and `groundwater_emergence`. Test a monotone slope without singleton
lakes, nested pits and both sides of a groundwater divide against the
independent oracle.

For centers 100, 140, 180, 150 m, then ocean, with passes 130, 125, 110,
105 m, prescribe 2 → 1 → 0 and 3 → sea on the surface. Members {0,1,2}
bypass to 3 absent a distance limit. The 110 m boundary cannot drain the
source at 110 m. Require 130 m and attribute work to 0 → 1. Raise the
second pass to 135 m and require control to switch to 1 → 2 with
unchanged groundwater target.

**How water traverses the path.** Keep `downhill_target` for hillslope
catchment assignment. Materialize a separate directed chain of reach
records for each active spill path. Never write the first hop alone into
the ordinary receiver array. In the example route overflow through
0 → 1 → 2 → 3 → sea, even where surface runoff drains 1 → 0. Each channel
record has its own share of storage and timed flow. At a dry intermediate
cell leave local rain and hillslope tributaries on native slopes. Only an
explicitly connected channel tributary joins the chain. At a wetted pool
stop the chain, credit that pool and re-evaluate its exit. Do not issue
an ordinary outflow for the same lake volume. Validate the combined graph
using distinct channel and surface vertices. Test a local tracer returning
to 0, a channel tracer reaching the sea, transit losses, work at 1 and 2,
and absence of a two-node loop. On deactivation drain residual in-transit
stock on the retained chain. If severed, hand it to the local water ledger
once with its loss share and no artificial work. Include these records in
remaps, reload and the stock audit.

Replace the drawn hop on managed paths with the verified chain.
Invalidate `_spill_path_cache` on any geometry or route change. Keep
`_spill_path` and `_spill_path_ceiling` for legacy display only.
Share pass heights and the reconstructed
path with the hierarchy, inspectors, spill search, generation fill, breach
search and optional rerouting. Keep the climb search for estimating rock
cost separate from hydraulic reachability. On a verified route charge only
remaining positive climb above entry height. A fully open path costs no cut.

**Capacity.** At the controlling level h integrate area × mean depth from
`CellHypsometry` over connected members, excluding glacier-covered storage.
For new cuts replace the floor test (`max_depth ≤ floor_elevation + 10⁻⁹ m`, where the leaf floor
is the minimum member elevation) in `_mark_floor_drains`
and supply routing. Bypass a pit only when connected storage at h is zero
to volume tolerance. A proposed lower drain needs the same connected-path
proof and a new capacity calculation. At center 100 m with ±20 m relief,
h = 100 m still holds 5 m mean depth at 50% wet area. Test h = 99.99, 100
and 100.01 m against the storage curve. Release only opening excess above
capacity. Later runoff must fill any remaining space before it can spill.

When two rivers cross a cell without joining, require evidence of a connected
path from each entry to its own exit. Probe a sparse list of paired ports as
in Earth v2 only if neither simple option preserves those paths. Conserve
each upstream stream's destination and assign local runoff once. Contract
only paths without intervening storage or branches. If the native graph
would have to mix distinct streams, disable those imports pending a separate
decision. A display projection cannot decide physical connectivity.

### Stage 3. Moving outlets

**3a** preserves geometry through motion and burial. Test that benefit
alone. **3b** adds incision only when [G0 estimates enough power](0024/diagnosis.md#power-screen)
and the budget and erosion-forcing decisions have passed.

#### G2. What moves a floor

**Path and owner.** The native route can jump from a sink straight to
`outlet_target_idx`. Its flow at `outlet_node_idx` can omit the spill. Use
G1's time-stamped volume on the actual controlling edge, including physical
lake-to-lake spills. Exclude bookkeeping merges, mask transfers, cap dumps
and flushes from incision. A transfer into another lake earns no second
river input. Follow downstream reaches only where they actually carry water.

For C store the absolute floor F, with one controlling bank per crossing.
For D store one absolute bed per affected node and select the higher
effective passage on the controlling pair. A native side that controls a
mapped edge must acquire its own record before earning any new relief. In either case select the higher reference bank for C
or controlling node for D, breaking ties by stable cell key. Lock that owner
through each segment, splitting when control switches. Read cover, strength,
available rock and local deposition there. Never charge both endpoints or
give several edges the same `applied_river`. Aggregate flows sharing a physical
cut before computing demand. If distinct cuts compete in one column, scale
requests together by the remaining volume and preserve each accepted share.

#### Incision calibration

Use `stream_power_demand_m` at actual Q to define the native bare
rate R_native. Test two interpretations consistently on G2 and
[R3](0024/refinements.md#r3-sediment-and-valley-fill) before caps.

- Local vertical rate R = R_native.
- Reference volume per unit length R = R_native W₀/w with W₀ = 62.5 km
  (reference area divided by reference length) and w the active strip
  width, wₛ on ordinary sediment corridors. Never use actual cell area
  to amplify the rate. An unclipped half-link then removes R_native W₀ L/2
  per unit time, regardless of width.

Use the [power screen](0024/diagnosis.md#power-screen) to resolve the
choice. Report both depths and volumes. For slope use max(0, F − b)/ℓ,
where b is the higher of connected downstream bed and receiving water
head including sea level. Measure ℓ along the path between those two
elevation samples. To a receiving center use half the center link L
from C's interface and the full L from D's upstream center. Test equal
physical gradients and sensitivity to mapped versus approximate distances.
Require positive hydraulic drop and throughflow.
Exclude drowned and glacier-covered beds. Apply local cover erodibility,
substrate strength and channel boost once. Use current local relief d for
managed depth and boost. Use the existing width history for display and
the existing native depth for ordinary paths. Keep the 5 m preference on
native routing only. Never convert a mean thickness back into extra power.

At fixed Q, strength, exposure, boost and base, write the resulting rate
as K(F − b)/ℓ with K in m/Myr. Over Δ Myr integrate the head exactly.

    X = (F − b) × (1 − exp(−K Δ/ℓ))
    P = min(available land area, w L/2)
    removed volume = P X
    mean column debit = P X/A

A is column area. With varying inputs integrate the changing rate and
split at binding limits. Test a full versus partitioned e-folding time
(63.21% of initial drop) and convergence to this solution for frozen
coefficients. Compare instantaneous rates on the same physical slope
across densities. Compare integrated cuts on the same physical reach
partition with the downstream head profile held consistent. Comparing
isolated steps with different base distances would change the physics.

The strip represents only the half of a center-to-center link on the
controlling bank, from the owner's center to the shared interface. The
receiving half has no second sill debit. This symmetric half-length is a
geometric approximation. Compare against mapped interface distances and
a full-length sensitivity case. R3 covers the full reach for transport.

Use a fixed 100 m active strip initially, independent of mesh and elapsed
time. The model's `channel_width` integrates growth over geological history
and has no established mapping to the instantaneous area being excavated.
Fixing the strip isolates that assumption. Test 50 and 200 m without tuning.
At A = 4,000 km² and L = 60 km, P = 3 km². A 3 m cut removes 9 million
m³ or 2.25 mm of cell mean. Doubling w doubles the uncapped local-law debit.
Under reference scaling it halves the cut at fixed initial slope for an
infinitesimal interval. If G3 or G4 changes verdict, report width dependence and
defer rollout. Reject the former A/P amplification of vertical rate.

Test two adjacent notches with equal bed and receiving head F = b.
Require zero cut there even with flow. Lower the terminal head, make
the receiving sill limiting and require work only on that downstream
drop. Once it falls below the upstream sill, recompute both slopes,
ownership and flow at the switch. Match each new debit to its own bank,
including the half-link and full-link cases. A closing global ledger
alone cannot detect a swap.

The [material contract](0024/material.md) specifies opening translation
before the water solve, half-reach cover and tag ownership, settlement,
ice reservations, coupled capacity changes and local retries. Channel
sediment follows the same directed vertices as its water, even when
native surface flow points back to the source.

#### Crossing identity and motion

Store a new sparse world table keyed by both ordered (int64 plate ID, int64
cell key) endpoints, with float64 floor, int32 path ID and direction hint.
D uses a single endpoint. Missing records convey absence. Resolve in batches
against sorted plate keys and check mutual adjacency each rebuild. A lattice
address can be reused. Remove incident entries **before** deletion or key reuse
through a common topology hook, including later growth in the same step.

- Translate both ends only for explicit one-to-one split mappings. Refinement
  retains a link only if the stored path uniquely identifies the crossing
  children. Without that information invalidate. On coarsening drop internal
  links, ambiguous continuations and conflicting duplicates.
- `quad_merge.merge` remaps many-to-many. Invalidate all links touching
  absorbed cells and altered survivor cells. Never infer a successor by
  averaging keys or taking the deepest donor. Recompute from surviving evidence.
- In `_open_rift` invalidate inserted and reworked cells, including
  stretch donors with unchanged keys, before any replacement or thinning.
  Return partitions to their parents before remapping inventories.
- Invalidate on retreat, interior carving, defragmentation, removal and any
  source or receiver affected by fault shear, even when keys are unchanged.
  New crust starts empty. Preserve water and tracer inventories using their
  own remappers. Test delete/recreate at the same key in a single call.

Log each reason. Rebuilt records start a new cohort and cannot rescue a
lost original. Include the loss of mutual adjacency and invalidation cost
in performance and survival measurements.

### Stage 4. Generated planets

#### G3–G4. Where generated channels come from

Use paired draws and actual controlling edges. The historical 0.07 m/Myr
was a lowest-rim proxy. If interpreted as local vertical lowering, the new
3 km² strip on a 4,000 km² column implies 0.0000525 m/Myr cell mean.
The reference-volume reading gives 43.75 m/Myr locally at w = 100 m,
or 0.0328125 m/Myr mean. Concentrating an entire cell's removal here
would give 93 m/Myr locally. Reject that grid-dependent conversion.
A 300 m/Myr local ceiling corresponds
to 0.225 m/Myr mean. Report both units. A ceiling cannot supply missing
power. If measured demand is too small, accept the negative result.

1. **Persistence (G3 control experiment).** Carry verified existing notches
   forward without extra work. Record how often they reach a controlling rim
   and compare with shipped fill and native geometry under the same passing
   water and surge settings in both arms. Also report the unmodified upstream
   baseline separately. Hold all earlier-stage choices fixed in comparisons.
2. **Gradual incision (G4a).** First use the G2 slope along the connected
   outlet and its volume-limited stream power. Compare against the same
   geometry with the old slope. In a second arm apply the inherited carve
   rates only as an additional ceiling on that power-limited cut. Spend time
   first on remaining loose cover, then on bedrock according to strength.
   Allow incremental cuts even when the whole route fails the old single-step
   cost test, only while the controlling sill spills. Never bank unused time.
   A sustained 300 m/Myr ceiling permits at most 3 m in 10 kyr and 30 m in
   100 kyr given sufficient water power and material. A dry interval permits
   zero. Verify weaker flow cuts less with caps inactive. Stop each trial at
   the next change of controlling pass. Repeated lowering cannot bypass G2.
3. **Initial channels (G4b).** Add a pre-fill pass to the selected gradual
   arm. Use 1 Myr of synthetic history as an upper bound. On a positive
   full-lake balance, use only estimated surplus at the actual connected
   outlet. Require a continuous path to a lower receiver. Apply G2's volume
   and placement rules to the initial columns before seeding the baseline.
   Recompute fill, relief and routes. Report initial rock transfers and new
   initial fill separately. No water or elapsed world age carries over from
   this construction. Retain ordinary fill where no route is verified.

**Same land within each pair.** Use the last 100 kyr of each schedule.
Select the control footprint of lake bodies with actual hydraulic sill
transfer in that window, excluding cap, orphan and bookkeeping events.
Project both arms to the same equal-area grid using area overlaps and
matched physical coordinates at 1 Myr. Weight each cell by wet fraction
including lake ice and excluding ocean. Also track converted land separately
so drowning cannot score as drainage. On that footprint let C and T be
control and trial wet area at the endpoint, counting newly drowned former
wet land as still wet. Outside it let P be the integral of positive local
trial-minus-control wet area. To prevent apparent gains from water hidden
in the retained inventory, mark cells owning new retained surplus as fully
wet until that surplus is resolved. The net reduction is (C − T − P)/C. Zero C
is inconclusive. Freeze the footprint separately for each schedule, report
its overlap and repeat on the intersection for sensitivity. Report totals,
water-equivalent volume, size, aridity, destinations and new wet area for
all basins. Do not equate spilling with being spurious.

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
record. With three more float64 fields for area, cover and tag, 20,000
records need about 1.44 MB before indexing. Add 8 N bytes each for a dense
loss share, retained inventory and reference if dense. Add sparse
lake-origin tuples (two int64 IDs and float64 volume, 24 bytes each)
and retained footprint keys. Budget another 16 bytes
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
| Speed averaging time T = 1 day | Design choice in 1a | `events`, 12 and 48 h, compare arrival and storage |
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
| Phase 1 observations | `hydroclimate/lakes.py` in `solve_lakes_prognostic`, `_receive_displaced_opening_water`, `_export_orphaned_storage`, `_empty_lake_solve_result`, `_settle_prognostic_slice`, `_advance_prognostic_body`, `_release_broken_cycles`, `_deliver_surplus_to_owner`, `_reroute_final_surplus`, `_export_final_surplus` and `_export_at_node`. Emit after `_solve_lakes_self_consistent_temp`. | `test_lakes.py`, `test_hydrology_world.py` |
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

## Acceptance criteria

### Reporting release

These three checks govern Phase 1. They have not run. Reporting can
establish a time bound even if the native solve cannot resolve onset.

- [ ] **G0 — coverage.** Publish the [startup comparisons](0024/diagnosis.md#startup-and-reversals),
      replay settings, failures or negative results and trace overhead.
      By schedule and mechanism report volumes, unknown outlet and
      recipient fractions, resolved-duration fraction and volume-weighted
      p50, p95 and maximum bound width in seconds and as a fraction of
      the call. Exclude boundary actions from duration statistics. Show
      zero-volume groups as empty. Require bounds and an explicit
      disposition for every transfer. Any unknown on an independently
      identifiable outlet or recipient fails. Unresolved cases cannot
      support hydraulic or timing claims. Insufficient coverage under
      the [timing test](0024/diagnosis.md#entry-to-stage-1a) stops 1a.
- [ ] **G1 — reporting.** Require the [three accounts and body balances](#reporting-contract)
      to close (absolute error ≤10⁻⁹ × max(1 m³, gross
      throughput, opening stock) per balance). Require exact identity,
      correct time classification and zero missing or duplicate events
      against independent fixtures below. Reconcile per posting as well
      as in aggregate so a sub-floor event cannot disappear in tolerance.
- [ ] **G7 — parity.** Run the seven development seeds then frozen
      24101–24107 on both schedules and the G0 startup saves at their
      specified steps. Compare diagnostic off and on separately to the
      unmodified solver after each call and reload. Require identical
      physical fields, RNG state, inventories, cached outputs and legacy
      trace. Never serialize the log. Apply [cost limits](#fallback-ladder-cost-and-saves)
      with logging on, including emission. With logging off require no
      log allocation and median overhead within the largest absolute
      paired control-repeat difference on the same machine.

| Fixture | Required observation |
|---|---|
| Capped sibling pair at 1 and 4 slices | Extend `test_capped_pair_delivers_its_surplus_once_to_the_parent_outlet_owner` with a distinct parent rim. Each handoff exports once at that rim to node 4, totaling 10¹⁵ m³. No hydraulic child → 4 edge. Check sibling transfers separately. |
| Merged sender | Repeat with body 5 over cells 2 and 3 at −200 m above a −300 m saddle. Permute children. Require the same pooled sender, unknown leaf, parent outlet and volume even if the legacy representative changes. |
| Split during hold | Extend `test_capped_pair_surplus_returns_to_the_flush_when_the_capped_body_splits`. Match each hold to one unbooked release and deferred receipt. No extra native internal credit. |
| Glacier displacement | Move 6 m³ from cell 0 via 1 to lake cell 2 at opening. Require one reclassification, no crossing and zero internal or external posting. Repeat after a rejected trial. |
| Exceptional exports | Force a sub-floor amount, a capped cycle break, a valid closed-root sink and an invalid final index. Check mechanism, disposition, no physical crossing and indexed versus total volume separately. |
| Empty forest and ordinary orphans | Mix land and ocean origins. Check depth × area per origin, ocean subset, absent crossing, zero years, empty arrays and a second reconciliation. |
| Changing physical outlet | Prescribe two directed pairs in sequence. Recover both owners and crossings even when closing arrays show only the last. |
| Clock and retries | For 3,600 m³ sustained for one proven 1 h slice within 24 h recover 1 m³/s active and 1/24 m³/s outer mean. Repeat with unknown onset, a downstream pass 2 and a long settled remainder. Require parent bounds and slice means only where unresolved. Discard rejected trials. |

### Provisional physical gates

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
      retries, closed surplus, attribution and both loss classes. Require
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

      For powered cuts in 3b and Stage 4 include the changing-capacity, finite-strip, ice-load
      and exhaustion tests. Require local depth, placement and integrated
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
      in ≥6/7 worlds and median net reduction **minus frozen noise** ≥25%
      at 1 Myr on **each** of
      the 10 and 100 kyr schedules. Apply separately on development and reserved
      seeds. For powered arms on development repeat the frozen G3 and G4 decisions at 50 and
      200 m strip widths. Require both to agree with 100 m. Apply the [noise protocol](0024/diagnosis.md#noise-controls).
      Publish all seven differences and their maximum (nearest-rank p95)
      for G3, G4 and G7. Defer G3 at noise ≥25%. Report total area and closed-basin changes without a global quota.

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
      control perturbation (p95 absolute difference). If persistence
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

      For 1a, 1b and 1c compare each generated cohort with its matched
      control on each schedule. Use time means of the same ten 100 kyr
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
| The native and diagnostic totals agree but a known owner, transfer or parent interval is lost | Fail reporting. Repair the observation point and repeat the independent fixture. |
| Timing coverage is inadequate or a volume-only change improves the timing score | Withhold any timing conclusion and stop 1a pending a valid comparison. |
| The simpler node passage keeps destinations and meets the G0 comparison | Edge identity adds insufficient value. Use D for that scope. |
| Correcting the rim changes little at fixed forcing, but receiver choice moves whole basins | Reject a sill explanation there. Trace catchment assignment before changing incision. |
| New pits or rain explain regrowth while existing outlets remain open | Stop accumulating cuts as a general cure. Address the attributed writer or forcing. |
| Call-locked drops vanish when ice and masks are fixed, with the same spill chain | Reject one-hop-per-call propagation as the cause of those drops. Correct the state handoff. |
| Lowering a sill requires deleting sediment, or disconnected valleys must share water | Reject that mechanism. Keep the native result until there is a conservative connected alternative. |
| With caps inactive and equal duration, a trickle cuts as deeply as a flood, or changing width changes the implied rock debit without changing the ledger | Reject the gorge rule. Recheck the forcing integral and volume conversion before calibration. |
| Realistic delivery occurs only with v2's artificial transfers or ice replacement | Limit the claim to map preparation. Do not enable it in the evolving model. |

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
