# #1170: first-class plate boundaries, sinking slabs and when a slab is destroyed

Exploration toward an RFC, prompted by #1134 and the owner's comment on it. No model change. The tracker issue's
`## Exploration summary` is the consolidated account. This directory holds the evidence.

- [1. What the model does today](#1-what-the-model-does-today)
- [2. P1: trench persistence (preregistered)](#2-p1-trench-persistence)
- [3. P2: contact-front construction prototype](#3-p2-contact-front-construction-prototype-1134-stage-1)
- [4. Literature: slabs, their geometry, their destruction and the flow they drive](#4-literature)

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
  **Corrected 2026-12-06 (#1171 review): these are not on Earth's convention.** The model's denominator sums each
  plate's own boundary band, so every interface is counted twice, once from each side; PB2002 counts each interface
  once (`bin/debug/earth_boundary_shares.py`). Rescored (`pulling_share_once_*` in the JSON), medians over seeds at
  50–200 Myr:

  | Setting | Two-sided sum (as first reported) | Counted once, low estimate | Counted once, high estimate | Pulling bins facing a pulling bin |
  |---|---|---|---|---|
  | rifting-baseline | 0.025–0.042 | 0.029–0.056 | 0.049–0.085 | 0.76–0.84 |
  | flow4-brake0.5 | 0.22–0.27 | 0.26–0.31 | 0.45–0.53 | 0.81–0.83 |

  The interface length is taken as half the two-sided band sum, which assumes both sides' bands are equally long. The
  high estimate counts a contact where both sides pull twice; the low estimate removes the second side, using the share of one step's pulling bins that face a pulling bin of the
  neighbour within 1.5 bins (an estimate from bin counts, not lengths). **About four in five pulling bins face a pulling
  bin**: under the default `gate` test both plates pull at most ocean–ocean contacts, where on Earth one side goes down.
  These are estimates, not guaranteed bounds (#1171 round-2 review): the two sides' band lengths can differ, the bin
  share is unweighted by length, and the pulling bins are recorded before the step's deformation while the lengths are
  recomputed after it. RFC 0023's G0 scorer measures pulling length along each front directly. On Earth's convention,
  flow4 pulls on about 0.26–0.31 of boundary, above Earth's 0.197 (inside the prediction);
  the baseline still barely pulls.
- **S2, area share of plates with < 10% of perimeter pulled:** baseline 0.88–0.94; flow4 0.21–0.27 (Earth 0.63;
  predicted < 0.3, which flow4 meets and the baseline does not).
- **S3, pull with a slab:** 0.71–0.84 in the baseline and 0.65–0.77 in flow4 (predicted < 0.5, so the prediction failed; not above 0.9).
- **Reading.** Neither setting looks like Earth. The baseline barely pulls (2.5–4% of boundary) and its trenches are
  mixed in age. flow4 pulls on more boundary than Earth (once the convention is matched), on almost every plate, and
  mostly from both sides of ocean–ocean contacts, with trenches that mostly last. Persistence alone does not explain
  #995: flow4 trenches last and every plate still pulls, which is the H2 pattern.

## 3. P2: contact-front construction prototype (#1134 stage 1)

`bin/debug/contact_fronts.py`, read-only, results in `contact-fronts.json`. It builds paired boundary segments from the
pairing `gather_boundary_force_inputs` already computes. For each plate pair, both sides' band nodes are linked (2.5
spacings) into stretches and cut into chunks of about 10 spacings. Each chunk gets a tangent (PCA in the tangent plane), a
normal pointing from side A to side B, a length and both plate ids. Chunk length and the aspect gate (10 spacings, 1.2) were
chosen on the early world only; at 6 spacings and 1.5 the band is as wide as a chunk is long and 54% of nodes had no
direction. One seed (591453549), both settings, at 1 and 120 Myr.

| | baseline 1 | baseline 120 | flow4 1 | flow4 120 |
|---|---|---|---|---|
| plates / band nodes / fronts | 26 / 9,410 / 166 | 26 / 9,521 / 165 | 26 / 9,384 / 164 | 45 / 11,991 / 217 |
| coverage (band nodes in a front) | 1.00 | 0.99 | 1.00 | 0.95 |
| front length p50 (km) | 1,535 | 1,548 | 1,562 | 1,433 |
| front normal vs nearest-node direction, p10/p50/p90 (deg) | 5/24/68 | 5/28/71 | 5/24/68 | 5/28/77 |
| motion vs front normal, p50 (deg) | 112 | 83 | 112 | 59 |
| motion vs nearest-node direction, p50 (deg) | 103 | 85 | 104 | 71 |
| median relative speed (cm/yr) | 0.4 | 0.4 | 2.5 | 2.0 |
| transform share: 1 cm/yr cutoff, nearest node / front normal | 0.94 / 0.93 | 0.94 / 0.94 | 0.39 / 0.38 | 0.44 / 0.41 |
| transform share: angle test 10° / 20° / 30° | .07/.14/.26 | .10/.20/.30 | .07/.14/.22 | .05/.14/.22 |
| closing share, nearest node / front normal | .04 / .04 | .03 / .03 | .28 / .30 | .33 / .37 |
| build cost vs `gather_boundary_force_inputs` (s) | 0.024 vs 0.031 | 0.024 vs 0.032 | 0.025 vs 0.031 | 0.035 vs 0.058 |

- **Buildable.** Coverage is 95–100% and the build costs 0.02–0.04 s per step against a 2.8 s step, so a per-step rebuild is affordable.
- **Normals differ from the current direction.** The median angle to the nearest-node direction is 24–28°, and the p90 is 68–77°.
  The front normal does not align much better with relative motion (median motion-to-normal 59° against 71° for flow4 at 120 Myr).
- **Fronts alone do not empty the closing gate.** The closing share moves from 0.33 to 0.37, not toward Earth, so #1134's
  "30-45% passes the gate" is not a nearest-node artifact alone. The baseline barely moves (0.4 cm/yr median), so its 94%
  transform share under the 1 cm/yr cutoff says the plates are slow, not that the boundaries are sliding.
- **The angle test does not raise transform share.** At 20° it gives 14–20% transform against 38–44% for the absolute cutoff
  in flow4, and Earth is 45%. The #995 finding that an angle test scales shares down without creating slab-free plates holds here.
- **Limits.** One seed. This is chunk-level geometry. It has no identity across steps (persistence is untested), no handling of
  contested nodes, and no splits and merges. Those are the next design questions.

### Persistence across steps

Fronts built every Myr for 150 Myr (`--track`), each inheriting the previous step's front that most of its nodes lie beside
(within 1.5 spacings, at least half its nodes; a split child inherits the parent's birth). Identity uses node positions, not
plate ids. 2 settings × 2 seeds (591453549, 1629738962); per-step log in `contact-front-tracking.json`.

- **Identity holds.** 93–100% of front nodes inherit an identity each step (mean 0.98–1.00 from 100 Myr on).
- **Normals are stable.** A front's normal axis moves a median 0.4–3.6° per Myr (p90 3–13°), more under flow4 than the baseline.
- **Age saturates for the baseline.** Median front age equals elapsed time (149 Myr at 150 Myr); in flow4 it is 36–72 Myr at
  150 Myr, and 58–80% of nodes are on fronts at least 30 Myr old.
- **What that means.** These fronts are plate contacts, not trenches. A contact lasts as long as the two plates stay adjacent,
  so front age is an upper bound on trench age and says nothing yet about when a front started subducting. P1's per-site age
  (15–37 Myr) is the trench age. A usable boundary object needs a type and an onset time on the front (convergent from when,
  consuming from when), which this test does not give.
- **Limits.** Two seeds, 150 Myr, plates-only. Identity is by overlap and has not been checked against saves loaded from disk.

## 4. Literature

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
    the 670 km discontinuity; mean slab dip is 58 ± 14°, steeper under oceanic overriding plates;
  - back-arc spreading occurs where deep dip exceeds 50°;
  - back-arc shortening occurs only where deep dip is under 30°;
  - slabs dip about 20° more steeply under oceanic overriding plates than under continental ones, and about 10° more
    near slab edges;
  - dip does **not** correlate with slab pull, the age of the subducting plate at the trench, its thermal regime, the
    convergence rate or the polarity. Their 159 transects exclude ridge, plateau and seamount subduction.
- Arc volcanoes sit where the slab top is 65–130 km deep, clustering at 100–130 km (England et al. 2004; Syracuse &
  Abers 2006: 839 volcanic centres along 33,000 km of arc). The depth is near-constant within an arc segment and differs by
  tens of km between segments. Its correlation with dip is weak (r = 0.54 over 45 segments), and some arcs move without any change in slab
  geometry, so upper-plate processes matter too. A trench-to-arc distance of 110 km / tan(dip) (about 65 km at 60°, about
  300 km at 20°) is geometry on the typical depth, and a first guess, not a fit.
- Laramide flat slab: Liu et al. (2010, *Nature Geoscience* 3, 353) tie Laramide shortening to the passage of the
  buoyant Shatsky Rise conjugate plateau under North America. Uplift followed the plateau's eclogitization and removal,
  not its arrival. Laramide structures reach a maximum of about 1,500 km inboard; that figure is from Liu's 2010 Caltech
  thesis and is not in the paper. Independent verification is hard because the plateau no longer exists at the surface.

**For the model.** A slab's dip can be read from state the model already has, which makes these behaviours endogenous:
- the overriding plate's absolute motion toward or away from the trench, and whether it is oceanic or continental;
- buoyant plateau crust entering the trench, for flat slabs only (Liu et al.; Lallemand et al. excluded these cases).
  Ordinary floor age should not set dip, since Lallemand et al. find no correlation with it.

Dip then sets where the arc is (replacing today's fixed `reach_rad` arc band), whether the back arc spreads or shortens,
and, at low dip, a flat segment under the overriding plate. That flat segment is the Rocky-Mountains case: shortening
far inland and an arc shut off or moved inland.

### When a slab is destroyed: detached, then assimilated

- **Detachment (break-off).** In van Hunen & Allen's (2011, *EPSL*) 3-D collision models, old, strong slabs break off
  20–25 Myr after collision begins, and the tear then migrates along strike at 100–150 mm/yr; young or weak slabs break
  off after about 10 Myr, with tears up to 800 mm/yr. Break-off tends to start as a window inside the slab, not at its
  edge. Slab strength matters more than buoyancy. Other studies cite 5–40 Myr between collision and break-off (Bottrill et
  al. 2012), so the lag is poorly pinned. Duretz et al. (2011, *Tectonophysics*) find break-off depths of
  40–400 km. After break-off the plate loses that pull, and the detached slab keeps sinking and driving flow.
- **Entry into the lower mantle.** Slab below about 660 km is supported viscously and stops contributing to pull
  (Conrad & Lithgow-Bertelloni 2002), even while still attached.
- **Assimilation.** Lower-mantle slabs sink at 12 ± 3 mm/yr (van der Meer et al. 2010, *Nature Geoscience*). The 2018
  *Atlas of the Underworld* (*Tectonophysics*; 94 subduction systems active in the past ~300 Myr) gives 10–40 mm/yr at
  the top of the lower mantle, slowing to 10–15 mm/yr down to about 1,600–1,700 km. These rates rest on matching slab
  images to subduction history; the method has been criticised as qualitative, so use them as an order of magnitude. Mantle "memory" of subduction
  reaches 250–300 Myr.

**For the model.** "Destroyed" needs two separate events:
1. **detached**: break-off, triggered when buoyant crust jams the trench (the model already computes the jam) or when
   the trench dies. It ends the slab's pull on its plate.
2. **gone**: thermal assimilation. It ends the slab's contribution to mantle flow, on a timescale of about 250 Myr, or
   when the slab reaches the core–mantle boundary at the sinking rates above.

Both events remove a named reservoir rather than deleting material at the trench (principle 6).

### What this means for the first piece

The note supports a staged design, and only the first stage is cheap:

1. **Boundary identity with a subduction onset time** (the MVP). It needs no dip. It reads the front's onset, and a
   time-since-onset ramp can stand in for slab length until a real slab exists (about 15 Myr to reach 660 km at 5 cm/yr).
2. **Slab ribbon per trench**, with an age and thickness profile and a dip chosen from buoyancy and upper-plate motion.
   Dip rests on correlations (r around 0.5), so treat it as a tunable parameter that the model should test, not a
   law. Detachment is a separate event with a 10–25 Myr lag after a jam, and the range is uncertain.
3. **Flow from the slab inventory.** Lower-mantle rates are 10–40 mm/yr, so a slab stays in the flow budget for a few
   hundred Myr. This is the part that would replace the ×4 static flow, and it is the least constrained.

### Verification status (2026-12-06)

Checked against the sources this session: van Hunen & Allen 2011 timings; van der Meer et al. 2010 rate and the 2018 atlas
range; Syracuse & Abers 2006 compilation and its dip correlation; Lallemand et al. 2005 dip results; Liu et al. 2010 and
the thesis extent. Not rechecked: Conrad & Lithgow-Bertelloni 2002 totals, Hager & O'Connell, Ricard et al. 1993,
Lithgow-Bertelloni & Richards 1998, England et al. 2004, Duretz et al. 2011, and Lallemand's back-arc spreading threshold of
50° (only the shortening threshold of 30° was re-read). Cortial et al. is cited for its approach, not its physics.

Rechecked 2026-12-06 against the abstracts (OpenAlex), after #1171's reviews: Conrad & Lithgow-Bertelloni 2002's
"about half of the total driving force"; Lithgow-Bertelloni & Richards 1998's ">90%" from subducted slabs (most from
lower-mantle slabs under whole-mantle convection); Lallemand et al.'s 50° and 30° thresholds (both for deep dips, below
125 km), their 20° oceanic/continental difference and their null correlation with plate age and convergence rate;
Gurnis et al. 2004's 2–3 × 10¹² N/m peak resisting force, 100–150 km of underthrusting, the dominance of cumulative
convergence and the Cenozoic share. Still not rechecked: Conrad & Lithgow-Bertelloni's force totals, and Lallemand et
al.'s mean shallow dip (above 125 km; a reviewer reads it as about 32°), which are not in the abstracts.

### Prior art in procedural planets

Cortial, Peytavie, Galin & Guérin (2019, *Computer Graphics Forum* 38(2), "Procedural Tectonic Planets") approximate
subduction and collision to deform a planet's crust interactively. It is a procedural approach, not a physical one; it
is cited for how a plate model can stay interactive, not for its physics.
