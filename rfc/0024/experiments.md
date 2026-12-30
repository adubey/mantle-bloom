# RFC 0024 — Future experiments

**Nonbinding research plan.** The [current decision](../0024-edge-river-channels.md)
covers Phase 1 and a limited startup comparison. This appendix preserves
ideas for separate decisions. It authorizes no prototype, gate run or
model change. G0 denotes extended diagnosis and G1–G7 are prospective
physical checks. The P1 checks belong only to reporting.

[Options](#outlet-options) · [Sequence](#delivery-sequence) ·
[Timing](#provisional-experiments) · [Physical gates](#provisional-physical-gates) ·
[River shape, coasts and sediment](refinements.md)

## Outlet options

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

## Delivery sequence

| Stage | Scope | Required checks before release |
|---|---|---|
| 1a. Delivery | Compare slice means, timed inputs and interleaving at fixed speed. Limit surge to active spill time | Entry screen, G1 delivery, G2 paired and ice, G7 timing |
| 1b. Speed experiment | Compare storage-dependent travel times to 1a | G1 nonlinear, G2 paired, G7 timing |
| 1c. Erosion forcing | Test removing the erosion surge independently of timing | G0 factorial, G1, G2 paired, G7 timing |
| 2. Fixed outlets | Compare C and D on a frozen Earth | G1, G2 paired, G5, G7 fixed |
| 3a. Persistence | Carry imported outlets through motion, burial and retirement without managed incision | Budget prerequisite, G1, G2 live balances, G5, G6, G7 |
| 3b. Incision | Allow powered cuts only after the G0 power screen and surge decision | All 3a checks plus G2 cutting |
| 4. Generated planets | Test persistence first, then only eligible additions | G1–G4, G6, G7 |

The budget prerequisite is **Reconcile the #1285 live rock residual**.
If the owner approves that investigation, open and assign this separate issue to the G0 budget investigation
and link it from the tracker. Require the [audit](diagnosis.md#control-validity)
before 3a. A stalled audit defers both 3a and 3b and their dependent
experiments, leaving reporting and Stages 1–2 eligible. A passing audit closes the question without a repair. Stage 1a
requires the [benefit and feasibility screen](diagnosis.md#entry-to-stage-1a).
Stage 1b is optional. Stages 2 and 3a can use 1a only after G7 passes
with the actual surge included. Stage 3b requires 1c to pass on managed
paths. Stage 4 may stop at persistence. Generation and initial fill
stay unchanged through Stage 3. Record proceed, stop or revise separately
for every row. Later stages retain all applicable invariants.


## G0. Diagnosis before physical changes

Run the three diagnosis strands separately. Use offline prototypes for geometry and
a read-only trace for timing and terrain. A strand can support a later decision
after its findings are recorded. Moving outlets require all three. Reserve held-out
scores until the complete implementation is frozen.

Extend `bin/debug/lake_river.py` with modes named in the protocol. First publish the inputs, controls,
commands, checksums, compact historical tables with source links and new results under `analysis/issue<N>/` for the gate issue. Use a
dedicated detached `origin/main` control, record its SHA, and run the same scorer on both
arms. Where the original save or scratch script is missing, reconstruct and label a new
baseline. Leave historical replication inconclusive until matched. No thresholds are fitted
to replacements. All gates start at **0 of 3 iterations** each. One change and cohort rerun
uses one iteration. Noise repeats are free. Review a failed or exhausted gate before another
change. Fallbacks apply only within a stage once it is authorized.

Use the [reporting schedules](reporting.md#schedules-and-cohorts).
Use the seven development seeds. Repeat the first two at density 2
with only terrain spacing changed. Compare within density. Replay
one 10 and one 100 kyr development interval per seed in exhaust mode
for each solver separately to measure settling error and runtime.
Never mix stop modes within a pair. For the separate historical
random mantle run set `mantle_flow_multiplier=4.0`, turn off the four
slab flags and set `slab_f_seed=0`. Gate in-step cutting on the actual
supply to lakes after relocation.

Reserve 24011–24017 untouched for Stage 4. Leave 24141–24147 and
24151–24157 for repeat reporting attempts.
Reserve disjoint seven-seed blocks starting at 24101, 24111, 24121, 24131,
24211, 24311 and 24321 for reporting, 1a, 1b, 1c, 2, 3a and 3b respectively.
Use each only where generated fixtures apply. Freeze code, scorer,
defaults and all sensitivity choices before each block. Run both schedules as one
acceptance comparison. Never tune on these results.
Report both per-world results and median, p10–p90 and pass fraction in the
[scorecard format](../../.agents/skills/replay-ab/SKILL.md#scorecard-table), with paired maps
and masks for changed destinations. For fixed-geometry tests use the schedules in the protocol.

The [diagnosis protocol](diagnosis.md#required-measurements) is part
of G0. Publish the [control audit](diagnosis.md#control-validity) and
[feasibility measurements](diagnosis.md#feasibility) before selection.

| Strand | Decision |
|---|---|
| [Startup and reversals](diagnosis.md#startup-and-reversals) | Trace the accepted lake solve, ice, mask and reload. Identify and document the first failing handoff. Require a reproducible timing defect before 1a and the [surge comparison](diagnosis.md#timing-and-surge) before 1c. |
| [Geometry and receivers](diagnosis.md#geometry-and-receivers) | Compare C and D at fixed receivers, then vary receivers alone. Prefer D among G5 development passes if it preserves as many destinations and ≥85% of C's area benefit. Reserve disjoint uninspected drainage basins for G5. |
| [Regrowth and terrain](diagnosis.md#regrowth-and-terrain-provenance) | Separate runoff, pass closure and newly created pits. Only test gradual cutting where existing outlets fail to progress under positive supply. |

## Provisional experiments

Phase 1 ends with a report. The experiments below would
change the simulation. First test **when** water arrives at a given
speed. Only then test **how fast** the river should carry it.
Use the [physical gates](#provisional-physical-gates) to decide whether
each change earns its additional cost.

### G1. Release volumes and the two clocks

#### Stage 1a. When does the water arrive?

The [water handoff](water.md) defines execution order,
accounts, source audits, closed sinks and event consumers. From here on
G1 describes physical routing. Use the simplest passing event solver
from the [entry screen](diagnosis.md#entry-to-stage-1a).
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

Prescribe the [frozen travel times](diagnosis.md#common-reference)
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
[[Raymond et al., 2012]](../0024-edge-river-channels.md#ref-raymond2012). Using its inverse on a transient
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
[throughflow that can cut it](material.md#water-released-by-cutting).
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
factors along the trajectory. See [erosion, deposition and geology](water.md#downstream-consumers)
for the separate synthetic surge and non-square-root responses.

### Provisional Stages 2–4

The [outlet appendix](outlets.md) describes three later decisions.

- [Stage 2](outlets.md#stage-2-fixed-outlets) tests fixed paths on Earth.
- [Stage 3](outlets.md#stage-3-moving-outlets) tests persistence before powered incision.
- [Stage 4](outlets.md#stage-4-generated-planets) tests whether the same mechanisms prevent regrowth on generated worlds.

### Independent follow-ups

The [companion experiments](refinements.md) retain R1 river shape,
R2 coastal sills and R3 sediment transport. R3 adapts SPACE
[[Shobe et al., 2017]](../0024-edge-river-channels.md#ref-shobe2017) with the same physical area for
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
Keep the [closed-source and melt audits](water.md) active on every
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
| Velocity 0.19 Q^0.29 m/s, Q in m³/s | [[Raymond et al., 2012]](../0024-edge-river-channels.md#ref-raymond2012), small rivers | `events`, optional 1b, cap velocity at Q = 100 and 1,000, test arrival error |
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
together per the [sea-level contract](water.md#sea-level-and-step-order).

Extend `bin/debug/build_earth_save.py` for the import. Reuse `replay_timescale_sweep.py`,
`measure_lake_step_budget.py`, `measure_erosion_budget.py` and `render_ab_maps.py` in
`bin/debug/` as appropriate. Update [architecture](../../docs/architecture.md),
[lakes and rivers](../../docs/simulation-model/lakes-and-rivers.md), [save compatibility](../../docs/save-compatibility.md)
and [API units](../../docs/api-reference.md) with implementation.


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
      Require the [handoff tests](water.md) for wetting, temperature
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
      Require the [area and provenance tests](material.md#local-material)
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
      200 m strip widths. Require both to agree with 100 m. Apply the [noise protocol](diagnosis.md#noise-controls).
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
      the active import under the [line test](diagnosis.md#geometry-and-receivers)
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
      [consumer contract](water.md#downstream-consumers). Add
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
      control on each schedule. Isolate [inventory effects](water.md#sea-level-and-step-order)
      before interpreting the paired timing difference. Use time means of the same ten 100 kyr
      endpoints for areas and p95 minus p5 land elevation. Use integrated
      export and erosion over 1 Myr. Require median absolute paired
      differences ≤5% in land area, relief and cumulative river erosion
      and ≤10% in wet lake area, after subtracting the corresponding
      [control noise](diagnosis.md#noise-controls), floored at zero.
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

**Refinement targets.** Track R1, R2 and R3 independently with the [companion tests](refinements.md).
Publish a pass, failure or reason for deferral for each before closing the workstream.
Tighter Earth calibration is follow-up work.

## Falsification criteria

| Observation in the same diagnostics | Consequence |
|---|---|
| Timing coverage falls below the independent 95% threshold or a volume-only change improves the timing score | Withhold any timing conclusion and stop 1a pending a valid comparison. |
| The operational travel-time predictor fails the 5% comparison while frozen travel times pass | Reject that predictor. Retain the fixed-table result only as a test of pass order. |
| The simpler node passage keeps destinations and meets the G0 comparison | Edge identity adds insufficient value. Use D for that scope. |
| Correcting the rim changes little at fixed forcing, but receiver choice moves whole basins | Reject a sill explanation there. Trace catchment assignment before changing incision. |
| New pits or rain explain regrowth while existing outlets remain open | Stop accumulating cuts as a general cure. Address the attributed writer or forcing. |
| Call-locked drops vanish when ice and masks are fixed, with the same spill chain | Reject one-hop-per-call propagation as the cause of those drops. Document the failing handoff and open a separate issue. |
| Lowering a sill requires deleting sediment, or disconnected valleys must share water | Reject that mechanism. Keep the native result until there is a conservative connected alternative. |
| With caps inactive and equal duration, a trickle cuts as deeply as a flood, or changing width changes the implied rock debit without changing the ledger | Reject the gorge rule. Recheck the forcing integral and volume conversion before calibration. |
| Realistic delivery occurs only with v2's artificial transfers or ice replacement | Limit the claim to map preparation. Do not enable it in the evolving model. |
