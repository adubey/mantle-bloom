# RFC 0028 — Account for what a step or cell cannot resolve

- **Status** Accepted (revised 2027-01-01 to fold in #682 and #969; revised 2026-12-30 to extend principle 3, owner confirmed 2026-12-30)
- **Revisions** [Revision note](#revision-note)
- **Tracking issue** [#1480](https://github.com/adubey/mantle-bloom/issues/1480)
- **Date** 2026-12-30
- **Related issues** [#1471, landslides](https://github.com/adubey/mantle-bloom/issues/1471),
  [#969, rift lines (moved into #1480)](https://github.com/adubey/mantle-bloom/issues/969),
  [#682, adaptive collision timesteps (moved into #1480)](https://github.com/adubey/mantle-bloom/issues/682),
  [#811, time-scale mismatches](https://github.com/adubey/mantle-bloom/issues/811),
  [#1421, ocean reuse](https://github.com/adubey/mantle-bloom/issues/1421)
- **Related RFCs** [0012](0012-physics-first-simulation.md),
  [0015](0015-frozen-water-in-physical-units.md),
  [0018](0018-plates-split-along-weak-open-paths.md) and
  [0024](0024-edge-river-channels.md)
- **Companion audit** [Where the grid and clock change the answer](../analysis/exploration-discretization/README.md)

## Problem

A river can pass through one model cell or four on its way across the same plain.
Today, if every cell qualifies for deposition, the first representation drops 15% of
the load and the second drops **47.8%**. Both conserve every grain. The finer grid
gave the river four chances to deposit, even though it travelled the same distance.

The same problem arises in time. A shorter step can give a slope more chances to
fail, a rift more chances to split or an ocean solver more time to adjust. Conversely,
a longer step can hide a whole event. We call the choice of steps and cells
**discretization**. We use **unresolved** for what takes place inside a step or
cell, such as a river sweeping back and forth across a valley. Even a calculation
that converges perfectly can leave out that work.

**Decision.** Extend [principle 3](../docs/design-principles.md#3-quantize-for-tractability-but-account-for-losses-due-to-quantization)
to cover the information lost when we divide time into steps and space into cells.
Test it on two independent examples. Keep each model change with the process
that owns it. This phase leaves production parameters and saves unchanged.

### Principle 3 — Quantize for tractability, but account for losses due to quantization.

> Model fast processes in aggregate over long steps. Preserve the effects of
> events, thresholds and routes that the chosen step or cell can hide.
> Derive the effect applied at this resolution from the process's timescale,
> footprint and available material. If it needs an empirical correction, give
> the correction a measured range of validity.
>
> Change the step length and cell size independently. Check that the same forcing
> delivers the right cumulative effect and that the right places receive it.
> When feedback changes the forcing, report how much the outcomes vary and where
> the approximation stops being useful.

**If we split this interval or cell in two, what gets applied twice, what
disappears, and which coefficient has to change?** [Principles 4 and 5](../docs/design-principles.md)
guide how we measure area and choose units. Principles 2, 6 and 9 govern
cost, budgets and evidence. A test with a fixed forcing history can demand
much closer agreement than a pair of planets whose plate boundaries have diverged.

### Evidence and its limits

| Observation | What it tells us | What we still need to separate |
|---|---|---|
| [#1471](https://github.com/adubey/mantle-bloom/issues/1471), model `426659ac`, seed 635056485 at 452.8 Myr, plates fixed and lake capture on. Over 1 Myr, steps of 1,000, 100, 20 and 10 kyr removed 19.20, 41.39, 49.21 and 52.66 million km³ of continental material by landsliding. | Holding the earthquake multiplier fixed left 79% of the original gap. Integrating shaking alone would miss much of the problem. | Changing relief after unloading, the shared limit on removal, event exposure, deposition and changing receivers. These replays share an opening state. Their later slopes can differ. |
| [#969](https://github.com/adubey/mantle-bloom/issues/969) and [the original measurements](../analysis/issue958/README.md), plates only, 200 Myr, `rifting-baseline-brake-off`. At 1 versus 0.5 Myr, splits were 23→38, 15→16 and 10→19 on seeds 106533960, 1097624328 and 1397817354. | The total rose from 48 to 73 (+52%) while both schedules met six of ten targets. A pooled realism score can hide a rate change. | The first divergence could be in line choice, strain, healing, breakthrough or the one-split-per-step rule. This historical arm cannot diagnose the current slab-driven runs. |
| [Glacial abrasion](../analysis/issue973/README.md), 10 Myr at 0.25 and 1 Myr. Integrating abrasion while the bed changed reduced reported gaps from 66.5% to 16.62% and 70.4% to 36.45% on seeds 649658380 and 997271774. | A local integration change can help. One world still missed the working 20% target. | The residual and the cost of the ice march need separate accounting. This result supplies no landslide coefficient. |

These are earlier investigations, not fresh world replays. The historical saves
are not available for download from this RFC. Use the linked reports for the
controls and provenance. A seed alone cannot recreate a mature world.

### A reproducible spatial example

At `28cc5178`, [erosion](../backend/app/hydroclimate/erosion.py) uses
`DEPOSITION_FRACTION = 0.15` at multiplier 1 on qualifying slow, high-flow
nodes. The [router](../backend/rust/src/hydrology.rs) removes that fraction
from what reaches each node. With no other losses the exported fraction is
`(1 − 0.15)^n` for n qualifying nodes. The table reports direct calls to the routing kernel
with 100 m³ at the head of a descending chain ending at one ocean node.

| Segments in one reach | Settled (m³) | Exported (m³) | Exported with the distance calculation below (m³) |
|---:|---:|---:|---:|
| 1 | 15.000 | 85.000 | 85.000 |
| 2 | 27.750 | 72.250 | 85.000 |
| 4 | 47.799 | 52.201 | 85.000 |
| 8 | 72.751 | 27.249 | 85.000 |
| 2 (25/75) | 27.750 | 72.250 | 85.000 |

Reproduce from the repository root with the Rust extension built.

```bash
PYTHONPATH=backend backend/.venv/bin/python - <<'PY'
import numpy as np
from app.hydroclimate import erosion, hydrology_routing as routing

p = erosion.DEPOSITION_FRACTION
for lengths in [[1/n] * n for n in (1, 2, 4, 8)] + [[0.25, 0.75]]:
    n = len(lengths)
    ocean = np.arange(n + 1) == n
    source = np.zeros(n + 1)
    source[0] = 100.
    chain = (np.arange(n, -1, -1, dtype=float), ocean, np.r_[np.arange(1, n + 1), -1], source)
    for f in (np.full(n, p), -np.expm1(np.log1p(-p) * np.array(lengths))):
        r = routing.route_downstream(*chain, retain_fraction=np.r_[f, 0.])
        print(lengths, r.retained.sum(), r.ocean_export.sum(), r.residual)
PY
```

The largest absolute residual was below 2 × 10⁻¹⁴ m³. This isolates the
consequence of a prescribed mask. It bypasses the flow and slope tests, lake
capture, coastal spreading and column writes. It cannot predict the sign or size
of a whole-world grid effect, or establish how much sediment a real river retains.

## Proposed solutions

### What the unresolved processes do

A migrating channel cuts one bank and builds bars nearby. Field estimates from
four US rivers distinguish gross erosion from the smaller local imbalance
[[Lauer & Parker, 2008]](#ref-lauer2008). A reach can therefore rework a large
area while exporting little net sediment. SPACE models sediment entrainment,
deposition and bedrock erosion together [[Shobe et al., 2017]](#ref-shobe2017).
That answers a different question from how much of a valley the channel visits.

An ocean has several adjustment times. Even the direction of the response can
differ between transient and equilibrium overturning in idealized deep-ocean
models [[Jansen et al., 2018]](#ref-jansen2018). Our wind-driven surface layer
cannot represent that deep circulation. We must specify whether climate needs a
snapshot after a defined spin-up, a settled surface response or an interval mean.
Those are different quantities.

| Approach | Advantage | Failure mode or cost |
|---|---|---|
| Shorten every step and refine the whole grid | Useful reference when the process becomes resolved | Repeats expensive unrelated work. A per-cell fraction can get worse with refinement. |
| Fit a different table of multipliers at each speed and density | Cheap to evaluate inside a measured range | Can conceal double counting or missing physics. Changing speed mid-run can introduce jumps. |
| Derive local updates, measure residuals, then fit only what remains unresolved **(recommended)** | Keeps the physical interpretation across resolutions and isolates costs | Each process needs a local reference and a stated range. Some need extra state. |

Change one component's integration or exchange frequency at a time. This follows
the attribution strategy of [[Wan et al., 2021]](#ref-wan2021) in an atmosphere
model. Its results supply no numerical thresholds for this planet.

## Design

### Which parameters should change?

Keep a physical rate, lifetime or length fixed when its meaning is unchanged.
Compute the fraction, weight or number of local updates again at the **actual**
step and geometry, including a short final interval. A fitted representation of
unresolved behavior may itself vary with resolution. Keep those two operations
separate so we can tell which one improved the result.

| Process | Quantity kept fixed | Quantity computed locally | Check |
|---|---|---|---|
| Relaxation toward a fixed target | Response time τ in years | Fraction `1 − exp(−Δt/τ)` of the remaining difference | Two half steps compose to one full step. |
| A finite pulse | Event history and total volume in m³ | Integral of m³/yr over the overlap with the step | Splitting an event across boundaries neither loses it nor delivers it twice. |
| An arrival process with constant hazard | λ in events/yr | Probability of at least one arrival `1 − exp(−λΔt)` | When arrivals can repeat, consume all event times. One yes/no draw loses events. |
| Uniform passive settling along a path | Removal length L in m | Fraction `1 − exp(−ℓ/L)` over actual path length ℓ in m | Transmission multiplies over unequal segments. |
| A partly occupied cell | Physical footprint and local flux in m/yr | Volume `∫ flux × active area dt` in m³ | Sum disjoint footprints, then divide by the receiving cell's own area for thickness. |

For example, with an illustrative τ of 1 Myr the applied fraction is 0.6321
at 1 Myr and 0.3935 at 0.5 Myr. Two half steps act on the remaining difference,
giving `1 − (1 − 0.3935)² ≈ 0.6321`. Halving 0.6321 would give only 0.5322
in total. If a process has a known reference fraction p over an interval h,
`p(Δt) = −expm1(log1p(−p) × Δt/h)` works **only** for this constant fractional
decay law. The reach example uses the same derivation in distance, with
`ℓ/h = 1/n` for equal segments and 0.25 and 0.75 for the unequal pair,
where h is the reach length. No physical length can be inferred from the current
0.15 alone. The diagnostic fixes a whole reach by construction.

Use positive scales, nonnegative durations and lengths. Zero exposure gives
zero effect. Handle p = 0 and p = 1 explicitly before taking logs. Bound final
fractions to [0, 1] and report any clipping beyond roundoff. If the forcing
changes, integrate along its path, split at thresholds or use a bounded local
solve. A constant-target formula cannot restore relief, invent missed eligible
events or move a channel sideways.

For a genuinely empirical correction, first report the remaining error against
an independent reference. State its units, the ratios it depends on (for example
Δt/τ and channel width/cell width), its resolved limit, interpolation, bounds and
behavior outside the tested range. Compare with **no correction** on intermediate
resolutions and a schedule that changes speed. Outside the range, report the
limitation and use a verified fallback if available. Never silently extrapolate
or adjust parameters in response to a disappointing world score.

### When an effective rate may depend on resolution

Suppose erosion occurs only above a threshold slope s₀. Within a cell, two
equal areas have slopes 0 and 2s₀. With the illustrative law
`E = k max(s − s₀, 0)`, where slope is dimensionless and k is in m/yr,
the mean erosion rate is `k s₀/2`. Applying the law to the mean slope gives
zero. No finite multiplier on zero fixes this. The same error occurs if one
slope spends half the interval steep and half flat.

A useful coarse description here is the fraction of area and time above
threshold times the mean excess slope **while active** times k. This is an
identity for this law before material limits. The approximation lies in
estimating those two statistics from resolved terrain. Measure them by
aggregating a finer reference over the actual cell and interval. Test whether
a single estimate works across scales before fitting a dependence on spacing
or duration. When the variation is resolved, use the local law directly and
remove the corresponding unresolved contribution. Otherwise both paths can
charge for the same erosion.

### How to find the next cases

For a proposed change, record the following in its issue or model page. One
paragraph is enough for a simple rate.

1. **Outcome and owner.** What crosses the boundary, in what units, and who
   books it? Identify snapshots, rates, interval totals and numerical work
   separately. Name the downstream consumer and a spatial measure as well as a sum.
2. **Scales.** Compare the actual interval with the process lifetime and exchange
   cadence. Compare the active width, travel distance or swept area with local
   edge lengths and cell areas. Flag one-per-call limits, fixed fractions per
   hop, integer search radii, endpoint sampling, cached solutions and thresholds.
3. **Reference and range.** Prescribe the forcing, compare against an analytic
   case, a resolved calculation or observations, and name the tolerance, cost and
   failure response before tuning. Smaller steps alone do not establish accuracy.

Start with a controlled comparison. Then vary the exchange cadence with the
local solver fixed. Finally let both sides respond. For coupled worlds, report
per-seed rates, distributions, the first divergent stage and uncertainty at
matched physical times. Exact coastlines, event identities after the forcing
diverges and cell-by-cell elevations are poor acceptance metrics.

Where both axes matter, use a small crossed experiment. Evaluate the same
observable Y at coarse and fine time steps on both coarse and fine grids. Report
the time difference on each grid and subtract the two differences. A large
remainder means that a timestep correction measured on one grid may fail on
another. Preserve integrated inputs and compare on common physical regions.
A newly generated world at higher density is a separate robustness check.

For a first screen, use a 1 Myr window, 1 Myr and 0.5 Myr steps, and a
prescribed patch at spacing d and d/2 in both directions. Add 10 kyr steps
for processes that can finish inside 0.5 Myr. These are starting comparisons,
not a claim of support. Repeat with the event shifted relative to step
boundaries and the valley shifted by half a cell. Phase sensitivity can be
large even when two aligned grids agree.

### Independent applications

**1. Landslides — continue [#1471](https://github.com/adubey/mantle-bloom/issues/1471).**
[The source](../backend/app/hydroclimate/erosion.py) multiplies demand by elapsed
time and samples the earthquake enhancement at the world clock. After glacier
priority the other processes share a limit based on available column and the
larger of neighbor drop and working river cut. A longer step can hit the limit
while several shorter ones can act on newly exposed relief.

Measure requested, limited and applied removal, renewed relief and destination
volumes separately. First hold shaking constant, then integrate a known pulse
that begins and ends inside a step. Update the working slope for isostatic
response and receiver deposition. Compare with the single-slope reference
before allowing the route to change. Debit loose cover and substrate once,
preserving the continental share. Keep the issue's <5% controlled criterion
for 1 × 1 Myr versus 100 × 10 kyr, its intermediate schedules and its separate
coupled replay report. No new global erosion multiplier.

**2. Rifting — [#969](https://github.com/adubey/mantle-bloom/issues/969)
(moved into [#1480](https://github.com/adubey/mantle-bloom/issues/1480); informs [RFC 0018 D1](0018-plates-split-along-weak-open-paths.md)).**
[`damage_pass`](../backend/app/rift_damage.py) visits all plates and
[`advance_rift`](../backend/app/rift_lines.py) already substeps strain.
[Split selection](../backend/app/merge_split.py) allows at most one completion
per world step. Halving the step doubles the maximum opportunities per Myr.
It only matters when candidates compete or expire.

Use the three worlds and schedules above with both split methods under D1's
current controls. Record onset, tip advance, healing, eligible lines, deferred
candidates and their later completions. If eligibility already differs, follow
strain and line selection. If only completion differs, test scheduling. If
neither changes materially, leave the mechanism alone. Preserve D1's per-seed
20% test against 1 Myr, zero-count rule and 1 Myr realism score. Multiplying a
split probability by 48/73 would assume a cause the counts cannot identify.
Model changes still go through RFC 0018.

**3. Adaptive timesteps around predicted collisions — [#682](https://github.com/adubey/mantle-bloom/issues/682)
(moved into [#1480](https://github.com/adubey/mantle-bloom/issues/1480); follow-up from [RFC 0012](0012-physics-first-simulation.md)).**
Treat this as an investigation, not an approved algorithm:

- Predict the earliest collision time within the current step from plate
  positions and motion; reduce the step size when a collision is predicted
  and recompute as the event approaches.
- Resolve the collision near its predicted time, advance the remainder of the
  original interval using the post-collision state, and gradually return to the
  configured nominal step size.
- Compare against fixed-step runs on matched seeds, including a fine-step
  reference, recording collision timing/order, topology, continuous metrics,
  runtime and per-seed variation.
- Assess prediction error, event detection for multiple possible collisions,
  and whether other processes still show timestep sensitivity (see also
  [#811](https://github.com/adubey/mantle-bloom/issues/811) and
  [analysis/issue811/README.md](../analysis/issue811/README.md) for time-scale
  mismatches across lakes, glaciers, wind and rain).

**4. Oceans — isolate solver work from elapsed years.**
The [climate solve](../backend/app/hydroclimate/climate.py) passes surface
temperature to moisture. [Ocean reuse](../backend/app/hydroclimate/ocean_reuse.py)
normally continues for 10 solver days per call and advances 180 days on a
scheduled refresh after 1 Myr. A change such as opening a strait can force a
restart. With a common full solution at time zero and calls at interval ends,
unchanged inputs give **180 additional solver days** in one 1 Myr call versus
**1,170** in 100 calls of 10 kyr (99 × 10 + 180). These are computational
choices. Neither duration describes a million years of ocean history.

[Earlier comparisons](../analysis/issue1421/README.md) found that continuing
through refreshes brought currents closer to a longer solve. Reproducing the
180-day cold start more closely could therefore move the answer farther from
a settled surface response. Compare both references before changing the schedule.

A small independent diagnostic could feed the same wind, heating and wet mask
to both schedules, then prescribe one strait opening at the same physical time.
Compare area-weighted current and coastal temperature errors, downstream coastal
rainfall and cost with 3,600- and 7,200-day fixed-input solves. If those references
still disagree as much as the schedules, report an inconclusive result. If only
the unchanged case drifts, test a residual-based stopping rule. If the jump
occurs at the opening, inspect connectivity and the handoff of the new mask.
If rainfall and temperature are insensitive, keep the cheaper solve.

**5. Rivers — distinguish transport along a channel from migration across a plain.**
Give the fixed-reach example to [RFC 0024's SPACE proposal](0024/space.md)
as a refinement test. Its well-mixed reaches can approach a limit with
refinement without satisfying exact exponential composition at every resolution.
Do not add a second sediment sink alongside that proposal.

Separately, ask whether a migrating channel can flatten the valley floor
while leaving terraces intact. Present [channel width growth and deposition](../backend/app/hydroclimate/erosion.py)
give a width and a local retained load. Neither specifies which banks have been
visited. A first offline test could prescribe the channel path on a fine valley,
then aggregate the same path onto successively larger cells.

- Intersect the **union** of visited strips with inundatable valley area.
  A 100 m wide, 10 km long straight channel occupies 1 km² at one instant.
  If it sweeps a 2 km wide belt it can visit 20 km² of a 100 km² cell.
  A second pass over the same strip adds no new area. These are example
  geometries, not measured migration rates.
- Measure gross bank cut, bar deposition, net export, unique area visited and
  the change in valley-floor elevation spread. Revisits can move more sediment
  even when unique area stops growing. Use a stationary channel, a confined
  valley and a mobile channel with identical inlet load as controls.
- Test whether one mean elevation can reproduce those outcomes. Moving 1 m
  of sediment off 1 km² and depositing it on another 1 km² within the same
  cell transfers 10⁶ m³ with zero mean-height change. A mean alone cannot
  encode the lost relief. If that loss changes later routing, compare a
  compact valley-floor and bank representation with the fine reference.
  If it has no measurable consequence at the target scale, keep the mean.

The footprint limits where material can move. It supplies no new sediment.
Any future bank source must debit available material and feed the existing
route once. Mobile cover is a share of crust. A second elevation or persistent
visit history would need its own remapping, save migration and validation
proposal. A smoother river drawing would not test these outcomes.

**Other inexpensive checks** can proceed separately.

| Candidate | Smallest discriminating check | Decision |
|---|---|---|
| [River transit](../backend/app/hydroclimate/hydrology_routing.py) | The real-unit route uses a reference 100 kyr loss per node. The [legacy erosion forcing](../backend/app/hydroclimate/hydrology.py) uses the actual step. Hold temperature, source and physical path fixed. Vary node count and duration separately. Compare fractional loss in each stream, never add the two. | If only one stream moves, trace its consumers before changing either. If physical discharge changes with subdivision, investigate exposure along the path. |
| [Moving plate contacts](https://github.com/adubey/mantle-bloom/issues/682) | Compare distance travelled normal to a boundary with local spacing. Prescribe a crossing between samples. Measure first contact time and integrated convergence with a split at contact. | If the contact is skipped, try event-local stepping before changing plate strength. |
| [Plume arrivals](../backend/app/plumes.py) | Use the [existing partition tests](../backend/unit_tests/test_plumes.py) as a positive control. They check seed 11 arrivals with fixed centers and separately compare delivery over 1 and 10 Myr steps. | If the arrivals agree but volumes differ, inspect emplacement. Preserve the existing event-indexed draws. |

### Phase 1: Minimum Viable Solution (MVS)

Extend principle 3 in the design guide and add its split-in-two question to
the simulation change guidance. Publish two worked checks, one in time and
one in space. Use the existing landslide issue for the first real model fix.
It and the rift investigation can proceed independently of this RFC. The new
work here is limited to documentation and small verification cases. It adds
no production dependency, common scheduler or calibration table.

**G0 — verify that the checks distinguish a wrong answer from a balanced one.**
Before adding tests, use the reach example above and a manufactured reservoir.
Start with 100 m³ draining into a second, empty reservoir with τ = 1 Myr.
Over 1 Myr the transfer must be `100 × (1 − exp(−1))` m³. Compare 1 × 1 Myr,
2 × 0.5 Myr, 100 × 10 kyr and 0.1 + 0.4 + 0.5 Myr. As a deliberately wrong
control, reuse the full-step fraction on every call. In space compare the
prescribed per-node and distance cases on 1, 2, 4 and 8 segments, plus a
25/75 split. Keep total distance fixed. These are deterministic calculations,
so no world seed or fitted parameter is needed.

**G1 — make the checks useful to a future change.** After G0, use the existing
router to test the distance example with a tagged subset of 40 m³ out of
100 m³ and unequal receiving areas. Supply the fractions to the router in
the fixture. Use the G0 partitions and alternating areas of 1 and 2 km². Check actual destinations and reconstruct the volume from
thickness and area. Include zero input, zero retention and full capture.
Keep the time derivation in the guide. Link the existing plume checks and the controlled
landslide regression from #1471 when available. Avoid asserting that today's per-node error must persist.

**Fallback ladder.** Use the tagged, unequal-area case first. If downstream
column updates obscure a discrepancy, isolate the two routing calls before
converting to thickness. If the route itself cannot separate destinations,
keep the analytic example in the guide and record the failed isolation. Stop before claiming a production check. If a domain already has
a stronger regression, link it and skip the duplicate. These fallbacks do not
waive any domain gate.

Each gate has a budget of three iterations, one change followed by one
evaluation per iteration. Stop on unexplained failure or exhaustion and seek
owner review before changing criteria. Report the control, candidate, difference,
noise, target and status in the [replay scorecard](../.agents/skills/replay-ab/SKILL.md#scorecard-table).
Use seconds and peak memory beside model results. For spatial changes also
inspect matched maps of the affected region.

**Refinement targets.** Ocean convergence, valley-floor relief, empirical
corrections and any new physical parameter belong in separate follow-ups once
their diagnostics justify them. Use development worlds or `eval20` to choose
a law and test sensitivity, then freeze the range, thresholds and cost.
Score `heldout` once for acceptance. Never tune on it. Existing domain gates
and seed assignments take precedence. Phase 1 has no fitted knobs and requires
no held-out worlds.

## Detailed design (provisional touchpoints)

| Work | Location and scope |
|---|---|
| After acceptance | Combine time and space under principle 3 in [the guide](../docs/design-principles.md). Include the split question in “Issue and change descriptions”. Cross-link the worked examples from [interfaces](../docs/simulation-model/interfaces.md). |
| Spatial check | New small case in [test_hydrology_routing.py](../backend/unit_tests/test_hydrology_routing.py) exercising `route_downstream` and `route_downstream_rs` through the existing wrapper. The fixture supplies segment lengths. No new production helper. |
| Existing issue work | [test_erosion.py](../backend/unit_tests/test_erosion.py) for `apply_erosion`, [test_rift_damage.py](../backend/unit_tests/test_rift_damage.py) for damage and [test_rift_lines.py](../backend/unit_tests/test_rift_lines.py) for propagation. Changes stay on their own branches. |
| Possible diagnostics | Extend [ocean_spinup_length.py](../bin/debug/ocean_spinup_length.py) and [ocean_full_solve_length.py](../bin/debug/ocean_full_solve_length.py) for the ocean comparison. Use [test_ocean_reuse.py](../backend/unit_tests/test_ocean_reuse.py) for refresh cases. A valley fixture would be new. |

Phase 1 adds zero work per world step, zero pickled fields and zero bytes per
save. Old worlds use the same loader. The routing fixture takes linear work
and memory in the number of segments, at most eight plus the outlet. Any later
solver change must budget its own time per step, time per simulated Myr,
peak memory, save growth and load behavior before approval.

## Assumptions and uncertainty

- The exact formulas assume constant coefficients and prescribed forcing.
  A threshold crossed midway through a long step invalidates that assumption.
  Test thresholds just before, on and just after the boundary, including
  events shorter than the shortest step.
- Regridding can open a strait or move a drainage divide. Compare fixed
  geometry first, then report changed connectivity explicitly. A smaller
  cell is useful evidence only when the comparison preserves the question.
- The reservoir lifetime, tagged share, valley dimensions and numerical
  tolerances are fixture design choices. None is an Earth calibration.
  A steady ocean and a uniformly visited floodplain are hypotheses to test.
- A physical time constant can be unknown even when the discrete update is
  exact. Use independent observations to validate the rate and the spatial
  distribution before extending the measured range.

## G0 results

Both checks passed at `28cc5178`. The fixed fractions conserve volume but
transfer too much when applied repeatedly. Recomputing the fractions for
each interval or segment preserves the intended transfer.

| Metric (m³) | Control (fixed fraction @ 28cc5178) | Experiment (scaled fraction @ 28cc5178) | Δ | Variability / Noise | Gate / Target | Status |
|---|---:|---:|---:|---|---|---|
| Transferred in two half steps | 86.46647168 | 63.21205588 | −23.25441579 | Deterministic | Control error > 1, scaled error ≤ 10⁻¹⁰ | PASS |
| Export from four segments | 52.200625 | 85 | +32.799375 | Deterministic | Control drops > 30 from one segment, scaled error ≤ 10⁻¹⁰ | PASS |
| Largest absolute routing residual | 0 | 1.42 × 10⁻¹⁴ | +1.42 × 10⁻¹⁴ | Roundoff | ≤ 10⁻¹⁰ | PASS |

For each G0 schedule, start with 100 m³ and sum the transfers from the remaining
volume using `-expm1(-Δt/τ)` for each step. All four totals differed from the
analytic transfer by less than 10⁻¹⁴ m³. The [routing calculation](#a-reproducible-spatial-example)
above gave 85 m³ within 2 × 10⁻¹⁴ m³ for all five distance partitions.
These checks prescribe the forcing and destinations. G1 still needs to verify
tagged material and unequal receiving areas.

G0 passed on iteration 1 of 3.

## Acceptance criteria

- [x] **G0, time.** All four schedules transfer 63.21205588 m³ to the precision
      shown and agree with the unrounded analytic value to 10⁻¹⁰ m³. The repeated
      full-step control misses by more than 1 m³ on two half steps.
- [x] **G0, space.** At fixed fraction the 1-to-4 segment export gap exceeds
      30 m³. With distance weighting every partition exports 85 m³ within
      10⁻¹⁰ m³. Both cases close within 10⁻¹⁰ m³. This is a manufactured
      comparison, independent of a world timestep.
- [ ] **G1.** The router check runs in under one second excluding interpreter
      startup. Ordinary runs export 34 of the 40 tagged m³. Gross and tagged
      volumes close separately to 10⁻¹⁰ m³. No negative deposit, tagged amount
      above its parent or double-counted terminal volume. Limiting cases pass.
- [x] The guide contains the principle, the split question, both examples and
      the distinction between controlled and coupled comparisons. Production
      paths, defaults and save schema are unchanged. No new runtime or load
      path needs a replay in this phase.
- [ ] Existing issue thresholds remain intact. Record independent follow-ups
      with their owning RFC or issue after acceptance. No physics change is
      implied by passing G0 and G1.

## Falsification criteria

- If the current routing path already preserves fixed-length transmission
  as the segment count changes under the same prescribed mask, retire this
  example as a current defect. Check whether the caller now supplies a
  length-aware fraction or a different process replaced it.
- If controlled local updates agree but differences appear only when two
  components exchange fields, reject local parameter scaling for that case.
  Vary the exchange schedule before touching a rate.
- If a correction helps only at the fitted step or density, worsens mixed
  schedules or sends material to the wrong places, reject it even if the
  global total improves. Restrict the supported range or resolve the missing
  event or geometry.
- If a valley with explicit migration and its stationary control produce the
  same relief, storage and downstream response at the intended resolution
  within reference uncertainty, drop the extra valley state.

## Revision note

**2027-01-01 · Moved-in investigations ([#682](https://github.com/adubey/mantle-bloom/issues/682) and [#969](https://github.com/adubey/mantle-bloom/issues/969)).**
At the owner's request, individual issues #682 (adaptive timesteps around
predicted collisions, follow-up from RFC 0012) and #969 (rift-line split rate
step dependence, informing RFC 0018 D1 and D3) were closed as `not planned`
and moved into tracking issue [#1480](https://github.com/adubey/mantle-bloom/issues/1480)
and the **Independent applications** list above. Existing thresholds,
acceptance criteria and model-change ownership remain unchanged; no gate or
acceptance criterion of RFC 0028 was modified.

**2026-12-30 · [PR #1482](https://github.com/adubey/mantle-bloom/pull/1482).**
The proposal introduced a separate principle for unresolved processes. At the
owner's request, the guide folds it into principle 3. The [two worked checks](#g0-results)
illustrate the same problem in time and space. The ten principles keep their
numbering, and the gates and acceptance criteria are unchanged.

## References

- <a id="ref-lauer2008"></a> Lauer, J. W. & Parker, G. (2008).
  Net local removal of floodplain sediment by river meander migration.
  *Geomorphology*, 96, 123–149. [DOI](https://doi.org/10.1016/j.geomorph.2007.08.003)
- <a id="ref-shobe2017"></a> Shobe, C. M., Tucker, G. E. & Barnhart, K. R. (2017).
  The SPACE 1.0 model: a Landlab component for 2-D calculation of sediment transport,
  bedrock erosion, and landscape evolution. *Geoscientific Model Development*, 10,
  4577–4604. [DOI](https://doi.org/10.5194/gmd-10-4577-2017)
- <a id="ref-jansen2018"></a> Jansen, M. F., Nadeau, L.-P. & Merlis, T. M. (2018).
  Transient versus equilibrium response of the ocean’s overturning circulation
  to warming. *Journal of Climate*, 31. [DOI](https://doi.org/10.1175/JCLI-D-17-0797.1)
- <a id="ref-wan2021"></a> Wan, H., Zhang, S., Rasch, P. J., Larson, V. E.,
  Zeng, X. & Yan, H. (2021). Quantifying and attributing time step sensitivities
  in present-day climate simulations conducted with EAMv1. *Geoscientific Model
  Development*, 14, 1921–1948. [DOI](https://doi.org/10.5194/gmd-14-1921-2021)
