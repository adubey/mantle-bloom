# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Authorize diagnosis and a first release that times water
delivery on the existing network. Require a separate recorded decision before
changing travel speeds, importing outlets, evolving a channel or altering generation.
A failed experiment leaves the last passing stage in place. The
[release table](#delivery-sequence) defines the limits of each decision.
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
Each row becomes a checklist item on the tracking issue, including any still-unanswered investigation.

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
  tied to calls. Today's outer mean loses timing even when volumes close.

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
| **Phase 1 (Stage 1). Minimum Viable Solution (MVS)** | Log and route timed releases with fixed travel times on native paths | G1 fixed, G2 paired accounting and ice, G7 timing |
| 1b. Travel speed experiment | Compare storage-dependent travel times to the passing MVS | G1 including nonlinear tests, G2 paired and G7 timing |
| 2. Fixed outlets | Compare C and D in offline Earth preparation with frozen terrain | G1, G2 paired regressions, G5, G7 fixed |
| 3. Moving outlets | Persist the selected representation and evolve it under actual incision | G1, G2, G5 on moving Earth, G6, G7 |
| 4. Generated planets | Compare persistence, gradual incision and initial channels against shipped fill | G1–G4, G6, G7 |

G0 uses disposable prototypes. Stage 1b is optional throughout. The timing
release keeps the native erosion law and changes its forcing only where a
release occurred. Neither Stage 1 nor Stage 2 introduces a new rock pathway. Stage 1 can ship even if all geometry tests fail.
Stage 2 exports no live cuts into a moving world. Stage 3 keeps generation unchanged.
Each later stage must retain the earlier invariants. Record a separate proceed, stop
or revise decision for each. A deferred refinement never blocks release of Stage 1.

### G0. Diagnosis before implementation

Run the three diagnosis strands separately. Use offline prototypes for geometry and
a read-only trace for timing and terrain. A strand can unblock its own implementation
after its findings are recorded. Moving outlets require all three. Reserve held-out
scores until the complete implementation is frozen.

Use a new `bin/debug/lake_river.py` with modes named in the protocol. First publish the inputs, controls,
commands, checksums, compact historical tables with source links and new results under `analysis/issue<N>/` for the gate issue. Use a
dedicated detached `origin/main` control, record its SHA, and run the same scorer on both
arms. Where the original save or scratch script is missing, reconstruct and label a new
baseline. Leave historical replication inconclusive until matched. No thresholds are fitted
to replacements. All gates start at **0 of 3 iterations** each. One change and cohort rerun
uses one iteration. Noise repeats are free. Review a failed or exhausted gate before another
change. Only the listed fallback decisions are pre-authorized upon acceptance.

**Schedules and cohorts.** Unless specified otherwise, every stepped comparison below covers
1 Myr in 100 × 10 kyr and 10 × 100 kyr steps. Compare at common ages from 100 kyr onward.
Also report step one, the mean at 260–300 kyr on the fine schedule and the 300 kyr endpoint on
both. Start with seeds 910211954, 447276134, 997271774 and 649658380 from [#1279](https://github.com/adubey/mantle-bloom/issues/1279), plus 24001,
24002 and 24003. Use density 4, cratons first, synthetic relief, 50 yr lake slices, glacier
march and rift lines on, `contact_drag_multiplier=0.5` and Earth parameters.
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
For stages 1, 1b, 2 and 3 reserve 24111–24117, 24121–24127, 24211–24217
and 24311–24317 respectively where generated fixtures apply. Freeze code, scorer,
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
| [Startup and reversals](0024/diagnosis.md#startup-and-reversals) | Trace the accepted lake solve, ice, mask and reload. Correct the first failing handoff. Require a reproducible timing defect before Stage 1. |
| [Geometry and receivers](0024/diagnosis.md#geometry-and-receivers) | Compare C and D at fixed receivers, then vary receivers alone. Prefer D among G5 development passes if it preserves as many destinations and ≥85% of C's area benefit. Reserve disjoint uninspected drainage basins for G5. |
| [Regrowth and terrain](0024/diagnosis.md#regrowth-and-terrain-provenance) | Separate runoff, pass closure and newly created pits. Only test gradual cutting where existing outlets fail to progress under positive supply. |

### Phase 1. Minimum Viable Solution (MVS)

#### G1. Release volumes and the two clocks

**Stage 1.** Keep native routes. Log source, controlling rim, receiver,
cause, start and end seconds, sequence and volume (m³) in the accepted solve.
Distinguish hydraulic spill, cap surplus, abandoned storage and ocean
reclassification. Each temperature trial starts from the same state. Only
the accepted trial contributes events, stocks or work.

Interleave lakes and reaches in upstream order within each affected drainage
component. Contract only connected pools at equal head. Credit a neighboring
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
spill, reversal, merger or outlet change. Require successive refinements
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

**Fixed travel times.** In the MVS use the existing bounded time from
a reference discharge computed by routing steady local runoff and melt
over the native background graph without transient lake or stored releases.
Use the same prescribed reference on matched fixed-forcing comparisons. Keep it fixed under
subdivision of unchanged forcing. Carry the background reference across
reload. In a dry reach this retains the one-year cap, a known speed limitation
to measure separately. For a prescribed constant travel time τ, pre-existing stock S,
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

**Stage 1b only.** Compare a storage-dependent outflow with Stage 1. The present zero-background
travel time saturates at one year even for a large pulse. Instead solve
S = Q τ(Q) for total instantaneous stock S in m³ and gross outflow Q in m³/s.
Use the current bounded τ = clip(L / (0.19 Q^0.29), 1 s, 1 yr), L in metres,
with Q(0) = 0. This product increases strictly with Q, including on both
constant-time branches. The velocity fit is for streams and small rivers
[[Raymond et al., 2012]](#ref-raymond2012). Using its inverse on a transient
flood is an extrapolation. The velocity fit has R² = 0.49. It supplies no
validated flood-speed limit for this application. At 60 km, 1 km³ gives initial
Q ≈ 85,200 m³/s, τ ≈ 3.26 h. With no inflow the unclipped branch gives
S(t)/S₀ = (1 + a t/τ₀)^(−1/a), a = 0.29/0.71, hence a half-time of
2.61 h. Split at either clip. These are numerical checks, not flood forecasts.

Exercise both time clips with synthetic lengths and stock just above and
below each breakpoint. Compare extrapolation with velocity frozen at its
100 and 1,000 m³/s values above those respective flows. These are sensitivity
bounds chosen for this experiment. Report time, volume and W affected by
each clip. Require improved median absolute log travel-time error versus
Stage 1 on independent observed flood arrival pairs with known path length,
with no increase in p90 error, under both speed bounds. Publish the input
series, alignment and uncertainty before selection. If such observations
are unavailable or conclusions differ, keep Stage 1.

**Shared routing contract.** Solve dS/dt = I(t) − Q(S) with Q = S/τ in
Stage 1. Use one trajectory for total stock including coincident pulses.
Persist one extensive full-loss share M of river volume S. Overflow and
melt enter M, runoff and legacy prior enter the complement. At each time with S > 0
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
or 32 consecutive halvings per affected component and outer step. Use the
[bounded fallback](#fallback-ladder-cost-and-saves) on exhaustion. Test half and double those numerical budgets
on development cases. No hourly loop across geological time is authorized.

**Hydrology to erosion.** Keep `discharge_m3_s` as delivered interval volume
divided by elapsed seconds. Add a transient integral W = ∫√Q(t) dt per physical
reach and active sill (Q after transit losses for the reach, actual crossing flux
for the sill). Within a segment of constant slope and exposure, pass
Q_eff = (W/Δ)² to the current square-root incision and width laws for that
duration. Sum segment demands before shared material limits. With varying slope
or channel boost integrate their product with √Q along the path. Never sum
square roots of coincident flows. For an isolated fixed-τ lossless pulse,
W = 2√(Vτ)(1 − exp(−Δ/(2τ))). Disable the legacy erosion-only surge on the
same resolved release. Use the same inputs in the optional river march or
disable that combination explicitly. A provisional trial never writes a cache,
advances climate, initializes stock again or charges the ledger.

Evaluate speed, river classification and deposition thresholds on the
resolved hydrograph before aggregating applied volumes and active time.
Integrate the actual speed law, including its Q^0.2 dependence. Keep the
outer mean for display. For geology pass time above its discharge threshold
and deposition during that time. Test short peaks that cross both thresholds
but have subthreshold means. Keep existing consumers unchanged on other paths.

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

For centers 100, 140, 180, 150 m, then ocean, with passes 130, 125, 110,
105 m, the 110 m boundary cannot drain the source at 110 m. Require 130 m
and attribute work to the first edge. Raise the second pass to 135 m and
require the controller to switch.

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

**Local depth first.** Use the vertical rate from `stream_power_demand_m`
at actual Q and slope max(0, F − b)/L. Here L is physical reach length,
and b is the higher of connected downstream bed and receiving water head,
including sea level. Require positive hydraulic drop and throughflow.
Exclude drowned and glacier-covered beds. Apply local cover erodibility,
substrate strength and channel boost once. Use current local relief d for
managed depth and boost. Use the existing width history for display and
the existing native depth for ordinary paths. Keep the 5 m preference on
native routing only. Never convert a mean thickness back into extra power.

At fixed Q, strength, exposure, boost and base, write the resulting rate
as K(F − b)/L with K in m/Myr. Over Δ Myr integrate the head exactly.

    X = (F − b) × (1 − exp(−K Δ/L))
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

Use a fixed 100 m active strip initially, independent of mesh and elapsed
time. The model's `channel_width` integrates growth over geological history
and has no established mapping to the instantaneous area being excavated.
Fixing the strip isolates that assumption. Test 50 and 200 m without tuning.
At A = 4,000 km² and L = 60 km, P = 3 km². A 3 m cut removes 9 million
m³ or 2.25 mm of cell mean. Doubling w doubles the debit at unchanged
uncapped cut. If G3 or G4 changes verdict, report width dependence and
defer rollout. Reject the former A/P amplification of vertical rate.

**Local material.** Partition the owner's surface into disjoint footprints
and remainder. Reserve a fixed area P at creation, reducing competing new
requests proportionally to fit. Freeze it until an actual area or ownership
change. Split initial cover and continental cover by area. Store each
footprint's area, remaining cover volume and continental share as subsets
of the owner's stocks. The background owns exactly the residual. A 3 km²
strip under 1 m of cover has only 3 million m³ available even when the
remaining 3,997 km² is still covered. Strip that stock first. At exhaustion
continue with the bedrock rate for time remaining. Verify two cuts versus
one continuous cut and reload, including a tagged cover and half the
requested substrate available.

Before common cell-wide `strip_cover` and `applied_scale`, exclude managed
river demand from native requests. Apply the center drop limit only to
native processes. Bound managed requests by connected drop, local material
and relief. Share remaining column headroom after glacier reservations
across all competing requests proportionally. Split at exhaustion and
recompute accepted amounts before posting. Debit the accepted river
volume once as P X/A in `applied_river`, with its provenance, and route
that volume once downstream beyond the sill via `water_routed_amount`.
Respect lake capture. Count it once in column removal. Exclude the managed
share from cell-wide `carved_m` growth and legacy passage discounts, even
after retirement. Disable duplicate notch writes and surge. A flat pit
with a lower connected bed must still admit a managed cut. Test no discount
on an untouched divide at matched means through incision and reload.

Uniform thinning, other withdrawals and consolidation draw proportionally
from the available stocks of each class. Spatially located removals draw
from the affected partition only. Carry tags with actual withdrawals.
On overlap-preserving remap transfer shares by physical overlap, shrinking
or expanding with the intersection. Cover on newly occupied area comes
from the local residual only. On owner change, deletion or uncertain
lineage return shares to the old column before its own remap, then reserve
on the new owner from its real inventory. Never transport cover merely
because the controlling bank changes. Audit clipping, resets, splits,
merges and every other parent writer. Check 0 ≤ tagged ≤ cover per
partition and exact reconciliation with both parent totals.

**Floor and fill.** Track F in the same datum as the bank Z. Use signed
pre-erosion displacement U, geomorphic column change g, rebound equal to
the terrain response to g minus g, and the actual change J in stored
ice-load deflection after elevation limits. Separate these writer deltas.
With X the local cut, Xᵢ independently booked local ice abrasion or scour,
and Y the local settled thickness on the strip, use

    F′ = F + U + rebound + J − X − Xᵢ + Y
    d′ = Z′ − F′

Z′ includes the full cell response once. Apply ice work only on its actual
path. Test equal vertical translation of bank and bed under ice loading and
unloading without erosion. With no rebound or uplift, Z = 150 m and F = 120 m,
dry bank loss of 5 m leaves F = 120 m. The 3 m strip cut above alone gives
Z′ = 149.99775 m and F′ = 117 m. Require X ≤ 10 m for b = 110 m.
With only 1 m of headroom at d = 1,999 m and P < A require X ≤ 1/(1 − P/A)
metres even with ample drop. Shorten requests before committing. Reject
imports outside 0 < d ≤ 2,000 m. Never lift a pre-existing drowned bed to b.

Use only final placement after redirection, including settled lake silt once.
A uniform blanket raises bank and floor equally. Instead allocate local
waterborne and lake deposits first to active depressions, leveling the
lowest strips first with ties shared by area. Add each allocation to local
cover with its actual tag. The area mean already rises by deposited volume/A.
For one strip of area P < A, a deposit V wholly on it reduces relief by
V(1/P − 1/A). A 30 m depression in the example closes at about 90.07 million m³
of settled material. Solve to
d′ = 0 with the moving mean and competing strips, retire filled records
and distribute excess uniformly. A strip spanning the whole column cannot
represent subcell relief. Use native column updates there. Test mixed silt,
redirected loads, uniform deposition and actual retirement. Retire invalid
records under motion without inventing a transfer.

**Water released by cutting.** While full, a lake with time-dependent
capacity C(t) spills at net supply minus dC/dt. At negative surplus stop
spilling and integrate free volume. Recompute C from connected hypsometry
including changing bed and area. Solve Q, work, cut and capacity together
on private copies with time refinement. Use the first continuous physical
solution from zero incremental cut. Treat ambiguous or nonconvergent
feedback as an exhausted solve. Debit declining storage during the segment,
including the final one. Never queue it as a cap flush. For a full 1,000 km²
lake with fixed area and bed, prescribe 1 m linear sill retreat over T
seconds. At constant net supply I require discharge I + 10⁹/T m³/s, extra
delivery of 1 km³ at the sill and work T√(I + 10⁹/T). Check both schedules,
including a change ending exactly at the outer boundary and a downstream
reach with finite travel time. If W uses seconds, convert the elapsed
factor to Myr once before evaluating the erosion coefficient.

**Scope of retries.** Inside `erosion.apply_erosion` advance glacier march
and unmanaged breaching once on the original interval. Freeze positions,
datum, ice, climate, unmanaged breach results and non-fluvial demands.
Reserve substrate and cover for glacier work once. Distribute recorded melt
and abrasion by event overlap, or uniformly by elapsed time for step totals.
Do not rerun a duration-thresholded breach on shorter trials. Keep global
marine spread, leveling and mass wasting outside the retry loop. Reserve
their competing stocks and apply final returned deposits at the outer
boundary, reconciling capacity and storage before commit.

Solve only connected components affected by active releases. Join components
that share water, material or placement capacity before solving. From a
private snapshot bracket changes of owner, binding limit, cover exhaustion,
spill, adjacency or competing outlet. Integrate smooth head changes within
the segment. Re-solve only affected lakes, reaches, local placement and
incision. Replay joined components from opening state on unexpected contact.
Use 64 restarts per component per outer interval, counting retries across
joins. Compare against full subdivision and require identical unrelated
basins when another component splits. Commit accepted results once, then
advance eustasy once.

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
Conversely concentrating 0.07 m/Myr of whole-column removal into that
strip would produce 93 m/Myr locally. Those assumptions differ by a
factor of 1,333. G2 tests the first. A 300 m/Myr local ceiling corresponds
to 0.225 m/Myr mean. Report both units. A ceiling cannot supply missing
power. If measured demand is too small, accept the negative result.

1. **Persistence (G3 control experiment).** Carry verified existing notches
   forward without extra work. Record how often they reach a controlling rim
   and compare with the unchanged shipped fill and native routing.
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
trial-minus-control wet area. The net reduction is (C − T − P)/C. Zero C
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
2. If motion or erosion fails, restrict geometry to verified fixed Earth
   preparation. Retire invalid records. If G4 fails, keep shipped fill.
   Record the failed scope even when a narrower stage succeeds.

**Bounded fallback during a run.** On solver exhaustion discard the
component's private trial. Retry once with fixed geometry, no managed
incision and the passing fixed-τ routing. If that solver itself exhausted,
roll back and use one native whole-interval water solve on the original
component with no active managed overlay. First hand any retained channel
stock to local native storage, preserving total volume and loss shares.
Apply only the native water result, suppress work on unresolved releases
and reconcile shares from actual transfers. If isolation cannot be proven,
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
Report offline import and generation separately. Disable an over-budget arm
pending redesign.

Four int64 keys, a float64 floor and two int32 fields cost 48 bytes per C
record. With three more float64 fields for area, cover and tag, 20,000
records need about 1.44 MB before indexing. Add 8 N bytes each for a dense
loss share and background reference if cached. Budget another 16 bytes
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
| Velocity 0.19 Q^0.29 m/s, Q in m³/s | [Raymond et al.](#ref-raymond2012), small rivers | `events`, optional 1b, cap velocity at Q = 100 and 1,000, test arrival error |
| τ bounds 1 s and 1 yr, 50 yr lake slices | Inherited numerical choices | `events`, exercise both clips, halve and double slices, require G1 |
| 4,096 subdivisions, 32 halvings, 64 restarts, 0.1% tail tolerance | Numerical design | `events`, half and double each, report convergence, fallback volume and runtime |
| Burn 10 m, line and outlet radii 20 and 30 km, dense import 10,000 km² | Import assumptions | `outlets`, half and double, score false transfers and G5 |
| 100 m strip, 2,000 m relief ceiling | Design width, inherited depth limit | `terrain`, 50 and 200 m width, halve depth limit and count binding cases |
| 5 m native preference, 1 Myr synthetic history, 100–300 and 1,000 m/Myr ceilings | Inherited settings and proposed history | `terrain`, half and double, opening time, G3 and G4 |
| Marine share 0.5, ±45 m band, nominal attack 400 m/Myr | Inherited coast calibration | `coast`, half and double within bounds, compare R2 opening and placement |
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
| Generation and cell provenance | `world.finish_generation`, `synthetic_relief.drain_land`, `basin_fill.fill_overflowing_basins`, `initial_terrain.initialize_river_channels`, `gaps.py`, `quad_tectonics._open_rift` | `test_basin_fill.py`, new writer trace |
| Crossings | New table and resolver, `hydroclimate/breaching.channel_passage_elevation`, `interface_pass_elevation`, `least_climb_to_ocean`, `breach_depressions`, `hydroclimate/hydrology._lake_interface_pass`, `_spill_path`, `hydroclimate/river_substeps.py`, `hydro_inspector.py` | `test_breaching.py`, `test_river_substeps.py`, new connected-valley fixtures |
| Catchment and water | `hydroclimate/hydrology.compute_hydrology`, `_solve_lakes_self_consistent_temp`, `hydroclimate/hydrology_routing._downhill_flow_target`, `_compute_flow_direction`, `route_river_reservoirs`, `hydroclimate/lakes.build_lake_hierarchy`, `_catchment_roots`, `_acyclic_spill_outlets`, `_export_orphaned_storage`, `solve_lakes_prognostic`, `hydroclimate/groundwater.py` | `test_hydrology_routing.py`, `test_hydrology_world.py`, `test_lakes.py`, Python/Rust parity via `hydroclimate/_routing_rust.py`, `hydroclimate/_lakes_rust.py`, `hydroclimate/_spill_path_rust.py` and `backend/rust/` |
| Ice, coast and sediment | `hydroclimate/ice_sheet.py`, `hydroclimate/glacier_erosion.abrasion_depth_m`, `hydroclimate/eustasy.update_sea_level`, `hydroclimate/erosion.apply_erosion`, `hydroclimate/river_incision.stream_power_demand_m`, `hydroclimate/mobile_cover.strip_cover`, `hydroclimate/geology.py` | `test_erosion.py`, `test_eustasy.py`, `test_glacier_rust.py` |
| Identity and saves | `world.py`, `surface_fields.py`, `sparse_quad_patch.py`, `quad_merge.py`, `quad_tectonics._retreat`, `_carve_interior`, `_open_rift`, `gaps.py`, `merge_split.py` (split, merge, defragmentation and defunct plates), `faults._apply_plate_fault_shear`, `persistence.py`, `npz_save.py` | `test_persistence.py`, new moving-boundary tests |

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
- Water flux and duration constrain incision. The conversion from mean removal
  to local relief is uncertain. Compare footprint widths and intermittent versus
  sustained spill before attributing regrowth to insufficient work.
- A fixed forcing experiment isolates routing. It cannot establish sustained capture
  in evolving climate. Separate precipitation, melt, outlet release and catchment
  change on the Mackenzie, Nile, Yellow, Yukon, Indus, Ob, Amur and Columbia with
  one forcing held fixed per comparison. Report sea-level drift and ice replacement
  separately. Do not tune a channel to absorb a rain bias.

## Acceptance criteria

Use the [stage table](#delivery-sequence). These are proposed checks. None
has run for this revision. Require each applicable test separately at each
schedule. A missing control, positive fixture or independent sample is
inconclusive. Use development data for selecting alternatives, then run the
frozen candidate on the reserved inputs once. Publish failures too.

- [ ] **G0 — evidence.** Before each stage publish its matched controls, budget
      audit, first-writer traces and unexplained residuals. Complete the four-save
      receiver × pass comparison, Earth alternatives, regrowth attribution, deep
      cell census, startup and ice history across the workstream. Record a decision
      per source issue. Implement only supported mechanisms.

- [ ] **G1 — water.** For each step and whole run, close each lake, river, land
      and ice ledger to 10⁻⁹ relative to max(1 m³, opening stock, gross inputs).
      Keep stricter existing checks. Cancel internal transfers. Require zero new
      cycles, stranded overflow, unowned settlement, unlocated ocean export or
      storage on ocean nodes. Test reverse spill, merge, split, cap, orphan, dry
      start, zero-time flush, boundary pulses and straddling finite releases.
      For one isolated pulse require delivery + loss + stock change = V to
      10⁻¹² relative. Compare single and two-reach fixed-τ delivery and single
      reach W with the analytic solutions. Require the MVS to reduce absolute
      spill-onset error against native routing in the 16.64 h fixture, with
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

      For Stages 3–4 include the changing-capacity, finite-strip, ice-load
      and exhaustion tests. Require local depth, placement and integrated
      work within 1% of the analytic or refined solution on each schedule.
      For each active cut reconcile P X to its unique accepted river volume,
      provenance and destination. Test internal and skipped rims, ownership
      changes, dry bank erosion, uplift, infill, competing demands and an
      untouched divide through reload. Require no cut below base or without
      work, positive lowering under sustained power, and less under a trickle
      with caps inactive. In the 49-year fill fixture at a binding 300 m/Myr
      ceiling and sufficient power allow only 0.3 mm of lowering, never 15 mm.
      With ice speed, thickness, rock and slope fixed, match control abrasion
      and scour to rounding. Require positive warm sliding abrasion, zero at
      zero sliding, delivered till, a surviving trough after retreat and the
      higher pass under a glacier dam. Report coupled differences by basin.

- [ ] **G3 — generated response.** Report persistence alone. For Stage 4 require
      the selected G4 arm to achieve positive **net** reduction (C − T − P)/C
      in ≥6/7 worlds and median net reduction ≥25% at 1 Myr on **each** of
      the 10 and 100 kyr schedules. Apply separately on development and reserved
      seeds. On development repeat the frozen G3 and G4 decisions at 50 and
      200 m strip widths. Require both to agree with 100 m. Use the G0
      perturbation test before scoring. Report total area and closed-basin changes without a global quota.

- [ ] **G4 — cause.** Compare G4a against persistence, then G4b against G4a.
      Require the chosen arm to pass G3 against shipped fill and reduce regrowth
      in lake share of land from 100 kyr to 1 Myr. For positive control growth
      require median paired (control growth − candidate growth)/control growth
      ≥50%. Elsewhere require no increase over control growth. If no control
      grows, keep generation unchanged. Apply to both cohorts and schedules
      separately. Raise no more land by fill and add no more fill volume than
      control. Prefer G4a alone when both pass.

- [ ] **G5 — Earth.** Apply identical rules to C and D versus paired burn-only
      control at 20 kyr (5 and 10 kyr steps) and 1 Myr (both common schedules).
      Require ≥10% reduction in fractional wet area outside reference polygons,
      exceeding the largest relative change across three identical control runs.
      Require no new false transfers between reference basins or false shared
      lake ownership. Check actual levels and transfers separately from wet-cell
      adjacency. Retain ≥80% of paired inside wet area in each wet control among
      Victoria, Tanganyika, Great Bear, Great Slave, Erie, Michigan, Huron,
      Superior, Ontario and Baikal. Report dry controls. Mask reserved
      drainage areas during selection. After freezing the candidate, trace
      a tagged unit of water from each reserved trunk point under fixed
      positive supply to terminal or closed storage. Use identical inputs,
      masks and observation horizon in both arms. At each scoring age trace
      for 100 years at 1 and 0.5 yr on a frozen copy with the closing
      forcing repeated. Count success only if more than half the tag reaches
      the mapped ocean outlet within one nominal spacing. Include losses,
      remaining stock and misplaced tags in the denominator. Require ≥90%
      correct destinations and no loss versus paired burn-only success count
      on each reserved run. Report unresolved subcell lakes separately.

      For the same 26 rivers score actual terminal discharge, with positive
      references and zero delivery counted as infinite multiplicative error.
      Require lower median max(Q/ref, ref/Q), no newly missed mouths, no fewer
      within a factor of two and at most one >1.5× worsening in this error.
      Name all regressions. Report standard and historical near-reach maxima
      separately. The old 6 million km² outside, 0.70 million km² inside,
      14/26 and 34,000 km³/yr are historical comparisons only.

- [ ] **G6 — motion.** Freeze opening endpoint pairs, class and area for
      both C and D, even when D stores just a node. Track continuous lineage
      for 1 Myr on both schedules. Require 100% on rigid fixtures. On the
      first three development and corresponding validation worlds require
      ≥95% retention by count and initial area in each class among intact
      pairs. Determine eligibility independently of record survival by replay
      of physical edits and mutual adjacency at every update. Any exclusion
      requires documented physical separation, deletion, shear, ambiguous
      remap or measured filling. Implementation invalidations and immediate
      replacements on intact pairs count as losses. Report all original
      pairs, turnover by cause and survival against the G0 ceiling. Empty
      strata require additional positive fixtures.

      At each physical turnover with surviving source, compare the first
      subsequent spill destination against an independent reconstruction
      on the new terrain. Require agreement on ≥95% by count and area.
      Also report changes from the original terminal, dry cases and lost
      sources. Require zero stale links or invented connections through
      refinement, coarsening, split, merge, shear, removal and key reuse.

- [ ] **G7 — schedules and cost.** All stages must pass the runtime, save,
      fallback, deterministic reload and legacy checks. With fixed forcing
      compare cumulative delivery and W over 1 Myr between schedules within
      5%. Include a 1 kyr spill entirely inside a 100 kyr step, repeating
      with 10 kyr steps and a 100 yr reference. Require both to match the
      reference within 5%. Include integrated lowering and rock transfer in
      these checks only when evolving outlets. Normalize differences by the
      larger magnitude, with two zeros agreeing exactly.

      For Stage 1 and 1b on each generated cohort and schedule compare
      with the corresponding control at 1 Myr. Require median absolute
      paired differences ≤5% in land area, p95 minus p5 land elevation and
      cumulative river erosion, ≤10% in wet lake area. Publish per-world
      differences and separate erosion on release paths. Investigate larger
      changes before proceeding. Stage 2 uses fixed tests and G5 only for
      physical response. From Stage 3 require the same direction of the
      relevant G5 or G3 improvement at both step sizes. In all coupled runs
      compare median lake area and integrated ocean export between schedules.
      Require each gap ≤ matched control gap plus largest normalized range
      over three repeats, capped at 25% for area and 5% for export.

**Refinement targets.** Track R1, R2 and R3 independently with the [companion tests](0024/refinements.md).
Publish a pass, failure or reason for deferral for each before closing the workstream.
Tighter Earth calibration is follow-up work.

## Falsification criteria

| Observation in the same diagnostics | Consequence |
|---|---|
| The simpler node passage keeps destinations and meets the G0 comparison | Edge identity adds insufficient value. Use D for that scope. |
| Correcting the rim changes little at fixed forcing, but receiver choice moves whole basins | Reject a sill explanation there. Trace catchment assignment before changing incision. |
| New pits or rain explain regrowth while existing outlets remain open | Stop accumulating cuts as a general cure. Address the attributed writer or forcing. |
| Call-locked drops vanish when ice and masks are fixed, with the same spill chain | Reject one-hop-per-call propagation as the cause of those drops. Correct the state handoff. |
| Lowering a sill requires deleting sediment, or disconnected valleys must share water | Reject that mechanism. Keep the native result until there is a conservative connected alternative. |
| With caps inactive, a trickle cuts as deeply as a flood, or changing width changes the implied rock debit without changing the ledger | Reject the gorge rule. Recheck the forcing integral and volume conversion before calibration. |
| Realistic delivery occurs only with v2's artificial transfers or ice replacement | Limit the claim to map preparation. Do not enable it in the evolving model. |

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
