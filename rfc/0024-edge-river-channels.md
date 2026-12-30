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

A lake can drain without the ocean ever reaching its bed. Imagine a river
cutting through the ridge that held it in. The next time the model
draws its drainage map, the lake bed drains to the coast. The old
water has lost its basin. The solver calls it **orphaned**. Some
of that water may still be in a river when the step ends.

[An earlier experiment](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8102811205)
on seed 1789257378 gives us a way to look for this. On the second
hourly step, the trace shows a large drop in lake storage. The
ocean subset of the orphan total is zero. On the third step it
is 99%. If the trace used the [historical code’s](0024/diagnosis.md#what-the-old-trace-can-tell-us)
orphan counter, this tells us whether the **old water’s cell** is
now ocean. To learn where water from a land cell ended up, we
have to follow the river.

There is another wrinkle. The trace added six attempts to settle
lake temperature. Each began with the same water. Only one became
the next state of the planet. On step six the reported orphan and
lake-tier overflow totals were both zero. That still leaves a
separate sea-tier limit, changes in glacier cover and ordinary
spill over a lower rim to investigate.

### Decision requested

Approve **Phase 1 only**. Start with the [existing ledger and trace](0024/diagnosis.md#first-decision).
If a record is missing, observe the relevant function calls from
a separate debug process. Keep the simulation and saves unchanged.
If a gap still matters, **stop for review before building detailed
replay**.

Time one matched 100 kyr pair first to check the cost. Then run
ten hourly steps and ten daily steps from the same save, about
**140 seconds of stepping** at the provisional rate before controls. The
[run budget](0024/diagnosis.md#run-budget) caps all attempts at 60
worker-hours. [#1475](https://github.com/adubey/mantle-bloom/issues/1475)
blocks interpretation of affected short runs. The probe can still
show whether the records we need are available.

[Phase 1 measurements](0024/reporting.md) · [Release checks](#acceptance-criteria) ·
[Nine closed issues](#work-carried-forward)

## Work carried forward

**Nine issues were closed for consolidation. None was closed as
a verified fix.** Phase 1 directly investigates #856, provides part
of the evidence needed for #754 and #855, and leaves six studies for
later decisions. Each status links to the original closing comment.
The final column links to the work still owed.

| Source | Phase 1 coverage | What would settle it |
|---|---|---|
| [#856](https://github.com/adubey/mantle-bloom/issues/856) Startup drops | [Direct investigation](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8213273871) | [1 and 2B](0024/experiments.md#startup-and-reversals) · Accepted transfers, warm-ups and a verdict on the spill chain |
| [#754](https://github.com/adubey/mantle-bloom/issues/754) Lake reversals | [Partial evidence](https://github.com/adubey/mantle-bloom/issues/754#issuecomment-8213271391) | [2B](0024/experiments.md#startup-and-reversals) · Remaining windows, history before lake ice and the role of glaciers |
| [#855](https://github.com/adubey/mantle-bloom/issues/855) Spill volume and discharge | [Partial evidence](https://github.com/adubey/mantle-bloom/issues/855#issuecomment-8213273122) | [2B and 3](0024/experiments.md#spill-volume-and-discharge) · Pulse regression and both saved-world comparisons |
| [#1274](https://github.com/adubey/mantle-bloom/issues/1274) Passes and trapped ice | [Deferred](https://github.com/adubey/mantle-bloom/issues/1274#issuecomment-8213275880) | [2A and 2C](0024/experiments.md#passes-and-ice) · Through-cell connectivity, resolution and glacier trapping |
| [#1279](https://github.com/adubey/mantle-bloom/issues/1279) Lake regrowth | [Deferred](https://github.com/adubey/mantle-bloom/issues/1279#issuecomment-8213276596) | [2C and 5](0024/experiments.md#regrowth-after-generation) · Regrowth census and fill versus incision |
| [#935](https://github.com/adubey/mantle-bloom/issues/935) Straight rivers | [Deferred](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8213274647) | [2C and R1](0024/experiments.md#the-two-pits) · Four saves, route shape and basin capture |
| [#1264](https://github.com/adubey/mantle-bloom/issues/1264) Deep inland pits | [Deferred](https://github.com/adubey/mantle-bloom/issues/1264#issuecomment-8213275247) | [2C](0024/experiments.md#inland-pits) · Trace both Malawi cells and count the other 19 |
| [#835](https://github.com/adubey/mantle-bloom/issues/835) Coastal spillways | [Deferred](https://github.com/adubey/mantle-bloom/issues/835#issuecomment-8213272174) | [R2](0024/experiments.md#coastal-spillways) · Sill tests, seed 407 and material balance |
| [#367](https://github.com/adubey/mantle-bloom/issues/367) River sediment | [Deferred](https://github.com/adubey/mantle-bloom/issues/367#issuecomment-8213270807) | [R3](0024/experiments.md#sediment-and-cover) · Transport, partial cover, provenance and convergence |

The proposal author owns the [open checklist](https://github.com/adubey/mantle-bloom/pull/1268)
during review. At acceptance mark the RFC and index **Accepted
(Phase 1 only)** and copy all nine rows to the tracking issue.
Tag a row complete only with a linked result meeting its original
deliverable. A Phase 1 report or later design alone cannot close an
implementation request. Before parking this proposal, dropping a
branch or closing the tracker, reopen unresolved sources or link
each to an open successor with the outstanding tests. Retain
[#1475](https://github.com/adubey/mantle-bloom/issues/1475) as an
independent prerequisite for affected short runs.

[#1239](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-8212991311)
closed separately with the Earth v2 starting map. Its [evidence and
remaining checks](0024/experiments.md#historical-evidence) inform
the outlet study. It is outside the nine.

Keep behavior-preserving optimization ([#1422](https://github.com/adubey/mantle-bloom/issues/1422) and [#1419](https://github.com/adubey/mantle-bloom/issues/1419)), the watershed lesson ([#1223](https://github.com/adubey/mantle-bloom/issues/1223)),
lesson data packaging ([#1448](https://github.com/adubey/mantle-bloom/issues/1448)) and trench recycling ([#304](https://github.com/adubey/mantle-bloom/issues/304)) independent. The last question
starts downstream of our offshore sediment handoff. A change to how plates create crust
also needs its own decision after the [#1264](https://github.com/adubey/mantle-bloom/issues/1264) diagnosis.

## Phases and dependencies

Numbers group decisions. **Only the dependencies in the last column
impose an order.** A later study needs its own approval. A failed
branch stops only work that uses its results.

| Phase | Question and deliverable | What must come first |
|---|---|---|
| **1. Water accounts and startup** | Which transfers did the simulation keep? Check the accepted solve and publish long and short startup reports. | Nothing else in this RFC. The tool can ship while individual short runs wait for the meltwater fix. |
| **2A. Access** | Could liquid reach the credited pool under the model’s imposed supplies? Pilot a separate [access test](https://github.com/adubey/mantle-bloom/blob/f0b4875b765edd5d7df78b349e79b68ed509b687/rfc/0024/access.md). | Detailed log and parity under a separate decision. No need to wait for startup attribution. |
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
| Observe selected functions externally | Recover the accepted solver ledger, cap counts, displacement and outlet routing | Cannot see every decision inside a function |
| Detailed replay, subject to review | Recover missing order and ownership inside a solve | Needs evidence that the missing information can change the answer |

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

For each drop, reconcile the accepted solve and follow each significant
pool’s water to the next account. A handoff to a neighboring lake
changes the first pool without reducing total lake storage. A transfer
to a glacier leaves the lake system even if the lake solver never
sees it. Keep these [accounting boundaries](0024/reporting.md#reconciling-the-lake-log)
separate.

Measure what the solver booked. A lake can send 1,000 m³ over a
storage limit even when 900 m³ would have spilled over its natural
rim anyway. Only the difference could be attributed to that limit.
The [startup study](0024/diagnosis.md#matching-a-drop) reports transfers
and tests proposed explanations. It cannot assign causal shares
from counter totals.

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
The first two release the probe. The two startup reports can finish
independently. Publish the signed residuals, supported and excluded
explanations, and remaining uncertainty for each scored event.

- [ ] **P1-accounts.** Reconcile the accepted ledger, separate pool
      and system losses, account for both ice handoffs and pass the
      [observation checks](0024/reporting.md#observation-checks).
- [ ] **P1-parity.** Runs with and without observation preserve state,
      caches, random sequence and saves on the [paired sample](0024/reporting.md#schedules-and-cohorts).
      Publish timing and failures.
- [ ] **P1-startup-long.** On four saves compare ten 10 kyr calls
      with one 100 kyr call. Require accounts, parity and the
      [event report](0024/diagnosis.md#matching-a-drop).
- [ ] **P1-startup-short.** On the same saves compare hourly and
      daily calls. Require the same checks plus the [source audit](0024/diagnosis.md#meltwater-check-for-each-save).
      Keep affected comparisons open until #1475 passes on both arms.
      This check alone cannot close the [full #856 investigation](0024/experiments.md#startup-and-reversals).

A measured absence or an ambiguity left by complete observations
is a result. Missing required observations or unrun schedules keep
the affected check open.

## Falsification criteria

| What we find | What changes |
|---|---|
| Observation changes state or one entry disappears despite equal totals | Reject the report and locate the first divergence. |
| A faithfully recorded model transfer fails its balance | Preserve it and file the model defect. Withhold dependent claims. |
| The accepted trial lacks an orphan or tier posting | Rule out that posting for the event. Check both tiers and other exits. |
| Both sea levels give the same routing mask | Rule out direct reclassification. Check ice grounding separately. |
| No matching drop appears | Report which schedules rule out recurrence there. Do not infer a fix on a different revision. |

Return to step two. Did the old lake bed acquire a downhill route
while it was still on land? And by the time the next map was drawn,
how much of that water was still on its way?

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
