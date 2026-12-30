# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

## Problem

### What changed on the second step?

Load a saved planet. Advance it one hour. Then another.
[The old trace](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8102811205)
shows its biggest early drop on that second step. It also shows a
surprising destination. Of the water left without a basin, **none**
went straight to sea. On step three almost all of it did.

The trace added six attempts to settle lake temperature. Each began
with the same water. Only one became the next state of the planet.
The totals can point us to a step worth investigating. They cannot
tell us the volume that actually left.

The timing offers another clue. On seed 1789257378, the trace shows
drops on calls 3, 6 and 8 even when we switch the first few steps
from hours to days. The size of the second drop, however, differs
by 22% between the hourly and daily runs. On step six, two counters
read zero across **all** attempts. No water was exported for losing
its basin (orphaning) or for exceeding a storage limit (a tier cap).
Both counters only add water, so neither explains that event.

### Decision requested

Approve **Phase 1 only**. Start with a [ten-call probe](0024/diagnosis.md#first-decision)
using the accepted ledger and existing transfer trace. Where did
the stored water leave the lake system on step two? On step six,
did ice displace it, did an outlet open, or did an earlier spill
finally reach the next lake? Compare capacity before and after each
drop. Build a more detailed replay tool only if the probe shows
which records are missing.

Keep the simulation and saves unchanged. [Budget](0024/diagnosis.md#run-budget)
about 70 seconds of stepping provisionally for the first probe.
The full fallback comparison would take roughly 2.7 worker-hours
before pilot overhead and retries. Reprice after measurement.
Stop for review before projecting more than 60 worker-hours across
all attempts. [#1475](https://github.com/adubey/mantle-bloom/issues/1475)
is a prerequisite for interpreting affected short runs. We may
inspect the original defect with the missing water explicitly recorded.

[Reporting specification](0024/reporting.md) · [Release checks](#acceptance-criteria) ·
[Issue map](#work-carried-forward)

### Phases and dependencies

Numbers group decisions. **Only the dependencies in the last column
impose an order.** A later study needs its own approval. A failed
branch stops only work that uses its results.

| Phase | Question and deliverable | What must come first |
|---|---|---|
| **1. Water accounts and startup** | Which transfers did the simulation keep? Produce an accepted ledger probe, startup report and, if needed, detailed replay. | Nothing else in this RFC. The tool can ship while individual short runs wait for the meltwater fix. |
| **2A. Access** | Could liquid reach the credited pool under the model’s imposed supplies? Pilot a separate [access test](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md). | Detailed log and parity. If Phase 1 stops at the probe, 2A must first fund the missing capture. No need to wait for startup attribution. |
| **2B. Timing** | Does averaging create or hide a spill? Compare reach and lake timing. | Analytic tests can start independently. World comparisons need Phase 1 accounts. |
| **2C. Drainage and terrain** | Compare fixed outlets and river directions offline. Separately trace which terrain changes create pits. | Both investigations can start independently of Phase 1 and each other. Explaining individual transfers needs the log. |
| **3. Fixed-world experiments** | Test timed routing and fixed Earth outlets as separate model changes. | Timing needs a defect demonstrated in 2B. Outlets need geometry evidence from 2C and verified paths from 2A. Either can retain the existing behavior of the other. |
| **4. Moving outlets** | Try persistence under motion and burial, then consider powered incision. | Fixed outlets, terrain provenance, timing checks, physical access and a closed rock budget. Cutting also needs evidence of available power and a decision on erosion forcing. |
| **5. Generated worlds** | Test whether persistent outlets prevent regrowth without spoiling drainage. | Phase 4 persistence and a matched fill control. Cutting is optional. |

For example, a delayed ice fix need not hold up a map of the Malawi
pits. Finding those pits cannot by itself justify cutting through them.
The [research plan](0024/experiments.md) lists stopping points and
separate studies of river shape, coastal sills and sediment.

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
| **Start with the accepted ledger and lineage trace** | Accepted storage change, spills and orphan exports at low cost | Missing slice order, displacement details and some hold releases |
| Record every transfer in the running solver | Sees transient state directly | Buffers grow with passes and temperature trials, and writing the log can slow the simulation |
| Capture inputs and replay offline if needed | Reproduces intermediate decisions on demand and lets us check them against the live result | Extra offline runs, snapshot storage and a strict dependence on matching code and settings |

If the first approach cannot resolve the missing handoffs, use the third. The existing [failure capture tool](../bin/debug/capture_lake_solve_failure.py)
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

Phase 1 follows both deliveries. If a ridge cuts across the channel,
the log may still show 40 m³ reaching the sea. Phase 2A asks whether
the water could cross that ridge. Phase 2B asks how much arrived
before the end of the step. Those are different tests.

### Detailed design

First read the returned ledger, trace and capacities. If those
records leave a decision unresolved, an external [debugging tool](0024/reporting.md#capture-and-replay)
copies inputs at the boundaries of the normal solve. Two offline
replays must reproduce its outputs exactly. One reads changes in
the accounts. The other records each posting in order. Compare
them to catch a missing transfer even when the totals match.

For each drop, follow the water from its old surface cells through
changes in basin ownership, storage, ice, overflow and the eventual
recipient. Check the ocean mask before and after the sea-level update.
Show any unexplained remainder. The [startup protocol](0024/diagnosis.md#matching-a-drop)
defines a match before looking at the new runs.

### Assumptions and uncertainty

A faithful record can expose a model error. It cannot prove the
reported route was possible. The solver can spread a brief release
over a whole step, changing even the volume available downstream.
For example, supply 100 m³ uniformly to two empty, lossless river
reaches in series over one shared residence time. With 12 m³ of room
in the next lake, averaging at each reach delivers 13.53 m³ and
creates a spill. Continuous routing delivers 10.36 m³ and the lake
never spills. Publish native times and volumes only. This follows
[design principles](../docs/design-principles.md) 3–6, 8 and 9.
Keep rates distinct from volumes and track area, elapsed time,
ownership, phase and destination.

## Acceptance criteria

All checks start at **0 of 3 attempts** under the [shared budget](0024/diagnosis.md#run-budget).
The first two release the diagnostic tool. The third completes the
study. A short run blocked by a source error stays open.

- [ ] **P1-accounts.** Reconcile the returned ledger with opening
      and closing stocks, distinguish internal movement from system
      loss and account for every relevant debit, receipt and residual.
      If detailed replay is needed, both replays must reproduce the
      live result and detect suppressed or reassigned postings.
      They share the native solver and test observation fidelity only.
- [ ] **P1-parity.** Runs with and without the chosen observer have identical
      state, caches, random sequence and saves on the [paired sample](0024/reporting.md#schedules-and-cohorts).
      Report timing, storage and failures.
- [ ] **P1-startup.** For all four saves pass source checks, accounts
      and parity on both pairs of schedules. Publish the first writer,
      destination or residual and the [predeclared verdict](0024/diagnosis.md#matching-a-drop)
      for each proposed cause. A well-observed negative result counts.
      Missing observations or untested schedules do not.

## Falsification criteria

| What we find | What changes |
|---|---|
| A replay differs, or one entry disappears despite equal totals | Reject the report and locate the first divergence. |
| A faithfully recorded model transfer fails its balance | Preserve it and file the model defect. Withhold dependent claims. |
| The accepted trial lacks the supposed orphan or cap export | Reject that explanation for the event. Check other accounts. |
| A proposed delayed mask change has no matching earlier sea-level change or affected cell | Reject that sequence for the drop. A matching sequence alone cannot prove causation. |
| No matching drop appears | Report which schedules rule out recurrence there. Do not infer a fix on a different revision. |

Return to step two. If a lake sends its water to a neighbor,
the first lake shrinks. The planet’s total lake water stays the
same. To explain a drop in that total we must find where the water
left the system, and what changed to let it go.

## Work carried forward

Closing the nine source issues consolidated the work. The open
[proposal checklist](https://github.com/adubey/mantle-bloom/pull/1268)
tracks each question during review. The proposal author owns the list
even if review stalls. Keep it visible on the project board. Before
parking or closing the draft without acceptance, transfer every unresolved
row to an open issue or reopen its source with the outstanding evidence.

At acceptance mark the RFC and index **Accepted (Phase 1 only)**
and transfer the list to the tracking issue. If a stage stops, return
each unresolved question to an open issue using the same rule.
Keep the tracker open until each row has a result or an open successor.

The [research plan](0024/experiments.md) explains the R labels
and links to the earlier designs. [#1475](https://github.com/adubey/mantle-bloom/issues/1475)
tracks the independent meltwater defect. The proposal author owns
the follow-up for the short comparisons.

| Source | Question to settle | Future study |
|---|---|---|
| [#1274](https://github.com/adubey/mantle-bloom/issues/1274) | Which passes connect across a cell, and do the same hollows trap ice? | 2C geometry and 2A ice |
| [#1279](https://github.com/adubey/mantle-bloom/issues/1279) | Why do lakes regrow after generation fills basins? | 2C attribution and Phase 5 |
| [#935](https://github.com/adubey/mantle-bloom/issues/935) | Can a river leave the grid axes without changing its destination? | [The two pits](0024/experiments.md#the-two-pits), R1 |
| [#855](https://github.com/adubey/mantle-bloom/issues/855) | How should a one-off release enter a reach and its reported discharge? | 2B timing and Phase 3 |
| [#856](https://github.com/adubey/mantle-bloom/issues/856) | What makes a lake drop on the same call after load at different step lengths? | Phase 1, then 2B |
| [#856 ice follow-up](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8102811205) | Which changes in trapped glacier storage alter sea level or displace lake water? | Phase 1 capacity check |
| [#754](https://github.com/adubey/mantle-bloom/issues/754) | Which reversals survive the lake-ice fixes, and are glaciers involved? | Phase 1, then 2A and 2B |
| [#1264](https://github.com/adubey/mantle-bloom/issues/1264) | Which terrain writer creates the deep Malawi cells and the other inland pits? | 2C terrain provenance |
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
