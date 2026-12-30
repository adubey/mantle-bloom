# RFC 0024 — Phase 1 startup study

[Decision](../0024-edge-river-channels.md) · [Capture and replay](reporting.md) ·
[Matching a drop](#matching-a-drop) · [Budget](#run-budget)

## What the old trace can tell us

[Issue #856](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8102811205)
found drops on calls 3, 6 and 8 on seed 1789257378 through 0, 5,
10 and 20 daily warm-up calls. These are **sums across six attempts**
in km³, rounded. Ocean-bound orphans are a subset of orphan exports.

| World and hourly call | Storage change | Orphans | Of which to ocean | Cap overflow |
|---|---:|---:|---:|---:|
| Earth, 1 | −1,080,685 | 177,205 | 152,479 | 915,738 |
| Earth, 2 | −1,062,926 | 1,033,941 | 643,585 | 158,522 |
| Generated, 1 | −325,507 | 21,662 | 0 | 0 |
| Generated, 2 | −1,426,077 | 385,425 | 0 | 0 |
| Generated, 3 | −260,183 | 281,852 | 279,315 | 0 |
| Generated, 6 | about −190,900 | 0 | 0 | 0 |

Call 2 on the generated save shows −1,117,580 km³ at daily steps,
a 21.6% difference from hourly using the larger magnitude. That
exceeds the proposed matching tolerance. The difference between
the hourly drop and orphan exports exceeds a million km³ in the
old sums. Look for ordinary exports and loss terms before inferring
a missing volume. On call 6 orphaning and tier caps are already
excluded in this trace. Check where capacity changed.

Use the same driver, forcing and settings where recoverable. Label
differences, including the melt fix. A new comparison cannot refute
what happened in an unavailable historical build.

## Required measurements

### First decision

Use the generated 1789257378 save, zero warm-up, diagnostic wind,
ice-age cycle off. Start with ten hourly calls, then repeat ten
daily calls from the same reload. Read the returned
`world.hydrology_cache.lake_water_ledger` and
`lake_solve_trace.transfers` with `MANTLE_BLOOM_LAKE_LINEAGE_TRACE=1`.
Capture accepted combined-column totals before the phase rewrite
separately from the final ledger. Record orphan and cap counters,
opening and closing stocks, effective capacity and outlet per body,
ice coverage, routing mask and sea level. Use existing fields and
boundary observations first. Record gaps explicitly.

1. Compare the two ledgers and reconstruct the [system change](#where-did-the-water-go).
   Check the named calls and the preceding capacity on matched cells.
   Use the original build for a diagnostic with the melt deficit
   visible. Do not score affected short runs until #1475 is resolved.
2. If the probe supports every applicable verdict and reconciles the
   stocks, use it for the [paired sample](reporting.md#schedules-and-cohorts).
   Apply the same gap check to each new case. Stop there if sufficient.
3. If missing lineage, phase, slice order, displacement, a hold or a
   broken cycle could change a verdict, publish the first missing link
   and use [detailed replay](reporting.md#capture-and-replay) on the
   affected cases. Repeat affected parity and accounting tests.
   If the boundary still cannot be observed, withhold that verdict
   and return for review. No solver change is authorized.

### Run budget

At 7 s per call the first ten probe calls cost about 70 seconds,
140 s including the daily repeat before controls. Price probe-only
runs, their matched controls and any repeated builds in the pilot.
Count compatible runs once. The following table prices the larger
fallback if every case requires detailed replay.

One attempt pairs ordinary and wrapped runs. Each wrapped call feeds
two offline passes. The Phase 1 sample replaces the proposed fourteen
world coverage study. Include native mixed-source bounds, mask comparisons and capacity
checks in the offline allowance and measure them separately. Phase
2A path, backwater and hydraulic allocation searches are excluded.

| Cases per arm | 10 kyr | 100 kyr | Hourly or daily |
|---|---:|---:|---:|
| First call on one generated world at matched settings | 1 | 1 | 0 |
| Same world at the shipped lake setting | 0 | 1 | 0 |
| Four saves, 10 fine and one coarse call each | 40 | 4 | 0 |
| Two extra first-call repetitions on two worlds | 4 | 4 | 0 |
| Four saves, 24 hourly and 26 daily calls each | 0 | 0 | 200 |
| **Total** | **45** | **10** | **200** |

The [profile](../../docs/profiling.md) measured 6.82 s for a fine call.
Two [coarse calls](../../docs/profiling.md#two-100000-year-steps)
took 22.08 and 81.98 s with 1,000-year lake slices. Use 7 s per
fine or short call and 52 s per coarse call only for a first estimate.
The matched 50-year setting allows **2,000** lake slices per coarse
call instead of 100, though settling can end early. Loaded worlds
also differ in age and ice.

Provisionally allow 10 s per offline pass including comparison.
The first 55 cases cost 1,670 live seconds and 1,100 offline seconds
(0.77 worker-hours). The extra 200 cases bring the total to 9,570 s
(2.66 hours). A blocked save removes 50 short cases until cleared.
No allowance here predicts generation, pilot overhead, I/O overruns,
repeated schedules on a corrected build or later studies.

#### Timing sample

After the fixtures, run the first call at 10 and 100 kyr three times
per arm on the [generated seed](reporting.md#schedules-and-cohorts)
and the 997271774 save, always from the same start. Count the first
pair in its schedule. Sample the shipped setting and the first
eligible hourly and daily calls. Measure capture, both offline passes,
high-precision sums, native attribution, mask and capacity checks, comparison, I/O, trials, slices, memory and disk
[separately](reporting.md#runtime-and-storage). Reprice the rest
before expanding. Reuse exact matching captures and results only.

#### Revision budget

Allow at most three scored attempts per Phase 1 check. Any revision
followed by a scored rerun consumes one. Repeat all affected
comparisons on the same pinned build in both arms. Include pilot,
generation, failed runs, storage work and verification under one
**60 worker-hour** ceiling. Seek review before exceeding it or the
attempt count. No later phase draws on this budget.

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
If a file is missing, leave its historical comparison open. The generated
pilot can still exercise the harness. Never substitute it for a historical result.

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
same event. Keep both indices in the [later warm-up study](https://github.com/adubey/mantle-bloom/blob/3bc25a94f41c9221a25d16e0e3d510eb01300316/rfc/0024/diagnosis.md#startup-and-reversals).
A repeated call number suggests a mechanism to investigate. It cannot
by itself establish a cause.

### Meltwater check for each save

The [conversion defect](https://github.com/adubey/mantle-bloom/issues/1475)
turns 100 m³ of integrated water equivalent over half a year into
only 50 m³ of routed input. The converter divides by at least one
year and routing then multiplies by actual years. On a lossless
land path the fraction retained in the input is 1/8,766 for an hour
and 1/365.25 for a day. Test glacier release and bare snow separately
at hourly, daily, half-year and annual durations. Require 100 m³ in
each positive-duration fixture on a corrected build.

If the old column measured routed volume alone, 35.4 km³ in one
hour and 1,904.1 km³ in a day on generated call 3 would correspond
to about 310,000 and 695,000 km³ released. Earth call 2's 13.7 km³
in a day would imply about 5,000 km³, around 0.5% of the reported
drop. These are scale checks. The old trial sums and uncertain column
definition cannot bound individual events or clear even Earth.

For each save and subannual duration compare integrated releases before
conversion with first-sweep inputs, direct ocean credits and separately
identified margin balances. Exclude rain on ice. Require each source
to close within 10⁻⁹ × max(1 m³, released volume), with no unknown
destinations, on every measured call. Run an initial paired call as a
screen. On failure record the deficit as a separate source discrepancy.
A diagnostic may continue to trace observed opening-water exports,
without inferring their cause or comparing timing on that run.
Stop scoring the affected schedule. If every save has nonzero land
melt, expect all four short comparisons to wait for #1475. Keep
other saves eligible. After a fix, rerun both short arms of the
affected comparison from reload on one validated revision. Keep long
steps separate. The RFC proposal author tracks this dependency.

### Where did the water go?

Issue #856 measured **all lake storage**. For each accepted solve,
reconcile the change in combined-column stock against signed external
terms in m³ using the [lake ledger](reporting.md#reconciling-the-lake-log).

    closing − opening = supply − evaporation − sublimation
                        − exports out of the lake system − residual

Check the measured residual against the solver convention. Show
displacement, remapping, phase rewrite and subsequent ice and ocean
adjustments separately where they fall outside this boundary.
Cancel all internal moves, including holds and returns. Distinguish
gross tier overflow from export out of the system. Trace each share
of opening water to its closing lake or its first external exit.
Preserve both the initiating mechanism and final exit mechanism.

Give **two verdicts**. For an individual pool, report where the
water went first and how much returned. For the system, attribute
only net depletion of opening lake water across the boundary. Report
concurrent gains and signed stock change alongside that depletion.
If A spills 90 m³ at a cap, B retains it and C exports 10 m³ of
orphaned water, the cap explains A’s loss but none of the 10 m³
system drop. If B forwards the 90 outside, require 100 m³ total
system export. Count the forwarded 90 once. Include both fixtures.

Bound mixed supplies using the recorded order. For an export V
from a pool with O opening-origin and F fresh m³ still available,
the opening share lies between max(0, V − F) and min(V, O). Debit
each feasible split from both balances and carry it through receipts,
losses and returns. Keep shared totals feasible. With 10 opening
and 6 fresh, two exports of 8 can each contain 2–8 opening m³, but
together contain exactly 10. Neither mechanism has a proven majority.
Use conservative ranges and leave ambiguous attribution open.

### Matching a drop

Freeze this rule before the first run. Track surface cells by stable
key, including the supplying cells of orphan exports. Record the
[initialization adjustment](reporting.md#the-river-at-reload) and
opening and closing liquid plus lake ice in water-equivalent m³.
Separate glacier exchange, changes of phase, orphan and cap exports,
ordinary overflow, evaporation, displacement and changes of mask.
Record the first writer and signed remainder at each boundary.
Never count a release twice when a later operation moves it again.

Use the opening combined column after the cap handoff. Connect
positive water-equivalent cells by the undirected union of the
gathered neighbor lists, including ice-only and shallow bridges.
Separate cells with no surviving owner by their previous footprint.
Keep unmapped stock in the system total. Repeat with visible liquid
above 1 m and report excluded volume and any changed verdict.

For every positive net loss group the origin by its connected
opening pool. Carry surface keys across gathers using recorded
transfers and remaps. Compare footprints on the common starting
mesh by area. If no trustworthy mapping exists, withhold a match.
Do not reuse solve-local IDs across runs. Identify a lake recipient
by the same footprint rule, a river by its receiving surface key
and an ocean export by the distribution of volume over mapped
coastal keys. For several recipients aggregate per key and require
half the sum of absolute differences in normalized shares ≤0.1.
An 80/20 split becoming 20/80 fails even at unchanged total volume. For reclassification match
the old keys and the type of change. Compare the same save across schedules. Match by a
unique mutual best overlap of opening footprints (area of intersection
divided by area of union ≥0.8), the same receiving account or
reclassification and the same leading mechanism. Require the lower
bound for that mechanism’s depletion to exceed each competitor’s
upper bound, including unassigned loss. Require net losses
within 10% of the larger and above the arithmetic error bound.
Ties, uncertain lineage, multiple plausible split or merge matches
and missing recipients are inconclusive. Report changed mechanisms
and near misses separately. The overlap and volume cutoffs are proposed
identification rules, not estimates of physical accuracy. Show raw
values and sensitivity at 5% and 20% volume tolerance and 0.7 and
0.9 overlap, varying one cutoff at a time.

Compare calls 1–24 for same-index recurrence. For equal age compare
the cumulative first 24 hourly calls against day one, and ten fine
calls against one coarse call at 100 kyr. Trace origins from the
common start for these aggregates. Only day one is shared by the
short schedules. Day 23 has no hour-552 control. The long schedules
cannot test repeated call indices beyond call one. Equal totals
alone never identify an event. A match at both alignments cannot
distinguish them.

#### What would rule out each explanation?

Inspect calls 1–2 on both settled worlds. Test Earth cap and orphan
exports, generated call 3 orphaning, and changes in capacity on
generated calls 2, 6 and 8. Apply the following tests separately
to each losing pool and to the reconciled system. Include the
[#811](../../analysis/issue811/README.md) windows at 13 and 23.
Identify events on each schedule before matching across schedules.
Report a missing drop explicitly. An omitted measurement boundary
fails the study even if the report labels the result inconclusive.

- **Orphan or cap as the main cause.** Trace accepted exports of
  opening water from the losing cells to their first recipient,
  net of returns. For each mechanism require more than half of
  the total depletion of opening water to support dominance.
  Allocate losses once across mechanisms, with unknown contributions
  still in the denominator. Report concurrent gains separately.
  Reject dominance if its upper bound is at most half. An absent posting rules out that
  mechanism when the accounts close. Bound mixed supplies and flag
  an interval straddling half as inconclusive.
- **Glacier expulsion or an opening outlet.** Compare previous
  and current capacity on matched cells, the opening stock and
  actual spill. Record the binding rim, passage, dry floor, cap
  and ice exclusions. Evaluate capacity with each changed input
  restored in turn at the same geometry. Full glacier exclusion
  can empty a body. A new floor outlet sets capacity to zero.
  Reject a proposed change if absent or if it cannot reduce
  capacity below available water. Separate changed forcing from
  capacity loss. Keep interacting or unmappable changes unresolved.
- **One-call sea-level lag.** Replay the mask twice on the next
  gather with the previous and updated sea levels. Hold geometry,
  areas, prior ocean overlap, component rules, Earth strait overrides
  and the ocean water budget fixed. Trace changed keys to the loss.
  A −50 m bed can become ocean when the sea rises from 0 to 2 m
  over a remote +1 m sill. Test that and a terrain-only opening at
  fixed level. Reject sea level alone if the masks agree on all
  relevant keys. A matching link is consistent with lag, not proof.
  Leave mixed changes or uncertain mapping inconclusive.
- **Trapped glacier storage.** Reconcile trapped ice before and
  after each update with melt, calving, accumulation, movement,
  mask changes and numerical corrections. Separate a change in
  classification from lost mass. Trace each large change to the
  sea-level input and subsequent mask or ice displacement. Reject
  this pathway if neither link can affect the losing pools.
- **One link per call.** Follow each A → B receipt to B’s closing
  stock, next opening and B → C release. Repeat down the chain.
  Require successive matched recipients, retained volume and a
  later release supported by that volume. Reject this explanation
  for a same-call cascade, a broken link or wholly independent
  downstream supply. Withhold attribution if mixed water permits
  both histories.

Publish by save, schedule and event the amount, origin, first writer,
recipient, competing sources and verdict. Include unresolved shares
and all source checks. Require a paired result for every window, even
when the verdict is no match. On a common footprint use the same
volume and mechanism rules at both alignments. If none of the explanations survives, report
the first different posting or the unassigned residual. Do not infer
a cause from call number alone.
