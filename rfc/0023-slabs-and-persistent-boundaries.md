# RFC 0023: Plates are pulled by slabs that exist: persistent boundaries, slab ribbons and slab-driven flow

- **Status:** Accepted (revised 2027-01-01 to judge full stepping on a median over worlds; revised 2027-01-01 to record the held-out established-slab result; revised 2026-12-31 to stop gating on step length; revised 2026-12-31 after the #1172 trench-age diagnosis; revised 2026-12-18 after #1180 G2 failure and #1261 unified boundaries; accepted 2026-12-06)
- **Date:** 2026-12-06
- **Tracking issue:** #1172
- **Revisions:** dated entries, newest first, are in the [Revision note](#revision-note) near the end.
- **Related:** #1170 (the exploration this RFC comes from; its
  [Exploration summary](https://github.com/adubey/mantle-bloom/issues/1170) and
  [`analysis/issue1170/`](../analysis/issue1170/README.md)),
  #1134 (contact fronts; closed 2026-12-06 and absorbed as Phase 1a),
  #1261 (persistent boundaries unified unconditionally on `ContactFront`, merged 2026-12-18; [`analysis/issue1261/`](../analysis/issue1261/README.md)),
  #1180 (original Phase 1b/1c/G2 evidence that motivated the 2026-12-18 re-staging; [`analysis/rfc0023/g2-diagnosis-1180.md`](../analysis/rfc0023/g2-diagnosis-1180.md)),
  #995 and #998 (why RFC 0021 paused), #957 (RFC
  0021 tracking), #942 (force breakdown), #318, #315 and #320 (collision polarity and crust transfer), #177 (arc-budgeted
  margin retreat); RFCs [0021](abandoned/0021-plate-force-calibration.md) (plate forces; this RFC is its alternative C and supplies
  the slab memory its T2 lacked), [0008](0008-craton-collision-jamming.md) (contact brake),
  [0018](0018-plates-split-along-weak-open-paths.md) (rifting), [0006](0006-intra-oceanic-arcs.md) (intra-oceanic arcs),
  [0007](0007-mantle-plumes-and-plateaus.md) (plateaus and their docking)

## Problem

In the model, a slab is not a thing. It is a test repeated every step, and the test passes almost everywhere.

**Boundaries are rebuilt from scratch every step.** `torque.gather_boundary_force_inputs` gives each node its nearest
other-plate node, and every boundary quantity reads from that: closing rate, the subduction mask, the slab-pull direction
and the convergent, divergent and transform classes. Nothing about a boundary persists, except
`collision_polarity.CollisionFront` records for continent–continent fronts.

**Slab pull has no memory and no side.** `torque.slab_pull_force_n` pulls at every node of `subducting_boundary_mask`
this step, with the column's buoyancy times a fixed `SUBDUCTION_LSINK_M` = 250 km. A contact that closed for the first
time this step pulls as hard as a trench that has consumed ocean floor for 100 Myr. Where ocean meets ocean, both sides
pass the mask, so both plates pull at one contact. Oceanic cells overridden at the trench are deleted
(`quad_tectonics._retreat`), and their mantle lithosphere leaves the model; it is booked to a sink account
(`hm_ledger.record_sink_by_mask`, `"oceanic_and_deep_subduction"`) only when `World.debug_diagnostics` is on.

**The mantle flow has no source.** `mantle.py`'s convection centres are random, static and unrelated to any slab. #998
found that this flow is the only thing that starts plate motion (point 1: at t=0 slab pull and ridge push are exactly
zero, because no slab exists yet). It also found that flow geometry decides where trenches form (point 5: contacts
subduct 3–4 times as often where the flow converges). The only setting that reached Earth's plate speed and neighbour
coherence was static flow ×4 with the contact brake at 0.5, now the UI default, and #998 calls ×4 non-physical.

**Measured consequences** (#1170 P1, plates-only, 1 Myr steps, RFC 0018's 5 stage-1 seeds, medians over seeds at
50–200 Myr; `bin/debug/trench_persistence.py`):

| | `rifting-baseline` (code defaults) | `flow4-brake0.5` (UI default) | Earth |
|---|---|---|---|
| Pulling share of boundary, each interface counted once (estimate) | about 0.03–0.06 (high estimate 0.05–0.09) | about 0.26–0.31 (high estimate 0.45–0.53) | 0.197 |
| Pulling bins facing a pulling bin of the other plate | 0.76–0.84 | 0.81–0.83 | one side per subduction zone in PB2002 |
| Plate-area share on plates with <10% of perimeter pulled | 0.88–0.94 | 0.21–0.27 | 0.63 |
| Median per-site trench age at 150 / 200 Myr | 21 / 15 Myr | 29 / 37 Myr | of order 50 Myr (see below) |
| Pulling bins with consumption nearby in the last 10 Myr | 0.71–0.84 | 0.65–0.77 | (every Earth slab has consumed floor) |

- **Earth's shares** are from PB2002 [[Bird, 2003]](#ref-bird2003), computed in
  [`analysis/issue995/earth-boundary-shares.json`](../analysis/issue995/earth-boundary-shares.json), where each
  interface is counted once.
