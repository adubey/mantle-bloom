# RFC 0023: Plates are pulled by slabs that exist: persistent boundaries, slab ribbons and slab-driven flow

- **Status:** Accepted (2026-12-06)
- **Date:** 2026-12-06
- **Tracking issue:** #1172
- **Related:** #1170 (the exploration this RFC comes from; its
  [Exploration summary](https://github.com/adubey/mantle-bloom/issues/1170) and
  [`analysis/issue1170/`](../analysis/issue1170/README.md)),
  #1134 (contact fronts; closed 2026-12-06 and absorbed as Phase 1a), #995 and #998 (why RFC 0021 paused), #957 (RFC
  0021 tracking), #942 (force breakdown), #318, #315 and #320 (collision polarity and crust transfer), #177 (arc-budgeted
  margin retreat); RFCs [0021](0021-plate-force-calibration.md) (plate forces; this RFC is its alternative C and supplies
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
- **`L_sink` (250 km) and `L̄`.** `L_sink` is the `C` at which pull is full, as today. `L̄` is the average of
  `min(C, L_sink)` over one step, which is what pull actually uses.
- **Attached side.** The plate whose slab hangs from it. It is the one side of a front that pulls.
- **Ribbon.** The record of ocean floor that went down at a trench, kept as slices, one per million years.
- **Inventory.** Slab no longer attached to a plate: detached, deeper than 660 km, or removed where no front
  was. It sinks slowly and, from Phase 3, drives mantle flow.
- **Opening balance.** The slab volume a world already holds when it is created.
- **Pull depth (212 km).** Slab above this depth pulls its plate directly. See the figure below.
- **Detachment and jam.** A jam is a continent arriving at a trench and stopping it. Detachment is the slab breaking
  off its plate.
- **Trench system.** Neighbouring fronts of the same plate pair, treated together when choosing initial slabs.
- **Saturation.** A step in which Phase 3's flow cap had to scale the slab-driven flow down.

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
    slab and plate. This RFC follows that behaviour on the owner's decision of 2026-12-06. A source quoting the volcanic
    gaps is to be cited before G3b; the abstracts checked here do not state them. A reviewer reports that Pérez-Gussinyé
    et al. (2008), on Andean volcanic and elastic-thickness data, supports it. That is to be verified before use.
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
non-physical flow amplitude reaches Earth's coherence. RFC 0021 is paused for revision. A does not address where
subduction concentrates.

**B. Persistent boundaries only (#1134 as filed).** This gives boundaries identity and geometry and changes the
consumers to read them. It is cheap and buildable. Alone it does not change what pulls: P2 found almost the same
closing share, and P1 found the UI default's trenches already last.

**C. Fully layered lithosphere.** This allows more than one plate column at a location, so a slab is real stacked
material. It is the most physical option, but every per-node field, ledger and renderer assumes one surface plate per
location. It is out of scope unless the slab ribbons below prove insufficient.

**D. Slab memory, initial slabs and slab-driven flow, staged (recommended).**
- **Phase 1 (the MVS).**
  - Persistent contact fronts remember how much plate has actually gone down at each trench, and on which side.
  - Only that side pulls, and its pull ramps with the consumed length, so a new contact must be forced through its
    first few hundred km before it pulls in full.
  - Each trench also records what went down, as its slab ribbon, so the material stays in the model and in saves.
  - A new world starts with slabs at a concentrated set of trenches, and an exogenous warm-up pressure stands in for
    the flow those slabs would drive.
- **Phase 2.** The ribbon takes on geometry and physics: a dip, pull from the slab's real depth, detachment, and the
  arc's position.
- **Phase 3.** Mantle flow driven by the slabs, replacing the random centres and their ×4, with assimilation.

Each phase ships alone and is gated alone.

**Recommendation: D.** It puts the missing state in the model, first as the cheapest physically grounded piece. Each
later phase replaces a stand-in from the phase before: the warm-up pressure is replaced by slab-driven flow, and the
fixed sink length by a ribbon's real depth. The owner chose on 2026-12-06 to start worlds with subducted slabs, to allow
an exogenous warm-up pressure in the MVP, to include all three phases in this RFC, to keep ribbon data in saves, to
follow Earth's flat-slab arc behaviour, and to assign initial slabs at random in premade and painted worlds. After round-3 review it also chose: an attached
slab's weight is divided between pull and flow so no part is counted twice, with the literature's split (attached slab
pulls only) kept as a setting the owner can pick; initial slabs hold only what fits above 660 km in the ribbon; and
polarity flips are not modelled.

## Design

### Order within a step (with `slab_memory` on)

`world.step_world_progress` runs the motion solve before the collision-polarity prepass, and the deform pass after it.
Slab state is read and written at fixed points in that order:

![Five boxes in a row: motion solve, prepass, deform, commit, topology, each with what it reads and writes, and a return arrow showing that decisions at commit act from the next step.](figures/0023-step-order.svg)

1. **Motion solve** (`torque.shift_plates_quasistatic`, now given the step length).
   - **What it reads.** The fronts as the previous step left them. Each band node finds its front, and the pull reads
     that front's attached side.
   - **What it stores.** The pull and drag lengths it used, on each front side (`L̄_solve` in Phase 1), and the warm-up's
     step-mean weight. They are cleared at the end of the step, and listed with the other derived scratch
     (`npz_save._DERIVED_SCRATCH`, `persistence._drop_derived_caches`).
   - **Everything else is frozen.** Clocks, attachment and `C` are not changed here.
2. **Prepass** (`collision_polarity.observe_contacts`). Plates have moved and none has deformed. Fronts are rebuilt
   from the moved geometry and matched to the stored ones (Phase 1a). Geometry (normal, length, class) is updated. Slab
   state is carried by identity, not grown.
   - **Polarity evidence.** The prepass also records slab and arc polarity evidence. With `slab_memory` on, it reads the
     front's attached side for slab evidence. Arc evidence keeps today's band until Phase 2b switches it to the
     ribbon's arc band, attributed to the front's other plate, so G3b gates it.
3. **Deform** (`_retreat` inside each plate's `deform()`). Each cell that goes down the trench is attributed to the
   front side it went down at, using the `subducted = removed & ~donors` mask that `record_sink_by_mask` books. Terrane
   donors, docked plateau patches and suture donors are therefore excluded.
   - **Oceanic-coded cells** add their area to that side's consumption tally, and their volume and entry data to its
     ribbon tally.
   - **Continental cells** (#177 margins, or a continent following its slab) add their mantle lithosphere to the
     inventory, at the surface. They add nothing to `C` or the ribbon, so a ribbon holds ocean floor only and every
     load in it is positive.
   - **A cell with no front side** within the match distance (an interior carve, or a band node no front covers) goes
     to an `unfronted` tally.
4. **Commit** (`collision_polarity.finish_deform_pass`, which now takes the step length). The step's tallies grow `C`,
   ribbons and the inventory under the attachment rule (Phase 1b). Clocks advance, and every time stamped here is the
   step's end, `t₀ + dt`, so a long step followed by a short quiet one is not read as a long silence. Thresholds
   crossed in this step take effect from the next motion solve: detachment and trench death.
5. **Topology.** Inside `merge_split.apply_topology_changes`, fronts are re-homed for merges, removals and
   defragmentation, through a new `collision_polarity` hook. This runs before `rift_damage.damage_pass`, which runs
   within it. `collision_polarity.end_topology` then re-homes them for splits. Both happen before the gap fill, which
   doesn't change plate ids.

So the pull in a step reads the slab as it was at the end of the step before: a one-step lag, accepted, and pinned by a
unit test. Thresholds also act a step late, never partway through one. The rift-line load (`rift_damage.force_inputs`)
reads each front side's `L̄_solve`, so it sees the forces the solve used, not the committed state. Callers outside a
step (renders, `cross_section`, generation's read-only solves) use `min(C, L_sink)` and the instantaneous warm-up
weight. Fronts use their own KD-trees, not `BoundarySearchCache`, so building them cannot change cache reuse in the
force or deform passes.

**What Phases 2 and 3 add to this order.**
- **Dip** (Phase 2) is computed at commit, from the overriding plate's trench-normal velocity in that step's solve, and
  read by the next step's solve. It never depends on a velocity the same solve is still finding.
- **The flow snapshot** (Phase 3) is built at the start of a step, before the motion solve, from the inventory and
  ribbons as committed at the end of the step before. Everything in the step reads that snapshot.
- **Sinking and assimilation** (Phase 3) advance at commit, with the other state, over the step's `dt`.

Each of these lags is pinned by a unit test, as Phase 1's is.

### Phase 1a: persistent contact fronts (no behaviour change)

![A boundary between two plates cut into four fronts, each with its attached side, and the same fronts matched after the plates move.](figures/0023-front-chunking.svg)

**What a front is.** A `ContactFront` (new) is one paired segment of boundary between two plates. Stage A
(#1261) unified `CollisionPolarity` directly onto `ContactFront.polarity` (backfilled on v5 saves);
the remaining schema is fixed so later phases add no further stored fields (see Saves). It holds:
- an id, and both plate ids, with side A the lower plate id, so the normal's sign is reproducible;
- each side's band nodes in that plate's local frame, as two point arrays (`side_a_points`, `side_b_points`);
- a unit normal from side A to side B, and a length in m, counted once for the interface;
- its contact age (years since the pair first touched here), and its class (convergent, divergent or transform, from
  relative motion along the normal);
- the **attached side** (A, B or none), and for each side:
  - the consumed length `C` (m);
  - the onset time, the last consumption time, and whether the side descends from an initial slab;
  - the last step's consumption rate (m/yr);
  - `L̄_solve`;
- the Phase 2 jam clock, and an inactive-since time for a front not matched this step.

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
- **Two chunks claiming one front.** The larger overlap keeps the id. The other takes a new id, copies the parent's
  onset, attachment and `C`, and takes its share of the parent's ribbon by along-strike share. `C` is a length per unit
  of trench, so copying it double-counts nothing; ribbon volume is divided, never copied.
- **Fronts merging.** The merged front takes the attached side, onset and lineage (descent from an initial slab) of its
  longest attached part, the length-weighted mean `C` of the parts attached on that same side, and their ribbons
  coalesced by entry window (below).
  - **Opposite sides.** A part attached on the other side has its ribbon detached to the inventory where it lies, and
    its `C` dropped. One plate's slab therefore never pulls the other plate.
  - **Onset and lineage from the longest part, not the earliest.** Otherwise one old part would make every merged
    front look old, which is the saturation P1's track-birth metric showed.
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

### Phase 1b: pull reads the slab that exists, on one side

**Why consumption, not convergence.** The memory counts plate that has actually gone down, from the oceanic cells
`_retreat` removes. It does not count closing motion `v_n × dt`.
- **What convergence would get wrong.** Closing motion keeps accumulating where nothing is consumed: at a contact
  jammed by continental crust, where #177's arc budget caps a margin's retreat, and against a craton edge. That would
  grow pull from a slab that does not exist, which is the defect P1 measured: 16–35% of pulling bins had no consumption
  nearby.
- **What consumption gives.** Phase 1 already fills the ribbon from the same cells, so the volume has one owner.
- **Its cost: grain.** Consumption arrives in whole cells. At density 1 a cell is 125 km across, so a 1,250 km front
  that loses one cell gains 12.5 km of `C`.
- **Its cost: the cell cap.** `_retreat` peels at most `max_cells` per plate per step:
  - **The cap.** 400 cells, 6.25 M km², at density 1; 800 cells, 3.1 M km², at density 4.
  - **A fast trench.** One 10,000 km long closing at 10 cm/yr consumes 1 M km² per Myr.
  - **When it binds.** Only for fast plates on long steps. Where it does, `C` errs short: the model sees a younger
    slab than the kinematics imply, never one that isn't there. G1 reports how often it binds.

**One attached side per front.**
- **`C` in units.** `C_X(t + dt) = C_X(t) + ΔA_X / L_front`. `ΔA_X` is the oceanic-coded area `_retreat` removed at side X
  this step, and `L_front` is the front's length (m, each interface counted once) as built in this step's prepass. `C` is
  a stored length. It does not change when a front later lengthens or shortens, and a merge takes the length-weighted
  mean.
- **Onset.** The first side to consume plate becomes the attached side. This is decided at commit, from the step's
  tallies once the whole deform pass is done: the side with more consumed area. A tie is broken by the older floor
  (RFC 0021's B.4b rule), then by the lower plate id. It does not depend on the order plates deform in, which is
  shuffled. A seeded front starts attached on its down-going side (1c).
- **The other side.** It can still lose cells, as at an ocean–ocean contact where both plates lose floor. Their volume
  goes to the inventory at their location, as slab with its entry data, not to a second ribbon. That side adds nothing
  to `C` and does not pull.
- **Flips are not modelled** (owner's decision, 2026-12-06). On Earth a trench can jam and a new one start with the
  opposite polarity. Reviews of subduction initiation describe such a reversal as one of the commoner ways a new zone
  starts, and a source is to be cited if a follow-up takes it up. Here there is no special rule:
  - while the old trench is attached, the other side's consumption goes to the inventory and does not pull;
  - once the attached side has been silent for `T_dead`, the front dies and its ribbon detaches;
  - the next consumption then starts a new attachment, on whichever side consumes, with `C` = 0 and an empty ribbon.

  A flipped trench therefore waits up to `T_dead` before it pulls. G2 reports the share of consumed area on non-attached
  sides, so the cost of leaving flips out is measured.
- **Death and detachment.** An attached side with no consumption for `T_dead` (10 Myr), while its jam clock is not
  running, detaches (in Phase 1 its ribbon simply moves to the inventory). Its `C` resets, and the front has no attached
  side until consumption starts again.
- **Fallback.** Rung 2's per-bin memory follows the same contract, per bin.

**Who pulls.** With `slab_memory` on, a band node pulls when:
- it is on the attached side X of a front, with `C_X` > 0;
- its crust goes down (`torque.down_going_crust`);
- its contact is not diverging (`torque._jam_contact`, the test RFC 0021's geometric option uses).

This replaces `subducting_boundary_mask` and RFC 0021's B.4 options for that world.
- **No speed gate.** The 1 cm/yr gate no longer decides, so a slab that exists keeps pulling at a stalled contact,
  which is what B.4 aimed at. Seeded slabs also pull at t=0, when every plate is at rest.
- **Continents behind a slab, and the mirror reads.** `torque.slab_attached_continent` marks continental nodes as forced
  down only on the attached side. The same rule applies wherever the attached side is read: the deform pass's
  forced-down set (`down_going_crust`, `forced_down_mask`, `jam_mask`), from the previous step's fronts; the upper plate's
  `behind_slab` in `torque.contact_jam_factor`; `lithosphere_plate.boundary_context`'s terrane donor mask; and the
  contact brake's opposite-side inference. Both plates therefore see the same jam, including after the last ocean cell
  at a contact is consumed. This also changes which cells `_retreat` can remove on the non-attached side.

**Pull and drag.** Per node,

    F_pull = max(B, 0) × L̄_X × ds × f_pull        (N)
    K_drag uses L̄_X × ds in place of SUBDUCTION_LSINK_M × ds

- `B` is today's `column_buoyancy_pa`, with RFC 0021's force column where that is on, and `f_pull` its pull fraction.
- `L̄_X` is the step mean of `min(C_X(t), L_sink)`, with `L_sink` = `SUBDUCTION_LSINK_M` (250 km). `C_X(t)` is
  extrapolated from the side's last consumption rate `r_X`: `L̄_X = (1/dt) ∫₀^dt min(C_X + r_X t, L_sink) dt`, in
  closed form.
  - **When the extrapolation applies.** Only when `dt` is at most 2 Myr, and the contact was neither jammed nor
    diverging at the last commit. Otherwise `L̄_X = min(C_X, L_sink)`, so a long step cannot jump a slab to full length
    on a forecast.
- Sunk-slab drag (`slab_drag_coefficient_matrix`) acts on the same nodes, through `slab_drag_nodes` and its form, and
  scales with the same `L̄_X`. A short slab has less area to shear against the mantle. Pull and drag scale together, so
  for a slab alone the terminal trench-normal speed does not change with length. The ramp acts through the balance with
  basal drag, ridge push, the flow and the contact brake. G2's speed criterion is read with that in mind.

**Scale check.**
- **A worked example.** A front side with `C` = 100 km, ignoring extrapolation, pulls 100 / 250 = 40% of a mature slab's
  pull and drags 40% as much. At `C` ≥ 250 km it pulls and drags in full, as today.
- **Mature trenches.** A trench that has consumed at least 250 km pulls exactly as today. Mature pull averages
  2.9×10¹² N/m in RFC 0021's G0.
- **New trenches.** At Gurnis et al.'s 100–150 km transition, a ramped slab pulls 40–60% of that, 1.2–1.7×10¹² N/m.
  That is below their 2–3×10¹² N/m peak resistance, so the ramp is consistent with a forced start. It is not a force
  balance, though: the model has no bending resistance, so anything that pushes a contact through 250 km makes it pull.
- **A 2-D figure on 3-D trenches.** Gurnis et al.'s figures are per metre of trench from 2-D models. Applying them along
  the model's trenches is an extrapolation.
- **Ramp duration.** At 5 cm/yr the ramp takes 5 Myr; at 1 cm/yr, 25 Myr. Under ×4 flow, plates move at Earth-like
  speeds of several cm/yr (#998), so a contact the flow drives gets through the ramp in under 10 Myr. That is the main
  risk to concentration (G2), and rung 2 of the ladder below adds the missing resistance.

**Why this could concentrate.** Three effects, which G2 separates:
- only one side pulls, removing the second side at about four in five pulling contacts;
- a contact pulls only after plate has gone down there;
- it pulls in full only after 250 km.

Trenches that are fed keep pulling. This is the hypothesis Phase 1's gate tests.

### Phase 1c: the initial world starts with slabs

At generation, after `initial_rock_ages.assign_initial_rock_ages`, a seeding pass (new) builds the fronts on the
starting layout and chooses which of them are already subduction zones.
- **When it runs.** Only when the generation request asks for `slab_memory`, a new generation parameter whose default is
  the module constant `SLAB_MEMORY_FOR_NEW_WORLDS`. Gate runs pass it at generation, not through `world_knobs` after it,
  so gate worlds and user worlds take the same path.
- **What it cannot see.** It runs after the read-only rock-age solve, so that solve does not see the warm-up.

1. **Candidates.** Fronts with an oceanic side, whose down-going side follows RFC 0021's B.4b rule: the older floor
   (`node_created_years`) goes down, and an undated side counts as older. With equal ages, the side with the longer
   oceanic length goes down. A candidate must not be diverging under the read-only motion solve.
2. **Choice.**
   - **Random worlds** rank candidates by down-going floor age times front length. Old floor is the densest, and Earth's
     longest trenches consume old floor. Their t=0 solve reflects the random flow alone (#998), so its closing rate
     only breaks ties.
   - **Premade and painted worlds** (Earth, Pangaea, #1161) assign their initial slabs at random. Their inputs carry no
     slabs. The draw is weighted by front length times closing rate under the fitted mantle (floored at zero, so a transform
     contact has weight zero), which reproduces the input motions. Candidates are sorted by plate pair and then along
     their trace. Each gets the key `u^(1/weight)`, with `u` from the `INITIAL_SLAB_STREAM` stream, and they are taken in
     decreasing key order until `f_seed` is reached. Gate and user worlds therefore reproduce.
   - **No warm-up for these worlds.** Their fitted flow already drives their plates, and a 5 cm/yr downwelling at
     each initial slab would distort the motions it was fitted to reproduce. They skip Phase 1d.
   - Pangaea's `pangaea_ridge_trench_candidates` are random ocean points for downwellings, not plate boundaries, so they
     are not used.
3. **Select** until the seeded length reaches `f_seed` of the world's total front length, each interface counted once
   as PB2002 counts it (design choice: 0.20, Earth's 0.197).
   - **Trench systems.** Neighbouring candidates of the same plate pair form one trench system and are taken together,
     so a trench is not left with holes in its middle.
   - **Overshoot.** The system that crosses `f_seed` is cut at a front boundary, taking fronts in order along its trace
     from one end, so the seeded part is one contiguous run and the seeded share lands between `f_seed` and `f_seed`
     plus one front.
   - **Shortfall.** If the candidates total less, all are seeded.
   - G2 reports the share actually seeded.
4. **State.** Each selected front starts attached on its down-going side and **mature**, with `C₀ = L_sink`, so it pulls
   in full from t=0.
5. **Initial slabs and their age.** Each trench system draws an initial age `a₀` from an exponential with a median of
   66 Myr, clipped to [10, 200] Myr.
   - **Why per system.** The median follows "half began in the Cenozoic", a count of systems on Earth, so the draw is
     per system, not per front, and is a weak prior.
   - **What `a₀` builds.** The slab is back-filled at `v_seed` (design choice: 5 cm/yr) for `a₀`, one slice per Myr,
     each with the down-going floor's `Hm` and its load. It is laid down the trench's shallow and deep dips (Phase 2's
     rung 1), so each slice has a depth. Nothing in Phase 1's forces reads it.
   - **Only what fits above 660 km goes in the ribbon.** At 5 cm/yr a slice reaches 660 km after about 16 Myr, which is
     about 816 km along the dip. Older slices go into the inventory, at the depth the sinking law (Phase 3, `v_lm`) gives
     them, counting from the time they crossed 660 km. The law takes about 174 Myr in all to reach 2,890 km (16 Myr to
     660 km, 59 more to 1,700 km, 99 more to 2,890 km). A slice older than that is already assimilated and is left out
     of the opening balance. A median system (66 Myr) therefore has about 800 km of ribbon and about 50 Myr of slab in
     the inventory. A 200 Myr system has 16 Myr in the ribbon and 158 in the inventory. Placing 3,300 km of coherent
     ribbon, or up to 10,000 km, would put most of it far below 660 km on day one.
   - **Load uses the force column the world runs with.** Slice loads use age-cooled `Hm` where `age_force_column` is on.
     That flag and RFC 0021's force settings are applied after generation today, so the seeding pass takes them as
     generation parameters, and gate runs and the UI pass them at generation.
   - **Booking.** The ribbon and inventory together are booked once as the opening balance (`initial_slab_hm_m3`).
   - **Scale check.** G2 reports, for the seeded systems, ribbon length, inventory volume against the world's live
     surface `Hm` volume, and the share below 660 km.
   - **One placement rule.** The same rule moves old ribbon segments past 660 km when a Phase 1 save is moved to
     Phase 2 (see Saves).

- **Random stream.** The draws use their own stream, `np.random.default_rng([seed, INITIAL_SLAB_STREAM])`, with
  `INITIAL_SLAB_STREAM` a fixed integer constant (new). It shifts no existing generation draw.

### Phase 1d: exogenous warm-up pressure

Until Phase 3 exists, nothing makes the initial slabs drive mantle flow. The owner allowed an exogenous pressure to warm
up the world (2026-12-06). **This RFC reads that as a prescribed, fading stand-in for the suction of the initial slabs
(W1).** The owner should confirm this reading at review.

- **Centres.** Each initial-slab front adds one downwelling convection centre (`mantle.ConvectionCenter`, negative
  strength). It sits at the front's midpoint, offset 300 km toward the upper plate. Fronts are chunks of about
  1,250 km, so a long trench gets a row of centres. That row acts like a line sink: their pulls along the trench cancel
  except near its ends.
- **Frame and life.** Centres are fixed at generation, in the mantle frame, owned by the world, and fade only by `w(t)`.
  They do not follow a trench as it migrates, and are not removed when their slab detaches, dies or jams. Phase 1d is
  therefore a fixed regional downwelling, not slab-following suction. G2 reports each centre's distance to its front at
  50 and 100 Myr, and the pull at fronts a centre has been left behind by.
- **Strength and reach.** A centre's strength is `−k_warm × MANTLE_FLOW_REFERENCE_RATE × (length / 1,250 km)`, with
  the Gaussian falloff `f_warm` (design choice: 0.25 rad, about 1,600 km). That is regional, as upper-mantle slab suction
  is, and narrower than the random centres' 0.6–1.4 rad.
- **Clip, then weight.** The warm-up field is evaluated at unit weight and clipped at each plate node to `k_warm × 5 cm/yr` by scaling the vector down (direction kept),
  so overlapping centres cannot add up without limit, and a sweep of `k_warm` scales the cap with it. It is then
  multiplied by the step-mean weight of `w(t) = exp(−t / τ_warm)`, `(τ_warm / dt)(e^{−t₀/τ_warm} − e^{−t₁/τ_warm})`.
  The clip comes first and the weight is linear, so the impulse does not depend on the step length.
- **Placement in the flow.** The field is added to what `mantle.world_flow_at` returns, after
  `mantle_flow_multiplier`, so ×4 does not amplify it. It is read only when `slab_memory` is on.
- **Values.** `τ_warm` = 50 Myr and `k_warm` = 1, both design choices with no source. The warm-up is a stand-in that Phase 3
  removes, so it is swept (G2: 20–100 Myr and 0.5–2) and not justified.
- **Known artefacts.** A point downwelling pulls inward from every direction. That includes along the trench, and the
  overriding plate toward the trench, which can manufacture the consumption that then sustains a seeded slab. G2 reports
  the along-trench flow and the overriding plate's trench-normal flow at initial fronts, and the composed field's peak
  speed against `mantle.MAX_PLATE_RATE` (15 cm/yr).
- **What it does not touch.** The random centres and `mantle_flow_multiplier` are unchanged in Phase 1.

The other reading, a ×4 random flow that fades to ×1, would change the steady flow that every other G2 arm runs on. So
it belongs with Phase 3, where retiring ×4 is the goal, not in Phase 1's ladder.

**Fallback ladder for Phase 1.** Each rung is pre-authorized if the rung above it fails G1 or G2 after its iteration
budget.

| Piece | Rung 1 (primary) | Rung 2 | Rung 3 |
|---|---|---|---|
| Front carrier | Chunked fronts tracked in plate-local frames (1a) | Per-bin memory on `collision_evidence`'s consumption bins, which already record each consumed cell and the plate that overrode it, with no fronts. Phases 2 and 3 need fronts, so adopting this rung means revising them through `edit-rfc` before G3a | Today's per-node mask with no memory (no change) |
| Pull memory | One-sided, consumption-gated ramp (1b) | Rung 1 plus an initiation resistance (below) | One-sided consumption gate with no ramp (G2's arm A1) |
| Initial slabs | Selection to `f_seed` (1c) | Every oceanic down-going candidate seeded mature | No initial slabs |
| Warm-up | W1, fading regional downwelling at initial slabs (1d) | W3: none | |

**Rung 2's initiation resistance.** While `C_X` < `L_init` (150 km), a contact is a bounded contact in
`quasistatic.solve_quasistatic_contacts`. The resisting side is the attached side or, before any plate has been consumed
(`C` = 0, no attached side yet), the candidate side given by the older-floor rule (B.4b), so the first increment of
consumption also meets the resistance. Its capacity per metre of front is `R_peak (1 − C_X / L_init)`, with `R_peak` =
2.5×10¹² N/m (Gurnis et al.). The contact holds the front from closing until the load across it reaches that capacity.
Then it yields, closes and consumes. This is a force threshold, not today's linear contact drag, and it is independent
of `contact_drag_multiplier` and the continent–continent `collision_mask`. It is the same at any step length, because
the capacity is a force. It is left out of `rift_damage.force_inputs`, as today's `_blocked_contact_response` is. The
per-bin carrier this rung needs (area-weighted removals in a time window; today's bins hold counts and first and last
times) is new. Tests load a virgin contact below and above capacity at 1 and 2 Myr steps.

### Phase 2: slab ribbons, detachment and the arc

The ribbon is recorded from Phase 1 on. Phase 2 gives it geometry and lets it set the forces. It ships in two parts, so
that changing where arcs write crust is gated apart from the rest.

**The ribbon (stored from Phase 1).** Each attached front side owns a ribbon: a down-dip list of segments.
- **Entry windows.** Segments are binned by entry time in 1 Myr windows. A step's removals are spread over the windows
  it overlaps, in proportion to time. A 5 Myr step therefore fills the same windows as five 1 Myr steps when
  consumption is steady within the step, and differs only in how it is spread inside the step.
- **What each segment holds:**
  - its entry window;
  - its routed volume (`Hm` × area of the cells that went down);
  - its consumed area;
  - the area-weighted floor age at entry;
  - its load `W_k` (N): `g (ρ_m − ρ_a) Hm` × area over its cells, with age-cooled `Hm` from RFC 0021's B.3 force column
    where that is on. It has no crustal term, so every load is ≥ 0;
  - the plateau and arc crust it carried (`plateau_crust_m`, `arc_crust_m`).
- **What is derived, not stored.** Volume and load are the conserved, additive quantities. A segment's down-dip
  length (its area over the front's length) is derived, as is its geometry below. A Phase 1 save therefore holds
  everything Phase 2 needs.
- **When fronts merge,** segments of the same entry window are coalesced: their volumes, areas and loads are summed,
  and length follows from the merged front's length. Two equal fronts merging do not double the slab's depth.

**2a: geometry, pull, conservation and detachment.**
- **Dip, computed at each commit from the overriding plate and that step's solve velocities, and read by the next step.** Two dips, because the arc reads the shallow one and
  back-arc stress the deep one:
  - `δ_s` above 125 km and `δ_d` below it, with depth accumulated down the ribbon;
  - **Rung 1, deep:** `δ_d = 58° + 10° × u + k_v × v_up`, clamped to [10°, 80°]. `u` is +1 under an oceanic overriding
    plate and −1 under a continental one, which gives Lallemand et al.'s 20° difference. `v_up` is the overriding
    plate's absolute trench-normal velocity in cm/yr, positive away from the trench. `k_v` is in degrees per cm/yr, with
    `k_v` ≥ 0; it is a calibration knob starting at 0, with range 0–3;
  - **Rung 1, shallow:** 42.5° under an oceanic overriding plate and 27.5° under a continental one, then clamped to
    [10°, `δ_d`]. These are Lallemand et al.'s shallow-dip medians (§4.4), as a reviewer reports them. Rechecking them
    against the full text is a G3a prerequisite;
  - **Rung 2:** fixed dips of 58° and 32°;
  - floor age does not set dip, because Lallemand et al. find no correlation with it. Dip is a tunable parameter, not a
    law.
- **Pull** is the component of the slab's weight along its dip, per metre of trench. For a segment of down-dip length
  `ℓ` and load per unit area `w`, that component is `w ℓ sin δ = w Δz`, so only the vertical extent `Δz` matters.
  - **It is the weight, not a depth proxy.** A slab four times as long at a fifth of the steepness pulls about the same,
    because only the part of its weight along the dip reaches the plate. A reviewer asked whether this decouples force
    from load. It does not: it is the load's down-dip component. The alternative, counting the whole weight as if the
    slab hung vertically, `Σ_k W_k` capped by depth, is run as a sensitivity arm in G3a, so the choice is measured.
  - **Normalized** so a slab at the reference dip `δ_ref` = 58° matches Phase 1 exactly:

        F_pull = f_pull × ds × max(0, Σ_k w_k Δz_k) / sin δ_ref        z ≤ z_pull = L_sink × sin δ_ref (212 km)

  - `w_k` is segment k's load per unit area (`W_k` over its area). `Δz_k` is its vertical extent above `z_pull`.
  - **Worked check, uniform load `B`:**

    | Consumed length | 80° slab | 58° slab | 10° slab |
    |---|---|---|---|
    | 150 km | B × 174 km | B × 150 km (Phase 1: 150 km) | B × 31 km |
    | Mature (reaches 212 km deep) | B × 250 km | B × 250 km | B × 250 km |

    So mature pull does not depend on dip, and a steeper slab reaches full pull sooner. A 1,000 km flat slab at 10°
    reaches only 174 km deep, and pulls B × 205 km.

    With the adopted shallow dips, 150 km of uniform load gives B × 120 km under an oceanic overriding plate (42.5°) and
    B × 82 km under a continental one (27.5°). By design, a young slab pulls 20–45% less than in Phase 1. G3a measures
    this step on a populated Phase 1 save.
  - **An inherited load.** The surface column's `B` no longer multiplies the pull, so a young column entering above an
    old, dense slab still feels the old slab. Every load is ≥ 0, so pull is ≥ 0 without a signed sum.
  - **Raising the cap.** Raising `z_pull` toward 660 km would raise mature pull about 3 times. That is a calibration for
    RFC 0021's revision, not part of this RFC.
  - **Drag** uses the same equivalent length as pull, `L_drag = Σ_k Δz_k / sin δ_ref`, at most 250 km. It matches Phase 1
    at any dip once the slab is mature. Scaling drag with the true down-dip length would raise it by 12–55% for mature
    slabs at the adopted shallow dips, and nearly fivefold for a flat slab, for the same pull. A reviewer showed that this
    would cut slab-dominated speeds. A flat slab in fact slides along the upper plate's base. That coupling, with inland
    shortening, is a follow-up.
- **Flat slab.** A segment whose subducted cells carried more than `h_flat` (design choice: 3 km area-weighted mean) of
  plateau or arc crust lies at `δ_flat` (design choice: 10°).
  - **Why tracers.** `column_buoyancy_pa` counts no oceanic crust, which `torque.continental_crust_m` leaves out because
    it turns to eclogite as it subducts. So the trigger reads the plateau and arc tracers, not `B`.
  - Docked patches never enter a ribbon (RFC 0007). Inland upper-plate shortening is a follow-up.
- **Below 660 km.** A segment whose top passes 660 km moves to the inventory (Phase 3), which owns its volume and load
  from then on.
- **Detachment.**
  - **The jam clock** runs while more than half of the attached side's band nodes are continental-coded with
    `jam_factor` > 0, at a contact that is not diverging. The test reads the side's own crust. It does not use
    `slab_attached_continent`, which drops out once a continent has consumed the ocean ahead of it. The clock pauses
    when the jam drops below half, and resets after `T_dead` with no jam. The share is computed on the front's nodes as
    committed at the last step, so re-chunking alone cannot carry a chunk over the threshold.
  - **Detachment by jam.** The ribbon detaches when the clock reaches `T_break(a)`.
    - **The age `a`** is the area-weighted entry age of the segments between 100 and 300 km deep when the jam began,
      the slab near where it would neck. That depth band is a design choice, with sensitivity in G3a. If no segment lies
      in the band, `a` is the area-weighted age of the whole ribbon. If the ribbon is empty there is nothing to detach,
      and trench death applies.
    - **The time.** `T_break` is 10 Myr at `a` ≤ 20 Myr, rising linearly to 20 Myr at `a` ≥ 60 Myr
      [[van Hunen & Allen, 2011]](#ref-vanhunen2011).
  - **Trench death.** An attached side with no consumption for `T_dead` (10 Myr) also detaches, while its jam clock is
    not running. A jam therefore suspends trench death, and cannot be pre-empted by it.
  - **Detachment resets the side.** `C` returns to zero and the attachment clears.
  - **Tearing along the trench.** Each front is a chunk of about 1,250 km with its own clock, so a tear advances chunk by
    chunk. At 100–150 mm/yr, a tear crosses a chunk in 8–12 Myr. The pull lost in one step is at most one chunk's.
- **Conservation.** A live account (`World.slab_ledger`, kept from Phase 1, not the debug-only `hm_ledger`) holds:
  - routed subduction (cumulative), including `unfronted`, the other side's removals and continental cells' mantle
    lithosphere;
  - the opening balance;
  - the ribbons;
  - the inventory;
  - `assimilated`.

  Every step, ribbons + inventory + assimilated = opening balance + routed subduction, to 1e-9 relative.
  - **Unfronted cells** enter the inventory at their location, at the surface, with their floor age and load. G2 and G3a
    watch their share of routed volume. Above 5%, front attribution needs fixing.
  - **Cross-check.** In a run with `debug_diagnostics` on, routed subduction equals `hm_ledger`'s
    `"oceanic_and_deep_subduction"` sink of the same run.
  - **What stays out.** The `Hm` that polarized fronts transfer (`crust_transfer`, `suture_hm_subducted_m3`) keeps its
    own account; bringing it in is a follow-up. Craton, continental-material and mobile-cover ledgers keep their current
    sinks: a ribbon carries mantle lithosphere only.

**2b: the arc reads the ribbon.**
- **Where the arc is.** The arc line sits where the ribbon first reaches `z_arc` = 110 km deep, walking down its
  shallow and deep segments. Its distance from the trench comes from that walk: about 120 km at 42.5° and about 210 km
  at 27.5°.
- **No arc** where the ribbon has not reached 110 km. Nor is there one where the slab is flat beneath the arc line: on
  Earth a flat slab shuts the arc off (owner's decision). The arc returns where the slab steepens.
- **The band.** It is the upper plate's continental-coded nodes within `w_arc` (design choice: the larger of 50 km and
  half a node spacing) of that line. Distance is measured to the front's points with their own KD-tree, not through
  `dist_to_neighbor`, which is infinite beyond `reach_rad`.
- **Intensity, closing rate and polarity** come from the front: its normal and its two plates' rotations. They do not
  come from `inputs.neighbor_omega`, which far inland can belong to another plate on the opposite margin.
- **Production.** The intensity across the band is normalized so that a trench produces the same arc crust per unit
  length, at a given closing rate, as today's fixed-reach band.
- **Who earns and spends the #177 credit.** Today the budget is per plate: arc crust grown anywhere on a plate funds
  eligible continental retreat anywhere on it. 2b keeps that rule, now crediting the arc crust actually grown
  (area-weighted, after the crust cap). G3b measures its side effect: a plate with an active arc at one margin and an
  unrelated overridden margin, before and after the arc shuts off.
- **What changes.** The band replaces `lithosphere_plate.continental_arc_band`'s band. So it also sets #177's
  margin-retreat budget (`oceanic_override_retreat_budget_hc`) and juvenile arc crust, and G3b measures both.

**Fallback ladder for Phase 2.** Each rung is pre-authorized after its gate's iteration budget:
- **Dips:** rung 1 to rung 2, the fixed dips. That waives G3a's criterion that oceanic-overriding dips be steeper.
- **Arc:** if G3b fails, 2b is not shipped, and today's band stays with the ribbons of 2a.
- **Detachment:** rung 2 uses a fixed `T_break` of 15 Myr, whatever the age and band. Rung 3 has no detachment: pull
  continues through jams under the contact brake alone.

### Phase 3: mantle flow from the slab inventory

- **The inventory** holds parcels. Each has a continuous position and depth, a volume and a load `W` (N, ≥ 0), stored
  as flat arrays.
  - **Coalescing.** Parcels in the same HEALPix cell (`nside` 16, about 3,000 equal-area cells) within 25 km of depth
    coalesce, summing volume and load and keeping the volume-weighted depth. Sinking therefore never snaps to a bin.
  - **No ribbon references.** Below 660 km nothing pulls.
- **Sinking.**
  - **Attached.** A slab still attached in the upper mantle descends with its ribbon, at the trench's convergence.
  - **Detached, above 660 km.** It sinks at `v_um` (design choice: 50 mm/yr, no source; sensitivity 25–100 mm/yr).
  - **Below 660 km.** It sinks at `v_lm(z)`, falling from 25 mm/yr at 660 km to 12 mm/yr at 1,700 km, then constant
    [[van der Meer et al., 2018]](#ref-vandermeer2018). `v_lm` is piecewise linear in depth, so the depth path within a
    step is integrated in closed form.
  - **Placement time.** Every parcel stores the world time and depth at which it was last placed: a slab detached in
    Phase 1, an initial slab, or a segment moved at an upgrade. Phase 3 advances it from that time in closed form, so a
    save that ran Phases 1 or 2 for a while does not freeze it.
- **Assimilation.** A slab is assimilated when it reaches 2,890 km, which at these rates takes 100–200 Myr from 660 km.
  Its volume moves to `assimilated`. A safety cap of 500 Myr in the inventory is a bound, not a knob.
- **Flow, rung 1 (slab-driven only, random worlds).** In plain terms, each buried slab piece tugs the surface toward
  itself, more weakly and over a wider area the deeper it is. The random centres are removed, and `mantle_flow_multiplier`
  returns to 1, including the UI default.
  - **What is a source.** Every inventory parcel is a source. Whether an *attached* slab also drives flow is a setting,
    `slab_attached_flow`, which the owner picks at G4 with the results in hand:
    - **`pull_only` (χ_att = 0, the literature's split).** An attached slab pulls through its ribbon and drives no flow.
      Conrad & Lithgow-Bertelloni give attached upper-mantle slabs direct pull, and give the flow to lower-mantle and
      detached slabs. Here pull stops at the 212 km pull depth, for parity with Phase 1. The part of an attached slab
      below 212 km therefore does nothing in this setting, which is less than the literature credits to it. Raising the
      pull depth belongs to RFC 0021's revision.
    - **`split` (the proposal, the default).** An attached slab pulls above 212 km, and its segments below 212 km drive
      flow like inventory parcels, each weighted by the share of the segment below the pull depth. Each part of its
      weight acts once.
    - **`all` (a control, not adoptable).** Every attached segment drives flow in full as well as pulling, so its weight
      is counted twice. It shows how much a double count would change the result.

    The default is a design choice with no source. The literature divides the forces at 660 km and this RFC divides
    them at 212 km, so G4 compares the settings.
  - **Each source** is a centre at its surface projection (for an attached segment, offset from the trench into the upper
    plate by its horizontal run down the dip, `Σ Δl_j cos δ_j`, as in 2b's arc walk), with:
    - strength `−k_suction × W_i × a(z_i) × (f₀ / f(z_i))²`;
    - Gaussian falloff `f(z) = f₀ + 0.8 rad × z / 2,890 km`, with `f₀` = 0.4 rad: deeper sources act more broadly;
    - attenuation `a(z) = exp(−z / z_att)` (design choice: `z_att` = 1,000 km), since surface traction from a deep load
      decays with depth.
  - **Footprint.** Every parcel is dense, so every source is a downwelling. Buoyant crust that subducts is not a slab
    load: it stays in the continental ledger, as today. The `(f₀/f)²` factor keeps a broad deep source from carrying more
    total traction than a shallow one of the same load.
  - **`k_suction`** is in rad yr⁻¹ N⁻¹. Its starting value is amplitude-matched: chosen once, on the development cohort's initial-slab
    inventory (Phase 1c, as built in G2's arm A3), so the RMS surface flow equals the ×1 random field measured in G0. Its range runs from ×0.25 to ×4 of that.
  - **A cap on the field actually applied.** If in any step the RMS surface flow exceeds a fixed cap, the RMS of today's ×4 random field (a constant in cm/yr, measured once in G0 on the 20
    development seeds),
    the step's sources are scaled down to it, and the step is counted as saturated. G4 fails if more than 10% of steps
    saturate. The same cap applies to every rung.
  - **The depth law** is the strongest untested assumption in Phase 3.
- **Flow, rung 2 (slab plus random).** Rung 1 plus the random field at ×1.
- **Flow, rung 3.** The static random flow with #998's ×4 and brake 0.5 (today's UI default). A flow fitted to the
  plates' own motions was considered and dropped: in a random world it would be circular.
- **Premade and painted worlds** keep their fitted centres, which reproduce their input motions. Their initial slabs
  pull as everywhere else. Moving them to slab-driven flow is a follow-up.
- **One evaluation per step.** The flow is evaluated once per step on the 3,072-point HEALPix grid and interpolated to
  nodes. Every reader in the step uses that snapshot: the force solve, the rift-line load, topology and gap fill.
  Every falloff is at least 0.4 rad (about 2,550 km), over six times the grid spacing, so the grid loses little.
- **The warm-up.** In random worlds, Phase 1d's centres are replaced by the initial slabs' own ribbons and inventory.
  Premade and painted worlds never had them.

### Bounds, timestep robustness and conservation

- **Bounds.**
  - `C ≥ 0`; `L̄` lies in [0, L_sink] and `w(t)` in [0, 1]; the warm-up speed is at most `k_warm × 5 cm/yr`.
  - `δ_d` lies in [10°, 80°] and `δ_s` in [10°, `δ_d`]; loads and volumes are ≥ 0, so pull is ≥ 0.
  - Assimilation never removes more than a parcel holds. `k_suction` lies within its range, and the applied field
    within the cap.
- **Timestep.**
  - **What is exact.**
    - `C`, ribbon volume and load are sums of what `_retreat` removed.
    - The warm-up impulse is exact at any step length, because the field is clipped first and the weight is linear.
    - Sinking integrates each parcel's depth path.
    - Detachment and trench death compare continuous elapsed time with `T_break` and `T_dead`, and act from the
      next step.
    - Front identity matches in plate-local frames, with a match distance covering a step's retreat.
  - **What holds only approximately:**
    - pull uses the step mean along the extrapolated path at steps up to 2 Myr, and lags by one step;
    - entry windows assume steady consumption within a step;
    - the retreat cap can bind on long steps;
    - thresholds act up to one step late.
  - **Step sizes.** Every gate reports 1 and 2 Myr steps. 5 Myr steps fail RFC 0008's step check for unrelated reasons
    (#452), so 2 Myr is the second step size. Users may step 5–10 Myr. The RFC makes no invariance claim there beyond the
    stored ledgers closing. G1 reports identity inheritance at 5 Myr, not gated, and the adopting PR adds a warning to
    the step-size control's help text above 2 Myr.
- **Ownership.** One owner per volume, in this order:
  1. the surface plate, until `_retreat` removes the cell;
  2. the attached side's ribbon for an oceanic-coded cell, or the inventory if the cell was continental, unfronted or on
     the other side;
  3. the inventory, once detached or below 660 km;
  4. the assimilated sink.

  Splits divide ribbon volume by along-strike share and never copy it. Merges coalesce by entry window. A retired
  front's ribbon detaches. No volume is counted in two reservoirs.

### Runtime and saves

- **Runtime.**
  - **Fronts** cost 0.02–0.04 s per step at density 1 (P2). G1's binding budget is 2% of a step at density 4, measured
    on 3 seeds. Density 1 is reported on 20 seeds. Front construction scales with band-node count, so density 4 is the
    harder case. Rung 2 is the fallback if fronts go over budget.
  - **Ribbons** add at most one segment per attached side per 1 Myr window.
  - **Phase 3's flow** costs one grid evaluation per step over sources, about 3,000 points times the number of sources,
    plus an interpolation. G4 measures it against a 5% budget at density 4.
- **Saves: ribbon data is in the saves from Phase 1** (owner's decision).
  - **Fixed schema.** Fronts, ribbon segments and inventory parcels are stored as tables of flat arrays, with the full
    schema from Phase 1, so no later phase adds a stored field. The v5 `.bloom` loader (`npz_save`) rejects a stored
    dataclass list whose fields change, which is why.
  - **New fields.** `World` gains:
    - `contact_fronts`, `slab_ribbons`, `slab_inventory`, `slab_ledger` and `warmup_centres` (mutable defaults, listed
      in `persistence._backfill_added_fields`' table);
    - `slab_memory`, `slab_phase` (0–3), `slab_attached_flow` and `next_contact_front_id` (plain defaults).
- **Which physics a save runs.** A save loads with its `slab_phase`.
  - **Phase 0** (any save made before this RFC) keeps `slab_memory` off and continues exactly as before.
  - **Phase 1 and 2 saves** can be moved to a later phase. Every stored quantity the later phase reads is already
    there: geometry is derived from stored segments and the current upper plate, and Phase 1's detached slabs carry
    their detachment time.
  - **Nothing arrives in one lump.** At the first Phase 2 step of a moved save, ribbon segments whose derived depth
    passes 660 km are placed in the inventory by the same rule as initial slabs: time since they crossed 660 km, then
    `v_lm`. Those past 2,890 km go straight to `assimilated`.
  - Tests round-trip a populated world, and move a Phase 1 save to Phase 2 and a Phase 2 save to Phase 3. A mature
    Phase 1 save run under Phase 3 is checked for live depth (at most 2,890 km), serialized size and step time.
- **New worlds.** `generate_world_progress` takes `slab_memory` as a generation parameter. Its default is
  `SLAB_MEMORY_FOR_NEW_WORLDS` (new), False until Phase 1 is adopted and flipped by the adopting PR. `slab_phase` is the
  highest adopted phase.
- **Retired fields.** No pickled field is removed. If one ever is, `npz_save._RETIRED_FIELDS` lists it.

### Knobs

- **Development seeds:** the 20 in
  [`analysis/issue958/development-seeds.json`](../analysis/issue958/development-seeds.json), for every search.
- **Held-out seeds:** 20, frozen in G0 by a new `bin/debug/freeze_rfc0023_heldout.py`.
  - **Derivation.** The same as RFC 0021's `freeze_rfc0021_heldout.py`, with the label
    `mantle-bloom/rfc0023/v1/heldout/{index:02d}`. Each seed is the SHA-256 of its label: the first four bytes as a
    big-endian integer, masked with `0x7fffffff`.
  - **Exclusions.** A seed is skipped if it is zero, a repeat, or any seed in #797's preregistration, the development
    set or RFC 0021's held-out set (`analysis/issue958/heldout-seeds.json`).
  - **Output.** Its own file, `analysis/rfc0023/heldout-seeds.json`. It is scored once, at acceptance. G0 also names the
    one held-out seed for the full-stepping acceptance run.

| Knob | Phase | Start | Source | Tuning |
|---|---|---|---|---|
| Chunk length; link distance; aspect gate | 1a | 1,250 km; 2.5 spacings; 1.2 | #1170 P2/P3 (tuned on early worlds only) | G1 sensitivity at 750 and 1,750 km |
| Match distance; inheritance shares | 1a | max(1.5 spacings, a step's largest retreat); 0.5 total, 0.35 top | #1170 P3; design choice | G1 |
| `L_sink` (ramp length) | 1b | 250 km | `SUBDUCTION_LSINK_M`; spans Gurnis et al.'s 100–150 km | G2 over 150–400 km |
| `L_init`, `R_peak` (rung 2) | 1b | 150 km, 2.5×10¹² N/m | Gurnis et al. (2-D) | G2, only if rung 2 is reached |
| `T_dead` | 1a, 1b | 10 Myr | Design choice | G2 over 5–20 Myr |
| `f_seed` | 1c | 0.20 | Earth's 0.197 subduction share (PB2002, #995) | G2 over 0.10–0.30 |
| `a₀` median, clip; `v_seed` | 1c | 66 Myr, [10, 200] Myr; 5 cm/yr | Gurnis et al. (weak prior); design choice | Phase 2 only; sensitivity at 40 and 100 Myr in G3a |
| `τ_warm`, `k_warm`, `f_warm` | 1d | 50 Myr, 1, 0.25 rad | Design choice | G2 over 20–100 Myr, 0.5–2, 0.15–0.55 rad |
| `δ_d` intercept and `u` term; `k_v` | 2a | 58°, ±10°; 0 °/(cm/yr) | Lallemand et al.; calibration | G3a, `k_v` over 0–3 |
| `δ_s` medians; `δ_flat`; `h_flat` | 2a | 42.5° / 27.5°; 10°; 3 km | Lallemand et al. §4.4 (recheck first); design choice | G3a |
| `z_pull`, `δ_ref` | 2a | 212 km, 58° | Parity with Phase 1 | Fixed here; RFC 0021's revision |
| `T_break(a)`; necking band | 2a | 10 → 20 Myr over 20–60 Myr; 100–300 km | van Hunen & Allen; design choice | G3a over 10–25 Myr; band 50–150 and 200–400 km; ladder rung 2 is a fixed 15 Myr |
| `z_arc`, `w_arc` | 2b | 110 km; max(50 km, ½ spacing) | Syracuse & Abers; design choice | G3b, `z_arc` over 90–130 km |
| `v_um`, `v_lm(z)` | 3 | 50 mm/yr; 25 → 12 mm/yr | Design choice; van der Meer et al. 2010, 2018 (order of magnitude) | Fixed; sensitivity ×0.5 and ×2 |
| `k_suction` | 3 | Amplitude-matched to the random field at ×1 | Design choice | G4 over ×0.25–×4 of the start |
| `slab_attached_flow` | 3 | `split` | Design choice; `pull_only` is the literature's split | The owner picks at G4; `all` is a control |
| `z_att`, falloff law | 3 | 1,000 km; 0.4 + 0.8 z/2,890 km rad | Design choice | G4 sensitivity at 500 and 2,000 km |

The literature constrains `L_init`, `R_peak`, `f_seed`, the dip terms, `T_break` and `v_lm`, and the `a₀` median only
weakly. The others are calibration assumptions, and each has a sensitivity run.

### Diagnosis gates

Every gate runs plates-only (`simulate_climate_biomes = False`) with `split_method = "rift_lines"` at the rifting
baseline plus the `flow4-brake0.5` settings of [`analysis/issue1170/settings.json`](../analysis/issue1170/settings.json),
which are the UI default. G4 changes the flow.
- **Steps.** 1 Myr, with 2 Myr on five seeds as the step check.
- **Format.** Comparisons use the
  [`replay-ab` Scorecard Table](../.agents/skills/replay-ab/SKILL.md#scorecard-table).
- **Budget.** The iteration budget is 3 per gate.
- **Judging.** Criteria are judged on the medians over seeds at each of 100, 150 and 200 Myr, and each sample must pass.
  50 Myr is reported, but trench ages are capped by elapsed time there.
- **The brake.** The contact brake stays at 0.5 throughout. The falsification check on brakes under 0.2 applies only if
  an iteration proposes tuning it.

**One scorer for every arm.** `bin/debug/slab_scorer.py` (new, G0) builds fronts offline with #1170's construction from
each sampled step's geometry, for the control and the treatment alike, so no metric changes definition between arms.
The model's own fronts are a diagnostic only.
- **Pull** is read from the actual solve. The solver's diagnostics report plate torque norms only, so G0 adds a capture
  hook that records each node's applied pull force, its line weight and its geometry from the same pre-rotation solve.
- **Along the front.** Each side's pulling nodes are projected onto the front's trace as intervals of their boundary
  length.
- **What it reports:**
  - **S1, pulling share, each interface counted once:** the union length of both sides' pulling intervals, over total
    front length. Uncovered perimeter is reported. PB2002's 0.197 is context for subduction length, not an exact
    equivalent.
  - **S1w, force-weighted:** total pull, over the pull every down-going band node would have at `L_sink`.
  - **Two-sided share:** the intersection length, over the union length.
  - **S2:** the plate-area share on plates with less than 10% of their own perimeter pulled.
  - **Trench age, all fronts:** time since the current *episode* of consumption on each offline-tracked front began,
    from t=0 (initial ages `a₀` are ignored), weighted by length.
    - **An episode** ends after a gap of 3 Myr of elapsed time, not steps, with no consumption on the front. Consumption
      after that starts a new episode at age 0, so a long-lived contact cannot count as an old trench through a brief
      restart.
    - **Merged fronts** take the age and lineage of their longer parent, as the model's fronts do.
    - **Fresh-only age** is reported for fronts not descended from initial slabs.
    - #1170's per-site age is reported alongside, for continuity.
  - **Fresh-trench share:** the share of consuming front length on fronts not descended from initial slabs.
  - **Smearing watch:** the share of pulling front length with no consumption within one chunk length along strike in
    the last 10 Myr (P1's "consumption nearby" measure, per front). G1's 750 and 1,750 km runs read it.
  - **Non-attached consumption:** the share of consumed area on sides that are not attached, which is what leaving flips
    out costs.
  - **Validity watch:** plate count, splits and merges per 100 Myr, land fraction, craton area, the share of unfronted
    routed volume, and the composed flow's peak, along-trench and overriding-plate trench-normal speeds.
- **Unit tests** cover partial, disjoint, overlapping and unevenly sampled sides, and an episode that consumes, goes
  quiet past the allowance and restarts.

1. **G0: harness and baseline.** We build the measuring instrument and score today's code on 20 worlds for 200 Myr, so
   every later arm is judged against one yardstick.
   - Freeze and commit the held-out set, and name the full-stepping seed.
   - Build `slab_scorer.py` as a stepping instrument, like `trench_persistence.py`. In the run it scores, at every 1 Myr
     step, it records geometry, node weights, applied forces, and each step's removals with time stamps and
     dispositions. Its cost is reported.
   - **Validation.** The manufactured tests above are the primary check. The comparison with P1 is a regression check
     that needs captures this RFC cannot ship (P1's `.npz` files are local, and lack solve-time geometry), so G0
     regenerates a small baseline: 5 seeds, 200 Myr, with the command and expected runtime in the analysis README. On
     it, S2 must match P1's per-seed value within ±0.02, and S1 must lie inside P1's low–high interval. P1's own
     figures remain historical.
   - Check that the all-fronts trench age does not saturate at elapsed time in the control, as P1's track age did.
   - Score the control A0, today's code under `flow4-brake0.5`, on the 20 development seeds for 200 Myr. Record every
     metric above, mean crust speed and #998's acceptance count.
2. **G1: fronts and ribbon recording (MVS gate for 1a).** We build fronts and ribbons beside the unchanged model and
   check that they cover the boundary, keep their identity, cost little and change nothing. They are built as a
   diagnostic, with `slab_memory` off. The gate requires:
   - replays bit-identical to `origin/main`;
   - front coverage of at least 0.95 of band nodes;
   - identity inheritance of at least 0.95 per step at both 1 and 2 Myr;
   - build cost under 2% of a step at density 4 on 3 seeds (density 1 reported on 20 seeds);
   - the share of consuming plate-steps where `max_cells` binds, and `C` at 1 against 2 Myr on the same seeds, both
     reported;
   - identity inheritance at 5 Myr, and chunk lengths of 750 and 1,750 km read against the smearing watch, both
     reported;
   - how often a stretch's principal axis jumps by about 90° between steps on curved boundaries, reported;
   - every save in `test_persistence.py`'s set loads unchanged, and a populated world round-trips.

   Manufactured unit tests cover a plate split and a merge across a front, a front unmatched for less than `T_dead` and
   then re-matched, a fast-retreating trench matched at 2 Myr steps, a bucket shift along a long trench, and a merge of two fronts attached on opposite sides (the loser's ribbon detaches, and
   no plate's slab pulls the other). Failure
   after the budget steps down to rung 2.
3. **G2: what concentrates subduction (MVS gate for 1b–1d).** We run seven versions of the same 10 worlds for 200 Myr,
   adding one piece each time, then test the last version against today's code on 20 worlds. Arms are cumulative, so
   each adds one piece:

   ![A ladder of seven experiment arms, A0, A1p, A1m, A1, A2, A3 and A4, each with what it adds and what comparing it with the arm above shows.](figures/0023-gate-g2-arms.svg)

   | Arm | Contents |
   |---|---|
   | A0 | Control (today) |
   | A1p | Today's instantaneous gate (positive closing speed), but one side per contact by the older-floor rule; no fronts or memory |
   | A1m | A1p plus fronts and the consumption gate. Same side choice and closing-speed gate. A side pulls only where it has consumed plate, at full length |
   | A1 | A1m plus the attachment package: side chosen by first consumption, no speed gate, and the attached-side couplings (terrane donors, contact brake, jam mirror, forced-down set) |
   | A2 | A1 + the 250 km ramp |
   | A3 | A2 + initial slabs |
   | A4 | A3 + the W1 warm-up (full Phase 1) |

   - **Attribution.** Every arm runs on the same 10 development seeds, and each arm's S2 gain over the one before is
     reported. A1m against A1p is the matched test of memory: the same side
     choice and closing gate, with only the consumption gate added. A1 against A1m reports the attachment package as a
     whole.
   - **The gate** is A4, with the adopted rungs, against A0 on all 20 seeds:
     - **S2:** at least A0's +0.15, and at least 0.35. Earth is 0.63; A0 is 0.21–0.27.
     - **S1:** within 0.10–0.30 (Earth 0.197). This also keeps S2 from rising only because almost nothing pulls.
     - **Two-sided share:** at most 0.20.
     - **Trench age:** all fronts at least A0's; fresh-only at least 30 Myr at 150 and 200 Myr.
     - **Initial slabs persist:** at 100 Myr, when the warm-up has faded to 14%, at least half of the initial-slab front
       length still pulls, in at least 15 of 20 worlds. It is also reported for A3, without the warm-up.
     - **Fresh trenches form:** at 200 Myr, at least 0.30 of consuming length is on fronts not descended from initial
       slabs. This shows that concentration is not only imposed by seeding.
     - **Mean crust speed:** within 25% of A0's, above or below.
     - **Validity:** median plate count within 0.67 and 1.5 times A0's, and at most 80. The unfronted share of routed
       volume is at most 5%.
     - **Ledgers:** mantle-lithosphere ledger closure unchanged (1e-9 relative); the live slab identity holds.
     - **Reported:** each warm-up centre's distance to its front at 50 and 100 Myr; the share of consumed area on
       non-attached sides; and the seeded systems' scale (ribbon length, inventory volume against live surface `Hm`
       volume, share below 660 km).
     - **Step check:** on five seeds, 2 Myr within 15% of 1 Myr on S2, S1 and trench age.

   **Outcomes.**
   - **An S2 gain between +0.10 and +0.15** is inconclusive. It spends one remaining iteration, then goes to the owner.
   - **If A1 alone meets every criterion,** the ramp is not needed for concentration. Phase 1 can ship as A1 plus
     whatever A3 and A4 add, and the ramp stays a knob.
   - **Rung 3 for initial slabs (none)** is judged without the persistence and fresh-trench criteria.

   Manufactured unit tests:
   - a contact underthrust by external forcing, then released;
   - a seeded slab at zero closing pulls;
   - a closing contact that consumes nothing never pulls;
   - reciprocal losses at an ocean–ocean contact keep one attached side, chosen from the frozen tallies, in both deform
     orders, with equal tallies broken by floor age and then plate id. Owner, pull and load are checked, not only volume;
   - a flip: after the attached side is silent for `T_dead`, the old front dies and its ribbon detaches. The other side's
     later consumption then starts a new attachment with `C` = 0 and an empty ribbon. Before that, its consumption goes
     to the inventory and it does not pull;
   - after the last ocean cell at a contact is consumed, both plates see the same jam;
   - seeding puts only slab above 660 km in the ribbon, places the rest in the inventory at the depths the sinking law
     gives, and leaves slab older than 174 Myr out of the opening balance;
   - the accumulated pull impulse at 1 and 2 Myr steps, two ways. From `C` = 0 and `r` = 0 at onset, within 10% over
     20 Myr. Across a cap crossing from `C` > 0, within 5%;
   - a capped retreat;
   - a jam that starts partway through a step.
4. **G3a: ribbon geometry, pull and detachment (Phase 2a).** We turn on ribbon geometry, pull and detachment on the same
   worlds, and pass if forces match Phase 1 where they should and the slab ledger closes.
   - **Prerequisite:** Lallemand et al.'s shallow-dip medians rechecked against the full text.
   - **Conservation:** the live identity holds to 1e-9 relative at every step. In a `debug_diagnostics` run, routed
     subduction equals `hm_ledger`'s sink in the same run.
   - **Parity:** with uniform load at `δ_ref`, pull matches Phase 1 within 1% per trench, including the worked cases
     above.
   - **Continuity:** reported, not gated. First-step pull and drag on a populated Phase 1 save moved to Phase 2, against
     Phase 1's. A young slab at the adopted shallow dips is expected to pull 20–45% less (worked cases above). G2's
     metrics holding within 10% is the criterion that matters.
   - **Pull law:** a fixture of two ribbons with equal vertical extent but different down-dip length and mass, with the
     expected pull under the adopted law, and a sensitivity arm using the mass-based alternative.
   - **Inherited load:** a two-material fixture (young floor entering above an old slab) pulls by the old slab's load,
     not the surface column's.
   - **Detachment:**
     - in a manufactured jam, the ribbon detaches `T_break(a)` after the jam began, acting from the next step, at 1 and
       2 Myr;
     - a trench-death case shows that the jam clock suspends `T_dead`;
     - a jam that starts before any segment reaches 100 km uses the whole ribbon's age, and an empty ribbon is not detached;
     - an along-trench case detaches adjacent chunks at separate times.
   - **Split and merge:** a manufactured split divides ribbon volume, and a merge coalesces by entry window; totals are
     unchanged.
   - **Flat slab:** a manufactured plateau entering a trench gives segments at `δ_flat`.
   - **Dip:** scored on non-flat, non-perturbed segments, the analogue of Lallemand et al.'s 117 transects, the
     development cohort's deep dips have a mean of 58 ± 14°, with oceanic-overriding dips steeper than
     continental-overriding ones (waived under rung 2). Flat and perturbed segments are reported separately.
   - **G2 held:** G2's metrics do not regress by more than 10%.
   - **Step check:** conservation, dip and G2 metrics at 1 and 2 Myr.
5. **G3b: the arc (Phase 2b).** We let the arc follow the ribbon and pass if arcs and crust budgets stay within 20% of
   G3a's.
   - **Manufactured cases:**
     - a moderately shallow slab whose arc lies beyond `reach_rad` produces arc crust with matching #177 budget credit;
     - a flat slab produces none;
     - a ribbon that never reaches 110 km produces none;
     - steepening restores the arc;
     - a plate with an active arc and an unrelated overridden margin: realized, post-cap arc growth funds the plate's
       retreat as today, and the budget follows the arc when it shuts off. Ribbon-derived arc polarity evidence is
       switched on here and not before.
   - **The cohort:** arc crust production per unit of trench length, and #177's deep continental loss, stay within 20% of
     G3a's. If they do not, the change is reported and goes to the owner, since it moves crust budgets.
   - **Sensitivity:** `z_arc` at 90 and 130 km.
   - **Step check:** at 2 Myr.
6. **G4: slab-driven flow (Phase 3).** We replace the random flow with slab-driven flow on 20 worlds, and pass if plates
   move at Earth-like speeds and G2's concentration holds. Brake 0.5, on the 20 development seeds, at 1 and 2 Myr steps (2 Myr within
   15%), reported at 50, 100, 150 and 200 Myr. The gate requires:
   - mean crust speed of 3–5 cm/yr (RFC 0021's T1) at every sample time;
   - #998's acceptance of at least 10 of 20 worlds at 50 Myr (its section 5 rule), with its speed and coherence
     metrics also reported at 150 and 200 Myr;
   - a fastest-to-slowest world speed ratio of at most 3 (RFC 0021's T7);
   - G2's S2 and S1 held;
   - at most 10% of steps saturated by the field cap;
   - flow cost within 5% of a step at density 4.

   **Reported:** the initial inventory's share of the total flow forcing at 50 and 100 Myr, so later slabs are not
   calibrated against the seeds' shadow; and a mature Phase 1 save run under Phase 3.

   **Controls for attribution:**
   - flow off;
   - a random field amplitude-matched to the slab flow's RMS;
   - a slab field rotated or spatially scrambled to the same power spectrum, which separates placement from amplitude;
   - the three `slab_attached_flow` settings (`pull_only`, `split`, `all`). The owner picks the setting with these in
     hand, and `all` shows what a double count would do;
   - on a frozen slab, pull-only, flow-only and combined solves.

   Manufactured tests:
   - a detached slab produces convergent surface flow above itself;
   - an attached slab drives flow only below the pull depth under `split`, and not at all under `pull_only`;
   - coincident parcels and two ribbons entering one cell keep their summed volume and load.

   Failure after the budget steps down rung by rung to rung 3, which keeps Phases 1–2 and today's flow.

**Refinement targets** (follow-up issues, not gates):
- S2 within 0.63 ± 0.10;
- S1 within 0.20 ± 0.05;
- a median trench age of order 50 Myr, without tightening this RFC's 30 Myr floor until survivorship is modelled;
- RFC 0021's T2: slab-attached plates at least 2.5 times faster;
- back-arc extension where the deep dip exceeds 50° and shortening where it is under 30°;
- inland shortening above flat slabs;
- the polarized fronts' `Hm` brought into the slab ledger;
- slab-driven flow for premade and painted worlds.

## Detailed design (provisional touchpoints)

- `backend/app/contact_fronts.py` (new): `ContactFront`; construction, matching, re-homing, attachment and the
  consumption commit; the generation seeding pass (1c).
- `backend/app/collision_polarity.py`:
  - `observe_contacts` builds and matches fronts, and reads front-side slab and arc evidence;
  - `finish_deform_pass` commits, and now takes the step length;
  - a new re-homing hook inside `merge_split.apply_topology_changes`, and `end_topology`, re-home fronts.

  `CollisionFront` stays the continental-polarity record. Merging the two front types is a follow-up.
- `backend/app/merge_split.py`: calls the re-homing hook before `rift_damage.damage_pass`.
- `backend/app/quad_tectonics.py`: `_retreat` attributes its `subducted` cells to front sides and routes their volume,
  beside its existing `record_sink_by_mask` call.
- `backend/app/torque.py`:
  - `solve_plates_quasistatic` and `shift_plates_quasistatic` take the step length;
  - front-side eligibility replaces `subducting_boundary_mask` when `slab_memory` is on;
  - `slab_pull_force_n`, `pulling_nodes`, `slab_drag_nodes` and `slab_drag_coefficient_matrix` read `L̄_X` (1b) and,
    in Phase 2, the ribbon;
  - `slab_attached_continent` and its mirror, `contact_jam_factor`'s `behind_slab`, read the attached side;
  - rung 2 adds a bounded contact through `quasistatic.solve_quasistatic_contacts`.

  `gather_boundary_force_inputs` is unchanged.
- `backend/app/rift_damage.py`: `force_inputs` reads each front side's `L̄_solve`.
- `backend/app/world.py`: the new fields; `generate_world_progress` takes `slab_memory` and the force-column settings, and calls the
  seeding pass after `assign_initial_rock_ages`.
- `backend/app/mantle.py`: `world_flow_at` adds the warm-up field after the multiplier (1d), and in Phase 3 the slab
  sources on the grid, once per step.
- `backend/app/slabs.py` (new): ribbons and their geometry, detachment, the inventory, sinking, assimilation and the live
  slab ledger.
- `backend/app/lithosphere_plate.py`: `continental_arc_band` and the arc growth and budget inputs read the front and the
  ribbon's arc line (2b); `boundary_context`'s terrane donor mask reads the attached side from Phase 1.
- `backend/app/persistence.py` and `backend/app/npz_save.py`: backfill of the new fields; the tables as flat arrays;
  `slab_phase` on load; the step-scoped caches in `_DERIVED_SCRATCH` and `_drop_derived_caches`.
- `backend/app/main.py`, `frontend/src/uiDefaults.ts`: `mantle_flow_multiplier` back to 1, if Phase 3 rung 1 or 2 is
  adopted.
- Tests:
  - `backend/unit_tests/test_contact_fronts.py` (new): identity through a split, a merge, a short gap and a bucket shift;
    attachment, a merge of opposite polarity, and a flip as death plus new onset; `C` the same at 1 and 2 Myr steps; the step-mean length factor; seeding reaches `f_seed`
    within one front.
  - `test_torque.py`: no pull on an unattached side; today's pull at `C` ≥ `L_sink`; a seeded slab pulls at zero
    closing; one-sided pull at an ocean–ocean contact; the rung 2 threshold.
  - `test_mantle.py`: the warm-up impulse is the same at any step partition, with overlapping centres where the clip
    binds.
  - `test_slabs.py` (new): the conservation identity, split and merge, detachment timing and precedence, the flat slab,
    the worked pull cases, the placement rule, non-negative loads.
  - `test_persistence.py`: old saves load with `slab_memory` off and step unchanged; a populated world round-trips;
    Phase 1 to 2 and Phase 2 to 3 continuations.
- Scripts:
  - `bin/debug/trench_persistence.py` and `bin/debug/contact_fronts.py`, from #1170;
  - `bin/debug/slab_scorer.py` and `bin/debug/freeze_rfc0023_heldout.py`, new in G0.
- Docs: `docs/simulation-model/plates.md` (fronts, slab memory, ribbons), `docs/simulation-model/making-and-tuning.md`
  (mantle flow), `docs/architecture.md` (new modules), `docs/save-compatibility.md` (new fields and `slab_phase`).

## Assumptions and uncertainty

- **The concentrating mechanism is a hypothesis.** P1 showed that persistence alone does not concentrate subduction.
  Phase 1 adds one-sided, consumption-gated memory, a forced start and seeded slabs, and G2's arms separate them. #998
  found that flow geometry places trenches, so concentration may need Phase 3, which falsification covers.
- **The warm-up reading.** Phase 1d interprets the owner's "exogenous pressure to warm up the world" as fading regional
  downwelling at the initial slabs. The owner should confirm this at review.
- **Consumption stands in for slab length.** Consumption is grained by cells, and capped per step, which matters only on
  long steps. `C` is one value per front of about 1,250 km. A front that consumes along only part of its length gets the
  front's mean, and rung 2 (per-bin memory) is the finer alternative.
- **The ramp is not a force balance.** The model has no bending resistance, so the ramp only withholds pull. Rung 2
  adds Gurnis et al.'s resistance, a 2-D figure applied per metre of trench, if G2 shows the ramp is too short under ×4
  flow.
- **The initial slab set is chosen by a rule, not by history.** Ranking by floor age and length, or a random draw in
  premade and painted worlds, is a design choice. The initial age `a₀` uses a system-count statistic as a per-system
  prior.
- **Slab dip and arc position rest on weak correlations** (r ≈ 0.5). Dip is a parameter the model tests, not a law.
  Lallemand et al.'s shallow-dip medians come from a reviewer's reading, to be rechecked before G3a.
- **The flat-slab arc shutoff** follows the owner's decision and general knowledge of Earth's flat slabs. The checked
  abstracts support the cause of flat slabs but do not state the volcanic gap, so a source for it is due before G3b.
- **Sinking rates are an order of magnitude.** They come from matching slab images to subduction history, a method
  criticised as qualitative. `v_um` has no source.
- **Phase 3's depth law is the strongest untested assumption.** It sets how widely one deep slab drags plates. G4's
  amplitude-matched control and sensitivity runs test it.
- **The trench-age comparator is an order of magnitude.** It is derived from a count of systems, with no survivorship
  correction.
- **Plates-only gates.** Climate and surface processes change relief and buoyancy. One full-stepping run per phase
  checks this (acceptance).
- **Two seeds for P2 and P3.** The fronts' coverage and identity were measured on two seeds, and their tuning on early
  worlds only. G1 extends both to 20 seeds.
- **Pull is the weight's down-dip component.** It is the physical component along the slab, with the mass-based
  alternative run as a sensitivity. Flat slabs in nature also couple to the upper plate's base, which this RFC leaves
  for a follow-up.
- **How an attached slab's weight is shared is open.** The literature divides pull and flow at 660 km, and this RFC
  divides them at 212 km, its pull depth. The owner picks `slab_attached_flow` at G4 from the three settings.
- **Ribbons hold ocean floor only.** Continental cells' mantle lithosphere goes to the inventory, so ribbon area matches
  `C` and every load is positive. Buoyant subducted crust is not a slab load.
- **Polarity flips are not modelled.** A flipped trench waits up to `T_dead` before it pulls. The non-attached
  consumption share measures what that costs.
- **Interaction with RFC 0021.** RFC 0021 is paused for revision. This RFC supersedes its B.4 options on worlds with
  `slab_memory`, changes which nodes pull and, in Phase 3, the flow. RFC 0021's revision should calibrate on top of
  Phase 1, not the other way round, and owns `z_pull` beyond parity.

## Acceptance criteria

- [ ] **G0** recorded: the held-out set frozen and committed, with the full-stepping seed named; the scorer checked
      on manufactured cases and against P1's regenerated baseline within tolerance; the control scored on 20 development
      seeds.
- [ ] **G1** recorded and met (Phase 1a ships, flag-off, recording fronts and ribbons).
- [ ] **G2** recorded and met with the adopted rungs, with the attribution reported (Phase 1 ships, on for new worlds).
- [ ] **G3a** recorded and met (Phase 2a ships), and **G3b** met or 2b withheld under the ladder.
- [ ] **G4** recorded, met or stepped down to rung 3 under the ladder (Phase 3 ships or is recorded as rung 3).
- [ ] On the 20 held-out seeds, 1 Myr steps, 200 Myr, plates-only, with every adopted phase on, at 100, 150 and
      200 Myr:
  - [ ] S2 at least the control's +0.15, and at least 0.35;
  - [ ] S1 (counted once) within 0.10–0.30, and two-sided share at most 0.20;
  - [ ] fresh-only trench age at least 30 Myr at 150 and 200 Myr;
  - [ ] mean crust speed within 25% of the control's (Phase 1–2), or 3–5 cm/yr if Phase 3 rung 1 or 2 is adopted.
- [ ] Step check: on five held-out seeds, 2 Myr steps give S2, S1 and trench age within 15% of 1 Myr.
- [ ] Full stepping: the named held-out world for 50 Myr, with S2 within 0.10 of its plates-only run.
- [ ] Ledgers: mantle-lithosphere, craton and continental-material ledgers close to 1e-9 relative at every step; the
      live slab identity holds from Phase 1.
- [ ] Step time at density 4 rises by at most 2% (Phase 1) and 5% (all phases).
- [ ] Saves from before the change load and step unchanged; populated saves round-trip; Phase 1 and 2 saves continue
      under later phases, and a mature Phase 1 save stays within depth, size and step-time bounds under Phase 3.
- [ ] The owner's choice of `slab_attached_flow` is recorded at G4.
- [ ] Unit tests above pass; affected tests, ruff and `bin/quality_check.sh` are green.

## Falsification criteria

- **Memory doesn't concentrate subduction.** If A4's S2 gain over A0 is under 0.10 under every setting in G2's ranges,
  including rung 2, then a forced start, memory and seeding are not what decides where slabs concentrate. Move Phase 3
  ahead of Phase 2, because flow geometry places the trenches (#998 point 5), and revise.
- **Memory adds nothing beyond one-sided pull.** If the memory increment (A1m − A1p) and the ramp increment (A2 − A1)
  are each under 0.05, then removing the doubled pull is the whole effect. Ship the simplest one-sided rule, and revise
  the memory phases before building on them.
- **Concentration is only imposed.** If A4 passes on S2 but fresh trenches hold under 0.15 of consuming length at
  200 Myr, and A2 adds under 0.05 over A1, then the seeds carry the concentration and memory does not sustain it. The
  world would freeze its starting trenches. Revise before Phase 2, with Phase 3 first.
- **Initial slabs don't survive.** If in most worlds less than half of the initial-slab length still pulls at 100 Myr
  under every warm-up setting in range, then the seeded state is not self-sustaining in this model. Report what killed
  them (jams, flow divergence or brake), and revise before Phase 2.
- **Fronts can't carry the memory.** If identity inheritance is under 0.90 at 2 Myr steps after G1's budget, then
  persistent fronts are the wrong carrier. Use rung 2 (per-bin memory), and revise Phases 2 and 3 through `edit-rfc`.
- **Slab-driven flow can't drive.** If G4 fails at rungs 1 and 2 with `k_suction` at the top of its range, read the
  controls:
  - **The amplitude-matched random field passes:** the slab flow's geometry or depth law is wrong. Revise the kernel.
  - **Both fail:** the forcing prescriptions tested (the attached-flow settings, the depth law, amplitudes up to today's
    ×4) cannot drive in this model. That rejects those prescriptions at those settings, not slab-driven flow in general.
    The cause may be the column (RFC 0021's alternative D) or the force balance. Keep rung 3 and revise with RFC 0021.
  - **The scrambled slab field does as well as the real one:** placement carries no information, and the slabs act
    only as an amplitude source. Revise the kernel.
  - **No density conclusion** is drawn before the force attribution separates pull, suction and resistance.
- **Speed is bought by removing resistance.** If G2 or G4 pass only with the contact brake under 0.2, the slabs are not
  the driver. Revise; do not accept on concentration alone.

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
