# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded 2026-12-30
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Test timed releases on the current river network first.
Then compare two ways to represent outlets on a fixed Earth map. Only extend the
winning method to moving plates and new worlds if it passes separate tests there.
Each of the [four stages](#delivery-sequence) has its own release decision. River
shape, coastal breaching and sediment transport each get their own later decision.

[Issue map](#work-carried-forward) · [Evidence](#what-the-experiments-say) ·
[Diagnosis](#g0-diagnosis-before-implementation) · [Design](#design) ·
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

**Earth.** The [original matched comparison](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7851100370)
at `ec0399f3` used two 10 kyr steps from
`earth-etopo2022-natural-earth-1212-rivers-depth-informed-year0.bloom`. The sample included
132 HydroLAKES polygons of at least 1,000 km². “Outside” means wet nodes outside that sample.
Small real lakes can count against this metric. Burning estimates of lake depth into flat ground
changed little by itself. Lowering river crossings changed both storage and downstream flow.

| Historical measurement | Standard | Depth burn | Burn + guarded edge cuts | [Polygon-guarded node beds](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7854819037) |
|---|---:|---:|---:|---:|
| Outside area (million km²) | 13.27 | 13.29 | 5.09 | 4.21 |
| Inside area (million km²) | 0.707 | 0.786 | 0.773 | 0.860 |
| Ocean delivery (km³/yr) | 32,022 | 31,998 | 34,947 | 35,207 |
| Major rivers within a factor of two of reference (of 26) | 7 | 7 | 14 | 11 |

The node experiment showed adjacent wet cells across Superior, Huron and Michigan
and retained only three of six Erie cells. Adjacency alone cannot establish a shared
water level or a transfer. Unguarded cuts drained Victoria, Great Bear and Great Slave.
Even guarded cuts moved the Amazon from 13,803 to just 18,291 m³/s against a modeled
205,604. The Ganges–Brahmaputra worsened. The Nile moved from 1,820 to 13,248 against
3,569, leaving the factor-of-two band. The Yenisei, Amur and Columbia overshot their
references, although the Yenisei's absolute log error improved. The historical measure
picked a maximum near a mapped reach. Verify the actual outlet separately.
[Changed precipitation and melt](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7821361646)
can exaggerate filling even when the route is right.

The [Earth v2 follow-up](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-8212991311)
changed the question. One channel per cell lost branches feeding the Caspian. A compressed
network retained all 5,743 common inlet destinations in a 200-year comparison. In the broader
network experiment lake area fell from 7.76 to 3.90 million km², with losses at some real lakes.
The exported `earth-etopo-v2.bloom` reached its stability test at year 6,100 with repeated
forcing, artificial transfers and restored glacier depths. Gameplay resumes native routing.
Keep this save as a reload challenge. Its stability is no evidence for moving plates or evolving ice.
These historical probes used different inputs and definitions. Do not combine their scores.
The named saves are local evidence, unavailable for download from this proposal.

**Generated planets.** Raw fine ETOPO and coarse samples both trapped water on about 12% of land
in [#1274](https://github.com/adubey/mantle-bloom/issues/1274). Two low points on opposite sides of a ridge need not connect. On generated terrain,
58% of new trapped area was on earlier fills occupying 11% of land in that exploration.
[Changing only passes](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7860101337)
using existing channel beds increased total lake area across six worlds by 0.6% at 1 Myr
with 10 kyr steps and 0.4% with 100 kyr steps. [Only 0.08%](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7861289269)
of rim edges at the median moved down over 1 m at step 100 of the first schedule.
[Outlet stream power](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7862047453)
was about 0.07 m/Myr in the early sample. The [breach screen](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7863653674)
put about 89% of lake area over budget at 1 Myr with 10 kyr steps versus 70% with 100 kyr steps.
Those estimates used pit membership or lowest rim proxies. Instrument the actual spill edge.

The generation-time gate and clamp knockout in [#1279](https://github.com/adubey/mantle-bloom/issues/1279) briefly removed 91% of early lake area.
It changed two conditions at once. [The shipped fill](https://github.com/adubey/mantle-bloom/issues/1285#issuecomment-7924398849)
instead reduced step-one lake cover from 5.7% to 2.0% on four seeds. About 1.2–1.3 percentage
points returned over 30 steps. In `68626499`, eligible synthetic worlds fill with full runoff,
reseed channels after a raise, then enable the requested groundwater share (normally 60%).
New worlds capture lake sediment. Preserve each loaded save's settings. Repeating an old
no-fill comparison would give the proposed channels credit for work already shipped.

**Timing and destination.** In [the routing study](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041)
12.57 million km² of lost ocean access drained to two pits while integrated export went **up** 0.24%.
In [the clock sweep](../analysis/issue811/README.md) hour-scale discharge spikes followed storage
loss. Today's solver already tracks lake overflow in m³ and integrates reach storage. It also divides
overflow by the outer interval before computing velocity, the optional incision march and a second
reservoir pass. Multiplying back by time recovers volume but cannot recover event timing.
In [#856](https://github.com/adubey/mantle-bloom/issues/856), drops at calls 3, 6 and 8 survived different warm-ups on seed 1789257378.
Its trace added up to six trial solves from the same opening state. Those totals cannot be
interpreted as six physical releases.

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
| **Phase 1: Minimum Viable Solution (MVS)** | Time releases on the native graph, retain existing geometry | G1, G2 accounting and ice regressions, G7 |
| 2. Fixed outlets | Compare C and D in offline Earth preparation with fixed terrain | G1, G2 regressions, G5, G7 |
| 3. Moving outlets | Persist the selected representation and evolve it under actual incision | G1, G2, G5 on moving Earth, G6, G7 |
| 4. Generated planets | Compare persistence, gradual incision and initial channels against shipped fill | G1–G4, G6, G7 |

G0 uses disposable prototypes. Stage 1 can ship even if all geometry tests fail.
Stage 2 exports no live cuts into a moving world. Stage 3 keeps generation unchanged.
Each later stage must retain the earlier invariants. Record a separate proceed, stop
or revise decision for each. A deferred refinement never blocks release of Stage 1.

### G0. Diagnosis before implementation

Run the three diagnosis strands separately. Use offline prototypes for geometry and
a read-only trace for timing and terrain. A strand can unblock its own implementation
after its findings are recorded. Moving outlets require all three. Reserve held-out
scores until the complete implementation is frozen.

Use a new `bin/debug/lake_river.py` with modes named below. First publish the inputs, controls,
commands, checksums and compact results under `analysis/issue<N>/` for the gate issue. Use a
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
For stages 1–3 use separate validation blocks 24111–24117, 24211–24217 and
24311–24317 respectively where generated fixtures apply. Freeze code, scorer,
defaults and all sensitivity choices before each block. Run both schedules as one
acceptance comparison. Never tune on these results.
Report both per-world results and median, p10–p90 and pass fraction in the
[scorecard format](../.agents/skills/replay-ab/SKILL.md#scorecard-table), with paired maps
and masks for changed destinations. For fixed-geometry tests use the shorter schedules below.

**Control validity** (`budgets`). The [#1285 rock audit](../analysis/issue1285/README.md#the-rock-residual)
found relative residuals of 10⁻⁵ to 2 × 10⁻⁵ on some controls and 2.185 × 10⁻⁴ on
seed 204924154, step 10, while cohort B closed to rounding. Before comparing any
variant, record the old and G2 definitions side by side on that seed and the seven
development controls, at 10 and 100 kyr to 1 Myr. Reconcile terminal lake silt,
knob transfers and roundoff by pathway. Any remaining breach of the G2 tolerance
in control is a prerequisite investigation. Pause the affected stage before tuning
and keep the full tolerance. Do not charge baseline repair to candidate iterations.

**Geometry and receivers** (`outlets`, [#1274](https://github.com/adubey/mantle-bloom/issues/1274) and [#935](https://github.com/adubey/mantle-bloom/issues/935)).

Before inspecting outputs, publish the reference dataset version and hash, all
previously examined lake IDs (including all 132 in the historical sample), and the
development/acceptance split. From uninspected HydroLAKES polygons of 500–999 km²
with positive overlap on the initial Earth land grid, sort by SHA-256 of
`0024/<Hylak_id>` (UTF-8 decimal ID, no padding). Assign alternating entries to
fixed and moving acceptance, starting with fixed. Exclude both sets from development
scores, maps used for selection and tuning. Compute fractional overlap by polygon
intersection, never nearest-center membership. Report unresolved polygons separately.
If prior inspection cannot be ruled out or fewer than 20 wet burn-only controls
remain per set, report insufficient independent evidence and seek a new sample before
acceptance. Evaluate each frozen set once. The 132 old lakes stay development data.

1. Rebuild the [original line set](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7821619403)
   (1,212 Natural Earth features plus the HydroRIVERS Nile bridge). Sample along lines at one
   60″ ETOPO pixel, take the local 3 × 3 minimum and map consecutive crossings to neighbors.
   Preserve inputs, masks, ties and rejected links. Use HydroLAKES mean depth on the flat
   lake surface within 10 m. Keep rim cuts only along the mapped outlet system and floor
   them at the lake surface on import. Record polygon and shoreline assignments. Do not
   force the observed surface on later steps. Compare standard, burn only, burn + C and
   burn + D, using the same lines, lake guards and weather. Test D as the minimum mapped
   bed per node with the neighbor clamp removed for passages only. The historical
   [node-bed experiment](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7852769002)
   changed drainage elevations and imposed a running minimum. It scored 11/26 against
   the former 14/26 target. Here neither arm changes storage elevations or ordinary
   receivers. Neither gets a downstream running minimum. Apply the same path test.
   Freeze weather, sea level, ice and terrain after the common burn for Stage 2.
   Repeat 20 kyr at 10 and 5 kyr, then the common schedules. Keep historical
   evolving-terrain replication separate. Stage 3 restores all feedbacks.
   Score denser HydroRIVERS inputs separately. Use [HydroLAKES](https://www.hydrosheds.org/products/hydrolakes)
   polygons and pour points and [HydroRIVERS](https://www.hydrosheds.org/products/hydrorivers)
   terminal identities and modeled discharge as references.
2. On the [four pinned saves](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8083209442),
   freeze geography, sea level, channels and weather. Cross current versus fitted strictly
   downhill receivers with unchanged versus lowered passes. Use 1 + 9 + 90 years and
   100 × 1 yr. At years 1, 10 and 100 trace the same source areas to receiving lake,
   spill edge, terminal and mouth. Report gains and losses separately, including the pits
   at 50.2°N 45.8°E and 3.2°S 16.2°E, the Amazon, Great Lakes to St. Lawrence and
   Caspian tributaries. Trace Nile, Ganges–Brahmaputra, Yenisei, Amur and Columbia
   for capture, melt and forcing effects. Compare the outlet and shared storage of
   Superior separately from Huron–Michigan even when both reach the same sea.
   Require distinct pool levels where a measured intervening sill separates them.
3. Use the same development criteria in G5 for both arms. Among eligible candidates
   prefer D if it preserves at least as many correct terminal identities and recovers
   ≥85% of C's positive outside-area reduction relative to burn alone on each
   schedule. Choose the sole eligible arm when only one passes. If neither passes,
   diagnose connectivity before considering paired ports. Freeze selection before
   any validation scores. If both fail to reduce area, stop Earth rollout. Drop
   physical redirection from R1 if changing receivers alone reduces the Amazon's
   absolute log discharge error by <10% or introduces cycles.

**Regrowth and terrain provenance** (`terrain`, [#1279](https://github.com/adubey/mantle-bloom/issues/1279) and [#1264](https://github.com/adubey/mantle-bloom/issues/1264)). Assign new wet area by
overlap with original fills, existing unfilled basins and newly created terrain. Record the
first change in the controlling pass after each terrain writer, ice advance, routing and
sea-level update. Cross fill on/off with saved-notch clamp on/off, keeping bypass and capture
fixed during stepping. Measure full-lake rain, catchment runoff, evaporation, carve demand
and actual overflow separately. Compare the generation gate with the in-step budget.
If most added area is newly created pits, prioritize the responsible writer. If existing
spilling outlets close or never progress, test G4. If net supply changes explain a rise
at fixed passes, test the climate partition separately.

Replay the year-zero Earth case from load through 20 kyr at 10 and 5 kyr. Log cell lineage,
creation step, plate, crust type, crust and mantle thickness and elevation before and after
boundary growth, gap fill, rift insertion, isostasy and deposition. Start with plates 14, 16
and 56 near [Malawi](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7831724440).
The two new cells were at −4,090 and −3,923 m after 10 kyr. Count and classify **all** inland
cells below −1,500 m at 20 kyr (historical count 21), including those with other origins.
Report before/after counts and a recommendation for each creation path. Never lower a rim
to hide a newly inserted pit.

**Startup and reversals** (`events`, [#754](https://github.com/adubey/mantle-bloom/issues/754), [#855](https://github.com/adubey/mantle-bloom/issues/855) and [#856](https://github.com/adubey/mantle-bloom/issues/856)). Use both [#811](https://github.com/adubey/mantle-bloom/issues/811) snapshots
(997271774 at 87.4 Myr and 910211954 at 220.4 Myr) plus `earth-etopo2022-settled.bloom`
and `made-up-seed1789257378-settled.bloom`. Ice-age cycle off. Compare 0, 5, 10 and 20
day warm-ups followed by 48 hourly calls, then equivalent elapsed time with day steps.
Record by call and simulated time, and include 100 kyr and 10 × 10 kyr from reload.
Log only the returned temperature iteration in physical totals. Reconcile opening/closing
storage, cap surplus, abandoned storage, ordinary spill, river inventory, grounded ice,
calving, ocean mask and sea level in execution order. Track actual hops down a three-lake
chain. Independently freeze the mask and datum, then ice geometry, then both. Compare
uninterrupted and reloaded runs. An orphan is water whose old cell no longer has a basin.

On seed 910211954 replay A, F, E and D (221.6, 222.8, 224.0 and 225.1 Myr), and the eight
seed 317739385 starts at 201.6–204.8 Myr pinned in [#754](https://github.com/adubey/mantle-bloom/issues/754), for 1.2 Myr at 100 and 10 kyr.
Match bodies by area overlap. Compare the [historical anchors](../analysis/rfc0016/),
behavior before [#632](https://github.com/adubey/mantle-bloom/issues/632) and [#661](https://github.com/adubey/mantle-bloom/issues/661) where compatible, and current control. D and E were
post-solve sublimation artifacts addressed by [#757](https://github.com/adubey/mantle-bloom/issues/757) and [#758](https://github.com/adubey/mantle-bloom/issues/758). Treat them as regression
checks. Classify each remaining reversal by first writer, water destination and whether
glaciers led, followed or were independent. Compare trapped ice against open valleys at
matched climate and surface slope. Report volume ratios and lag-one change correlation.
A fixed chain advancing one link per call requires in-slice propagation. A jump that
disappears with a fixed mask or ice state requires correcting that handoff first. If
no event reproduces, preserve the negative result and skip that mechanism's patch.

### Phase 1. Minimum Viable Solution (MVS)

#### G1. Release volumes and the two clocks

The native graph stays in place. Stage 1 applies this timing to native
reaches and existing erosion only. The new rock debit for a crossing starts in Stage 3. Give the lake solver a new interval log with
source body, controlling rim, receiver, cause, start and end seconds, volume (m³)
and sequence within the solve. Preserve the route in force at the event. Separate
a genuine spill from cap surplus, storage abandoned by a changing basin, and ocean
reclassification. Record internal transfers as paired debit and credit within
the hierarchy, never as a second source to the river sweep. A direct handoff to
the ocean has no river delay. Credit connected outflow only once at the first
receiving reach. Its transit loss belongs to that reach.

**When does spill start?** Split the accepted water balance at first contact
with a rim, merger, split, cessation of flow or changing outlet. With constant
positive net supply I in m³/s, remaining capacity C in m³ takes C/I seconds to
fill. With changing losses, advance on private copies and bracket the first
zero of remaining capacity, subdividing at changes of sign of net supply.
Resolve an uncertain interval by halving until arrival and integrated outflow
pass G1. A downstream body starts receiving water at the upstream crossing time.
The existing union of spilling IDs cannot supply durations. Permit the long
settled remainder only if capacity, net supply and graph bounds certify no
transition. Otherwise apply the same event search there. Repeat temperature
trials from identical opening stocks and commit only the accepted log.

Use half-open intervals [start,end). A pulse at a boundary enters the interval
on its right once. Leave a pulse exactly at the outer end with its source until
the handoff, including across reload. For a uniform release of duration T,
integrate V × overlap/T over disjoint intervals. Their sum must be V. Do not
also add V to opening stock. A zero-time flush transfers existing volume with
zero elapsed erosive work. Reconcile a changed mask, orphaned storage, grounded
ice and ocean credit together before the next advance. Repeat at zero duration
to check idempotence. Never bootstrap a genuinely dry reach from cached discharge.

**Routing.** For a prescribed constant travel time τ, pre-existing stock S,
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

For live events test a storage-dependent outflow. The present zero-background
travel time saturates at one year even for a large pulse. Instead solve
S = Q τ(Q) for total instantaneous stock S in m³ and gross outflow Q in m³/s.
Use the current bounded τ = clip(L / (0.19 Q^0.29), 1 s, 1 yr), L in metres,
with Q(0) = 0. This product increases strictly with Q, including on both
constant-time branches. The velocity fit is for streams and small rivers
[[Raymond et al., 2012]](#ref-raymond2012). Using its inverse on a transient
flood is a testable design assumption. At 60 km, 1 km³ gives initial
Q ≈ 85,200 m³/s, τ ≈ 3.26 h. With no inflow the unclipped branch gives
S(t)/S₀ = (1 + a t/τ₀)^(−1/a), a = 0.29/0.71, hence a half-time of
2.61 h. Split at either clip. These are numerical checks, not flood forecasts.

Evolve dS/dt = I(t) − Q(S) over each affected downstream chain. Route the
time-varying outflow after losses to the next reach. Combine overlapping
sources before evaluating Q. Carry source fractions through the same solve,
applying each loss fraction in [0,1] to its gross share. For old mixed stock
use the existing prior-stock loss convention at every restart. Persist any
source shares needed across step boundaries as nonnegative **parts** of river
stock in new optional extensive fields. Initialize legacy stock as prior.
Advect, split, remove, drown and reconcile shares with the parent, including
topology edits. A zero stock has zero shares. Assert their sum equals stock
after every writer. Never reclassify tagged stock as prior just because time
was partitioned. Use one combined solve on affected reaches in place of adding
two independent nonlinear reservoir answers. Elsewhere retain native transport.

Use an implicit, nonnegative volume update in downstream order with step
doubling and fluxes common to both ends. Keep a short transient window, growing
the interval as it settles. For a long constant-input tail, bound the remaining
stock difference from steady flow at each reach including upstream deviations.
Only jump over that tail if the maximum omitted delivery and hydraulic work
fit within 0.1% of their respective event totals. Carry remaining mass in stock
or deliver it by the balance, never discard a tail. If the bound is unavailable,
continue adaptive integration. Reject a trial after 4,096 accepted subdivisions
or 32 consecutive halvings per event chain. Report the input and leave the
previous committed state intact. Test half and double those numerical budgets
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

### Stage 2. Fixed outlets

#### One outlet and a connected path

All elevations are metres in the terrain datum. For a mutual neighbor pair use
B = max(pᵢ,pⱼ) from native passages, then min(B,F) for an accepted crossing F,
then the maximum with any glacier surface on either side. Use sea level as a
separate boundary head in the same datum. Never add a sea-level shift to F.
Require finite heights and membership in **both** directed neighbor lists for
a new cut. Fill both array entries identically, including padded duplicates.
Retain native treatment on one-sided links and report the lost opportunities.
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
require the controller to switch. Share pass heights and the reconstructed
path with the hierarchy, inspectors, spill search, generation fill, breach
search and optional rerouting. Keep the climb search for estimating rock
cost separate from hydraulic reachability. On a verified route charge only
remaining positive climb above entry height. A fully open path costs no cut.

**Capacity.** At the controlling level h integrate area × mean depth from
`CellHypsometry` over connected members, excluding glacier-covered storage.
For new cuts replace the center-equality shortcut in `_mark_floor_drains`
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

**A testable gorge volume.** Assign the controlling land column a channel
footprint P = min(A, w L/2), with cell area A, center distance L and width
w = 100 m initially. This half-reach approximation is a design choice,
tested at 50 and 200 m. Keep the footprint fixed across step partitions.
Form the local slope from max(0, F − b)/L, b the downstream connected bed
or receiving water level, whichever constrains flow. At a sea outlet b is
at least sea level. Require positive hydraulic drop and actual throughflow.
Use the existing stream-power law on this slope with integrated G1 forcing,
including the current cover, strength and channel factors. The first arm
uses the existing law's **cell-mean** demand R in metres per segment. Its
available volume is A R. Requested channel lowering is bounded by A R/P,
the remaining drop to b, the depth ceiling and the material limits below.
Never apply the old center drop cap to the active outlet's river term.
Leave other processes' limits intact.

Replace the corresponding ordinary river demand in `apply_erosion`. Convert
requested depth to volume P × depth, then to mean thickness by dividing by A
before the common `applied_scale` and column bounds. Limit local cover removal
to P times remaining local cover thickness before exposing substrate. Move
accepted rock once through `applied_river`, its provenance and
`water_routed_amount` into the downstream sediment path, starting beyond the
sill in the actual flow direction. Internal deposition into another lake uses
its capture setting. The accepted share replaces the river term of
`carved_m` there. That same volume divided by P sets the physical floor cut. Never also route an unscaled cell source or add a separate gorge
debit. At A = 4,000 km², L = 60 km, w = 100 m, P = 3 km². A 3 m cut costs
9 million m³ or 2.25 mm of cell mean removal. Test this conversion and a
shared-column competition with half the rock available.

**Floor evolution.** The old 1:1 mean-removal proxy cannot distinguish a wide
valley from a narrow gorge. Keep an absolute floor in the rock datum and
derive relief from the final bank heights. For C let Z be the higher bank,
for D the node height. Let U be the owner's pre-erosion displacement from
tectonics and broad vertical motion, recorded before geomorphic writers.
Let X be the accepted physical cut and Y the positive thickness of locally
settled material including lake silt once, obtained from final placement
after redirection. Assume uniform infill over the owner's area for this
estimate. Use the same column response as the terrain for rebound.

    g = net applied geomorphic column thickness change (m)
    rebound = applied elevation change from g − g
    Ftrial = F + U + rebound − X + Y
    d′ = Z′ − Ftrial

Use actual signed column changes. Rebound is zero for a 1:1 unbacked cell.
Z′ already contains the complete terrain response. Never add its change a
second time to F. Example with zero rebound and no uplift, Z = 150 m,
F = 120 m, b = 110 m. Dry bank lowering by 5 m gives Z′ = 145 m and
F′ = 120 m. Lowering only the lower bank leaves both unchanged. A 3 m gorge
cut in the example footprint gives Z′ = 149.99775 m and F′ = 117 m.
Credit no fluvial lowering under a glacier or on a drowned bed. Apply
independently booked basal abrasion and overflow scour only along the actual
ice path. Check the RFC 0015 abrasion, till and ice-dam regressions.

Shorten or scale the physical request and recompute placement before commit
if the active cut would drive Ftrial below b or relief above 2,000 m. Preserve
pre-existing submerged beds. Retire filled cuts at d′ ≤ 0 and reject imports
outside (0, 2,000 m]. If motion alone makes a record invalid, retire it and
rebuild without inventing a transfer. Test a 20 m request with 10 m of drop and no rebound. Require X ≤ 10 m.
Repeat with d = 1,999 m, ample drop, fixed A and P and no rebound. Require
X ≤ 1 m / (1 − P/A) for P < A, since the bank also drops by P X/A.
Check the actual debit after either limit. Keep native `carved_m` for width/depth
consumers, but segregate the crossing share from the cell-wide passage discount.
On managed cells snapshot the pre-existing native passage relief separately,
fade it under actual infill and never add managed work to it. Suppress new
legacy notches and duplicate breach surge on these paths. Persist that separate
relief even on retirement until it fades. Test that an untouched divide gets
no extra discount after erosion, invalidation or reload at matched means.

**Who advances time.** A new coordinator inside `erosion.apply_erosion` freezes
plate positions, ice geometry, climate forcing and sea datum for the outer
interval. Advance the glacier march once, distributing its liquid supply
by recorded time or a declared uniform overlap when only a total exists.
Keep a private snapshot of all water, column, geometry and ledger state.
For each trial segment solve lakes and reaches from that snapshot, propose
incision and sediment placement, and predict the earliest change of owner,
base level, cover exhaustion, cessation of spill or competing outlet. Bracket
that time by replaying shorter segments from the same snapshot. Rebuild
affected passes and re-solve lakes and reaches on accepted geometry for the
following segment. Prorate continuous non-fluvial demands over elapsed time
and assign discrete events once. Carry unused capacity forward only as
remaining physical stock. Never reapply a full-step glacier, terrain or
water source. Commit once at outer completion, then run eustasy once. Compare
against full rerouting under subdivision. Surface a failed solve with no
partial commit after 64 segment restarts per step. Measure this cost in G7.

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

Use paired initial draws and measure controlling edges. The outlet proxy of
0.07 m/Myr is far below the inherited 100–300 m/Myr bedrock and 1,000 m/Myr
cover breach settings. Those are model calibration choices. Persistence alone
may do almost nothing. The former duration-only rule gives the same lowering
to a trickle and a flood, so use it solely as a diagnostic upper bound.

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

### Refinement targets and conditional follow-ups

Carry these into the tracking checklist even if a narrower MVS ships. Each uses the
same three-iteration limit, paired controls and common schedules unless specified.
Independent refinements cannot rescue a failed MVS gate.

**R1. River direction and shape** (`paths`, [#935](https://github.com/adubey/mantle-bloom/issues/935)). Repeat the four-save G0 protocol and
the two-density generated comparison. Report direction relative to local grid axes,
straight turns (<5°), longest straight distance, and staircases (opposing turns ≥20°
returning within 10°), river count, drainage area, lake area and terminal changes.
[Carried angular error](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041) on 997271774 cut straight turns from 60.10% to 44.69% but raised
staircases from 10.87% to 21.39%. Terrain noise created pits. Avoid stochastic rerouting.
Try an outlet-aligned preference **among lower neighbors** only if G0 supports it.
Require ≥3 percentage points fewer straight turns with no increase in staircases in
at least three of four saves, no new loops and no loss of correct outlet identities.
Otherwise retain routing and test display-only curves with identical endpoints and fluxes.
Show map-scale corridors as well as local bends. For Earth separately score displayed
length matching mapped rivers within 64 km, unmatched drawn rivers, minor channels,
Great Lakes inflow and delivery through the St. Lawrence. Report misses explicitly.

**R2. Ocean-facing sills** (`coast`, [#835](https://github.com/adubey/mantle-bloom/issues/835)). Recover the
[controlled diagnostic](https://github.com/adubey/mantle-bloom/blob/aa362d36/analysis/issue835/README.md)
from that commit. Seed 23, eight plates, densities 2 and 4, fixed datum, exposed and
sheltered 0.5, 1 and 6 m sills, −30 and −1,500 m offshore floors. Run 100 kyr at 10
and 5 kyr. The original 1 m ablation breached at 20 kyr only while deleting rock.
At 400 m/Myr nominal wave attack, 10 kyr gives 4 m gross demand before exposure, limits,
rebound and refill. Instrument those terms, marine spread, source returns and coastal
leveling separately. Scaling removal to what was placed can leave net erosion
unchanged if rejected material previously returned to the source. Test an actual
change of destination. Keep the existing marine share of 0.5 and trace the ±45 m
coastal leveling band separately. Before lifting rock, reserve the capacity that
`erosion._spread_marine_sediment` can use on connected, lower ocean neighbors under
the existing distance and column limits. Redirect the otherwise returned share to
unused eligible capacity, respecting other donors' reservations. A −1,500 m floor
is outside the leveling band. Record which pathway can actually place rock there.
Limit removal by drop to connected water and by confirmed placement. Leave any
unplaceable share at source with provenance. Exclude returns to the sill from
net lowering. Use the same world-sea connectivity
test as eustasy. A freshwater outlet alone cannot make a marine strait.

Recover the [#813](https://github.com/adubey/mantle-bloom/issues/813) reconstruction and verify the full seed and controls against the
original capture before using the reported candidate 40746549. Rebuild through 0.6,
0.7 and at least 0.8 Myr with 100 and 10 kyr steps, terrain and climate densities 4,
fluid density 2. Follow the 276,240 km² component and both competing routes through the
next coastal pass. Report reconnection time or censoring. Accept a change only if the
exposed ≤1 m cases reconnect by the first accumulated net lowering sufficient to cross
the datum at both densities, sheltered controls do not open spuriously, and material
closes. Map barrier islands, marshes and deltas on both mature [#811](https://github.com/adubey/mantle-bloom/issues/811) saves. If the
effect requires new wave or tidal physics, retain control and propose that separately.

**R3. Sediment and valley fill** (`sediment`, [#367](https://github.com/adubey/mantle-bloom/issues/367)). The present speed test retains
15% of passing sediment at eligible nodes by default, regardless of transport capacity.
Test a rock-equivalent adaptation of SPACE [[Shobe et al., 2017]](#ref-shobe2017).
Use cell area A (m²), reach length L (m), effective settling width wₛ (m),
cover H (m), water Q (m³/yr), upstream solid flux J (m³/yr) and bare demand R
(m/yr) before craton protection. Treat local input B as uniform along the reach.

    exposed fraction f = exp(−H/H*)
    bedrock removal Eᵣ = craton_keep × R f
    cover entrainment Eₛ = 5 R (1 − f)
    B = A (Eᵣ + Eₛ) + other local routed sources
    x = wₛ L V / Q
    outgoing flux = J exp(−x) + B (1 − exp(−x)) / x
    deposition D = (J + B − outgoing flux) / A
    dH/dt from river exchange = D − Eₛ

This integrates first-order settling along a reach at constant Q. Use `expm1`
and the continuous limit at x = 0 (all load exits). At zero flow suppress river
detachment and settle incoming material locally. Include rain and water-routed
weathering once, at their source. Use accepted volume per area and duration in
the flux equation. For a G2 sill replace its river source by the accepted G2
volume per time injected just downstream. Never charge that work twice.

Using A V / Q in the old well-mixed proposal gives about 11%, 51% and 77%
retention for 4,000 km², V = 1 m/yr and Q = 1,000, 120 and 38 m³/s respectively.
Halving grid spacing quarters A and only doubles the reach count. The new
exponent adds over physical distance. Start with H* = 1 m, wₛ = 1 km and
V = 8 m/yr multiplied by the nonnegative `river_deposition_multiplier`.
These effective floodplain choices give roughly 1.5%, 12% and 33% retention
of upstream load over 60 km at those flows. They do not measure grain fall
speed or the gorge width. Report the distribution weighted by transported
mass and by reach at both densities before tuning.

Co-solve cover and its continental component implicitly in downstream order.
Use the same transfer fractions for each provenance class, mixing cover by
available volume and preserving substrate origin. Include other cover inputs,
consolidation, glacial stripping, rain and seismic demand in the same update.
Scale competing withdrawals to available stock, split at exhaustion and bound
gross removal by accessible material. Apply the slope cap to net lowering
Eᵣ + Eₛ − D, re-solving placement, exposure and downstream load after each
limit. Keep 0 ≤ continental cover ≤ H at every substep. Retain lake capture
and marine spread. Define `is_river_depositing` for geology by positive net
aggradation D > Eᵣ + Eₛ on river-sized reaches. Require no riparian boost on
a bare incising canyon with zero upstream or lateral supply.

Test bare detachment against protected control before deposition, shielded
bed, rising load through zero net deposition and tagged stock exhaustion. At
densities 2 and 4 split the same length with identical Q, initial cover mass,
upstream load and total uniformly distributed local sources. Require analytic
fixed-source outlet flux to rounding. Compare evolving cover, bed change and
cumulative outlet flux with a refined solve, 1 Myr versus 10 × 100 kyr and both
densities within 1% (1 mm height floor). Require G1–G2, paired land area,
crust, mantle, cover and pathway totals and incremental runtime ≤ one measured
downstream sweep. Otherwise retain current transport. Consider abrasion by
moving grains separately only if the measured response warrants it.

### Fallback ladder, cost and saves

1. Stop any stage that fails water, ice, material or acyclicity checks.
   Preserve successful earlier stages. If neither C nor D passes, test paired
   ports only for demonstrated branch loss. Otherwise keep the native graph.
2. If motion or erosion fails, restrict geometry to verified fixed Earth
   preparation. Retire invalid records. If G4 fails, keep shipped fill.
   Record the failed scope even when a narrower stage succeeds.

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
record, about 0.96 MB raw at 20,000 crossings. Add 8 N bytes per dense float64
stock share and another 8 N plus a presence mask for separated native relief
if dense. Include indexing, active logs, remapping and trial copies in memory
measurements. Version optional tables, shares, presence flags and enabling
settings in both `.mbworld` and `.bloom`. Preserve old notches, bypass, capture
and actual water. Missing crossing state means native routing. Distinguish an
uninitialized legacy inventory from a saved zero using an explicit version or
initialization flag. Perform legacy initialization once. Keep event scratch
out of saves and commit only completed intervals. Test step, split, merge,
deletion, load and reload against uninterrupted evolution. Any later notch
retirement must migrate plate dictionaries and cached hydrology separately.

**Sensitivity.** Use `outlets` on the historical map with burn tolerance 10 m (5, 20),
river/outlet matching radii 20/30 km (half and double) and, only for the denser
HydroRIVERS arm, upstream area 10,000 km² (5,000 and 20,000). These are import choices
from the draft. Score false basin transfers and retained lake area. On development
worlds vary one at a time in `terrain` the inherited 5 m preference, 1 Myr history,
carve ceilings and gorge width by half and double within the depth bound.
Repeat with 32 and 128 segment restarts. Report exhaustion and convergence.
Use `sediment` with `H*` and V at 0.1× and 10× and cover contrast at 2.5× and 10×
bare rock. Score regrowth, opening time, cover, outlet flux and runtime. All thresholds
are proposed engineering decisions. No field study sets these global constants.

## Detailed design (provisional touchpoints)

Paths are relative to `backend/app/`. Hydrology, routing, lakes, groundwater,
breaching and river substeps are under `hydroclimate/`. `hydro_inspector.py` and
`basin_fill.py` are at the app root. Include the hierarchy in
`backend/rust/src/lakes.rs` and compare native and Python paths.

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
- Victoria, Great Bear and Great Slave informed the guards. Treat them as development
  cases. Earlier experiments already inspected several other lakes. Freeze a list of
  previously uninspected polygons before tuning and score them once. Report errors by
  partly resolved versus well-resolved area.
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
      reach W with the analytic solutions. For the dry nonlinear case compare
      half-time and initial Q, then overlapping sources against a refined solve.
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
      per step and cumulatively in m³. Require residual ≤10⁻⁹ of gross throughput
      (1 m³ floor), no new discarded rock and no new unplaced volume. Use the
      existing counters. `deposited_m3` excludes independent lake silt, so exclude
      terminal silt too. Reconcile the silt source to final placement and terminal
      silt separately.

          removed_m3 + ocean_deposition_knob_m3 =
              deposited_m3 + hc_cap_overflow_terminal_m3
              − hc_cap_overflow_lake_silt_terminal_m3
          continental_removed_m3 = continental_deposited_m3
              + continental_overflow_terminal_m3 + continental_discarded_m3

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
      seeds. Report total area and closed-basin changes without a global quota.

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
      Superior, Ontario and Baikal. Report dry controls. Mask reserved polygons
      during selection. After selection require ≥90% aggregate retention on
      that stage's reserved sample, counting overlap only where control is wet.

      For the same 26 rivers score actual terminal discharge, with positive
      references and zero delivery counted as infinite multiplicative error.
      Require lower median max(Q/ref, ref/Q), no newly missed mouths, no fewer
      within a factor of two and at most one >1.5× worsening in this error.
      Name all regressions. Report standard and historical near-reach maxima
      separately. The old 6 million km² outside, 0.70 million km² inside,
      14/26 and 34,000 km³/yr are historical comparisons only.

- [ ] **G6 — motion.** Track the same opening links over 1 Myr on both schedules.
      Require 100% on rigid fixtures preserving adjacency. On the first three
      development and validation worlds require ≥90% within-plate and ≥70%
      cross-plate survival in each class by count and opening footprint area.
      Use the original class and denominator, including removed endpoints.
      Require continuous verified lineage through every intervening update.
      Count invalidations as losses even if immediately replaced. Report losses
      by writer. Require zero stale links or false connections through refinement,
      coarsening, split, merge, shear, removal and same-key reuse.

- [ ] **G7 — schedules and cost.** With fixed forcing compare integrated outlet
      lowering, rock transfer and ocean delivery over 1 Myr between schedules
      within 5%. Include a 1 kyr spill entirely inside a 100 kyr step, repeating
      with 10 kyr steps and a 100 yr reference. Require both to match the
      reference within 5%. In coupled runs require the same sign of cohort
      improvement and compare 1 Myr median lake area and integrated ocean
      export between schedules. Normalize by the larger magnitude, two zeros
      agreeing exactly. For each metric require a gap no greater than the
      measured control gap plus repeat noise (largest range across three
      repeats), capped at 25% for area and 5% for export. Check runtime and
      save budgets, deterministic reload and legacy compatibility.

**Refinement targets.** Track R1, R2 and R3 independently with the tests above.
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
