# RFC 0010 (withdrawn): Rifts follow weak lithosphere

- **Status:** Withdrawn (2026-12-04); superseded by [RFC 0018](0018-plates-split-along-weak-open-paths.md)
- **Date:** 2026-10-15 (withdrawn 2026-12-04)
- **Last revised:** 2026-10-31; production rifts are detected from four tectonic settings and routed around cratons, replacing the Gate 3b requirement that rifting emerge from force and damage mechanics
- **Revisions:** dated entries, newest first, are in the [Revision note](#revision-note) near the end.
- **Related:** #737 (Gates D1–D3), #730 (detected-rift revision), #699 (Gate 3b tracking), #487 (closed Gate 3a evidence), #481 (superseded tracker), #480 (min-cut diagnostic), #472 / PR #479 (RFC 0009 G3), #389 (RFC 0003 tracking), #378, #385, #388 (RFC 0003 gates), PR #418 (RFC
  0003 solution 1); RFCs [0003](abandoned/0003-rifting-around-cratons.md) (superseded by RFC 0010),
  [0009](0009-craton-mosaic.md) (cratons-first layout; G3 initially selected the min-cut),
  [0007](0007-mantle-plumes-and-plateaus.md) (plume weakening),
  [0012](0012-physics-first-simulation.md) (force-response interfaces)

## Outcome

