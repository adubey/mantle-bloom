# RFCs

An RFC proposes a change to the simulation model that is too large, too uncertain or too
tied to the science to start as a plain issue. It explains the problem, compares solutions
against the literature, works out the design to the level of units, knobs and source files,
and ends with criteria that say when the change is done. Once accepted, an RFC is
implemented through ordinary issues and PRs (see [AGENTS.md](../AGENTS.md)), each citing it.

Withdrawn RFCs are archived in [abandoned/](abandoned/).

## Index

| RFC | Title | Status |
|---|---|---|
| [0001](0001-merge-cap-craton-loss.md) | Plate merges must not destroy cratons | Accepted |
| [0002](abandoned/0002-craton-trench-attrition.md) | Cratons resist sinking: margin-dependent attrition and collision sinks | Withdrawn (owner decision) |
| [0003](abandoned/0003-rifting-around-cratons.md) | Rifts go around cratons | Withdrawn (superseded by 0009, 0010) |
| [0004](abandoned/0004-proto-cratons.md) | Proto-cratons: restarting craton formation | Withdrawn (superseded by 0009) |
| [0005](abandoned/0005-continental-recycling-balance.md) | Balance continental recycling at trenches | Withdrawn (owner decision) |
| [0006](0006-intra-oceanic-arcs.md) | Intra-oceanic arcs: new continent from the ocean | Draft |
| [0007](0007-mantle-plumes-and-plateaus.md) | Mantle plumes: oceanic plateaus, flood basalts and hotspot tracks | Accepted |
| [0008](0008-craton-collision-jamming.md) | Cratons jam collisions: braking and fusion | Accepted |
| [0009](0009-craton-mosaic.md) | Cratons first: continents built from cratonic cores, plates placed around them | Implemented |
| [0010](0010-rifts-follow-weak-lithosphere.md) | Rifts follow weak lithosphere | Withdrawn (superseded by 0018) |
| [0011](https://github.com/adubey/mantle-bloom/blob/claude/rfc-0011-contact-strength/rfc/0011-contact-strength.md) | Collisions are held by lithospheric strength | Draft |
| [0012](0012-physics-first-simulation.md) | Physics-first simulation | Implemented |
| [0014](abandoned/0014-lake-water-volume-and-freezing.md) | Lakes conserve their water: in-step fill-spill-merge, seasonal freezing and water-surface temperature (abandoned) | Withdrawn (owner decision; original G7 criterion unmet, G8 incomplete) |
| [0015](0015-frozen-water-in-physical-units.md) | Frozen water in physical units: glacier mass balance, ice flow and meltwater, freezing lakes and rivers, ocean ice and polar snow | Implemented (2026-11-27) |
| [0016](0016-effective-land-water-store.md) | Land water: a root-zone store, groundwater loss and exchange, and a river inventory | Accepted (revised 2026-12-09 to generalize the scope after #1208; revised 2026-11-27 after RFC 0015 was implemented; revised 2026-11-01 to bound G0 and G1 to liquid land water until RFC 0015 completes; revised 2026-11-01 to permit the interim ledger implementation while G0 remains blocked; revised 2026-10-31 after G0 full-precipitation ledger blocked) |
| [0018](0018-plates-split-along-weak-open-paths.md) | Plates split along weak paths that are pulling apart | Accepted (revised 2026-11-14: rift lines placed by whole-plate pull replace cell-by-cell damage bands after #894; revised 2026-11-14: damage bands replace the eigensolve candidate search after #848 and #876; gates are D0–D3. Earlier revision 2026-11-09) |
| [0019](abandoned/0019-conservative-atmospheric-moisture.md) | Conserve atmospheric moisture in diagnostic rain and transport | Withdrawn (superseded by 0022) |
| [0020](0020-ux-telemetry-and-experiments.md) | Logging & Experimentation | Draft |
| [0021](0021-plate-force-calibration.md) | Plates are driven by their slabs: correct and calibrate the plate forces and the rifting knobs together | Accepted, paused: requires revision (owner, 2026-11-22; see [#995](https://github.com/adubey/mantle-bloom/issues/995) and [#998](https://github.com/adubey/mantle-bloom/issues/998)) |
| [0022](0022-annual-climate-wind-and-lfpm.md) | Climatological Geostrophic-Ekman wind and Linear Feedback Precipitation Model | Accepted (revised 2026-11-30 for owner MVP acceptance of G3; revised 2026-11-30 for the G3 polar cohort criterion; revised 2026-11-30 after the G3 held-out evaluation; revised 2026-11-30 for the G3 mountain-transect scorecard; revised 2026-11-30 for the coarse two-solstice MVP; revised 2026-11-30 for HEALPix climate transport; revised 2026-11-30 for HEALPix G1; revised 2026-11-29 for Rust-first MVP plan and wind/solver fallbacks) |
| [0023](0023-slabs-and-persistent-boundaries.md) | Plates are pulled by slabs that exist: persistent boundaries, slab ribbons and slab-driven flow | Accepted (revised 2026-12-18 after #1180 G2 failure and #1261 unified boundaries; accepted 2026-12-06; [#1172](https://github.com/adubey/mantle-bloom/issues/1172)) |
| [0025](0025-planet-parameters.md) | Non-Earth planet parameters: size, atmosphere, water, star, wobble, moons, day and year | Accepted (2026-12-20; [#1283](https://github.com/adubey/mantle-bloom/issues/1283)) |


RFCs 0001–0007 come from one investigation: a 19.2 Gyr run (seed 456862899) that lost
almost all of its continental crust and all of its cratons. The run is used as a stress
test of the model's long-term behaviour, not as a calibration interval. Its generating
commit is unrecorded (first published at `d795a09`); it predates #358 and used a 200 Myr
split cooldown for most of its 10 Myr-step history. The current evidence is the #403
refresh on `2562f63`, with 5 Myr steps and the year-based 2 Myr cooldown; see
[`analysis/issue403/`](../analysis/issue403/README.md). Each RFC preserves the old figures
as historical evidence and identifies the new comparator.

The RFCs are numbered by how directly they act on that loss, not by priority. The
refreshed implementation order (subject to each RFC's acceptance and diagnosis gates):
1. 0001's merge-placement diagnosis and selected fix first. Frequent mergers make
   `delaminated_m3` a leading craton sink on the new baseline; #395 and #403 attribute
   that account to fusions.
2. 0009's gates. G1 (done, #426) found a mosaic inside today's plates doesn't give rifts a
   way around, so 0009 now generates cratons first and places plates around them. G3 (#472)
   initially selected RFC 0010's static minimum cut with a resistance fallback, but #480's
   routing diagnostics missed the per-seed target. RFC 0010's local-scale evidence phase is
   closed as Gate 3a in #487. Gate 3b (#699) now owns the plate-scale, geological-duration rift
   closure and evaluation; implementation issues follow those results. RFCs 0009 and 0010 replace 0003, whose cut steering
   couldn't avoid cratons (PR #418), and 0004.
3. 0006 and 0007, after separating their proposed production from existing elevation-driven
   continental resets ([#406](https://github.com/adubey/mantle-bloom/issues/406),
   [#407](https://github.com/adubey/mantle-bloom/issues/407)). They share `terranes.py`
   (docking, buoyant-crust tracers and ledger),
   which whichever lands first builds. RFC 0010's plume weakening also depends on 0007.

RFC 0002 (margin-dependent trench attrition) was withdrawn on 2026-12-24; its fault-conservation
fix is [#1312](https://github.com/adubey/mantle-bloom/issues/1312).

RFC 0005 (continental recycling balance at trenches) was withdrawn on 2026-12-25 on the owner's
decision; its open tracking/diagnosis issues ([#408](https://github.com/adubey/mantle-bloom/issues/408),
[#412](https://github.com/adubey/mantle-bloom/issues/412)) were closed as not planned.

RFC 0008 came later, from the same craton work. Its gate can run at any time. Its fusion
lands with or after 0001's merge placement, since it makes craton-bearing merges more
frequent.

RFC 0009 keeps RFC 0004's deferral of a collisional formation path to a future RFC on
mantle depletion.

RFCs 0009 and 0010 replace RFC 0003, whose cut steering couldn't avoid cratons (PR #418),
and RFC 0004. An offline probe ([`analysis/rfc0010/`](../analysis/rfc0010/README.md))
found that even a cut free to bend rarely misses a craton, because each continent's
interior is one craton. RFC 0009 reverses the generation order: cratonic cores first,
continents assembled around them with lasting weak belts, then plates placed around them.
G3 initially selected RFC 0010's min-cut with a resistance fallback, but the #480 1 Gyr
same-state routing diagnostics showed the min-cut did not reach its per-seed 50% target.
RFC 0010 was revised on 2026-10-31 to detect rift settings and route rifts around cratons,
replacing its force-and-damage route. Earlier, it was revised to reject a static whole-plate minimum cut and propose incremental,
damage-driven local cuts that may link into rift segments; see
[`analysis/issue480/`](../analysis/issue480/README.md).

RFC 0018 is accepted for diagnosis gates to replace the great-circle split choice. Its
2026-11-14 revisions propose rift strain stored in each cell. Each plate's forces place one rift
line across the section carrying the largest pull, along the cheapest path through the rock's
strength. A rift grows along the line from its weakest point, thins and softens it, and the plate
splits when the intact remainder fails (#894 showed that straining cells one by one follows the
weakest rock and spreads). This replaces the earlier graph cut, whose measured implementations and exact
shortcuts stayed far above the runtime gate (#848) and whose validity checks measured geometry rather than load (#876).
It draws on RFC 0010's failed minimum-cut, detected-route and damage work (#487, #699), and on
#770's finding that weaker pseudo-suture route cost alone did not reduce tiny breakups. RFC 0010 was withdrawn on 2026-12-04 on the owner's
decision, ahead of this RFC's gates settling; RFC 0018 owns the rift question now. Tracking issue: [#797](https://github.com/adubey/mantle-bloom/issues/797).

RFC 0021 corrects the plate-driving force forms #942 found misformed (ridge push from the water load only,
sunk-slab drag on all tangential motion, slab pull from an age-independent column, a speed-dependent
subduction gate), then calibrates those forces, RFC 0008's brake and RFC 0018's rift knobs together. It
depends on RFC 0018's rift-line method (#950) and moves its calibration. Tracking issue:
[#957](https://github.com/adubey/mantle-bloom/issues/957).

RFC 0022 proposes a Rust-first unified 4-season Geostrophic-Ekman surface wind solver coupled to a two-component
2D spherical finite-volume Linear Feedback Precipitation Model (LFPM) with tiered wind, solver, pattern, and
hydrology fallbacks, retiring `atmosphere_cfd.py`
from active runtime and superseding [RFC 0019](abandoned/0019-conservative-atmospheric-moisture.md) after its
G3 failure ([#898](https://github.com/adubey/mantle-bloom/issues/898),
[#1048](https://github.com/adubey/mantle-bloom/issues/1048),
[#1054](https://github.com/adubey/mantle-bloom/issues/1054)). RFC 0019 was withdrawn on
2026-11-29, on the project owner's decision, following RFC 0022's acceptance.

RFC 0023 gives the model's slabs a physical existence and wires them into plate forces and mantle convection. After
persistent boundaries and slab save tables landed ([#1174](https://github.com/adubey/mantle-bloom/issues/1174),
[#1261](https://github.com/adubey/mantle-bloom/issues/1261)) and standalone Phase 1 pull tuning failed Gate G2 under
static ×4 random flow ([#1180](https://github.com/adubey/mantle-bloom/issues/1180)), the 2026-12-18 revision stages the
remaining work in three steps: Stage 1 builds unconditional passive 3-D slabs (Gate S1a: one-sided ribbons with frozen
per-segment dips, persisted jam history, detachment, 660 km transfer, lower-mantle sinking/assimilation, and
configurable initial seeding for new worlds) and renders them in a depth-zoomable (`350–2,890 km`) cutaway side view
(Gate S1b); Stage 2 wires slabs into direct ribbon pull, slab-driven mantle convection, and optional ribbon arcs behind
independent knobs (Gates S2a & S2b); Stage 3 calibrates pull, convection, and initial seeding jointly with pass/fail
attribution controls (Gate S3) before enabling by default. It comes from the
[#1170](https://github.com/adubey/mantle-bloom/issues/1170) exploration, absorbs #1134, and is the slab-driven flow
alternative that RFC 0021 deferred.

## Writing and reviewing

Use [`start-rfc`](../.agents/skills/start-rfc/SKILL.md) to begin or advance an RFC
workstream, including acceptance, diagnosis gates, implementation issues, and their PRs. Use
[`continue-rfc`](../.agents/skills/continue-rfc/SKILL.md) to reconstruct the state, evidence
and worktree after a handoff, then return to the RFC workflow. Use
[`edit-rfc`](../.agents/skills/edit-rfc/SKILL.md) to split off an exploration and revision
when new evidence challenges an RFC, and to return the result to waiting sessions.
Use [`project-management`](../.agents/skills/project-management/SKILL.md) for project
board status transitions during RFC and issue work. [`rfc-authoring`](../.agents/skills/rfc-authoring/SKILL.md)
owns RFC content and numbering and defines its sections (problem, solutions, design,
provisional touchpoints, assumptions and uncertainty, acceptance and falsification criteria,
references), citation format, and source-checking procedure.
RFC proposals are reviewed with
[`rfc-review`](../.agents/skills/rfc-review/SKILL.md), and completed or withdrawn with
[`complete-rfc`](../.agents/skills/complete-rfc/SKILL.md).
`.agents/skills/rfc-authoring/check_citations.py` checks citations and DOIs.

## Lifecycle

1. **Draft:** opened as a PR that adds the RFC; revised in place as review comes in.
2. **Accepted:** the project owner accepts an RFC by merging its RFC PR. If it has already
   been merged while still marked Draft, only the project owner's explicit confirmation
   counts. Before gates or implementation, verify acceptance from GitHub or an explicit
   owner statement. If neither is clear, ask the project owner; a generic request to start
   work is not acceptance. Any agent may ask, but only the owner decides. Set the status to
   Accepted and create or update the tracking issue immediately, listing diagnosis gates
   and planned implementation steps. Run each gate next and record its result in the RFC.
   Every gate that runs a time-stepped simulation must state its step size and report its
   result at least one other step size (or state why not, e.g., when a fixed schedule is
   required or a second step size is not comparable).
   If evidence challenges an accepted RFC, revise it with
   [`edit-rfc`](../.agents/skills/edit-rfc/SKILL.md). It stays Accepted, and the owner's merge
   of the revision PR is their decision on the gate or criteria changes it sets out.
3. **Implemented:** implementation issues may be opened at acceptance when their scope is
   independent of diagnosis-gate results. If a gate determines the implementation approach
   or issue scope, wait for its result before opening those sub-issues. In either case,
   implementation does not begin until required gates pass. For new RFCs and future
   revisions (not retroactively for RFCs accepted before #1141), **MVS
   gates** are the required gates to begin MVS implementation behind clean seams, with tighter
   **refinement targets** tracked as follow-up issues. Each gate carries an iteration budget
   (default `3`); stepping down a fallback-ladder rung is pre-authorized only when written into
   the accepted RFC, and only the project owner may otherwise change or relax a gate. Each
   implementation issue has its own worktree and branch from `origin/main`; the RFC proposal
   worktree remains separate (see [`start-issue`](../.agents/skills/start-issue/SKILL.md)). An
   RFC with sub-issues may have multiple implementation PRs, one per issue. The status is
   updated when the last one lands and the acceptance criteria are met, with
   [`complete-rfc`](../.agents/skills/complete-rfc/SKILL.md). From then on the code and
   `docs/` are the source of truth, and the RFC stays as the record of why.
4. **Withdrawn:** the project stops pursuing it before it is implemented, because its
   falsification criteria were met, a later RFC supersedes it, or the project owner
   declines it. A draft or an accepted RFC can be withdrawn. It is kept, with "(withdrawn)"
   in its title and an Outcome section giving the reason, what landed and stays, and a link
   to any superseding RFC. Use [`complete-rfc`](../.agents/skills/complete-rfc/SKILL.md).
