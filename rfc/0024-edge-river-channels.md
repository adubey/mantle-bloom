# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded 2026-12-30
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Start by testing whether a shared outlet height and a timed
water release preserve the destination of a river. Keep today's generation fill and
ordinary downhill routing as controls. Persist cuts only if they outperform the simpler
cell-based alternative. River shape, coastal breaching and sediment transport each
get a separate decision after the outlet and water tests.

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

The node variant joined Superior, Huron and Michigan and retained only three of six Erie cells.
Unguarded cuts drained Victoria, Great Bear and Great Slave. Even guarded cuts moved the Amazon
from 13,803 to just 18,291 m³/s against a modeled 205,604 and worsened the Ganges–Brahmaputra.
The historical river measure picked a maximum near a mapped reach. Verify the actual outlet separately.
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
march and rift lines on, braking 0.5× and mantle flow 4×. Freeze all remaining generation
defaults in a manifest. Repeat the first two at density 2. Compare changes within density.
Use these seven for development and sensitivity. Reserve seeds 24011–24017 for one
locked acceptance comparison at both schedules, with no tuning after inspection.
Report both per-world results and median, p10–p90 and pass fraction in the
[scorecard format](../.agents/skills/replay-ab/SKILL.md#scorecard-table), with paired maps
and masks for changed destinations. For fixed-geometry tests use the shorter schedules below.

**Geometry and receivers** (`outlets`, [#1274](https://github.com/adubey/mantle-bloom/issues/1274) and [#935](https://github.com/adubey/mantle-bloom/issues/935)).

1. Rebuild the [original line set](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7821619403)
   (1,212 Natural Earth features plus the HydroRIVERS Nile bridge). Sample along lines at one
   60″ ETOPO pixel, take the local 3 × 3 minimum and map consecutive crossings to neighbors.
   Preserve inputs, masks, ties and rejected links. Use HydroLAKES mean depth on the flat
   lake surface within 10 m. Keep rim cuts only along the mapped outlet system and floor
   them at the lake surface on import. Record polygon and shoreline assignments. Do not
   force the observed surface on later steps. Compare standard, burn only, burn + C and
   burn + D, using the same lines, lake guards and weather. Test D as the minimum mapped
   bed per node with the neighbor clamp removed for passages only. Repeat the historical
   20 kyr window at 10 and 5 kyr, then the common schedules. Score denser HydroRIVERS
   inputs separately. Use [HydroLAKES](https://www.hydrosheds.org/products/hydrolakes)
   polygons and pour points and [HydroRIVERS](https://www.hydrosheds.org/products/hydrorivers)
   terminal identities and modeled discharge as references.
2. On the [four pinned saves](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8083209442),
   freeze geography, sea level, channels and weather. Cross current versus fitted strictly
   downhill receivers with unchanged versus lowered passes. Use 1 + 9 + 90 years and
   100 × 1 yr. At years 1, 10 and 100 trace the same source areas to receiving lake,
   spill edge, terminal and mouth. Report gains and losses separately, including the pits
   at 50.2°N 45.8°E and 3.2°S 16.2°E, the Amazon, Great Lakes to St. Lawrence and
   Caspian tributaries. Compare connected paths through cells against independent boundary
   minima on a two-valley fixture. A false connection disqualifies the candidate.
3. Prefer D if it recovers ≥85% of C's positive outside-area reduction relative to burn
   alone, passes the development checks of G5 and preserves at least as many correct terminal identities as C.
   If neither preserves distinct paths, test the sparse multiple-crossing fallback below
   before allowing any loss of identity. If neither reduces outside area, stop Earth rollout.
   If receiver changes alone improve Amazon discharge error by <10% or introduce cycles,
   drop physical redirection from R1.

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

### Phase 1: Minimum Viable Solution (MVS)

Build a read-only pass provider first, then test release accounting independently.
Persist and evolve crossings only after the fixed case passes. Until then, all changed
paths are opt-in experiments. The MVS retains strictly downhill ordinary receivers and
the existing sediment transport law.

#### One outlet and a connected path

For adjacent cells i and j, let p be the existing passage in metres in the terrain datum.
Without new evidence use B = max(pᵢ, pⱼ). An accepted crossing has a floor F in the same
datum, independent of flow direction. Use min(B, F) in **both** directions, then raise
the result to the higher applicable glacier surface. Sea level moves independently.
Require finite values, a connected exit to a downstream reach or terminal, and an
attested valley path through every intermediate cell. A mapped outlet can cross a high
cell center. Do not infer a tunnel between unrelated low points. Reject ambiguous,
non-neighbor or one-sided links to baseline and count each reason. Use identical heights
in the hierarchy, spill-path reconstruction, breach search, optional river march and
inspectors. At a lowered crossing replace the climb term by max(0, pass − entry height)
using the actual connected entry, applying the existing cover and strength time cost.
A shared pass already open costs zero additional cut apart from the search tie-breaker.
Recheck the complete proposed path before carving.

Keep one strictly descending target array for ordinary runoff and catchment construction
as in [#1265](https://github.com/adubey/mantle-bloom/issues/1265). Apply spill edges only after collapsing lake members to bodies. Resolve a
tie by stable endpoint keys. Reject self-returning spills and verify a topological order
before any accumulation, including after a missing-key fallback. A failed order rejects
the proposed links and rebuilds from control. Count the failure even if recovery succeeds.
A symmetric sill may spill in reverse when the opposite side fills. Never force a reverse
flow against the head gradient.

Use a **new sparse crossing table** owned by the world, keyed by the two ordered
(plate ID, cell key) pairs, each int64. Store relative cut depth d (float64 m), a direction
hint for provenance and a path identifier. Missing record means no cut. No sentinel is
averaged into a floor. Resolve keys in batches against sorted plate keys, then check both
neighbor lists. A record represents geometry alone. Width, reach water and the cell's
rock remain where they are. For D store a single relative depth per keyed cell and
derive the pass from the higher adjusted passage. Never apply D and C together.

When two rivers cross a cell without joining, test a sparse list of paired entry and
exit ports with distinct downstream paths, as in the v2 comparison. Preserve each
incoming stream's destination. Assign local runoff once to the native catchment.
Contract paths with the same destination and no intervening branch or storage only.
If distinct paths need independent storage or the native solver cannot represent
them, leave those imports disabled and require a further design decision. A projected
display line cannot silently decide which physical branch survives.

#### G1. Release volumes and the two clocks

Separate regular spill during a wet slice from an opening storage release at time t.
Record the latter once at its outlet as V m³. Internal spill or merge transfers cancel.
A zero-duration flush may move existing volume and cannot generate new supply. Reconcile
orphan and cap releases with the same event log. Water already in the sea goes directly
to ocean settlement. A reach receives a pulse into its opening stock at t. For a
finite-duration event distribute V by interval overlap, never more than V in total.
Do not spread a pulse over the next arbitrary outer step.

For fixed travel time τ in seconds and continuous inflow I in m³/s over Δ seconds after
the event, set S₀ = prior stock + V and use the existing linear reservoir

    S₁ = S₀ exp(−Δ/τ) + I τ (1 − exp(−Δ/τ))
    gross out = S₀ + I Δ − S₁
    delivered = gross out × (1 − loss fraction)

Bound losses to [0,1]. Use the background discharge for the existing bounded τ, excluding
V/Δ. Forward the outflow over its actual interval. Split at events and refine the
downstream hydrograph until cumulative transfer converges. A 1 km³ pulse over one hour
would average 277,778 m³/s if entirely delivered. With τ = one day and no losses, a
single reach delivers only 1 − exp(−1/24), about 4.1%, in that hour. The rest stays
in `river_water_m`. Report interval mean discharge as delivered volume divided by elapsed
seconds, separately from background flow and event volume. Integrate nonlinear incision
and width growth over the hydrograph. Keep the erosion-only breach surge out of water
totals and disable duplicate surge work on an explicitly resolved pulse.

Run each temperature trial from identical opening stocks. Commit the accepted trial once.
At a confirmed mask handoff, reconcile lost lake ownership and ocean credit together,
rebuilding affected spill paths before the next physical interval. Test a second
zero-time reconciliation for idempotence. Do not initialize a genuinely dry river from
a cached flood on reload. Preserve legacy initialization only for missing state.

#### G2. What moves a floor

For C use the uncut bank reference Z = max(zᵢ,zⱼ) from current cell elevations.
Store d = Z − F, bounded to [0, 2,000 m] using the existing notch ceiling.
Reject imports outside the bound and count them. A zero cut has no effect. For D use the same update on each mapped
cell with Z equal to its own elevation, then rebuild its incident passes. At each
accepted interval recompute Z after tectonics. Common uplift moves the floor along
with the banks. Differential uplift may close a route. Recheck connectivity without
applying a second uplift penalty. For a connected outlet with downstream base b (next
connected bed, receiving lake level or sea datum), use

    F₀ = Z − d
    slope = max(0, F₀ − b) / reach length in metres
    incision = min(accepted lowering, max(0, F₀ − b))
    d′ = clamp(d + incision − infill, 0, 2,000 m)
    F′ = Z′ − d′

Here d is a **subcell relief estimate**. The river term uses the applied cell-mean
cut as a one-for-one proxy for additional relief, like existing channel memory.
The evolving mean Z′ already includes the terrain response. Limit additional fluvial
relief again against Z′ − b so the cut cannot drive an active bed below base level.
Leave pre-existing submerged troughs intact and suspend fluvial cutting while drowned.
At a flat or uphill-center spill use the connected water drop and length in the river
demand and drop limiter. Keep crust, cover and strength limits. Only an active crossing
with throughflow earns fluvial work. Propose the updated cut, split at changes in
base level, cover exhaustion or outlet switching, recompute routing and integrate
along the changing slope. Reject a nonconvergent trial without committing it.

Debit actual river removal once as cell area × `applied_river` (m³), with continental
fraction, through the existing erosion ledger. Never also debit width × length × incision.
Imported geometry and breach notches change unresolved relief only. Where a crossing
owns the notch, replace the corresponding legacy notch contribution and the channel
passage discount on that path. Keep channel depth and width for their existing other
consumers. Infill uses the placed sediment thickness and lake silt once each. Credit
the same deposition once to rock. Mobile cover is part of crustal thickness.

Glacial abrasion and overflow scour already contribute to `carved_m`. Associate
applied glacial relief with its own ice path only where resolved. Keep the ice-surface
flow graph and the RFC 0015 abrasion law separate. A retreat can expose a trough.
Wind, weathering and mass wasting move the mean or deposit debris, without inventing
a channel. Verify exposed and ice-dammed crossings independently.

On plate splits or merges translate **both** endpoints with the topology edit's
lineage map. On refinement choose the unique children crossed by the path. On
coarsening drop internal links and combine duplicate paths only when their endpoints
and downstream identity agree, taking the deeper valid record as a unit. Resolve
collisions deterministically. Invalidate deleted, ambiguous, sheared out of adjacency
or subducted links before reuse, with a reason count. New crust starts empty. Do not
resurrect a stale key. Remap extensive water and cover independently of invalidation.

#### G3–G4. Where generated channels come from

Compare three experiments against the shipped fill at equal age, keeping climate, initial
draws and all other controls paired. First test persistence of accepted existing cuts alone
(G3). Then test gradual spillway incision alone and with generation seeding (G4).
Use the G0 measurement of how many active rim edges each changes before interpreting a null.

- **Gradual incision.** An ordinary reach above the existing 5 m channel preference threshold
  may identify a path. It cannot by itself lower an unrelated rim. For a lake that actually
  spills, follow the controlling saddle to a lower receiving water level. Test spending
  the existing carve allowance incrementally there even if the whole path fails the
  current all-or-nothing test. Accumulate *work done* as relief on that crossing. Carry
  no unused time or credit to another path. Use the accepted wet spilling duration in Myr
  times the local rate in m/Myr. Consume remaining cover at 1,000 m/Myr before bedrock
  at 100–300 m/Myr according to craton strength. Subtract relief already cut through
  the cover. Stop at the next competing pass, loss of spill, downstream base or depth
  limit, then solve again. Share one time budget along a path, charging a shared segment
  only once. On that segment this replaces the legacy breach operation. Take the larger
  of the breach and river relief estimates for simultaneous work, never their sum.
  A constantly spilling 30 m sill at 300 m/Myr can progress 3 m in 10 kyr and 30 m in
  100 kyr if no other constraint binds. A dry interval earns zero.
- **Seeded paths.** Before the generation fill, try the same connected path only for
  basins with positive full-lake balance, using the existing 1 Myr initialization history
  as an upper bound. Require a continuous non-rising route including the last saddle.
  Feed accepted passes back to the fill search, then reroute on the final terrain.
  Keep the existing fill for unresolved basins. Record raised area, height quantiles,
  new initial crust and cover, and depression area by depth. No water, erosion flux or
  elapsed world age is created by this initialization. Seeding from cell relief alone
  would open paths through unsurveyed ridges.

**Measure the same land in every arm.** Use area × wet fraction for all sizes, including
lake ice, excluding ocean. Sum water-equivalent depth × area separately for volume.
Define the target as the control footprint of lakes with positive physical sill spill
during the measurement window, excluding cap, orphan and internal transfers. Track
footprints by cell lineage and area overlap. Report residual wet area on that footprint,
new wet area outside it, total lake share of land, terminal-basin area, count and volume
by size and aridity. Score equal-age endpoint reduction on the fixed footprint, with
zero control area reported as unscorable. Splitting a body cannot improve this metric.
This measures drainage of spilling lakes, **not** the number of falsely modeled lakes.
A fall in generated lake cover has no prescribed Earth-like lower bound.

### Refinement targets and conditional follow-ups

Carry these into the tracking checklist even if a narrower MVS ships. Each uses the
same three-iteration limit, paired controls and common schedules unless specified.
Independent refinements cannot rescue a failed MVS gate.

**R1. River direction and shape** (`paths`, [#935](https://github.com/adubey/mantle-bloom/issues/935)). Repeat the four-save G0 protocol and
the two-density generated comparison. Report direction relative to local grid axes,
straight turns (<5°), longest straight distance, and staircases (opposing turns ≥20°
returning within 10°), river count, drainage area, lake area and terminal changes.
Carried angular error on 997271774 cut straight turns from 60.10% to 44.69% but raised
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
leveling separately. Compare the control with limiting the drop against connected
water and reserving nearby eligible receiving capacity **before** removal. Scale
removal back to placed volume with provenance. Use the same world-sea connectivity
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
For area A (m²), cover H (m), water Q (m³/yr), incoming solid flux J (m³/yr), and
bare demand R (m/yr) from the current incision law, use

    exposed fraction f = exp(−H/H*)
    bedrock removal Eᵣ = R f
    cover entrainment Eₛ = 5 R (1 − f)
    available load L = J + A (Eᵣ + Eₛ)
    outgoing flux = L Q / (Q + A V)
    deposition D = (L − outgoing flux) / A
    dH/dt = D − Eₛ

This is a well-mixed reach approximation with effective settling speed V in m/yr.
At zero water settle incoming load locally and suppress river detachment. Bound erosion
by material available, slope and column limits. Include rain and water-routed weathering
in J once. Replace the river share of cover stripping. Solve coupled H and flux
implicitly in upstream order, splitting at exhaustion, re-evaluating slope and the
downstream flux along the trajectory. Test against a refined solution. Exposed patches
allow partial bedrock erosion with cover. A fully shielded patch contributes none.
Keep the continental share with both fluxes, use actual removal to grow channel relief,
and preserve lake capture, coastal spreading, non-river removal and cover consolidation.
No separate porous volume or abrasion by moving grains is assumed.

Start `H*` at 1 m and V at 1 m/yr as effective cell-scale design choices. For a 4,000 km²
cell and 1,000 m³/s, A V / Q ≈ 0.127, giving about 11% retention. This scale check uses
the old fraction for orientation. V is distinct from grain fall speed. Multiply V by
the nonnegative `river_deposition_multiplier` (default 1). Keep the existing 5× cover
contrast initially. Define `is_river_depositing` by D > Eₛ on river cells for geology.
Require bare-bed parity to rounding, exponential exposure, increasing deposition and a
change of sign of net deposition with rising load on a covered reach. Test 1 Myr against
10 × 100 kyr on a synthetic catchment with cumulative outlet load, bed change and cover
within 1% (1 mm absolute floor on height differences). Require G1–G2 closure, paired
land area, crust and mantle thickness, cover and deposition by pathway, and incremental
cost ≤ one measured downstream sweep. Retire the speed gate only on success. Otherwise
keep the existing transport. Consider a separate tools effect only if load-dependent
abrasion is still missing in the measured response.

### Fallback ladder, cost and saves

1. Choose the simplest connected representation passing G0. If D leaks between valleys,
   use C. If single paths lose branches, test sparse paired ports. If that fails,
   retain the native graph and restrict fixed geometry to verified Earth imports.
2. If moving crossings fail G2 or G6, disable evolution and keep only static Earth
   preparation that passes the fixed-geometry water and lake checks. No fixed cut
   survives invalidation. If G4 fails, retain the shipped generation fill. A narrower
   success does not count as acceptance of the failed scope.
3. If G1 fails, stop rollout. If both Earth representations fail, revise or withdraw
   the crossing proposal. Keep independently verified volume fixes separable.
   No fallback waives accounting, acyclicity or glacial erosion.

Budget one O(E) pass over neighbor links, batched O(M log N) key lookup for M
crossings among N cells and O(M) storage. Four int64 keys, one float64 depth and
two int32 fields cost 48 bytes per crossing, about 0.96 MB raw at 20,000 crossings.
Recomputing every climate step per spill would dominate this estimate. Reuse unchanged
geometry and localize event work. Measure median unprofiled wall time over three paired
runs on a fresh and a mature world. Budget ≤10% extra per step and ≤5% compressed save
growth. Measure generation time separately. Keep optimization work independent.

Version the optional table and its enabling flag. Missing state in legacy `.mbworld`
and `.bloom` loads means native routing and no new cuts. Preserve existing notch
fields, bypass settings, lake capture and stored water. Keep event scratch out of saves.
Only commit completed intervals. Test load, step, split, merge and save/reload against
uninterrupted evolution. Any later notch retirement must migrate plate dictionaries
and cached hydrology separately.

**Sensitivity.** Use `outlets` on the historical map with burn tolerance 10 m (5, 20),
river/outlet matching radii 20/30 km (half and double) and, only for the denser
HydroRIVERS arm, upstream area 10,000 km² (5,000 and 20,000). These are import choices
from the draft. Score false basin transfers and retained lake area. On development
worlds vary one at a time in `terrain` the inherited 5 m preference, 1 Myr history,
carve rates and 1:1 relief response by half and double within the depth bound.
Use `sediment` with `H*` and V at 0.1× and 10× and cover contrast at 2.5× and 10×
bare rock. Score regrowth, opening time, cover, outlet flux and runtime. All thresholds
are proposed engineering decisions. No field study sets these global constants.

## Detailed design (provisional touchpoints)

Paths below are relative to `backend/app/`, with hydroclimate modules under
`hydroclimate/`. All new work follows the relevant diagnosis.

| Work | Existing code to exercise or change | Tests under `backend/unit_tests/` |
|---|---|---|
| Generation and cell provenance | `world.finish_generation`, `synthetic_relief.drain_land`, `basin_fill.fill_overflowing_basins`, `initial_terrain.initialize_river_channels`, `gaps.py`, `quad_tectonics._open_rift` | `test_basin_fill.py`, new writer trace |
| Crossings | New table and resolver, `breaching.channel_passage_elevation`, `interface_pass_elevation`, `least_climb_to_ocean`, `breach_depressions`, `hydrology._lake_interface_pass`, `_spill_path`, `river_substeps.py`, `hydro_inspector.py` | `test_breaching.py`, `test_river_substeps.py`, new connected-valley fixtures |
| Catchment and water | `hydrology.compute_hydrology`, `_solve_lakes_self_consistent_temp`, `hydrology_routing._downhill_flow_target`, `_compute_flow_direction`, `route_river_reservoirs`, `lakes.build_lake_hierarchy`, `_catchment_roots`, `_acyclic_spill_outlets`, `_export_orphaned_storage`, `solve_lakes_prognostic`, `groundwater.py` | `test_hydrology_routing.py`, `test_hydrology_world.py`, `test_lakes.py`, Python/Rust parity via `_routing_rust.py`, `_lakes_rust.py`, `_spill_path_rust.py` and `backend/rust/` |
| Ice, coast and sediment | `ice_sheet.py`, `glacier_erosion.abrasion_depth_m`, `eustasy.update_sea_level`, `erosion.apply_erosion`, `river_incision.stream_power_demand_m`, `mobile_cover.strip_cover`, `geology.py` | `test_erosion.py`, `test_eustasy.py`, `test_glacier_rust.py` |
| Identity and saves | `world.py`, `surface_fields.py`, `sparse_quad_patch.py`, `quad_merge.py`, `persistence.py`, `npz_save.py` | `test_persistence.py`, new moving-boundary tests |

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
- Duration of spill stands in for the opportunity to incise. The relationship between
  cell-average removal and valley relief is uncertain. Test the depth response and
  the full-duration versus intermittent spill fixtures before attributing regrowth.
- A fixed forcing experiment isolates routing. It cannot establish sustained capture
  in evolving climate. Separate precipitation, melt, outlet release and catchment
  change on the Mackenzie, Nile, Yellow, Yukon, Indus, Ob, Amur and Columbia with
  one forcing held fixed per comparison. Report sea-level drift and ice replacement
  separately. Do not tune a channel to absorb a rain bias.

## Acceptance criteria

**Diagnosis first.** These are proposed tests. No gate has run for this expanded draft.

- [ ] **G0** Publish the matched inputs, four-save receiver × pass comparison, Earth
      alternatives, generated regrowth attribution, complete deep-cell trace, startup
      and historical ice findings. Record the decision for every source issue and the
      unresolved fraction of each measured change. Implement only supported branches.

**MVS gates.** Test the fixed geometry against G1 and the development part of G5
first. Check motion and erosion on fixtures before stepping the seven worlds.
Apply each relevant gate to the selected variant on both stated schedules,
then repeat the locked generated comparison once on the reserved seeds. Use matched
control settings. A missing baseline or absent positive fixture is inconclusive.

- [ ] **G1 — water.** For every step and whole run, absolute residual divided by the
      larger of 1 m³, opening stock and gross inputs ≤10⁻⁹ for each lake, river,
      land and ice ledger, retaining stricter existing checks. Internal transfers
      cancel. Zero new cycles, stranded overflow, unowned settlement and unlocated
      ocean export. No new storage on ocean nodes. Test a dry start, reverse spill,
      merge, split, cap, orphan and three-lake cascade. A failing-before pulse test
      at 1 h, 1 day and 100 kyr closes to 10⁻¹² relative on a single reach. With
      fixed inputs, integrated delivery plus losses and change of storage equals V,
      and cumulative delivery on a chain agrees within 1% under step refinement.
      Publish the [#811](https://github.com/adubey/mantle-bloom/issues/811) replay table and resolve or isolate each call-locked release.
- [ ] **G2 — erosion, including glaciers.** Removed rock equals placed volume plus
      explicitly booked sinks to 10⁻⁹ relative to throughput (1 m³ floor), separately
      for total and continental material. No new unplaced volume. Require positive
      applied incision under sustained flow, zero at dry outlets, infill and uplift
      tests, no double debit and no cut through downstream base. At fixed ice speed,
      thickness, available rock and slope, match control abrasion and scour to
      rounding, with positive warm sliding abrasion, zero at zero sliding, till
      delivery and a trough surviving retreat. Prove a glacier dam still raises the
      pass. Report coupled erosion and trapped-ice differences by basin.
- [ ] **G3 — generated response.** Over 1 Myr measure persistence alone. For a
      generated rollout the selected G4 arm must reduce wet area on the spilling
      footprint in ≥6/7 worlds with median reduction ≥25%, including any newly
      wet area outside the footprint as a penalty (subtract it from area saved).
      Report total area and all closed-basin changes without a global quota.
- [ ] **G4 — origin of the improvement.** Compare gradual work against persistence,
      then add seeding. Require at least one arm to pass G3 and cut median regrowth
      in lake share from 100 kyr to 1 Myr by ≥50% relative to paired positive control
      growth, with no increase where control growth is nonpositive. If no control
      grows, report that result and keep generation unchanged. Do not raise more
      land or add more initial fill volume than control. Prefer gradual work alone
      if both pass.
- [ ] **G5 — Earth.** In the matched historical 20 kyr test require ≤6 million km²
      outside, ≥0.70 million km² inside and ≥14/26 rivers within a factor of two.
      On both common schedules require lower outside fractional wet area than
      matched control, no new false connection between distinct reference basins,
      and ≥80% of burn-only wet area in each of Victoria, Tanganyika, Great Bear,
      Great Slave, Erie, Michigan, Huron, Superior, Ontario and Baikal where wet.
      Report dry controls explicitly and require ≥90% aggregate retention on the
      frozen polygon sample. Compare actual mouths and historical near-reach maxima
      separately. Median multiplicative error max(Q/ref, ref/Q) must improve over
      standard, with zero flow for a positive reference counted as a miss. List
      every >1.5× worsening. Keep 34,000 km³/yr and individual discharge matching
      as historical comparisons because delivery also depends on weather.
- [ ] **G6 — motion.** On two rigid plates and the first three development worlds,
      ≥90% of within-plate and ≥70% of cross-plate records present at each opening
      still resolve at closing. Report removed endpoints in the denominator and
      invalidate every stale key. No false connections after motion, refinement,
      coarsening, splitting, merging, shear or reuse of a removed key.
- [ ] **G7 — step and resource budgets.** On fixed terrain and forcing compare
      accumulated outlet lowering, rock transfer and ocean delivery over 1 Myr
      within 5% between schedules. Include a step longer than the spill episode.
      In coupled runs require the same direction of cohort improvement and median
      lake area within 25% and integrated ocean export within 5% between schedules.
      Normalize differences by the larger magnitude, both zero agreeing exactly.
      Verify runtime, save budgets, deterministic reload and old-save compatibility.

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
| Realistic delivery occurs only with v2's artificial transfers or ice replacement | Limit the claim to map preparation. Do not enable it in the evolving model. |

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