Withdrawn on the project owner's decision (2026-12-04), before its revised
detected-rift design was implemented. Each of this RFC's three directions was
tried and failed its own gate: the minimum-cost cut did not reach its per-seed
craton-avoidance target (`analysis/issue480/`), the Gate 3b damage mechanics
fragmented plates instead of forming two daughters ([#699](https://github.com/adubey/mantle-bloom/issues/699)), and the detected-rift
revision's routing premise failed its acceptance on the pseudo-suture test:
lowering route cost on inherited belts did not reduce tiny breakups at
resistance 0.2 or 0.4, and no seed improved ([#770](https://github.com/adubey/mantle-bloom/issues/770)).
A later matched check under RFC 0018's rift-line method (synthetic relief on
versus off on #770's three seeds) found no tiny daughters in either arm and no
measurable line following, on an effective sample of two splitting seeds; it
is recorded on #770 as inconclusive rather than as falsification, and the
owner chose to stop here and fix the inherited-weakness question later rather
than keep this RFC open for it.

What stays: the belt marking itself (RFC 0009's `belt_formed_years`, marked
by collisions and failed rifts and read through `cratons.belt_mask`), the
Gate 2 capacity envelope now owned by RFC 0018's strength table, and all
gate diagnostics and `analysis/` records. No production code is removed; the
detected-rift production design was never landed. RFC 0018 carries over the
capacity envelope, the inherited-weakness multiplier on marked belts, and
#770's finding that route cost on weak rock alone is not enough; its own
gates D1–D3 remain open under [#797](https://github.com/adubey/mantle-bloom/issues/797), and its dated
cross-RFC tables retain their historical wording. Pseudo-suture generation
is deferred with #770, closed as not planned; the issue record is the place
to reopen it from.

## Problem

**Current statement (2026-10-31).** Rifts have one trigger, mantle-flow disagreement, and one
outcome rule, a coin flip. Plumes, slab rollback and transtension cannot start a rift, and a rift
that succeeds runs on a great circle regardless of what lies under it. A rift's cut also matters
less than what follows it: most rifting craton loss comes from stretch donation and divergent
thinning along the new boundaries, not from the cut. The text below is the background that led
here. Its statements about local damage and loading describe the design this revision replaced.

A splitting plate breaks along a line the mantle flow alone decides, so continents break
wherever the flow puts that line, through cratons and strong lithosphere as readily as
through weak belts.

**How a plate splits today** (`merge_split.maybe_split_plate`, origin/main `1227c36`):
1. A plate at least 2 Myr old (`SPLIT_MIN_AGE_YEARS`) whose flow one rigid rotation fits
   poorly has its node velocities clustered into two regimes (`kmeans2`).
2. `_refine_split_cut` places a great circle midway between the two clusters' centroids
   and iterates until the halves stop changing. The great circle is there for a
   computational reason: the raw cluster labels aren't spatially contiguous, and a plane
   through the centre always gives two clean halves.
3. If the halves' poles are far enough apart, the plate either splits along that circle
   (`RIFT_SUCCESS_PROBABILITY` = 0.55) or fails to rift, and `apply_failed_rift` thins a
   band `FAILED_RIFT_BAND_MULT` = 2.5 spacings either side of it.

The cut never looks at the lithosphere. On origin/main `02d35b9`, 25–36% of successful
splits cross craton on seeds 7, 11 and 2024 (PR #418); rifting takes 8.0–9.6% of the
starting craton per Gyr, and stretch donation and divergent thinning along the new
boundaries are most of that loss (#378, #388).

The current split path also has `Plate.internal_stress`, a single dimensionless, per-plate
accumulator based on plate radius and overlap. It relaxes the flow-fit and pole-separation
gates; it is not a local stress field in Pa and does not locate or grow a rift. Likewise,
`torque.BoundaryForceInputs` contains node-wise geometry and material values, but
`torque.predict_plate_motion` integrates their force contributions into a whole-plate torque
and one angular acceleration. Neither is, by itself, a local extensional load suitable for
damage accumulation. The revised design must build or explicitly reject a defensible local
loading field before choosing a constitutive law; it must not relabel either existing signal
as local stress.

**RFC 0003 tried to steer the cut and failed.**
- **Tilting the great circle** (PR #418): of 158 flow cuts that crossed craton, a
  craton-free candidate passing the admissibility gates existed for 19 (12%) within 20°,
  and at most 30 (19%) anywhere in the sweep ranges. A great circle can only move as a
  whole, so missing a craton sweeps a large strip of plate to the other side.
- **Letting the cut bend** (the RFC 0010 strength-graph probe): a minimum cut through a strength
  graph follows the flow as well as the great circle does, but still crosses craton in
  most cases. Of 135 craton-crossing cuts on the same seeds, 13 (10%) get a craton-free
  admissible minimum cut within a 1,000 km corridor, and at most 16 (12%) at any corridor
  up to 2,500 km. Wider corridors find craton-free routes only by slicing a coastal sliver
  off the plate, which the size gate rejects ([analysis/rfc0010](../analysis/rfc0010/README.md)).

The bent cut initially failed for a different reason than the tilted one: craton fills each
continent's interior, leaving no seam to follow. RFC 0009 addressed that layout problem by
placing weak belts around cratonic cores. #480 then tested the strength-graph cut on the new
layout; the static separator still missed its routing target. The remaining design question is
how local damage accumulates and propagates, not how to find a cheaper whole-plate line.

RFC 0009's G3 initially selected a min-cut prototype on pooled L/B thresholds, but this was a
branch-selection gate, not proof that it met the per-seed acceptance target. In #480's 1 Gyr
same-state diagnostic, cut-link crossings fell by only 11.8%, 20.0% and 28.6% for seeds 7, 11
and 2024. The detailed admitted-only diagnostic gave B = 0.690, 0.747 and 0.643 (pooled 0.703),
with 30 of 78 admitted routes line-clear but only 3 with no craton in the wider band. The margin
instrumentation rerun has different event totals from the earlier production-probe aggregate;
those denominators are not combined ([analysis/issue480](../analysis/issue480/README.md)). These
same-state diagnostics do not test every possible edge cost or replace a full matched flow-only
replay. They do show that the current static-cut strategy misses its line-routing target and does
not represent local damage accumulation.

## Proposed solutions

**What happens in nature.** Continental rifts exploit inherited weaknesses, including ancient
orogenic belts and lithospheric fabrics, though the structures that reactivate depend on their
orientation and strength [[Wilson, 1966]](#ref-wilson1966)
[[Vauchez et al., 1997]](#ref-vauchez1997) [[Tommasi & Vauchez, 2001]](#ref-tommasi2001)
[[Audet & Bürgmann, 2011]](#ref-audet2011) [[Heron et al., 2016]](#ref-heron2016). Models
of the East African Rift show how plume–lithosphere interaction can branch rifts around a cratonic
keel [[Koptev et al., 2015]](#ref-koptev2015); cratonic survival and rejuvenation depend on
coupled mantle/lithosphere behavior and heating or metasomatism
[[Lenardic et al., 2003]](#ref-lenardic2003) [[Foley, 2008]](#ref-foley2008). Continental rifts also
depend on interacting forces and evolving lithospheric strength. Rift systems commonly begin
as separate fault segments that propagate, interact and link; progressive thinning changes the
force balance, and some rifts arrest before breakup [[Brune et al., 2023]](#ref-brune2023)
[[Kolawole & Ajala, 2024]](#ref-kolawole2024). The Afar linkage observations show that transfer
between rift tips can involve distributed extension and rift-perpendicular shear; a transform-like
link is not necessarily a single strike-slip fault that slices a plate [[Pagli et al., 2019]](#ref-pagli2019).
Plate motion and rifting are affected by slab, ridge, mantle and gravitational-potential-energy
loads, whose relative importance varies by setting [[Forsyth & Uyeda, 1975]](#ref-forsyth1975)
[[Brune et al., 2023]](#ref-brune2023).

1. **Minimum cut through a strength graph (rejected after #480).** It bends a whole-plate
   separator toward weak links, but minimizes a static path cost; it does not accumulate strain,
   model local failure or propagate rift tips. The 1 Gyr same-state diagnostics reduced cut-link
   craton crossings by only 11.8%, 20.0% and 28.6% for seeds 7, 11 and 2024. In the detailed
   admitted-only diagnostic, B was 0.690, 0.747 and 0.643 (pooled 0.703): a 29.7% reduction in
   craton area in the measured band, not 50%. Only 30 of 78 admitted routes were line-clear and
   only 3 had a craton-free band. These results reject min-cut as the model strategy for #480;
   changing its edge weights would continue to tune a geometric proxy rather than the failure
   process ([analysis/issue480](../analysis/issue480/README.md) and
   [gate-margin summary](../analysis/issue480/mincut-gate-margins-1gyr.json)). The detailed
   margin replay's event totals differ from the earlier production-probe table, so its counts are
   kept as a separate diagnostic and must not be pooled with that table.
2. **Nucleate and propagate (an incomplete local-growth proposal).** A rift begins where extension
   overcomes local strength and advances through neighboring lithosphere; it can stall rather than
   invoke a success coin flip. This proposal does not define persistent damage, a segment-linkage
   rule or the local loading field, so it is not yet an implementable model.
3. **Stress-field trigger (incomplete on its own).** Derive intraplate loading from the plate
   force balance and compare tensile force with lithospheric strength. This supplies a physical
   driver, but an instantaneous threshold still cannot represent accumulated damage, intermittent
   activity or arrested segments.
4. **Raise craton resistance (RFC 0003 solution 3).** This can reduce craton loss, but cannot
   choose a geologically plausible rift path or express segment growth. Keep it as a separate
   material-retention control, not as a substitute for a rift model.
5. **Plume weakening (RFC 0007).** Heating and melt can weaken lithosphere and may influence
   initiation or propagation. Keep it coupled through RFC 0007; a plume is not required for every
   rift.
6. **Local cuts that may link into a rift (new; recommended).** Evaluate short cuts between
   adjacent surface cells under local extensional loading. Repeated loading can damage and
   weaken one segment, advance its tips into neighboring links, or let it arrest. Multiple
   separated cuts can link through distributed extension and transfer/shear deformation. No
   step searches for or applies a complete plate-wide separator. The plate splits only after
   the accumulated local cuts form a connected, viable boundary with two material-retaining
   sides and compatible divergence; until then the plate continues evolving as one plate.
   Transform motion transfers displacement between offset segments; it is not an independent
   whole-plate cut.

**Recommendation (revised after #480 evidence, 2026-10-18).** Treat solution 1 as failed for this
problem. Replace it with solution 6. RFC 0012 supplies a plate-scale torque model. A new
per-node source-force interface and reduced thin-shell diagnostic now transfer those loads into
local membrane stress resultants, following the broad thin-shell precedent in Kong & Bird (1995).
The diagnostic now compares the largest positive principal *increment* of its in-plane membrane
resultant with the column's integrated additional extensional strength from an assumed `K0`
background. The pairing is a normal-faulting criterion only while vertical compression remains
the major principal stress; it does not represent intact-rock tensile rupture or a prestressed,
yielding shell. Extensional lithosphere commonly fails by normal-fault frictional sliding at
shallow depth and ductile creep at depth
[[Brace & Kohlstedt, 1980]](#ref-brace1980) [[Kohlstedt et al., 1995]](#ref-kohlstedt1995).
The standalone column-envelope diagnostic uses published wet-quartzite, plagioclase,
mafic-granulite and wet/dry olivine flow-law parameterizations, with an explicit frictional
branch [[Byerlee, 1978]](#ref-byerlee1978) [[Chen & Gerya, 2016]](#ref-chen2016)
[[Wang et al., 2012]](#ref-wang2012)
[[Hirth & Kohlstedt, 2003]](#ref-hirth2003). Its scenario ranges are hypotheses to test, not a spatially
calibrated Earth strength field; the model lacks the local temperature, composition, fluid and
stress state needed to choose among them.
An independent curved-sphere manufactured solution now validates that stress invariant with
decreasing error through 17 × 33 nodes. Free in-plane displacement is selected as the boundary
condition for the isolated single-plate diagnostic because its inputs provide no displacement
anchor; clamps are sensitivity probes. A shared-node two-plate manufactured benchmark now checks
numerical interface transfer for uniform isotropic tension, but it does not define a geologic
contact law. The matched diagnostic replay validates equilibrium eligibility and compares physical and explicitly
phenomenological capacities on Gate 1 candidates whose source cells form one exact edge-connected
component. Gate 2 is explicitly scoped to this connected-source population: the 56 genuinely
disconnected-source events are counted and reported separately, but excluded from the Gate 2 coverage
denominator because this isolated shell solve cannot represent their disconnected material domains.
This scope does not imply that connected events represent all events, and their capacity scores must
not be generalized to disconnected-source events. A conditional scale audit now brackets a
100 km mobile/rift-like column at 6.28 TN/m and a 150 km thick-craton scenario at 20.86 TN/m,
with wide constitutive sensitivity ranges; only the 100 km value has a regional strength-scale
comparison. These are reference columns used to set scale, not a selected or calibrated spatial
field. Gate 2 is closed as a validation diagnostic, not a production rupture-threshold decision:
the connected-source shell solve meets the stated coverage, equilibrium and boundary-condition checks,
and the capacity alternatives are reported with their assumptions and sensitivity. The replay
has no independent rupture labels and the local material state remains unresolved, so its capacity
scores are conditional scenarios; they cannot calibrate a production damage threshold. Physical
capacity selection and coupled neighbor/interface mechanics remain outside Gate 2 and require separate
evidence before any production damage law uses those quantities.
The existing flow fit and plate-level `internal_stress` may remain candidate-event or
background-eligibility signals, but they do not choose a complete cut or stand in for local loading. Keep solution 4 separately sized against the
craton-loss gate, and take plume weakening through RFC 0007. The connected-boundary rule and
diagnosis gates are proposed here; constitutive values remain unsettled, so no implementation issue
should start until those gates are resolved and the revised design is accepted.

## Recommendation (revised 2026-10-31): detected, routed rifts

This section and the next supersede the recommendation above and the provisional mechanics for
production. Earlier text stays as the record of why.

**What happens in nature.** The active/passive split separates rifts that follow mantle upwelling
and doming from rifts driven by far-field plate motion [[Şengör & Burke, 1978]](#ref-sengor1978),
though these are end members and a richer classification ties rifts to the plate structures that
start them [[Merle, 2011]](#ref-merle2011). Back-arc extension is linked globally to upper-plate
motion relative to the slab [[Heuret & Lallemand, 2005]](#ref-heuret2005), although upper-plate
motion alone does not explain every subduction zone, so the detector below is a proxy. Most rift
segments are oblique, with more than about 70% exceeding 20°
[[Brune et al., 2018]](#ref-brune2018), and oblique extension can ease break-up
[[Brune et al., 2012]](#ref-brune2012). Conjugate margins mostly opened along former sutures
[[Buiter & Torsvik, 2014]](#ref-buiter2014), and the East African Rift branches around the Tanzania
craton [[Koptev et al., 2015]](#ref-koptev2015).

**Alternatives.**

1. **Rely on the mechanics route (not selected for production).** It continues in parallel as
   offline evidence on #699, and its best case now shows a candidate separation. But that case needs
   the zero-drag upper bound and 80 Myr, leaves hundreds of fragments, and has not met a craton.
   Every candidate still depends on loads and damage the model cannot constrain, and its shell
   solves are not a per-step production cost.
2. **Min-cut near the flow line (already rejected, #480).** Its failure came from the anchor: a
   1,000 km corridor around the flow's great circle, plus that cut's pole and residual gates. Only
   30 of 78 admitted routes were line-clear.
3. **Detect the setting, then route from it (recommended).** Each setting supplies a site and an
   extension direction, which removes the great circle. Intact craton interiors block the route,
   while edges and weak cratons are costly but open. The rift itself is phenomenological, and is
   labeled so under [design principles](../docs/design-principles.md) 1 and 8. Principle 7 stays
   central: craton loss from routes is explicit and booked, and it remains the main risk.

**Exploration result.** On five saved worlds of 86–244 Myr (no matched replay, not yet gate
evidence), 16 of 16 passive sites and 80 of 117 transtension sites gave a two-daughter route, and no
route entered a blocked cell. Of those 96 routes, 28 touch craton, and 17 leave some craton on both
sides: the median detaches 9% of that craton, and 2 routes detach more than 25%, with a maximum of
25.4%. Rollback found no sites, and active could not be tested because none of the 16 local saves
has plumes. See [the analysis](../analysis/rfc0010/README.md#rift-settings-and-routes-2026-10-31).

This is not a like-for-like win over the earlier min-cut probe, which found a craton-free admissible
cut for about 10% of cuts. That probe required pole-separation and fit gates, and this census only
requires that the plate separates with daughters of at least 5%, so part of the better result comes
from an easier test. The earlier probe also warned that wide corridors succeed by slicing coastal
slivers, which is the hook defect Gate D2 now checks.

## Design

### Detected rifts (2026-10-31)

**Lifecycle.** A rift is a persistent event on `World`, in five stages.

1. **Detect.** Each step, each plate's detectors report candidate sites: a setting, an extension
   direction and a site cell. The onset clock runs per plate and setting for `RIFT_ONSET_MYR`, so
   its start does not depend on step length. A site alone can't be tracked: passive sites move
   between steps because the flow clustering is recomputed. Passive also needs a persistence test
   of its own, because `maybe_split_plate` relaxes its gates to zero on very large plates, which
   would keep them permanently detected.
2. **Route.** At onset, plan two arms from the site. There is no random success draw: conditions
   met means a rift starts, and the minimum outcome below always applies. Only reached cells are
   stored, in a surface field the mesh remaps, because cell keys change when the adaptive mesh
   refines or coarsens and boundaries move while a rift grows. The remaining route is re-planned
   from the tips when plate topology changes.
3. **Propagate.** Arms advance from the site at `RIFT_PROPAGATION_KM_PER_MYR`, as a continuous
   length converted to reached cells. A reached cell takes the existing one-time
   `FAILED_RIFT_THINNING_FRACTION` thinning once per event, tapered across `FAILED_RIFT_BAND_MULT`
   spacings of the route, with the existing craton resistance, belt marking and tracer handling.
4. **Break up.** When both arms reach the plate boundary with the driver still present, the plate
   splits along the route using the existing `_plates_from_node_masks`. Daughter size is judged by
   `RIFT_MIN_DAUGHTER_SHARE`, replacing `SPLIT_MIN_NODES` for rifts, which refused even a 49/51
   split in the census. Each daughter's pole is fitted from the mantle flow, as production does now,
   and the world then runs its normal force model. Daughters are not given a prescribed motion.
5. **Fail.** If the driver lapses for `RIFT_LAPSE_MYR` before breakup, the rift stops, and what
   thinned stays as an aulacogen. This replaces `RIFT_SUCCESS_PROBABILITY`: the outcome follows
   from whether the setting lasts, not from a coin. A rift also ends as failed if its parent plate
   merges or splits another way mid-rift. Its weakened rock stays either way.

The lifecycle replaces the `maybe_split_plate` call in the step, in the same place.

**The minimum outcome.** A detected setting does not always make a rift, but it always leaves
weakened rock. Every site thins and marks at least the cells within `RIFT_MIN_WEAK_KM` of it, even
with no route, along with every cell an arm reached. Non-craton cells become belts through
`cratons.mark_belt`, which never heal and which later routes prefer. Craton cells can't be belts,
so they take the existing resisted thinning, which lowers `craton_crust_m` and so their strength.
The weakening accumulates: a plate stressed repeatedly in one place gets easier to break there, and
repeated thinning can bring a craton's edge below the block.

**Oceanic tears.** `mark_belt` is continental only, and `clear_oceanic_belts` deliberately keeps it
so, because craton formation relies on that. So the surface field holding reached cells also records
when a tear formed, and later routes treat a tear like a belt.

| Where | What happens |
|---|---|
| Near a subduction front or volcano | Stays weak until consumed. If arc growth turns the rock continental, it becomes a true belt |
| Elsewhere in ocean | Heals after `RIFT_TEAR_HEAL_MYR` |

Near subduction, the rock will either disappear or become continental, so its mark needs no timer.
Elsewhere, a tear is a lubricated fault that eventually seals.

**Repeat limit.** Without one, a setting with no route would fire again after the 2 Myr cooldown,
and each firing would thin the same rock by another 10%, a direct threat to the craton-loss target.
So a plate and setting can't start a new event near an old site for `RIFT_RETRY_MYR`. This is a
tunable value, set against the craton-loss budget and how readily old rifts reactivate.

**What separates daughters.** A rift does not set plate motion. Each setting opens through what
already drives it:

| Setting | What opens the rift |
|---|---|
| Active | The plume head pushes plates apart, below |
| Passive | The mantle-flow regimes that triggered it |
| Transtension | The neighbor's relative motion |
| Rollback | The upper plate's motion away from the trench |

A plume pushes through existing physics. For `PLUME_HEAT_MYR` after a head arrives, not just its
3 Myr head stage, since a rift takes about 15 Myr to grow, it acts as a temporary upwelling
`mantle.ConvectionCenter`, whose positive strength already means "pushes away", at the plume's
position with strength `PLUME_PUSH_RATE` and a falloff from `PLUME_HEAD_RADIUS_KM`. Because
`mantle.flow_at` sums centers, the push reaches plates through existing basal drag and torque, and
feeds the same flow fit that gives daughters their poles. The center is derived from
`World.mantle_plumes` when needed and is not stored in `mantle_centers`, so it needs no new save
state and ends with the plume. Non-plume rifts that fail to open stay unforced: D3 reports how long
daughters diverge, and a closed rift is a finding.

**Detectors.** Rates are in cm/yr and thresholds are design choices.

| Setting | Signal | Site and direction | State today |
|---|---|---|---|
| Active | Continental cells with `plume_heat_myr > 0`, area at least `RIFT_HEAD_AREA_KM2` | Heated area's center; along the plate's long axis, since a head has no preferred direction | Signal exists; no save tests it (Gate D1) |
| Passive | The production flow-fit and pole gates from `maybe_split_plate` | Point on the flow's great circle nearest the plate center; the circle's normal | Works; fired at 16 sites |
| Rollback | Upper plate moves away from a convergent oceanic front faster than `RIFT_MIN_RATE`, over at least `RIFT_MIN_FRONT_KM` | `RIFT_BACK_ARC_KM` behind the front; trench normal | **Needs new work:** see below |
| Transtension | Opening, continental boundary with obliquity 20–70° over at least `RIFT_MIN_FRONT_KM` | `RIFT_INBOARD_KM` behind the front; relative velocity | Works, but over-counts: 70 sites on one world |

**Making rollback possible.** Every oceanic node is down-going today, so an ocean-ocean front has
no upper plate: only 134–184 of 1,922–9,445 ocean-facing convergent nodes qualify. The detector
needs a per-front upper and lower plate. The existing `collision_polarity` consumption evidence
records which plate lost cells at a front, and may decide this without a seafloor age field;
Gate D1 checks that on ocean-ocean fronts.

**Plumes and passive rifting.** `plumes._credit_head_stress` adds stress to a continental head's
host, which relaxes the passive gate. That stays, as RFC 0007 intended: a head can help a plate
break under passive conditions as well as start an active rift. Because a plate runs at most one
rift, one head can't start two. Gate D1 reports how many passive events follow a head.

**Detector cost.** Detectors run every step, so they reuse the boundary inputs and classification
the step already computes. Their cost is measured against item 10's 2% budget at Gate D3.

**Fronts.** Transtension and rollback must merge a plate's boundary fragments into fronts, with
at most one active rift per plate and the existing per-plate cooldown retained. Gate D1 measures
whether that keeps the plate-count target in reach.

**Route.** Dijkstra on `plate.adjacency()`, the exact production cell graph, run twice from the
site: one arm each side of the rift's strike, the second excluding the first arm's cells. It costs
O((N + E) log N) per onset, not per step; the five-world census took 6.7 s including loading.

- **Edge cost:** `length × mean resistance × (1 + RIFT_ALIGN_PENALTY × opening)`, where `opening`
  is the edge's alignment with the extension direction, so a route prefers to run across the
  extension.
- **Cell resistance:** craton strength is the existing `cratons.strength`, linear in cratonic crust.

  | Cell | Route |
  |---|---|
  | Ordinary rock | Open: 1.0, or 0.6 on a belt or plume-heated cell |
  | Non-craton rock within `RIFT_CRATON_MARGIN_KM` of a craton | Open: the above × `RIFT_CRATON_MARGIN_COST` |
  | Craton within `RIFT_CRATON_EDGE_KM` of its edge, or strength below `RIFT_CRATON_BLOCK_STRENGTH` | Open: `1 + RIFT_CRATON_COST × strength`, at least the margin cost |
  | Intact craton interior | Blocked, **even when plume-heated** |
  | Plume-heated interior with `Hm` below `RIFT_KEEL_BREACH_M` | Open: `1 + RIFT_CRATON_COST × strength` |

  The margin cost is there because a new divergent boundary thins and stretches what it touches,
  so a route hugging a craton can avoid crossing it and still erode it. Routes stand off when there
  is room and can still reach an edge. In the census it cut route cells beside cratons from 690 to
  185 and left route cells inside cratons unchanged at 421, for 4 fewer routes. A weak craton must
  cost at least the margin, or routes step into it to avoid the margin; that happened in the first
  trial.

- **Targets:** boundary cells at least a reach from the site. Reach widens through a fixed list
  until each daughter holds at least `RIFT_MIN_DAUGHTER_SHARE` of the plate.
- **Sites near cratons:** a site on blocked cells moves to the nearest open cell. Where no route
  exists, the arms grow as far as they can, and the rift ends in the minimum outcome. It never
  enters a blocked cell.

**Keels and plumes.** Plume heat alone must not open a craton: `cratons.heated_strength` would drop
a full-strength craton to 0.25, opening every heated one. The block therefore tests the keel, held
as `Hm`. Cratons are understood to survive through deep keels until heating or metasomatism disturbs
them [[Foley, 2008]](#ref-foley2008) [[Lenardic et al., 2003]](#ref-lenardic2003), but the model
does not represent that yet. Ordinary continent starts at 100 km (`REFERENCE_HM_CONTINENTAL_M`),
and full-strength cratons measured a median of 100 km on one saved world, with only a minority near
240 km. Craton strength comes from crust alone, and nothing thins `Hm` under a plume. So this is a
required follow-up with two parts:

1. **Deeper keels:** cratons carry a keel deeper than ordinary continent.
2. **Keel erosion:** while `plume_heat_myr > 0`, a craton cell loses `Hm` at
   `PLUME_KEEL_EROSION_M_PER_MYR`, booked through `hm_ledger` under a new named sink.

`RIFT_KEEL_BREACH_M` and the erosion rate must be set together with the new keel depth, so that one
head rarely opens a craton and repeated heads can. Their values below are placeholders until then,
and neither is a measurement.

**Boundary appearance.** A route on cells has stair-steps. The split can follow them first, and
smoothing is a later visual step that does not change which cells a daughter owns.

**Conservation and saves.** Daughters come from the partition `split` already uses, so every field
and ledger stays with its cell. Thinning uses the existing column, craton, cover and continental
ledger calls. `World.active_rifts` (new) defaults to empty, so old saves load with no rifts running.

**Timestep.** Onset, propagation and lapse integrate continuous time. Propagation may cross several
cells in a step, and a step longer than a rift's life still delivers the same cells.

| Knob (new) | Start | Source | Tuning |
|---|---|---|---|
| `RIFT_TEAR_HEAL_MYR` | 50 | Design choice | Fixed until oceanic reactivation is reported |
| `RIFT_RETRY_MYR` | 50 | Design choice | Craton loss and reactivation, sensitivity 20–100 |
| `PLUME_PUSH_RATE` | 5 cm/yr | Design choice, below the native flow's 7.8 cm/yr p95 on one world | Daughter divergence after active rifts, sensitivity 2–10 |
| `RIFT_ONSET_MYR` | 2 | Design choice; matches `SPLIT_MIN_AGE_YEARS` | Plate count, sensitivity 1–5 |
| `RIFT_PROPAGATION_KM_PER_MYR` | 100 | Design choice: a 3,000 km route in 15 Myr each arm, inside the 10–30 Myr bracket | Rift duration, sensitivity 25–200 |
| `RIFT_LAPSE_MYR` | 5 | Design choice | Failed share of rifts |
| `RIFT_MIN_RATE` | 1 cm/yr | Matches `TRANSFORM_RATE_THRESHOLD` | Fixed |
| `RIFT_MIN_FRONT_KM` | 300 | Design choice | Census, sensitivity 200–500 |
| `RIFT_BACK_ARC_KM`, `RIFT_INBOARD_KM` | 300 | Design choice; order of arc-to-back-arc distance, unverified | Sensitivity 200–500 |
| `RIFT_HEAD_AREA_KM2` | 1e5 | `PLATEAU_AREA_MIN_KM2` | Fixed |
| Obliquity window | 20–70° | Lower bound from [[Brune et al., 2018]](#ref-brune2018); upper is a design choice | Fixed |
| Belt and plume resistance | 0.6 | Gate 3a scenario rank; uncalibrated | Belt share of routes |
| `RIFT_ALIGN_PENALTY` | 2 | Design choice | Tortuosity, sensitivity 0–4 |
| `RIFT_CRATON_EDGE_KM` | 200 | Design choice | Detached craton area, sensitivity 100–400 |
| `RIFT_CRATON_BLOCK_STRENGTH` | 0.5 | Design choice | Detached craton area, sensitivity 0.25–0.75 |
| `RIFT_CRATON_MARGIN_KM` | 150 | Design choice | Craton loss by path, sensitivity 100–300 |
| `RIFT_CRATON_MARGIN_COST` | 1.5 | Design choice; 1 turns it off | Craton loss by path, sensitivity 1–3 |
| `RIFT_CRATON_COST` | 4 | Design choice | Craton band exposure, sensitivity 2–8 |
| `RIFT_KEEL_BREACH_M` | 60 km | Placeholder, reset with the deeper-keel follow-up | Breached-craton rate, sensitivity 40–80 km |
| `PLUME_KEEL_EROSION_M_PER_MYR` | 2,000 | Placeholder, reset with the deeper-keel follow-up | Breached-craton rate, sensitivity 1,000–4,000 |
| `RIFT_MIN_WEAK_KM` | 150 | Design choice; about the failed-rift band half-width | Fixed |
| `RIFT_MIN_DAUGHTER_SHARE` | 5% | Design choice; owner preferred it to 2%, which reads as trimming a plate rather than rifting one | Fixed |

Tune on saved worlds and fresh tuning seeds, and keep seeds 7, 11, 2024 and 456862899 held out for
the acceptance criteria.

**Gates, in order.**

- **Gate D1, census.** A read-only probe, with no rift acting on the world, on three fresh tuning
  seeds named before the run, to 200 Myr. The five exploration seeds stay out. The rollback detector
  reads the per-front polarity read-only; if `collision_polarity` evidence cannot supply it on
  ocean-ocean fronts, that is the one model change this gate may need.
  - An event is a merged front that persists for `RIFT_ONSET_MYR`.
  - All four settings should produce events on at least two of three seeds, oceanic plates
    included, with rollback on oceanic and continental upper plates reported separately. A setting
    that misses is a finding to diagnose, not an automatic failure, since three seeds guarantee
    nothing.
  - Report events per 100 Myr by setting, whether the rate is compatible with fewer than 40 plates,
    and how long each event lasts against the time its route needs to grow.
- **Gate D2, routes.** On the same worlds, routing from each D1 event.
  - Sites are classified by cause. A true barrier, with no open path to the boundary on both sides
    of the site, is allowed at any rate: the rift stops and the rock weakens.
  - Of all other sites, at least 90% per setting must make a qualifying outcome: breakup, or a
    boundary jump once that follow-up exists. Until then, qualifying strips are counted as misses
    and reported separately. The exploration rate was 100% for passive and 68% for transtension,
    where all 37 failures had open rock on both sides, so the router must choose endpoints by
    daughter size rather than checking size afterward.
  - The share of each route along the plate margin is measured, and a limit frozen before the gate
    runs. The census shows at least one hook, which the separation test accepts.
  - Detached craton per rift stays under a limit set from the 2%/Gyr budget and D1's rift rate.
  - Zero blocked cells entered, as verification; this is true by construction.
  - A synthetic case shows heat alone stays blocked, and heat plus an eroded keel opens.
- **Gate D3, history.** With the lifecycle in the world step, on held-out seeds 7, 11, 2024 and
  456862899. Old-algorithm comparison no longer applies, because a new system decides where rifts
  occur, so worlds diverge after the first rift.
  - More than 10 and fewer than 40 plates at every output on every seed.
  - Item 9: rifting craton loss at most 2% of live craton per Gyr, reported by path using
    `rifted_divergent_m3`, `rifted_stretch_m3` and `rifted_failed_m3`, since routing alone may not
    reach it: today's rate is 8.0–9.6% per Gyr, mostly after the split.
  - Item 10: ledgers and saves, with the runtime budget against a fresh current-main run.
  - No instantaneous plate-wide split, and stable at a halved timestep and finer resolution.
  - Zero blocked cells entered, and detached craton per rift under D2's limit.
  - Reported, not pass or fail: a fresh current-main comparison, rifts by setting and outcome, and
    continental split systems per 200 Myr against the 6–8 context.
  - Compare repeat rifts on marked rock with first rifts, to show weakening accumulates, with
    oceanic tears reported separately.
  - Report how long daughters keep diverging after breakup, by setting.

**Outcomes by setting.** A **breakup** adds a plate, and needs each daughter at
`RIFT_MIN_DAUGHTER_SHARE` of the parent. Active, passive and rollback use breakup only; small
back-arc strips stay as weakened rock. Transtension may also make a **boundary jump**, as the
Gulf of California moved Baja onto the Pacific plate: a strip moves to the neighboring plate, and
plate count does not change. A jump has no size minimum, but both arms must end on the boundary
with one neighbor and the strip must run along it for at least `RIFT_MIN_FRONT_KM`. That rule
separates a strip from a corner cut, and has not yet been measured. Anything else stays as weakened
rock.

**Follow-ups,** after the core lifecycle. The first two are required before this RFC counts as
Implemented:

1. **Deeper keels and keel erosion,** as described above. The craton-breach path does not exist until
   this ships. Until then, cratons break only at edges and where weak.
2. **Boundary jump.** It needs moving cells between plates; the existing partition and merge code
   should support it, but this has not been traced.
3. **Oceanic microplates.** A tear beside a subduction front can make a small microplate that is
   later subducted. The 5% daughter minimum blocks these today. They would need their own smaller
   size rule, allowed only beside a subduction front, once the 40-plate ceiling has been measured.

**Slab prototype.** The evolving-slab code in PRs #726 and #727 is not used here and stays out of
production, kept as evidence on `claude/issue-699-evidence-corrected-slabs`. A later revision may
draw on it, for example to scale the passive signal by slab pull. The parallel force-and-damage
work on #699 stays offline evidence. If it validates a mechanism, that would be a new revision of
this design, not a blocker for it.

**The earlier design below** stays as the record of what was tried. It does not constrain
implementation.


### Diagnosis gates

1. **Reconcile the diagnostic event stream before calibrating — closed 2026-10-19 by retiring
   the archives from calibration.** Two provenance-recorded paired 1 Gyr runs on the same model
   sources and runtime reproduced every production cut row for seeds 7, 11 and 2024; tap totals
   matched the production ledger (144, 111 and 125). Use those paired runs as the repeatable
   baseline. The older production and margin archives have unrecoverable runtime/worktree
   provenance and diverge from that baseline within their first 3–6 events; explicitly exclude
   them from calibration and keep their denominators separate. The archived discrepancy is not
   explained or erased, but it no longer blocks use of the documented baseline. See
   [`analysis/issue487/README.md`](../analysis/issue487/README.md).
2. **Gate 2 — validate the conditional local-load/capacity diagnostic — closed 2026-10-22.
   Incremental extensional measure, column scenario diagnostic, curved-shell benchmark, curved-mesh
   checks and isolated-plate edge policy
   added; connected-source mesh repairs and a 2026-10-21 skip audit completed. Scope is craton-crossing
   candidates whose source cells form one exact edge-connected component. The 56 disconnected-source
   candidates are counted separately and excluded from the coverage denominator. The connected-source
   coverage requirement passes. Under the scope decision below, Gate 2 validates a conditional
   single-plate diagnostic; it does not select a production capacity field or validate coupled stress.
   A thickness-aware spatial capacity screen now uses per-node Hc/Hm,
   crust type, craton share, belt marker and a bracketed Moho-lag profile on the pinned Gate 1
   replay; the capacity field remains scenario-dependent and underidentified.**
   `torque.gather_per_node_force_field` preserves each force
   source as a per-node vector in N. `thin_shell.solve_force_field` projects the combined loads
   onto the shell tangent plane, removes the area-weighted rigid-rotation component handled by
   plate motion, and solves small-strain triangular membrane equilibrium. It returns local
   incremental depth-integrated stress resultants and compares their maximum positive principal
   increment with an explicit additional normal-fault capacity, all in N/m. This is a diagnostic
   normal-faulting measure: extension failure is usually governed by brittle
   frictional sliding at shallow depth and temperature/rate-dependent creep at depth. A candidate
   column diagnostic calculates effective lithostatic pressure, a Mohr-Coulomb normal-fault differential
   strength and a layer-specific ductile flow stress, then integrates the weaker branch through
   depth. The result is an extensional differential-strength resultant in N/m and is paired with the
   shell increment using an assumed background horizontal stress. The candidate must bracket pore pressure, geotherm,
   rock rheology, strain rate and background stress because the current state does not resolve them;
   details and caveats are recorded in
   [`analysis/issue487/gate2-load-diagnosis.md`](../analysis/issue487/gate2-load-diagnosis.md).
   A scale-calibration audit evaluates the full 1,728-case constitutive grid at 70, 90, 100, 135
   and 150 km total thickness, holding the existing 35 km continental crust fixed. The reference
   uses `K0=0.8`, freshwater hydrostatic pressure `P_f=rho_water*g*z`, friction coefficient
   `mu=0.6` (`phi=atan(mu)`), and the model's 1330 C base temperature. The 100 km column gives
   6.28 TN/m; the factorial median is 4.88 TN/m (p10-p90: 1.49-12.07). This falls within the
   3-8 TN/m integrated strength Stamps et al. report for a regional 100 km East African Rift
   lithosphere, but definitions and spatial averaging differ [[Stamps et al., 2014]](#ref-stamps2014).
   This is an order-of-magnitude check, not a fitted target. Hydrostatic pressure is computed from
   water density and depth; the former fixed ratio `P_f/P_lith=0.42` is now clearly treated as an
   overpressure comparison. Friction is bracketed by `mu=0.6-0.85`, based on Byerlee's rock-friction
   experiments [[Byerlee, 1978]](#ref-byerlee1978). K0, cohesion, temperature, strain rate and
   water/rheology state remain assumptions because the world has no corresponding local fields.
   The K0 audit finds that the force interface supplies external loads and the shell solve supplies
   stress increments, while neither contains tectonic prestress; literature stress observations
   constrain regime/orientation better than a globally transferable magnitude ratio. Thus `K0=0.8`
   remains a reproduction anchor only, not a selected physical value. The independent assumption-basis
   audit records that EARS stress observations support the normal-faulting regime but do not identify
   the model's spatial `K0`; the geodetic strain-rate
   upper scale is about `6.3e-16 s-1`, so `1e-14 s-1` is an extreme localization sensitivity;
   and the wet-olivine law is an endmember with a stated water content, not a mapped mantle field.
   The existing 1250/1330/1400 C thermal boundaries are checked against their implied heat flow
   and remain conductive scenarios, not local geotherm constraints. Hydrostatic pressure is
   supported only as a crustal benchmark, not as a full mantle-lid fluid model. See
   [`analysis/issue487/gate2-assumption-basis.md`](../analysis/issue487/gate2-assumption-basis.md)
   and its generated JSON. No legacy event outcome is used to set these assumptions.
   A fixed-load crossed screen then scored all 22,896 connected-source node loads at
   `6.3e-16 s-1`, crossing conditional `K0≈0.32/0.6/0.8/1.0`, dry/wet olivine and full-column versus
   capped crust-hydrostatic pressure. The added `K0≈0.32` is the cohesionless near-critical limit
   for the same assumed `mu=0.6` friction law, not an independent estimate. The extended finite
   screen changes 57.59% of node classifications, with 3.07% over capacity in every case and 60.66%
   in at least one. The original central cases show lower exceedance (3.07–19.03%); the capped
   pressure profile changes fewer than 1% of classifications at matched K0/rheology there. No
   scenario is assigned a probability. The screen's robust/possible bounds and scenario details are in
   [`analysis/issue487/gate2-assumption-screen.json`](../analysis/issue487/gate2-assumption-screen.json)
   and are not probabilities. These checks show that the result is highly sensitive to an
   unobserved background stress state; Gate 2 still lacks an independently selected production
   capacity field. The current world state and force interface do not contain tectonic prestress, and
   stress literature does not identify one globally transferable `K0`, so `0.8` remains a replay
   anchor only. The K0 audit and expanded result are documented in
   [`analysis/issue487/gate2-assumption-basis.md`](../analysis/issue487/gate2-assumption-basis.md).
   The pressure-profile, Mohr-Coulomb, and dry/wet creep-inversion formulas pass six analytical unit checks. The shell-load
   transfer has separate manufactured-solution checks documented in
   [`analysis/issue487/gate2-load-diagnosis.md`](../analysis/issue487/gate2-load-diagnosis.md).
   A 150 km Tanzania/Congo craton thickness is used in one regional geodynamic model, motivating a
   distinct strong-column scenario, not a strength observation [[Rajaonarison et al., 2021]](#ref-rajaonarison2021).
   A separate rifting model's 22 TN/m isotropic peak is a driving force, not capacity, and is not
   fitted [[Duretz et al., 2025]](#ref-duretz2025). Full results, assumptions and reproducibility are
   in [`analysis/issue487/gate2-capacity-calibration.md`](../analysis/issue487/gate2-capacity-calibration.md).
   The old-algorithm replay candidates are not rupture/no-rupture labels, so their load distribution
   is not used to fit strength. Replay nodes carry local `Hc`, `Hm`, crust type, craton share, belt
   history and Moho thermal lag, which now feed the matched spatial screen. The world still lacks
   depth-resolved temperature, composition, pore pressure, water, strain-rate and fabric state.
   This is conditional scale calibration, not production calibration. On the same fixed 22,896 node
   loads, the hydrostatic reference gives 1,563 nodes (6.83%) above capacity, compared with 1,718
   (7.50%) using fixed `P_f/P_lith=0.42`. Those are scenario screens, not rupture labels.
   Across the finite one-factor envelope, 795 nodes (3.47%) exceed capacity in every tested variant
   and 2,701 (11.80%) in at least one; node rank correlation remains at least 0.9936. These are the
   earlier one-factor results; the expanded 16-case screen above includes the low-K0 limit. The `K0`
   range 0.6-1.0 moves the fraction from 11.23% to 3.47%; wet olivine yields 9.74%. These bounds
   omit interactions and do not identify a production threshold. Full results and field limitations
   are in `analysis/issue487/gate2-capacity-sensitivity.md`,
   `analysis/issue487/gate2-capacity-sensitivity.json` and
   `analysis/issue487/gate2-capacity-state-audit.md`.
   The elastic thickness and
   modulus, boundary conditions, default convex-hull mesh and rigid-mode removal are documented
   diagnostic assumptions, not calibrated production behavior. Explicit mesh connectivity now
   preserves concave outlines. A manufactured uniaxial load on a
   shallow cap recovers its analytic resultant within 0.16% across 3 × 3 to 9 × 9 node grids, with
   less than 0.004% spread in the recovered mean. An irregular convex cap also recovers the
   analytic free-edge load within 0.12%; clamping its west edge shifts the mean resultant by 2.82%
   with a small equilibrium residual. An L-shaped concave mesh recovers a manufactured uniaxial
   free-edge load within 0.16% at 9 × 9 and 17 × 17 resolution, with less than 0.001% spread. On
   that finer mesh, west and south clamps shift the mean resultant by 16.5%; these are sensitivity
   checks and do not establish a preferred physical edge condition. A
   deterministic generated sample (seed 7, 12 plates, node density 0.5) selected its largest
   hole-bearing oceanic plate and largest single-loop continental plate. Their point-set hulls
   included 2.48% and 2.38% outside-territory triangle centroids, respectively. Explicit
   territory-clipped meshes retained two and one boundary loops, and recovered a controlled
   shallow-cap manufactured resultant within 0.09% for both. This tests actual generated node
   distributions and topology after mapping to a shallow cap. The same two meshes were also solved
   on their original broad curved coordinates under projected manufactured edge tractions; residuals
   were below `8.5e-5` of load. Four localized clamp placements shifted mean resultants by up to
   23.5% on the oceanic plate and 8.9% on the continental plate. These curved cases show numerical
   convergence and boundary sensitivity, not production load distributions. A separate
   uniform-tension spherical-shell benchmark decreases mean error from 2.94% to 1.18%, with
   fine-grid p95 absolute error 2.75%. Free displacement is selected for the isolated diagnostic;
   paired clamps shift means by up to 46.6% and full-boundary clamps suppress the mean by about
   100%, demonstrating why arbitrary anchors are not adopted.
   A two-plate shared-node benchmark passes manufactured force/torque balance, interface reaction and
   resultant checks. A corrected six-event sample (one split and one failed-rift per seed) measures
   5.3–97.0% mean absolute source-band N_ext change on a band-scale denominator when the dominant
   nearest neighbor is included. For four events with nonzero mutual contact drag, pair force closure
   residuals are 2.0–21.4% and torque closure residuals are 4.6–21.6%; two events have no mutual
   contact drag and do not test closure. The initial 26.2%/51.2% per-node-relative summaries were
   invalid where isolated stress was zero and are superseded. The tied/no-slip variant omits only
   mutual pair drag, but remains an idealized bonded interface, not a physical finite-slip law.
   See `analysis/issue487/gate2-interface-sensitivity.md`. These are sensitivity checks, not
   physical coupled predictions. The pair-level projection audit finds 3.0–95.1% cut-band stress sensitivity between joint and separate-group rigid-mode removal. The joint projection matches the bonded mesh; the separate-group variant does not represent free slip because it retains bonded displacements. A mechanically consistent interface/load-transfer formulation remains unresolved.

   **Gate 2 scope decision (2026-10-22).** Gate 2 evaluates the single connected source plate using its per-node force field, free in-plane edge condition, incremental shell resultant and column capacity scenario. Coupled neighbor displacement and a finite-slip interface law are not prerequisites for closing this diagnostic gate. The six-event pair replay remains sensitivity evidence only: its projection choices represent different kinematics, and current pair contact forces do not consistently close force and moment. These pair results must not be presented as physical coupled stress predictions. A future coupled-stress claim requires a separately specified and validated interface model. This clarifies the earlier wording that required resolving the interface before treating coupled values as physical; that requirement applies only to future coupled predictions, not Gate 2’s single-plate diagnostic.
   A direct phenomenological capacity candidate,
   `T_cap = T_ref * (1 - lambda * w)`, was swept on a prescribed weak band: increasing `T_ref`
   monotonically reduced failed nodes, and at `2e10 N/m` the weak-band failure fraction exceeded
   the background fraction for both plates. This verifies the candidate rule's response, not its
   physical parameters or geological realism; it remains an unaccepted design alternative. These
   remain synthetic diagnostics. `orogeny.steady_moho_temperature_c` and `moho_temperature_c` provide a coarse
   conductive Moho-temperature proxy, while `rheology.yield_excess` applies a boundary-local
   scalar Mohr-Coulomb proxy. Neither supplies a validated temperature-dependent vertical yield
   envelope or integrated extensional differential capacity. The current maximum-positive-tension
   shell comparison uses a positive principal stress increment paired with additional normal-fault
   capacity only under the stated `K0` and normal-faulting assumptions.
   The first full replay scored 130 identical Gate 1 craton-crossing candidates (39,467
   cut-band node samples) and reported 29 shell solves above the 1% equilibrium-residual screen.
   All nine inspected high-residual cases had disconnected triangle components that touched only
   at vertices. The subsequent exact-source audit classified 56/130 candidates as genuinely
   disconnected under `plate.adjacency()`; these remain excluded as complete events because
   retaining one source island or solving islands independently would invent unsupported load paths
   or boundary conditions. For the other 74 source-connected candidates, the replay now repairs all
   ten previously edge-disconnected meshes: six by clipping a spherical hull with centroid and
   edge-midpoint probes and four by retaining a dominant component containing at least 99% of
   triangles. Repaired meshes must cover at least 95% of both candidate cut-band and craton-band
   nodes. Every accepted solve meets stop code 1 and residual/load ≤1%; the maximum is 0.4514%.
   Production cut counts and ordered candidate keys match Gate 1 exactly for all seeds. The old
   29/130 and 64/130 metrics remain historical pre-repair results, not current equilibrium
   estimates.

   **Coverage population and threshold.** Gate 2 covers craton-crossing candidates whose source
   plate is one connected component under exact cell-edge adjacency. Require valid shell solves for
   at least 90% of these eligible candidates overall and 80% in each seed, event kind (`split` /
   `failed_rift`), world-time bin (0–200, 200–500, 500–1000 Myr), and nonempty event-kind × time
   stratum. A valid solve must also meet the per-mesh 95% cut-band and craton-band sample coverage,
   stop code 1 and residual/load ≤1%. These are project completeness thresholds, not physical
   constants. Empty strata are not applicable. The 74/74 connected-source candidates pass: overall
   and every nonempty stratum have 100% solver coverage. The other 56/130 Gate 1 candidates (43.1%)
   have genuinely disconnected source domains; report them separately by seed, kind and time, but
   exclude them from this Gate 2 denominator because this isolated shell diagnostic has no defensible
   load path for those components. Their frequency is uneven (source-connected coverage of the full
   population was 47.8% for splits versus 67.2% for failed rifts, and 68.0%, 41.2%, and 42.9% across
   successive time bins), so connected-source results are conditional and must not be generalized to
   disconnected-source events or the full population. On 22,896 connected-source cut-band samples,
   the physical median-capacity failure fractions are 0.274% continental, 78.03% young-ridge oceanic
   proxy, and 2.84% mature oceanic; at the phenomenological 1× reference, 2.82% of samples fail.
   These remain screening results: the oceanic-age proxy is coarse, the capacity anchors are
   conditional rather than spatially calibrated, and natural interplate continuity and production
   load distributions remain outside this single-plate solve. Gate 2 closure is scoped to this
       single-plate diagnostic; it does not validate coupled neighbor stresses or imply a finite-slip
       contact law. Do not calibrate the damage law or
   infer local stress from applied traction, rigid rotation, flow clusters or `Plate.internal_stress`.
   See the audits in `analysis/issue487/README.md`, `analysis/issue487/gate2-load-diagnosis.md`,
   `analysis/issue487/gate2-capacity-calibration.md`, and `analysis/issue487/gate2-matched-replay.json`.
3. **Gate 3a — local crack mechanics; Gate 3b — plate-scale rift-potential event and source
   (scope revised 2026-10-30; tracking issue #699).** Gate 3a's local crack, propagation, arrest
   and linkage rules are the response mechanism for this work. Gate 3b now works backward from at
   least one candidate event: first define and detect a broad, sustained extensional loading event
   on a real spherical plate; characterize its footprint, direction, magnitude relative to the
   existing local crack threshold, duration/accumulation, force and work accounts, and timestep
   sensitivity; then find the simplest low-cost mantle-current representation that can supply the
   measured load pattern; finally couple that source to the Gate 3a local response and check that
   cracks grow within the loaded footprint before a viable boundary can split the plate. A
   tens-of-millions-of-years persistence window (initially 10–30 Myr) is a hypothesis to examine,
   not a fixed timer or accepted cutoff. A slab-pull explanation is eligible only when subducted
   lithosphere has an evolving three-dimensional body and its force is transmitted into a plate
   whose in-plane geometry and strain can evolve. The current boundary-derived slab-pull term and
   fixed-geometry shell screens do not meet that condition. Freeze the operational event definition,
   source amplitude bracket, footprint criterion and controlled cases in #699 before new probes.
   The event label is diagnostic bookkeeping, not a new force or damage law. Existing prescribed-axis
   routes and static coarse shell maps are exploratory screens; they neither identify a mantle/magma
   source nor establish event persistence. If the current source representation cannot produce an
   eligible event, revise the source hypothesis before tuning local crack thresholds or starting
   broad geological-history acceptance runs.

### Mechanics (provisional)

- **State and loading.** After diagnosis gate 2, store cumulative irreversible extensional strain
  (`epsilon_rift`, dimensionless) on the state element whose area and ownership are defined by the
  load discretization. Each local cut is an adjacency link between cells; a failed cell or link
  becomes a short rift segment, not a plate partition. The thin-shell diagnostic returns tensile
  membrane stress increment `N_ext = max(0, lambda_max(Delta_N))` and compares it with the column's
  additional normal-fault strength resultant `N_cap`, both in N/m. The diagnostic pairing is
  defined. Gate 2 validates only this conditional diagnostic; production damage use waits for a
  separately justified capacity selection and the later damage-calibration gate. If the
  damage law remains
  in Pa, convert both through the same effective thickness, `sigma_ext = N_ext / H_eff` and
  `Y_t = N_cap / H_eff`; otherwise formulate an integrated-viscosity law with units. The current
  torque balance drives whole-plate motion; its loads do not by themselves define intraplate stress.
- **Damage update.** Where the extensional increment exceeds local yield, integrate the inelastic extension
  rate over the portion of the step in which it is positive:
  `d epsilon_rift / dt = max(0, sigma_t - Y_t) / eta_rift`, with `eta_rift` in Pa·s. Cap
  `epsilon_rift` at `epsilon_fail` and convert it to a bounded damage fraction
  `D = clip(epsilon_rift / epsilon_fail, 0, 1)`. A provisional bounded softening form is
  `Y_t(D) = Y_t(0) * [1 - D * (1 - q_res)]`, where the residual-strength fraction `q_res` is in
  [0, 1]. Reaching `D = 1` marks local failure; this creates/extends a segment but does not split the
  plate unless the failed links form a viable connected boundary. `epsilon_fail`, `eta_rift`,
  `q_res`, any healing time, and whether this softening form is adequate are calibration assumptions
  with no approved numeric values yet. They must be set after diagnosis gate 3, with physical scale
  checks and sensitivity runs; no parameter should be selected to hit the craton-crossing percentage
  alone.
- **Local cuts, nucleation and growth.** Mark an adjacency link failed only when its neighboring
  state has reached the calibrated damage/failure condition and its displacement can be
  accommodated without creating an unowned gap. Nucleate a finite segment when accumulated strain
  and local loading satisfy the calibrated failure rule. Extend a segment tip only into adjacent
  cells where the local tensile load can sustain damage; permit multiple segments and abandonment.
  Link overlapping or interacting segments through distributed extension and transfer/shear zones.
  The graph identifies
  local adjacency and connectedness only; it does not search globally for the least-cost separator.
  Strike-slip/transform response transfers relative displacement between segments and may change tip
  loading, but cannot split the plate by itself.
- **Rift completion.** Create a new plate only when linked local cuts form a connected, viable boundary
  with two material-retaining sides and the required kinematic divergence. Until then, keep one plate
  and apply incremental thinning/opening through existing deformation and ledger paths. Failed or
  abandoned rifts retain their modeled damage/weakness unless a measured healing law removes it.
  Do not apply the current whole-band one-shot thinning plus success coin flip to the same event.
- **Crust type.** Permit a propagating spreading boundary to enter oceanic lithosphere when its local
  loading and damage criteria allow it. Track continental, oceanic and mixed-crust segment length
  separately so continental breakup is not inferred from a coastline crossing.
- **Slab body and deforming plate geometry (required before slab-pull attribution).** The current
  model removes subducted surface cells and derives slab pull from the trench neighborhood; it has
  no persistent body below the surface and does not accumulate in-plane deformation through the
  plate interior. Those terms can move a rigid plate, but cannot demonstrate that a bent slab pulls
  a plate apart into a rift. The candidate low-cost representation is a three-dimensional slab
  ribbon attached to the subducting plate: a small set of material stations along each active trench
  segment and down dip, carrying position, width, thickness, density/temperature anomaly and
  attachment identity. Subducted surface-column material transfers into this body once, so the slab
  is not counted both as live plate material and as a separate pull source. Its path and curvature
  evolve as material enters the trench and sinks. Pull arises from
  integrated slab buoyancy, with bending resistance and mantle drag opposing motion; slab length,
  thickness, dip, curvature and consumed material are measured state, not an effective sink-depth
  parameter. A sparse two-dimensional plate shell embedded in three-dimensional space must accumulate
  in-plane displacement and strain, update cell geometry and thickness, and pass the resulting
  extension into the Gate 3a crack/damage law. Damage can feed back on shell strength, and local
  geometry must change before a new plate is split. Slab attachment, equal-and-opposite force,
  moment and work accounting, slab consumption, and cell-area/material ledgers remain explicit
  through subduction, rifting, split/merge and save/load. Where the body exits the modeled mantle,
  transfer remaining mass and material to a named deep reservoir and account for the lost buoyancy
  and work; never silently drop the body. Slab-to-plate attachment forces are an
  internal action/reaction pair; slab buoyancy and mantle drag are external force/work terms and
  must be budgeted separately. This reduced-order coupling is the target;
  full mantle convection and a full 3-D finite-element solution are not prerequisites. Subduction
  force balances include slab pull, interplate resistance, bending and basal traction
  [[Li & Gurnis, 2023]](#ref-li2023), while 3-D rift models show distributed strain and fault-network
  evolution can control localization and linkage [[Naliboff et al., 2020]](#ref-naliboff2020).
- **Gravity and mantle coupling.** Use loads already represented in the plate torque model—slab pull,
  ridge push and basal drag—as contributors only where a defensible spatial load distribution exists.
  Include lithospheric gravitational-potential-energy gradients when column thickness/topography can
  support a dimensionally consistent force. Mantle-flow vectors may assist or resist motion through
  traction; they are not a prescribed rift line. When an explicit slab body drives a plate, retire or
  subtract the existing boundary-proxy slab-pull contribution for that same slab. Do not count the
  same load twice between rigid plate torque, slab-body force, shell equilibrium and membrane stress.
- **Rift-potential source diagnosis (Gate 3b, revised 2026-10-30).** Work from an observed
  candidate broad extension event back to the smallest current field that can supply its measured
  load, then run that source forward through the existing Gate 3a local crack response. The current
  `mantle.flow_at` field (summed `ConvectionCenter` velocities) and
  `torque.basal_drag_force_vectors_n` (relative-flow basal drag at owned nodes) are candidate
  starting interfaces, not evidence that magma currents or rift-driving regional traction are
  represented. Audit their spatial scales, time behavior and force ownership first. A source model
  may use a small number of broad current lobes or another comparably simple field, but its
  amplitudes and event footprint must be fixed by the event/source diagnostic rather than tuned to
  force a desired crack route. Preserve equal-and-opposite traction and global force/torque/work
  accounts, and ensure each basal load is counted once across rigid plate motion and membrane
  equilibrium. Test persistence over a preregistered duration bracket including 10–30 Myr as a
  hypothesis; the event state accumulates actual load or extension and never acts as an independent
  timer.

**Units, bounds and timestep.** Stress and strength use Pa; strain is dimensionless; viscosity uses
Pa·s; damage stays in [0, 1]; thickness stays nonnegative. Integrate `max(0, sigma_t - Y_t)` along
its within-step trajectory rather than sampling only the step endpoint. Segment nucleation events are
keyed to node/segment identity and continuous time, not step count. Validate with steps longer than
the nucleation, propagation and healing durations, and compare accumulated strain, rift length and
thinning, not only final topology.

**Conservation and ownership.** Store damage as an intensive state with an explicit lifecycle through
split, merge, remap, node activation/deactivation and save/load. Default missing state in old saves
to zero. A failed local cut does not itself duplicate or delete crust: thinning, opening and new crust
continue through one existing material-budget owner per step. Damage is a state variable, not an
extra crust-volume reservoir. Check crust/mantle ledgers and spatial contiguity independently:
conservation alone does not validate a plausible rift.

**Runtime and saves.** The added work is expected to scale as O(N + E + S) per step for N plate nodes,
their E local-neighbor links, and S slab-body stations, plus a connectedness check when segments
change. Slab stations are bounded and owned by active trench segments; avoid all-pairs slab coupling.
No measured runtime is available before a prototype; benchmark at density 4 against the existing 2%
step-time budget and do not extrapolate from min-cut's per-attempt runtime. Old saves load without slab
or deformation history, initialized compatibly. New saves retain slab geometry, plate deformation,
damage and segment state needed to continue the same rift history deterministically.

**Knobs.** No numeric starting values are approved for the new constitutive parameters; selecting them
before validation would be false precision. The design revision must set each value, its physical
source or explicit design-choice status, and the sensitivity plan before implementation.

| Knob | Start | Source | Tuning plan |
|---|---|---|---|
| Extensional load and yield strength | Incremental largest positive principal membrane resultant paired with additional normal-fault capacity from explicit `K0` (gate 2 diagnostic, 2026-10-19) | Candidate integrated brittle–ductile differential-strength envelope; material and background state remain scenario assumptions | Use the matched replay as screening evidence; improve equilibrium and edge validation, then retain scenario brackets and justify any selected threshold |
| Failure strain (`epsilon_fail`) | Pending gate 3 | Calibration assumption | Sensitivity on controlled loads and candidate events |
| Damage viscosity (`eta_rift`, Pa·s) | Pending gate 3 | Calibration assumption | Sweep strain rates and timestep partitions |
| Residual strength (`q_res`, [0, 1]) | Pending gate 3 | Design choice | Sweep weak-belt/craton cases; check localization and runaway |
| Healing time (Myr) | Pending gate 3 | Calibration assumption; may be omitted | Check arrested-segment persistence and reactivation |
| Tip propagation/link thresholds | Pending gate 3 | Design choice; use km and Myr | Tune on synthetic linkage cases, then report named-seed outcomes |
| Slab bending resistance | Pending coupled slab coupon | Calibration assumption; bracket effective flexural strength | Compare slab curvature and transmitted pull across the bracket |
| Slab-mantle drag | Pending coupled slab coupon | Calibration assumption; use the existing mantle drag law only where its geometry applies | Check sinking rate, force closure and plate response |
| Slab station spacing | Pending resolution study | Numerical choice; report km | Refine stations until length, curvature and force change within preregistered tolerances |
| Plate-shell effective modulus/yield | Pending finite-strain shell coupon | Material scenario | Compare extension, strain localization and craton diversion across material brackets |

## Detailed design (provisional touchpoints)

**Current for detected rifts (2026-10-31):**

- `backend/app/rifts.py` (new): `RiftEvent`, the four detectors, routing and lifecycle.
- `backend/app/merge_split.py`: `maybe_split_plate` hands its gates to the passive detector;
  `RIFT_SUCCESS_PROBABILITY` retires. `_plates_from_node_masks` in `sparse_quad_patch.py` backs a new
  mask-based split, and `apply_failed_rift` generalizes from a great-circle band to reached cells.
- `backend/app/collision_polarity.py`: per-front upper and lower plate for rollback.
- `backend/app/mantle.py`: a shared helper so every `flow_at` caller gets the same plume centers.
- `backend/app/torque.py`: basal drag sees the plume push through that helper.
- `backend/app/stats.py`: rift counts by setting and outcome.
- `backend/app/plumes.py`: the temporary upwelling center.
- Follow-up: keel erosion under `plume_heat_myr` with an `hm_ledger` sink, and deeper craton keels
  at seeding in `cratons.py` and `continent_layout.py`.
- `backend/app/surface_fields.py`: a field for reached cells and oceanic tear dates.
- `backend/app/world.py`: `active_rifts` (new), with the step order that runs it.
- `backend/app/cratons.py`: `record_rift_cut` takes a route as well as a `cut_normal`.
- `backend/app/hm_ledger.py`: its `failed_rift_thinning` phase, and the keel sink in the follow-up.
- Follow-up: `backend/app/quad_merge.py` and `merge_split.merge_plates` for the boundary jump.
- `bin/debug/probe_rift_settings.py`: the census and route probe, extended for Gates D1 and D2.
- Tests: `backend/unit_tests/test_rifts.py` (new), and `test_persistence.py` for old saves.
- Docs: `docs/simulation-model/tectonics.md`, `docs/architecture.md`,
  `docs/save-compatibility.md`.

**Earlier provisional touchpoints:**

- `backend/app/torque.py`: `gather_per_node_force_field` exposes existing source forces in N
  before torque aggregation. `backend/app/thin_shell.py` supplies a reduced linear membrane
  equilibrium and exposes the largest positive principal stress increment for comparison with an
  integrated additional normal-fault capacity in N/m. `bin/debug/diagnose_gate2_column_envelope.py`
  is a standalone scenario diagnostic; a production column-envelope module remains a proposed
  touchpoint, not implemented. Its spherical benchmark and free-edge single-plate baseline are
  checked by `bin/debug/validate_thin_shell_plate_meshes.py`; coupled interplate boundaries and
  nonlinear load redistribution remain outside this diagnostic.
- `backend/app/world.py` and a proposed slab-body module: own persistent, three-dimensional slab
  material state and advance it with subduction, sinking, bending and mantle resistance. Derive
  trench pull from the body and its attachment; do not add that force on top of
  `torque.slab_pull_torque` for the same consumed plate material.
- `backend/app/thin_shell.py` is a linear displacement/stress diagnostic only. A production shell
  response must remove rigid motion already handled by `torque.py`, integrate finite in-plane strain
  in the co-rotating frame, and update/remap the sparse quadrilateral geometry and column thickness
  without losing cell area or ownership. Reuse the diagnostic for benchmark comparisons, not as a
  substitute for that evolving geometry path.
- `backend/app/merge_split.py`: move rift-state advancement out of the all-at-once split decision;
  retain a split/topology check that runs only after local failed links form a viable connected
  boundary. Existing flow fit may remain a diagnostic or a candidate-event signal, not the rift path.
- `backend/app/faults.py`, `backend/app/quad_tectonics.py` and `backend/app/rheology.py`: reuse or
  extend local fault/extension response so segment damage, slip and thinning share one constitutive
  response and ownership path. Exact function names are to be confirmed after diagnosis gate 2.
- `backend/app/sparse_quad_patch.py` and `backend/app/plates.py`: persist/remap the new intensive
  state with area-aware ownership; missing fields in old saves initialize to zero.
- `backend/app/cratons.py`: retain separate line-crossing and band-exposure measures and add segment
  growth, arrest, linkage, crust-type and damage diagnostics. Do not redefine B as the sole physical
  success measure.
- Tests: timestep-partition invariance; damage bounds and no damage under compression; localized
  weakening; tip advance/arrest; segment linkage via distributed shear; oceanic propagation; split
  only after a connected viable boundary; remap/save compatibility; ledger closure.
- Docs: update `docs/simulation-model/tectonics.md` and the architecture module map when the model
  design is accepted for implementation.

## Assumptions and uncertainty

The earlier assumptions about the strength model, local loading, damage and segment linkage applied
to the force-and-damage design and are retired with it.

- **This is a phenomenological rift model.** Detection and routing compute no stress, so results
  show plausible behavior, not mechanical cause.
- **Each detector is a proxy.** Passive uses mantle-flow misfit in place of far-field tension.
  Rollback uses upper-plate motion, which does not explain every subduction zone
  [[Heuret & Lallemand, 2005]](#ref-heuret2005). Active assumes a head can rift continent in any
  setting. In transtension's obliquity window only the 20° bound has a source
  [[Brune et al., 2018]](#ref-brune2018).
- **Routes have foresight.** Dijkstra sees the whole plate, while real rifts grow locally and can't
  know where they will end. This trades realism for believable shapes at low cost. Re-planning from
  the tips softens it slightly.
- **One rift, two arms.** There are no independent segments, triple junctions or competing rifts on
  a plate. Plume rifts often branch in three, so Afar-style junctions will not appear.
- **One growth rate.** Every setting grows at the same speed, chosen to fit the 10–30 Myr bracket,
  not measured. The parallel slab run took 80 Myr to separate under a prescribed load, which is not
  calibration but is a reason not to assume rifts are quick, so the sensitivity range is wide.
- **Fragments are not plates.** A disconnected patch of damage may be weak rock or a microplate, and
  only a breakup makes a plate. In the parallel run, the large piece appeared as links broke between
  already-damaged cells, with no new cell failing, which supports weakening that persists and
  accumulates. It does not show earthquakes matter: the piece appeared with triggering off.
- **Cratons usually hold, but not always.** Edges, weak cratons and eroded keels can give way, which
  is a tendency written as hard cell rules. Until the keel follow-up ships, craton strength comes
  from crust alone and cratons break only at edges and where weak.
- **Continental and oceanic rock keep different records.** Detectors differ by setting, and routes
  share one set of rules. Continental weakening is a permanent belt. Oceanic weakening is a tear
  that persists near subduction or volcanoes and heals elsewhere.
- **A tear stands for processes the model lacks.** A tear in an oceanic plate lets water into
  peridotite, forming serpentinite that lubricates the fault, among other responses. The model
  tracks neither, so the weak mark and its healing time are the whole representation.
- **Weakening is permanent on continents.** Belts never heal, so over many Gyr marked rock could
  spread until route preferences lose meaning. Long runs should check this.
- **The census is thin evidence.** It is five snapshots and has never run in a history, so every
  number in this design could shift.
- **The 1 Gyr replays are stress tests, not calibration intervals.** Tune on shorter controlled
  cases, then use long runs to check side effects and budgets.

## Acceptance criteria

1. [x] **Gate 1:** use the repeatable paired runs as the baseline and retire the provenance-
       incomplete archives from calibration (2026-10-19; see `analysis/issue487/README.md`).
   [x] **Gate 2 — validated conditional diagnostic (2026-10-22):** column-envelope scenarios, the
       incremental shell stress measure, curved-sphere benchmark, original curved-mesh checks and
       isolated-plate free-edge policy are documented.
       Scope is craton-crossing events whose source cells form one exact edge-connected component.
       All 74/74 eligible source-connected candidates pass the 95% cut-band and craton-band node
       coverage checks, stop-code and 1% residual screens (maximum 0.4514%); this is 100% overall
       and in every nonempty seed, event-kind and time stratum, above the 90% overall / 80% stratum
       minimum. The 56/130 genuinely disconnected-source events are counted and reported separately,
       outside the Gate 2 denominator. Their unequal distribution means connected-source conclusions
       are conditional and cannot be generalized to all events. Capacity scores over 22,896 accepted
       cut-band samples remain screening evidence; the oceanic-age proxy is coarse. The
       conditional 100 km rift-like and 150 km thick-craton capacity anchors and their factorial
       uncertainty are recorded in `analysis/issue487/gate2-capacity-calibration.md`; they do not
       use old-algorithm cuts as calibration labels. A thickness-aware diagnostic mapping using
       local Hc/Hm and proxy fields with steady-versus-lagged temperature assumptions is complete;
       its output remains a scenario screen because profile and rheology state are unresolved.
       The manufactured shared-node benchmark passes. A corrected six-event sample covers one
       connected-source split and failed-rift per seed; it records 5.3–97.0% band-scale load
       sensitivity and 2.0–21.4% force / 4.6–21.6% torque closure residuals for active mutual
       contact drag. The tied/no-slip comparison is an idealized bonded endmember, not a selected
       finite-slip law; the previous two-event relative-change summaries were invalid where baseline
       node stress was zero. These pair results are excluded from Gate 2 acceptance. A future
       coupled-stress claim requires a consistent interface model, rigid-mode projection and traction
       ownership; the projection audit
       in `analysis/issue487/gate2-rigid-projection-audit.md` does not select one. Capacity and source
       assumptions remain conditional and are reported as uncertainty scenarios; Gate 2 does not
       require selecting a production capacity field, rupture label or damage threshold (see
       `analysis/issue487/README.md`, `analysis/issue487/gate2-load-diagnosis.md`,
       `analysis/issue487/gate2-column-envelope.json`, `analysis/issue487/gate2-matched-replay.json`,
       `analysis/issue487/gate2-spatial-capacity-replay.json`, and
       `analysis/issue487/gate2-capacity-sensitivity.json`,
       `analysis/issue487/gate2-coupled-shell-benchmark.json`,
       `analysis/issue487/gate2-interface-sensitivity.json`, and
       `analysis/issue487/gate2-rigid-projection-audit.md` and
       `analysis/issue487/gate2-rigid-projection-audit.json`).
2. [x] **Gate 3a — local-scale evidence phase closed by owner (2026-10-30).** The local work is
       recorded in `analysis/issue487/README.md`,
       the [Gate 3a acceptance matrix](../analysis/issue487/gate3-acceptance-matrix.md). It includes
       constitutive and conservation coupons; weak-seed versus intact-control initiation evidence
       (3 MPa sensitivity initiates, 14 MPa control does not in 9 tested flaws); local finite-strain,
       layered brittle–ductile and moving-tip growth/arrest diagnostics; and matched finite-source
       stress-transfer evidence. These results are reference evidence, not calibrated natural-rift
       parameters or a predictive plate model. Known limitations are retained: some local outcomes
       remain mesh/assumption sensitive; the recent finite-source host test has no damage outside its
       prescribed seed and does not advance its fixed crack; and its pressure-work comparison omits
       boundary and inelastic terms. Those limitations do not keep Gate 3a open; plate-scale
       consequences are Gate 3b.
**Revised 2026-10-31.** Items 3, 4, 5, 6, 7, 8, 9, 10 and 11 below are replaced or reworded as
listed here and in the revision note:

- [ ] **Gates D1, D2 and D3** as defined in the Design section.
- [ ] **Item 4 as revised:** histories of at least 200 Myr on the D3 seeds, repeated with a halved
      timestep and at finer resolution, report detected, failed and completed rifts by setting,
      with duration, length, crust type and daughter sizes. No instantaneous plate-wide split.
      Stability means the plate-band result agrees, and rift counts by setting and detached craton
      stay within 20%.
- [ ] **Item 5 as revised:** rift onset, progress, lapse, retry timing, tear healing and re-planning
      from the tips are timestep-partition invariant in synthetic tests.
- [ ] **Item 7 as revised:** more than 10 and fewer than 40 plates at every output on every D3 seed.
- [ ] **Item 8 as revised:** zero blocked cells entered, and detached craton per rift under D2's
      limit.
- [ ] **Item 9 as revised:** rifting-related craton loss is at most 2% of live craton per Gyr on
      average across seeds 7, 11 and 2024, and in each of the first three Gyr on seed 456862899,
      subject to ledger checks.
- [ ] **Item 10 as revised:** crust and mantle ledgers balance; old saves load with no rifts
      running; new saves preserve running rifts, reached cells and tears for deterministic
      continuation; runtime overhead at density 4 stays within 2% of a fresh current-main run. The
      same seed gives the same rifts under any step partition.
- [ ] **Item 11 as revised:** rift counts by setting with plumes on and off, and rifts still occur
      with plumes off.
- [ ] **Weakening:** a continental site with no route leaves a belt and an oceanic one a tear, in
      unit tests. At D3, the share of new route length on marked rock exceeds the share of the
      plate that is marked. Time from first event to breakup on marked plates is reported.
- [ ] **Deeper keels and erosion shipped:** a synthetic test shows heat alone stays blocked and an
      eroded keel opens, and D3's craton-loss check is rerun with them.
- [ ] **Boundary jumps shipped:** a test shows a jump leaves plate count unchanged.

Oceanic microplates are not required for this RFC and stay a separate future issue. Item 6 is
retired.

The superseded text follows for the record.

3. [ ] **Gate 3b — rift-potential existence and source (tracked by #699):** publish the event
       definition and source/load accounting before probing. A slab-pull case must use evolving 3-D
       slab bodies coupled to in-plane deformation of the plate; static trench forces on a rigid plate
       do not qualify. In a controlled opposed-trench case, make the slab traction vectors point
       apart across the plate interior; characterize both slab bodies' length, thickness, depth, dip
       and curvature over time; show force transfer from each slab into the
       plate, and show the plate's finite strain and geometry evolve. No-slab and detached-slab
       controls must remove or reduce that response. Bending resistance and mantle drag must oppose
       motion with force, moment and work residuals reported. The hinge interaction must be equal and
       opposite on slab and plate, while buoyancy and mantle reaction remain separately accounted.
       Then identify at least one broad,
       sustained extension event on a generated spherical plate and couple it to Gate 3a local crack
       rules to produce a viable rift before splitting. Test a 10–30 Myr duration bracket as a
       hypothesis, alongside timestep partitioning; do not turn this span into an arbitrary timer.
       Record footprint, direction, extension/load relative to local capacity, force/torque/work
       residuals, crack response and slab geometry/load history. Exact operational cutoffs are to be
       preregistered in #699 before the probe; a missing event or failed accounting requires revising
       the source/event definition before broad history runs.
4. [ ] **Gate 3b plate-scale breakup:** on real spherical plate meshes at production resolution and
       timestep, matched whole-planet histories spanning at least 200 Myr demonstrate that rifting
       initiates preferentially in weak lithosphere, remains suppressed or diverted by strong/cratonic
       regions, and forms a connected viable boundary before a plate split. Report failed and
       successful rift systems separately, including duration, length, crust type, segment
       linkage/arrest, daughter-plate sizes, craton intersections and slab geometry/load history.
       No instantaneous plate-wide
       split may stand in for propagation. Repeat decisive comparisons at finer surface resolution
       and with a halved timestep; qualitative outcomes and named split/rift measures must remain
       within preregistered tolerances. Material advection, crust/mantle ledgers and boundary work
       must close, and runtime must be reported against the production budget. Local coupons can
       verify pieces of this closure but do not satisfy this criterion.
5. [ ] In synthetic tests, damage is timestep-partition invariant, bounded, absent under compression
       or sub-yield loading, and advances only through adjacent cells with supported positive loading.
6. [ ] Segments can nucleate independently, propagate, arrest and link; a transform/transfer zone
       transfers shear without making an instantaneous plate-wide split.
7. [ ] A plate splits only after a connected viable rift boundary forms; split frequency and mean plate
       count remain within 10% of the matched baseline unless the RFC is revised with a justified new
       target. Also report successful continental split-system counts per 200 Myr against the broad
       6–8-system Earth-history context in Assumptions and uncertainty; this is a plausibility
       diagnostic, not an additional pass threshold.
8. [ ] On seeds 7, 11 and 2024 over 1 Gyr, the successful split line-craton rate and band-craton
       exposure each fall at least 50% against a matched old-algorithm replay, with continental,
       oceanic and mixed crust reported separately. These are project acceptance targets, not claims
       that natural rifts obey a universal 50% rule.
9. [ ] Rifting-related craton loss is at most 2% of live craton per Gyr on average across seeds 7, 11
       and 2024, and in each of the first three Gyr on seed 456862899, subject to matched replay and
       ledger checks.
10. [ ] Crust/mantle ledgers balance; old saves load; deterministic event identities and timestep tests
       pass; runtime overhead is measured at density 4 and remains within the existing 2% step-time
       budget or the RFC is revised with a measured trade-off. Old saves initialize slab and
       deformation history safely; new saves preserve both for deterministic continuation.
11. [ ] **Gate 3b conditional mantle/magma attribution at plate scale:** preserve a tectonic-only or
       mantle-independent control. Where plume or magma forcing is represented, compare matched
       geological-duration whole-sphere histories with and without that forcing. Attribute changes
       separately in rift initiation, growth, linkage, and successful split-system counts, with
       source volume and force/torque budgets closed. A plume-assisted case may increase rifting, but
       the model must also permit rifts without plumes. Local finite-source coupons and their stress
       transfer measures are supporting verification only. Do not infer plate-scale causal benefit
       from a prescribed crack-tip test or tune forcing to match a single observed endpoint.

## Falsification criteria

**For detected rifts (2026-10-31):**

- **A setting cannot be detected:** if a setting never fires after Gate D1's fixes, its signal is
  wrong or the model lacks the kinematics. Revise that detector, or take it to the owner to drop.
- **Rifts run away:** if detection keeps plate count at 40 or more across the planned
  sensitivity ranges, the detectors are too permissive. Revise them; do not add a random gate.
- **No routes exist:** if fewer than 90% of non-barrier sites reach a qualifying outcome, revise
  site selection and endpoint choice, then the craton block, with the owner.
- **Rifts never complete:** if settings rarely last as long as a route takes to grow, breakups stop
  and plate count falls toward the floor. Revise propagation or the detectors.
- **Open edges cost too much craton:** edge and weak-craton routes detached a median 9% of the craton
  they divided, and more than 25% on 2 of 96 routes. If item 9 or the detached-craton limit fails
  and route loss is the cause, narrow the edge or raise the block.
- **Routing does not protect cratons:** if routes avoid cratons but item 9 still fails through
  divergent thinning or stretch donation, raise the margin cost first. If that does not hold it,
  the loss belongs to those processes, and the fix lies there rather than in rift routing.
- **Cratons never break, or break too often:** if no craton is ever breached, or breaches are common
  rather than unusual, revise the keel rate. The owner's expectation is "usually, no".
- **Weakening does not accumulate:** if later rifts do not follow earlier marked rock, the minimum
  outcome has no effect, and belt resistance needs revising.

The earlier criteria follow.

- **No defensible local loading field:** the 2026-10-19 trace found current force/torque data
  insufficient to support a spatial extensional load without an added transfer/equilibrium rule.
  Do not calibrate friction, creep or fracture from these data. Extend the force interface and repeat
  the diagnosis, or revise/reject the physical local-mechanics premise in favor of a clearly labeled
  phenomenological rift model.
- **Slab force does not deform the plate:** if slab buoyancy is not transmitted through an attached
  body, bending/drag do not oppose the pull, or plate geometry and finite strain remain unchanged
  under the resulting load, slab-pull rifting is unsupported. Revise the coupling or reject that
  source attribution; do not use a fixed-geometry crack screen as evidence of breakup.
- **Local deformation does not localize:** if weak inherited zones do not attract slip and fracture
  under controlled loading, or deformation spreads diffusely regardless of strength, revise the
  constitutive law; do not tune only the craton-resistance parameter.
- **Segments do not produce viable boundaries:** if propagation/linkage cannot produce a connected
  separator without violating daughter size, fit or material budgets, reject the proposed topology
  transition and revisit the segment model.
- **No improvement against baseline:** if line-craton and band-craton measures miss the 50% target
  on any named seed after the approved parameter sensitivity range, reject or revise the mechanism;
  do not claim acceptance from improved B alone.
- **Timestep dependence or runaway deformation:** if event timing, stress, thinning or rift geometry
  changes materially under equivalent step partitions/refinements, or softening causes uncontrolled
  rupture, the integration/constitutive law is falsified and must be revised; do not hide it with a
  strain or stress clamp.
- **Unphysical magma-assisted growth:** if a dike proxy fails force/moment/work closure, exceeds its
  independent aperture or magma-volume bound, creates fracture without a supplied source, or fails to
  show the expected local stress relief alongside tip stress transfer, revise or reject the
  intrusion coupling; do not replace it with a fitted propagation multiplier.

## Revision note

- **2026-10-31 ([PR #728](https://github.com/adubey/mantle-bloom/pull/728), tracker #730):** The earlier version required local damage under a
  defensible load field to produce a rift, and for slab pull an evolving 3-D slab coupled to plate
  deformation. The owner redirected the goal: Mantle-Bloom is a simulation with physics backing,
  not a physics model. Rifts exist and avoid cratons, so the model should detect the settings
  where they occur, start the rifting process there, and route it around cratons.

  The evidence agrees with that change. In the [corrected controlled rerun](https://github.com/adubey/mantle-bloom/issues/699#issuecomment-6550450178),
  all 28 slab histories passed accounting and none split within 20 Myr: the outcome rested on an
  uncalibrated axial drag, and the strongest case failed 50.5% of the plate into 296 pieces. The
  owner kept this work running in parallel. A [100 Myr continuation](https://github.com/adubey/mantle-bloom/issues/699#issuecomment-6554714055)
  with persistent failed links produced a second connected piece of 17.9% at 80 Myr, in the
  zero-drag upper-bound case on a plate with no cratons, with 413 other new pieces, so it does not
  pass the two-daughter rule. It is a candidate graph separation, not a demonstrated moving
  plate. The revision stands because detected rifts do not depend on resolving that mechanism. This is the
  outcome the falsification criteria below anticipated under "no defensible local loading field":
  revise in favor of a clearly labeled phenomenological rift model. The owner then set three
  decisions: a detected setting at minimum weakens the plate and leaves weakened rock; a plume
  usually cannot break a craton, though edges and weak cratons break more easily and an eroded keel
  can give way; and the slab prototype stays as evidence that may be drawn on later. The [route and setting
  census](../analysis/rfc0010/README.md#rift-settings-and-routes-2026-10-31) shows a craton-free
  route works where min-cut did not.

  | Changed item | Previous criterion | New criterion | Reason |
  |---|---|---|---|
  | Acceptance 3 (Gate 3b source) | Evolving slabs and shell loads produce a broad sustained event coupled to local cracks | Gates D1 and D2: all four settings are detectable, and every site at least weakens the plate | Load mechanics did not produce a rift, and the outcome depended on an uncalibrated parameter |
  | Acceptance 4 (breakup) | 200 Myr histories with propagation from local damage | Same histories, with propagation along a detected, routed rift; no instantaneous plate-wide split | The owner's goal keeps staged growth but not emergent mechanics |
  | Acceptance 5 (damage) | Timestep-invariant damage on supported local loading | Timestep-invariant rift progress and detection | No damage field remains |
  | Acceptance 6 (segments) | Independent segments nucleate and link | One rift grows two arms from a site; multiple segments are out of scope | Simplest model that meets the goal |
  | Acceptance 11 (attribution) | Attribute plume effects in rift initiation, growth and linkage with force budgets closed | Report rift counts by setting, with plumes on and off; force budgets dropped | The rift no longer depends on a force budget |
  | Acceptance 7 | Split frequency and plate count within 10% of matched baseline | More than 10 and fewer than 40 plates at every output | A new system decides where rifts occur, so a match to the old rate is not a target |
  | Acceptance 8 | Line and band craton rates fall at least 50% against matched replay | Zero blocked cells entered, and detached craton per rift under a limit from D1 | Worlds diverge after the first rift, and the old measure counts allowed edges as crossings |
  | Acceptance 9 | At most 2%/Gyr, subject to matched replay | Same target, subject to ledger checks, reported by path | An absolute target needs no matched replay |
  | Acceptance 10 | Includes old saves initializing slab and deformation history | Old saves load with no rifts running; new saves preserve running rifts, reached cells and tears; runtime against a fresh current-main run | The slab prototype is not in this design |
  | New | None | Weakening is measurable; deeper keels with erosion and boundary jumps must ship before this RFC is Implemented | Owner decisions |
  | Gates 1, 2 and 3a | Closed | Closed; retained as reference evidence | Their strength ordering still informs route resistance |

  The full impact table is on [PR #728](https://github.com/adubey/mantle-bloom/pull/728).

- **2026-10-30 ([PR #717](https://github.com/adubey/mantle-bloom/pull/717)):** The prior Gate 3b source criterion looked for a broad,
  sustained load, then coupled it to local crack rules. The corrected 1 Gyr diagnostic created broad
  load and damage but no viable daughter plates; it explicitly held plate geometry fixed and used an
  effective slab-sink length instead of an evolving slab body ([Gate 3b result](https://github.com/adubey/mantle-bloom/issues/699#issuecomment-6538397727)). This
  showed that fixed-geometry load screens cannot answer whether slab pull bends a slab and stretches
  a plate into a rift. The revision gates slab-pull attribution on a reduced-order 3-D slab body,
  endogenous plate finite strain and geometry, and a controlled pair of outward slab pulls before
  geological-history acceptance runs.

  | Changed item | Previous criterion | Revised criterion | Reason |
  |---|---|---|---|
  | Gate 3b event/source | Broad sustained extension supplied by a low-cost current field, then local crack response | For slab-pull cases, require evolving attached 3-D slab bodies, measured bending, and force-transmitted finite strain in the plate | Fixed-geometry runs can ramp load and accumulate damage but cannot demonstrate that the slab body or plate geometry evolves |
  | Controlled case | At least one broad event on a generated plate | Opposed outward slab tractions on one plate, plus no-slab and detached-slab controls, before the event/source criterion | Separates slab-causal plate extension from an imposed trench-force pattern |
  | Plate-scale histories | Run 200 Myr histories once the load source and crack response are coupled | Run histories only after the controlled slab/plate coupling demonstrates deformation, local crack linkage, and closed force/material accounts | Avoids spending long histories on fixed geometry that cannot produce physical breakup |
  | State and runtime | Persist damage and segment history with O(N+E) expected work | Also persist slab-body and plate-deformation state, with O(N+E+S) expected work for S bounded slab stations | The added mechanics changes geometry and has continuing state across saves and steps |

## References

- <a id="ref-wilson1992"></a>Wilson, C. D. (1992). *Linear Elastic Fracture Mechanics Primer*.
  NASA Technical Memorandum 103591. [NASA Technical Reports Server](https://ntrs.nasa.gov/citations/19920021173).
- <a id="ref-schultz2008"></a>Schultz, R. A., Mège, D., & Diot, H. (2008). Emplacement
  conditions of igneous dikes in Ethiopian Traps. *Journal of Volcanology and Geothermal Research*,
  178(4), 683–692. [doi:10.1016/j.jvolgeores.2008.08.012](https://doi.org/10.1016/j.jvolgeores.2008.08.012)
- <a id="ref-carpenter2022"></a>Carpenter, B. M., Williams, J. N., Fagereng, Å., Wedmore, L. N. J.,
  Biggs, J., Mphepo, F., Mdala, H., Dulanya, Z., & Manda, B. (2022). Comparing intrarift and border
  fault structure in the Malawi Rift: Implications for normal fault growth. *Journal of Structural
  Geology*, 165, 104761. [doi:10.1016/j.jsg.2022.104761](https://doi.org/10.1016/j.jsg.2022.104761)
- <a id="ref-vachon2019"></a>Vachon, R., & Hieronymus, C. F. (2019). Mechanical energy balance and
  apparent fracture toughness for dykes in elastoplastic host rock with large-scale yielding.
  *Geophysical Journal International*, 219(3), 1786–1804.
  [doi:10.1093/gji/ggz383](https://doi.org/10.1093/gji/ggz383)
- <a id="ref-hatton1994"></a>Hatton, C. G., Main, I. G., & Meredith, P. G. (1994). Non-universal
  scaling of fracture length and opening displacement. *Nature*, 367, 160–162.
  [doi:10.1038/367160a0](https://doi.org/10.1038/367160a0)
- <a id="ref-buck2006"></a>Buck, W. R., Einarsson, P., & Brandsdóttir, B. (2006). Tectonic
  stress and magma chamber size as controls on dike propagation: Constraints from the 1975–1984
  Krafla rifting episode. *Journal of Geophysical Research: Solid Earth*, 111, B12404.
  [doi:10.1029/2005JB003879](https://doi.org/10.1029/2005JB003879)
- <a id="ref-sigmundsson2015"></a>Sigmundsson, F., et al. (2015). Segmented lateral dyke growth
  in a rifting event at Bárðarbunga volcanic system, Iceland. *Nature*, 517, 191–195.
  [doi:10.1038/nature14111](https://doi.org/10.1038/nature14111)
- <a id="ref-maccaferri2016"></a>Maccaferri, F., E. Rivalta, & Y. Aoki (2016). On the mechanisms
  governing dike arrest: Insight from the 2000 Miyakejima dike injection. *Earth and Planetary
  Science Letters*, 434, 64–74. [doi:10.1016/j.epsl.2015.11.024](https://doi.org/10.1016/j.epsl.2015.11.024)
- <a id="ref-ueda2005"></a>Ueda, H., E. Fujita, M. Ukawa, E. Yamamoto, M. Irwan, & F. Kimata
  (2005). Magma intrusion and discharge process at the initial stage of the 2000 activity of
  Miyakejima, Central Japan, inferred from tilt and GPS data. *Geophysical Journal International*,
  161(3), 891–906. [doi:10.1111/j.1365-246X.2005.02602.x](https://doi.org/10.1111/j.1365-246X.2005.02602.x)
- <a id="ref-corti2023"></a>Corti, N., et al. (2023). Feeders vs arrested dikes: A case study from
  the Younger Stampar eruption in Iceland. *Journal of Volcanology and Geothermal Research*, 443,
  107914. [doi:10.1016/j.jvolgeores.2023.107914](https://doi.org/10.1016/j.jvolgeores.2023.107914)
- <a id="ref-konstantinou2024"></a>Konstantinou, K. I. (2024). Dike volume derived from seismicity
  as a gauge of fracture toughness and propagation dynamics. *Scientific Reports*, 14, 17593.
  [doi:10.1038/s41598-024-67724-0](https://doi.org/10.1038/s41598-024-67724-0)
- <a id="ref-geshi2020"></a>Geshi, N., J. Browning, & S. Kusumoto (2020). Magmatic overpressures,
  volatile exsolution and potential explosivity of fissure eruptions inferred via dike aspect ratios.
  *Scientific Reports*, 10, 9406. [doi:10.1038/s41598-020-66226-z](https://doi.org/10.1038/s41598-020-66226-z)

- <a id="ref-grandin2009"></a>Grandin, R., et al. (2009). September 2005 Manda Hararo-Dabbahu
  rifting event, Afar (Ethiopia): Constraints provided by geodetic data. *Journal of Geophysical
  Research: Solid Earth*, 114, B08404. [doi:10.1029/2008JB005843](https://doi.org/10.1029/2008JB005843)
- <a id="ref-grandin2010"></a>Grandin, R., A. Socquet, E. Jacques, N. Mazzoni, J.-B. de
  Chabalier, and G. C. P. King (2010). Sequence of rifting in Afar, Manda-Hararo rift, Ethiopia,
  2005-2009: Time-space evolution and interactions between dikes from interferometric synthetic
  aperture radar and static stress change modeling. *Journal of Geophysical Research: Solid Earth*,
  115, B10413. [doi:10.1029/2009JB000815](https://doi.org/10.1029/2009JB000815)
- <a id="ref-grandin2011"></a>Grandin, R., et al. (2011). Seismicity during lateral dike
  propagation: Insights from new data in the recent Manda Hararo-Dabbahu rifting episode (Afar,
  Ethiopia). *Geochemistry, Geophysics, Geosystems*, 12, Q0AB08.
  [doi:10.1029/2010GC003434](https://doi.org/10.1029/2010GC003434)
- <a id="ref-belachew2011"></a>Belachew, M., C. J. Ebinger, D. Coté, D. Keir, J. V. Rowland,
  J. O. S. Hammond, and A. Ayele (2011). Comparison of dike intrusions in an incipient
  seafloor-spreading segment in Afar, Ethiopia: Seismicity perspectives. *Journal of Geophysical
  Research: Solid Earth*, 116, B06405.
  [doi:10.1029/2010JB007908](https://doi.org/10.1029/2010JB007908)

- <a id="ref-bendick2006"></a>Bendick, R., S. McClusky, R. Bilham, L. Asfaw, and S. Klemperer (2006). Distributed Nubia–Somalia relative motion and dike intrusion in the Main Ethiopian Rift. *Geophysical Journal International*, 165(1), 303–310. [doi:10.1111/j.1365-246X.2006.02904.x](https://doi.org/10.1111/j.1365-246X.2006.02904.x)

- <a id="ref-kogan2012"></a>Kogan, L., S. Fisseha, R. Bendick, R. Reilinger, S. McClusky, R. King, and T. Solomon (2012). Lithospheric strength and strain localization in continental extension from observations of the East African Rift. *Journal of Geophysical Research: Solid Earth*, 117, B03402. [doi:10.1029/2011JB008516](https://doi.org/10.1029/2011JB008516)

- <a id="ref-simo1988"></a>Simo, J. C. (1988). A framework for finite strain elastoplasticity
  based on maximum plastic dissipation and the multiplicative decomposition: Part I. Continuum
  formulation. *Computer Methods in Applied Mechanics and Engineering*, 66(2), 199–219.
  [doi:10.1016/0045-7825(88)90104-1](https://doi.org/10.1016/0045-7825(88)90104-1)

- <a id="ref-allken2012"></a>Allken, V., Huismans, R. S., & Thieulot, C. (2012). Factors controlling the mode of rift interaction in brittle–ductile coupled systems: A 3D numerical study. *Geochemistry, Geophysics, Geosystems*, 13, Q05010. [doi:10.1029/2012GC004077](https://doi.org/10.1029/2012GC004077)
- <a id="ref-glerum2018"></a>Glerum, A., Thieulot, C., Fraters, M., Blom, C., & Spakman, W. (2018). Nonlinear viscoplasticity in ASPECT: Benchmarking and applications to subduction. *Solid Earth*, 9, 267–294. [doi:10.5194/se-9-267-2018](https://doi.org/10.5194/se-9-267-2018)

- <a id="ref-brace1980"></a>Brace, W. F., & Kohlstedt, D. L. (1980). Limits on lithospheric
  stress imposed by laboratory experiments. *Journal of Geophysical Research: Solid Earth*,
  85(B11), 6248–6252. [doi:10.1029/JB085iB11p06248](https://doi.org/10.1029/JB085iB11p06248)
- <a id="ref-kohlstedt1995"></a>Kohlstedt, D. L., Evans, B., & Mackwell, S. J. (1995). Strength
  of the lithosphere: Constraints imposed by laboratory experiments. *Journal of Geophysical
  Research: Solid Earth*, 100(B9), 17587–17602.
  [doi:10.1029/95JB01460](https://doi.org/10.1029/95JB01460)
- <a id="ref-hirth2003"></a>Hirth, G., & Kohlstedt, D. (2003). Rheology of the upper mantle and
  the mantle wedge: A view from the experimentalists. In *Inside the Subduction Factory* (pp.
  83–105). American Geophysical Union. [doi:10.1029/138GM06](https://doi.org/10.1029/138GM06)
- <a id="ref-byerlee1978"></a>Byerlee, J. D. (1978). Friction of rocks. *Pure and Applied
  Geophysics*, 116, 615–626. [doi:10.1007/BF00876528](https://doi.org/10.1007/BF00876528)
- <a id="ref-chen2016"></a>Chen, L., & Gerya, T. V. (2016). The role of lateral lithospheric
  strength heterogeneities in orogenic plateau growth: Insights from 3-D thermo-mechanical
  modeling. *Journal of Geophysical Research: Solid Earth*, 121, 3118–3138.
  [doi:10.1002/2016JB012872](https://doi.org/10.1002/2016JB012872)
- <a id="ref-wang2012"></a>Wang, Y. F., Zhang, J. F., Jin, Z. M., & Green, H. W., II (2012).
  Mafic granulite rheology: Implications for a weak continental lower crust. *Earth and Planetary
  Science Letters*, 353–354, 99–107. [doi:10.1016/j.epsl.2012.08.004](https://doi.org/10.1016/j.epsl.2012.08.004)
- <a id="ref-stamps2014"></a>Stamps, D. S., Flesch, L. M., Calais, E., & Ghosh, A. (2014).
  Current kinematics and dynamics of Africa and the East African Rift System. *Journal of
  Geophysical Research: Solid Earth*, 119(6), 5161–5186.
  [doi:10.1002/2013JB010717](https://doi.org/10.1002/2013JB010717)
- <a id="ref-rajaonarison2021"></a>Rajaonarison, T. A., et al. (2021). Role of lithospheric buoyancy
  forces in driving deformation in East Africa from 3D geodynamic modeling. *Geophysical Research
  Letters*, 48, e2020GL090483. [doi:10.1029/2020GL090483](https://doi.org/10.1029/2020GL090483)
- <a id="ref-duretz2025"></a>Duretz, T., et al. (2025). Lithospheric deformation with mechanical
  anisotropy: A numerical model and application to continental rifting. *Geochemistry, Geophysics,
  Geosystems*. [doi:10.1029/2025GC012409](https://doi.org/10.1029/2025GC012409)

- <a id="ref-brune2023"></a>Brune, S., Kolawole, F., Olive, J.-A., et al. (2023).
  Geodynamics of continental rift initiation and evolution. *Nature Reviews Earth & Environment*,
  4, 235–253. [doi:10.1038/s43017-023-00391-3](https://doi.org/10.1038/s43017-023-00391-3)
- <a id="ref-forsyth1975"></a>Forsyth, D. W., & Uyeda, S. (1975). On the relative importance
  of the driving forces of plate motion. *Geophysical Journal of the Royal Astronomical Society*,
  43(1), 163–200. [doi:10.1111/j.1365-246X.1975.tb00631.x](https://doi.org/10.1111/j.1365-246X.1975.tb00631.x)
- <a id="ref-li2023"></a>Li, Y., & Gurnis, M. (2023). A simple force balance model of subduction
  initiation. *Geophysical Journal International*, 232(1), 128–146.
  [doi:10.1093/gji/ggac332](https://doi.org/10.1093/gji/ggac332)
- <a id="ref-naliboff2020"></a>Naliboff, J. B., Glerum, A., Brune, S., Péron-Pinvidic, G., & Wrona, T.
  (2020). Development of 3-D Rift Heterogeneity Through Fault Network Evolution. *Geophysical
  Research Letters*, 47(13), e2019GL086611.
  [doi:10.1029/2019GL086611](https://doi.org/10.1029/2019GL086611)
- <a id="ref-kolawole2024"></a>Kolawole, F., & Ajala, R. (2024). Propagating rifts: the roles of
  crustal damage and ascending mantle fluids. *Solid Earth*, 15, 747–762.
  [doi:10.5194/se-15-747-2024](https://doi.org/10.5194/se-15-747-2024)
- <a id="ref-pagli2019"></a>Pagli, C., Yun, S.-H., Ebinger, C., Keir, D., & Wang, H. (2019).
  Strike-slip tectonics during rift linkage. *Geology*, 47(1), 31–34.
  [doi:10.1130/G45345.1](https://doi.org/10.1130/G45345.1)
- <a id="ref-audet2011"></a>Audet, P., & Bürgmann, R. (2011). Dominant role of tectonic
  inheritance in supercontinent cycles. *Nature Geoscience*, 4, 184–187.
  [doi:10.1038/ngeo1080](https://doi.org/10.1038/ngeo1080)
- <a id="ref-foley2008"></a>Foley, S. F. (2008). Rejuvenation and erosion of the cratonic
  lithosphere. *Nature Geoscience*, 1, 503–510.
  [doi:10.1038/ngeo261](https://doi.org/10.1038/ngeo261)
- <a id="ref-heron2016"></a>Heron, P. J., Pysklywec, R. N., & Stephenson, R. (2016).
  Lasting mantle scars lead to perennial plate tectonics. *Nature Communications*, 7,
  11834. [doi:10.1038/ncomms11834](https://doi.org/10.1038/ncomms11834)
- <a id="ref-sengor1978"></a>Şengör, A. M. C., & Burke, K. (1978). Relative timing of rifting and
  volcanism on Earth and its tectonic implications. *Geophysical Research Letters*, 5(6), 419–421.
  https://doi.org/10.1029/GL005i006p00419
- <a id="ref-merle2011"></a>Merle, O. (2011). A simple continental rift classification.
  *Tectonophysics*, 513(1–4), 88–95. https://doi.org/10.1016/j.tecto.2011.10.004
- <a id="ref-heuret2005"></a>Heuret, A., & Lallemand, S. (2005). Plate motions, slab dynamics and
  back-arc deformation. *Physics of the Earth and Planetary Interiors*, 149(1–2), 31–51.
  https://doi.org/10.1016/j.pepi.2004.08.022
- <a id="ref-brune2018"></a>Brune, S., Williams, S. E., & Müller, R. D. (2018). Oblique rifting: the
  rule, not the exception. *Solid Earth*, 9(5), 1187–1206. https://doi.org/10.5194/se-9-1187-2018
- <a id="ref-brune2012"></a>Brune, S., Popov, A. A., & Sobolev, S. V. (2012). Modeling suggests that
  oblique extension facilitates rifting and continental break-up. *Journal of Geophysical Research:
  Solid Earth*, 117, B08402. https://doi.org/10.1029/2011JB008860
- <a id="ref-buiter2014"></a>Buiter, S. J. H., & Torsvik, T. H. (2014). A review of Wilson Cycle plate
  margins: A role for mantle plumes in continental break-up along sutures? *Gondwana Research*,
  26(2), 627–653. https://doi.org/10.1016/j.gr.2014.02.007
- <a id="ref-koptev2015"></a>Koptev, A., Calais, E., Burov, E., Leroy, S., & Gerya, T.
  (2015). Dual continental rift systems generated by plume–lithosphere interaction.
  *Nature Geoscience*, 8, 388–392. [doi:10.1038/ngeo2401](https://doi.org/10.1038/ngeo2401)
- <a id="ref-lenardic2003"></a>Lenardic, A., Moresi, L.-N., & Mühlhaus, H. (2003).
  Longevity and stability of cratonic lithosphere: Insights from numerical simulations of
  coupled mantle convection and continental tectonics. *Journal of Geophysical Research:
  Solid Earth*, 108(B6), 2303.
  [doi:10.1029/2002JB001859](https://doi.org/10.1029/2002JB001859)
- <a id="ref-tommasi2001"></a>Tommasi, A., & Vauchez, A. (2001). Continental rifting
  parallel to ancient collisional belts: An effect of the mechanical anisotropy of the
  lithospheric mantle. *Earth and Planetary Science Letters*, 185, 199–210.
  [doi:10.1016/S0012-821X(00)00350-2](https://doi.org/10.1016/S0012-821X(00)00350-2)
- <a id="ref-vauchez1997"></a>Vauchez, A., Barruol, G., & Tommasi, A. (1997). Why do
  continents break-up parallel to ancient orogenic belts? *Terra Nova*, 9, 62–66.
  [doi:10.1111/j.1365-3121.1997.tb00003.x](https://doi.org/10.1111/j.1365-3121.1997.tb00003.x)
- <a id="ref-wilson1966"></a>Wilson, J. T. (1966). Did the Atlantic close and then
  re-open? *Nature*, 211, 676–681. [doi:10.1038/211676a0](https://doi.org/10.1038/211676a0)