- **The model's pulling share** is put on the same convention, and the result is an estimate, not a bound.
  - P1 first reported 0.22–0.27 for the UI default, dividing by a band length that counts every interface from both
    sides. The corrected figures halve that band.
  - The low estimate removes the second side of two-sided contacts, using an unweighted bin count. The high estimate
    keeps it (#1170 README, §2).
  - G0's scorer replaces both with a length measured along each front.
- **The trench age** is an order-of-magnitude comparator, not a target. Nearly half of active subduction zones began
  in the Cenozoic [[Gurnis et al., 2004]](#ref-gurnis2004). That bounds a median onset only if zones form at a steady
  rate, and zones that have died are not counted. The per-site age was added after the preregistered track-birth metric
  saturated under `flow4-brake0.5`, and was not preregistered.
- **Data.** The raw `.npz` captures are local and not available for download. The compact results are
  [`trench-persistence.json`](../analysis/issue1170/trench-persistence.json) and
  [`contact-fronts.json`](../analysis/issue1170/contact-fronts.json).

The UI default pulls on more boundary than Earth, on almost every plate, and mostly from both sides of ocean–ocean
contacts. About 75% of plate area is on plates that pull along at least 10% of their perimeter, against 37% on Earth.
Its trenches last, so a trench that flickers is not the main defect. Something has to decide *where* subduction
concentrates, and in this model only the random flow does. The code-default forces barely pull at all.

**Boundaries can be objects** (#1170 P2 and P3, `bin/debug/contact_fronts.py`; seeds 591453549 and 1629738962).
- **Coverage and cost.** Paired segments built from the existing node pairing cover 95–100% of boundary-band nodes. The
  build costs 0.02–0.04 s per step at density 1, against a step of about 2.8 s.
- **Identity.** Tracked by node overlap, 93–100% of front nodes keep their identity each step for 150 Myr. A front's
  normal drifts a median of 0.4–3.6° per Myr.
- **Geometry alone changes little.** Front normals differ from the nearest-node direction by a median of 24–28°, but
  they leave the closing share almost unchanged (0.33 to 0.37). An angle-based transform test gives less transform than
  today's cutoff, which agrees with #995.

**Principles at stake** ([`docs/design-principles.md`](../docs/design-principles.md)):
- **#8, let each process follow its own physics.** A trench is a structure with a history, a length, one down-going
  side and a slab. Today it is a proximity test.
- **#6, account for material through every process.** Subducted lithosphere leaves the model at the trench.
- **#10, design for a planetary history.** A world starts with no slabs and no slab history, so its first tens of Myr
  are driven by the random flow alone.

## Terms used in this RFC

- **Plate boundary, trench.** A boundary is where two plates meet. At a trench one plate goes down under the other.
- **Slab.** The part of the down-going plate that has gone under.
- **Front.** A chunk of boundary about 1,250 km long that the model keeps track of from step to step, so that it can
  remember things. Its two sides are the two plates.
- **Band node.** A model point close enough to a boundary to feel it.
- **Consumption and convergence.** Consumption is ocean floor actually removed at a trench. Convergence is how fast
  two plates close, whether or not anything is removed.
- **`C`.** How far a front's slab has been consumed, as a length: the consumed area divided by the front's length.
  Ocean floor 100 km deep-equivalent along a front gives `C` = 100 km.
- **`L_sink` (250 km) and `L̄_ribbon`.** `L_sink` is the reference sink length (`SUBDUCTION_LSINK_M`, 250 km), which sets
  the default pull depth `z_pull = L_sink × sin 58° = 212 km`. `L̄_ribbon` is the step-mean equivalent slab length
  (`Σ Δz_k / sin 58°`, capped at `z_pull / sin 58°`) integrated over one step for Stage 2a pull and drag.
- **Attached side.** The plate whose slab hangs from it. It is the one side of a front that pulls.
- **Ribbon.** The record of ocean floor that went down at a trench, kept as slices, one per million years.
- **Inventory.** Slab no longer attached to a plate: detached, deeper than 660 km, or removed where no front
  was. It sinks slowly and, from Stage 2b, drives mantle flow.
- **Opening balance.** The slab volume a world already holds when it is created.
- **Pull depth (212 km).** Slab above this depth pulls its plate directly. See the figure below.
- **Detachment and jam.** A jam is a continent arriving at a trench and stopping it. Detachment is the slab breaking
  off its plate.
- **Trench system.** Neighbouring fronts of the same plate pair, treated together when choosing initial slabs.
- **Saturation.** A step in which Stage 2b's flow cap had to scale the slab-driven flow down.

## Proposed solutions

### What happens in nature

The figure below is a side view of one trench. Most of the terms used later (ribbon, dips, pull depth, arc, detachment,
inventory) are marked on it.

![A side view of a trench: an ocean plate bends down under a continental plate as a ribbon of one-million-year slices, with the volcanic arc, the 212 km pull depth, a possible detachment, the 660 km boundary and the inventory below it.](figures/0023-trench-cross-section.svg)

- **Slabs drive the plates.**
  - Observed plate motions are best predicted if slabs in the upper mantle are attached to their plates and generate
    slab pull forces that account for about half of the total driving force on plates. Slabs in the lower mantle are
    supported by viscous mantle forces and drive plates through slab suction, the basal traction of the flow they excite
    [[Conrad & Lithgow-Bertelloni, 2002]](#ref-conrad2002).
  - A model of mantle density built largely from subduction history attributes the main plate-driving forces to
    subducted slabs (more than 90%), with lithospheric effects under 10%. Under whole-mantle convection, most of the slab
    buoyancy is in the lower mantle [[Lithgow-Bertelloni & Richards, 1998]](#ref-lithgowbertelloni1998).
  - **The two are not in conflict.** The 90% counts all slab buoyancy, attached and sunk, against other driving
    forces. The half splits slab forces by how they reach the plate: pulling through an attached slab, or acting as
    suction through the flow. This RFC uses both as motivation, not as targets.
  - Plates attached to slabs move fastest [[Forsyth & Uyeda, 1975]](#ref-forsyth1975); [[Conrad &
    Lithgow-Bertelloni, 2004]](#ref-conrad2004).
- **A new trench must be forced before it sustains itself** [[Gurnis et al., 2004]](#ref-gurnis2004).
  - In 2-D models of incipient subduction, the resisting force grows rapidly as the plate begins bending. It peaks at a
    value that depends on plate thickness, typically 2–3×10¹² N/m for cases that become self-sustaining.
  - A self-sustaining subduction zone does not form from a homogeneous plate.
  - At a fracture zone, the older plate must be underthrust by about 100–150 km before the system changes from forced
    to self-sustaining.
  - Cumulative convergence, not the rate of convergence, is the dominant control on the force balance.
  - Nearly half of all active subduction zones began during the Cenozoic.
- **Slab geometry depends on the overriding plate, not on the age of the floor going down**
  [[Lallemand et al., 2005]](#ref-lallemand2005), from 159 transects that exclude ridge, plateau and seamount subduction:
  - Slab dip correlates with the overriding plate's absolute motion. The correlation is stronger where the slab lies on
    or crosses the 670 km discontinuity.
  - Slabs dip about 20° more steeply beneath oceanic overriding plates than beneath continental ones, and about 10° more
    near slab edges.
  - Dip does not correlate with the age of the subducting plate at the trench, its thermal regime, the convergence
    rate, the magnitude of slab pull or the subduction polarity.
  - Back-arc spreading occurs where the deep dip (below 125 km) exceeds 50°, and back-arc shortening only where it is
    under 30°.
- **Arc depth.** Across 839 volcanic centres, the depth to the slab top beneath the arc varies by tens of km between
  arc segments. That depth correlates only weakly with slab dip (r = 0.54 over 45 segments with depths corrected for hypocentral error, 0.38 without), and some arcs move without
  any change in slab geometry [[Syracuse & Abers, 2006]](#ref-syracuse2006).
- **Flat slabs.**
  - **Where and why.** Flat subduction occurs at about 10% of modern convergent margins. It is caused mainly by the
    buoyancy of thickened oceanic crust, at subducting oceanic plateaus. Along the Andes, seismic energy release 250–800 km
    from the trench is 3–5 times larger above flat segments than above steep ones [[Gutscher et al., 2000]](#ref-gutscher2000).
  - **Laramide.** Liu et al. tie the Laramide orogeny to the Shatsky Rise conjugate plateau passing under North America.
    Uplift followed the plateau's eclogitization and removal, not its arrival [[Liu et al., 2010]](#ref-liu2010).
  - **The arc.** On Earth, the volcanic arc shuts off above a flat slab, because no hot mantle wedge is left between
    slab and plate [[Gutscher et al., 2000]](#ref-gutscher2000). This RFC follows that behaviour on the owner's decision
    of 2026-12-06; the flat-slab volcanic gap literature was verified in #1175 (PR #1177), alongside the Lallemand et al.
    (2005) §4.4 shallow-dip medians (`42.5 ± 9.5°` oceanic, `27.5 ± 8.5°` continental).
- **Slabs detach, sink and are eventually assimilated.**
  - In 3-D collision models, old, strong slabs break off 20–25 Myr after continental collision begins, and young or
    weak slabs about 10 Myr after. The tear then migrates along strike, at 100–150 mm/yr for old slabs and up to
    800 mm/yr for young ones. Slab strength matters more than buoyancy [[van Hunen & Allen, 2011]](#ref-vanhunen2011).
  - Lower-mantle slab remnants sink at 12 ± 3 mm/yr on average [[van der Meer et al., 2010]](#ref-vandermeer2010).
  - At the top of the lower mantle they sink at 10–40 mm/yr, slowing to 10–15 mm/yr down to about 1,600–1,700 km. No
    long-term (over 60 Myr) stagnation is seen, and remnants eventually reach the core–mantle boundary
    [[van der Meer et al., 2018]](#ref-vandermeer2018). The method has been criticised as qualitative, so these rates
    are used here as an order of magnitude.

### Alternatives

**A. Calibrate today's forces (RFC 0021 as written).** This keeps the per-step subduction test and the random flow.
#995 found that its T2 cannot separate slab-attached plates from the others in this model, and #998 found that only a
non-physical flow amplitude reaches Earth's coherence. RFC 0021 was withdrawn. A does not address where
subduction concentrates.

**B. Persistent boundaries only (#1134 as filed).** This gives boundaries identity and geometry and changes the
consumers to read them. It is cheap and buildable. Alone it does not change what pulls: P2 found almost the same
closing share, and P1 found the UI default's trenches already last.

**C. Fully layered lithosphere.** This allows more than one plate column at a location, so a slab is real stacked
material. It is the most physical option, but every per-node field, ledger and renderer assumes one surface plate per
location. It is out of scope unless the slab ribbons below prove insufficient.

**D. Physical slabs first (with zoomable cutaway visualization), then coupled force and convection calibration (recommended, revised 2026-12-18).**
- **Stage 0 (landed on `main`).**
  - G0 (`#1173`, PR #1183): held-out seed freeze, `bin/debug/slab_scorer.py`, and pre-#1261 baseline.
  - Phase 1a + G1 (`#1174`, PR #1178) and unified boundaries (`#1261`, PR #1266 / PR #1269): `ContactFront` runs
    unconditionally on every world with unified `CollisionPolarity`, non-slab-pull boundary consumers read front
    geometry, and `SlabRibbon`, `SlabInventory` and `SlabLedger` are defined with a fixed `.bloom` v5 save schema.
  - Phase 1d (`#1175`, PR #1177): fading regional warm-up utilities in `mantle.py` and Phase 2 literature verification.
- **Stage 1 (the MVS — passive physical slabs + zoomable cutaway).**
  - Run one-sided slab recording, 3-D ribbon geometry (shallow/deep dips and flat slabs), detachment (continental jam
    and trench death), transfer below 660 km into `SlabInventory`, and lower-mantle sinking + assimilation to 2,890 km
    unconditionally on every world, **without changing plate forces yet**.
  - Seed initial slabs at world generation using a configurable `f_seed` (final seeding density decided in Stages 2–3).
  - Make the cutaway side view (`cross_section.py`, `MantleCrossSection.tsx`) **zoomable in depth** from the existing
    350 km lithosphere slice out to the 2,890 km core–mantle boundary, and draw both attached dipping ribbons and
    detached lower-mantle slab remnants in it.
- **Stage 2 (wire physical slabs into plate forces, mantle convection and arcs, behind explicit knobs).**
  - **2a:** Compute one-sided slab pull and drag directly from each attached ribbon's submerged weight and vertical
    extent (`z ≤ z_pull`), with attached-side jam/terrane couplings, replacing the provisional Phase 1b `C / L_sink`
    proxy.
  - **2b:** Drive mantle flow from `SlabInventory` and attached ribbons (configurable via `slab_attached_flow` and
    blended smoothly with `mantle_flow_multiplier` from ×4 random down to ×1 or 0 slab-only flow).
  - **2c (optional, separately gated):** Move `continental_arc_band` onto each ribbon's 110 km depth line, with
    flat-slab arc shutoff.
- **Stage 3 (joint parameter exploration & coupled calibration).**
  - With real 3-D slabs visible in the cutaway and wired to both plate pull and mantle convection, calibrate the coupled
    parameters together (pull strength/`z_pull`, slab suction `k_suction`/depth law, background flow weight, initial
    seeding density `f_seed`, and resistance), then adopt the passing settings as the default for new worlds.

Each stage ships cleanly behind its own invariants and gate.

**Recommendation: D.** The original 2026-12-06 plan attempted to pass G2's subduction-concentration gate with Phase 1's
slab-pull proxy alone while static ×4 random mantle flow remained active underneath. In #1180 (PR #1196,
[`analysis/rfc0023/g2-diagnosis-1180.md`](../analysis/rfc0023/g2-diagnosis-1180.md)), three gate iterations (RFC knob
sweeps plus both pre-authorized Phase 1 fallback rungs) and three post-budget MVP repairs all left pulling share `S1`
stuck near `~0.44–0.47` and failed Gate G2. Specifically, on the 10-seed default A4 ladder
(`analysis/rfc0023/g2-10seed-evaluation.json`), `memory_does_not_concentrate` was `false` (`ΔS2` reached `+0.105 / +0.176 / +0.132`),
while `memory_adds_nothing_beyond_one_sided` and `initial_slabs_dont_survive` both fired (`true`); changing `A1m -> A1`
(onset side, removing the closing-speed gate, and adding attachment couplings under ×4 flow) moved 200 Myr `S1` from
`0.307` to `0.480` and `S2` from `0.562` down to `0.397`. `memory_does_not_concentrate` fired only in the post-budget
combo MVP (`g2-mvp-combo-evaluation.json`). On 2026-12-17/18 the owner decided to pause standalone Phase 1b tuning,
complete persistent boundaries as first-class objects first (#1261), and build and draw physical slabs in a zoomable
cutaway view first (Stage 1, split into S1a passive slabs and S1b cutaway), wire them cleanly into plate pull and
mantle convection (Stage 2), and calibrate both couplings — including flow amplitude vs. flow geometry and one-sided vs.
memory attribution — jointly once both exist (Stage 3). Earlier 2026-12-06 owner decisions stand: start new worlds with
initial slabs (density tunable in Stage 3; pre-Stage-1 loaded saves stay unseeded), keep ribbon data in saves, follow
Earth's flat-slab arc behaviour, assign initial slabs at random in premade and painted worlds, split attached-slab
weight between pull and flow by default (`pull_only` kept as a setting), keep only slab above 660 km in the initial
ribbon, and do not model polarity flips.

## Design

### Order within a step

`world.step_world_progress` runs the motion solve before the collision-polarity prepass, and the deform pass after it.
Persistent `ContactFront` construction, matching, and topology re-homing already run unconditionally on every world
(#1261). Stage 1 adds unconditional passive slab recording, ribbon geometry, detachment, and lower-mantle sinking in
that same order without altering plate forces; Stage 2 wires the slab state into the motion solve (`slab_pull_enabled`)
and mantle flow (`slab_flow_enabled`):

![Five boxes in a row: motion solve, prepass, deform, commit, topology, each with what it reads and writes, and a return arrow showing that decisions at commit act from the next step.](figures/0023-step-order.svg)

1. **Flow snapshot & motion solve** (`torque.shift_plates_quasistatic`, given the step length).
   - **Stage 1 (passive):** The motion solve keeps today's force and flow paths unchanged so Stage 1 is bit-identical
     for authoritative plate dynamics.
   - **Stage 2b (slab flow):** When `slab_flow_enabled` is on, the slab-driven mantle flow snapshot is built once at
     the start of the step on the 3,072-point HEALPix grid from `slab_inventory` and attached ribbons as committed at
     the end of the previous step. Every reader in the step reads that snapshot.
   - **Stage 2a (ribbon pull):** When `slab_pull_enabled` is on, each band node reads its `ContactFront`'s attached
     side and step-mean ribbon pull/drag values (`L̄_ribbon`, integrated over `dt ≤ 2 Myr` from the state committed at
     the end of the previous step, storing derived per-step scratch cleared at step end in `npz_save._DERIVED_SCRATCH`
     and `persistence._drop_derived_caches`).
   - **Everything else is frozen.** Clocks, attachment, ribbons, dips, and `C` are not changed during the solve.
2. **Prepass** (`collision_polarity.observe_contacts`). Plates have moved and none has deformed. Fronts are rebuilt
   from the moved geometry and matched to the stored ones (unconditional since #1261). Geometry (normal, length, class)
   is updated. Slab state is carried by identity (overlap-weighted on splits), not grown.
   - **Polarity evidence.** The prepass records slab and arc polarity evidence. When `slab_couplings_enabled` is on, slab
     evidence reads the front's attached side; arc evidence keeps today's band until Stage 2c switches it to the
     ribbon's arc band (gated by Gate S2b).
3. **Deform** (`_retreat` inside each plate's `deform()`). Each cell that goes down the trench is attributed to the
   front side it went down at, using the `subducted = removed & ~donors` mask that `record_sink_by_mask` books. Terrane
   donors, docked plateau patches and suture donors are therefore excluded.
   - **Oceanic-coded cells** add their area to that side's consumption tally, and their volume and entry data to its
     ribbon tally.
   - **Continental cells** (#177 margins, or a continent following its slab) add their mantle lithosphere to the
     inventory, at their spatial location at the surface. They add nothing to `C` or the ribbon, so a ribbon holds ocean
     floor only and every load in it is positive.
   - **A cell with no front side** within the match distance (an interior carve, or a band node no front covers) goes
     to spatially binned `unfronted` tallies (binned per HEALPix `nside = 16` cell before booking to `slab_inventory`,
     not averaged globally).
4. **Commit** (`collision_polarity.finish_deform_pass`, given the step length). Runs unconditionally in Stage 1: the
   step's tallies grow `C`, ribbons, and `slab_inventory` under the one-sided attachment rule, updating `slab_ledger`.
   New ribbon segments freeze their entry shallow dip (`δ_s`) and entry `down_dip_length_m` at commit; segments crossing
   125 km freeze their deep dip (`δ_d`) from the overriding plate and that step's solve velocity (never retroactively
   re-dipping already-buried segments). Clocks advance with every timestamp stamped at step end (`t₀ + dt`), detachment
   (`T_break(a)` / `T_dead`) and 660 km transfer move segments to `slab_inventory` at each segment's actual 3-D
   surface projection and depth, and lower-mantle sinking + assimilation advance inventory parcels over `dt`. Thresholds
   crossed here take effect from the next motion solve.
5. **Topology.** Inside `merge_split.apply_topology_changes`, `collision_polarity.rehome_pre_merge` and
   `collision_polarity.rehome_pre_split` re-home fronts and ribbons for merges, removals, and defragmentation before
   `rift_damage.damage_pass`, and `collision_polarity.end_topology` re-homes them for splits (detaching retired or
   opposite-side ribbons at each segment's actual 3-D position and depth *before* parent geometry is discarded). Both
   happen before the gap fill, which doesn't change plate ids.

So forces in Stage 2 read the slab as it was at the end of the step before: a one-step lag, accepted, and pinned by unit
tests (for pull, dip, detachment, and flow snapshot). Thresholds also act a step late, never partway through one. The
rift-line load (`rift_damage.force_inputs`) reads the solve's cached ribbon pull/drag values (with matching
front-normalized drag lengths) when `slab_pull_enabled` is on. Callers outside a step (renders, `cross_section`,
generation's read-only solves) read the committed ribbons and inventory directly. Fronts use their own KD-trees, not
`BoundarySearchCache`, so building them cannot change cache reuse in the force or deform passes.

### Stage 0 (landed): persistent contact fronts (#1174, #1261)

![A boundary between two plates cut into four fronts, each with its attached side, and the same fronts matched after the plates move.](figures/0023-front-chunking.svg)

**What a front is.** A `ContactFront` (landed in #1174, unified in #1261) is one paired segment of boundary between two
plates. Stage A (#1261) unified `CollisionPolarity` directly onto `ContactFront.polarity` (backfilled on v5 saves);
Stage 1a extends `ContactFront` and `SlabRibbon` with explicit v5-backfilled geometry and jam-history fields (see Saves)
so save/reload is bit-identical. It holds:
- an id, and both plate ids, with side A the lower plate id, so the normal's sign is reproducible;
- each side's band nodes in that plate's local frame, as two point arrays (`side_a_points`, `side_b_points`);
- a unit normal from side A to side B, and a length in m, counted once for the interface;
- its contact age (years since the pair first touched here), and its class (convergent, divergent or transform, from
  relative motion along the normal);
- the **attached side** (A, B or none), and for each side:
  - the consumed length `C` (m);
  - the onset time, the last consumption time, and whether the side descends from an initial slab;
  - the last step's consumption rate (m/yr);
  - step-scoped solve scratch (`l_bar_solve_*`, cleared at step end);
- jam history (`jam_clock_years`, plus Stage 1a `jam_break_age_years` and `last_jam_years` so interrupted jams survive
  save/reload), and an inactive-since time for a front not matched this step.

**Construction** (as prototyped in #1170 P2), in the prepass, which already holds every plate's boundary search:
1. For each plate pair, link both sides' band nodes (within `reach_rad`) that lie within 2.5 node spacings of each
   other into stretches.
2. Cut each stretch into buckets about 1,250 km long along its principal axis. The length is physical, so a finer grid
   does not double the number of fronts. P2 used 10 spacings, which is 1,250 km at density 1.
3. Split each bucket into connected components. A U-shaped or closed boundary then cannot fold its two walls into one
   chunk. This is a deliberate change from P2, which formed stretches first and bucketed them after. It should not be
   simplified back.
4. Give each chunk a tangent by PCA in the tangent plane, and a normal pointing from side A to side B.
5. Leave out a chunk whose spread has no clear direction (principal-to-secondary ratio under 1.2).

**Identity.** Matching is done in each plate's own frame, against stored fronts of the same plate pair. A stored
front's nodes, carried into this step by each plate's own rotation, count as overlapping a new chunk's node when they lie
within the match distance. The overlap is summed over both sides.
- **Match distance.** The larger of 1.5 node spacings and the retreat distance `_retreat` allows that plate this step
  (each plate's own `distances[plate_id]`, not a global maximum), capped below half a chunk length (625 km) so a fast
  plate on a long step cannot match across to the next chunk. A trench retreating at 10 cm/yr over a 2 Myr step
  (200 km) still matches.
- **Inheritance.** A chunk inherits from its largest overlapping parent when its total matched share, over all parents,
  is at least 0.5 and that parent's share is at least 0.35. Other parents with overlap merge into it. A trench whose
  buckets shift by one along its length therefore keeps its identity, instead of losing it at a 50/50 split.
- **Two chunks claiming one front (updated in Stage 1a).** The larger overlap keeps the id. Ribbon volume, area, and
  load are divided across claiming chunks **in proportion to each chunk's matched overlap count/length with the parent**
  (not by full destination chunk length, which would displace 50% of a ribbon onto an unseeded neighbour overlapping
  by 5%). Only chunks whose parent-overlap share meets the inheritance threshold (`≥ 0.35`, or receiving `≥ 25%` of the
  parent's attached overlap) inherit attachment and `C`; a tiny edge overlap (`< 0.35`) does not spread attachment
  without consumption (its minor share detaches to `slab_inventory` or remains on the primary claimant). Ribbon volume
  is divided, never copied.
- **Fronts merging.** The merged front takes the attached side, onset, and lineage (descent from an initial slab) of
  its longest attached part (note: initial-slab merge-lineage persistence is evaluated in Stage 1a/3 alongside #1180's
  finding that re-bucketing transferred `initial_slab_*` onto longer unseeded chunks; scoring lineage stays frozen and
  independent of any tuned merge rule), the length-weighted mean `C` of the parts attached on that same side, and their
  ribbons coalesced by entry window (below).
  - **Opposite sides.** A part attached on the other side has its ribbon detached to the inventory **at each segment's
    actual 3-D surface projection and depth** before parent geometry is discarded, and its `C` dropped. One plate's slab
    therefore never pulls the other plate.
  - **Onset from the longest part, not the earliest.** Otherwise one old part would make every merged front look old,
    which is the saturation P1's track-birth metric showed.
- **Unmatched fronts.** A stored front not matched this step stays, inactive and not pulling, for `T_dead`, and can be
  matched again within that time. The #1170 prototype forgot such fronts at once. Its jam clock does not suspend
  `T_dead`. When it expires, the front is retired and its ribbon detaches to the inventory at its last known position,
  carried by its plate's rotation.

**Topology** (`merge_split`'s lineage, as for `CollisionFront`):
- **A plate splits across a front's side.** That side's points go to whichever child holds them. If both children hold
  some, the front splits as above.
- **The two plates merge.** The front becomes interior. It is retired, and its ribbon detaches.
- **A side's plate is removed** (consumed or defunct). The front is retired, and its ribbon detaches.

**Contested nodes and plates with no neighbour.** A node with no neighbour within reach belongs to no front. A contested
node (inside a neighbour's polygon) joins the front of its nearest band node. The contested test itself is unchanged.

### Stage 1 (MVS): physical slabs, initial seeding, sinking and zoomable cutaway (passive)

Stage 1 puts real, conserved 3-D slabs into every world and renders them in a depth-zoomable cutaway side view **without
changing plate forces or mantle flow yet**. It ships behind two sequential gates so conserved slab mechanics never block
on UI rendering: **Gate S1a** (passive 3-D ribbons, initial seeding, detachment, and lower-mantle sinking) and **Gate
S1b** (zoomable cutaway rendering).

#### 1a: one-sided consumption tracking, ribbons, geometry, detachment and sinking

**Why consumption, not convergence.** The slab record counts plate that has actually gone down, from the oceanic cells
`_retreat` removes. It does not count closing motion `v_n × dt`.
- **What convergence would get wrong.** Closing motion keeps accumulating where nothing is consumed: at a contact
  jammed by continental crust, where #177's arc budget caps a margin's retreat, and against a craton edge. That would
  grow a slab that does not exist, which is the defect P1 measured: 16–35% of pulling bins had no consumption nearby.
- **What consumption gives.** Every subducted oceanic cell has one owner in `SlabRibbon` or `SlabInventory`.
- **Its cost: grain.** Consumption arrives in whole cells. At density 1 a cell is 125 km across, so a 1,250 km front
  that loses one cell gains 12.5 km of `C`.
- **Its cost: the cell cap.** `_retreat` peels at most `max_cells` per plate per step (400 cells / 6.25 M km² at
  density 1; 800 cells / 3.1 M km² at density 4). Where it binds on fast plates and long steps, `C` errs short: the
  model sees a younger slab than the kinematics imply, never one that isn't there.

**One attached side per front (unconditional in Stage 1).**
- **`C` in units.** `C_X(t + dt) = C_X(t) + ΔA_X / L_front`. `ΔA_X` is the oceanic-coded area `_retreat` removed at side X
  this step, and `L_front` is the front's length (m, each interface counted once) as built in this step's prepass. `C` is
  a stored cumulative consumption length used for diagnostics and optional Stage 3 initiation resistance (`L_init`); Stage
  2a pull reads the ribbon's stored down-dip geometry directly.
- **Onset.** The first side to consume plate becomes the attached side. This is decided at commit, from the step's
  tallies once the whole deform pass is done: the side with more consumed area. A tie is broken by the older floor
  (RFC 0021's B.4b rule), then by the lower plate id. It does not depend on the order plates deform in, which is
  shuffled. A seeded front starts attached on its down-going side (1b).
- **The other side.** It can still lose cells, as at an ocean–ocean contact where both plates lose floor. Their volume
  goes to `slab_inventory` at their spatial location (surface depth), as slab with its entry data, not to a second
  ribbon. That side adds nothing to `C` and gets no second slab in the cutaway.
- **Flips are not modelled** (owner's decision, 2026-12-06). While the old trench is attached, the other side's
  consumption goes to the inventory; once the attached side has been silent for `T_dead` (10 Myr) with no jam clock
  running, the front dies and its ribbon detaches; subsequent consumption starts a new attachment with `C` = 0 and an
  empty ribbon. Stage 3 reports the share of consumed area on non-attached sides; if cumulative non-attached consumption
  exceeds `35%` in Stage 3, the owner revisits whether polarity flips should be modelled.

**The ribbon.** Each attached front side owns a ribbon: a down-dip list of segments in `World.slab_ribbons` (extending
the v5 flat-array table landed in #1174 with explicit backfilled geometry columns; see Saves).
- **Entry windows.** Segments are binned by entry time in 1 Myr windows, spreading a step's removals across overlapping
  windows in proportion to time so a 5 Myr step fills the same windows as five 1 Myr steps under steady consumption.
- **What each segment holds (v5 table, extended in Stage 1a):**
  - existing #1174 columns: `front_id`, `window`, `volume_m3` (`Hm × area`), `area_m2`, `age_years` (area-weighted floor
    age at entry, NaN undated), `load_n` (`W_k = g (ρ_m − ρ_a) Hm × area`, age-cooled `Hm` where `age_force_column` is
    on; `W_k ≥ 0`), `plateau_crust_m`, and `arc_crust_m`;
  - new Stage 1a columns (backfilled cleanly on pre-Stage-1 saves): `down_dip_length_m` (frozen at entry as
    `ΔA / L_front` so later front length drift never retroactively rescales buried slab depth), `dip_shallow_rad` (frozen
    at entry from overriding crust type), and `dip_deep_rad` (NaN above 125 km, frozen once the segment's top passes
    125 km).
- **Geometry walk & coalescing.** Volume, area, and load are conserved and additive. Walking from the youngest segment
  downward accumulates depth `z` and horizontal run `x` into the upper plate using each segment's own frozen
  `down_dip_length_m` and frozen dip (`δ_flat` when flat, else `dip_shallow_rad` above 125 km and `dip_deep_rad` below
  125 km). When fronts merge, same-window segments coalesce by summing `volume_m3`, `area_m2`, and `load_n` and taking
  the area-weighted mean of `down_dip_length_m` and frozen dips so two equal fronts merging do not double slab depth.
- **Dip (frozen per segment, never retroactively re-dipped):**
  - `δ_s` governs a segment above 125 km and `δ_d` governs it below 125 km. Because Lallemand et al.'s dip–velocity
    correlation is a cross-sectional tendency over mature transects rather than an instantaneous whole-slab swivel, a
    segment's `dip_shallow_rad` freezes at entry and its `dip_deep_rad` freezes once the segment crosses 125 km. A later
    velocity fluctuation or overriding-crust flip therefore cannot swing already-buried slab or ratchet segments one-way
    across 660 km.
  - **Rung 1, deep:** `δ_d = 58° + 10° × u + k_v × v_up`, clamped to [10°, 80°]. `u` is +1 under an oceanic overriding
    plate and −1 under a continental one (Lallemand et al.'s 20° difference). `v_up` is the overriding plate's absolute
    trench-normal velocity in cm/yr, positive away from the trench. `k_v` starts at 0 °/(cm/yr), sensitivity 0–3;
  - **Rung 1, shallow:** 42.5° under an oceanic overriding plate and 27.5° under a continental one, clamped to
    [10°, `δ_d`] (Lallemand et al. §4.4 medians verified in #1175: 42.5 ± 9.5° oceanic, 27.5 ± 8.5° continental);
  - **Rung 2:** fixed dips of 58° and 32°;
  - floor age does not set dip, because Lallemand et al. find no correlation with it.
- **Flat slab.** A segment whose subducted cells carried more than `h_flat` (design choice: 3 km area-weighted mean) of
  plateau or arc crust lies at `δ_flat` (design choice: 10°). Docked patches never enter a ribbon (RFC 0007).
- **Below 660 km.** When a segment straddles or passes 660 km, the sub-660 km portion (or whole segment once its top
  passes 660 km, splitting straddling segments conservatively by vertical fraction so no mass is double-counted or lost)
  transfers to `World.slab_inventory` at **that segment's actual 3-D surface projection (trench midpoint offset into the
  upper plate by cumulative horizontal run `x`) and depth (`z`)**, never at the surface.
- **Detachment (with persistent jam history on `ContactFront`):**
  - **Jam clock & persisted state:** `jam_clock_years` runs while more than half of the attached side's band nodes are
    continental-coded with `jam_factor` > 0 at a non-diverging contact (committed nodes). When a jam starts from zero,
    `ContactFront` freezes `jam_break_age_years` = area-weighted entry age `a` of segments between 100 and 300 km deep
    (whole ribbon if none lie in that band; fallback `40 Myr` → `T_break = 15 Myr` if all segments are undated `NaN`).
    `ContactFront.last_jam_years` records the last timestamp the jam was active. While jammed < half, `jam_clock_years`
    pauses; if `now_years - last_jam_years ≥ T_dead`, `jam_clock_years`, `jam_break_age_years`, and `last_jam_years`
    reset. On splits/merges, the longer jammed part's frozen `jam_break_age_years` and `last_jam_years` are inherited
    (backfilled as `NaN` on legacy v5 saves).
  - **Detachment by jam:** when `jam_clock_years ≥ T_break(a)`, where `T_break` rises linearly from 10 Myr at
    `a ≤ 20 Myr` to 20 Myr at `a ≥ 60 Myr` [[van Hunen & Allen, 2011]](#ref-vanhunen2011), every ribbon segment detaches
    into `slab_inventory` **at its own actual 3-D surface projection and depth** (fixing #1174's surface-only helper).
  - **Trench death:** an attached side with no consumption for `T_dead` (10 Myr) while its jam clock is not running
    detaches its ribbon into `slab_inventory` at each segment's actual 3-D position and depth. A jam therefore suspends
    trench death.
  - **Reset & tearing:** detachment resets `C` and jam history to zero and clears attachment. Because each ~1,250 km
    chunk has its own clock, a tear migrates chunk by chunk (8–12 Myr per chunk at 100–150 mm/yr).
  - **Opposite-side merges, retirements, and topology re-homing:** any ribbon detached during matching or topology
    changes computes each segment's 3-D position and depth **before** parent front geometry is discarded, booking each
    segment to `slab_inventory` at its true location and depth.
- **Lower-mantle inventory, sinking and assimilation** (kinematic in Stage 1; drives flow in Stage 2b):
  - **Spatial binning of unfronted & non-attached surface removals:** unfronted oceanic and continental mantle
    lithosphere removals are binned per HEALPix `nside = 16` cell before booking to `slab_inventory` (never collapsed
    into one global average).
  - **Coalescing:** parcels in `slab_inventory` within the same HEALPix cell (`nside` 16, 3,072 equal-area cells) and
    within 25 km of depth coalesce, summing `volume_m3` and `load_n` and keeping the volume-weighted depth and position.
    (To support Stage 3's initial-inventory flow attribution, parcels with `origin == ORIGIN_INITIAL` coalesce only with
    `ORIGIN_INITIAL` parcels, or track initial load fraction explicitly.)
  - **Sinking:** detached parcels above 660 km sink at `v_um` (design choice: 50 mm/yr; sensitivity 25–100 mm/yr). Below
    660 km, parcels sink at a piecewise-linear local velocity law `v_lm(z)` (design choice informed in order of
    magnitude by [[van der Meer et al., 2010]](#ref-vandermeer2010) and [[van der Meer et al., 2018]](#ref-vandermeer2018),
    who distinguish slab-averaged speeds from in-situ lower-mantle rates that can dip to 4–8 mm/yr): 25 mm/yr at 660 km
    decreasing linearly to 12 mm/yr at 1,700 km, then constant 12 mm/yr to 2,890 km, integrated in closed form over `dt`
    (`80 ln(25/12) + 1190/12 = 157.88 Myr` from 660 to 2,890 km).
  - **Placement time:** every parcel stores `placed_years` and `placed_depth_m` and sinks only over elapsed time since
    placement (`t₁ - placed_years` for newly placed parcels, `dt` thereafter).
  - **Assimilation:** parcels reaching 2,890 km (safety cap 500 Myr) move their volume to `slab_ledger.assimilated_m3`.
- **Conservation.** Live `World.slab_ledger` closes `ribbons + inventory + assimilated == opening_balance + routed_subduction`
  to 1e-9 relative at every step, and in `debug_diagnostics` runs `routed_subduction` matches `hm_ledger`'s
  `"oceanic_and_deep_subduction"` sink to 1e-9 relative (verified to `~1e-14` in #1180's cross-check fix). Unfronted
  routed volume stays `≤ 5%`. Polarized-front `Hm` transfers (`crust_transfer`, `suture_hm_subducted_m3`) remain in
  their own account.

#### 1b: initial slabs at world generation

At generation, after `initial_rock_ages.assign_initial_rock_ages` and `contact_fronts.ensure_fronts`, a seeding pass
(`backend/app/slab_seeding.py`, ported from PR #1196) populates initial slabs on **new worlds** so newly generated worlds
and their saves begin with realistic subduction zones visible in the cutaway immediately. (Pre-Stage-1 **loaded legacy
saves** are *not* retroactively seeded on load; they keep `opening_balance_m3 = 0` and grow slabs organically as they
step so legacy histories and ledgers stay intact.)

The seeding fraction `f_seed` is configurable from Stage 1 on (starting default `0.20`, matching PB2002's global `0.197`
subduction share of total plate-boundary length — the same global once-per-interface denominator used by `S1`); **how
many initial slabs new worlds start with is calibrated in Stage 3** (`f_seed` over `0.0–0.30`).

1. **Startup order & force column.** `generate_world_progress` accepts `f_seed` and force-column settings
   (`age_force_column` and related knobs) **at generation** so initial slab loads are booked with the world's intended
   force column before stepping begins. The read-only motion solve used by `assign_initial_rock_ages` and seeding
   candidate screening always uses the standard background mantle field (never zero background flow, avoiding
   `initial_rock_ages`'s no-ridge fallback) and runs without mutating `BoundarySearchCache` or existing RNG streams.
2. **Candidates.** Fronts with an oceanic side, whose down-going side follows RFC 0021's B.4b rule (older
   `node_created_years` goes down; undated counts as older; ties broken by longer oceanic length), excluding diverging
   contacts under the read-only motion solve.
3. **Choice.**
   - **Random worlds** rank candidates by down-going floor age times front length (ties broken by closing rate).
   - **Premade and painted worlds** (Earth, Pangaea, #1161) draw candidates at random weighted by front length times
     non-negative closing rate under the fitted mantle, using key `u^(1/weight)` from `INITIAL_SLAB_STREAM` in
     deterministic order.
4. **Select** contiguous trench systems (neighbouring candidates of the same plate pair) until seeded front length
   reaches `f_seed` of total front length (each interface counted once), cutting the crossing system at a front
   boundary along its trace.
5. **State & per-front travel-time depth split.** Each selected front starts attached on its down-going side with
   `C₀ = L_sink` (250 km, for diagnostics / optional `L_init` initiation resistance) and draws a per-system initial age
   `a₀` from an exponential with median 66 Myr clipped to [10, 200] Myr, back-filled at `v_seed` = 5 cm/yr (one slice
   per Myr) along that front's own frozen shallow and deep dips:
   - **Above 660 km → ribbon:** derived from each front's actual dips (`762 km / 15.24 Myr` under oceanic overriding
     plate at `42.5°/68°`, `991 km / 19.81 Myr` under continental overriding plate at `27.5°/48°`, `867 km / 17.34 Myr`
     under rung-2 `32°/58°`). Any slice straddling 660 km splits conservatively by vertical fraction between ribbon and
     inventory.
   - **660–2,890 km → `slab_inventory`:** older slices enter `slab_inventory` at the exact depth `v_lm(z)` integrates
     over elapsed time since crossing 660 km (`157.88 Myr` under default `v_lm`, so total survival time is `173.1 Myr`
     oceanic vs. `177.7 Myr` continental — derived dynamically from `v_lm(z)`, never hardcoded as `174 Myr`).
   - **Past 2,890 km → excluded (already assimilated):** slices older than that front's 2,890 km travel time (~16% of
     the unclipped exponential distribution above ~173–178 Myr, an explicit truncation modelling choice) are already
     assimilated before `t = 0` and excluded from `opening_balance_m3`. Seeded ribbon + inventory volume is booked once
     as `slab_ledger.opening_balance_m3`.
6. **Random stream.** Uses `np.random.default_rng([seed, INITIAL_SLAB_STREAM])` so no existing generation draw shifts.

#### 1c: zoomable cutaway side view with slabs (Gate S1b)

The cutaway view is rendered server-side as a PIL PNG in `backend/app/cross_section.py` (served via
`/worlds/{world_id}/cross-section` in `backend/app/main.py` and displayed with locator/controls in
`frontend/src/MantleCrossSection.tsx` via `frontend/src/api.ts`). Currently it draws a fixed `3,000 km × 350 km`
shallow lithosphere slice at `2×` vertical exaggeration. Stage 1b upgrades `cross_section.py` and `MantleCrossSection.tsx`
so users can zoom smoothly from shallow crust down to the core–mantle boundary and inspect real slabs:

- **Explicit zoom mapping (`depth_km` in `[350, 2890]` km).** Add `depth_km: float = 350.0` (plus UI zoom slider /
  preset buttons at `350`, `700`, `1,400`, and `2,890 km` in `MantleCrossSection.tsx`), parameterized by
  `u = log(depth_km / 350) / log(2890 / 350) ∈ [0, 1]`:
  - **Vertical exaggeration:** `VE(depth_km) = 2.0^(1 − u)` (`2.0×` at `350 km` → `1.0×` true radial aspect at `2,890 km`).
  - **Arc span:** `arc_length_km(depth_km) = 3000 + 6000 × u` (`3,000 km` at `350 km` → `9,000 km`, ~81° planetary wedge,
    at `2,890 km`) so deep slabs descending beneath wide plates remain in frame without crushing the shell.
  - **Reference horizons:** Dynamic depth ticks scaled to `depth_km`, plus explicit labelled horizons for the **660 km
    mantle transition zone** (whenever `depth_km ≥ 660`) and the **2,890 km core–mantle boundary (CMB)** (at full depth).
- **Attached dipping slabs (`SlabRibbon`), rendered in `cross_section.py`.** Add `show_slabs: bool = True` query
  parameter and UI toggle:
  - **True plane intersection (no off-plane false positives):** Intersect each active front's finite along-strike trace
    with the cutaway's great-circle plane (accepting only fronts whose trace crosses the section plane or passes within
    `≤ 1.0` node spacing of it — not half a chunk).
  - **True apparent dip:** For a dipping sheet of true dip `δ` whose upper-plate down-dip unit vector makes angle `θ`
    with the section's along-arc tangent vector, the intersection curve in the section plane has **apparent dip**
    `tan δ_app = |cos θ| tan δ` (so an oblique cut is *shallower*, never steeper: e.g., a `45°` slab cut `60°` from
    down-dip appears at `26.6°`, and a strike-parallel cut approaches horizontal, before applying display `VE`).
  - **Drawing:** Walk each intersecting ribbon's frozen segments down `(δ_s, δ_d, δ_flat)` in the section plane,
    drawing the slab polygon in `cross_section.py` with its actual oceanic mantle lithosphere thickness `Hm`
    (`volume_m3 / area_m2`), distinct cold-slab shading (contrasting with asthenosphere and hot plume conduits), and
    visual hatching/accent on flat-slab segments (`plateau_crust_m + arc_crust_m > h_flat`).
- **Detached & lower-mantle slabs (`SlabInventory`), rendered in `cross_section.py`.** Project `SlabInventory` parcels
  within a fixed cross-plane half-width (`≤ 250 km` great-circle perpendicular distance from the section plane) onto
  `(arc_distance_km, depth_km)`, rendering them as sinking slab bodies sized by `volume_m3` and shaded by depth from
  660 km down to the CMB.
- **Caching.** Include `depthKm` and `showSlabs` in `MantleCrossSection.tsx`'s `frameCacheKey` and bump
  `SECTION_STYLE_VERSION`.

### Stage 2: wire physical slabs into plate forces, mantle convection and arcs

Once Stage 1's physical slabs pass Gates S1a and S1b, Stage 2 wires them into plate motion and mantle flow behind
explicit, independent knobs (`slab_pull_enabled`, `slab_couplings_enabled`, `slab_flow_enabled`) so each mechanism can
be verified, attributed, and calibrated cleanly in Stage 3.

#### 2a: direct ribbon slab pull, drag and attached-side couplings

Because Stage 1a already builds each front's 3-D ribbon and frozen dip geometry, Stage 2a computes slab pull directly
from the ribbon's submerged down-dip weight, **superseding the original Phase 1b `C / L_sink` proxy**.

- **Why vertical extent `Δz` is the physical force:** For a dipping segment of down-dip length `ℓ = Δz / sin δ` and
  buoyancy load per unit area `w`, the component of negative buoyancy acting along the slab is
  `w × (Δz / sin δ) × sin δ = w Δz` — independent of dip angle once depth is reached. Dividing by `sin δ_ref` (`δ_ref = 58°`)
  normalizes to `SUBDUCTION_LSINK_M` (250 km) so a uniform `58°` fixture matches the historical proxy identically.
- **Who pulls** (when `slab_pull_enabled` is on): a band node pulls when it is on the attached side X of a front with
  non-empty ribbon (`z > 0`), its crust goes down (`torque.down_going_crust`), and its contact is not diverging
  (`torque._jam_contact`). There is no 1 cm/yr speed gate, so existing and seeded slabs pull at stalled or `t = 0`
  contacts.
- **Attached-side couplings (independent flag `slab_couplings_enabled`):** `torque.slab_attached_continent`,
  `torque.contact_jam_factor`'s `behind_slab`, `lithosphere_plate.boundary_context`'s terrane donor mask, the deform
  pass's forced-down/jam masks, and the contact brake's opposite-side inference read the front's attached side when
  `slab_couplings_enabled` is on. Separating this flag from `slab_pull_enabled` lets Stage 3 attribute force changes
  independently of deform-pass coupling changes.
- **Pull law, front-normalized weights, and step-mean extrapolation:**
  - **Front-normalized node weights:** Both slab pull (`slab_pull_force_n`) and both slab drag paths
    (`slab_drag_coefficient_matrix` and `rift_damage.force_inputs`) use `front_boundary_node_length_m` (from #1261,
    summing to `front.length_m` over eligible pulling nodes on that front side, never raw grid-biased lengths that
    under-count oblique boundaries down to `0.57×`), so integrated pull over a uniform uncapped front closes to
    `f_pull × Σ W_k` (normalized at `δ_ref`) and drag torque closes exactly to `−K ω`. For partial eligibility along a
    front, only eligible nodes pull with their individual `front_boundary_node_length_m` weights.
  - **Instantaneous force per unit front length:**
    `f_line = f_pull × max(0, Σ_k w_k Δz_k) / sin δ_ref` summed over segments above `z_pull` (default `212 km`), with
    `f_pull` starting at `1.0` (parity at `δ_ref`) and `w_k = W_k / area_k`.
  - **Step-mean integration (`dt ≤ 2 Myr`):** To prevent 2 Myr steps from lagging 1 Myr steps across onset and the
    `z_pull` cap, when `dt ≤ 2 Myr` and the contact was neither jammed nor diverging at last commit, the solve forecasts
    entering oceanic slab over `t ∈ [0, dt]` at the side's last consumption rate `r_X` (with surface column buoyancy
    `w_in` and entry dip `δ_s`), pushing existing segments down-dip by `r_X t` and integrating `∫₀^dt (Σ_k w_k Δz_k(t)) dt / dt`
    and the matching drag length `L̄_ribbon = (1/dt) ∫₀^dt (Σ_k Δz_k(t) / sin δ_ref) dt` in closed form across the `z_pull`
    cap. Outside a step or when `dt > 2 Myr` / jammed / diverging, it evaluates at committed state (`r_X = 0`).
  - **Worked check, uniform load `B` (fixed front width, committed state):**

    | Consumed length `C` | 80° fixture | 58° fixture (parity) | 42.5°/68° oceanic (Lallemand) | 27.5°/48° continental (Lallemand) | 10° flat slab |
    |---|---|---|---|---|---|
    | `C = 150 km` | `B × 174 km` | `B × 150 km` (exact proxy parity) | `B × 119 km` (`−20%`) | `B × 82 km` (`−46%`) | `B × 31 km` |
    | `C` to reach `z_pull = 212 km` | `215 km` | `250 km` | `279 km` (`185 + 94 km`) | `388 km` (`271 + 117 km`) | `1,221 km` |
    | Mature (`z ≥ 212 km`) | `B × 250 km` | `B × 250 km` | `B × 250 km` | `B × 250 km` | `B × 250 km` |

    Parity with the historical `C` proxy is therefore a **uniform-`58°`, fixed-width fixture property**; under adopted
    Lallemand dips, young trenches ramp 20–46% more slowly than #1180's A4 proxy (requiring 55% more consumption to
    mature under continents), which is the physical consequence of shallow initial bending.
  - **Inherited load:** pull reads the ribbon's stored `w_k`, not the surface column's `B`, so young floor entering
    above an old slab still feels the old slab's load.
  - **Drag:** `slab_drag_coefficient_matrix` uses `slab_drag_scale × L̄_ribbon` (default `slab_drag_scale = 1.0`, capped
    at `z_pull / sin δ_ref`), using the same front-normalized node lengths and step-mean integral as pull.
  - **Sensitivity / fallback knobs kept for Stage 3:**
    - Mass-based pull (`Σ_k W_k` capped by depth) as a less-physical sensitivity arm.
    - **Initiation resistance (pull-onset rung 2):** while `C_X < L_init` (150 km), add a bounded contact in
      `quasistatic.solve_quasistatic_contacts` with force capacity `R_peak (1 − C_X / L_init)` (`R_peak = 2.5×10¹² N/m`,
      [[Gurnis et al., 2004]](#ref-gurnis2004)), independent of step length and `contact_drag_multiplier`, and excluded
      from `rift_damage.force_inputs`.

#### 2b: slab-driven mantle flow (`mantle.py`)

With `slab_flow_enabled` on, buried slab pieces in `slab_inventory` (and, depending on `slab_attached_flow`, attached
ribbon segments) excite convergent surface flow in `mantle.py` on a once-per-step 3,072-point HEALPix (`nside = 16`)
snapshot interpolated to all plate nodes:

- **What is a source (`slab_attached_flow`, owner picks at Stage 3):**
  - **`split` (proposal default):** For each attached ribbon segment `k` of vertical extent `Δz_seg = z_bot − z_top`
    and load `W_k`, the fraction above `z_pull` (`max(0, min(z_bot, z_pull) − z_top) / Δz_seg`) contributes to direct
    ribbon pull, and the complementary fraction below `z_pull` (`max(0, z_bot − max(z_top, z_pull)) / Δz_seg`) drives
    slab flow with load `W_flow,k = W_k × share_below` placed at the sub-`z_pull` midpoint depth. Pull share + flow
    share of every segment — including segments straddling `z_pull` — sum to `W_k` **exactly once**. (Because segments
    straddling 660 km split conservatively into ribbon vs. inventory in Stage 1a, no mass straddling 660 km is
    double-counted either.)
  - **`pull_only` (χ_att = 0, literature split):** attached slab pulls only; only `slab_inventory` parcels drive flow.
  - **`all` (control, not adoptable):** every attached segment both pulls and drives flow, bounding double-counting.
- **Kernel:** Each source is a downwelling at its surface projection (for attached segments, offset into the upper
  plate by horizontal run `Σ Δl_j cos δ_j`), with:
  - strength `−k_suction × W_i × a(z_i) × (f₀ / f(z_i))²`;
  - Gaussian falloff `f(z) = f₀ + 0.8 rad × z / 2,890 km`, with `f₀ = 0.4 rad`;
  - depth attenuation `a(z) = exp(−z / z_att)` (starting `z_att = 1,000 km`).
  - **Coalescing invariance & lower-mantle attenuation note:** Because `flow_at` is linear in `W_i`, two coincident
    parcels give the exact same vector as one coalesced parcel; Gate S2a tests that coalescing within a HEALPix cell /
    25 km depth bin changes surface flow within a stated tolerance (`≤ 5%` RMS). Note also that at `z_att = 1,000 km`
    and `f₀ = 0.4 rad`, `a(z) (f₀ / f(z))²` falls to `~0.6%` at the CMB (`2,890 km`), weighting upper- and mid-mantle
    slabs far more heavily than CMB remnants despite whole-mantle buoyancy residing largely in the lower mantle
    [[Lithgow-Bertelloni & Richards, 1998]](#ref-lithgowbertelloni1998). Stage 3 therefore explicitly tests larger
    `z_att` (`2,000–3,000 km`) and `f₀` sensitivity (`0.25–0.60 rad`) to see how much deep lower-mantle coupling helps.
- **Amplitude reference & RMS cap:**
  - **Fixed `k_suction` reference:** `k_suction_ref` (in rad yr⁻¹ N⁻¹) is calibrated **once** on the 20 development
    seeds at fixed reference seeding `f_seed = 0.20` so the slab-only RMS equals the G0 ×1 random field RMS
    (`3.874 cm/yr`, [`analysis/rfc0023/flow-rms.json`](../analysis/rfc0023/flow-rms.json)). Keeping `k_suction_ref`
    fixed decouples `k_suction` from Stage 3 `f_seed` sweeps and avoids division by zero at `f_seed = 0`.
  - **What the `15.495 cm/yr` RMS cap scales:** Because 10/20 unchanged `×4` random backgrounds already exceed
    `15.495 cm/yr` (`flow-rms.json`), the cap applies **to the slab-driven flow component** (scaling slab sources down
    when slab-flow RMS exceeds `15.495 cm/yr` and counting the step as saturated, `≤ 10%` allowed); unchanged random-only
    controls (A0 and amplitude-matched random controls) are exempt from the cap.
- **Blending with background flow & valid startup combinations:** `mantle_flow_multiplier` remains an explicit knob
  (`0` = slab-only rung 1, `1` = slab + ×1 random rung 2, `4` = legacy control). The degenerate combination
  `(f_seed = 0, mantle_flow_multiplier = 0, warmup_k = 0)` has zero driving force at `t = 0` (#998 point 1) and is
  **forbidden as a candidate configuration** (used only as a null control); `f_seed = 0` requires either
  `mantle_flow_multiplier ≥ 1` (rung 2) or non-zero `warmup_k`. Premade and painted worlds keep their fitted centres
  (with a Stage 3 pull-only validity watch on one premade world).
- **Phase 1d exogenous warm-up centres (`warmup_centres`, landed in #1175):** Retained as an optional diagnostic toggle
  (`warmup_k = 0` by default when `slab_flow_enabled` is on).

#### 2c: ribbon-derived volcanic arc (optional, gated independently by Gate S2b)

- **Where the arc is.** The arc line sits where the ribbon first reaches `z_arc` = 110 km deep, walking down its
  frozen shallow and deep segments (~120 km from the trench at 42.5° and ~210 km at 27.5°).
- **No arc** where the ribbon has not reached 110 km, or where the slab is flat beneath the arc line (owner's decision;
  [[Gutscher et al., 2000]](#ref-gutscher2000)). The arc returns where the slab steepens.
- **The band.** Upper-plate continental-coded nodes within `w_arc = max(50 km, ½ spacing)` of that line, measured via
  the front's own KD-tree (not `dist_to_neighbor`, which is infinite beyond `reach_rad`). Intensity, closing rate and
  polarity come from the front, normalized to match today's arc crust per unit trench length at a given closing rate.
- **#177 budget.** Keeps today's per-plate rule, crediting realized post-cap arc crust growth. Replaces
  `lithosphere_plate.continental_arc_band`'s band and switches arc polarity evidence to the ribbon only when Stage 2c
  passes Gate S2b.

### Stage 3: joint parameter exploration and coupled calibration

Once physical slabs are in the world, inspectable in the cutaway, and wired to both plate pull (Stage 2a) and mantle
convection (Stage 2b), Stage 3 works out the coupled parameters on the 20 development seeds
(`analysis/issue958/development-seeds.json`) against the paired, refreshed post-#1261 A0 control baseline.

- **Pre-registered 3-iteration staged search (bounding the ~15-knob space):**
  - **Fixed before Stage 3:** Stage 1 dip laws (`δ_s`, `δ_d` at `k_v = 0`), detachment (`T_break(a)`), sinking
    (`v_um`, `v_lm(z)`), merge-lineage rule (settled in Stage 1a, with scorer lineage kept frozen and independent), and
    contact brake (`0.5`; never `< 0.2`).
  - **Definition of 1 iteration:** One pre-registered screening batch (≤ 4 candidate settings on the 10-seed subset,
    selecting the single winner by Gate S3 criteria) followed by at most 1 full 20-seed confirmation if a candidate
    clears the 10-seed screen.
  - **Iteration 1 — Mantle flow kernel & amplitude vs. geometry (pull fixed at parity `f_pull = 1.0`, `z_pull = 212 km`,
    `f_seed = 0.20`):** Screen `k_suction` (`×0.5, ×1, ×2` of `k_suction_ref`), `z_att` (`1,000` vs. `2,000 km`), and
    `mantle_flow_multiplier` (`0` vs. `1`), alongside the 10-seed attribution arms (paired A0, amplitude-matched random,
    spatially scrambled, one-sided closing-gated `A1m`-equivalent, pull-only, couplings-only, flow-only, and
    `slab_attached_flow` in `{split, pull_only, all}`). This directly resolves flow amplitude vs. flow geometry and
    whether ribbon depth ramp adds concentration beyond one-sided pull under coupled flow.
  - **Iteration 2 — Plate-pull balance (flow fixed at Iteration 1 winner):** Screen `z_pull` (`212` vs. `400 km`),
    `f_pull` / `slab_drag_scale`, and (if concentration or onset still falls short) pull-onset rung 2 (`L_init`,
    `R_peak`) or flat-pull rung 3.
  - **Iteration 3 — Initial seeding density & confirmation (flow + pull fixed at Iteration 2 winner):** Screen `f_seed`
    (`0.0` with rung 2 flow, `0.10`, `0.20`, `0.30`) and `T_dead` (`10` vs. `20 Myr`) to decide how many initial slabs
    new worlds start with, then run the winning configuration on all 20 development seeds (+ 5-seed 2 Myr step report and
    50 Myr full-stepping check on development seeds, plus 1 premade world validity watch).
- **Compute budget estimate:** At the measured density-1 stepping rate (`~6.5 min` per 200 Myr seed in G0/G2), one
  10-seed arm costs `~1.1 core-hours` (~35 min at 2 workers), and one 20-seed arm costs `~2.2 core-hours` (~1.1 h at 2
  workers). Each Stage 3 iteration (4–6 10-seed screening/attribution arms) therefore budgets `~5–7 core-hours`, and full
  20-seed confirmation + paired held-out acceptance adds `~7–9 core-hours` total (~25–30 core-hours across all of
  Stage 3).

**Fallback ladder (Stages 1–3).** Each rung is pre-authorized if the rung above it fails its gate after its 3-iteration
budget:

| Piece | Rung 1 (primary) | Rung 2 | Rung 3 |
|---|---|---|---|
| Front carrier | Unified chunked `ContactFront`s (#1261, landed) | Per-bin memory (requires `edit-rfc`) | — |
| Cutaway view (Stage 1b) | Zoomable `350–2,890 km` continuous + preset depth with attached + inventory slabs | Fixed presets (`350`, `700`, `2,890 km`) with slabs | — |
| Pull onset (Stage 2a/3) | Direct ribbon depth ramp (`z ≤ z_pull`) | Rung 1 + initiation resistance (`L_init`, `R_peak`) | Flat mature pull on any attached front (`C > 0`) |
| Initial slabs (Stage 1b/3) | Selection to calibrated `f_seed` (starting `0.20`) | Seed all oceanic down-going candidates | No initial slabs (`f_seed = 0`, requires `mantle_flow_multiplier ≥ 1` or warm-up) |
| Dips (Stage 1a/3) | Per-segment frozen Lallemand dips + `k_v v_up` | Fixed dips (`58°` deep, `32°` shallow) | — |
| Detachment (Stage 1a/3) | Age-dependent `T_break(a)` (10–20 Myr) | Fixed `T_break = 15 Myr` | No jam detachment (contact brake alone) |
| Mantle flow (Stage 2b/3) | Slab-driven flow only (`mantle_flow_multiplier = 0`) | Slab-driven + `×1` random flow | Keep physical slabs + cutaway + ribbon pull with existing flow (revise concentration targets with owner) |
| Volcanic arc (Stage 2c) | Ribbon `z_arc = 110 km` band with flat-slab shutoff | Withhold Stage 2c; keep existing `continental_arc_band` | — |

### Bounds, timestep robustness and conservation

- **Bounds.**
  - `C ≥ 0`; `L̄_ribbon` lies in `[0, z_pull / sin δ_ref]`; `f_pull ≥ 0`; `slab_drag_scale ≥ 0`; optional warm-up
    weight `w(t) ∈ [0, 1]` and speed `≤ k_warm × 5 cm/yr`.
  - `δ_d` lies in `[10°, 80°]` and `δ_s` in `[10°, δ_d]`; loads and volumes are `≥ 0`, so pull is `≥ 0`.
  - Assimilation never removes more than a parcel holds. `k_suction` lies within its range, and the slab-driven flow
    component lies within the `15.495 cm/yr` RMS cap.
- **Timestep.**
  - **What is exact.**
    - `C`, ribbon volume, area, and load are sums of what `_retreat` removed.
    - Sinking integrates each parcel's depth path in closed form over elapsed time since placement.
    - Detachment and trench death compare continuous elapsed time with `T_break(a)` and `T_dead`, acting next step.
    - Front identity matches in plate-local frames, with match distance covering a step's retreat.
  - **What holds only approximately:**
    - pull and drag use the closed-form step-mean integral over forecasted consumption at `dt ≤ 2 Myr` (and lag by one
      step);
    - entry windows assume steady consumption within a step;
    - the retreat cap can bind on long steps;
    - thresholds act up to one step late.
  - **Step sizes.** Every gate reports 1 and 2 Myr steps. The difference between them on coupled worlds is not a pass or
    fail criterion. 5 Myr steps fail RFC 0008's step check for unrelated reasons
    (#452), so 2 Myr is the second step size. Users may step 5–10 Myr; ledgers close at any step size, and the adopting
    PR adds a help-text note above 2 Myr.
- **Ownership.** One owner per volume, in this order:
  1. the surface plate, until `_retreat` removes the cell;
  2. the attached side's ribbon for an oceanic-coded cell, or `slab_inventory` (spatially binned at true location) if
     the cell was continental, unfronted, or on the other side;
  3. `slab_inventory` (at each segment's true 3-D position and depth), once detached or below 660 km;
  4. `slab_ledger.assimilated_m3` once reaching 2,890 km.

  Splits divide ribbon volume by **matched parent-overlap share** and never copy it. Merges coalesce by entry window. A
  retired front's ribbon detaches at its segments' actual positions and depths. No volume is counted in two reservoirs.

### Runtime and saves

- **Runtime.**
  - **Fronts** (#1174, #1261): already unconditional on `main` at `0.0189` median build-cost share and `+0.84%` total
    step time at density 4 (well below the 2% budget).
  - **Stage 1a ribbons, geometry, detachment, and sinking:** ribbons add at most one segment per attached side per 1 Myr
    window; inventory coalesces onto the 3,072-cell HEALPix grid. Gate S1a requires `≤ 2%` step-time increase at
    density 4 over post-#1261 `origin/main` and reports generation-time seeding cost.
  - **Stage 1b cutaway rendering:** runs server-side per API frame (`/worlds/{world_id}/cross-section`), adding zero
    simulation step cost; Gate S1b measures render latency across `350–2,890 km`.
  - **Stage 2b slab-driven flow:** costs one grid evaluation per step over sources (~3,000 points × number of sources)
    plus interpolation. Gate S2a/S3 measures total overhead (Stage 1 + Stage 2) against a `≤ 5%` budget at density 4.
- **Saves: ribbon data is in the saves from Stage 0/1** (owner's decision).
  - **Schema extension (explicit v5 migration in Stage 1a):** `ContactFront` (with `polarity` unified in #1261),
    `SlabRibbon`, and `SlabInventory` are stored as flat-array tables. Stage 1a extends two landed v5 tables with
    explicit backfilled defaults in `persistence._backfill_added_fields` and `npz_save`:
    - `SlabRibbon` adds `down_dip_length_m` (float64; backfilled from `area_m2 / front.length_m` for legacy rows),
      `dip_shallow_rad` (float64; backfilled from overriding crust type), and `dip_deep_rad` (float64; NaN above
      125 km, backfilled from overriding crust type below 125 km);
    - `ContactFront` adds `jam_break_age_years` (float64, default `NaN`) and `last_jam_years` (float64, default `NaN`)
      so interrupted jams survive save/reload bit-identically.
  - **Existing `World` fields (landed in #1174 / #1175 / #1261):**
    - `contact_fronts`, `slab_ribbons`, `slab_inventory`, `slab_ledger`, and `warmup_centres` (listed in
      `persistence._backfill_added_fields`);
    - `slab_memory`, `slab_phase` (0–3), `slab_attached_flow`, and `next_contact_front_id`.
  - **New plain-default flags (Stage 2):** `slab_pull_enabled` (default `False`), `slab_couplings_enabled` (default
    `False`), and `slab_flow_enabled` (default `False`), with `slab_memory=True` preserved for backward compatibility as
    enabling both `slab_pull_enabled` and `slab_couplings_enabled`.
  - **`slab_phase` mapping onto Stages 0–3:** `0` = pre-RFC / Stage 0 legacy save (unseeded on load, passive Stage 1a
    recording runs organically on subsequent steps); `1` = Stage 1 passive physical slabs (new worlds seeded at
    generation, forces unchanged); `2` = Stage 2 wired forces/flow (knobs enabled explicitly); `3` = Stage 3 adopted
    coupled defaults.
- **Which physics a save runs.**
  - **Pre-Stage-1 loaded saves (`slab_phase = 0`):** **Not** retroactively seeded on load (`opening_balance_m3` stays
    `0.0`), keep legacy plate forces and random flow unchanged (`slab_pull_enabled = False`, `slab_couplings_enabled =
    False`, `slab_flow_enabled = False`), and grow passive Stage 1a ribbons/inventory organically on subsequent steps.
  - **New Stage 1 worlds and their saves (`slab_phase = 1`):** Seeded with initial slabs at generation (configurable
    `f_seed`), recorded into `slab_ribbons`, `slab_inventory`, and `slab_ledger.opening_balance_m3`, and persisted in
    saves with bit-identical load-and-continue behaviour.
  - **Stage 1 → Stage 2/3 upgrades:** Stage 1 saves already hold populated ribbons with frozen dips/lengths, inventory
    parcels at true 3-D positions/depths with placement times, and `slab_ledger`, so they continue cleanly under Stage 2
    and Stage 3 with no lump arrivals.
  - Tests round-trip a populated Stage 1 world (checking 10-step load-and-continue bit-identity including an interrupted
    jam), verify pre-change saves load and step unchanged, and check Stage 1 → Stage 2 → Stage 3 continuations for live
    depth (`≤ 2,890 km`), serialized size, and step time.
- **New worlds.** Stage 1a enables unconditional passive slab recording and initial slab seeding (configurable
  `f_seed`, default `0.20`) on newly generated worlds without changing plate forces. Force and flow coupling
  (`slab_pull_enabled`, `slab_couplings_enabled`, `slab_flow_enabled`) stays off by default
  (`SLAB_MEMORY_FOR_NEW_WORLDS = False`) until Stage 3's Gate S3 and single held-out acceptance pass.
- **Retired fields.** No pickled field is removed. If one ever is, `npz_save._RETIRED_FIELDS` lists it.

### Knobs

- **Development seeds:** the 20 in
  [`analysis/issue958/development-seeds.json`](../analysis/issue958/development-seeds.json), for every search, step
  check, and full-stepping development check.
- **Held-out seeds:** 20, frozen in G0 (`#1173`, PR #1183) by `bin/debug/freeze_rfc0023_heldout.py` in
  [`analysis/rfc0023/heldout-seeds.json`](../analysis/rfc0023/heldout-seeds.json) (plus full-stepping seed
  `1208867245`). **Never touched during #1180 or development iterations; reserved for a single final scoring run (with
  paired held-out A0 control) strictly after all settings are frozen.**

| Knob | Stage | Start | Source | Tuning |
|---|---|---|---|---|
| Chunk length; link distance; aspect gate | 0 (landed) | 1,250 km; 2.5 spacings; 1.2 | #1170 P2/P3; verified in G1 / #1261 | Fixed (G1 passed) |
| Match distance; inheritance shares | 0 (landed) | max(1.5 spacings, plate retreat); 0.5 total, 0.35 top | #1170 P3; verified in G1 / #1261 | Fixed (G1 passed) |
| `T_dead` | 1a, 3 | 10 Myr | Design choice | Stage 3 Iteration 3 (`10` vs. `20 Myr`) |
| `δ_d` intercept and `u` term; `k_v` | 1a | 58°, ±10°; 0 °/(cm/yr) | Lallemand et al.; calibration | Fixed at `k_v = 0` in Stage 3; sensitivity `0–3` |
| `δ_s` medians; `δ_flat`; `h_flat` | 1a | 42.5° / 27.5°; 10°; 3 km | Lallemand et al. §4.4 (verified #1175); design choice | Fixed in Stage 3 (rung 2 fallback `58° / 32°`) |
| `T_break(a)`; necking band | 1a | 10 → 20 Myr over 20–60 Myr; 100–300 km | van Hunen & Allen; design choice | Fixed in Stage 3 (rung 2 fallback fixed `15 Myr`) |
| `v_um`, `v_lm(z)` | 1a | 50 mm/yr; 25 → 12 mm/yr | Design choice (order of magnitude from van der Meer et al. 2010, 2018) | Fixed; Stage 3 sensitivity ×0.5 and ×2 |
| `f_seed` (initial slab share of total front length) | 1a, 3 | 0.20 | Earth's 0.197 subduction share (PB2002, #995) | Configurable in Stage 1a; Stage 3 Iteration 3 (`0.0` with rung 2 flow, `0.10`, `0.20`, `0.30`) |
| `a₀` median, clip; `v_seed` | 1a | 66 Myr, [10, 200] Myr; 5 cm/yr | Gurnis et al. (weak prior); design choice | Stage 3 sensitivity at 40 and 100 Myr |
| Cutaway `depth_km`; `show_slabs` | 1b | 350 km (zoomable `[350, 2890]` km); `True` | UI / visualization design | Interactive user controls (no simulation effect) |
| `f_pull`, `slab_drag_scale` | 2a, 3 | `1.0`, `1.0` | Parity with `SUBDUCTION_LSINK_M` at `δ_ref = 58°` | Stage 3 Iteration 2 |
| `z_pull`, `δ_ref` | 2a, 3 | 212 km, 58° | Parity at `δ_ref = 58°` | Stage 3 Iteration 2 (`212` vs. `400 km`, toward `660 km` in Stage 3 if needed) |
| `L_init`, `R_peak` (pull rung 2) | 2a, 3 | 150 km, 2.5×10¹² N/m | Gurnis et al. (2-D) | Stage 3 Iteration 2, only if pull rung 2 is reached |
| `k_suction` (relative to fixed `k_suction_ref` at `f_seed = 0.20`) | 2b, 3 | `1.0 × k_suction_ref` (matches G0 ×1 random RMS `3.874 cm/yr`) | Design choice | Stage 3 Iteration 1 (`×0.5, ×1, ×2`, range `×0.25–×4`) |
| `slab_attached_flow` | 2b, 3 | `split` | Design choice; `pull_only` is literature split | Owner picks at Gate S3 (`all` is control) |
| `z_att`, `f₀` (falloff law `f₀ + 0.8 z / 2,890 km`) | 2b, 3 | `1,000 km`, `0.4 rad` | Design choice | Stage 3 Iteration 1 (`z_att` `1,000` vs. `2,000 km`; `f₀` sensitivity `0.25–0.60 rad`) |
| `mantle_flow_multiplier` (random background) | 2b, 3 | 4 (legacy) → 0 (rung 1) or 1 (rung 2) | #998 / Phase 3 target | Stage 3 Iteration 1 |
| `τ_warm`, `k_warm`, `f_warm` (Phase 1d, optional) | 0 (landed) | 50 Myr, 0 (off with slab flow), 0.25 rad | #1175 diagnostic utility | Optional only when `slab_flow_enabled` is off or `f_seed = 0` |
| `z_arc`, `w_arc` | 2c | 110 km; max(50 km, ½ spacing) | Syracuse & Abers; design choice | Gate S2b, `z_arc` over 90–130 km |

The literature constrains `L_init`, `R_peak`, `f_seed`, the dip terms, `T_break` and `v_lm`, and the `a₀` median only
weakly. The others are calibration assumptions, and each has a sensitivity run.

### Diagnosis gates

Every gate runs plates-only (`simulate_climate_biomes = False`) with `split_method = "rift_lines"` at the rifting
baseline plus the `flow4-brake0.5` settings of [`analysis/issue1170/settings.json`](../analysis/issue1170/settings.json)
(with Stage 2b/3 varying the mantle flow).
- **Steps.** 1 Myr. Five seeds are also run at 2 Myr and the differences are **reported, not gated**: coupled worlds
  diverge, and [RFC 0028](0028-resolution-aware-processes.md) asks for the variation to be reported where feedback
  changes the forcing. Manufactured tests with a known answer keep their step-length limits.
- **Paired controls (strict rule).** Every comparison rejects unequal seed sets or schedules: 10-seed attribution arms
  compare against the matched 10-seed A0 subset, 20-seed development arms against the 20-seed post-#1261 development A0,
  and 20-seed held-out acceptance against a paired 20-seed post-#1261 held-out A0 run once after settings freeze.
- **Format.** Comparisons use the
  [`replay-ab` Scorecard Table](../.agents/skills/replay-ab/SKILL.md#scorecard-table).
- **Budget.** The iteration budget is 3 per gate (with Stage 3's 3-iteration search pre-registered above).
- **Judging.** Cohort metrics are judged on medians over seeds at each of 100, 150 and 200 Myr, and each sample must
  pass. 50 Myr is reported, but trench ages are capped by elapsed time there.
- **The brake.** The contact brake stays at 0.5 throughout unless an owner-approved Stage 3 iteration tests it. The
  falsification check on brakes under 0.2 applies to any such iteration.

**One scorer for every arm.** `bin/debug/slab_scorer.py` (landed in G0, #1173) builds fronts offline with #1170's
construction from each sampled step's geometry, for control and treatment alike, reading applied pull from the
pre-rotation solve capture hook (`torque.SOLVE_CAPTURE`).
- **Pre-rotation lineage & fresh-trench scoring contract (updated for Stage 2a/3):** The evaluation runner maps
  pre-rotation model `ContactFront` initial-slab lineage (`initial_slab_*`) and attached side onto offline fronts via
  explicit node-overlap callbacks, with **scoring lineage frozen independently of any tuned model merge rule** and
  cleared cleanly on episode resets (so a front that dies and later reattaches starts fresh). Empty fresh-trench
  samples **fail closed** (recorded as gate failure rather than dropping `NaN`s from medians). Unit tests cover
  seeded-only (`0%` fresh), split/merge lineage, and true reattachment after death.
- **Metrics reported:** **S1** (pulling share, each interface counted once), **S1w** (force-weighted), **Two-sided
  share**, **S2** (plate area share on plates with `< 10%` of perimeter pulled), **Established-slab age** (gated; below),
  **Trench age** (reported only: all fronts, fresh-only, and P1 per-site continuity; episodes reset after 3 Myr
  silence), **Fresh-trench share**, **Smearing watch**,
  **Non-attached consumption**, and **Validity watch** (plate count, splits/merges, land fraction, craton area,
  unfronted routed volume share, composed flow peak/along-trench/overriding-plate speeds).

**Established-slab age.** The trench-life guard is measured on the simulation's own `ContactFront`s, not on the
scorer's offline fronts.
- **Sample:** active fronts with an attached side whose slab the model started itself (`initial_slab_*` false) and has
  consumed `C ≥ 150 km`. The 150 km is the upper end of the 100–150 km of underthrusting after which incipient
  subduction becomes self-sustaining in 2-D models [[Gurnis et al., 2004]](#ref-gurnis2004), and equals `L_init`.
- **Age:** time since that side's first consumption (`onset_*_years`). Weight by front length and take the median per
  world, then over seeds.
- **Fail closed:** a world with no such front fails the sample.
- **Reported beside it:** the share of fresh attached length that reaches 150 km, and the age of all fresh attached
  slabs.
- **What it shows:** that concentrating subduction did not cost long-lived trenches. The A0 control also passes the
  30 Myr floor ([`trench-age-diagnosis-1172.md`](../analysis/rfc0023/trench-age-diagnosis-1172.md)), so this is not
  evidence that slabs added anything. S1, S2, two-sided share and the attribution arms test that.
- **Held fixed:** the age is read from model state, so `T_DEAD_YEARS` and the front merge rule can move it. Both arms
  run the same values, and changing either for this gate needs owner approval.

**Completed & superseded gates:**

1. **G0 (Done — #1173, PR #1183):** Held-out seeds frozen (`analysis/rfc0023/heldout-seeds.json`, full-stepping seed
   `1208867245`), G0 random flow RMS measured (`3.874` / `15.495 cm/yr`, `analysis/rfc0023/flow-rms.json`), P1
   validation passed, and pre-#1261 A0 baseline scored (`analysis/rfc0023/g0-baseline.json`). Gate S2a refreshes the
   paired post-#1261 development A0 control before Stage 3.
2. **G1 (Done — #1174, PR #1178) & Unified Boundaries (Done — #1261, PR #1266 / PR #1269):** Front coverage (`0.998`),
   identity inheritance (`0.981`), density-4 build cost (`0.0189 < 0.02`, `+0.84%` total step time), `1e-15` live slab
   ledger residual, and unified `CollisionPolarity` on `ContactFront` all passed and merged.
3. **Original G2 (Historical — Failed / Superseded after #1180):** Tested Phase 1b/1c slab-pull proxy alone under
   static ×4 random flow across 3/3 gate iterations plus 3 MVP repairs on 10 development seeds
   (`analysis/rfc0023/g2-diagnosis-1180.md`, PR #1196). Two-sided share dropped to `~0.000` and ledgers closed to
   `~1e-14`, but `S1` stayed `~0.44–0.47` and Gate G2 failed (with `memory_adds_nothing_beyond_one_sided` and
   `initial_slabs_dont_survive` firing on default A4, and `memory_does_not_concentrate` firing on the combo MVP).
   Superseded by Gates **S1a**, **S1b**, **S2a**, **S2b**, and **S3** below.

**Active gates (revised 2026-12-18):**

4. **Gate S1a: conserved passive 3-D slabs, initial seeding, detachment and sinking (Stage 1a MVS gate).** Verifies
   that physical slabs work, conserve mass, and survive reload before cutaway rendering or force coupling:
   - **Bit-identical passive physics (generation + stepping):** with `slab_pull_enabled = False`,
     `slab_couplings_enabled = False`, and `slab_flow_enabled = False`, both freshly generated worlds (with initial
     seeding on, proving neither `BoundarySearchCache` nor RNG streams shift) and 20 × 1 Myr replays (`seed=591453549`)
     are bit-identical to post-#1261 `origin/main` on authoritative plate state.
   - **Conservation:** live `SlabLedger` closes to `1e-9` relative at every step; in a `debug_diagnostics` run,
     `routed_subduction_m3` equals `hm_ledger`'s `"oceanic_and_deep_subduction"` sink to `1e-9` relative; unfronted
     routed volume `≤ 5%`.
   - **Manufactured unit tests (1 and 2 Myr steps):**
     - one-sided onset from frozen deform tallies (order-independent across deform order, tie-broken by older floor then
       plate id); other-side removals go to `slab_inventory` at true spatial location;
     - asymmetric remapping / split (`95%` / `5%` parent overlap, no consumption): overlap-weighted ribbon division
       does not displace 50% of load onto the `5%` neighbour or expand pulling/attached length without consumption;
     - initial seeding derives 660 km and 2,890 km cutoffs from each front's actual dips and `v_lm(z)` (oceanic
       `15.24 + 157.88 = 173.1 Myr` vs. continental `19.81 + 157.88 = 177.7 Myr`, splitting straddling slices
       conservatively), reaches `f_seed` within one front, and respects force-column knobs passed at generation;
     - frozen per-segment dips: oceanic vs. continental overriding plate, `k_v v_up`, flat slab `δ_flat = 10°` at
       `h_flat > 3 km`, and a **post-burial velocity/crust reversal test** proving buried segment depth changes by no
       more than the sinking increment;
     - detachment & persisted jam history: jam detaches at `T_break(a)` (acting next step, 1 & 2 Myr), undated-age
       fallback (`15 Myr`), jam clock suspends `T_dead`, pre-100 km jam uses whole-ribbon age, empty ribbon does not
       detach, adjacent chunks tear separately, `T_dead` flip resets `C` and ribbon, and an **interrupted jam across
       save/reload** matches uninterrupted stepping bit-for-bit;
     - 3-D position/depth preservation on **all** transfers: 660 km transfer, jam/`T_dead` detachment, retirement, and
       opposite-side merge each book segments at their true 3-D projection and depth (never surface `depth_m = 0`); two
       distant unfronted removals remain spatially separated in HEALPix bins; initial-slab load survives coalescing;
       closed-form `v_um`/`v_lm(z)` sinking and 2,890 km assimilation conserve volume.
   - **Cohort geometry check (development seeds, 1 and 2 Myr):** report trench-to-660 km horizontal offset, 110 km
     arc–trench distance distribution against [[Syracuse & Abers, 2006]](#ref-syracuse2006), initial-slab scale (ribbon
     length, inventory volume vs. live surface `Hm`, share below 660 km), and non-attached consumption share.
   - **Runtime & saves:** density-4 step time increases by `≤ 2%` over post-#1261 `origin/main` on 3 seeds; generation
     seeding cost reported; all pre-change saves in `test_persistence.py` load unseeded (`opening_balance_m3 = 0`) and
     step unchanged; populated Stage 1 save passes **10-step load-and-continue bit-identity** against an uninterrupted
     run.
5. **Gate S1b: zoomable cutaway side view with slabs (Stage 1b visualization gate).**
   - **Manufactured geometry tests (before display exaggeration):** normal (`θ = 0°`), oblique (`θ = 60°`, asserting
     `45°` true dip renders at `26.6°` apparent dip via `tan δ_app = |cos θ| tan δ`), and near-strike cuts; finite-trace
     intersection excludes fronts `> 1` node spacing off-plane; flat-slab kink rendering; detached inventory parcels
     rendered at true depth across `660–2,890 km`; `depth_km` zoom formula (`350`, `700`, `1,400`, `2,890 km`) and
     660 km / CMB horizons; `show_slabs = False` gives exact 0-pixel parity against the same world with empty
     `slab_ribbons` and `slab_inventory` under the unified Option A radial spherical-polar wedge (which supersedes
     the pre-Stage-1b rectangular 350 km wall geometry).
   - **Pass/fail frame verification & UI checks:** automated render check on a seeded + 50 Myr evolved development world
     confirming non-zero slab pixels at `350 km` (attached dipping slab above 350 km), `1,000 km` (slab crossing 660 km
     horizon), and `2,890 km` (detached lower-mantle parcels approaching CMB), acceptable per-frame latency, and
     frontend lint + `npm run build` green.
6. **Gate S2a: slab pull and slab-driven flow wiring (Stage 2a + 2b gate).** Verifies that the force and mantle-flow
   couplings are physically sound, conserved, and fast before Stage 3 calibration begins:
   - **Manufactured force & flow unit tests (1 and 2 Myr steps):**
     - direct ribbon pull parity within 1% of `B × min(C, L_sink)` on a uniform-`58°`, fixed-width fixture, plus all
       worked dip cases (`80°`, `58°`, `42.5°/68°` oceanic, `27.5°/48°` continental, `10°` flat slab) and equal-`Δz` /
       unequal-mass fixture;
     - front-normalized force & drag closure: integrated pull under rotation closes to `f_pull × Σ W_k` (at `δ_ref`),
       partial eligibility weights match node share, and drag torque matches `−K ω` identically across torque and
       `rift_damage.force_inputs`;
     - step-mean extrapolation impulse check: `200 km + 50 km/Myr` over `2 Myr` to `250 km` cap matches exact integral
       (`475 km·Myr`, 1 vs. 2 Myr within 5% across cap and within 10% from onset), plus a changing-load fixture;
     - inherited load (young floor above old slab), zero-consumption contact never pulls, seeded slab pulls at zero
       closing, underthrusting + release, post-last-ocean jam symmetry across both plates, capped retreat, mid-step jam,
       and initiation-resistance rung-2 load threshold at 1 and 2 Myr;
     - `split` straddling-segment conservation: pull load share + flow load share of one segment straddling `z_pull`
       sum to `W_k` **exactly once**; detached parcel produces convergent surface flow; attached slab drives flow only
       below `z_pull` under `split` and not at all under `pull_only`; **coalescing-invariance test** (identical material
       under two parcelizations within a HEALPix / 25 km bin matches surface flow within `5%` RMS); slab-only RMS cap
       scaling; flow snapshot lag pinned to previous commit;
     - `slab_scorer.py` pre-rotation lineage tests (seeded-only `0%` fresh, split/merge, reattachment after death,
       empty-fresh-sample fail-closed).
   - **Conservation & runtime:** `1e-9` live slab ledger and `hm_ledger` cross-check with both couplings active; total
     density-4 step-time overhead `≤ 5%` over post-#1261 `origin/main` on 3 seeds; Stage 1 → Stage 2 save continuation
     passes depth, size, and step-time checks.
   - **Post-#1261 development A0 control refresh:** freeze A0 code/settings and score the 20 development seeds for
     200 Myr (`analysis/rfc0023/g0-baseline-post1261.json`, plus matched 10-seed subset) so Stage 3 has an apples-to-apples
     baseline on unified `ContactFront` physics.
7. **Gate S2b: ribbon-derived volcanic arc (Stage 2c gate — optional, formerly G3b).** Runs independently once Stage 2a
   is in place (can execute in parallel with or after Stage 3):
   - **Manufactured cases:** shallow slab with arc beyond `reach_rad` produces arc crust + #177 budget credit; flat slab
     produces none; ribbon `< 110 km` deep produces none; steepening restores arc; plate with active arc + unrelated
     overridden margin tracks realized post-cap credit when arc shuts off; ribbon-derived arc polarity switches on here.
   - **Cohort check:** arc crust production per unit trench length and #177 deep continental loss stay within 20% of
     Stage 2a/3 without 2c (deviations > 20% go to owner). Sensitivity at `z_arc = 90` and `130 km`; 2 Myr results reported.
   - Failure after budget withholds Stage 2c and keeps today's arc band.
8. **Gate S3: coupled plate-motion and mantle-convection calibration (Stage 3 gate — replaces original G2 + G4).**
   Follows the pre-registered 3-iteration search on the 20 development seeds against the paired post-#1261 development
   A0 control (`1 Myr` steps for 200 Myr, judged at 100, 150, and 200 Myr; 50 Myr reported):
   - **Attribution controls (10 development seeds vs. matched 10-seed post-#1261 A0):**
     - paired post-#1261 A0 control;
     - one-sided closing-gated (`A1m`-equivalent) arm and flat one-sided pull (pull rung 3) — directly re-testing
       whether ribbon memory adds concentration beyond one-sided pull under coupled flow;
     - `slab_couplings_enabled`-only arm (separating deform-pass couplings from ribbon pull);
     - pull-only (`slab_pull_enabled` + `slab_couplings_enabled`, static random flow);
     - flow-only (`slab_flow_enabled`, legacy pull);
     - coupled (`slab_pull_enabled` + `slab_couplings_enabled` + `slab_flow_enabled`);
     - random flow amplitude-matched to the coupled slab flow's RMS (separating flow amplitude from slab geometry);
     - spatially scrambled slab flow with matched power spectrum (separating slab placement from amplitude);
     - `slab_attached_flow` comparison (`pull_only`, `split`, `all` control — owner chooses adopted setting);
     - sensitivity arms for `f_seed`, mass-based pull (`Σ_k W_k`), `z_att` (`1,000` / `2,000` / `3,000 km`), `f₀`
       (`0.25–0.60 rad`), `v_um`/`v_lm` (`×0.5 / ×2`), initial-inventory share of flow forcing at 50 and 100 Myr, and
       one **premade world (Earth or Pangaea) pull-only validity watch**.
   - **Gate criteria (20 development seeds, adopted rungs):**
     - **Speed & coherence:** mean crust speed `3–5 cm/yr` at every sample time (or within 25% of A0 if flow steps down
       to rung 3); `#998` acceptance `≥ 10/20` worlds at 50 Myr (also reported at 150 and 200 Myr); fastest-to-slowest
       world speed ratio `≤ 3`; slab-flow cap saturation `≤ 10%` of steps.
     - **Subduction concentration & trench life:** `S2 ≥ A0 + 0.15` and `≥ 0.35`; `S1` within `0.10–0.30`; two-sided
       share `≤ 0.20`; established-slab age `≥ 30 Myr` and `≥` the paired A0 control's (medians over seeds) at 150 and
       200 Myr (empty samples fail closed); when `f_seed > 0`, fresh trenches `≥ 0.30` of consuming length at 200 Myr.
     - **Attribution gate (placement must beat amplitude alone):** Under flow rung 1 or 2, the coupled arm's `S2` gain
       at 150 and 200 Myr must beat both the amplitude-matched random arm and the spatially scrambled arm by `≥ +0.05`
       (within `0.05` counts as equivalent performance and requires either kernel revision or explicit owner sign-off
       recording that amplitude rather than slab placement drove the gain).
     - **Non-attached consumption watch:** if cumulative non-attached consumption exceeds `35%`, flag for owner review
       of the no-flip decision.
     - **Validity & conservation:** median plate count within `0.67–1.5× A0` and `≤ 80`; unfronted routed volume `≤ 5%`;
       `SlabLedger` and `hm_ledger` cross-check `≤ 1e-9`; density-4 step cost `≤ 5%`.
     - **Development full-stepping check:** 10 development seeds (`146046339`, `487506346`, `494568917`, `600370317`,
       `604997962`, `704718994`, `763144949`, `870996356`, `954941394`, `969845080`), each run full-stepping and
       plates-only for 50 Myr at `1 Myr` steps. The median over seeds of `S2` full minus plates-only is within `±0.10`.
       Report every seed's difference and how many exceed `0.10`. No second step size: step length is not gated, and
       both sides of each pair use the same one.
   - Failure after the 3-iteration budget follows the fallback ladder and triggers the 5-way Gate Failure Triage before
     any further tuning or criterion change.

**Refinement targets** (follow-up issues, not gates):
- S2 within 0.63 ± 0.10;
- S1 within 0.20 ± 0.05;
- a median trench age of order 50 Myr, without tightening this RFC's 30 Myr established-slab floor until survivorship is
  modelled;
- RFC 0021's T2: slab-attached plates at least 2.5 times faster;
- back-arc extension where the deep dip exceeds 50° and shortening where it is under 30°;
- inland shortening above flat slabs;
- the polarized fronts' `Hm` brought into the slab ledger;
- slab-driven flow for premade and painted worlds;
- balancing plate creation and plate destruction so global plate count settles into a dynamic equilibrium rather than drifting monotonically upward ([#1276](https://github.com/adubey/mantle-bloom/issues/1276); formulation not yet known, awaiting a literature and peer-model survey on within-class buoyancy ordering, one-sided oceanic overriding, and dead-ridge / microplate welding).

## Detailed design (provisional touchpoints)

- `backend/app/contact_fronts.py` (landed in #1174 / #1261; updated in Stage 1a): unconditional `ContactFront` with
  unified `CollisionPolarity`, overlap-weighted ribbon splitting, `jam_break_age_years` & `last_jam_years`, one-sided
  attachment, consumption commit (`commit_deform_pass`), spatially binned unfronted tallies, and `T_dead` expiry.
- `backend/app/slabs.py` (landed in #1174; extended in Stage 1a): `SlabRibbon` (adding `down_dip_length_m`,
  `dip_shallow_rad`, `dip_deep_rad`), `SlabInventory`, `SlabLedger`; frozen per-segment 3-D dip walk, true-position/depth
  detachment (`T_break(a)` / `T_dead`) and 660 km transfer (splitting straddling segments), HEALPix/25 km coalescing
  preserving initial-load attribution, closed-form `v_um` / `v_lm(z)` sinking, and 2,890 km assimilation.
- `backend/app/slab_seeding.py` (new in Stage 1a, ported from PR #1196): initial slab candidate selection to
  configurable `f_seed`, `INITIAL_SLAB_STREAM`, and per-front dip/travel-time 660 km / 2,890 km depth split.
- `backend/app/cross_section.py`, `backend/app/main.py` (`/worlds/{world_id}/cross-section`),
  `frontend/src/api.ts` (`fetchCrossSection`), and `frontend/src/MantleCrossSection.tsx` (Stage 1b): server-side PIL
  rendering with `depth_km ∈ [350, 2890]` zoom formula, 660 km / CMB horizons, `show_slabs` toggle, finite-trace plane
  intersection with true apparent dip (`tan δ_app = |cos θ| tan δ`), flat-slab shading, and detached inventory parcels.
- `backend/app/collision_polarity.py` (landed in #1261; updated in Stages 1a–2): `observe_contacts`,
  `finish_deform_pass`, `rehome_pre_merge`, `rehome_pre_split`, `end_topology` run passive slab commits unconditionally
  in Stage 1a, detach ribbons at true 3-D segment positions before topology discard, and switch slab/arc polarity
  evidence when Stages 2a/2c are enabled.
- `backend/app/quad_tectonics.py`: `_retreat` routes `subducted` cells unconditionally to `contact_fronts.record_subduction`
  in Stage 1a, beside `record_sink_by_mask`.
- `backend/app/torque.py` (Stage 2a): `solve_plates_quasistatic`, `shift_plates_quasistatic`, `slab_pull_force_n`,
  `pulling_nodes`, `slab_drag_nodes`, `slab_drag_coefficient_matrix`, `slab_attached_continent`, and
  `contact_jam_factor` read step-mean ribbon pull/drag with `front_boundary_node_length_m` weights when
  `slab_pull_enabled` is on, and attached-side couplings when `slab_couplings_enabled` is on; rung 2 adds initiation
  resistance through `quasistatic.solve_quasistatic_contacts`.
- `backend/app/rift_damage.py` (Stage 2a): `force_inputs` reads the solve's ribbon pull/drag values with matching
  front-normalized drag lengths when `slab_pull_enabled` is on.
- `backend/app/mantle.py` (Stage 2b): `world_flow_at` evaluates slab-driven flow from `slab_inventory` and attached
  ribbons (`split` by vertical fraction of `W_k` below `z_pull`) on the `nside=16` HEALPix snapshot once per step when
  `slab_flow_enabled` is on, with slab-only `15.495 cm/yr` RMS cap and blending against random `ConvectionCenter`s;
  existing `warmup_flow_at` remains optional/diagnostic.
- `backend/app/world.py`: unconditional Stage 1a slab initialization/seeding in `generate_world_progress` (accepting
  `f_seed` and force-column settings at generation, running shared dating/candidate solve before live flow overrides)
  and step hooks in `step_world_progress`; explicit `slab_pull_enabled`, `slab_couplings_enabled`, and
  `slab_flow_enabled` flags (all default `False` until Gate S3 passes).
- `backend/app/lithosphere_plate.py` (Stages 2a, 2c): `boundary_context`'s terrane donor mask reads attached side when
  `slab_couplings_enabled` is on; `continental_arc_band` reads the ribbon's `z_arc = 110 km` line in Stage 2c.
- `backend/app/persistence.py` and `backend/app/npz_save.py`: backfill Stage 1a `SlabRibbon` / `ContactFront` columns
  and Stage 2 flags cleanly while keeping pre-Stage-1 saves unseeded (`slab_phase = 0`) and preserving step-scoped
  `_DERIVED_SCRATCH`.
- `backend/app/main.py`, `frontend/src/uiDefaults.ts`: update default `mantle_flow_multiplier` and enable coupled slab
  physics only after Stage 3 acceptance passes.
- Tests:
  - `backend/unit_tests/test_slabs.py`: conservation identity, frozen dip/flat-slab geometry, post-burial velocity
    reversal invariance, true-position/depth detachment & 660 km transfer, coalescing, closed-form sinking/assimilation,
    split/merge volume conservation, worked pull cases.
  - `backend/unit_tests/test_slab_seeding.py` (new): `f_seed` selection, per-front dip/travel-time 660 km / 2,890 km
    split with straddling slices, opening balance, generation bit-identity, deterministic `INITIAL_SLAB_STREAM`,
    premade/painted random draw.
  - `backend/unit_tests/test_cross_section.py`: depth zoom formula (`350`, `700`, `1,400`, `2,890 km`), 660 km/CMB
    horizons, normal/oblique (`26.6°` for `45°` at `60°`)/near-strike apparent-dip cuts, off-plane exclusion, flat-slab
    rendering, detached inventory parcel projection, `show_slabs` toggle.
  - `backend/unit_tests/test_contact_fronts.py`: passive unconditional recording, order-independent onset, asymmetric
    `95%`/`5%` overlap-weighted remapping, interrupted jam persistence across reload, flip as `T_dead` death + new
    onset, spatially binned unfronted removals.
  - `backend/unit_tests/test_torque.py`: `58°` fixture parity, Lallemand/flat-slab pull, front-normalized rotational
    pull & `-K ω` drag torque closure, `200 km + 50 km/Myr` step-mean impulse & changing-load fixture, inherited load,
    no pull on unattached/zero-consumption sides, seeded pull at zero closing, jam symmetry, rung 2 threshold.
  - `backend/unit_tests/test_mantle.py`: `split` straddling-segment load sum, detached/attached (`split` vs.
    `pull_only`) flow convergence, coalescing invariance (`≤ 5%` RMS), slab-only RMS cap scaling, HEALPix snapshot
    invariance, existing warm-up impulse tests.
  - `backend/unit_tests/test_slab_scorer.py`: pre-rotation lineage mapping (seeded-only `0%` fresh, split/merge,
    reattachment after death, empty-fresh-sample fail-closed).
  - `backend/unit_tests/test_persistence.py`: pre-change saves load unseeded and step unchanged; Stage 1 populated save
    10-step load-and-continue bit-identity (incl. interrupted jam); Stage 1 → Stage 2 → Stage 3 continuations.
- Scripts:
  - `bin/debug/trench_persistence.py`, `bin/debug/contact_fronts.py`, `bin/debug/slab_scorer.py`,
    `bin/debug/freeze_rfc0023_heldout.py` (landed);
  - `bin/debug/slab_scorer.py` (new): established-slab age and length share from model `ContactFront`s, with tests in
    `backend/unit_tests/test_slab_scorer.py` for the 150 km boundary, seeded slabs and the empty sample;
  - `bin/debug/g2_slab_eval.py` (historical #1180 runner on PR #1196; Stage 3 evaluation runner built/updated on
    `slab_scorer.py` with paired-cohort enforcement).
- Docs: `docs/simulation-model/plates.md`, `docs/simulation-model/lithosphere.md`, `docs/simulation-model/other.md`,
  `docs/related-work.md` (fronts, ribbons, slab pull, mantle flow, limitations), `docs/architecture.md`,
  `docs/api-reference.md` (`/cross-section` `depth_km` & `show_slabs`), `docs/save-compatibility.md`.

## Assumptions and uncertainty

- **Coupled concentration and flow amplitude vs. geometry are hypotheses (tested jointly in Stage 3).** P1 showed
  persistence alone does not concentrate subduction, and #1180 showed that under static ×4 random flow, `S1` stayed
  `~0.44–0.47` while `A1m -> A1` raised `S1` (`0.307 -> 0.480`) and dropped `S2` (`0.562 -> 0.397`). Stage 3's
  amplitude-matched random, spatially scrambled, and one-sided closing-gated controls separate flow amplitude, slab
  placement, deform couplings, and ribbon memory on the real Stage 2 physics.
- **Cutaway projection is a 2-D slice of a 3-D curved boundary.** Intersecting ~1,250 km front chunks with a
  great-circle plane shows apparent dip (`tan δ_app = |cos θ| tan δ`), so oblique crossings look shallower than true
  dip, and detached parcels within `≤ 250 km` perpendicular distance appear in projection.
- **Consumption stands in for slab area.** Consumption is grained by cells and capped per step (`max_cells`), which
  matters mainly on long steps; `C` and entry `down_dip_length_m` are averaged per ~1,250 km front chunk.
- **Direct ribbon pull vs. initiation resistance.** Under Lallemand shallow dips, young trenches ramp 20–46% more
  slowly than the `58°` proxy without adding explicit lithospheric bending resistance; Gurnis et al.'s initiation
  resistance (`R_peak`, `L_init`) remains available as pull rung 2 in Stage 3 if needed.
- **The initial slab set is chosen by a rule, not by history.** Ranking by floor age and length (or weighted draw in
  premade/painted worlds), the `a₀` exponential prior, and excluding the assimilated `> 173–178 Myr` tail (~16%) are
  explicit design choices; `f_seed` is configurable in Stage 1a and calibrated in Stage 3.
- **Slab dip and arc position rest on weak correlations** (r ≈ 0.5). Dip is frozen per segment at entry / 125 km as a
  tunable parameter rather than a live per-step swivel. Lallemand et al.'s §4.4 shallow-dip medians (`42.5 ± 9.5°`
  oceanic, `27.5 ± 8.5°` continental) and flat-slab volcanic gap sources were verified in #1175.
- **Sinking rates are an order of magnitude.** `v_lm(z)` is a design-choice local velocity law informed in order of
  magnitude by van der Meer et al. (2010, 2018), who distinguish slab-averaged speeds from in-situ rates dipping to
  4–8 mm/yr; `v_um` is a design choice (both given ×0.5 / ×2 sensitivity in Stage 3).
- **Stage 2b's flow depth law is the strongest untested assumption.** At `z_att = 1,000 km`, deep CMB parcels carry
  `~0.6%` of surface-depth strength; Stage 3 tests `z_att` up to `2,000–3,000 km` and `f₀` sensitivity alongside the
  amplitude-matched random and spatially scrambled controls.
- **How an attached slab's weight is shared is open.** The literature divides pull and flow at 660 km while parity
  starts `z_pull` at 212 km; Stage 3 compares `split`, `pull_only`, and `all` so the owner can choose.
- **Ribbons hold ocean floor only; polarity flips are not modelled.** Continental mantle lithosphere goes to
  `slab_inventory` so every ribbon load is `≥ 0`; cumulative non-attached consumption `> 35%` in Stage 3 triggers an
  owner revisit of polarity flips.
- **Scope after RFC 0021.** This RFC supersedes RFC 0021 for initial slabs, pull and mantle flow.
  Stage 3 owns their joint calibration. RFC 0018 owns rift validation under those forces.

## Acceptance criteria

- [x] **G0** recorded (#1173, PR #1183): held-out set frozen and committed (`analysis/rfc0023/heldout-seeds.json`),
      full-stepping seed named (`1208867245`), scorer validated against P1, pre-#1261 A0 baseline scored.
- [x] **G1 & unified boundaries** recorded and met (#1174 PR #1178; #1261 PR #1266 / PR #1269): unconditional
      `ContactFront`s with unified `CollisionPolarity`, fixed v5 slab save tables, `< 2%` density-4 cost.
- [x] **Gate S1a** recorded and met (#1271, PR #1273; Stage 1a shipped: unconditional passive 3-D slabs with frozen per-segment dips and
      persisted jam history, overlap-weighted remapping, true-position/depth transfers, configurable initial seeding
      for new worlds, lower-mantle sinking/assimilation, `1e-9` ledger closure, bit-identical passive generation &
      stepping, `≤ 2%` density-4 cost, 10-step save/reload bit-identity).
- [x] **Gate S1b** recorded and met (#1272, PR #1275; Stage 1b shipped: server-side zoomable `350–2,890 km` cutaway with true apparent
      dip, 660 km / CMB horizons, attached ribbons, detached lower-mantle parcels, and `show_slabs` toggle).
- [x] **Gate S2a** recorded and met (#1277, Stage 2a+2b wired behind independent knobs: manufactured pull, step-mean impulse,
      front-normalized closure, `split` load partition, coalescing-invariance, and scorer lineage tests; `1e-9`
      ledgers; `≤ 5%` density-4 cost (`-8.28%`); refreshed post-#1261 20-seed development A0 baseline).
- [ ] **Gate S2b** recorded and met, or Stage 2c withheld under the fallback ladder.
- [ ] **Gate S3** recorded and met on `20` development seeds (`analysis/rfc0023/stage3-calibration.md`, Candidate 2
      `2e_f072_d140_thr`: `S1 = 0.22–0.25`, `S2 = 0.56–0.62`, `two_sided = 0.003–0.004`, `#998 = 4/7/7/8`,
      `plates = 16.5–20.0`, `land Δ = -0.06/-0.10/+0.15 pp`; clears causal attribution over `amp_random` and
      `scrambled-slab`, and premade Earth watch; established-slab age passes on the 20 development seeds
      (`53.5 / 48.5 Myr` at 150 / 200 Myr against A0's `41.5 / 41.5`); the one-world development full-stepping check
      then in force failed (`S2 = 0.632` against `0.464`), and the 10-seed median check has not been run; mean speed misses the floor at 150 Myr on the development seeds (`2.75 cm/yr`,
      A0 `2.73`); established-slab age passes on the held-out set, while speed fails there, below).
- [x] **Single final held-out scoring (strictly after Candidate 2 freeze `3beb7a4...`; zero design changes after):**
      `20`-seed frozen held-out cohort (`s3-candidate2-heldout-summary.json`, `100 / 150 / 200 Myr` medians vs.
      pre-registered thresholds):
  - [x] S2 `0.551 / 0.617 / 0.524 / 0.501` (`>= max(0.35, dev A0 + 0.15)` at every checkpoint);
  - [x] S1 `0.223 / 0.228 / 0.245 / 0.255` within `0.10–0.30`, and two-sided share `0.000–0.004` (`<= 0.20`);
  - [x] established-slab age `≥ 30 Myr` and `≥ A0` at 150 and 200 Myr, on the 20 development seeds and then on the 20
        held-out seeds with their paired A0 (development `53.5 / 48.5` against `41.5 / 41.5`; held-out, scored once on 2027-01-01,
        `51.0 / 50.5` against `43.0 / 39.0`; the earlier episode-age criterion failed: `4.5 / 5.5 / 6.0 / 7.0 Myr`);
  - [ ] mean crust speed `3.33 / 2.86 / 3.24 / 3.50 cm/yr` (`#998 = 10 / 7 / 8 / 9`, `plates = 16.0–17.0`, land Δ `-0.20/-0.00/+0.27 pp`; `2.86` at 100 Myr is below `3–5`);
  - Reported, not gated: full stepping on held-out world `1208867245` at `50 Myr`: `S1 = 0.212` (`0.218` plates-only), `S2 = 0.643` (`0.488`, `|Δ| = 0.155`), `speed = 3.16 cm/yr`, `ledger rel err = 2.19e-35` (`|Δ| = 0.155` was above the earlier one-world `0.10` limit).
- [ ] Ledgers: live `SlabLedger` identity and `hm_ledger` routed-subduction cross-check close to `1e-9` relative at
      every step; craton and continental-material ledgers stay closed.
- [ ] Step time at density 4 rises by at most 2% (Stage 1a) and 5% (all stages) over post-#1261 `origin/main`.
- [ ] Saves from before the change load unseeded and step unchanged; new Stage 1 worlds save slabs, pass 10-step
      load-and-continue bit-identity, and continue cleanly under Stages 2–3 within depth (`≤ 2,890 km`), size, and
      step-time bounds.
- [ ] Unit tests above pass; affected tests, `ruff`, `bin/quality_check.sh`, and frontend lint/build (for Stage 1b) are
      green.

## Falsification criteria

- **Passive slab tracking breaks conservation or runtime (Stage 1a).** If unconditional Stage 1a ribbons/inventory/sinking
  cannot hold `1e-9` `SlabLedger` + `hm_ledger` cross-check closure, `≤ 5%` unfronted routed volume, `≤ 2%` density-4
  step cost, or load-and-continue bit-identity, fix the carrier/attribution before wiring forces in Stage 2.
- **Coupled slab pull and slab-driven flow still cannot concentrate or drive (Stage 3).** If Gate S3 fails at flow
  rungs 1 and 2 across the pre-registered search — or if the coupled arm passes on absolute metrics only by matching
  amplitude-matched random / spatially scrambled controls within `0.05` `S2` — read the attribution controls:
  - **The amplitude-matched random field passes while the slab field fails, or ties it within `0.05` `S2`:** lowering
    flow amplitude rather than slab placement drove the result. Revise the kernel (or adopt only with explicit owner
    sign-off recording that caveat).
  - **The scrambled slab field performs within `0.05` `S2` of the real slab field:** slab placement carries no
    information and acts only as an amplitude source. Revise the kernel.
  - **One-sided closing-gated / flat pull matches or beats ribbon-depth pull under coupled flow:** ribbon onset memory
    adds nothing beyond one-sidedness; ship pull-onset rung 3 (flat one-sided pull on physical ribbons) and keep the
    ribbon for geometry/flow/arcs.
  - **Both slab-driven and amplitude-matched random fields fail:** the forcing prescriptions tested (attached-flow
    settings, depth law, amplitudes up to the slab cap, `z_pull`) cannot drive or concentrate in this model. Keep
    Stage 1 physical slabs + cutaway (and flow rung 3 if appropriate) and revisit force balance and column buoyancy
    under this RFC.
  - **No density or buoyancy conclusion** is drawn before the force attribution separates pull, deform couplings,
    suction, and resistance.
- **Concentration is only imposed by initial seeding.** If Gate S3 passes on S2 with `f_seed > 0` but fresh trenches
  fail the `≥ 0.30` gate share (or fall under `0.15`, indicating frozen starting seeds), revise seeding or onset rules
  before enabling by default.
- **Speed is bought by removing resistance.** If Gate S3 passes only with the contact brake under 0.2, the slabs are not
  the driver. Revise; do not accept on concentration alone.

## Revision note

- **2027-01-01 — full stepping is judged over 10 worlds, not one (owner decision).**
  - **What the earlier version required:** one development seed full-stepping for 50 Myr with `S2` within `0.10` of
    plates-only, and the same reported against the limit on held-out world `1208867245`.
  - **What the evidence showed** ([`full-stepping-1172.md`](../analysis/rfc0023/full-stepping-1172.md)): on five
    development seeds the difference was `+0.49, +0.17, +0.09, 0.00, -0.01`. Single worlds move as much when only the
    step length changes, so one world can pass or fail by chance.
  - **What changed:** the check is the median difference over 10 development seeds not used in that evidence, within
    `±0.10`. The held-out world is reported and not gated, because there is only one and held-out seeds are scored once.
  - **Limits:** a median of 10 noisy worlds can still miss a small effect or fail by chance. The five-world median
    (`+0.092`) was seen before the rule was chosen and does not count towards it.
  - **Status:** not yet run. Gate S3 stays open.

- **2027-01-01 — held-out established-slab result recorded.** No criterion changed. The frozen Candidate 2 and its
  paired A0 pass at 150 and 200 Myr ([results](../analysis/rfc0023/trench-age-diagnosis-1172.md#20-held-out-seeds)).
  Gate S3's line now also states the development-seed speed miss at 150 Myr, which was already in
  [`stage3-calibration.md`](../analysis/rfc0023/stage3-calibration.md). Gate S3 stays open.

- **2026-12-31 — no gate on step length (owner decision).**
  - **What the earlier version required:** before the held-out seeds, five development seeds at 2 Myr within 15% of
    1 Myr on `S2`, `S1`, trench age and mean crust speed; Gate S2b also had a 2 Myr step check.
  - **What the evidence showed** ([`step-check-1172.md`](../analysis/rfc0023/step-check-1172.md)): on Candidate 2, 6 of
    16 five-seed medians differ by more than 15%, while single worlds differ much more, mostly in both directions.
  - **Why it was removed:** the owner rejects the premise that coupled processes give the same outcomes at different
    step lengths. [RFC 0028](0028-resolution-aware-processes.md) asks for that variation to be measured and reported
    where feedback changes the forcing.
  - **What changed:** 2 Myr results are reported and not gated, at Gate S3 and Gate S2b. Manufactured tests with a known
    answer keep their step-length limits, and the full-stepping check is unchanged.
  - **Held-out run (owner permission):** the development full-stepping check still fails. The owner permits the one
    established-slab age scoring of the frozen Candidate 2 and its paired A0 on the held-out seeds anyway. No tuning may
    follow from it, and the check is not waived for Gate S3.
  - **Not settled:** crust speed at 200 Myr is lower at 2 Myr in all five worlds. This may be a real step effect.
  - **Also updated:** Gate S3's line records the 20-seed established-slab result, and no longer lists the development
    full-stepping check as cleared (`0.632` against `0.464`). Gate S3 stays open.

- **2026-12-31 — after the [#1172](https://github.com/adubey/mantle-bloom/issues/1172) trench-age diagnosis.**
  - **What the earlier version required:** all-fronts trench age `≥ A0` and fresh-only trench age `≥ 30 Myr` at 150 and
    200 Myr, both measured as consumption-episode ages on the scorer's offline fronts.
  - **What the evidence showed** ([`trench-age-diagnosis-1172.md`](../analysis/rfc0023/trench-age-diagnosis-1172.md),
    three development seeds, up to 150 Myr): the episode age ranks Candidate 2 below the control
    (`5 / 4 / 4` against `10 / 8 / 8 Myr`), while the model's own fresh slabs are about `20 Myr` old in both. On the one seed checked, most Candidate 2 slabs that went silent had consumed under `150 km`.
  - **What changed:** both conditions are replaced by one: established-slab age (fresh slabs with `C ≥ 150 km`, dated
    from first consumption) `≥ 30 Myr` and `≥` the paired A0 control's. Episode ages are still reported. No model code
    or knob changes.
  - **Limits:** the measure was chosen after seeing the three-seed results. The control passes it too (`38 / 39 / 34`
    against Candidate 2's `48 / 47 / 51 Myr`), so it guards trench life and does not credit slabs.
  - **Held-out set:** the frozen Candidate 2 has been scored on it once, but not on this measure, and the measure was
    chosen from development seeds only. Approving this revision allows one more scoring of the unchanged candidate and
    its paired A0 for this measure alone, after it passes on the 20 development seeds. No tuning may follow from it.
  - **Ticks corrected:** Gate S3, the held-out speed line and the held-out full-stepping line were ticked although their
    own numbers miss the thresholds (`2.86 cm/yr` at 100 Myr; `|ΔS2| = 0.155`). They are now unticked. This revision
    does not waive either miss.
  - **Impact:** Gates G0, G1, S1a, S1b and S2a are unchanged. Gate S3 reopens. `slab_scorer.py` needs the new measure.

- **2026-12-18 — proposed by [PR #1270](https://github.com/adubey/mantle-bloom/pull/1270) after #1180 G2 failure and #1261 unified boundaries (owner direction, 2026-12-17/18).**
  The original 2026-12-06 RFC sequenced implementation as Phase 1b/1c (one-sided `C / L_sink` slab-pull proxy + initial
  seeding + warm-up) gated by G2 on subduction concentration (`S1`, `S2`) *before* Phase 2a ribbon geometry and Phase 3
  slab-driven mantle flow, while static ×4 random flow remained active underneath.
  - **What the evidence showed:**
    - In [#1180](https://github.com/adubey/mantle-bloom/issues/1180) (draft PR #1196;
      [`analysis/rfc0023/g2-diagnosis-1180.md`](../analysis/rfc0023/g2-diagnosis-1180.md) and compact evaluations
      `g2-10seed-evaluation.json`, `g2-mvp-sticky-evaluation.json`, `g2-mvp-combo-evaluation.json`,
      `g2-mvp-buoyancy-evaluation.json`), `SlabLedger` and the corrected `hm_ledger` routed-subduction cross-check closed
      to `~1e-14` and two-sided pulling dropped to `~0.000`, but all 3/3 gate iterations (RFC knob sweeps over `T_dead`,
      `f_seed`, warm-up, and `L_sink`, plus both pre-authorized Phase 1 fallback rungs) and three post-budget MVP
      repairs left `S1` pinned near `~0.44–0.47` (gate `0.10–0.30`), fresh-only trench age at `10–15 Myr` (`< 30 Myr`),
      and mean speed `+31–54%` over A0. On default 10-seed A4 (`g2-10seed-evaluation.json`), the evaluator's
      `memory_does_not_concentrate` flag was `false` (`ΔS2 = +0.105 / +0.176 / +0.132`), whereas
      `memory_adds_nothing_beyond_one_sided` and `initial_slabs_dont_survive` both fired (`true`), with `A1m -> A1`
      moving 200 Myr `S1` from `0.307` to `0.480` and `S2` from `0.562` down to `0.397` (`memory_does_not_concentrate`
      fired only in the post-budget combo MVP, and matched 10-seed buoyancy `ΔS2` at 200 Myr was `-0.00136`).
    - On 2026-12-17/18, [#1261](https://github.com/adubey/mantle-bloom/issues/1261) (PR #1266 / PR #1269;
      [`analysis/issue1261/`](../analysis/issue1261/README.md)) completed persistent `ContactFront`s unconditionally on
      every world with unified `CollisionPolarity` and front-backed boundary lengths, reducing 200 Myr plate count from
      `70.2` to `52.4` (`-25.4%`) due to restored oblique boundary drag and touching every backend file PR #1196 edited.
    - Literature prerequisites for Phase 2 (`Lallemand et al., 2005` §4.4 shallow dips and flat-slab volcanic gap sources)
      were verified in #1175 (PR #1177).
  - **What changed (owner decision, distinct from original falsification Rule 1):** Re-staged the remaining work into
    **Stage 1 (MVS)** split into **Gate S1a** (unconditional passive 3-D slabs with frozen per-segment dips, persisted
    jam history, overlap-weighted remapping, true-position/depth transfers, configurable initial seeding for new worlds
    while pre-Stage-1 loaded saves stay unseeded, and lower-mantle sinking/assimilation) and **Gate S1b** (server-side
    zoomable `350–2,890 km` cutaway rendering slabs at true apparent dip `tan δ_app = |cos θ| tan δ`); **Stage 2**
    (direct ribbon pull with step-mean extrapolation and front-normalized weights, independent `slab_couplings_enabled`
    flag, slab-driven mantle flow with fixed `k_suction_ref` and exact `split` load partition, post-#1261 A0 refresh,
    and optional Stage 2c arcs); and **Stage 3** (pre-registered 3-iteration coupled calibration with pass/fail
    attribution controls before single final held-out scoring).
  - **Criteria changes:**
    - *G2 (Phase 1-only concentration gate) → Gate S1a (passive 3-D slabs) + Gate S1b (zoomable cutaway) + Gate S2a
      (force/flow wiring + post-#1261 dev A0 refresh) + Gate S3 (coupled calibration + attribution gate):* Previous G2
      tested Phase 1 pull alone under static ×4 random flow. Splitting passive object model (S1a), visualization (S1b),
      wiring (S2a), and coupled calibration (S3) lets physical slabs ship and be inspected first, then tests
      concentration, flow amplitude vs. geometry, and one-sided vs. memory pull together.
    - *Phase 1b `C / L_sink` ramp → Stage 2a direct ribbon-depth pull:* Previous Phase 1b built an interim `C / L_sink`
      proxy; Stage 2a goes directly to ribbon-depth pull (`Δz / sin 58° == C` on uniform `58°` fixed-width fixtures;
      20–46% slower physical onset under Lallemand shallow dips), retaining step-mean extrapolation for `dt ≤ 2 Myr`.
    - *v5 save schema:* Explicitly extended in Stage 1a (`SlabRibbon`: `down_dip_length_m`, `dip_shallow_rad`,
      `dip_deep_rad`; `ContactFront`: `jam_break_age_years`, `last_jam_years`) with `_backfill_added_fields` and a
      10-step save/reload bit-identity gate rather than claiming zero further stored fields.
    - *`hm_ledger` closure check:* Clarified as the routed-subduction cross-check
      (`routed_subduction_m3 == hm_ledger["oceanic_and_deep_subduction"]` to `1e-9` relative).
    - *Paired A0 controls & strict held-out isolation:* Added post-#1261 development A0 refresh in Gate S2a, enforced
      paired controls per cohort, moved iterative 2 Myr and 50 Myr checks onto development seeds, and reserved
      `analysis/rfc0023/heldout-seeds.json` + `1208867245` + paired held-out A0 for a single final scoring after freeze.
    - *Attribution pass/fail inside Gate S3:* Required the coupled arm to beat amplitude-matched random and spatially
      scrambled controls by `≥ +0.05` `S2` at 150 & 200 Myr (or explicit owner sign-off).
  - **Review fixes (PR #1270, Claude Opus, Codex Astra 6.3, and Muse Wonder reviews):** Added Stage 1a/S1b split,
    explicit v5 geometry/jam fields, frozen per-segment dips, true-position/depth transfers and spatial unfronted
    binning, overlap-weighted remapping, corrected apparent-dip formula (`tan δ_app = |cos θ| tan δ`) and zoom mapping,
    per-front travel-time seeding cutoffs, step-mean pull/drag extrapolation and front-normalized weights, fixed
    `k_suction_ref` and slab-only RMS cap, exact `split` load partition and `f_pull`/`slab_drag_scale` knobs,
    pre-registered 3-iteration Stage 3 search + compute estimate, exact `#1180` falsification flags, attribution pass/fail
    gate + `slab_couplings_enabled` separation + `A1m`-equivalent arm, scorer pre-rotation lineage contract, strict
    held-out isolation, and legacy-save unseeded policy.
  - **Impact summary (see [PR #1270](https://github.com/adubey/mantle-bloom/pull/1270) body for full table):** G0 (#1173),
    G1 (#1174), Phase 1d (#1175), and unified boundaries (#1261) stand **Unchanged** (with A0 refreshed in S2a); #1180
    and draft PR #1196 are **Superseded** by Stage 1–3 sub-issues (preserving `slab_seeding.py` and the archived
    `analysis/rfc0023/g2-*` records); RFC 0021 remains paused and aligns with Stage 3 calibration.

## References

- <a id="ref-bird2003"></a>Bird, P. (2003). An updated digital model of plate boundaries. *Geochemistry, Geophysics, Geosystems*, 4(3), 1027. [doi:10.1029/2001GC000252](https://doi.org/10.1029/2001GC000252)
- <a id="ref-conrad2002"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2002). How mantle slabs drive plate tectonics. *Science*, 298(5591), 207–209. [doi:10.1126/science.1074161](https://doi.org/10.1126/science.1074161)
- <a id="ref-conrad2004"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2004). The temporal evolution of plate driving forces: Importance of "slab suction" versus "slab pull" during the Cenozoic. *Journal of Geophysical Research*, 109, B10407. [doi:10.1029/2004JB002991](https://doi.org/10.1029/2004JB002991)
- <a id="ref-forsyth1975"></a>Forsyth, D., & Uyeda, S. (1975). On the relative importance of the driving forces of plate motion. *Geophysical Journal International*, 43(1), 163–200. [doi:10.1111/j.1365-246X.1975.tb00631.x](https://doi.org/10.1111/j.1365-246X.1975.tb00631.x)
- <a id="ref-gurnis2004"></a>Gurnis, M., Hall, C., & Lavier, L. (2004). Evolving force balance during incipient subduction. *Geochemistry, Geophysics, Geosystems*, 5, Q07001. [doi:10.1029/2003GC000681](https://doi.org/10.1029/2003GC000681)
- <a id="ref-gutscher2000"></a>Gutscher, M.-A., Spakman, W., Bijwaard, H., & Engdahl, E. R. (2000). Geodynamics of flat subduction: Seismicity and tomographic constraints from the Andean margin. *Tectonics*, 19(5), 814–833. [doi:10.1029/1999TC001152](https://doi.org/10.1029/1999TC001152)
- <a id="ref-lallemand2005"></a>Lallemand, S., Heuret, A., & Boutelier, D. (2005). On the relationships between slab dip, back-arc stress, upper plate absolute motion, and crustal nature in subduction zones. *Geochemistry, Geophysics, Geosystems*, 6, Q09006. [doi:10.1029/2005GC000917](https://doi.org/10.1029/2005GC000917)
- <a id="ref-lithgowbertelloni1998"></a>Lithgow-Bertelloni, C., & Richards, M. A. (1998). The dynamics of Cenozoic and Mesozoic plate motions. *Reviews of Geophysics*, 36(1), 27–78. [doi:10.1029/97RG02282](https://doi.org/10.1029/97RG02282)
- <a id="ref-liu2010"></a>Liu, L., Gurnis, M., Seton, M., Saleeby, J., Müller, R. D., & Jackson, J. M. (2010). The role of oceanic plateau subduction in the Laramide orogeny. *Nature Geoscience*, 3, 353–357. [doi:10.1038/ngeo829](https://doi.org/10.1038/ngeo829)
- <a id="ref-syracuse2006"></a>Syracuse, E. M., & Abers, G. A. (2006). Global compilation of variations in slab depth beneath arc volcanoes and implications. *Geochemistry, Geophysics, Geosystems*, 7, Q05017. [doi:10.1029/2005GC001045](https://doi.org/10.1029/2005GC001045)
- <a id="ref-vandermeer2010"></a>van der Meer, D. G., Spakman, W., van Hinsbergen, D. J. J., Amaru, M. L., & Torsvik, T. H. (2010). Towards absolute plate motions constrained by lower-mantle slab remnants. *Nature Geoscience*, 3, 36–40. [doi:10.1038/ngeo708](https://doi.org/10.1038/ngeo708)
- <a id="ref-vandermeer2018"></a>van der Meer, D. G., van Hinsbergen, D. J. J., & Spakman, W. (2018). Atlas of the underworld: Slab remnants in the mantle, their sinking history, and a new outlook on lower mantle viscosity. *Tectonophysics*, 723, 309–448. [doi:10.1016/j.tecto.2017.10.004](https://doi.org/10.1016/j.tecto.2017.10.004)
- <a id="ref-vanhunen2011"></a>van Hunen, J., & Allen, M. B. (2011). Continental collision and slab break-off: A comparison of 3-D numerical models with observations. *Earth and Planetary Science Letters*, 302(1–2), 27–37. [doi:10.1016/j.epsl.2010.11.035](https://doi.org/10.1016/j.epsl.2010.11.035)
