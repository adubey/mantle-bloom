# Lake & River research plan

[Which phases depend on each other?](../0024-edge-river-channels.md#phases-and-dependencies)

Only [Phase 1](reporting.md) is up for acceptance. The studies below
preserve the questions from all nine issues. Each needs a separate
decision, budget, controls and success criteria. The links to the
[earlier research draft](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/experiments.md)
preserve its detailed designs without adopting its proposed thresholds,
validation seeds or implementation schedule. G0 meant investigation,
G1–G7 were checks, and R1–R3 were refinements.

## Delivery sequence

### Phase 2. Independent investigations

- **2A. Which outlets are reachable?** Start with [the access pilot](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md#access-pilot)
  after exact replay. Fund the detailed log here if the Phase 1 probe
  proved sufficient on its own. Measure the unknown share before choosing
  coverage targets. If it stays large, publish the limit. Do not use
  a destination score to judge the startup report.
- **2B. When does the water arrive?** Compare constant flow and
  short pulses through the same reaches and lakes. Use the
  [two-reach example](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md#when-averaging-creates-a-spill) without
  waiting for 2A. Use Phase 1 accounts to check whether the error
  changes release, storage or erosion in real worlds. If a defect
  does not reproduce, keep current timing. Investigate reversals
  after reload with fixed masks, then fixed ice, then both.
- **2C. Where can a river go?** Two teams can start separately.
  Compare fixed Earth crossings offline to valley-bottom passages with
  identical forcing and receiver rules. Score named mouths and lake
  area together. Separately identify the first writer that creates
  the Malawi pits and distinguish new pits, closing sills and runoff
  in the generated-world regrowth study. Keep existing generation
  fill as the control. Neither study needs a new timing solver.

### Phase 3. Two model experiments

**Routing time** (earlier stages 1a–1c) and **fixed Earth outlets**
(stage 2) can proceed in either order after their own evidence
checks. Hold the other behavior fixed in each comparison.

For timing, compare delivery at fixed speed first. Only test a new
speed law if the simpler solution fails to explain the evidence.
Test the artificial erosion surge separately, including its interaction
with timing. Require water and ice balances, convergence under smaller
steps and a measured improvement at acceptable cost.

For outlets run paired solver builds with verified paths. Compare a shared crossing on each cell boundary with
one low passage per cell. Keep the simpler method if it preserves
separate lakes and correct destinations as well as the alternative.
Reject either if a better map hides a worse river. Keep existing
outlets if neither passes. A combined release needs a new paired
comparison.

### Phase 4. Moving outlets

Establish persistence through motion, burial and retirement first
(3a). This brings the timing, terrain and access studies together.
Require [the rock audit](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/diagnosis.md#control-validity)
to explain the #1285 residual before moving material. A failed audit
leaves the fixed-world studies usable. Consider managed cutting (3b)
only if persistent outlets stall under positive supply, available
power is sufficient and the surge question is resolved. Reconcile
excavated rock with storage and export. Retain persistence alone if
cutting fails.

### Phase 5. Generated planets

Compare eligible variants to the shipped fill on untouched seeds
at matched ages and at least two step sizes. Check lake regrowth,
correct destinations, pass survival, water and rock budgets and
cost together. If the changes only move errors elsewhere, retain
the control. Changing generation needs a separate result.

### Independent refinements

River direction (R1) can be studied with fixed terrain. A display-only
curve must preserve endpoints and flows. Coastal sill tests (R2) can
start from the controlled exposure study without waiting for incision.
Require conservation before accepting a breach. Sediment and valley
fill (R3) can start with synthetic transport tests. Coupling sediment
to managed cuts requires a shared rock account and evidence from
Phase 4. No refinement substitutes for a failed prerequisite.

## What the nine closures promised

The [issue map](../0024-edge-river-channels.md#work-carried-forward)
links to the closing comments. The items below are outstanding
deliverables, not a claim that the model has changed. Preserve
the original controls, a reproducible script and a findings summary
for each study. If an input is lost, label the replacement and keep
historical reproduction open.

### Startup and reversals

**[#856](https://github.com/adubey/mantle-bloom/issues/856).** Use the
[accepted solve](diagnosis.md#first-decision) on the two post-#758
saves. Report whether a spill moves one link per call and identify
the mechanism or establish that the transient is absent. Repeat
with 0, 5, 10 and 20 daily warm-up calls followed by ten hourly
steps, retaining all warm-up events. Compare both time since load
and absolute call number. Isolate orphaning, both cap tiers, trapped
glacier storage and the next sea-level update. The warm-up matrix
is a separate 2B study beyond the Phase 1 zero-warm-up sample.
An unresolved chain stays open.

**[#754](https://github.com/adubey/mantle-bloom/issues/754).** The earlier
D and E reversals were traced to lake-ice sublimation. Keep one
step-by-step regression through the fixes for #757 and #758. Revisit
A and F on 910211954 and the eight checkpoints on 317739385 at
100 and 10 kyr. Compare equivalent histories before #632 and #661
where compatible. Track water, hierarchy, spill targets, breaches,
caps, ocean masks, calving and ice. Classify each event as a defect,
numerical artifact, physical response or unresolved. Report where
glacier movement leads or follows, what that implies for RFC 0015
and #552, and which old RFC 0016 windows remain useful as tests of
land storage. A startup comparison cannot replace this history.

### Spill volume and discharge

**[#855](https://github.com/adubey/mantle-bloom/issues/855).** First test
whether a change is still needed and whether it can be bounded.
Inject a known one-off volume into a reach. Keep released volume,
change in reach storage, losses, delivered volume and interval-mean
discharge distinct. At hourly and daily steps require mean discharge
times duration to recover the volume at that reporting point.
Close lake and land accounts to the issue’s residual target below
10⁻⁵. If a fix is warranted, require a regression that fails before
it and a table against detached `origin/main` for **both #811 saves**
at hour, day and 100 kyr. Include peak rates and integrated volumes.
Hold affected short comparisons for #1475. Any broader timing
redesign needs its own Phase 3 decision.

### Passes and ice

**[#1274](https://github.com/adubey/mantle-bloom/issues/1274).** Compare
ordinary node passages, boundary minima and connected routes through
each cell against fine-scale drainage at matched resolution. Repeat
on the same generated seeds across densities. Report false ponding,
inland sink recall, area, basin counts and sensitivity to grid size.
[The through-cell study](https://github.com/adubey/mantle-bloom/issues/1274#issuecomment-7865155901)
found dams in raw ETOPO itself. Use conditioned channels and observed
sinks as independent checks. At matched hollows contrast bed passes
with ice-surface slopes, blocked caps and actual ice motion. Report
which traps survive refinement before proposing a new pass rule.

### Regrowth after generation

**[#1279](https://github.com/adubey/mantle-bloom/issues/1279).** Repeat
the step-30 census on the earlier run with both the supply gate and
cut clamp relaxed. Separate never-drained hollows, reclosed fills
and new pits. Record runoff, aridity and the first terrain writer.
On the original four seeds and then untouched seeds compare shipped
[#1285](https://github.com/adubey/mantle-bloom/issues/1285) fill with
eligible incision, including separate gate and clamp controls.
Compare lake share at steps 1 and 30 on the 10 kyr schedule and
at matched ages on a second schedule. Report retained closed basins,
area and height of terrain changes, water and rock balances. Keep
fill if cutting fails. Track the dry-climate discrepancy separately
from the drainage choice.

### Inland pits

**[#1264](https://github.com/adubey/mantle-bloom/issues/1264).** Replay
the original ETOPO save from load through two 10 kyr steps. Trace
11.57°S 35.33°E and 9.52°S 33.21°E at insertion, before later
deposition overwrites the reason. Record plate IDs, step, crust and
mantle thickness, and whether boundary growth, gap fill or rift
insertion created each cell. Classify the other 19 reported inland
nodes below −1,500 m. Publish the script and counts at load and
after each step in `analysis/`. Repeat before and after any proposed
fix and at a second step size. Identify what a continental rift
would need to avoid the pits. Tectonic changes require a separate decision.

### Coastal spillways

**[#835](https://github.com/adubey/mantle-bloom/issues/835), R2.**
Recover the [fixed-datum diagnostic](https://github.com/adubey/mantle-bloom/blob/aa362d36/analysis/issue835/README.md).
Compare exposed and sheltered 0.5, 1 and 6 m sills at two densities
and 5 and 10 kyr steps. Trace wave attack, relief limits, rebound
and deposition separately. Reconstruct seed 407 from 0.6 to 0.7 Myr
and through the next coastal interval. Track both old and recomputed
spill paths. Report when the 276,240 km² component reconnects under
the simulation’s ocean rule, or how long it stays isolated. Require
a justified breach interval, closure of water accounts and a destination
for every removed rock volume. Defer new wave or tidal physics.

### Sediment and cover

**[#367](https://github.com/adubey/mantle-bloom/issues/367), R3.** Test
SPACE transport on the river pathway. Match bare-bed erosion with
zero load, calibrate settling and cover scales, and test exponential
bed exposure as cover thickens. Verify increasing deposition with
load and the change from entrainment to deposition at capacity.
Conserve rock volume and continental provenance through lakes, coasts
and declared sinks. Compare one 1 Myr step with ten 100 kyr steps
for elevation, cover and outlet flux under predeclared tolerances.
The optional abrasion by moving sediment needs separate evidence.

Any implementation must replace speed-based retention, migrate
channel growth, riparian classification and budgets, retain old
saves and the deposition multiplier’s meaning and default, and update
the model documentation. Publish a paired replay against `origin/main`
with land area, crust and mantle thickness, cover, deposits by pathway
and runtime. Keep the added cost within one downstream sweep. The
proposal alone cannot satisfy the original implementation criteria.

## The two pits

[Why do rivers run so straight across smooth plains?](https://github.com/adubey/mantle-bloom/issues/935)
A river on a grid has only a few directions to choose from.
[One experiment](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041)
compared three ways to pick the next turn. All three favored existing
channels. Otherwise the original rule sent water to the lowest neighbor.
Two alternatives estimated the slope of the surrounding land. The
first took the closest available direction downhill. The second
remembered how far it had missed and compensated on the next turn.

On the Earth map, the rivers bent a little more. The surprise was
where they ended.

At year 100, **two inland pits accounted for 12.57 million km² of land
that had lost its route to the ocean**. Both pits had outlets in the
original run. Both lost their outlets under the new routing rule,
with or without memory. Yet over the century the version with
memory delivered **0.24% more water** to the ocean than the original
and 0.02% less than the version without memory.

The map shows where a drop could go at year 100. The counter adds
up everything that reached the sea over the whole century. Did the
pits spill for 99 years and close in the last one? Or did other rivers
deliver enough extra water to hide the loss? Neither number tells us.

**[#935](https://github.com/adubey/mantle-bloom/issues/935), R1.** Use the
[four pinned inputs](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8083209442)
and matched seeds at two densities. Change receiver choice and pass
height separately, then together. Hold weather and geography fixed.
Score directions against lattice axes, long straight runs, staircases,
river count, lake area, basin gains and losses, outlet state and mouth
discharge at years 1, 10 and 100. Compare routing with terrain
roughness. Keep display-only changes separate. Reject a smoother
route that silently captures a different basin.

For [#935](https://github.com/adubey/mantle-bloom/issues/935)
reconstruct the original and both alternatives on the same Earth save
and 100-year schedule. All three used `e06cc0dd`. Pin driver and
switches separately. Compare original to slope fit, then fit with
and without memory. Locate the first change of destination for each
pit and trace cumulative export. The account-level comparison needs
Phase 1. If the inputs cannot be recovered, label a replacement study
separately.

## Historical evidence

[#1239 closed with a playable map](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-8212991311).
It did not verify the isolated effect of minor channels on lake counts
by size over 100 years, all Great Lakes inflows through the St. Lawrence
or agreement of every displayed river. Report these separately in
the Earth comparison. A better starting map cannot establish stability
under changing weather and terrain.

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
205,604. The Ganges–Brahmaputra worsened. The [Nile comparison](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-7851100370)
moved from 1,822 m³/s with depths alone to 13,248 against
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

## Earlier design notes

These links point to the last full draft at
[3bc25a94](https://github.com/adubey/mantle-bloom/commit/3bc25a94f41c9221a25d16e0e3d510eb01300316).
The current phase map supersedes its sequencing. Revisit the evidence
before proposing any of these designs for acceptance.

| Topic | Research draft |
|---|---|
| Measurement and costs | [Protocols, factorials and controls](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/diagnosis.md#proposed-studies-after-phase-1) |
| Delivery and storage | [River and lake handoffs](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/water.md) |
| Channels and incision | [Pass geometry and cutting](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/outlets.md) |
| Terrain | [Material accounting](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/material.md) |
| Independent studies | [River shape, coastal sills and sediment](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/refinements.md) |
| Validation | [Earlier experiments and gates](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/experiments.md#provisional-physical-gates) |
