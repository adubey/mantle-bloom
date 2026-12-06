# RFC 0023: Plates are pulled by slabs that exist: persistent boundaries, slab ribbons and slab-driven flow

- **Status:** Draft
- **Date:** 2026-12-06
- **Tracking issue:** to be created at acceptance (`start-rfc`)
- **Related:** #1170 (the exploration this RFC comes from; its
  [Exploration summary](https://github.com/adubey/mantle-bloom/issues/1170) and
  [`analysis/issue1170/`](../analysis/issue1170/README.md)),
  #1134 (contact fronts; closed 2026-12-06 and absorbed as Phase 1a), #995 and #998 (why RFC 0021 paused), #957 (RFC
  0021 tracking), #942 (force breakdown), #318, #315 and #320 (collision polarity and crust transfer); RFCs
  [0021](0021-plate-force-calibration.md) (plate forces; this RFC is its alternative C and supplies the slab memory its
  T2 lacked), [0008](0008-craton-collision-jamming.md) (contact brake), [0018](0018-plates-split-along-weak-open-paths.md)
  (rifting), [0006](0006-intra-oceanic-arcs.md) (intra-oceanic arcs)

## Problem

In the model, a slab is not a thing. It is a test repeated every step, and the test passes almost everywhere.

**Boundaries are rebuilt from scratch every step.** `torque.gather_boundary_force_inputs` gives each node its nearest
other-plate node, and every boundary quantity reads from that: closing rate, the subduction mask, the slab-pull direction
and the convergent, divergent and transform classes. Nothing about a boundary persists, except
`collision_polarity.CollisionFront` records for continent–continent fronts.

**Slab pull has no memory.** `torque.slab_pull_force_n` pulls at every node of `subducting_boundary_mask` this step, with
the column's buoyancy times a fixed `SUBDUCTION_LSINK_M` = 250 km. A contact that closed for the first time this step
pulls as hard as a trench that has consumed ocean floor for 100 Myr. Oceanic cells overridden at the trench are deleted
(`quad_tectonics._retreat`), and their mantle lithosphere is booked to a sink ledger
(`hm_ledger.record_sink_by_mask`, `"oceanic_and_deep_subduction"`). Nothing remains below the surface.

**The mantle flow has no source.** `mantle.py`'s convection centres are random, static and unrelated to any slab. #998
found that this flow is the only thing that starts plate motion (point 1: at t=0 slab pull and ridge push are exactly
zero, because no slab exists yet). It also found that flow geometry decides where trenches form (point 5: contacts
subduct 3–4 times as often where the flow converges). The only setting that reached Earth's plate speed and neighbour
coherence was static flow ×4 with the contact brake at 0.5, now the UI default, and #998 calls ×4 non-physical.

