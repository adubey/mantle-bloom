# #1170: first-class plate boundaries, sinking slabs and when a slab is destroyed

Exploration toward an RFC, prompted by #1134 and the owner's comment on it. No model change. The tracker issue's
`## Exploration summary` is the consolidated account. This directory holds the evidence.

- [1. What the model does today](#1-what-the-model-does-today)
- [2. P1: trench persistence (preregistered)](#2-p1-trench-persistence)
- [3. Literature: slabs, their geometry, their destruction and the flow they drive](#3-literature)

## 1. What the model does today

Read on `6af657a7`.

- **Boundaries** are rebuilt every step from each node's nearest other-plate node
  (`torque.gather_boundary_force_inputs`). The node's "normal" is the direction to that node. Nothing about a boundary
  persists, except `collision_polarity.CollisionFront` records for continent–continent fronts. Those records are matched
  step to step by overlap and carry a frozen polarity.
- **Slabs** don't exist. Overridden oceanic cells are deleted at retreat (`quad_tectonics._retreat`). Their volume goes
  to sink ledgers (`subducted_hm_m3`, `deeply_subducted_m3`), and only a polarity-evidence bin remembers the site.
  Slab pull is the surface column's negative buoyancy × `SUBDUCTION_LSINK_M` (250 km) × front length, at every node of
  `subducting_boundary_mask` this step. A trench that opened one step ago pulls as hard as one that has been consuming
  floor for 100 Myr.
- **Mantle flow** is a fixed set of convection centres (`mantle.py`) that never move and that no slab affects.
- **Layering** exists only as transient territory overlap, which retreat removes, and as `crust_transfer`'s underthrust
  lower crust at polarized continental sutures.

## 2. P1: trench persistence

Preregistered on #1170 before any run. The instrument is `bin/debug/trench_persistence.py`, with settings in
`settings.json` here. 10 runs (5 seeds × 2 settings), 200 Myr, plates-only; compact output in `trench-persistence.json`;
raw `.npz` files in `~/mantle-bloom-captures/issue1170/p1/` with `SHA256SUMS`.

**Deviation from the preregistration.** The preregistered metric (age of the track under each site, merged tracks keep the
oldest birth) saturates at the run length under `flow4-brake0.5`: with about 100 dense trenches, stretches merge into a few
tracks, and the median age equals elapsed time to the Myr for every seed. Added after seeing this, and not preregistered:
a per-site age (`site_ages`), the span back through which that location has had consumption within 2.5 bins, tolerating up to
3 missed steps. It needs no tracking. Both are in the JSON; the site age is the one to read. The preregistered
validity bound of 5–60 plates was also exceeded in flow4 (up to 71 plates).

Median over 5 seeds of the per-site age:

| Setting | Median age, Myr (50 / 100 / 150 / 200) | Share of sites < 10 Myr | Share of sites ≥ 30 Myr |
|---|---|---|---|
| rifting-baseline | 7.5 / 27.5 / 21 / 15 | 0.41–0.59 | 0.24–0.47 |
| flow4-brake0.5 | 30 / 31 / 29 / 37 | 0.07–0.13 | 0.50–0.58 |

- **Thresholds, at 150 and 200 Myr:** baseline medians (21, 15) fall in the "mixed" band (10–30), so the preregistered
  H1/H2 call is mixed for the baseline. flow4 (29, 37) is at the 30 Myr line, mixed to H2-leaning.
- **S1, pulling share of boundary:** baseline 0.025–0.042; flow4 0.22–0.27 (Earth 0.197; predicted 0.30–0.45).
- **S2, area share of plates with < 10% of perimeter pulled:** baseline 0.88–0.94; flow4 0.21–0.27 (Earth 0.63;
  predicted < 0.3, which flow4 meets and the baseline does not).
- **S3, pull with a slab:** 0.65–0.84 in both settings (predicted < 0.5, so the prediction failed; not above 0.9).
- **Reading.** Neither setting looks like Earth. The baseline barely pulls (2.5–4% of boundary) and its trenches are
  mixed in age. flow4 pulls on a near-Earth share of boundary, but on almost every plate, with trenches that mostly last.
  Persistence alone does not explain #995: flow4 trenches last and every plate still pulls, which is the H2 pattern.

## 3. Literature

### Slabs pull while attached and in the upper mantle; deeper slabs drive flow

- Conrad & Lithgow-Bertelloni (2002, *Science* 298, 207–209) fit observed plate motions best when upper-mantle slabs
  stay attached and pull their plates, supplying about half the driving force. Lower-mantle slabs are supported
  viscously and drive plates through "slab suction", the basal traction of the flow they excite. Their totals: slab
  pull 1.9 × 10²¹ N, suction 1.6 × 10²¹ N. Pull only counts for slab in the upper 600–700 km. Their 2004 *JGR*
  follow-up explains why subducting plates move about 4 times faster than non-subducting ones.
- Hager & O'Connell (1979, 1981) and Ricard et al. (1993) compute large-scale mantle flow from a density field built
  from subduction history. The slab model of Ricard et al. predicts the geoid's first 8 spherical-harmonic degrees,
  with a viscosity increase of about 40× from upper to lower mantle. Lithgow-Bertelloni & Richards (1998) attribute
  more than 90% of the plate-driving forces to subducted slabs.

**For the model.** This is the physical version of #998's finding that coherent large-scale flow must carry a large
share of the driving. It also matches the owner's comment that slabs drive mantle currents. A slab inventory at depth
would supply that flow, instead of static centres amplified ×4. Pull and suction are different forces with different
reaches:
- pull acts on the plate the slab is attached to, from the slab above about 660 km;
- suction acts on every plate above the flow, which is what makes neighbours move alike.

**A scale consequence** (arithmetic, not a model result). A new trench converging at 5 cm/yr with a 60° dip needs about
760 km of slab down-dip to reach 660 km depth, which takes about 15 Myr. On Earth, a young trench's pull grows over
roughly 10–20 Myr. In the model it is at full strength from the first step.

### Slab dip, flat slabs and the arc

- Lallemand, Heuret & Boutelier (2005, *G³* 6, Q09006):
  - slab dip correlates with the overriding plate's absolute motion, more strongly where the slab reaches or crosses
    the 670 km discontinuity;
  - back-arc spreading occurs where deep dip exceeds 50°;
  - back-arc shortening occurs only where deep dip is under 30°.
- Arc volcanoes sit where the slab top is 65–130 km deep, clustering at 100–130 km (England et al. 2004; Syracuse &
  Abers 2006: 839 volcanic centres along 33,000 km of arc). The depth varies inversely with descent rate and correlates
  with dip. So the trench-to-arc distance is about 110 km / tan(dip): about 65 km at 60° and about 300 km at 20°.
- Laramide flat slab: Liu et al. (2010, *Nature Geoscience* 3, 353) tie Laramide shortening to the passage of the
  buoyant Shatsky Rise conjugate plateau under North America. Uplift followed the plateau's eclogitization and removal,
  not its arrival. The flat segment reached more than 1,500 km inboard (Liu's thesis; treat with caution). Independent
  verification is hard because the plateau no longer exists at the surface.

**For the model.** A slab's dip can be read from state the model already has, which makes these behaviours endogenous:
- the buoyancy of what entered the trench (age-dependent `force_column_hm`; plateau and continental crust via the
  existing `jam_factor` and `column_buoyancy_pa`);
- the overriding plate's absolute motion toward or away from the trench;
- the slab's own depth.

Dip then sets where the arc is (replacing today's fixed `reach_rad` arc band), whether the back arc spreads or shortens,
and, at low dip, a flat segment under the overriding plate. That flat segment is the Rocky-Mountains case: shortening
far inland and an arc shut off or moved inland.

### When a slab is destroyed: detached, then assimilated

- **Detachment (break-off).** In van Hunen & Allen's (2011, *EPSL*) 3-D collision models, old, strong slabs break off
  20–25 Myr after collision begins, and the tear then migrates along strike; young or weak slabs break off after about
  10 Myr. Slab strength matters more than buoyancy. Duretz et al. (2011, *Tectonophysics*) find break-off depths of
  40–400 km. After break-off the plate loses that pull, and the detached slab keeps sinking and driving flow.
- **Entry into the lower mantle.** Slab below about 660 km is supported viscously and stops contributing to pull
  (Conrad & Lithgow-Bertelloni 2002), even while still attached.
- **Assimilation.** Lower-mantle slabs sink at 12 ± 3 mm/yr (van der Meer et al. 2010, *Nature Geoscience*). The 2018
  *Atlas of the Underworld* (*Tectonophysics*; 94 subduction systems active in the past ~300 Myr) gives 10–40 mm/yr at
  the top of the lower mantle, slowing to 10–15 mm/yr down to about 1,600–1,700 km. Mantle "memory" of subduction
  reaches 250–300 Myr.

**For the model.** "Destroyed" needs two separate events:
1. **detached**: break-off, triggered when buoyant crust jams the trench (the model already computes the jam) or when
   the trench dies. It ends the slab's pull on its plate.
2. **gone**: thermal assimilation. It ends the slab's contribution to mantle flow, on a timescale of about 250 Myr, or
   when the slab reaches the core–mantle boundary at the sinking rates above.

Both events remove a named reservoir rather than deleting material at the trench (principle 6).

### Prior art in procedural planets

Cortial, Peytavie, Galin & Guérin (2019, *Computer Graphics Forum* 38(2), "Procedural Tectonic Planets") approximate
subduction and collision to deform a planet's crust interactively. It is a procedural approach, not a physical one; it
is cited for how a plate model can stay interactive, not for its physics.
