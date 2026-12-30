# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

## Problem

A lake fills behind a ridge. A narrow river winds through a gap
and carries the surplus to the sea. Now average the valley, the
gap and both hillsides into one elevation. The river disappears
behind a dam that exists only on the map.

That is one way a simulated lake can get stuck. The river’s route
determines which lake drains. As the river cuts through rock and
drops sediment, it reshapes the route the next flood will take.

### Lakes that won't drain

A river can be much narrower than a [roughly 60 km cell](https://github.com/adubey/mantle-bloom/issues/367).
A coarse grid can bury a real outlet or send a river straight along
a grid axis into the wrong basin. Simply lowering every crossing
can empty real lakes too. In [Earth experiments](0024/experiments.md#historical-evidence),
lowering selected river crossings more than halved the flooded area
outside a sample of large lakes. Unguarded cuts drained Victoria,
Great Bear and Great Slave. We need to preserve the path through
a valley **and** the ridge separating it from the next valley.

### Lakes that flash

When we advance a mature world by 100,000 years at a time, a
nearly full lake can look empty in the next frame and full again
in the one after that. In [two recorded
reversals](https://github.com/adubey/mantle-bloom/issues/754), water
left as vapor from lake ice. Other reversals remain unexplained.

There is a way to look closer. [Reload a saved planet and advance it
one hour at a time](0024/diagnosis.md#what-the-old-trace-can-tell-us).
The old log showed large drops even over an hour. Did water spill
downstream, move into ice or change which basin it belonged to?
A lake can vanish from one cell while the planet keeps all its water.

### Rivers that fill their own valleys

Picture a river emerging from a steep valley onto a plain. After
a landslide it carries much more gravel. Will it scour the bed or
start building it up? Today a stretch of river with enough flow and a low
enough speed keeps **15%** of the passing load by default. One just above
the speed threshold keeps **nothing**, however heavy the load.
The model also strips loose cover before it cuts the rock beneath,
even where the river might cross patches of both within one cell.

That matters upstream. Deposits can raise a river bed and obstruct
a lake outlet. Erosion can reopen it. [Issue #367](https://github.com/adubey/mantle-bloom/issues/367)
asks us to implement **SPACE 1.0**, which calculates erosion and
deposition together. It gives us a specific change to test even
while the cause of a particular lake flash remains unknown.

### Decision requested

Approve the **[startup investigation](0024/diagnosis.md#first-decision)**
only. It traces sudden changes in lake volume after reload. The [first proposed implementation](#phase-1-minimum-viable-solution)
changes how rivers move sediment and needs its own decision. Neither
depends on the other.

[Investigations and implementations](#phases-and-dependencies) ·
[Nine closed issues](#work-carried-forward) · [Acceptance criteria](#acceptance-criteria)

## Phases and dependencies

### Investigations

Each produces evidence. None changes the simulated planet.

| Study | What we learn | What can start independently |
|---|---|---|
| **Startup** | Where did the water go after reload? Publish separate long and short reports. | Can start on its own. [#1475](https://github.com/adubey/mantle-bloom/issues/1475) blocks conclusions from affected short runs only. |
| **A. Access** | Could water actually reach the lake that received credit? | Needs a [detailed log and replay check](0024/reporting.md#only-after-a-new-decision). Can proceed before the startup verdict. |
| **B. Timing** | Can averaging a pulse of water create or hide a spill? | Start with equations. Saved worlds need the startup water accounts. |
| **C. Terrain and drainage** | Which outlets are missing, and which changes to the terrain create pits? | Compare fixed maps and trace terrain changes independently of each other and of startup. |

### Implementations

Each numbered phase changes model behavior. The numbers identify
proposals. **Only the last column sets the order.** Each change
requires separate approval and a comparison against current behavior.

| Phase | What changes in the simulation | Prerequisite |
|---|---|---|
| **1. [River sediment](0024/space.md)** | SPACE replaces fixed retention and all-or-nothing cover in rivers. | Independent of the lake studies. Check bare-bed calibration and rock accounting before coupling to world runs. |
| **2a. River timing** | Route releases over their actual duration through successive reaches and lakes. | B shows that averaging changes delivery. |
| **2b. Fixed outlets** | Let water cross a coarse cell along a verified low path on the Earth map. | C identifies the missing connection and A verifies the path. Independent of 2a. |
| **3. Moving outlets** | Keep a passage as plates move, bury it when sediment fills it and retire it if its path breaks. | 2b, terrain history, timing and access checks, and a closed rock budget. Cutting a new path also needs a power budget. |
| **4. Generated planets** | Use surviving passages to keep valleys draining after world generation. | Phase 3 must beat the existing fill in matched trials. Cutting is optional. |

For example, we can test sediment transport on a fixed river while
we investigate lake flashes on the unchanged model. A new river
bed can change a lake’s outlet, so **combining** two successful
changes requires a fresh comparison. The [delivery plan](0024/experiments.md#delivery-sequence)
also covers river direction and coastal spillways.

## Proposed solutions

A lake with a sustained surplus fills until water can cross a low point on its rim, called a
**sill**. Overflow and incision can connect formerly closed basins,
as along the Salt and Verde rivers [[Larson et al., 2020]](#ref-larson2020).
Models can represent basins filling, spilling and merging in sequence
[[Barnes et al., 2021]](#ref-barnes2021). On a coarse grid they also
need to preserve downstream connections [[Yamazaki et al., 2009]](#ref-yamazaki2009).
The route matters for travel time [[Raymond et al., 2012]](#ref-raymond2012)
and sediment transport [[Shobe et al., 2017]](#ref-shobe2017).

| Problem | Simpler option | Proposed approach and trade-off |
|---|---|---|
| A river drops sediment in the wrong places | Tune the retained fraction | Implement SPACE. It couples load, settling and exposed rock, at the cost of a new numerical solve. |
| A lake has no outlet | Lower the entire cell | Preserve a connected low passage. It needs more geometry but can leave neighboring basins separate. |
| A lake flashes | Smooth its level between frames | Trace the water first. Smoothing can hide both a genuine release and a bookkeeping error. |

## Design

### Phase 1. Minimum viable solution

**Replace the river erosion and deposition rule with SPACE 1.0.**
Keep the existing drainage map, water supply and lake outlets fixed
in the first comparison. For each reach, calculate how much exposed
rock the river cuts, how much loose sediment it picks up and how
much of the passing load settles. Send the remainder downstream.

Imagine two otherwise identical reaches. Each picks up 10 m³ of
loose sediment in a year. In the first, 6 m³ settle, so the cover
loses 4 m³. In the second, a landslide upstream brings enough
extra sediment that 16 m³ settle. The cover gains 6 m³ and
shields more of the rock on the next pass. The river can switch
from stripping its bed to burying it without changing speed.

The [SPACE implementation plan](0024/space.md) gives the equations,
the downstream solve, the fallback and the tests for [#367](https://github.com/adubey/mantle-bloom/issues/367).
Use the existing cell averages first. A separate channel floor,
abrasion by moving grains and excavation of new lake outlets each
need more evidence. Keep the current model if the simpler change
fails its tests.

### Startup investigation

Start with a saved planet. One **step** advances the simulation
by a chosen interval. Within that step the model may try several
lake temperatures, each time starting from the same water. Only
one solution supplies the next step. Follow that water once.

Time one 100,000-year step on a generated world with and without
observation. Then load the [short-run save](0024/diagnosis.md#first-decision)
twice, once for ten hourly steps and once for ten daily steps.
Allow about 140 seconds of stepping before controls at the
provisional rate. The [60 worker-hour ceiling](0024/diagnosis.md#run-budget)
covers all attempts for this investigation alone.

| How to observe a step | What it gives us | Main limitation |
|---|---|---|
| **Read the existing water accounts** | How much water stayed, spilled or lost its basin in the chosen solution | Some transfers lack timing or a destination |
| Record inputs and outputs of selected functions | See which storage limits applied and where displaced water went | Some decisions happen inside the function |
| Detailed replay, subject to review | Reconstruct individual transfers in order | Needs evidence that the missing information can change the answer |

If missing information could change a conclusion, stop for review
before building detailed replay. [How to read the water accounts](0024/reporting.md)
explains which transfers cancel when we add up all the lakes.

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

### Startup checks

All checks start at **0 of 3 attempts** under the [shared budget](0024/diagnosis.md#run-budget).
The first two checks validate the measurement tool. The two startup reports can finish
independently. Publish the signed residuals, supported and excluded
explanations, and remaining uncertainty for each scored event.

- [ ] **Accounts.** Reconcile the accepted ledger, separate pool
      and system losses, account for both ice handoffs and pass the
      [observation checks](0024/reporting.md#observation-checks).
- [ ] **Parity.** Runs with and without observation preserve state,
      caches, random sequence and saves on the [paired sample](0024/reporting.md#schedules-and-cohorts).
      Publish timing and failures.
- [ ] **Long runs.** On four saves compare ten 10,000-year steps
      with one 100,000-year step. Require accounts, parity and the
      [event report](0024/diagnosis.md#matching-a-drop).
- [ ] **Short runs.** On the same saves compare hourly and
      daily calls. Require the same checks plus the [source audit](0024/diagnosis.md#meltwater-check-for-each-save).
      Keep affected comparisons open until #1475 passes on both arms.
      This check alone cannot close the [full #856 investigation](0024/experiments.md#startup-and-reversals).

If no drop recurs, report that result. If several explanations fit,
say which ones. Missing observations or skipped runs keep the
corresponding check open.

### Phase 1 implementation

- [ ] **Behavior.** Match bare-rock erosion, expose bedrock gradually
      and demonstrate the switch from net erosion to net deposition
      as load rises on a reach where the old rule deposits nothing.
- [ ] **Accounting.** Conserve rock and its continental share, keep
      cover nonnegative and pass the [step-size and replay tests](0024/space.md#release-tests).
- [ ] **Integration.** Migrate channel growth, delta and floodplain
      behavior, diagnostic budgets and documentation. Preserve old
      saves and the deposition control. Stay within one extra
      downstream sweep of runtime.

## Falsification criteria

| What we find | What changes |
|---|---|
| A heavier load never reverses net erosion, or the reversal disappears at a finer step | Reject the sediment change. Check load, cover and integration before tuning. |
| Observation changes state or one entry disappears despite equal totals | Reject the report and locate the first divergence. |
| A faithfully recorded model transfer fails its balance | Preserve it and file the model defect. Withhold dependent claims. |
| The accepted trial lacks an orphan or tier posting | Rule out that posting for the event. Check both tiers and other exits. |
| Both sea levels give the same routing mask | Rule out direct reclassification. Check ice grounding separately. |
| No matching drop appears | Report which schedules rule out recurrence there. Do not infer a fix on a different revision. |

## Work carried forward

**Nine issues were closed for consolidation. None was closed as
a verified fix.** The startup study directly investigates #856, provides part
of the evidence needed for #754 and #855, and leaves six issues for
separate work. Each status links to the original closing comment.
The final column links to the work still owed.

| Source | Startup coverage | What would settle it |
|---|---|---|
| [#856](https://github.com/adubey/mantle-bloom/issues/856) Startup drops | [Direct investigation](https://github.com/adubey/mantle-bloom/issues/856#issuecomment-8213273871) | [Startup and B](0024/experiments.md#startup-and-reversals) · Accepted transfers, warm-ups and a verdict on the spill chain |
| [#754](https://github.com/adubey/mantle-bloom/issues/754) Lake reversals | [Partial evidence](https://github.com/adubey/mantle-bloom/issues/754#issuecomment-8213271391) | [B](0024/experiments.md#startup-and-reversals) · Remaining windows, history before lake ice and the role of glaciers |
| [#855](https://github.com/adubey/mantle-bloom/issues/855) Spill volume and discharge | [Partial evidence](https://github.com/adubey/mantle-bloom/issues/855#issuecomment-8213273122) | [B and 2a](0024/experiments.md#spill-volume-and-discharge) · Pulse regression and both saved-world comparisons |
| [#1274](https://github.com/adubey/mantle-bloom/issues/1274) Passes and trapped ice | [Deferred](https://github.com/adubey/mantle-bloom/issues/1274#issuecomment-8213275880) | [A and C](0024/experiments.md#passes-and-ice) · Through-cell connectivity, resolution and glacier trapping |
| [#1279](https://github.com/adubey/mantle-bloom/issues/1279) Lake regrowth | [Deferred](https://github.com/adubey/mantle-bloom/issues/1279#issuecomment-8213276596) | [C and 4](0024/experiments.md#regrowth-after-generation) · Regrowth census and fill versus incision |
| [#935](https://github.com/adubey/mantle-bloom/issues/935) Straight rivers | [Deferred](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8213274647) | [C and R1](0024/experiments.md#the-two-pits) · Four saves, route shape and basin capture |
| [#1264](https://github.com/adubey/mantle-bloom/issues/1264) Deep inland pits | [Deferred](https://github.com/adubey/mantle-bloom/issues/1264#issuecomment-8213275247) | [C](0024/experiments.md#inland-pits) · Trace both Malawi cells and count the other 19 |
| [#835](https://github.com/adubey/mantle-bloom/issues/835) Coastal spillways | [Deferred](https://github.com/adubey/mantle-bloom/issues/835#issuecomment-8213272174) | [R2](0024/experiments.md#coastal-spillways) · Sill tests, seed 407 and material balance |
| [#367](https://github.com/adubey/mantle-bloom/issues/367) River sediment | [Independent implementation](https://github.com/adubey/mantle-bloom/issues/367#issuecomment-8213270807) | [Phase 1](0024/space.md) · Implement SPACE, verify cover, provenance and convergence |

The proposal author owns the [open checklist](https://github.com/adubey/mantle-bloom/pull/1268)
during review. At acceptance mark the RFC and index **Accepted
(startup investigation only)** and copy all nine rows to the tracking issue.
Tag a row complete only with a linked result meeting its original
deliverable. An implementation request stays open on the tracker until the
change ships and passes its tests. Before parking this proposal, dropping a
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

## References

- <a id="ref-larson2020"></a> Larson, P. H., et al. (2020). Impact of drainage integration on basin geomorphology and landform evolution: A case study along the Salt and Verde rivers, Sonoran Desert, USA. *Geomorphology*, 371, 107439. [DOI](https://doi.org/10.1016/j.geomorph.2020.107439)
- <a id="ref-barnes2021"></a> Barnes, R., Callaghan, K. L., & Wickert, A. D. (2021). Computing water flow through complex landscapes – Part 3: Fill–Spill–Merge: flow routing in depression hierarchies. *Earth Surface Dynamics*, 9, 105–121. [DOI](https://doi.org/10.5194/esurf-9-105-2021)
- <a id="ref-yamazaki2009"></a> Yamazaki, D., Oki, T., & Kanae, S. (2009). Deriving a global river network map and its sub-grid topographic characteristics from a fine-resolution flow direction map. *Hydrology and Earth System Sciences*, 13, 2241–2251. [DOI](https://doi.org/10.5194/hess-13-2241-2009)
- <a id="ref-raymond2012"></a> Raymond, P. A., et al. (2012). Scaling the gas transfer velocity and hydraulic geometry in streams and small rivers. *Limnology and Oceanography: Fluids and Environments*, 2, 41–53. [DOI](https://doi.org/10.1215/21573689-1597669)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E., & Barnhart, K. R. (2017). The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport, bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10, 4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
