# RFC 0024 — Phase 1 startup study

[Decision](../0024-edge-river-channels.md) · [Capture and replay](reporting.md) ·
[Matching a drop](#matching-a-drop) · [Budget](#run-budget)

## What the old trace can tell us

[Issue #856](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8102811205)
already established that the drops on seed 1789257378 follow the
call number through 0, 5, 10 and 20 daily warm-up calls. These are
the old **sums across six attempts**, in km³, rounded. They identify
events to investigate. They cannot set targets for accepted volumes.

| World and hourly call | Storage change | Orphan exports | Cap overflow |
|---|---:|---:|---:|
| Earth, 1 | −1,080,685 | 177,205 | 915,738 |
| Generated, 3 | −260,183 | 281,852 | 0 |
| Generated, 6 | −190,900 | 0 | 0 |

A cap release on Earth and orphaning on the generated world are
testable explanations. A third possibility is that a change of sea
level on one call removes the basin on the next. The new study asks
which mechanisms survive a count of **accepted transfers only**.
Use the same driver, forcing and settings where recoverable. Label
differences, including the melt fix. A new comparison cannot refute
what happened in an unavailable historical build.

## Required measurements

### Run budget

One attempt pairs ordinary and wrapped runs. Each wrapped call feeds
two offline passes. The Phase 1 sample replaces the proposed fourteen
world coverage study. No path searches, allocation bounds or independent
routing solver enter this price.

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
high-precision sums, comparison, I/O, trials, slices, memory and disk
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
screen. A save with zero release from both sources can proceed immediately. Stop its short
schedule at the first failure and mark its comparison pending. Keep
other saves eligible. After a fix, rerun both short arms of the
affected comparison from reload on one validated revision. Keep long
steps separate. The RFC proposal author tracks this dependency.

### Matching a drop

Freeze this rule before the first run. Track surface cells by stable
key, including the supplying cells of orphan exports. Record the
[initialization adjustment](reporting.md#the-river-at-reload) and
opening and closing liquid plus lake ice in water-equivalent m³.
Separate glacier exchange, changes of phase, orphan and cap exports,
ordinary overflow, evaporation, displacement and changes of mask.
Record the first writer and signed remainder at each boundary.
Never count a release twice when a later operation moves it again.

For every positive net loss group the origin by its connected
opening pool. Carry surface keys across gathers using recorded
transfers and remaps. Compare footprints on the common starting
mesh by area. If no trustworthy mapping exists, withhold a match.
Do not reuse solve-local IDs across runs. Identify a lake recipient
by the same footprint rule, a river by its receiving surface key
and an ocean export by its coastal cell. For reclassification match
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
values and sensitivity at 5% and 20% volume tolerance.

Compare calls 1–24 for same-index recurrence. For equal age compare
the cumulative first 24 hourly calls against day one, and ten fine
calls against one coarse call at 100 kyr. Trace origins from the
common start for these aggregates. Only day one is shared by the
short schedules. Day 23 has no hour-552 control. The long schedules
cannot test repeated call indices beyond call one. Equal totals
alone never identify an event. A match at both alignments cannot
distinguish them.

#### What would rule out each explanation?

Test the Earth cap at call 1, generated orphaning at call 3, then
all three explanations at generated call 6. Include call 8 and the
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
- **One-call sea-level lag.** Require an earlier sea-level change
  across the local threshold, an affected key that changes mask
  or ownership on the next gather and a trace from that change to
  the loss. Reject the sequence if any necessary link is demonstrably
  absent. If all are present, report consistency only. A controlled
  fixed-mask comparison belongs to a later investigation.

Publish by save, schedule and event the amount, origin, first writer,
recipient, competing sources and verdict. Include unresolved shares
and all source checks. Require a paired result for every window, even
when the verdict is no match. On a common footprint use the same
volume and mechanism rules at both alignments. If none of the explanations survives, report
the first different posting or the unassigned residual. Do not infer
a cause from call number alone.
