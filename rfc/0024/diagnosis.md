# RFC 0024 — Evidence and diagnosis protocols

This appendix is part of [Lake & River](../0024-edge-river-channels.md).
Use the [shared settings](../0024-edge-river-channels.md#g0-diagnosis-before-implementation)
and [acceptance tests](../0024-edge-river-channels.md#acceptance-criteria).
Historical results describe the controls available at the time.

## Historical evidence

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
In [the clock sweep](../../analysis/issue811/README.md) hour-scale discharge spikes followed storage
loss. That study explicitly found no such spike at 100 kyr. Restrict the
timing claim to short steps unless the production comparison below shows
a material consequence. Today's solver already tracks lake overflow in m³ and integrates reach storage. It also divides
overflow by the outer interval before computing velocity, the optional incision march and a second
reservoir pass. Multiplying back by time recovers volume but cannot recover event timing.
In [#856](https://github.com/adubey/mantle-bloom/issues/856), drops at calls 3, 6 and 8 survived different warm-ups on seed 1789257378.
Its trace added up to six trial solves from the same opening state. Those totals cannot be
interpreted as six physical releases.

## Required measurements

### Control validity

(`budgets`). The [#1285 rock audit](../../analysis/issue1285/README.md#the-rock-residual)
found relative residuals of 10⁻⁵ to 2 × 10⁻⁵ on some controls and 2.185 × 10⁻⁴ on
seed 204924154, step 10, while cohort B closed to rounding. Before comparing any
variant, record the old and G2 definitions side by side on that seed and the seven
development controls, at 10 and 100 kyr to 1 Myr. Reconcile terminal lake silt,
knob transfers and roundoff by pathway. Track unexplained control residuals
under **Reconcile the #1285 live rock residual** at acceptance. Audit
both fluxes and final clipped inventories using G2. Stages 1–2 use the paired
G2 test. Absolute closure is required before Stage 3. Charge no baseline
repair to a variant.

### Feasibility

(`events`, `terrain`). On each development control count
transitions, repeated solves and simultaneous disconnected components per
10 and 100 kyr step. Include changes of owner, cover, ice limit, spill and
base. Report p50, p95 and maximum per connected component and globally.
Replay the opening outlet pairs without new cuts through the actual topology
edits. Measure how many could remain adjacent for 1 Myr, by writer and
relative displacement divided by initial spacing (<0.5, 0.5–1, >1). Publish
the survival ceiling before interpreting G6.

Estimate G3 and G4 background divergence with control against itself and against
the same control with a single +1 μm perturbation to the lowest stable-key
interior land elevation at initialization. Keep material and forcing fixed
and document this synthetic height adjustment. Run the same scorer on both
schedules for all seven development seeds. Publish all fourteen perturbed
net scores and corresponding differences in lake-share regrowth. If the 95th percentile of absolute net scores reaches the proposed 25%
threshold, treat G3 as inconclusive and revisit the metric before selection.

Use the same perturbation for each G7 metric on coupled controls, including
the 1 Myr cumulative exports and erosion, time-mean areas and relief.
Compute the 95th percentile absolute paired fractional difference per metric
and schedule over the seven development seeds. Freeze those noise estimates
before comparing variants. Keep time series and endpoint results separately.

### Timing and surge

On the seven development worlds cross native versus 1a routing with native
versus zero surge, using identical forcing and both schedules. Include the
short-step captures below. The native `LAKE_BREACH_EROSION_COEFFICIENT`
is 4,000 mm/yr per connected wet cell at the sink and again at a distinct
rim. Over the reference 62.5 km square this is about 495 m³/s equivalent
per cell at each injection. It is an erosion calibration, never a water
source. Track each injection, its downstream footprint, outlet demand
before and after material limits and total applied river volume. Estimate
the surge share by recomputing with only the surge zeroed at identical
opening state. Report transit losses and the timing × surge interaction.

At fixed volume, concentrating discharge reduces square-root work.
Removing the surge can further reduce erosion and leave more area wet.
Measure changes in receiver, release time, storage, loss, W, actual erosion
and wet area separately. Verify the 1a time correction against a refined
event reference. Report whether the timing-only arm changes any production
metric beyond G7 noise. If neither schedule shows an effect, claim only
the demonstrated short-step benefit. Retain the surge in 1a. For 1c
compare removal on managed paths to the matching surge-on arm using the
same predeclared candidate paths and also report the global knockout.
Require G7 and a reduction in median absolute outlet work error against
the refined **physical** hydrograph on both schedules. A pass establishes
agreement with that law only. It does not establish real outburst erosion.
Keep the surge and defer 3b if the comparison fails.

### Power screen

Before building 3b or committing to generated-world incision, evaluate the proposed law on the actual time-varying
controlling edges in the seven development traces. Use a disposable offline
calculation with 10 and 100 kyr schedules. For each G3 spilling body derive
from connected hypsometry the sill drop needed to remove 25% of its final
wet area at fixed bed. Include competing passes. Integrate available
power over its observed spilling intervals, including changing slope,
cover, strength and base, assuming no refill by sediment. Report achievable
drop, required drop and their ratio. Mark unreachable targets as failures.
Trace each body by overlap, counting lost lineage as zero projected gain.

At the resulting sill heights estimate the area that could drain, capping
each saving by its control area. Show the area share with ratio ≥1 and
aggregate projected saving divided by C. This deliberately optimistic
screen omits off-footprint penalties. Require positive projected savings
in ≥6/7 and a median ≥25% on **both** schedules before proceeding to 3b.
Repeat with the maximum G4b history for context only. If the screen fails,
skip 3b, G4a and G4b. Continue testing 3a and persistence alone. Never
retune the local coefficient to force the screen through. Show native
whole-column and proposed local rock volumes at the same rate, since the
inherited coefficient was calibrated on column totals.

### Geometry and receivers

(`outlets`, [#1274](https://github.com/adubey/mantle-bloom/issues/1274) and [#935](https://github.com/adubey/mantle-bloom/issues/935)).

Before inspecting outputs, publish the reference dataset version and hash, all
previously examined lake IDs (including all 132 in the historical sample), and the
development/acceptance split. All 132 historical lakes are development cases.
The 500–999 km² polygons are smaller than a typical density-4 cell. Report
them separately, multiplying intersection area by cell wet fraction (uniform
subcell occupancy). This cannot locate a lake within the cell.

Use **destination** as the independent observable. Before seeing output,
select uninspected HydroRIVERS coastal drainages with a unique mapped mouth
and an upstream trunk point at least five nominal cell spacings inland.
Take the first such point walking upstream along the largest drainage-area
branch, breaking ties by reach ID. Require a unique land cell there and no
competing reference mouth within two spacings of the outlet. Exclude basins
used in historical work, tuning or named river tests. Publish versioned IDs,
point coordinates, mapping, spacing and exclusions. Sort basins by SHA-256
of UTF-8 `0024/<terminal HYRIV_ID>` (decimal, no padding), cycling through fixed, moving-without-incision and moving-with-incision sets. Mask entire reserved drainage areas from selection maps,
aggregate metrics and tuning. Freeze all three sets before development. On the
moving Earth follow the original source and outlet land cells by lineage.
A lost or ambiguous endpoint counts as a miss for both the relevant map and
its reported coverage. Require at least 20 eligible drainages per set and
documented independence or defer validation. Evaluate each set once.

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
   terminal identities and modeled discharge as references. Fix 26 mouth
   matches before running the arms. Use [HydroRIVERS v1.0, p. 5](https://data.hydrosheds.org/file/technical-documentation/HydroRIVERS_TechDoc_v10.pdf#page=5)
   `UPLAND_SKM` for connected upstream area at the reach pour point. Exclude
   nested closed drainage. Track location and coastal ambiguity separately.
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
   absolute log upstream-area error by <10% or introduces cycles.

### Regrowth and terrain provenance

(`terrain`, [#1279](https://github.com/adubey/mantle-bloom/issues/1279) and [#1264](https://github.com/adubey/mantle-bloom/issues/1264)). Assign new wet area by
overlap with original fills, existing unfilled basins and newly created terrain. Record the
first change in the controlling pass after each terrain writer, ice advance, routing and
sea-level update. Cross fill on/off with saved-notch clamp on/off, keeping bypass and capture
fixed during stepping. Measure full-lake rain, catchment runoff, evaporation, carve demand
and actual overflow separately. Compare the generation gate with the in-step budget.
If most added area is newly created pits, prioritize the responsible writer. If existing
spilling outlets close or never progress, run the power screen. If net supply changes explain a rise
at fixed passes, test the climate partition separately.

Replay the year-zero Earth case from load through 20 kyr at 10 and 5 kyr. Log cell lineage,
creation step, plate, crust type, crust and mantle thickness and elevation before and after
boundary growth, gap fill, rift insertion, isostasy and deposition. Start with plates 14, 16
and 56 near [Malawi](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7831724440).
The two new cells were at −4,090 and −3,923 m after 10 kyr. Count and classify **all** inland
cells below −1,500 m at 20 kyr (historical count 21), including those with other origins.
Report before/after counts and a recommendation for each creation path. Never lower a rim
to hide a newly inserted pit.

### Startup and reversals

(`events`, [#754](https://github.com/adubey/mantle-bloom/issues/754), [#855](https://github.com/adubey/mantle-bloom/issues/855) and [#856](https://github.com/adubey/mantle-bloom/issues/856)). Use both [#811](https://github.com/adubey/mantle-bloom/issues/811) snapshots
(997271774 at 87.4 Myr and 910211954 at [220.2 Myr](../../analysis/issue811/README.md#second-save-seed-910211954-2202-myr-at-every-mode), SHA-256 prefix `bd487409`) plus `earth-etopo2022-settled.bloom`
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
Match bodies by area overlap. Compare the [historical anchors](../../analysis/rfc0016/),
behavior before [#632](https://github.com/adubey/mantle-bloom/issues/632) and [#661](https://github.com/adubey/mantle-bloom/issues/661) where compatible, and current control. D and E were
post-solve sublimation artifacts addressed by [#757](https://github.com/adubey/mantle-bloom/issues/757) and [#758](https://github.com/adubey/mantle-bloom/issues/758). Treat them as regression
checks. Classify each remaining reversal by first writer, water destination and whether
glaciers led, followed or were independent. Compare trapped ice against open valleys at
matched climate and surface slope. Report volume ratios and lag-one change correlation.
A fixed chain advancing one link per call requires in-slice propagation. A jump that
disappears with a fixed mask or ice state requires correcting that handoff first. If
no event reproduces, preserve the negative result and skip that mechanism's patch.
