# RFC 0023: Plates are pulled by slabs that exist: persistent boundaries, slab ribbons and slab-driven flow

- **Status:** Draft
- **Date:** 2026-12-06
- **Tracking issue:** to be created at acceptance (`start-rfc`)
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
| Pulling share of boundary, each interface counted once | 0.029–0.056 (at most 0.049–0.085) | 0.26–0.31 (at most 0.45–0.53) | 0.197 |
| Pulling bins facing a pulling bin of the other plate | 0.76–0.84 | 0.81–0.83 | one side per subduction zone in PB2002 |
| Plate-area share on plates with <10% of perimeter pulled | 0.88–0.94 | 0.21–0.27 | 0.63 |
| Median per-site trench age at 150 / 200 Myr | 21 / 15 Myr | 29 / 37 Myr | of order 50 Myr (see below) |
| Pulling bins with consumption nearby in the last 10 Myr | 0.65–0.84 | 0.65–0.84 | (every Earth slab has consumed floor) |

- **Earth's shares** are from PB2002 [[Bird, 2003]](#ref-bird2003), computed in
  [`analysis/issue995/earth-boundary-shares.json`](../analysis/issue995/earth-boundary-shares.json), where each
  interface is counted once.
- **The model's pulling share** is on the same convention. P1 first reported 0.22–0.27 for the UI default, dividing by a
  band length that counts every interface from both sides. The corrected numbers halve that band. The upper bound
  counts a contact where both sides pull twice. The lower bound removes the second side, estimated from bin counts
  (#1170 README, §2).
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

## Proposed solutions

### What happens in nature

- **Slabs drive the plates.**
  - Observed plate motions are best predicted if slabs in the upper mantle are attached to their plates and generate
    slab pull forces that account for about half of the total driving force on plates. Slabs in the lower mantle are
    supported by viscous mantle forces and drive plates through slab suction, the basal traction of the flow they excite
    [[Conrad & Lithgow-Bertelloni, 2002]](#ref-conrad2002).
  - A model of mantle density built largely from subduction history attributes the main plate-driving forces to
    subducted slabs (more than 90%), with lithospheric effects under 10%. Under whole-mantle convection, most of the slab
    buoyancy is in the lower mantle [[Lithgow-Bertelloni & Richards, 1998]](#ref-lithgowbertelloni1998).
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
  arc segments. That depth correlates only weakly with slab dip (r = 0.54 over 45 segments), and some arcs move without
  any change in slab geometry [[Syracuse & Abers, 2006]](#ref-syracuse2006).
- **Flat slabs.** A buoyant oceanic plateau can flatten a slab under a continent. Liu et al. tie the Laramide orogeny to
  the Shatsky Rise conjugate plateau passing under North America, with uplift following the plateau's eclogitization
  and removal, not its arrival [[Liu et al., 2010]](#ref-liu2010).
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
- **Phase 1 (the MVS).** Persistent contact fronts that remember how much plate has actually gone down each side of
  each trench. Only a side that has consumed plate pulls, and its pull ramps with the consumed length, so a new contact
  must be forced through its first few hundred km before it pulls in full. A new world starts with slabs at a
  concentrated set of trenches, and an exogenous warm-up pressure stands in for the flow those slabs would drive.
- **Phase 2.** Slab ribbons below each trench: the material that went down, a dip, detachment, and the arc's position.
- **Phase 3.** Mantle flow driven by the slab inventory, replacing the random centres and their ×4, with assimilation.

Each phase ships alone and is gated alone.

**Recommendation: D.** It puts the missing state in the model, first as the cheapest physically grounded piece. Each
later phase replaces a stand-in from the phase before: the warm-up pressure is replaced by slab-driven flow, and the
fixed sink length by a ribbon. The owner chose on 2026-12-06 to start worlds with subducted slabs, to allow an exogenous
warm-up pressure in the MVP, and to include all three phases in this RFC.

## Design

### Order within a step (with `slab_memory` on)

`world.step_world_progress` runs the motion solve before the collision-polarity prepass, and the deform pass after it.
Slab state is read and written at fixed points in that order:

1. **Motion solve** (`torque.shift_plates_quasistatic`). It reads the fronts as the previous step left them, after that
   step's topology changes re-homed them. Each band node finds its front, and the pull reads that front side's slab.
   Nothing about a front is written here.
2. **Prepass** (`collision_polarity.observe_contacts`). Plates have moved and none has deformed. Fronts are rebuilt
   from the moved geometry and matched to the stored ones (Phase 1a). Geometry (normal, length, class) is updated. Slab
   state is carried by identity, not grown.
3. **Deform** (`_retreat` inside each plate's `deform()`). Each cell that goes down the trench is attributed to the
   front side it went down at. This is the `subducted = removed & ~donors` mask that `record_sink_by_mask` books, so
   terrane donors, docked plateau patches and suture donors are excluded. Its area, and in Phase 2 its mantle-lithosphere
   volume, are added to that side's tally for the step. A subducted cell with no front side within the match distance
   (an interior carve, or a band node no front covers) goes to an `unfronted` tally.
4. **Commit** (`collision_polarity.finish_deform_pass`). Each side's consumed length `C` grows by its tally's area
   divided by the front's length, and the side records the step's consumption rate.
5. **Topology** (`collision_polarity.begin_topology` / `end_topology`, around `merge_split.apply_topology_changes` and
   the gap fill). Fronts are re-homed as `CollisionFront` records are (below).

So the pull in a step reads the slab as it was at the end of the step before: a one-step lag, accepted, and pinned by a
unit test. Fronts use their own KD-trees, not `BoundarySearchCache`, so building them cannot change cache reuse in the
force or deform passes.

### Phase 1a: persistent contact fronts (no behaviour change)

**What a front is.** A `ContactFront` (new) is one paired segment of boundary between two plates. It holds:
- an id, and both plate ids, with side A the lower plate id, so the normal's sign is reproducible;
- each side's band nodes, stored in that plate's own local frame, as `CollisionFront.side_points` already does;
- a unit normal from side A to side B, and a length in m, counted once for the interface;
- its contact age (years since the pair first touched here);
- its class (convergent, divergent or transform, from relative motion along the normal);
- for **each side**: the consumed length `C` (m), the onset time (first consumption), the last consumption time, the
  last step's consumption rate (m/yr), and in Phase 2 its ribbon;
- an inactive-since time when the front was not matched this step.

**Construction** (as prototyped in #1170 P2), in the prepass, which already holds every plate's boundary search:
1. For each plate pair, link both sides' band nodes (within `reach_rad`) that lie within 2.5 node spacings of each
   other into stretches.
2. Cut each stretch into chunks about 1,250 km long along its principal axis. The chunk length is physical, so a finer
   grid does not double the number of fronts. P2 used 10 spacings, which is 1,250 km at density 1.
3. Give each chunk a tangent by PCA in the tangent plane, and a normal pointing from side A to side B.
4. Leave out a chunk whose spread has no clear direction (principal-to-secondary ratio under 1.2).

**Identity.** A new chunk inherits a stored front of the same plate pair if, on either side, at least half its nodes
lie within the match distance of that side's stored nodes, carried into this step by the plate's own rotation. Either
side counts because the down-going side loses its leading cells to retreat every step, while the overriding side keeps
its own.
- **Match distance.** The match distance is the larger of 1.5 node spacings and the largest per-step retreat distance
  `_retreat` allows. A trench retreating at 10 cm/yr over a 2 Myr step still matches.
- **Two chunks claiming one front.** The larger overlap keeps the id. The other takes a new id and copies the parent's
  onset and `C`. `C` is a length per unit of trench, so copying it double-counts nothing.
- **Two fronts merging into one chunk.** The chunk takes the larger front's id, the length-weighted mean of the two
  `C`s and the earlier onset.
- **Unmatched fronts.** A stored front not matched this step stays, inactive and not pulling, for `T_dead`, and can be
  matched again within that time. The #1170 prototype forgot such fronts at once.

**Topology** (`collision_polarity.end_topology`, with `merge_split`'s lineage, as for `CollisionFront`):
- **A plate splits across a front's side.** That side's points go to whichever child holds them. If both children hold
  some, the front splits: each child front takes the points it holds and copies `C`. In Phase 2, the ribbon's volume is
  divided by along-strike share, never copied.
- **The two plates merge.** The front becomes interior. It is retired, and its slab detaches (Phase 2).
- **A side's plate is removed** (consumed or defunct). The front is retired, and its slab detaches (Phase 2).

**Contested nodes and plates with no neighbour.** A node with no neighbour within reach belongs to no front. A contested
node (inside a neighbour's polygon) joins the front of its nearest band node. The contested test itself is unchanged.

### Phase 1b: pull reads the slab that exists, on the side that has one

**Why consumption, not convergence.** The memory counts plate that has actually gone down, from the cells `_retreat`
removes. It does not count closing motion `v_n × dt`.
- **What convergence would get wrong.** Closing motion keeps accumulating where nothing is consumed: at a contact jammed
  by continental crust, where #177's arc budget caps a margin's retreat, and against a craton edge. That would grow pull
  from a slab that does not exist, which is the defect P1 measured: 16–35% of pulling bins had no consumption nearby.
- **What consumption gives.** It also decides the side: the side whose cells go down is the down-going side. No
  polarity rule is needed once consumption starts. Phase 2 then fills the ribbon from the same cells, so the volume has
  one owner.
- **Its cost.** `_retreat` peels at most `max_cells` per step. At the fastest trenches, consumption can lag
  convergence, so `C` errs short: the model then sees a younger slab than the kinematics imply, never a slab that isn't
  there.

**Who pulls.** With `slab_memory` on, a band node pulls when:
- it is on side X of a front with `C_X` > 0;
- its crust goes down (`torque.down_going_crust`);
- its contact is not diverging (`torque._jam_contact`, the test RFC 0021's geometric option uses).

This replaces `subducting_boundary_mask` and RFC 0021's B.4 options for that world.
- **No speed gate.** The 1 cm/yr closing gate no longer decides, so a slab that exists keeps pulling at a stalled
  contact, which is what B.4 aimed at. Seeded slabs also pull at t=0, when every plate is at rest.
- **Who does not pull.** A node on no front, or on a side that has consumed nothing, does not pull. At an ocean–ocean
  contact, only the side that has gone down pulls. Both pull only where both have actually consumed plate, as in a
  polarity reversal.

**Pull and drag.** Per node,

    F_pull = max(B, 0) × L̄_X × ds × f_pull        (N)
    K_drag uses L̄_X × ds in place of SUBDUCTION_LSINK_M × ds

- `B` is today's `column_buoyancy_pa`, with RFC 0021's force column where that is on, and `f_pull` its pull fraction.
- `L̄_X` is the step mean of `min(C_X(t), L_sink)`, with `L_sink` = `SUBDUCTION_LSINK_M` (250 km). `C_X(t)` is
  extrapolated from the side's last consumption rate `r_X`, so
  `L̄_X = (1/dt) ∫₀^dt min(C_X + r_X t, L_sink) dt`, in closed form. A step that crosses the cap therefore has nearly
  the same impulse at 1 and 2 Myr steps.
- Sunk-slab drag (`slab_drag_coefficient_matrix`) acts on the same nodes, through `slab_drag_nodes` and its form, and
  scales with the same `L̄_X`. A short slab has less area to shear against the mantle. Pull and drag scale together, so
  for a slab alone the terminal trench-normal speed does not change with length. The ramp acts through the balance with
  basal drag, ridge push, the flow and the contact brake. G2's speed criterion is read with that in mind.

**Scale check.**
- **Mature trenches.** A trench that has consumed at least 250 km pulls exactly as today. Mature pull averages
  2.9×10¹² N/m in RFC 0021's G0.
- **New trenches.** At Gurnis et al.'s 100–150 km transition, a ramped slab pulls 40–60% of that, 1.2–1.7×10¹² N/m.
  That is below their 2–3×10¹² N/m peak resistance, so the ramp is consistent with a forced start. It is not a force
  balance, though: the model has no bending resistance, so anything that pushes a contact through 250 km makes it pull.
- **Ramp duration.** At 5 cm/yr the ramp takes 5 Myr; at 1 cm/yr, 25 Myr. Under ×4 flow, plates move at Earth-like
  speeds of several cm/yr (#998), so a contact the flow drives gets through the ramp in under 10 Myr. That is the main
  risk to concentration (G2), and rung 2 of the ladder below adds the missing resistance.

**Why this could concentrate.** Three effects, which G2 separates:
- only the consumed side pulls, removing the second side at about four in five pulling contacts;
- a contact pulls only after plate has gone down there;
- it pulls in full only after 250 km.

Trenches that are fed keep pulling. This is the hypothesis Phase 1's gate tests.

### Phase 1c: the initial world starts with slabs

At generation, after `initial_rock_ages.assign_initial_rock_ages`, a seeding pass (new) builds the fronts on the
starting layout and chooses which of them are already subduction zones. It runs after the read-only rock-age solve, so
that solve does not see the warm-up.

1. **Candidates.** Fronts with an oceanic side, whose down-going side follows RFC 0021's B.4b rule: the older floor
   (`node_created_years`) goes down, and an undated side counts as older. With equal ages, the side with the longer
   oceanic length goes down. A candidate must not be diverging under the read-only motion solve.
2. **Score.** Random worlds score by down-going floor age times front length: old floor is the densest, and Earth's
   longest trenches consume old floor. Their t=0 solve reflects the random flow alone (#998), so its closing rate only
   breaks ties. Premade and painted worlds have a mantle fitted to real or requested motions, so their closing rate is
   trustworthy and they score by closing rate times length.
3. **Select** the highest-scoring candidates until their length reaches `f_seed` of the world's total front length,
   each interface counted once as PB2002 counts it (design choice: 0.20, Earth's 0.197). Neighbouring candidates of
   the same plate pair are taken together, so a trench is not left with holes. A run of selected neighbouring fronts is
   one **trench system**.
4. **State.** Each selected front's down-going side starts **mature**, with `C₀ = L_sink`, so it pulls in full from t=0.
   In Phase 1 that is all the seeding does.
5. **Age, for Phase 2 only.** Each trench system draws an initial age `a₀` from an exponential with a median of
   66 Myr, clipped to [10, 200] Myr. The median follows "half began in the Cenozoic", a count of systems on Earth, so
   the draw is per system, not per front, and is a weak prior. `a₀` sets Phase 2's initial ribbon, and nothing in
   Phase 1 reads it.

- **Random stream.** The draws use their own stream, `np.random.default_rng([seed, INITIAL_SLAB_STREAM])`, with
  `INITIAL_SLAB_STREAM` a fixed integer constant (new). It shifts no existing generation draw. A string key would raise
  in the repo's NumPy.
- **Premade worlds.** Earth and Pangaea restrict candidates to fronts within 1,250 km of a trench entry of their own
  candidate list: `real_plates.load_ridge_trench_candidates` for Earth, and
  `real_plates.pangaea_ridge_trench_candidates` for Pangaea.
- **Painted worlds** (#1161) use the random-world rule, with closing-rate scoring.

### Phase 1d: exogenous warm-up pressure

Until Phase 3 exists, nothing makes the initial slabs drive mantle flow. The owner allowed an exogenous pressure to warm
up the world (2026-12-06). **This RFC reads that as a prescribed, fading stand-in for the suction of the initial slabs
(W1).** The owner should confirm this reading at review.

- **Centres.** Each initial-slab front adds one downwelling convection centre (`mantle.ConvectionCenter`, negative
  strength). It sits at the front's midpoint, offset 300 km toward the upper plate. Fronts are chunks of about
  1,250 km, so a long trench gets a row of centres. That row acts like a line sink: their pulls along the trench cancel
  except near its ends.
- **Strength and reach.** A centre's strength is `−k_warm × MANTLE_FLOW_REFERENCE_RATE × (length / 1,250 km)`. Its
  falloff is `f_warm` (design choice: 0.25 rad, about 1,600 km), regional, as upper-mantle slab suction is. The
  random centres' 0.55 rad would make the offset meaningless.
- **Fading.** The warm-up field is added to what `mantle.world_flow_at` returns, after `mantle_flow_multiplier` is
  applied, so ×4 does not amplify it. It is weighted by `w(t) = exp(−t / τ_warm)`. A step uses its mean weight,
  `(τ_warm / dt)(e^{−t₀/τ_warm} − e^{−t₁/τ_warm})`, so the impulse does not depend on the step length.
- **Bound.** The warm-up field's speed is clipped at each point to `v_warm_max` (design choice: 5 cm/yr, a typical
  plate speed), so overlapping centres cannot add up without limit. G2 reports the composed field's peak speed against
  `mantle.MAX_PLATE_RATE` (15 cm/yr).
- **Values.** `τ_warm` = 50 Myr (design choice, within the 50–200 Myr an upper-mantle slab takes to cross the
  lower-mantle depths that drive suction at 10–40 mm/yr). `k_warm` = 1 (design choice).
- **Known artefact.** A point downwelling pulls inward from every direction, including along the trench, which slab
  suction does not. G2 reports the along-trench flow speed at initial fronts.
- **What it does not touch.** The random centres and `mantle_flow_multiplier` are unchanged in Phase 1.

The other reading, a ×4 random flow that fades to ×1, would change the steady flow that every other G2 arm runs on. So
it belongs with Phase 3, where retiring ×4 is the goal, not in Phase 1's ladder.

**Fallback ladder for Phase 1.** Each rung is pre-authorized if the rung above it fails G1 or G2 after its iteration
budget.

| Piece | Rung 1 (primary) | Rung 2 | Rung 3 |
|---|---|---|---|
| Front carrier | Chunked fronts tracked in plate-local frames (1a) | Per-bin memory on `collision_evidence`'s consumption bins, which already record each consumed cell and the plate that overrode it, with no fronts | Today's per-node mask with no memory (no change) |
| Pull memory | One-sided, consumption-gated ramp (1b) | Rung 1 plus an initiation resistance: while `C_X` < `L_init` (150 km), the front side adds `R_peak (1 − C_X / L_init)` (`R_peak` 2.5×10¹² N/m, Gurnis et al.) to its contact resistance capacity (`torque.CONTACT_RESISTANCE_N_PER_M`'s path) | One-sided consumption gate with no ramp (G2's arm A1) |
| Initial slabs | Scored selection to `f_seed` (1c) | Every oceanic down-going candidate seeded mature | No initial slabs |
| Warm-up | W1, fading regional downwelling at initial slabs (1d) | W3: none | |

### Phase 2: slab ribbons, detachment and the arc

Phase 2 ships in two parts, so that changing where arcs write crust is gated apart from the ribbons.

**2a: ribbons, pull, conservation and detachment.**

Each front side that has consumed plate owns a **slab ribbon** (new): a down-dip list of segments.
- **Segments.** Segments are binned by entry time in 1 Myr windows, whatever the step, so a 5 Myr step appends the same
  segments as five 1 Myr steps. Each segment holds:
  - its entry window;
  - the area-weighted floor age at entry;
  - its routed volume (`Hm` × area of the cells that went down, from step 3 of the step order);
  - its down-dip length (consumed area / front length);
  - its buoyancy `B_k`, from RFC 0021's B.3 force column at entry where that is on, else from `Hm`;
  - the plateau and arc crust it carried (`plateau_crust_m`, `arc_crust_m`).
- **One owner per quantity.** Volume is the conserved quantity. Length and thickness are derived from it, and `B_k`
  is a property of the segment, not a second volume.
- **Geometry.** Two dips, because the arc reads the shallow one and back-arc stress the deep one:
  - `δ_s` above 125 km and `δ_d` below it, with depth `z` accumulated down the ribbon;
  - **Rung 1:** `δ_d = 58° + 10° × u + k_v × v_up`, clamped to [10°, 80°]. `u` is +1 under an oceanic overriding plate
    and −1 under a continental one, which gives Lallemand et al.'s 20° difference. `v_up` is the overriding plate's
    absolute trench-normal velocity, positive away from the trench. `δ_s = δ_d − Δ_s`, with `Δ_s` = 26° to start
    (a reviewer reads Lallemand et al.'s shallow mean as about 32°, which is not yet rechecked);
  - **Rung 2:** fixed dips of 58° and 32°;
  - floor age does not set dip, because Lallemand et al. find no correlation with it. Dip is a tunable parameter, not a
    law.
- **Pull.** The down-dip component of the slab's weight sets the pull. It is the vertical extent of each segment times
  its buoyancy:

      F_pull = f_pull × ds × max(0, Σ_k B_k × Δz_k)        Δz_k: segment k's vertical extent above z_pull

  - **The depth cap.** `z_pull` = `L_sink × sin 58°` (212 km), so a mature slab at the reference dip pulls exactly as in
    Phase 1. A steeper slab pulls a little more, and a shallow one less. Leaving out `sin δ` would make a 10° slab pull
    5.8 times too hard.
  - **Raising the cap.** Raising `z_pull` toward 660 km would raise mature pull about 3 times. That is a calibration for
    RFC 0021's revision, not part of this RFC.
  - **Buoyant segments.** A buoyant segment (`B_k` < 0) subtracts from the sum. The surface column's `B` no longer
    multiplies the pull: a young, light column entering above an old, dense slab still feels the old slab.
  - **Drag** scales with the same vertical extent, divided by `sin 58°`, so that at the reference dip it matches
    Phase 1.
- **Flat slab.** A segment whose subducted cells carried more than `h_flat` (design choice: 3 km area-weighted mean) of
  plateau or arc crust gets the dip `δ_flat` (design choice: 10°). Docked patches never enter a ribbon (RFC 0007).
  `column_buoyancy_pa` counts no oceanic crust, which `torque.continental_crust_m` leaves out because it turns to
  eclogite as it subducts. So this trigger reads the tracers, not `B`.
  Upper-plate shortening far inland is a follow-up, not Phase 2.
- **Below 660 km.** A segment whose top passes 660 km moves to the free-slab inventory (Phase 3). It keeps a reference to
  its ribbon, so detachment can find it, but its volume is owned by the inventory only.
- **Initial ribbons.** A seeded front side gets segments back-filled at `v_seed` (design choice: 5 cm/yr) for its
  system's `a₀`. Their volume is the down-going floor's `Hm` times area. The part deeper than 660 km starts in the
  inventory, at the depths the sinking law gives. The total is booked once as the opening balance
  (`initial_slab_hm_m3`).
- **Detachment.**
  - **The jam clock** runs while RFC 0008's `jam_mask` covers more than half the side's down-going nodes. It pauses when
    the jam drops below half, and resets after `T_dead` with no jam.
  - **Detachment by jam.** The ribbon detaches when the clock reaches `T_break(a)`. Here `a` is the area-weighted entry
    age of the segments that entered in the 20 Myr before the jam began, the slab near the necking depth. `T_break` is
    10 Myr at `a` ≤ 20 Myr, rising linearly to 20 Myr at `a` ≥ 60 Myr [[van Hunen & Allen, 2011]](#ref-vanhunen2011).
  - **Trench death.** A side with no consumption for `T_dead` (10 Myr), while its jam clock is not running, also
    detaches. A jam therefore suspends trench death, and cannot be pre-empted by it.
  - **Within a step.** Detachment happens at the continuous time the clock crosses its threshold. That step's pull is
    weighted by the share of the step before detachment.
  - **Simplification.** Each front is a chunk of about 1,250 km with its own clock, so a tear advances chunk by chunk. At
    100–150 mm/yr a tear crosses a chunk in 8–12 Myr, comparable to the clocks' spread. A whole chunk letting go at once
    is a stated simplification.
  - **After detachment.** A detached ribbon stops pulling and joins the free-slab inventory.
- **Conservation.** A live account (`World.slab_ledger`, new), not the debug-only `hm_ledger`, holds these reservoirs:
  - routed subduction (cumulative), including `unfronted`;
  - the opening balance;
  - the ribbons;
  - the inventory;
  - `assimilated`.

  Every step, ribbons + inventory + assimilated = opening balance + routed subduction, to 1e-9 relative. Unfronted
  cells go straight into the inventory, as slab at their location. In a run with `debug_diagnostics` on, routed
  subduction equals `hm_ledger`'s `"oceanic_and_deep_subduction"` sink of the same run. The `Hm` that polarized fronts
  transfer (`crust_transfer`, `suture_hm_subducted_m3`) stays in its own account; bringing it in is a follow-up. Craton,
  continental-material and mobile-cover ledgers keep their current sinks: a ribbon carries mantle lithosphere only.

**2b: the arc reads the ribbon.**
- **Where the arc is.** The arc sits where the slab top reaches `z_arc` = 110 km, at a horizontal distance of
  `110 km / tan δ_s` from the trench: about 140 km at 38° and 300 km at 20°. A ribbon that has not reached 110 km has no
  arc yet.
- **The band.** It is the upper plate's continental-coded nodes within `w_arc` (design choice: the larger of 50 km and
  half a node spacing) of that line. Distance is measured to the front's side points with their own KD-tree, not
  through `dist_to_neighbor`, which is infinite beyond `reach_rad`. A flat slab can put the arc 600 km inland.
- **What changes.** The rest of the eligibility is unchanged: continental-coded nodes facing a converging oceanic
  neighbour. The band replaces `lithosphere_plate.continental_arc_band`'s fixed-reach band. So it also sets #177's
  margin-retreat budget (`oceanic_override_retreat_budget_hc`) and juvenile arc crust, and G3b measures both.

### Phase 3: mantle flow from the slab inventory

- **The inventory** is a set of slab parcels, stored as flat arrays: position, depth, volume, buoyancy and a ribbon
  reference. Parcels are binned on a fixed grid of about 3,000 equal-area cells (HEALPix `nside` 16) and 100 km depth
  bins. Their number is bounded by the occupied bins, not by the number of segments ever written.
- **Sinking.** A slab still attached in the upper mantle descends with its ribbon, at the trench's convergence. A
  detached slab above 660 km sinks at `v_um` (design choice: 50 mm/yr, no source; sensitivity 25–100 mm/yr). Below
  660 km it sinks at `v_lm(z)`, falling from 25 mm/yr at 660 km to 12 mm/yr at 1,700 km, then constant
  [[van der Meer et al., 2018]](#ref-vandermeer2018). `v_lm` is piecewise linear in depth, so the depth path within a
  step is integrated in closed form.
- **Assimilation.** A slab is assimilated when it reaches 2,890 km, which at these rates takes 100–200 Myr from 660 km.
  Its volume moves to `assimilated`. A safety cap of 500 Myr in the inventory is a bound, not a knob.
- **Flow, rung 1 (slab-driven only).** The random centres are removed and `mantle_flow_multiplier` returns to 1,
  including the UI default. Each occupied parcel `i` is a downwelling centre at its surface projection, with
  - strength `−k_suction × Δρ g V_i × a(z_i) × (f₀ / f(z_i))²`;
  - falloff `f(z) = f₀ + 0.8 rad × z / 2,890 km`, with `f₀` = 0.4 rad: deeper sources act more broadly;
  - attenuation `a(z) = exp(−z / z_att)` (design choice: `z_att` = 1,000 km), since surface traction from a deep load
    decays with depth.

  The `(f₀/f)²` factor keeps a broad deep source from carrying more total traction than a shallow one of the same load.
  `k_suction` is in rad yr⁻¹ N⁻¹. Its starting value is amplitude-matched: chosen once, on G0's initial-slab inventory,
  so the RMS surface flow equals today's random field at ×1. Its range runs from ×0.25 to ×4 of that, and the top of
  the range is today's ×4 amplitude, which #998 calls non-physical. G4 cannot pass by exceeding it. The depth law is
  the strongest untested assumption in Phase 3.
- **Flow, rung 2 (slab plus random).** Rung 1 plus the random field at ×1.
- **Flow, rung 3 (fitted).** Centre positions come from the inventory, and strengths come from
  `mantle.fit_center_strengths`, with the target velocity sign set by each slab's descent, as Earth's premade world
  does.
- **Flow, rung 4.** The static random flow with #998's ×4 and brake 0.5 (today's UI default).
- **One snapshot per step.** The flow is evaluated once per step, over occupied parcels with numpy blocks or Rust, and
  every reader in the step uses it: the force solve, topology and gap fill.
- **The warm-up.** Phase 1d's centres are replaced by the initial slabs' own inventory, so the fade becomes sinking and
  assimilation.

### Bounds, timestep robustness and conservation

- **Bounds.**
  - `C ≥ 0`; `L̄` lies in [0, L_sink] and `w(t)` in [0, 1]; the warm-up speed is at most `v_warm_max`.
  - Dips lie in [10°, 80°]; segment and parcel volumes are ≥ 0; pull is ≥ 0 after the signed sum.
  - Assimilation never removes more than a parcel holds, and `k_suction` lies within its stated range.
- **Timestep.**
  - `C` and ribbon volume are sums of what `_retreat` removed. Pull uses the step mean of the length factor along the
    extrapolated path. The warm-up uses the step-mean weight.
  - Segments bin by 1 Myr entry windows. Sinking integrates each parcel's depth path.
  - Detachment and trench death compare continuous elapsed time with `T_break` and `T_dead`, and weight the crossing
    step. Front identity matches in plate-local frames, with a match distance covering a step's retreat.
  - Every gate reports 1 and 2 Myr steps. 5 Myr steps fail RFC 0008's step check for unrelated reasons (#452), so 2 Myr
    is the second step size. Users may step 5–10 Myr: the 1 Myr segment bins and continuous-time clocks keep the state
    the same, and pull lags by one longer step.
- **Ownership.** One owner per volume, in this order:
  1. the surface plate, until `_retreat` removes the cell;
  2. the ribbon of the front side it went down at, or the inventory if unfronted;
  3. the inventory, once detached or below 660 km;
  4. the assimilated sink.

  A split front divides its ribbon's volume by along-strike share; it never copies it. A merged front keeps the union
  of its parts' segments. A retired front's ribbon detaches. No volume is counted in two reservoirs.

### Runtime and saves

- **Runtime.**
  - **Fronts** cost 0.02–0.04 s per step at density 1 (P2). G1 measures the cost at density 1 on 20 seeds, and spot
    checks density 4 on 3 seeds, where chunks of a fixed 1,250 km keep the front count unchanged. The budget is 2% of a
    step, and rung 2 is the fallback if fronts go over it.
  - **Ribbons** add at most one segment per front side per 1 Myr window.
  - **Phase 3's flow** costs one evaluation per step over occupied parcels, in blocks. G4 measures it against a 5%
    budget at density 4.
- **Saves.** New `World` fields are listed in `persistence._backfill_added_fields`' mutable-default table:
  - `contact_fronts` (list, default empty);
  - `slab_memory` (switch, default False);
  - `warmup_centres` (list, default empty);
  - `slab_inventory` (Phase 2–3, flat arrays, default empty);
  - `slab_ledger` (dict, default empty);
  - `next_contact_front_id` (int, default 0).

  The v5 `.bloom` writer (`npz_save`) stores the arrays as arrays, not as nested records.
- **Old saves** load with `slab_memory` off and continue exactly as before. Phase 1 has no bootstrap for them.
- **New worlds.** `generate_world_progress` sets `slab_memory` from a module constant (`SLAB_MEMORY_FOR_NEW_WORLDS`,
  new). It is False until Phase 1 is adopted, and flipped by the adopting PR. Gate runs set it through `world_knobs`,
  so gate worlds and user worlds cannot diverge silently.
- **Retired fields.** No pickled field is removed. If one ever is, `npz_save._RETIRED_FIELDS` lists it.

### Knobs

- **Development seeds:** the 20 in
  [`analysis/issue958/development-seeds.json`](../analysis/issue958/development-seeds.json), for every search.
- **Held-out seeds:** 20, frozen in G0 by the derivation in `bin/debug/freeze_rfc0021_heldout.py`, with the label
  `mantle-bloom/rfc0023/v1/heldout/{index:02d}`. Each seed is the SHA-256 of its label: the first four bytes as a
  big-endian integer, masked with `0x7fffffff`.
  - **Exclusions.** A seed is skipped if it is zero, a repeat, or any seed in #797's preregistration, the development
    set or RFC 0021's held-out set (`analysis/issue958/heldout-seeds.json`).
  - **Use.** The 20 integers are committed in G0 and scored once at acceptance.

| Knob | Phase | Start | Source | Tuning |
|---|---|---|---|---|
| Chunk length; link distance; aspect gate | 1a | 1,250 km; 2.5 spacings; 1.2 | #1170 P2/P3 (tuned on early worlds only) | G1 sensitivity at 750 and 1,750 km |
| Match distance | 1a | max(1.5 spacings, the largest per-step retreat) | #1170 P3; a step's retreat | G1 |
| `L_sink` (ramp length) | 1b | 250 km | `SUBDUCTION_LSINK_M`; spans Gurnis et al.'s 100–150 km | G2 over 150–400 km |
| `L_init`, `R_peak` (rung 2) | 1b | 150 km, 2.5×10¹² N/m | Gurnis et al. | G2, only if rung 2 is reached |
| `T_dead` | 1a, 2 | 10 Myr | Design choice | G2 over 5–20 Myr |
| `f_seed` | 1c | 0.20 | Earth's 0.197 subduction share (PB2002, #995) | G2 over 0.10–0.30 |
| `a₀` median, clip; `v_seed` | 1c, 2 | 66 Myr, [10, 200] Myr; 5 cm/yr | Gurnis et al. (weak prior); design choice | Phase 2 only; sensitivity at 40 and 100 Myr in G3a |
| `τ_warm`, `k_warm`, `f_warm`, `v_warm_max` | 1d | 50 Myr, 1, 0.25 rad, 5 cm/yr | Design choice, from lower-mantle sinking times | G2 over 20–100 Myr, 0.5–2, 0.15–0.55 rad |
| `δ_d` intercept and `u` term; `k_v`; `Δ_s`; `δ_flat`; `h_flat` | 2 | 58°, ±10°; fitted; 26°; 10°; 3 km | Lallemand et al. (`Δ_s` not rechecked); design choice | G3a |
| `z_pull` | 2 | 212 km | Parity with Phase 1 | Fixed here; RFC 0021's revision |
| `T_break(a)` | 2 | 10 → 20 Myr over 20–60 Myr | van Hunen & Allen | G3a over 10–25 Myr |
| `z_arc`, `w_arc` | 2b | 110 km; max(50 km, ½ spacing) | Syracuse & Abers; design choice | G3b |
| `v_um`, `v_lm(z)` | 3 | 50 mm/yr; 25 → 12 mm/yr | Design choice; van der Meer et al. 2010, 2018 (order of magnitude) | Fixed; sensitivity ×0.5 and ×2 |
| `k_suction` | 3 | Amplitude-matched to the random field at ×1 | Design choice | G4 over ×0.25–×4 of the start |
| `z_att`, falloff law | 3 | 1,000 km; 0.4 + 0.8 z/2,890 km rad | Design choice | G4 sensitivity at 500 and 2,000 km |

The literature constrains `L_init`, `R_peak`, `f_seed`, the dip terms, `T_break` and `v_lm`, and the `a₀` median only
weakly. The others are calibration assumptions, and each has a sensitivity run.

### Diagnosis gates

Every gate runs plates-only (`simulate_climate_biomes = False`) with `split_method = "rift_lines"` at the rifting
baseline plus the `flow4-brake0.5` settings of [`analysis/issue1170/settings.json`](../analysis/issue1170/settings.json),
which are the UI default. G4 changes the flow. The step is 1 Myr, with 2 Myr on five seeds as the step check.
Comparisons use the [`replay-ab` Scorecard Table](../.agents/skills/replay-ab/SKILL.md#scorecard-table). The iteration
budget is 3 per gate. Criteria are judged on the medians over seeds at each of 100, 150 and 200 Myr, and each sample
must pass. 50 Myr is reported, but trench ages are capped by elapsed time there.

**One scorer for every arm.** `bin/debug/slab_scorer.py` (new, G0) builds fronts offline with #1170's construction from
each sampled step's geometry. It does this for the control and the treatment alike, so no metric changes definition
between arms; the model's own fronts are a diagnostic only. It reports:
- **S1, pulling share, each interface counted once:** the length of fronts with a pulling node on either side, divided
  by total front length. "Pulling" means a positive pull force. Two more measures sit beside it:
  - **S1w, force-weighted:** total pull over the pull every down-going band node would have at `L_sink`;
  - **two-sided share:** the share of pulling front length where both sides pull.
- **S2:** the plate-area share on plates with less than 10% of their own perimeter pulled.
- **Trench age:** time since each offline-tracked front first had consumption, with a gap allowance of 3 Myr of
  elapsed time (not steps), weighted by length. Fronts descended from initial slabs are reported separately and kept out
  of this metric. #1170's per-site age is reported alongside, for continuity.
- **Fresh-trench share:** the share of consuming front length on fronts not descended from initial slabs.
- **Validity watch:** plate count, splits and merges per 100 Myr, land fraction, craton area, and the composed flow's
  peak and along-trench speed.

1. **G0: harness and baseline.**
   - Freeze and commit the held-out set.
   - Build `slab_scorer.py`. On #1170's P1 captures, check that its S2 matches P1's and that S1 lies inside P1's
     corrected bounds.
   - Score the control A0, today's code under `flow4-brake0.5`, on the 20 development seeds for 200 Myr. Record every
     metric above, mean crust speed and #998's acceptance count.
2. **G1: fronts (MVS gate for 1a).** Fronts are built as a diagnostic, with `slab_memory` off. The gate requires:
   - replays bit-identical to `origin/main`;
   - front coverage of at least 0.95 of band nodes;
   - identity inheritance of at least 0.95 per step at both 1 and 2 Myr;
   - build cost under 2% of a step at density 1 on 20 seeds, with a density-4 spot check on 3 seeds;
   - every save in `test_persistence.py`'s set loads unchanged.

   Manufactured unit tests cover a plate split and a merge across a front, a front unmatched for less than `T_dead` and
   then re-matched, and a fast-retreating trench matched at 2 Myr steps. Failure after the budget steps down to rung 2.
3. **G2: what concentrates subduction (MVS gate for 1b–1d).** Arms are cumulative, so each adds one piece:

   | Arm | Contents |
   |---|---|
   | A0 | Control (today) |
   | A1 | Fronts; one-sided, consumption-gated pull at full length (no ramp) |
   | A2 | A1 + the 250 km ramp |
   | A3 | A2 + initial slabs |
   | A4 | A3 + the W1 warm-up (full Phase 1) |

   - **Seeds.** A1–A3 run on 10 development seeds and are reported as attribution: each arm's S2 gain over the one
     before. A4 and A0 run on all 20, and the gate is A4 with the adopted rungs against A0.
   - **S2:** at least A0's +0.15, and at least 0.35. Earth is 0.63; A0 is 0.21–0.27.
   - **S1 (counted once):** within 0.10–0.30 (Earth 0.197). This also keeps S2 from rising only because almost nothing
     pulls.
   - **Two-sided share:** at most 0.20.
   - **Trench age (fronts not from initial slabs):** at least A0's, and at least 30 Myr at 150 and 200 Myr.
   - **Initial slabs persist:** at 100 Myr, when the warm-up has faded to 14%, at least half of the initial-slab front
     length still pulls, in at least 15 of 20 worlds.
   - **Fresh trenches form:** at 200 Myr, at least 0.30 of consuming length is on fronts not descended from initial
     slabs. This shows that concentration is not only imposed by seeding.
   - **Mean crust speed:** no more than 25% below A0.
   - **Validity:** median plate count within 5 and 1.5 times A0's.
   - **Ledgers:** mantle-lithosphere ledger closure unchanged (1e-9 relative).
   - **Step check:** on five seeds, 2 Myr within 15% of 1 Myr on S2 and S1. A unit test compares the accumulated pull
     impulse at 1 and 2 Myr steps across a cap crossing, within 5%.

   **Outcomes.**
   - **An S2 gain between +0.10 and +0.15** is inconclusive. It spends one remaining iteration, then goes to the owner.
   - **If A1 alone meets every criterion,** the ramp is not needed for concentration. Phase 1 can ship as A1 plus
     whatever A3 and A4 add, and the ramp stays a knob.
   - **Rung 3 for initial slabs (none)** is judged without the persistence and fresh-trench criteria.

   Manufactured unit tests:
   - a contact underthrust by external forcing, then released;
   - a seeded slab at zero closing pulls;
   - a closing contact that consumes nothing never pulls;
   - polarity is taken from the consumed side, at an ocean–ocean contact.
4. **G3a: ribbons (Phase 2a).**
   - **Conservation:** the live identity holds to 1e-9 relative at every step. In a `debug_diagnostics` run, routed
     subduction equals `hm_ledger`'s sink in the same run.
   - **Parity:** with `B_k` uniform and the reference dip, pull matches Phase 1 within 1% per trench.
   - **Inherited load:** a two-material fixture (young floor entering above an old slab) pulls by the old slab's `B_k`,
     not the surface column's.
   - **Detachment:** in a manufactured jam, the ribbon detaches `T_break(a)` after the jam began, with the crossing step
     weighted, at 1 and 2 Myr. A trench-death case shows that the jam clock suspends `T_dead`.
   - **Split and merge:** a manufactured split divides ribbon volume, and their sum is unchanged.
   - **Flat slab:** a manufactured plateau entering a trench gives segments at `δ_flat`.
   - **Dip:** the development cohort's deep dips have a mean of 58 ± 14°, with oceanic-overriding dips steeper than
     continental-overriding ones.
   - **G2 held:** G2's metrics do not regress by more than 10%.
   - **Step check:** conservation, dip and G2 metrics at 1 and 2 Myr.
5. **G3b: the arc (Phase 2b).**
   - On a manufactured normal-to-flat transition, the arc moves inland. Arc crust production and #177's deep
     continental loss are reported before and after the change.
   - On the cohort, arc crust production and deep continental loss stay within 20% of G3a's. If they do not, the
     change is reported and goes to the owner, since it moves crust budgets.
   - Step check at 2 Myr.
6. **G4: slab-driven flow (Phase 3).** Brake 0.5, on the 20 development seeds, at 1 and 2 Myr steps (2 Myr within
   15%). The gate requires:
   - mean crust speed of 3–5 cm/yr (RFC 0021's T1);
   - #998's acceptance of at least 10 of 20 worlds at 50 Myr (its section 5 rule);
   - a fastest-to-slowest world speed ratio of at most 3 (RFC 0021's T7);
   - G2's S2 and S1 held;
   - flow cost within 5% of a step at density 4.

   **Controls for attribution:** flow off; and a random field amplitude-matched to the slab flow's RMS. A manufactured
   detached slab must produce convergent surface flow above itself. Failure after the budget steps down rung by rung to
   rung 4, which keeps Phases 1–2 and today's flow.

**Refinement targets** (follow-up issues, not gates):
- S2 within 0.63 ± 0.10;
- S1 within 0.20 ± 0.05;
- a median trench age of order 50 Myr;
- RFC 0021's T2: slab-attached plates at least 2.5 times faster;
- back-arc extension where the deep dip exceeds 50° and shortening where it is under 30°;
- inland shortening above flat slabs;
- the polarized fronts' `Hm` brought into the slab ledger.

## Detailed design (provisional touchpoints)

- `backend/app/contact_fronts.py` (new): `ContactFront`; construction, matching, re-homing and consumption commit; the
  generation seeding pass (1c).
- `backend/app/collision_polarity.py`:
  - `observe_contacts` builds and matches fronts;
  - `finish_deform_pass` commits consumption;
  - `begin_topology` / `end_topology` re-home fronts.

  `CollisionFront` stays the continental-polarity record. Merging the two front types is a follow-up.
- `backend/app/quad_tectonics.py`: `_retreat` attributes its `subducted` cells to front sides (Phase 1) and routes their
  volume (Phase 2), beside its existing `record_sink_by_mask` call.
- `backend/app/torque.py`:
  - front-side eligibility in place of `subducting_boundary_mask` when `slab_memory` is on;
  - `slab_pull_force_n`, `pulling_nodes`, `slab_drag_nodes` and `slab_drag_coefficient_matrix` read `L̄_X` (1b) and,
    in Phase 2, the ribbon;
  - rung 2's resistance on the contact-resistance path.

  `gather_boundary_force_inputs` is unchanged.
- `backend/app/rift_damage.py`: `force_inputs` reads the same eligibility, so the rift-line load sees the forces the
  solve sees.
- `backend/app/world.py`: the new fields and switch; `generate_world_progress` calls the seeding pass after
  `assign_initial_rock_ages`.
- `backend/app/mantle.py`: `world_flow_at` adds the warm-up field after the multiplier (1d), and in Phase 3 the parcel
  centres, evaluated once per step; `fit_center_strengths` for rung 3.
- `backend/app/slabs.py` (new, Phase 2–3): ribbons, dips, detachment, the inventory, sinking, assimilation and the
  live slab ledger.
- `backend/app/lithosphere_plate.py`: `continental_arc_band` reads the arc line (2b).
- `backend/app/real_plates.py`: `load_ridge_trench_candidates` and `pangaea_ridge_trench_candidates` restrict premade
  seeding.
- `backend/app/persistence.py`: backfill of the new fields.
- `backend/app/npz_save.py`: the inventory and fronts as arrays.
- `backend/app/main.py`, `frontend/src/uiDefaults.ts`: `mantle_flow_multiplier` back to 1, if Phase 3 rung 1 or 2 is
  adopted.
- Tests:
  - `backend/unit_tests/test_contact_fronts.py` (new): identity through a split, a merge and a short gap; `C` the same
    at 1 and 2 Myr steps; the step-mean length factor; consumption attribution and polarity; seeding reaches `f_seed`.
  - `test_torque.py`: no pull on a side with `C` = 0; today's pull at `C` ≥ `L_sink`; a seeded slab pulls at zero
    closing; one-sided pull at an ocean–ocean contact.
  - `test_mantle.py`: the warm-up impulse is the same at any step partition and is bounded by `v_warm_max`.
  - `test_slabs.py` (new): the conservation identity, split volume, detachment timing and precedence, the flat slab,
    the inherited load.
  - `test_persistence.py`: old saves load with `slab_memory` off and step unchanged.
- Scripts: `bin/debug/trench_persistence.py` and `bin/debug/contact_fronts.py` (from #1170), and `bin/debug/slab_scorer.py`
  (new, G0).
- Docs: `docs/simulation-model/tectonics.md` (fronts, slab memory, ribbons), `docs/simulation-model/foundations.md`
  (mantle flow), `docs/architecture.md` (new modules), `docs/save-compatibility.md` (new fields).

## Assumptions and uncertainty

- **The concentrating mechanism is a hypothesis.** P1 showed that persistence alone does not concentrate subduction.
  Phase 1 adds one-sided, consumption-gated memory, a forced start and seeded slabs, and G2's arms separate them. #998
  found that flow geometry places trenches, so concentration may need Phase 3, which falsification covers.
- **The warm-up reading.** Phase 1d interprets the owner's "exogenous pressure to warm up the world" as fading regional
  downwelling at the initial slabs. The owner should confirm this at review.
- **Consumption stands in for slab length.** `_retreat`'s per-step peel limit can make `C` lag convergence at the
  fastest trenches. `C` is one value per front of about 1,250 km. A front that consumes along only part of its length
  gets the front's mean, and rung 2 (per-bin memory) is the finer alternative.
- **The ramp is not a force balance.** The model has no bending resistance, so the ramp only withholds pull. Rung 2
  adds Gurnis et al.'s resistance if G2 shows the ramp is too short under ×4 flow.
- **The initial slab set is chosen by a rule, not by history.** Scoring by floor age and length is a design choice. The
  initial age `a₀` uses a system-count statistic as a per-system prior.
- **Slab dip and arc position rest on weak correlations** (r ≈ 0.5). Dip is a parameter the model tests, not a law.
  Lallemand et al.'s shallow-dip mean is not yet rechecked against the full text.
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
- **Interaction with RFC 0021.** RFC 0021 is paused for revision. This RFC supersedes its B.4 options on worlds with
  `slab_memory`, changes which nodes pull and, in Phase 3, the flow. RFC 0021's revision should calibrate on top of
  Phase 1, not the other way round, and owns `z_pull` beyond parity.

## Acceptance criteria

- [ ] **G0** recorded: the held-out set frozen and committed; the scorer checked against P1; the control scored on 20
      development seeds.
- [ ] **G1** recorded and met (Phase 1a ships, flag-off).
- [ ] **G2** recorded and met with the adopted rungs, with the A1–A3 attribution reported (Phase 1 ships, on for new
      worlds).
- [ ] **G3a** and **G3b** recorded and met (Phase 2 ships).
- [ ] **G4** recorded, met or stepped down to rung 4 under the ladder (Phase 3 ships or is recorded as rung 4).
- [ ] On the 20 held-out seeds, 1 Myr steps, 200 Myr, plates-only, with every adopted phase on, at 100, 150 and
      200 Myr:
  - [ ] S2 at least the control's +0.15;
  - [ ] S1 (counted once) within 0.10–0.30, and two-sided share at most 0.20;
  - [ ] trench age at least 30 Myr at 150 and 200 Myr;
  - [ ] mean crust speed at most 25% below the control (Phase 1–2), or 3–5 cm/yr if Phase 3 rung 1, 2 or 3 is adopted.
- [ ] Step check: on five held-out seeds, 2 Myr steps give S2 and S1 within 15% of 1 Myr.
- [ ] Full stepping: one held-out world for 50 Myr, with S2 within 0.10 of its plates-only run.
- [ ] Ledgers: mantle-lithosphere, craton and continental-material ledgers close to 1e-9 relative at every step; the
      live slab identity holds (Phase 2–3).
- [ ] Step time at density 4 rises by at most 2% (Phase 1) and 5% (all phases).
- [ ] Saves from before the change load and step unchanged with `slab_memory` off; new fields backfill.
- [ ] Unit tests above pass; affected tests, ruff and `bin/quality_check.sh` are green.

## Falsification criteria

- **Memory doesn't concentrate subduction.** If A4's S2 gain over A0 is under 0.10 under every setting in G2's ranges,
  including rung 2, then a forced start, memory and seeding are not what decides where slabs concentrate. Move Phase 3
  ahead of Phase 2, because flow geometry places the trenches (#998 point 5), and revise.
- **Concentration is only imposed.** If A4 passes on S2 but fresh trenches hold under 0.15 of consuming length at
  200 Myr, and A2 adds under 0.05 over A1, then the seeds carry the concentration and memory does not sustain it. The
  world would freeze its starting trenches. Revise before Phase 2, with Phase 3 first.
- **Initial slabs don't survive.** If in most worlds less than half of the initial-slab length still pulls at 100 Myr
  under every warm-up setting in range, then the seeded state is not self-sustaining in this model. Report what killed
  them (jams, flow divergence or brake), and revise before Phase 2.
- **Fronts can't carry the memory.** If identity inheritance is under 0.90 at 2 Myr steps after G1's budget, then
  persistent fronts are the wrong carrier. Use rung 2 (per-bin memory) for the rest of the RFC.
- **Slab-driven flow can't drive.** If G4 fails at rungs 1–3 with `k_suction` at the top of its range, read the
  controls:
  - **The amplitude-matched random field passes:** the slab flow's geometry or depth law is wrong. Revise the kernel.
  - **Both fail:** amplitude at or below today's ×4 cannot drive in this model. The cause is the column (RFC 0021's
    alternative D) or the force balance, not the flow's source. Keep rung 4 and revise with RFC 0021.
  - **No density conclusion** is drawn before the force attribution separates pull, suction and resistance.
- **Speed is bought by removing resistance.** If G2 or G4 pass only with the contact brake under 0.2, the slabs are not
  the driver. Revise; do not accept on concentration alone.

## References

- <a id="ref-bird2003"></a>Bird, P. (2003). An updated digital model of plate boundaries. *Geochemistry, Geophysics, Geosystems*, 4(3), 1027. [doi:10.1029/2001GC000252](https://doi.org/10.1029/2001GC000252)
- <a id="ref-conrad2002"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2002). How mantle slabs drive plate tectonics. *Science*, 298(5591), 207–209. [doi:10.1126/science.1074161](https://doi.org/10.1126/science.1074161)
- <a id="ref-conrad2004"></a>Conrad, C. P., & Lithgow-Bertelloni, C. (2004). The temporal evolution of plate driving forces: Importance of "slab suction" versus "slab pull" during the Cenozoic. *Journal of Geophysical Research*, 109, B10407. [doi:10.1029/2004JB002991](https://doi.org/10.1029/2004JB002991)
- <a id="ref-forsyth1975"></a>Forsyth, D., & Uyeda, S. (1975). On the relative importance of the driving forces of plate motion. *Geophysical Journal International*, 43(1), 163–200. [doi:10.1111/j.1365-246X.1975.tb00631.x](https://doi.org/10.1111/j.1365-246X.1975.tb00631.x)
- <a id="ref-gurnis2004"></a>Gurnis, M., Hall, C., & Lavier, L. (2004). Evolving force balance during incipient subduction. *Geochemistry, Geophysics, Geosystems*, 5, Q07001. [doi:10.1029/2003GC000681](https://doi.org/10.1029/2003GC000681)
- <a id="ref-lallemand2005"></a>Lallemand, S., Heuret, A., & Boutelier, D. (2005). On the relationships between slab dip, back-arc stress, upper plate absolute motion, and crustal nature in subduction zones. *Geochemistry, Geophysics, Geosystems*, 6, Q09006. [doi:10.1029/2005GC000917](https://doi.org/10.1029/2005GC000917)
- <a id="ref-lithgowbertelloni1998"></a>Lithgow-Bertelloni, C., & Richards, M. A. (1998). The dynamics of Cenozoic and Mesozoic plate motions. *Reviews of Geophysics*, 36(1), 27–78. [doi:10.1029/97RG02282](https://doi.org/10.1029/97RG02282)
- <a id="ref-liu2010"></a>Liu, L., Gurnis, M., Seton, M., Saleeby, J., Müller, R. D., & Jackson, J. M. (2010). The role of oceanic plateau subduction in the Laramide orogeny. *Nature Geoscience*, 3, 353–357. [doi:10.1038/ngeo829](https://doi.org/10.1038/ngeo829)
- <a id="ref-syracuse2006"></a>Syracuse, E. M., & Abers, G. A. (2006). Global compilation of variations in slab depth beneath arc volcanoes and implications. *Geochemistry, Geophysics, Geosystems*, 7, Q05017. [doi:10.1029/2005GC001045](https://doi.org/10.1029/2005GC001045)
- <a id="ref-vandermeer2010"></a>van der Meer, D. G., Spakman, W., van Hinsbergen, D. J. J., Amaru, M. L., & Torsvik, T. H. (2010). Towards absolute plate motions constrained by lower-mantle slab remnants. *Nature Geoscience*, 3, 36–40. [doi:10.1038/ngeo708](https://doi.org/10.1038/ngeo708)
- <a id="ref-vandermeer2018"></a>van der Meer, D. G., van Hinsbergen, D. J. J., & Spakman, W. (2018). Atlas of the underworld: Slab remnants in the mantle, their sinking history, and a new outlook on lower mantle viscosity. *Tectonophysics*, 723, 309–448. [doi:10.1016/j.tecto.2017.10.004](https://doi.org/10.1016/j.tecto.2017.10.004)
- <a id="ref-vanhunen2011"></a>van Hunen, J., & Allen, M. B. (2011). Continental collision and slab break-off: A comparison of 3-D numerical models with observations. *Earth and Planetary Science Letters*, 302(1–2), 27–37. [doi:10.1016/j.epsl.2010.11.035](https://doi.org/10.1016/j.epsl.2010.11.035)