**Measured consequences** (#1170, plates-only, 1 Myr steps, RFC 0018's 5 stage-1 seeds; `bin/debug/trench_persistence.py`):

| | `rifting-baseline` (code defaults) | `flow4-brake0.5` (UI default) | Earth |
|---|---|---|---|
| Pulling share of boundary length, 50–200 Myr | 0.025–0.042 | 0.22–0.27 | 0.197 |
| Plate-area share on plates with <10% of perimeter pulled | 0.88–0.94 | 0.21–0.27 | 0.63 |
| Median per-site trench age at 150 / 200 Myr | 21 / 15 Myr | 29 / 37 Myr | roughly 50–65 Myr (see below) |
| Pulling bins with consumption nearby in the last 10 Myr | 0.65–0.84 | 0.65–0.84 | (every Earth slab has consumed floor) |

Earth's shares are from PB2002 [[Bird, 2003]](#ref-bird2003), as computed in
[`analysis/issue995/earth-boundary-shares.json`](../analysis/issue995/earth-boundary-shares.json). The trench age is
a count-based estimate: nearly half of active subduction zones began in the Cenozoic [[Gurnis et al.,
2004]](#ref-gurnis2004). The per-site age was added after the preregistered track-birth metric saturated under
`flow4-brake0.5` and was not preregistered.

The UI default pulls on an Earth-like share of boundary, but on almost every plate: about 75% of plate area is on plates
that pull along at least 10% of their perimeter, against 37% on Earth. Its trenches last, so a trench that flickers is
not the main defect. Something has to decide *where* subduction concentrates, and in this model only the random flow
does. The code-default forces barely pull at all.

**Boundaries can be objects** (#1170 P2 and P3, `bin/debug/contact_fronts.py`; seeds 591453549 and 1629738962).
- **Coverage and cost.** Paired segments built from the existing node pairing cover 95–100% of boundary-band nodes. The
  build costs 0.02–0.04 s per step at density 1, against a step of about 2.8 s.
- **Identity.** Tracked by node overlap, 93–100% of front nodes keep their identity each step for 150 Myr. A front's
  normal drifts a median of 0.4–3.6° per Myr.
- **Geometry alone changes little.** Front normals differ from the nearest-node direction by a median of 24–28°, but
  they leave the closing share almost unchanged (0.33 to 0.37). An angle-based transform test gives less transform than
  today's cutoff, which agrees with #995.

**Principles at stake** ([`docs/design-principles.md`](../docs/design-principles.md)):
- **#8, let each process follow its own physics.** A trench is a structure with a history, a length and a slab. Today it
  is a proximity test.
- **#6, account for material through every process.** Subducted lithosphere leaves the model at the trench.
- **#10, design for a planetary history.** A world starts with no slabs and no slab history, so its first tens of Myr
  are driven by the random flow alone.

## Proposed solutions

### What happens in nature

- **Slabs drive the plates.**
  - Observed plate motions are best predicted if slabs in the upper mantle are attached to their plates and pull them,
    supplying about half the total driving force. Slabs in the lower mantle are supported by viscous mantle forces and
    drive plates through slab suction, the basal traction of the flow they excite [[Conrad & Lithgow-Bertelloni,
    2002]](#ref-conrad2002).
  - A model of mantle flow built from subduction history attributes more than 90% of the plate-driving forces to
    subducted slabs [[Lithgow-Bertelloni & Richards, 1998]](#ref-lithgowbertelloni1998).
  - Plates attached to slabs move fastest [[Forsyth & Uyeda, 1975]](#ref-forsyth1975); [[Conrad &
    Lithgow-Bertelloni, 2004]](#ref-conrad2004).
- **A new trench must be forced before it sustains itself** [[Gurnis et al., 2004]](#ref-gurnis2004).
  - In 2-D models of incipient subduction, the resisting force grows as the plate bends and peaks at roughly
    2–3×10¹² N/m.
  - Subduction does not self-sustain from a homogeneous plate.
  - At a fracture zone, the older plate must be underthrust by about 100–150 km before the system changes from forced
    to self-sustaining.
  - Cumulative convergence, not convergence rate, is the dominant control on the force balance.
  - Nearly half of all active subduction zones began during the Cenozoic.
- **Slab geometry depends on the overriding plate.**
  - Slab dip correlates with the overriding plate's absolute motion, more strongly where the slab reaches or crosses
    the 670 km discontinuity. Back-arc spreading occurs where deep dip exceeds 50°, and back-arc shortening only where
    it is under 30° [[Lallemand et al., 2005]](#ref-lallemand2005).
  - Across 839 volcanic centres, the depth to the slab top below the arc varies by tens of km between arc segments. It
    correlates only weakly with slab dip (r = 0.54 over 45 segments), and some arcs move without any change in slab
    geometry [[Syracuse & Abers, 2006]](#ref-syracuse2006).
  - A buoyant oceanic plateau can flatten a slab under a continent. Liu et al. tie the Laramide orogeny to the Shatsky
    Rise conjugate plateau passing under North America, with uplift following the plateau's eclogitization and
    removal, not its arrival [[Liu et al., 2010]](#ref-liu2010).
- **Slabs detach, sink and are eventually assimilated.**
  - In 3-D collision models, old, strong slabs break off 20–25 Myr after continental collision begins, and young or
    weak slabs about 10 Myr after. Slab strength matters more than buoyancy [[van Hunen & Allen,
    2011]](#ref-vanhunen2011).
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
- **Phase 1 (the MVS).** Persistent contact fronts that remember how much plate has gone down at each trench. Pull
  ramps with that length, so a new contact must be forced through its first few hundred km before it pulls. A new world
  starts with slabs at a concentrated set of trenches, and an exogenous warm-up pressure stands in for the flow those
  slabs would drive.
- **Phase 2.** Slab ribbons below each trench: what went down, a dip, detachment, and the arc's position.
- **Phase 3.** Mantle flow driven by the slab inventory, replacing the random centres and their ×4, with assimilation.

Each phase ships alone and is gated alone.

**Recommendation: D.** It puts the missing state in the model, first as the cheapest physically grounded piece. Each
later phase replaces a stand-in from the phase before: the warm-up pressure is replaced by slab-driven flow, and the
fixed sink length by a ribbon. The owner chose on 2026-12-06 to start worlds with subducted slabs, to allow an exogenous
warm-up pressure in the MVP, and to include all three phases in this RFC.

## Design

### Phase 1a: persistent contact fronts (no behaviour change)

**What a front is.** A `ContactFront` (new) is one paired segment of boundary between two plates. It holds:
- an id and both plate ids;
- each side's band nodes, stored in that plate's own local frame, as `CollisionFront.side_points` already does;
- a unit normal from side A to side B, and a length in m;
- its contact age (years since the pair first touched here);
- its class (convergent, divergent or transform, from relative motion along the normal);
- for the down-going side: **cumulative convergence `C`** (m of plate that has passed the trench since consumption
  began), the onset time (years) and the down-going plate id.

**Construction** (as prototyped in #1170 P2). Built each step in the collision-polarity prepass
(`collision_polarity.observe_contacts`), which already runs after every plate has moved and before any deforms, and
already holds every plate's boundary search.
1. For each plate pair, link both sides' band nodes (within `reach_rad`) that lie within 2.5 node spacings of each
   other into stretches.
2. Cut each stretch into chunks about 10 spacings long along its principal axis (about 1,250 km at density 1).
3. Give each chunk a tangent by PCA in the tangent plane, and a normal pointing from side A to side B.
4. Leave out a chunk whose spread has no clear direction (principal-to-secondary ratio under 1.2).

**Identity.** A new front inherits the previous step's front whose side nodes, carried into this step by each plate's own
rotation, lie within 1.5 spacings of at least half its nodes. Two claimants: the larger overlap keeps the id, and the
other takes a new id with the parent's birth and the parent's `C` (a split trench is the same trench). Matching in
plate-local frames removes the dependence on how far plates moved in a step, which the world-frame prototype had.

**Convergence memory.** Each step, a convergent front adds `max(0, v_n) × dt` to `C`, with `v_n` the step-mean closing
speed along the front normal, in m/yr. This happens only when the front's down-going side is oceanic or
slab-attached continental (`torque.down_going_crust`). The sum is in metres, so it does not depend on the step length.
A front that stops converging keeps `C` for `T_dead` (design choice, 10 Myr). It then resets to zero, and its slab
counts as detached (in Phase 2, the ribbon detaches).

**Contested nodes and plates with no neighbour.** A node with no neighbour within reach belongs to no front. A contested
node (inside a neighbour's polygon) joins the front of its nearest band node. The contested test itself is unchanged.

### Phase 1b: pull reads the slab that exists

Pull per node becomes

    F_pull = max(B, 0) × min(C, L_sink) × ds × f_pull        (N)

- `B` is today's `column_buoyancy_pa`, with RFC 0021's force column where that is on.
- `L_sink` is today's `SUBDUCTION_LSINK_M` (250 km).
- `C` is the front's cumulative convergence.

A trench that has consumed at least 250 km of plate pulls exactly as today, so mature trenches don't change. A new
contact must be forced through its first 250 km before it pulls in full. That puts Gurnis et al.'s 100–150 km
threshold for self-sustaining subduction inside the ramp. At 5 cm/yr the ramp takes 5 Myr; at 1 cm/yr, 25 Myr.

Sunk-slab drag (`slab_drag_nodes`) acts on the same nodes with the same length factor, so a node has no drag without a
slab. `subducting_boundary_mask` is unchanged. It still decides which nodes *could* pull, and the length decides how
much they do.

**Why this concentrates.** A contact pulls only after someone else has pushed it through 250 km. Brief or slow closing
contacts never get there. Trenches that are fed keep pulling. This is the hypothesis Phase 1's gate tests (G2).

### Phase 1c: the initial world starts with slabs

At generation, after `initial_rock_ages.assign_initial_rock_ages`, a seeding pass (new) builds the fronts on the starting
layout and chooses which of them are already subduction zones:

1. **Candidates.** Fronts whose down-going side is oceanic, chosen by the same rule as RFC 0021's B.4b: the older
   floor goes down, an undated side counts as older, and equal ages keep both sides. A candidate must also not be
   diverging under the read-only motion solve that `world.py` already runs for rock ages.
2. **Score.** Down-going floor age (from `node_created_years`) times front length. Old floor is the densest, and
   Earth's longest trenches consume old floor. The solve's closing rate breaks ties only, because at t=0 it reflects the
   random flow alone (#998).
3. **Select** the highest-scoring candidates until their length reaches `f_seed` of the world's total boundary length
   (design choice: 0.20, Earth's 0.197). Neighbouring candidates of the same plate pair are taken together, so a trench is
   not left with holes.
4. **Initial slabs.** Each selected front gets an initial age `a₀`, drawn per front from an exponential with a median
   of 66 Myr (so half began in the "Cenozoic", as on Earth), capped at 200 Myr. Its convergence is
   `C₀ = v_seed × a₀` with `v_seed` = 5 cm/yr (design choice), so it pulls in full from t=0. `C₀` and `a₀` seed
   Phase 2's ribbon length and age profile.

The draw uses its own stream, `default_rng((seed, "initial-slabs"))`, so it does not shift any existing generation draw.
Earth and Pangaea premade worlds take their candidates from `real_plates.load_ridge_trench_candidates` trench entries
where those lie on a front. Painted worlds (#1161) use the same rule as random worlds.

### Phase 1d: exogenous warm-up pressure

Until Phase 3 exists, nothing makes the initial slabs drive mantle flow. The owner allowed an exogenous pressure to warm
up the world (2026-12-06). **This RFC reads that as a prescribed, fading stand-in for the suction of the initial slabs.**
The owner should confirm this reading at review; Phase 1's alternatives W2 and W3 are below.

- **Centres.** For each initial-slab front, one downwelling convection centre (`mantle.ConvectionCenter`, negative
  strength) is placed at the front's midpoint, offset 300 km toward the upper plate (about where a 58° slab is at
  450 km depth).
- **Strength.** Its strength is `−k_warm × MANTLE_FLOW_REFERENCE_RATE × (length / 1,250 km)`, with the falloff
  `FIT_CENTER_FALLOFF_RAD` (0.55 rad).
- **Fading.** The centres are added to the flow that `mantle.world_flow_at` returns, weighted by
  `w(t) = exp(−t / τ_warm)`. A step uses its mean weight, `(τ_warm / dt)(e^{−t₀/τ_warm} − e^{−t₁/τ_warm})`, so the
  impulse does not depend on the step length.
- **Values.** `τ_warm` = 50 Myr (design choice, within the 50–200 Myr an upper-mantle slab takes to cross the
  lower-mantle depths that drive suction at 10–40 mm/yr). `k_warm` = 1 (design choice).
- **What it does not touch.** The random centres and `mantle_flow_multiplier` are unchanged in Phase 1. The warm-up
  steers flow toward the initial trenches without replacing the random field.

**Fallback ladder for Phase 1.** Each rung is pre-authorized if the rung above it fails G1 or G2 after its iteration
budget.

| Piece | Rung 1 (primary) | Rung 2 | Rung 3 |
|---|---|---|---|
| Front carrier | Chunked fronts tracked in plate-local frames (1a) | Per-bin convergence memory on `collision_evidence`'s existing slab and consumption bins, with no fronts | Today's per-node mask with no memory (no change) |
| Initial slabs | Scored selection to `f_seed` (1c) | Every oceanic down-going candidate seeded with `C₀ = L_sink` | No initial slabs |
| Warm-up | Fading downwelling at initial slabs (1d, W1) | W2: the random flow's multiplier ramps from 4 to 1 over `τ_warm` | W3: none |

### Phase 2: slab ribbons, detachment and the arc

Each trench front owns a **slab ribbon** (new): a down-dip list of segments, one appended per step. Each segment holds
its entry time, the down-going floor's age at entry, its force-column thickness (RFC 0021's B.3 law, or `Hm` where that
is off), its length (the step's convergence) and its volume.

- **Geometry.** Segments lie at a dip `δ` below the trench, with depth `z = s sin δ` at down-dip distance `s`.
  - **Rung 1:** `δ` follows the overriding plate's absolute trench-normal motion and the entering column's buoyancy.
    Its starting slope is chosen to keep `δ` at 58 ± 14° over the development cohort (Lallemand et al.'s global mean),
    and it is clamped to [10°, 80°].
  - **Rung 2:** a fixed dip of 58° everywhere.
  - Either way, `δ` is a tunable parameter and not a law, because its controls correlate only weakly.
- **Pull** uses the ribbon's length above 660 km, `min(Σ s, 660 km / sin δ)`, in place of `min(C, L_sink)`, with a
  `L_sink` cap kept as a knob so G3 can check parity with Phase 1.
- **Flat slab.** When the entering column is buoyant (`column_buoyancy_pa` ≤ 0, as with plateau or arc crust), the
  segment's dip is clamped to `δ_flat` (design choice: 10°). Its depth then stays shallow under the upper plate for
  `s cos δ_flat` of horizontal distance. Upper-plate shortening far inland and the arc's shutoff read from that.
- **Arc position.** The arc sits where the slab top is 110 km deep: a horizontal distance of `110 km / tan δ` from the
  trench (about 65 km at 60° and about 300 km at 20°). This replaces `lithosphere_plate.continental_arc_band`'s
  fixed-reach band. It is a first guess, because the slab depth below arcs varies by tens of km between segments.
- **Detachment.**
  - A ribbon detaches when its front has been jammed (RFC 0008's `jam_mask` on more than half its length) for
    `T_break`, or when the trench dies (no convergence for `T_dead`).
  - `T_break` is 20 Myr for segments older than 50 Myr and 10 Myr for younger ones [[van Hunen & Allen,
    2011]](#ref-vanhunen2011). It is weakly pinned and tuned in G3.
  - A detached ribbon stops pulling and joins the free-slab inventory (Phase 3).
- **Conservation.** The mantle-lithosphere volume that `_retreat` books to the `"oceanic_and_deep_subduction"` sink
  instead enters the ribbon of the front it went down at. The ribbon, the free-slab inventory and an `"assimilated"` sink
  are disjoint reservoirs, and their sum must equal the old sink's total to 1e-9 relative. Craton, continental-material
  and mobile-cover ledgers keep their current sinks: a ribbon carries mantle lithosphere only.

### Phase 3: mantle flow from the slab inventory

The free-slab inventory holds detached ribbons and the parts of attached ribbons below 660 km. Each slab sinks at
`v_um` (design choice: 50 mm/yr) above 660 km and at `v_lm(z)` below it. `v_lm(z)` falls from 25 mm/yr at 660 km to
12 mm/yr at 1,700 km, then stays constant [[van der Meer et al., 2018]](#ref-vandermeer2018). A slab is assimilated
when it reaches 2,890 km or when its age exceeds `τ_assim` (design choice: 300 Myr). Its volume then moves to the
`"assimilated"` sink.

- **Flow, rung 1 (point sources).** Each slab segment adds a downwelling centre at its surface projection. The centre's
  strength is proportional to its negative buoyancy, `Δρ g × volume`, times `k_suction`, and its falloff grows with depth
  (deeper sources act more broadly: falloff = 0.4 rad + depth / 2,890 km × 0.8 rad, design choice). The random centres
  are scaled by `1 − φ`, where `φ` is the share of slab-driven flow (the target is φ = 1, with no random flow).
  `mantle_flow_multiplier` returns to 1.
- **Flow, rung 2 (fitted).** Centre positions come from the slab inventory, and strengths come from
  `mantle.fit_center_strengths`, with the target velocity sign set by each slab's descent. Earth's premade world already
  uses this machinery.
- **Flow, rung 3.** The static random flow with #998's ×4 and brake 0.5 (today's UI default).
- **The warm-up.** Phase 1d's centres become the initial slabs' own inventory entries, so the fade is replaced by
  sinking and assimilation.

### Bounds, timestep robustness and conservation

- **Bounds.** `C ≥ 0`; `min(C, L_sink)` and `w(t)` lie in [0, L_sink] and [0, 1]; dip lies in [10°, 80°]; a ribbon's
  volume is ≥ 0; assimilation never removes more than a slab's volume.
- **Timestep.** `C` and ribbon growth are sums of `v × dt` along each step. The warm-up uses the step-mean weight.
  Sinking uses each segment's depth path within the step (`v_lm` is piecewise linear in depth, so it is integrated in
  closed form). Detachment and trench death compare elapsed time with `T_break` and `T_dead`, not step counts. Front
  identity matches in plate-local frames. Every gate reports 1 and 2 Myr steps. 5 Myr steps fail RFC 0008's step check
  for unrelated reasons (#452), so 2 Myr is the second step size.
- **Ownership.** One owner per volume: the surface plate until `_retreat` removes the cell, then the ribbon, then the
  free-slab inventory, then the assimilated sink. No volume is counted in two reservoirs.

### Runtime and saves

- **Runtime.** Fronts cost 0.02–0.04 s per step at density 1 (P2). At density 4, where a step takes about 5 s, the
  budget is 2% of a step. G1 measures it, and rung 2 is the fallback if it is over. Ribbons add one segment per trench
  front per step, about 200 fronts. Phase 3's flow is a sum over segments; if it is over budget, segments are binned by
  position and depth.
- **Saves.** New `World` fields have defaults, and `persistence._backfill_added_fields` fills them on load:
  - `contact_fronts` (list, default empty);
  - `slab_memory` (switch, default False);
  - `warmup_centres` (list, default empty);
  - `slab_inventory` (Phase 2–3, default empty);
  - `slab_ledger` (default empty).
- **Old saves.** A loaded save builds its fronts on its first step. Its convergent oceanic fronts are given
  `C = L_sink` ("mature at load"), so a save made before the change keeps pulling as it did. New worlds set
  `slab_memory = True` at generation once Phase 1 is adopted. No pickled field is removed. If one ever is,
  `npz_save._RETIRED_FIELDS` lists it.

### Knobs

Development seeds: the 20 in [`analysis/issue958/development-seeds.json`](../analysis/issue958/development-seeds.json)
for every search. Held-out seeds: a new set of 20, frozen in G0 by RFC 0018's scheme
(`mantle-bloom/rfc0023/v1/heldout/{index:02d}`), scored once at acceptance.

| Knob | Phase | Start | Source | Tuning |
|---|---|---|---|---|
| Chunk length, link and match distances, aspect gate | 1a | 10, 2.5, 1.5 spacings; 1.2 | #1170 P2/P3 (tuned on early worlds only) | G1 sensitivity at 6 and 14 spacings |
| `L_sink` (ramp length) | 1b | 250 km | `SUBDUCTION_LSINK_M`; spans Gurnis et al.'s 100–150 km threshold | G2 over 150–660 km |
| `T_dead` | 1a, 2 | 10 Myr | Design choice | G2 over 5–20 Myr |
| `f_seed` | 1c | 0.20 | Earth's 0.197 subduction share (PB2002, #995) | G2 over 0.10–0.30 |
| `a₀` median, cap; `v_seed` | 1c | 66 Myr, 200 Myr; 5 cm/yr | Gurnis et al. (half began in the Cenozoic); design choice | Fixed; sensitivity at 40 and 100 Myr |
| `τ_warm`, `k_warm` | 1d | 50 Myr, 1 | Design choice, from lower-mantle sinking times | G2 over 20–100 Myr and 0.5–2 |
| Dip slope and intercept, `δ_flat` | 2 | 58° mean; 10° | Lallemand et al.; design choice | G3 |
| `T_break` | 2 | 20 / 10 Myr | van Hunen & Allen | G3 over 10–25 Myr |
| `v_um`, `v_lm(z)` | 3 | 50 mm/yr; 25 → 12 mm/yr | van der Meer et al. 2010, 2018 (order of magnitude) | Fixed; sensitivity ×0.5 and ×2 |
| `k_suction`, falloff law | 3 | Calibrated | Design choice | G4 |
| `τ_assim` | 3 | 300 Myr | Design choice (slab remnants reach the core–mantle boundary) | G4 sensitivity at 200 and 500 Myr |

The literature constrains `f_seed`, the `a₀` median and `v_lm`. The others are calibration assumptions, and each has a
sensitivity run.

### Diagnosis gates

Every gate runs plates-only (`simulate_climate_biomes = False`) with `split_method = "rift_lines"` at the rifting baseline
plus the `flow4-brake0.5` settings of [`analysis/issue1170/settings.json`](../analysis/issue1170/settings.json), which are the UI default. The step is 1 Myr,
with 2 Myr on five seeds as the step check. Comparisons use the
[`replay-ab` Scorecard Table](../.agents/skills/replay-ab/SKILL.md#scorecard-table). The iteration budget is 3 per gate.

1. **G0: harness and baseline.**
   - Freeze the held-out set.
   - Port `bin/debug/trench_persistence.py` and `contact_fronts.py` from #1170 into a scorer that reads the model's own
     fronts.
   - Score the control: today's code under `flow4-brake0.5`, on the 20 development seeds, 200 Myr. Record the pulling
     share, the S2 area share, the per-site trench age, mean crust speed and #998's acceptance count.
2. **G1: fronts (MVS gate for 1a).** With `slab_memory` off, the gate requires:
   - replays bit-identical to `origin/main`;
   - front coverage of at least 0.95 of band nodes;
   - identity inheritance of at least 0.95 per step at both 1 and 2 Myr;
   - build cost under 2% of a step at density 4;
   - every save in `test_persistence.py`'s set loads and builds fronts.

   Failure after the budget steps down to rung 2.
3. **G2: concentration (MVS gate for 1b–1d).** The full Phase 1 against G0's control, on the 20 development seeds,
   200 Myr, medians over seeds at 50, 100, 150 and 200 Myr.
   - **S2 area share:** at least the control's +0.15, and at least 0.35. Earth is 0.63; the control is 0.21–0.27.
   - **Pulling share of boundary:** within 0.10–0.35. Earth is 0.197.
   - **Per-site median trench age:** at least the control's, and at least 30 Myr.
   - **Initial slabs persist:** at least half of the initial-slab front length is still pulling at 30 Myr in at least
     15 of 20 worlds.
   - **Mean crust speed:** no more than 25% below the control.
   - **Ledgers:** mantle-lithosphere ledger closure unchanged (1e-9 relative).
   - **Step check:** 2 Myr within 15% of 1 Myr on S2 and the pulling share, on five seeds.
4. **G3: ribbons (Phase 2).**
   - **Conservation:** ribbon + inventory + assimilated equals the old sink's total within 1e-9 relative at every step.
   - **Parity:** with dip fixed and the `L_sink` cap at 250 km, pull matches Phase 1 within 1% per trench.
   - **Detachment:** in a manufactured jam, the ribbon detaches `T_break` after the jam, within one step, at 1 and
     2 Myr steps.
   - **Flat slab:** a manufactured plateau entering a trench flattens the slab and moves the arc inland.
   - **Dip:** the development cohort's dip distribution has a mean of 58 ± 14°.
   - **Speed:** G2's metrics do not regress by more than 10%.
5. **G4: slab-driven flow (Phase 3).** With `mantle_flow_multiplier` = 1 and the brake at 0.5, on the 20 development
   seeds, the gate requires:
   - mean crust speed of 3–5 cm/yr (RFC 0021's T1);
   - #998's acceptance of at least 10 of 20 worlds at 50 Myr (its section 5 rule);
   - a fastest-to-slowest world speed ratio of at most 3 (RFC 0021's T7);
   - G2's S2 and pulling share held.

   Failure after the budget steps down to rung 2, then to rung 3. Rung 3 keeps Phases 1–2 and today's flow.

**Refinement targets** (follow-up issues, not gates):
- the S2 area share within 0.63 ± 0.10;
- the pulling share within 0.20 ± 0.05;
- a median trench age of 50–65 Myr;
- RFC 0021's T2, slab-attached plates at least 2.5 times faster;
- back-arc extension and shortening following dip.

## Detailed design (provisional touchpoints)

- `backend/app/contact_fronts.py` (new): `ContactFront`, the construction, matching and convergence update from
  `bin/debug/contact_fronts.py`, and the generation seeding pass (1c).
- `backend/app/collision_polarity.py`: `observe_contacts` builds and matches fronts in the prepass. `CollisionFront`
  stays the continental-polarity record. Both now share one front geometry, and merging them is a follow-up.
- `backend/app/torque.py`: `slab_pull_force_n`, `pulling_nodes` and `slab_drag_nodes` read the front's length factor
  (1b). `gather_boundary_force_inputs` is unchanged.
- `backend/app/world.py`: the new fields and switches; `generate_world_progress` calls the seeding pass after
  `assign_initial_rock_ages`.
- `backend/app/mantle.py`: `world_flow_at` adds the warm-up centres (1d) and, in Phase 3, the slab-inventory centres;
  `fit_center_strengths` for rung 2.
- `backend/app/slabs.py` (new, Phase 2–3): ribbons, dip, detachment, the inventory, sinking and assimilation.
- `backend/app/quad_tectonics.py`: `_retreat` routes the mantle-lithosphere volume to the ribbon (Phase 2).
- `backend/app/hm_ledger.py`: the ribbon, inventory and assimilated reservoirs.
- `backend/app/lithosphere_plate.py`: `continental_arc_band` reads the arc distance from dip (Phase 2).
- `backend/app/real_plates.py`: `load_ridge_trench_candidates` trench entries seed premade worlds.
- `backend/app/persistence.py`: backfill of the new fields; old saves set "mature at load".
- Tests:
  - `backend/unit_tests/test_contact_fronts.py` (new): identity through a manufactured split and merge; `C` the same at
    1 and 2 Myr steps; the ramp length factor; the seeding reaches `f_seed`.
  - `test_torque.py`: pull is zero at `C` = 0 and today's pull at `C` ≥ `L_sink`.
  - `test_mantle.py`: the warm-up impulse is the same at any step partition.
  - `test_slabs.py` (new): conservation, detachment timing and flat slab.
  - `test_persistence.py`: old saves load and keep their pull.
- Scripts: `bin/debug/trench_persistence.py` and `bin/debug/contact_fronts.py` (from #1170), plus a scorer for G0–G4
  (new).
- Docs: `docs/simulation-model/tectonics.md` (fronts, slab memory, ribbons), `docs/simulation-model/foundations.md`
  (mantle flow), `docs/architecture.md` (new modules), `docs/save-compatibility.md` (new fields).

## Assumptions and uncertainty

- **The concentrating mechanism is a hypothesis.** P1 showed that persistence alone does not concentrate subduction.
  Phase 1 adds memory plus a forced start, and G2 tests whether that concentrates it. #998 found flow geometry places
  trenches, so concentration may need Phase 3, which falsification covers.
- **The warm-up reading.** Phase 1d interprets the owner's "exogenous pressure to warm up the world" as fading
  downwelling at the initial slabs. The owner should confirm this at review. W2 (a fading ×4 flow) is the other
  reading and is rung 2.
- **The initial slab set is chosen by a rule, not by history.** Scoring by floor age and length is a design choice, and
  the t=0 motion solve reflects only the random flow (#998).
- **`L_sink` doubles as the ramp length.** Gurnis et al. give 100–150 km to self-sustain, for one 2-D setting. The ramp
  stands in for slab growth until Phase 2 measures the real length.
- **Slab dip and arc position rest on weak correlations** (r ≈ 0.5). Dip is a parameter the model tests, not a law.
- **Sinking rates are an order of magnitude.** They come from matching slab images to subduction history, a method
  criticised as qualitative.
- **Plates-only gates.** Climate and surface processes change relief and buoyancy. One full-stepping run per phase
  checks this (acceptance).
- **Two seeds for P2 and P3.** The fronts' coverage and identity were measured on two seeds, and their tuning on early
  worlds only. G1 extends both to 20 seeds.
- **Interaction with RFC 0021.** RFC 0021 is paused for revision. This RFC changes which nodes pull and, in Phase 3,
  the flow, which are both inputs to RFC 0021's calibration. RFC 0021's revision should calibrate on top of Phase 1,
  not the other way round.

## Acceptance criteria

- [ ] **G0** recorded: the held-out set frozen and committed; the control scored on 20 development seeds.
- [ ] **G1** recorded and met (Phase 1a ships, flag-off).
- [ ] **G2** recorded and met with the adopted rungs (Phase 1 ships, on for new worlds).
- [ ] **G3** recorded and met (Phase 2 ships).
- [ ] **G4** recorded, met or stepped down to rung 3 under the ladder (Phase 3 ships or is recorded as rung 3).
- [ ] On the 20 held-out seeds, 1 Myr steps, 200 Myr, plates-only, with every adopted phase on:
  - [ ] S2 area share at least the control's +0.15;
  - [ ] pulling share within 0.10–0.35;
  - [ ] per-site median trench age at least 30 Myr;
  - [ ] mean crust speed at most 25% below the control (Phase 1–2) or 3–5 cm/yr (if Phase 3 rung 1 or 2 is adopted).
- [ ] Step check: on five held-out seeds, 2 Myr steps give S2 and the pulling share within 15% of 1 Myr.
- [ ] Full stepping: one held-out world for 50 Myr, with S2 within 0.10 of its plates-only run.
- [ ] Ledgers: mantle-lithosphere, craton and continental-material ledgers close to 1e-9 relative at every step; the
      slab reservoirs sum to the old sink's total.
- [ ] Step time at density 4 rises by at most 2% (Phase 1) and 5% (all phases).
- [ ] Saves from before the change load, build fronts and keep their pull ("mature at load"); new fields backfill.
- [ ] Unit tests above pass; affected tests, ruff and `bin/quality_check.sh` are green.

## Falsification criteria

- **Memory doesn't concentrate subduction.** If G2's S2 area share does not rise by at least 0.10 over the control
  under any setting in its ranges, then a forced start plus memory is not what decides where slabs concentrate. Move
  Phase 3 ahead of Phase 2, because flow geometry places the trenches (#998 point 5), and revise.
- **Initial slabs don't survive.** If in most worlds less than half of the initial-slab length still pulls at 30 Myr
  under every warm-up setting in range, then the seeded state is not self-sustaining in this model. Report what killed
  them (jams, flow divergence or brake), and revise before Phase 2.
- **Fronts can't carry the memory.** If identity inheritance is under 0.90 at 2 Myr steps after G1's budget, then
  persistent fronts are the wrong carrier. Use rung 2 (per-bin memory) for the rest of the RFC.
- **Slab-driven flow can't drive.** If G4 fails at rungs 1 and 2 with `k_suction` at the top of its range, then slab
  buoyancy at this model's density contrast cannot supply Earth's driving. The cause is the column (RFC 0021's
  alternative D) or the slab density, not the flow's source. Keep rung 3 and revise with RFC 0021.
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
