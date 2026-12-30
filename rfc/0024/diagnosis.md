# RFC 0024 — Evidence and diagnosis protocols

This appendix is part of [Lake & River](../0024-edge-river-channels.md).
For the current decision use the [reporting schedules](reporting.md#schedules-and-cohorts),
the run budget, destination coverage and the startup comparison. The other studies are [future work](experiments.md).
Historical results describe the controls available at the time.

| Question | Procedure |
|---|---|
| What must Phase 1 measure? | [Cost](#run-budget) · [Destinations](#destination-coverage) · [Startup](#startup-comparison) |
| Can we tell when water arrived? | [Reach evidence](#reach-timing-evidence) · [Work](#work-test) · [Arrival](#measuring-arrival-time) |
| What would justify changing the model? | [Noise controls](#noise-controls) · [Timing](#entry-to-stage-1a) · [Cutting power](#power-screen) · [Outlets](#geometry-and-receivers) · [Regrowth](#regrowth-and-terrain-provenance) |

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

### Run budget

Plan **about 21 worker-hours for one full attempt**. The limit is
**60 worker-hours for all Phase 1 work combined**, including pilots,
failed attempts, generation, I/O and verification. Stop for owner
review before a batch would take the projection over that limit.
Three full attempts would cost about 63 hours even before extras.

The [profiling report](../../docs/profiling.md) measured 6.82 s per
10 kyr step on a young world. Two [100 kyr calls](../../docs/profiling.md#two-100000-year-steps)
took 22.08 and 81.98 s with different settings including 1,000 yr
lake slices. Ice took 90% of the slower profiled call.
[Six lake solves](https://github.com/adubey/mantle-bloom/issues/1422)
took 1.82 s per traced fine step. These measurements cannot predict
the cost of the independent checks on mature saves.

Use 7 s for a fine call, 52 s for a coarse call and provisionally
7 s for an hourly or daily call. Allow 10 s per offline pass including
comparison. These are planning assumptions. Replace them with pilot
measurements. Run each case unwrapped and wrapped. Only the wrapped
run generates a snapshot. There is no separate disabled build.

| Cases per arm | 10 kyr | 100 kyr | Hourly or daily |
|---|---:|---:|---:|
| 14 generated worlds, 1 Myr each | 1,400 | 140 | 0 |
| Shipped setting on seven development worlds | 0 | 7 | 0 |
| Four startup saves | 40 | 4 | 200 |
| Two extra repeats at each of two checkpoints | 4 | 4 | 0 |
| **1,799 cases** | **1,444** | **155** | **200** |

This gives 3,598 live calls (10.87 hours) and 3,598 offline passes
(9.99 hours). Until the meltwater check passes, defer the 200 short
cases per arm. That saves 400 live calls and 400 offline passes,
leaving **18.98 hours**. Charge any new parity checks or reruns on
the corrected build to the same 60-hour limit. No cost here authorizes
future studies.

#### Access pilot

Start with the fixtures. Inspect the first 10 kyr and 100 kyr calls
of the first development world before building the full replay tool.
Use the forest, actual passes and existing `diagnostic_trace` from
the returned trial alone. Keep this exploratory run separate from
parity. Estimate how much posted volume has a reachable rim, how much
faces a definite barrier and how much lacks evidence. Give a range
for expected coverage. The legacy trace cannot supply the full
denominator. Never score it as a release result. If 90% looks out
of reach, review the missing measurements before expanding the work.

Once the harness exists, time the first ten calls on each schedule
on that seed. Sample each startup duration and the shipped setting.
Include path searches, high-precision sums and the independent oracle.
Record trials, slices, peak RAM, scratch and retained bytes. Reprice
the remaining cases before running the other development seeds.
Then freeze the scorer and open one untouched validation block.

#### Timing sample

Time three paired repetitions of **only the first call** at both 10
and 100 kyr on the first development seed and the 997271774 mature
save from #811. Count the original call once. Reload the same input
for each repetition. Report the [runtime and storage measurements](reporting.md#runtime-and-storage)
at each checkpoint and duration.

#### Revision budget

Allow at most three scored attempts per check under the shared cap.
A revision followed by a new scored comparison consumes an attempt.
Rerun only affected checks. Reuse frozen outputs for unchanged inputs
and computation. Require a full comparison if a change can alter
captured state or the population being scored. When validation informs
a revision, use the next [reserved block](reporting.md#schedules-and-cohorts)
on both schedules. Stop if time, attempts or reserved blocks run out.

### Startup comparison

Use the proposed `bin/debug/lake_river.py` commands in order.
`capture --suite startup` runs each live pair and writes the snapshot
manifest. Run `reference`, `report` and `compare` on that manifest.

For [#754](https://github.com/adubey/mantle-bloom/issues/754), [#855](https://github.com/adubey/mantle-bloom/issues/855) and [#856](https://github.com/adubey/mantle-bloom/issues/856), use both [#811](https://github.com/adubey/mantle-bloom/issues/811) snapshots
and the two settled worlds below. These private files are unavailable
for public download. Resolve each from the standard
saves library with `bin/b2_saves.py resolve <filename>`. Verify
SHA-256 before loading. Keep the ice-age cycle off.

| Input | SHA-256 |
|---|---|
| `mantle-bloom-seed997271774-87400000y.bloom` | `07971ee25cdbc364cd887ea8f4fffc69ceed49b1933d09ea38e3864ea95328b8` |
| `mantle-bloom-seed910211954-220200000y.bloom` | `8a51374c6b95335db7642be356b064d8237b2262909c3b4771fffa5cb8de43ed` |
| `earth-etopo2022-settled.bloom` | `52e4c0c473c6d2a6aaa421fa87677c2e476fb628d17ac68fb1e99ad74cb6377a` |
| `made-up-seed1789257378-settled.bloom` | `a2fcecca5307179d9e6269005516f4ae60f16916564e4a10b6b9aba6d4788d49` |

The 220.2 Myr file is a conversion of the #811 save (legacy SHA-256
`bd4874092efc805e8b174e115fe567c82d35fc2ee606686938b5b6eb96b060d2`).
[That world](../../analysis/issue811/README.md#second-save-seed-910211954-2202-myr-at-every-mode)
lost 10% of 82.9 million km³ of glacier ice in 200 daily steps.
Use it as a stress case only. Ice and sea-level evidence is provisional.
If a file is missing, leave its historical comparison open. The first
development world at 1 Myr can test the harness in its place.

**Start every schedule from a fresh reload, with no warm-up.**
Use paired control and capture runs on the same revision with the
same settings and random state. Record the wind mode and use the
diagnostic wind setting for the [#856](https://github.com/adubey/mantle-bloom/issues/856)
comparison. Keep a separate result for each save.

| Question | Schedules | What to compare |
|---|---|---|
| What changed over 100 kyr? | 10 × 10 kyr and 1 × 100 kyr | First call separately, then cumulative transfers and final stocks at 100 kyr |
| What changed in the first day? | 24 hourly and 26 daily calls | First 24 hours against the first daily call |
| Does the drop follow the call number? | Reuse those short runs | Compare calls 1–24 by index, including 3, 6, 8, 13 and 23. Use days 25–26 for follow-up only. |

Call 13 **after ten warm-up calls** and call 23 **since load** can be the
same event. Keep both indices in the [warm-up study](#startup-and-reversals).
A repeated call number suggests a mechanism to investigate. It cannot
by itself establish a cause.

**Prerequisite for the short runs.** Compare integrated glacier and
bare-snow releases in water-equivalent m³ with their respective
first-sweep inputs plus direct ocean supply. Separate rain on ice
and report unresolved margin amounts. `meltwater_m3_per_yr` divides
by max(years, 1) while routing multiplies by elapsed years. With
100 m³ released in half a year only 50 m³ reaches routing. Test the
current arithmetic at hourly, daily, half-year and annual durations.
Track the conversion as a separate model defect. Require a separately
validated fix that accounts for all 100 m³ at every duration in a
lossless fixture for each source before running either short schedule.
Pin the corrected build for both arms and repeat parity there.
Until then report only long steps. Leave the short comparison pending.

**Deliverable.** List each call's opening and closing stocks, change
in lake volume, posting order, displacement and handoffs. Trace the
first change, largest drop and each historical event window to a
recipient, reclassification or explicit residual. Use only the returned
temperature trial. Include a row if no drop occurs. For each comparison
show matching and differing events and which cannot be reconciled.
Withhold timing claims if source volumes disagree. A missing save,
failed parity or incomplete schedule leaves that comparison open.

Show the [reload adjustment](reporting.md#the-river-at-reload)
between persisted and initialized river stock before the first
physical sweep. A first-call outflow can draw on initialized water.

### Destination coverage

Freeze these comparisons before inspecting either cohort.

| Question | Compare | Consequence of disagreement |
|---|---|---|
| What did the control do? | Report against live outputs and the separate [reference replay](reporting.md#two-offline-passes) | Fail P1-accounts for a missed or misreported event |
| Did the control follow its own rule? | Actual settlement against independent native reconstruction | Record a model defect even if the report passes |
| Could water reach that outlet? | Actual source and selected path against [hydraulic access](reporting.md#access-to-the-outlet) | Distinguish a proven obstruction from incomplete evidence |
| Would another rule change the basin? | Grade versus channel preference | Defer this #935 and #1274 sensitivity to extended diagnosis |

#### Reconstruct the native route

Use an independent implementation with the same lake elevation, prior
channel depths, ocean mask and neighbor order. Among strictly lower
neighbors choose the deepest channel strictly over 5 m. If none qualifies,
take the lowest neighbor. Keep the first in native order on exact ties.
Distance plays no role. Ocean cells and pits initially have no target.

Rebuild the hierarchy on the native passes. Apply the acyclic floor
overrides for source routing, then separately reconstruct the final spill
and floor overrides for overflow. Resolve cycles and non-storing nodes as
in each sweep. Check the wet precipitation path separately. Follow actual
volumes through storage and loss to first settlement. Compare requested
target, effective edge, first recipient and later correction individually.
For an internal credit check the route through the far cell
to the credited pool as well as the outlet itself. A volume in transit has a
known handoff but no invented arrival. Keep it in the arrival audit.
Use neither display paths nor the observer's answers as inputs.

#### How much should the river release?

Compute the expected transfer E independently at each floor bypass,
even if the river reported no outflow. Use the reconstructed graph
and storage rules above. For each reservoir sweep rebuild opening
stock S, including [initialization](reporting.md#the-river-at-reload),
and incoming volumes by class. Start from the supplied forcing and
propagate expected releases in sweep order. Reconstruct residence
time τ from the effective edge length and the sweep's discharge input
using the [native limits](../../backend/app/hydroclimate/hydrology_routing.py).
Use great-circle length in metres (minimum 1 m) divided by
0.19 × Q^0.29 with Q in m³/s. Clip τ to 1 s through one model
year and use the upper limit for nonpositive Q.
Never infer it from the observed closing stock.

On a storing reach let x be elapsed seconds divided by τ and
d = 1 − exp(−x). For x > 0 and total incoming volume I, in m³,

- expected closing stock = S × (1 − d) + I × d/x,
- gross release from opening stock = S × d,
- gross release from each incoming class = its volume × (1 − d/x).

Use `-expm1(-x)` for d and the small-x limit for the passing
fraction (x/2 to first order). A zero-duration storing reach releases
nothing. A non-storing land reach passes the entire opening stock
and input. Apply clipped runoff loss to runoff and prior water,
including released stock, and clipped melt loss to melt. E is the
sum **after** losses. Treat terminal settlement, drowned stock and
the separate wet precipitation path under their own native rules.
Check both river sweeps separately. Use observed stock and losses
only for reconciliation. At a mismatch show the first divergent
reach and distinguish its effects downstream from new defects.

#### Count each handoff once

Freeze candidate amounts in the reference replay before reading
the report. The unmodified control supplies call outputs for parity.
It does not expose per-slice state. Use the separate replay's changes
in stocks and accounts to identify native amounts O, including floor
bypasses and unbooked credits. Compute amounts due E independently
from the inputs and measured boundary states below. Keep both even
when one is zero.

Match by source account, activation, sweep and supported time window
**before** comparing outlets and recipients. Pair the same source debit
only once. Preserve expected and observed destinations, matching common
routes first and pairing any identifiable redirected remainder. Never
offset unrelated debits or match across activations. For inseparable
splits use bounds over feasible pairings and withhold uncertain credit.
Collapse holds, retries, returns and reissues. Count a later spill
from a different storage account as a new handoff. Exclude proven bookkeeping, mask changes and artificial
disposals. Include the source sweep's floor bypasses even when there is
no lake posting. Check three quantities independently.

- **Amount due.** Reconstruct the **native** active outlet and expected
  volume E independently of the posting being tested. Do this before
  checking phase or physical access. For a full lake use the combined
  liquid and lake-ice column in water-equivalent m³. Take the positive
  part of opening stock plus fresh inputs and matched native credits,
  less withdrawals, loss, other disjoint commitments and closing capacity.
  Keep even a blocked upstream credit here. Only the separate
  [physical calculation](reporting.md#can-a-blocked-credit-cause-a-second-spill)
  restricts what that credit can support downstream. Split at changes
  of capacity or ownership. For floor exits use the [independent river
  calculation](#how-much-should-the-river-release). Separate opening
  excess from ongoing supply. A reachable exit alone implies no volume.
- **Amount accounted for.** With expected E and native O count
  max(E, O) once. Keep the unmatched difference unresolved and
  publish the signed discrepancy. A missing observation of a real
  event fails P1-accounts. A native deficit faithfully observed
  is a model finding. For the matched min(E, O), test mobile liquid
  and access to the actual recipient. If the native choice differs
  from the independent rule, flag that mismatch separately from
  physical access. Never count the same amount twice for two defects.
- **Uncertainty.** Bound volume in **handoff m³**. Starting at each
  activation, propagate an upper bound for the first distinct exit
  from opening stock, fresh inputs and possible receipts, less proven
  non-transfer sinks. Count the unresolved portion at that hop and
  carry possible receipts into later accounts. Deduct a matched amount
  only at its own hop. Do not add the same opening volume on successive
  passes. Holds, returns and reissues belong to the original hop.
  For alternative paths maximize the sum of handoff volumes over
  feasible allocations with a shared source budget. Use the time-ordered
  graph of activations and possible receipts. A conservative finite
  upper bound is acceptable if labeled. If a cycle, unknown topology
  or missing limit prevents bounding the number or size of subsequent
  handoffs, withhold the score.

For example, 6 m³ can leave A for B and later B for C. Both exits
are uncertain. With 90 m³ certified elsewhere, coverage is at most
90/(90 + 6 + 6) = 88.24%. A hold followed by reissue of the same
6 m³ to B yields 90/96 = 93.75%. Only the second case clears 90%.

#### What the percentage means

For every candidate amount classify each portion once.

| Class | Requirement |
|---|---|
| Verified (V) | A matched amount, enough mobile liquid and a path from source to observed recipient |
| Blocked (B) | A matched amount that demonstrably lacks liquid or a traversable path under the recorded conditions |
| Unresolved (U) | Everything else, including missing evidence, unmatched volume and conservative upper bounds |

A failed search on an incomplete graph proves nothing. Require a
known obstacle on every admissible route or a definite liquid deficit
to count B. A known wrong destination is a model finding regardless
of class. No blocked or unresolved water earns hydraulic work,
delivery or a physical rate.

**Every score is conditional on the native opening state of each world
step.** Carry physical constraints [through the entire step](reporting.md#where-does-the-blocked-water-go).
Start the next check from its recorded opening state. Label all sums
as conditional checks of individual transfers. They cannot certify
the history of a parcel or cumulative physical delivery across steps.

For every cohort and schedule publish three distinct results.

1. **Reporting coverage** = (V + B) / (V + B + U). Require ≥90%
   separately in development and validation on each matched schedule.
   Use the lower bound if allocation is ambiguous. An empty or
   unbounded denominator is inconclusive. At 75 verified, 20 blocked
   and 5 unresolved m³ this volume score is 95%.
2. **Verified delivery within a step** = V / (V + B + U), 75% in that example.
   Publish B and U in m³ and as shares. Flag B above 10% for model
   diagnosis without failing a faithful report. A claim covering all
   choices in those steps requires full verification and zero recipient
   mismatches. Also publish gross native postings including repeated
   visits as a separate accounting diagnostic.
3. Report unique tier-cap, ice-only and closed-root disposal with no
   physical crossing **outside** the hydraulic denominator. Also publish
   the fraction of unique water affected by such disposal. Within a
   call follow each origin to its final disposition, counting the union
   of hydraulic and disposal volumes once. A rim spill followed by cap
   disposal enters the hydraulic test for the first hop and this union
   only once. Use the upper affected fraction for inseparable shares.
   Sum per-call volumes over the schedule. Publish known disposal
   alongside the hydraulic result. Above 10% flag high disposal and limit
   interpretation to verified hydraulic transfers. A high known share
   does not fail reporting. If the fraction cannot be bounded, withhold
   the disposal fraction and any interpretation of the combined
   system. Keep the verified subtotal. A zero union is empty.

#### Can one wet world carry the test?

Freeze three floors before the pilot. In each seven-world group on
each schedule require ≥90% pooled reporting coverage, ≥6 of 7 worlds
individually at ≥90%, and ≥90% of sending basins at ≥90% each.
A river carrying 91 m³ can pass the volume test alongside nine
unresolved 1 m³ streams. Only one of ten basins passes.

Count one sending basin per world and call for each native drainage
leaf with a candidate exit, including a floor bypass. Identify leaves
from the input hierarchy and floor catchments independently of postings.
Assign each outgoing hop once to the basin containing its departure
cell. Group repeat exits there. Use the same V, B and U volume score
within each basin. For ambiguous pooled exits count every possible
sender as unresolved for this test, retaining the shared volume only
once in the pooled score. Withhold the count score if senders cannot
be bounded. List dry and other no-candidate basins and their areas
separately. These tests cannot establish how much land lost access
to the ocean.

Use gross `lake_cap_overflow_m3` and `sea_cap_overflow_m3` in the pilot
to flag large disposals. Never substitute gross counters for the union.
Show historical starts separately. Future timing studies have their own threshold.

## Proposed studies after Phase 1

All work below needs a separate decision. The reporting fixtures
above use hand-computable cases. They do not authorize comparative
runs of alternative routing or timing laws.

### Routing sensitivity in G0

For the geometry comparison use the undirected union of native
neighbor entries with the same glacier and pass rules as the
[physical access check](reporting.md#access-to-the-outlet).
Minimize the highest pass to a different pool or ocean by priority
flood. Treat first settlement as terminal. Require a pass no higher
than the sending head and positive drop. From a dry exit compare
the largest positive drop per distance against channel preference.
Use the original directed neighbors for both downhill rankings.
Report competing equal paths, uncertain heads and unresolved cycles
separately. Keep the [dry fork](reporting.md#routing-fixtures) in
Phase 1 as a unit test of native reconstruction.

#### Workload for later studies

Reprice these counts before any proposal to run them. Density 2 adds
220 control calls. Solver exhaust adds 28. Reversal history takes 1,584
per revision. The noise comparison takes 6,160 per cohort, the surge
pilot 880 and the Earth comparison 464 per import, before reuse.

### Control validity

(`budgets`). The [#1285 rock audit](../../analysis/issue1285/README.md#the-rock-residual)
found relative residuals of 10⁻⁵ to 2 × 10⁻⁵ on some controls and 2.185 × 10⁻⁴ on
seed 204924154, step 10, while cohort B closed to rounding. Before comparing physical
variants, record the old and G2 definitions side by side on that seed and the seven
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

### Noise controls

Measure sensitivity to a tiny numerical disturbance, not uncertainty
in real topography. The ±1 μm amplitude probes unstable decisions near
thresholds. It is neither a universal machine spacing nor a physical
terrain error estimate. Freeze the insertion point, precision, cell
order and perturbation checksum in the manifest. After the first
terrain refresh, perturb the disposable gathered elevations once,
immediately before the first drainage calculation. Do not perturb
material stocks, RNG or later steps. Never move or amplify an erased
perturbation to obtain a response.

Compare an identical repeat and opposite signs on all initial land.
Use parity of the first SHA-256 byte of decimal seed, plate ID and cell
key joined by slashes to choose ±1 μm, subtract the area-weighted mean
and negate for the second run. Verify nonzero differences at the actual
solver input. Report affected cells and basins after one step and at
each common age. If confirmed inputs yield zero response, record zero.
If lost to precision, defer that comparison. Repeat the entire panel
from identical inputs. Require matching perturbation arrays and control
metrics to reporting precision (absolute 10⁻⁹ in dimensionless scores,
relative 10⁻⁹ with one native unit floor elsewhere). Any instability
in the estimated maximum or pass decision makes the test inconclusive.
Freeze the larger estimate. This checks reproducibility of this panel,
not convergence to a population percentile.

For each metric and schedule take the largest absolute difference
against the original over both signs and the repeat **per seed**.
Freeze noise by seed and schedule from controls alone before unblinding
candidate scores. Run the same fixed procedure on reserved controls
after choices are locked. Report all seven, median, interquartile
range and maximum (nearest-rank p95). For one Earth map use the maximum
of the three comparisons. In cohort-level timing, G4 and G7 comparisons
use median seed noise in the units of the corresponding score, time
mean or integral.

For G3 subtract each seed's own absolute net-score noise from that
seed's net gain, in fractions of C. Require a median margin ≥0.25
on each schedule and cohort. A quarter of spilling area is the minimum
gain proposed to justify changing generated terrain. A 26% gain at
24% noise contributes a 2% margin. Defer if median noise reaches 25%.
Trace the first divergent basin and writer for every seed at or above
25% noise. Keep all seeds in the decision. Also report the median margin
omitting each such seed in turn. A change of pass/fail or an untraced
outlier makes the result inconclusive. A single threshold crossing
cannot by itself veto a reproducible improvement in the other worlds.

### Entry to Stage 1a

G0 compares disposable prototypes. Use both schedules on the seven
development seeds. Freeze the following inputs and independent reference
before comparing methods. The reference tests numerical delivery under
a stated law. It cannot validate a velocity law against nature.

Use the [frozen receiver test](#destination-coverage) on the development
worlds. Compare actual first settlement, reported receiver and
reconstruction by origin. File display-only defects separately.

#### Extending the report to active rates

Only after a separate timing decision, test the following extension
to the [call-wide Phase 1 bounds](reporting.md#posting-time-and-release-time).


**Input timing limits the physical summary.** Before the lake solve,
`compute_hydrology` divides settled runoff, melt and prior river water
by the outer duration. Record that averaging boundary with each input.
A uniform rate in the resulting array proves no within-call uniformity.
Track the interval supported by the original supply or by the [reach calculation](#reach-timing-evidence).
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

Use the Phase 1 river clock and concurrent posting fixtures again.
Only the steady equilibrium case qualifies for a constant rate.
For the 1,000 m³ recession the second half delivers about
1.93 × 10⁻¹⁹ m³. Two concurrent proven steady exports of 3,600 and
7,200 m³ in the same hour give one rate of 3 m³/s. Withhold that
rate if either onset is unknown. For 3,600 m³ sustained over one hour
within a day require 1 m³/s active and 1/24 m³/s daily mean.

#### Reach timing evidence

The native lake inputs are call means. Estimate what the averaging erased
offline from the [two river sweeps](reporting.md#where-to-observe-the-water).
This calculation bounds delivery under the model's fixed forcing. It
cannot recover an unknown storm from a total.

For constant inflow I (m³/s), opening stock S₀ (m³) and travel time τ (s),
the release through time t before loss is

    B(t) = I t + (S₀ − I τ)(1 − exp(−t/τ))

The transient differs from I t by at most |S₀ − I τ|. For the departure
from the **posted mean**, subtract t B(H)/H over the call of duration H.
The same absolute bound holds. At equilibrium it vanishes. A 1,000 m³
opening pulse with no inflow instead releases almost all its water
in the first few τ. Neither case requires guessing a spill time.

For each loss class use its own opening share and forcing. Multiply
outflow by the retained fraction before adding it downstream. For a
cascade, flow into the next reach varies with time. Propagate the full
cumulative input A(t) through each storing reach using

    B(t) = S₀(1 − exp(−t/τ)) + ∫₀ᵗ (1 − exp(−(t−s)/τ)) dA(s)

Pass non-storing flow through directly, including any opening release.
Use the earliest and latest cumulative inputs for upper and lower
outputs. The nonnegative kernel gives earlier supply more time to drain.
Sum concurrent contributions. Subdivide until the arrival score changes
by <0.1 percentage point. Check against a pair of identical empty
reservoirs fed by a unit impulse. At t = τ require 1 − 2/e delivered.

Test whether averaging changes **whether a spill occurs**. Drain V
from the first reach through a second, initially empty, with equal τ,
no losses and H = τ. Re-averaging between reaches delivers
(1 − 1/e)V/e ≈ 0.23254 V. Continuous routing delivers
(1 − 2/e)V ≈ 0.26424 V. Give the receiving lake 0.25 V of empty
space and no other flux. Only the reference spills. Record a missing
arrival and missed reference work, with no native spill time. Keep
the group in the coverage denominator and out of paired arrival scores.

Keep this continuous reference separate from the native replay that
re-averages at each hop. Report differences in closing stock as well
as delivery. Carry the resulting bounds through the receiving lake's
capacity, withdrawals and losses. Use event brackets at contact and
release. When changing topology, unresolved losses or mixed input
preclude a bound, retain the whole call and publish the affected volume.
Never narrow a native posting to an inferred physical timestamp.

Before comparing arms, report the fraction with bounded timing, the
fraction proven uniform and the unresolved fraction by schedule.
Expect complete resolution for the fixed, known-input fixtures and
require the [95% volume and work coverage](#measuring-arrival-time)
for a timing decision on worlds. Count call-wide unknowns against it.
If the evidence falls short, stop at accounting and destination reports.

#### Common reference

Capture geometry, opening lake and reach stocks, forcing, evaporation,
loss classes, native pass travel times and slice boundaries from one
unmodified call per comparison. Keep opening in-transit water distinct
from new releases. For the controlled comparison prescribe one τ per
storing reach for the entire call using the native overflow pass's
runoff-plus-overflow reference, computed once even where overflow is
zero. Use its bounded one-year limit at zero flow. Include a replay of
the literal two native τ tables for parity. Report the change from
standardizing them separately. Never attribute it to pass order.

Use an independent small-component integrator with fixed τ, dS/dt =
I(t) − S/τ, actual post-loss outflow feeding the next node continuously
and lakes filling to connected capacity before spilling. Integrate loss
against changing lake area, resolving crossings, mergers and shutoffs
in time order. Initialize from the captured stocks, never equilibrium.
Refine time and event brackets independently to the tolerances below
and G1 analytic bounds. Evolve every arm with its full inputs and all physical fluxes.
For scoring only, mask the same basin/origin groups in every arm if
native postings lack hydraulic proof. Keep those groups in coverage
and uncertainty denominators. Never remove an input from an ODE. Match by
physical origin, common interval [0,H] and first receiving lake or ocean
mouth, never by arrival time. Use identical paths, inputs, travel times
and loss convention across the following timing arms.

#### What warrants another solver

1. Compare whole-call overflow to the same two native passes fed a
   series of **slice means**. Carry reach stock between actual slices,
   including the settled remainder. Keep native settlement order. This
   diagnostic arm must balance volume but is exempt from sub-slice
   onset tests. A gain here supports slice resolution only. A one-point
   arrival gain corresponds to a 100 yr shift at 10 kyr and 1,000 yr
   at 100 kyr. At 100 kyr expect to detect smearing across years, not
   an hourly delay. Report both schedules and separate steady supply
   from net storage releases. Keep mixed cases separate.
2. At the same τ compare timed inputs in the two passes against slice
   means. Test interleaving only on an identified pass-order failure.
   For each added mechanism compare against its immediate predecessor
   and the slice arm. Require the [work test](#work-test) below.
   Require no worsening of arrival error beyond noise on either schedule.
   An improvement of ≥1 percentage point above noise and halving that
   excess on either schedule establishes a coarse timing benefit only.
   A failed test leaves the simplest supported scope. If only the slice
   comparison succeeds, stop at reporting and bring that smaller proposal
   back for a separate decision.
3. Require full G1, including the 16.64 h fixture, only for a proposed
   event solver. A fixture alone cannot authorize it. If interleaving
   adds no measurable benefit over timed inputs, do not build it.
   Compare alternative speed laws only after selecting pass order,
   with that order held fixed. Defer any conclusion that changes
   when repeating the comparisons with native travel-time conventions.
4. Before implementing any event method run the chosen kernel on recorded
   inputs. Include marshaling, all temperature trials and unchanged
   work. On each schedule require p95 paired whole-step runtime ratio
   ≤1.10, p95 accepted subdivisions ≤4,096 per component per trial,
   <1% of spill volume degraded and no global retries. Report maxima,
   peak memory and the resolved tail effort. Failure stops development
   of that arm. A microbenchmark without whole-step costs is inconclusive.

The 50 yr slice setting isolates outer-step effects. Repeat the first
100 kyr interval of each seed at the shipped `lake_step_years=1000`
in resolve mode. Report actual slice widths, timing coverage and runtime
ratios including settled remainders. A reversal of the benefit verdict
on matched 100 kyr inputs, failure of coverage or cost overrun at the
default blocks a production recommendation.

#### Work test

For each verified spill edge and reach publish W = ∫√Q dt after the
applicable losses, without surge. Compare total concurrent physical
flow on the same affected path in each arm. For the whole-call and
slice arms use the actual modeled forcing time series, including
constant means where that is what drives erosion. Report per-reach
absolute errors and their sum divided by the sum of reference W on
these paths. Never average signed errors. Include missed reference
work and spurious work. Require nonzero reference work. Score net
storage release separately from sustained overflow so a rare outburst
cannot disappear under steady flow. Define release intervals by
declining reference storage during verified outflow after accounting
for withdrawals. Also include independently verified downward stock
jumps at opening or an event boundary. The jump itself contributes zero
W. Start its downstream window at that instant, even if the lake stays
full thereafter. For volume V into an empty lossless reach require
2√(Vτ)(1 − exp(−H/(2τ))) through H from opening. Repeat with a later
jump using the remaining duration. Merge overlapping windows and score
concurrent flow once. Freeze those paths and integration windows for every
arm, including the downstream recession through H. Report affected
shares of total work and actual rock separately.

This work error decides whether sub-slice integration is justified.
For at least one prespecified stratum (release or sustained) require
median predecessor error above frozen noise by ≥1 percentage point
and a reduction exceeding noise and halving the excess on at least
one schedule. Require no regression beyond noise in either stratum or
overall on either schedule. Apply the same rule against slice means.
Use the [noise controls](#noise-controls) on both work and arrival
scores. Use common groups across arms and all seven worlds for each deciding
stratum. Missing strata are inconclusive. Require the same coverage
as for arrivals, measured also by reference work. Bound unknown
within-slice work from zero to √(volume × duration) where no tighter
bound is justified. Use the least favorable admissible comparison.
If the simpler arm already matches W within noise, keep it as the
diagnostic baseline. Apply no physical change on this evidence.

#### Measuring arrival time

Reconstruct the timing implied by native routing within a call.
Replay the overflow pass on a copy with tagged sources at the native
whole-call mean, the original targets, losses and frozen travel times.
Keep each upstream output uniform when supplied to the next reach, as
the native sweep does. At the **last** reach recover cumulative gross
outflow through t from its constant inflow I and opening stock S₀.

    B(t) = I t + (S₀ − I τ)(1 − exp(−t/τ))

Apply class loss before settlement. Pass non-storing inputs straight
through. Direct overflow to sea uses the native uniform rate. Reproduce
the committed totals at H by origin where available and by destination
and stock in aggregate. For direct internal credits and all releases driven by averaged
river settlement, carry the coarsest defensible upstream bounds
through downstream groups using [reach evidence](#reach-timing-evidence),
up to the entire outer call. Keep the
native modeled curve separate from physical timing evidence. Use
the full uncertainty envelope for coverage and benefit decisions.
For the prototype and reference use their actual time series. Refine
independently until the score varies by <0.1 percentage point.

For a common group with positive delivery in all arms, define
F(t) = B_delivered(t)/B_delivered(H) **separately in each arm**.
Use the same H and compute

    timing error = ∫₀ᴴ |F_arm(t) − F_reference(t)| dt / H

Weight groups by fixed reference delivered volume within each world.
For uncertain event times bound each cumulative curve by assigning
its ambiguous arrivals to their earliest and latest possible times.
Integrate the minimum and maximum absolute distance between these
bands. Require the benefit test even at the least favorable bounds
(lower predecessor, upper candidate, upper noise). Treat a comparison that
cannot decide as inconclusive. Never score a missing arrival as on time.

Publish delivery volume, loss, final stock, unresolved origins, wrong
destinations and zero arrivals separately. Keep excluded groups in the denominator for coverage. For unresolved
merges bound unique available volume by opening stock plus fresh inputs
and external credits counted once, never by gross repeated postings.
Use this conservative upper bound for unclassified supply. Report
coverage also against all potentially delivered volume including that
bound. Require the threshold on this conservative measure too. Require the common positive groups to
represent ≥95% of delivered volume in **each** arm per world and schedule,
and nonzero reference coverage. Report how much released water never
arrived by H. Insufficient coverage stops 1a. Fail any new wrong destination
or failed G1 balance independently. For example, a reference delivering 100 m³ uniformly
and an arm delivering 96 m³ uniformly with 4 m³ lost have zero timing
difference. Recovering 2 m³ earns no timing gain. Moving an entire pulse
from 0.30H to 0.32H costs 2% with either volume.

#### Separating losses

Within one outer call retain dry, melt, overflow and opening-prior shares
of each reach across all artificial slices and retries. Release stored
shares under the same linear law, applying their original losses.
Opening prior uses dry loss. Only at a true outer boundary does the
native arm collapse remaining shares to dry prior. Test a stored 100 m³
melt pulse with no inflow, zero dry loss and 20% melt loss over one τ.
At one slice and ten subdivisions require 80(1 − 1/e) m³ delivered.
At an actual boundary before release the native convention instead
delivers 100(1 − 1/e) m³. Keep these loss classes separate from the
[first-settlement audit tags](water.md#meltwater-audits).

Separately
cross routing with native prior-stock dry loss versus persistent class
M. Report stored melt and overflow by wet fraction, loss contrast and
destination. Test whether any affected release encounters unequal loss
fractions. If they are equal throughout **and** the stock cannot later
enter a reach with differing losses, omit M there. Otherwise keep exact
class identity. Prefer sparse nonzero entries if they reduce measured
memory and save cost. The persistent variant must independently meet
G1 under subdivision, with attribution and delivery checked on forced
fallback. Report the incremental effect before selecting it.

### Timing and surge

First use the same disposable traces. Cross native and candidate delivery
with three erosion settings, keeping water inputs fixed within each pair.
Test native whole-call surge, surge only during actual spill, and zero
surge. The native coefficient is 4,000 mm/yr per connected wet cell at
each flagged sink and again at a distinct rim, about 495 m³/s equivalent per
injection per wet cell on the 62.5 km reference square. Its node count
and evaporation attenuation can vary with density and step size. Report
each source separately. For the active-time arm use the [100 kyr
attenuation reference](water.md#downstream-consumers) regardless of
step size. Hold attenuation and the number of injections at each
shared rim fixed when comparing durations alone.
Repeat at 50 and 200 kyr reference times.

During G0 run paired disposable copies of the first two development
worlds on both schedules at densities 4 and 2. Switch off only the
synthetic source, retaining the routing masks and all physical inputs.
At fixed terrain and forcing require unchanged physical discharge and
timing, then measure the change in applied erosion. Replay with terrain
feedback to measure secondary changes separately. Any direct water
change requires tracing the coupling before interpreting surge effects.
Keep these interventions out of the Phase 1 parity runs.

G0 measures demand and counterfactual applied amounts from snapshots,
including the zero-surge recomputation with identical rock availability.
Only after the entry gate passes repeat the comparison on coupled runs
for 1a and 1c. Track physical W separately from demand including surge,
actual rock volumes, deposition, terminal and timing, transit loss and
wet area. Require G7 on **total** applied erosion from 1a onward. For
equal volume, concentrated discharge reduces square-root work. Removing
surge can further reduce erosion and leave more wet land. Test both
effects and their interaction. In 1c compare zero versus active-time
surge on the same predeclared paths. Require the schedule limits plus
reduced median absolute erosion-demand error against the refined
physical-only law on both schedules. Repeat that decision on the first
two seeds at both densities. Require the same direction of improvement
and passing schedule checks at each density before 1c can authorize 3b.
Report the global knockout separately.
Failure leaves active-time surge on native paths and bars managed cuts.
Agreement with that law alone cannot establish real outburst erosion.

### Power screen

Before building 3b run both [rate interpretations](outlets.md#incision-calibration)
with no surge on each recorded real controlling edge. Use both schedules
and all seven development traces. From connected hypsometry compute
the drop needed to remove 25% of each G3 spilling body's final wet area
at fixed bed. Use only [external throughflow](material.md#water-released-by-cutting)
for the power bound. Exclude self-released storage from cutting demand.
Integrate accessible lowering over observed spill intervals
with changing slope length, cover, strength, downstream head and competing
passes. Omit sediment refill for this optimistic bound. Report achievable
and required depths, their ratio, rock volumes under both laws and the
area fraction with ratio ≥1. Count lost lineage and unreachable targets
as zero gain.

At the resulting sills estimate the area saved, capped by each control
body's area. Sum once and divide by C. Require positive projected savings
in ≥6/7 worlds and median of (saving − seed noise) ≥0.25 on both
schedules, with the same G3 outlier test. Repeat with synthetic initial history for context only.

- If both readings fail, skip 3b and G4a–b. Continue with persistence.
- If they disagree, record **undetermined by calibration**. Seek independent
  paired measurements of bed lowering, active width, discharge, geology
  and slope. Require a lower median absolute log rate error under both
  width sensitivities on held-back positive measurements, reporting
  zero-cut cases separately. Without discriminating evidence keep 3a.
- If both pass, carry both through the disposable comparison. Require
  the same G3–G4 decision under both before claiming robust improvement.
  Select one common law for G2 and R3 before validation. Use the smaller
  departure from observed rates where available. If tied, prefer the
  local law and report the range. Never tune against generated lake area.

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
competing reference mouth within two spacings of the outlet. For each
import separately require a connected input line chain matching the trunk
within 20 km and the mouth within 30 km **before** applying any cuts.
Classify coverage once from source lines only. Score uncovered basins
separately against burn-only, with no absolute success threshold. Report
their fraction. Use a common split assignment across imports so the same
drainage never serves as development and validation. Exclude basins
used in historical work, tuning or named river tests. Publish versioned IDs,
point coordinates, mapping, spacing and exclusions. Sort basins by SHA-256
of UTF-8 `0024/<terminal HYRIV_ID>` (decimal, no padding), cycling through fixed, moving-without-incision and moving-with-incision sets. Mask entire reserved drainage areas from selection maps,
aggregate metrics and tuning. Freeze all three sets before development. On the
moving Earth follow the original source and outlet land cells by lineage.
A lost or ambiguous endpoint counts as a miss for both the relevant map and
its reported coverage. Require at least 20 covered drainages per set per tested import and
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
2. Revisit [the two pits](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041)
   first. Pin the original Earth save hash, step schedule and
   each arm's build, driver and switches. The original rule, slope
   fit alone and fit with memory all used `e06cc0dd` and retained
   channel preference. Replay each against its own control
   over the same 100 years. For each pit trace the first divergent
   transfer, years of spill and cumulative export. Compare original
   to fit, then fit to fit with memory. If the historical inputs or
   builds cannot be recovered, label the result inconclusive. Keep
   the following sensitivity study separate.

   On the [four pinned saves](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8083209442),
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

Use `events` for the extended study of [#754](https://github.com/adubey/mantle-bloom/issues/754),
[#855](https://github.com/adubey/mantle-bloom/issues/855) and
[#856](https://github.com/adubey/mantle-bloom/issues/856). Start with
the four saves and controls in the [startup comparison](#startup-comparison).

**Extended diagnosis.** Repeat the same 24 hourly and 26 daily
calls after 5, 10 and 20 daily warm-up calls. Retain warm-up events.
Record time and call number since load and since warm-up ended.
Include 100 kyr and 10 × 10 kyr from reload.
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
A chain advancing one link per call motivates testing in-slice propagation.
For jumps that disappear under fixed masks or ice, identify the failing
handoff and open an issue. No correction is authorized here. If
no event reproduces, preserve the negative result and skip that mechanism's patch.
