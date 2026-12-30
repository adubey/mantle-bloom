# RFC 0024 — Lake & River

- **Status** Draft
- **Date** 2026-12-18, expanded and revised 2026-12-30 UTC
- **Proposal** [PR #1268](https://github.com/adubey/mantle-bloom/pull/1268). Open the tracking issue at [acceptance](README.md#lifecycle).
- **Related** [#1239](https://github.com/adubey/mantle-bloom/issues/1239), [#1265](https://github.com/adubey/mantle-bloom/issues/1265), [#1285](https://github.com/adubey/mantle-bloom/issues/1285), [RFC 0015](0015-frozen-water-in-physical-units.md),
  [RFC 0022](0022-annual-climate-wind-and-lfpm.md) and the retained parts of withdrawn
  [RFC 0014](abandoned/0014-lake-water-volume-and-freezing.md) and
  [RFC 0016](abandoned/0016-effective-land-water-store.md).

**Decision requested.** Approve an optional water report and the
[limited startup comparison](0024/diagnosis.md#startup-and-reversals).
Capture inputs during a run and reconstruct the transfers offline.
Keep simulation results, caches and saves unchanged.

**Outside this decision.** The [research plan](0024/experiments.md)
preserves the proposed timing, erosion and terrain experiments. Even
their prototypes and longer diagnostic runs need a separate decision.
No model repair or new gameplay behavior is authorized here.

[Issue map](#work-carried-forward) · [Evidence](#what-the-experiments-say) · [Design](#design) ·
[Release checks](#acceptance-criteria) · [Reporting specification](0024/reporting.md) ·
[Run budget](0024/diagnosis.md#run-budget)

## Problem

**Where did the water go?** A lake can balance perfectly and still
tell us very little about the river downstream. Consider 100 m³ of
rain runoff on dry land. If the groundwater share is 60% and its
outlet is at sea, 60 m³ can reach the ocean directly. A drain at the
lake floor can route the remaining 40 m³ past the lake before it fills.
With no losses or change in river storage, the ocean receives all
100 m³. The lake solver correctly records zero.

Even a recorded spill leaves two questions. Could water reach the
chosen rim from the pool? When did the water cross it? A low point
on a distant boundary can hide an intervening ridge. An average over
100,000 years can hide a short flood.

### What the experiments say

The [historical comparisons](0024/diagnosis.md#historical-evidence)
explain why each release has a separate test.

- On Earth, guarded crossings cut wet area outside the reference lakes from
  13.29 to 5.09 million km² compared with depth burn alone. Several rivers
  overshot their references. Adjacent wet cells cannot establish shared
  lake ownership. The later [Earth v2 experiment](https://github.com/adubey/mantle-bloom/issues/1239#issuecomment-8212991311)
  preserved branches with external transfers and repeated forcing.
- On generated terrain, using existing beds alone increased lake area by
  0.6% at 1 Myr with 10 kyr steps. The shipped fill already reduced early
  lake coverage. Test added benefit against that baseline.
- A [routing change](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041)
  diverted 12.57 million km² to two pits while ocean export rose 0.24%.
  The [clock study](../analysis/issue811/README.md) also found releases
  tied to calls. The overflow spike was visible at short steps and absent
  at the default 100 kyr step. Test production impact independently.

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

Travel time depends on discharge [[Raymond et al., 2012]](#ref-raymond2012),
and the supply of sediment affects erosion [[Shobe et al., 2017]](#ref-shobe2017).
These are reasons to preserve the evidence about time and place before
choosing new physics.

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

The report follows four steps in one call. A **posting** is an entry
in the solver's accounts. A **crossing** requires evidence that water
could travel from the source through the chosen outlet. A transfer may
produce many postings. Some postings represent only bookkeeping.

| Step | What to trace | What could otherwise be missed |
|---|---|---|
| 1. Relocate water | Rain entering groundwater, water leaving ice and bare snowmelt | Direct discharge to sea or an apparent source at the wrong cell |
| 2. Route incoming rivers | Floor drains, water held in reaches, losses and settlement | Runoff passing a lake without entering it |
| 3. Fill and spill lakes | The accepted temperature trial, each pool, outlet, transfer and time interval | Temporary transfers between pools or repeated trial volumes |
| 4. Route exported water | First settlement, then any correction to the ocean account | The original recipient before reassignment |

Publish the ordered log alongside the physical interpretation. For
each transfer show the source, intended and observed recipient, volume
in m³ and supported time interval. Keep uncertain destinations and
unknown times visible. A faithful report can expose a routing defect.

### Detailed design

The [reporting specification](0024/reporting.md) defines the snapshot,
replay, accounts, test cases and [runtime limits](0024/reporting.md#runtime-and-storage).
Use the [coverage calculation](0024/diagnosis.md#destination-coverage)
to distinguish missing observations from missing water. Check the
[route to the chosen rim](0024/reporting.md#access-to-the-outlet)
before certifying a crossing.

1. Freeze the control, inputs, fixtures and scoring rules. Use the
   [development seeds and two schedules](0024/reporting.md#schedules-and-cohorts).
2. Run the fixtures and [cost pilot](0024/diagnosis.md#run-budget).
   Stop for review if the projection exceeds 60 worker-hours.
3. Check development worlds and the four startup saves. Publish known
   defects with the first failing handoff. A repair needs separate approval.
4. Freeze the report and run both schedules once on the reserved seeds.
   Publish results and limitations even when a check fails.

### Assumptions and uncertainty

Replaying the same computation establishes what the solver did. It
cannot by itself establish that the physics was right. An independent
path and volume check can rule out a claimed crossing. Neither a
snapshot nor a finer replay can recover the timing of an unknown storm
from its total. Keep the original time bounds in that case.

## Acceptance criteria

### Reporting release

All three checks start at **0 of 3 iterations**. None has run. A change
and cohort rerun uses one iteration. Review an exhausted check before
another attempt. Use new reserved cases if a result informs a revision.

- [ ] **P1-accounts.** Reproduce live outputs exactly. Pass the
      [routing and lake fixtures](0024/reporting.md#routing-fixtures)
      with zero lost or duplicate entries. Preserve native residuals.
      Compare the report to what the solver did, even when it was wrong.
- [ ] **P1-parity.** Capture on and off must preserve all physical
      fields, random state, inventories, legacy trace, caches and
      reload behavior. Pass the [cost checks](0024/reporting.md#runtime-and-storage)
      on the [specified sample](0024/diagnosis.md#timing-sample).
- [ ] **P1-coverage.** Independently account for sources and candidate
      handoffs. Certify at least 90% by volume on each matched schedule
      in each generated cohort. Count uncertainty at every distinct
      handoff. An unknown denominator cannot pass. Publish the separate
      disposal share. Flag high disposal even when measured accurately.

If coverage falls short, keep the diagnostic log and publish the
shortfall. Withhold a general physical interpretation. A known high
disposal share alone cannot invalidate a faithful report.

## Falsification criteria

| Observation | Decision |
|---|---|
| A replay differs from the live result, or an event vanishes despite equal totals | Reject the report. Locate the first divergence before scoring it. |
| The report agrees with the control, but the recipient violates the native routing rule | Record a solver defect. Preserve what happened in the report. |
| The native outlet lies beyond an impassable barrier | Count the amount as uncovered. Matching the native index cannot certify a crossing. |
| All certified recipients agree with the independent reconstruction | Rule out a mismatch only for those transfers. Require full coverage for a cohort-wide conclusion. |
| Only an average input is known | Withhold a narrower time or peak rate. Leave the timing hypothesis open. |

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
