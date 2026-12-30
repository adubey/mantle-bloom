# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

## Problem

### Why did the ocean get more water?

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

### Decision requested

Approve **Phase 1**, an optional report that follows the water through
one simulation step, plus a [startup comparison on four saves](0024/diagnosis.md#startup-comparison).
When a lake shrinks just after reload, where did its water go?
Does the drop recur after the same number of steps or the same
amount of time?

Keep the simulation and saved worlds unchanged. [Budget](0024/diagnosis.md#run-budget)
about **19 worker-hours** for the initial comparison. The hourly and
daily runs must wait for a separate meltwater fix. Including those
runs brings the estimate to **21 worker-hours** before any repeats
needed for the fix. Stop for review before projected spending across
all attempts exceeds **60 worker-hours**.

Phase 1 tests whether we can trust the report. Explaining the two
pits would take a [separate comparison](0024/diagnosis.md#geometry-and-receivers)
of all three historical runs.

The [later experiments](0024/experiments.md) need separate decisions.
They include reconstructing flood timing, changing river paths and
letting a river cut its own outlet.

[Reporting specification](0024/reporting.md) · [Release checks](#acceptance-criteria) ·
[Issue map](#work-carried-forward)

### What the experiments say

A better-looking lake map can conceal a river problem. On Earth,
lowering selected river crossings reduced the wet area outside the
reference lakes from 13.29 to 5.09 million km² compared with adding
lake depths alone. Near the Nile, modeled flow jumped from 1,822 to
13,248 m³/s against a reference of 3,569.

On generated terrain, using existing beds alone increased lake area
by 0.6% after a million years in 10,000-year steps. The [historical results](0024/diagnosis.md#historical-evidence)
give the controls and limits of each comparison.

The [clock study](../analysis/issue811/README.md) found another way
a release can disappear. A spike visible at short steps vanished
at the default 100,000-year step. The report must distinguish a
measured transfer from the time interval over which it was averaged.

## Proposed solutions

A lake with a sustained surplus fills until water can cross a low point on its rim, called a
**sill**. Overflow and incision can connect formerly closed basins,
as along the Salt and Verde rivers [[Larson et al., 2020]](#ref-larson2020).
Models can represent basins filling, spilling and merging in sequence
[[Barnes et al., 2021]](#ref-barnes2021). On a coarse grid they also
need to preserve downstream connections [[Yamazaki et al., 2009]](#ref-yamazaki2009).
The route matters for travel time [[Raymond et al., 2012]](#ref-raymond2012)
and sediment transport [[Shobe et al., 2017]](#ref-shobe2017).

How can we see which of those connections the simulation used?

| How to observe a call | What it gives us | Main limitation |
|---|---|---|
| Use existing outputs and legacy trace | Low cost, useful totals | Cannot recover each slice, rejected trial or original water source |
| Record every transfer in the running solver | Sees transient state directly | Buffers grow with passes and temperature trials, and writing the log can slow the simulation |
| **Capture inputs and replay offline** | Reproduces intermediate decisions on demand and lets us check them against the live result | Extra offline runs, snapshot storage and a strict dependence on matching code and settings |

Choose the third approach. The existing [failure capture tool](../bin/debug/capture_lake_solve_failure.py)
already replays a lake call from its arguments. Extend that idea across
the river passes and source relocations. If replay cannot reproduce a
live result exactly, discard the report for that call and fail the check.

## Design

### Phase 1. Minimum Viable Solution (MVS)

**Follow 100 m³ of rain.** A river crosses a dry lake bed and
continues downhill to the sea. In this example 60% of the rain
goes underground and reaches the coast. Assume no evaporation or
change in river storage. What would a lake gauge tell us?

| Where we look | What we find | Water reaching the sea |
|---|---|---:|
| Groundwater | Water travels underground to the coast | 60 m³ |
| River | A surface channel carries the rest across the basin floor | 40 m³ |
| Lake | Nothing enters storage or spills over the rim | 0 m³ |
| **Total** | **The lake gauge never moves** | **100 m³** |

Now put a ridge across that channel. The accounts still show 40 m³
reaching the sea. Could the water climb high enough to cross?
If it stopped at the ridge, how much more rain would send it over?
The [ridge examples](0024/reporting.md#ridges-on-either-side-of-a-transfer)
show how to check both questions.

### Detailed design

A separate debugging tool [captures the inputs](0024/reporting.md#capture-and-replay)
to the normal simulation. Two offline replays use those same inputs.
The first measures changes in storage and balances. The second records
the individual transfers. Both must reproduce the original outputs.
Keep the recorded transactions even when the physical check finds a
problem.

| Finding | Evidence | What the report can say |
|---|---|---|
| Verified | Enough liquid and a path to the named recipient | Water could make this journey |
| Blocked | A demonstrated physical obstacle, such as an intervening ridge | The solver credited water that could not get there |
| Unresolved | Missing evidence about the path, amount or liquid supply | The report cannot tell |

For example, if 75 m³ is verified, 20 m³ is blocked and 5 m³ is
unresolved, the report explains 95% of the volume. Only 75 m³ qualifies
as possible delivery given the starting water and that step's inputs. Summing such checks cannot establish a continuous journey
across steps. Publish both numbers. A large blocked share is a
reason to investigate the model.

### Assumptions and uncertainty

The report keeps the order of events and the interval the solver
assigned to each entry. For a physical release, Phase 1 gives the
bounds of the whole step. A total of 100 m³ in a day could represent
a steady trickle or a brief rush. Inferring the peak or the hour of
arrival belongs to the [timing study](0024/diagnosis.md#reach-timing-evidence).

This distinction follows [design principles](../docs/design-principles.md)
3–6, 8 and 9. Track elapsed time and cell area, separate rates from
stocks, and verify material ownership, phase and destination.

## Acceptance criteria

### Reporting release

Start with [small fixtures](0024/reporting.md#routing-fixtures), then
[one development world](0024/diagnosis.md#access-pilot). Measure cost
and likely coverage before committing to seven development worlds
and a separate seven-world test. All checks start at **0 of 3 attempts**
under one [shared budget](0024/diagnosis.md#run-budget). None has run.

- [ ] **P1-accounts.** Both replays reproduce the live result exactly.
      Every known debit, receipt and residual survives, including
      incorrect native transfers. Missing or duplicating one fails.
- [ ] **P1-parity.** Compare paired runs with and without the capture tool.
      Require identical state, caches, random sequence and saves. Report [capture cost](0024/reporting.md#runtime-and-storage)
      on the [timing sample](0024/diagnosis.md#timing-sample).
- [ ] **P1-coverage.** Resolve at least 90% of [candidate transfer volume](0024/diagnosis.md#destination-coverage)
      as verified or proven blocked. Require this across each group of
      seven worlds and in at least six individually, on both schedules.
      At least 90% of sending basins must also meet that standard.
      Show unresolved, blocked and artificially disposed volumes separately.
- [ ] **P1-startup.** For each save publish the [reload comparison](0024/diagnosis.md#startup-comparison)
      with the first change in storage, its destination or the gap in
      evidence, and results by step and elapsed time. Report long steps
      separately. Leave this check pending until both short schedules
      pass the meltwater test and the paired comparisons are complete.
      The reporting tool can pass its three checks independently.

**If the full report falls short**, stop at the last demonstrated
result and seek approval for that narrower release. Exact replay,
accounts and parity come first. Add the first divergent transfer
only after reproducing native routes on the routing fixtures. Reserve
physical conclusions for verified transfers after coverage passes.
A failure of replay or parity rules out all three releases.

## Falsification criteria

| What we find | What changes |
|---|---|
| An entry vanishes despite equal totals, or replay differs from the original | Reject the report and locate the first divergence. |
| The report matches the original but a recipient violates the routing rule | File a model defect with the first wrong transfer. Keep the evidence. |
| Any coverage floor fails or cannot be bounded | Publish the diagnostic log and limits. Withhold a general conclusion. |
| All verified destinations agree with the independent reconstruction | Rule out a mismatch only for the verified transfers within each step. A basin-wide history requires independent evidence across steps. |

Phase 1 tests whether watching a river leaves its course unchanged.
The [later routing comparison](0024/diagnosis.md#geometry-and-receivers)
could take us back to the two pits. Follow one outlet in the original run
and the two alternatives, with and without memory, until their
records first diverge. Did the supply dry up? Did the sill rise?
Or did the river take a different turn hundreds of kilometres upstream?

## Work carried forward

Closing the nine source issues consolidated the work. The open
[proposal checklist](https://github.com/adubey/mantle-bloom/pull/1268)
tracks each question during review. The proposal author owns the list
even if review stalls. Keep it visible on the project board. Before
parking or closing the draft without acceptance, transfer every unresolved
row to an open issue or reopen its source with the outstanding evidence.

At acceptance mark the RFC and index **Accepted (Phase 1 and startup comparison only)**
and transfer the list to the tracking issue. If a stage stops, return
each unresolved question to an open issue using the same rule.
Keep the tracker open until each row has a result or an open successor.

The G and R labels below refer to the [future studies](0024/experiments.md#delivery-sequence).

| Source | Question to settle | Future study |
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

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
