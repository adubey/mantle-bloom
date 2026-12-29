# RFC 0027 — Where fast plates lose mechanical energy

- **Status** Draft for local review. No change to the simulation.
- **Date** 2026-12-29
- **Related** [#494](https://github.com/adubey/mantle-bloom/issues/494), [RFC 0012](0012-physics-first-simulation.md), [RFC 0018](0018-plates-split-along-weak-open-paths.md), [RFC 0023](0023-slabs-and-persistent-boundaries.md)

## Problem

A plate can move rapidly because the mantle is carrying it, because a neighbor is pushing it,
or because the solver applies too much driving force to a shrinking piece of rock. The same
angular speed can represent all three. We need to know **where the relative motion occurs,
what carries the load, and where the work goes** before changing the force balance.

[Four replays](../analysis/issue494/README.md) at `b11f374caa22` reproduced 49 plate
observations above 66 cm/yr in 91,664 observations. That diagnostic multiplies angular
speed by radius. Only one of the 2,000 steps had any occupied node over 66 cm/yr.
Both extremes above 300 cm/yr occurred on remnants gone one step later. All solves
converged. Convergence verifies the numerical balance for the prescribed forces. It
leaves the physical adequacy of those forces open.

Each world used density 1, 500 steps of 1 Myr and the default generated tectonics.
Climate and erosion were off during stepping. These worlds expose failure modes.
They cannot isolate the effects of recent code changes or calibrate Earth rates.

### The counterparty changes the diagnosis

[Replaying the same four peaks](../analysis/issue494/README.md#interface-results)
identified the material on each side. These are **components at the fastest occupied
node**, in cm/yr. Each sampled point had a live mapped normal. Other points on the
same plate can move differently.

| Seed and step | Fast plate → nearest plate | Crust | Normal motion | Along strike |
| --- | --- | --- | --- | ---: |
| 326494039 · 404 | 130 → 126 | oceanic / oceanic | 97.61 opening | 12.30 |
| 580014012 · 93 | 8 → 3 | oceanic / oceanic | 57.42 opening | 5.69 |
| 111065103 · 127 | 10 → 37 | continental / oceanic | 3.52 closing | 54.65 |
| 748935664 · 491 | 129 → 127 | oceanic / oceanic | 10.59 closing | 28.77 |

**Start with 130 and 8.** In both cases the largest motion was separation. All six
samples facing 126 and all six facing 3 opened. A seventh node on 130 faced plate
147 with an uncertain normal. Ridge push delivered 28.53 and 10.86 GW respectively.
Basal drag removed the same power from each fragment within rounding. The existing
mantle law implies 24.39 and 10.75 GW of viscous dissipation after accounting for
motion of the mantle itself. Neither fragment had a bounded normal response. Both
vanished by the next solve. A larger coefficient of fault friction alone misses the
dominant motion at both fastest points.

**Use 10 and 129 to test sliding.** The bounded load on 10 reached capacity against
plate 11. The fastest node faced plate 37. Plate 129 had no such load
recorded and seven of its 28 samples lacked a mapped normal. Verify actual loaded
contact before booking friction. A nearby plate ID by itself is insufficient.

The coupled solve already includes basal drag, slab drag, a jam and collision brake,
bounded normal loads and subduction initiation resistance. It uses incoming rotation
to classify divergence for ridge push. The new rotation can disagree with that sign.
The boundary-fault earthquake catalog is sampled separately and has no debit against
a solved work budget. This creates two gaps under
[principles 3–6, 8 and 9](../docs/design-principles.md). The model lacks an explicit
account of which deformation each force resists and how the work is partitioned.
A force evaluated on a transient geometry can also act for an entire geological step.

## Proposed solutions

### What can dissipate the work?

- **Soft mantle under the plate.** Viscous shear depends on relative motion. The mantle
  can supply power to a plate while shear dissipates energy in the mantle
  [[Geffroy et al., 2023]](#ref-geffroy2023). A microplate can also be driven or
  resisted by forces on different sides of its rim [[Neves et al., 2003]](#ref-neves2003).
- **An opening ocean ridge.** Separation draws mantle up and apart
  [[Ligi et al., 2008]](#ref-ligi2008). Warm rock deforms, melt can enter dikes and
  colder margins can break on normal faults. Viscous resistance and transform resistance
  are distinct terms in ridge energy models [[Harper et al., 2023]](#ref-harper2023).
  That paper compares propagation mechanisms. It does not measure the coefficient
  proposed here for sustained opening.
- **Loaded sliding rock.** Effective normal stress, pore pressure and shear strength
  matter for frictional heating [[Ligi et al., 2022]](#ref-ligi2022).
  Friction opposes slip. Heat is a consequence and can even weaken the fault during rapid
  rupture [[Rice, 2006]](#ref-rice2006). A Myr-average velocity is unsuitable for a
  flash-heating law.
- **Creep, fracture and earthquakes.** Slip can be largely aseismic. On 65 oceanic
  ridge transforms Boettcher and Jordan inferred about 15% seismic coupling for their
  600 °C reference area [[Boettcher & Jordan, 2004]](#ref-boettcher2004).
  This is a moment constraint specific to those faults. Radiation, fracture and heat
  occupy distinct portions of the energy budget [[Kanamori, 2004]](#ref-kanamori2004).
- **A closing trench or collision.** Bending a slab, shearing its surroundings and
  shortening the upper plate can consume work. Attribute existing slab and compressive
  loads first. Crustal thickening can store gravitational energy. Treating all closing
  work as heat would lose that distinction.

### Choice

1. A speed cap also arrests rotation in the absence of slip. It has no opposing body
   or identifiable energy destination. Reject.
2. Increasing all basal viscosity changes the drive from flowing mantle as well as
   resistance. Adding collision friction to every nearby pair couples separated blocks.
   Neither change tests the observed mechanism.
3. **Recommended.** Verify driving work and contact lifetime first. Retain measured
   mantle drag, solve explicitly for resistance to opening where hot rock is deforming,
   and charge friction only to loaded sliding faces. Use the very same forces to book
   heat and mechanical work. If a wrong load or an expired contact explains the
   excursion, correct that error before adding resistance.

## Design

### Phase 1: Minimum Viable Solution (MVS)

Keep the quasi-static solve. Apply resistance **inside** the solve and recompute it with
the resulting rates. No speed trigger, plate-size cutoff, explicit deceleration or
post-solve damping. Integrate a power ledger over valid geometry. The first deliverable
is the measured mechanical response, its dissipated heat by destination and a bounded
seismic moment budget. Forecasting individual earthquakes and changing melt production
require additional state and independent evidence.

#### 1. Use one interface, one velocity jump and one owner

At each live `ContactFront` construct common quadrature points on the shared segment.
Give each point a positive length ℓ in metres. Normalize to the **one** represented
front length. Split at changes of partner, material, normal or contact state. Require
contemporaneous support from both surfaces, using cell footprints and the contact graph.
A nearest neighbor inside the search radius is evidence of proximity only. Map each side
to the same point. Do not span a void, extrapolate a missing partner, or use a stale
front after either side is removed. Mark unresolved shares and their lengths separately.

At position **r** (m), let **n** point from A toward B in the local tangent plane, and
**t** be its perpendicular there. Convert both angular velocities from rad/yr to rad/s.
For the trial solution compute

```text
u = (ωA − ωB) × r          [m/s]
c = u · n                  positive means closing
o = max(−c, 0)             opening speed
s = u · t                  signed strike-parallel slip
```

Apply a line force **f** (N/m) to A and its negative to B at the same point.
The torque on A is **r** × (ℓ **f**). The pair's mechanical power is ℓ **f** · **u**.
A dissipative law must make this nonpositive even when one plate gains power.
Common rigid rotation produces zero relative work. Prescribed plates have a separate
external reaction account. The mantle is its own moving counterparty.

| Evidence on the segment | New work allowed | Exclude |
| --- | --- | --- |
| Shared upwelling region at an opening ocean ridge | Viscous extension | Dry fault friction across a gap |
| Supported rock contact, tangential slip | Friction on the uncovered share | A second brake on the same direction and area |
| Convergence, shortening or slab attachment | Existing normal work and slab terms, separately audited | Treating every watt as fault heat |
| No rim contact, base still supported | Existing basal shear | Friction against the nearest distant plate |

A prescribed mantle flow is an external power reservoir. Air and ocean drag on
the upper surface are outside the plate torque model. None of the four traces
measures that drag. Do not infer water lubrication from the oceanic crust tag.

#### 2. Verify the driving load before choosing more resistance

Reconstruct the work of each ridge force on the solved velocity, by row. Compare its
incoming divergent mask to solved opening, front identity, the length actually charged,
the density and thickness of each column, and the reference column behind the ridge.
An opening boundary alone does not guarantee an available GPE contrast. Audit uniform
columns, a closed ring of uniform pressure, duplicated front samples and a tiny plate with
no mature ocean floor. Check that an unfronted fallback length cannot quietly duplicate
a neighboring front. Separate pressure work from a fictitious net force caused by sampling.

At each observed peak also compare the footprint integral of basal drag to the present
center sample. A finite patch spinning about its center still shears the mantle away from
its center. Use subcell quadrature with the same total area for both velocity and torque,
including the mantle flow. Test convergence against another subdivision. This is a
check on the area integral, never an extra spin penalty.

If a load, footprint or lifetime error dominates, correct the responsible operator and
repeat the attribution. Do not compensate with higher viscosity. A sign-changing
ridge load needs a consistent spreading state, with a separate opening work source,
rather than turning a discontinuous drive on and off during solver sweeps.

#### 3. Keep existing mantle shear and measure its heat

For basal area A, relative velocity **w** = **v**plate − **v**mantle and the current
η = 5 × 10¹⁹ Pa s, d = 100 km, use the existing traction −(η/d)**w**. Its heat production
is (η/d) A ‖**w**‖² W in the asthenosphere. The plate's power uses its own velocity.
Include the opposite power at the moving mantle velocity to close the pair. A plate can
gain power while the combined system loses energy. At 10 cm/yr of basal slip this gives
1.58 MPa and 5.02 mW/m². This calculation predicts a flux, not a surface temperature.
Treat deep slab drag by its own area, projected velocity and mantle reference. Never
book either contribution a second time at a surface fault.

#### 4. Resist opening through deformation of the material below the ridge

Test only at an active, physically connected oceanic spreading zone with a supported
upwelling region. No shear friction across an opening void. For an incompressible
plane-strain approximation take a deforming mantle layer of thickness H, horizontal
width W and effective viscosity ηₑ. Its horizontal strain rate is o/W, with the
opposite vertical rate. Integrating 2ηₑ **D**:**D** over volume ℓWH gives

```text
kₑ = 4 ηₑ H/W                 [Pa s]
f_open,A = +kₑ o n             [N/m]
P_open = ℓ kₑ o²               [W dissipated]
```

The force on A points toward B while the faces separate. This approximates the work
of stretching and upwelling material, not tension carried by broken rock. Account
only for the diagonal strain components absent from the basal shear law. Reserve
each participating mantle volume once, splitting overlapping ridge footprints by
represented area. Exclude disconnected gaps and resolved slab volumes. Continental rifts
require their own extensional strength and magma partition and stay with RFC 0018.

Start with ηₑ = 10¹⁹ Pa s and H/W = 0.5 as hypotheses. At 10 cm/yr the line resistance is
6.34 × 10¹⁰ N/m. Over 100 km that dissipates 20.1 MW. A broader or warmer zone can offer
less resistance. These numbers are an order-of-magnitude experiment, not observations.
Test the product against the work actually available at each ridge. If the drag needed
to pass contradicts independent spreading constraints, reject this approximation.

#### 5. Resist loaded shear without duplicating the collision brake

Where opposing rock faces are in contact, take the shallower shared brittle thickness
h and integrate effective compressive normal stress through it. In the first experiment
use h = min(10 km, Hc_A, Hc_B) on a cool supported fault. Use a lithostatic proxy for
confinement, N′ = ρ g h²/2 (N/m), with the lower local crust density and the world's
gravity. An effective friction coefficient absorbs unresolved pore pressure and stress
orientation. N′ is zero if the face is absent or separating. Neither a plate's mean
thickness nor an unrelated blocked-front line load is the local clamping stress.
Treat uncertain load and hot or newly formed crust as separate sensitivity cases.
A transform at c ≈ 0 needs contiguous face contact and independent evidence of
confinement. For the first test require intersecting or touching reconstructed
cell edges plus shared overburden at depth. For an approaching pair separated by a
gap, activate only after actual contact. If sampling cannot distinguish contact
from a gap, exclude that area and quantify the omission.

```text
Y = μ_eff N′                                    [N/m]
f_slide,A = −Y s / sqrt(s² + v₀²) t             [N/m]
P_slide = ℓ Y s² / sqrt(s² + v₀²)                [W dissipated]
```

At ρ = 2,800 kg/m³, g = 9.81 m/s², h = 10 km, μ_eff = 0.05 the limiting line load
is 6.87 × 10¹⁰ N/m. The regularization v₀ smooths the transition through zero slip.
This law represents long-term sliding, not dynamic rupture or a true static lock.
Use a contact active set with opening faces released. On portions already covered by
the jam or collision matrix, **retain** its tangential component initially and exclude
the new one. Log work separately. Keep existing normal yield, trench initiation and
slab drag terms distinct. At an oblique subduction zone this MVS addresses
strike-parallel slip alone. Down-dip fault shear needs the actual slab geometry and
an audit against existing normal work.

#### 6. Solve, then integrate only while the interface exists

Assemble positive semidefinite pair blocks in the active directions. For unit vector
**a** and line coefficient k, the diagonal block in solver units is
ℓ k (**r** × **a**)(**r** × **a**)ᵀ / seconds_per_year, with opposite off-diagonal
blocks. Iterate the active set, slip coefficient and existing bounded contacts to a
common solution. Use a damped update with residual checks. Recompute power from final
forces and velocities. Reject nonconvergence and record the offending fronts.

At 98.7 cm/yr a frozen 1 Myr step spans 987 km. A six-cell remnant can lose its
support sooner. Bound a trial interval by the first predicted change of contact,
loss of supporting area, or an along-front displacement of one quarter of the local
cell width. Refresh motion, geometry, deformation and transfers at those boundaries.
Integrate rates over the actual subinterval in seconds. Rebuild after removal or
topology change. Preserve the outer climate schedule, elapsed time, random-event clock,
fault ownership and material audits. Calling the entire world step repeatedly would
also resample unrelated processes. If required subcycling exceeds budget, report a
failed gate rather than charging the last load through the rest of the step.

#### 7. Carry energy to heat, damage and seismic radiation

For every accepted subinterval report mechanical work in joules by source and
destination. Independently check the generalized torque balance times angular velocity.
Count moving mantle input, prescribed motion and slab and ridge work on the supply
side with their signs. Count basal and slab dissipation, extensional viscous dissipation,
loaded shear work and existing normal and collision work on the receiving side.
Keep unresolved deformation and gravitational storage explicit. No residual goes to heat.
Report both the mechanical closure and the separate partition of each work term.

- Deposit viscous losses in separate mantle accounts. Report instantaneous heat flux,
  integrated joules and represented area. Do not inject that heat into surface climate.
- For contact shear work E, partition a fraction χ of slip into a seismic cycle and
  the remainder into stable creep. In the MVS assume uniform mean traction across
  these fractions. Stable creep releases (1 − χ)E as heat. Store χE as available
  cycle work until release. Use χ = 0 as the aseismic control. An oceanic transform
  sensitivity case may use χ = 0.15 on its eligible brittle area. Other settings
  remain uncalibrated and must be reported separately. No earthquake from basal drag,
  pure opening or a vanished contact.
- The moment budget is M₀ = G ℓ h χ ∫|s|dt for constant support and rigidity G.
  Integrate changes in h and χ before summing. Moment has units N m, **not a
  second energy supply**. Accumulate moment and work on each persistent segment.
  Use a specified characteristic stress drop Δσ and effective rupture dimension
  a = min(h, ℓ) for the first synthetic test. Characteristic slip is Δσ a/G
  and characteristic moment is G ℓ h times this slip. Realizations must group
  contiguous samples into a physical segment before applying this rule. Splitting
  a quadrature row must never multiply the event count.
- In each continuous loading interval release only complete cycles. For a released
  moment M, take at most Δσ M/(2G) of its available cycle work for dynamic breakdown
  and radiation, with the remainder as frictional heat. Split that bounded pool
  into radiated and fracture energy by a declared fraction. Track any shortfall as
  a failed physical assumption, not borrowed energy. Carry the unfinished cycle.
  Compute counts and residuals algebraically over long steps. Preserve accrued work
  on splits and joins by area share, carry segment lineage and event index, and
  book remaining stored work as unresolved relaxation if support disappears.
  Retire unused moment potential explicitly. Quakes sample this distribution for the
  viewer. The representative catalog must not book the same work or slip again.
- For each contact verify E + initial stored work equals heat + radiation + fracture
  + retired work + final stored work. Verify moment separately. Use a single owner
  for boundary events, replacing the corresponding boundary branch in
  `faults._generate_earthquakes` only after validating the new budget. Keep intraplate
  and ice unloading triggers independent. Until then use shadow diagnostics and
  leave shaking, erosion and the viewer untouched.

**Thermal follow-up.** Track frictional heat on both sides with weights summing to one.
Equal thermal effusivity gives an equal split as a control. Track sensible energy in
a named mass, using thickness and density on each side, and integrate conduction to
neighboring reservoirs over the subinterval. In an isolated constant-mass patch a
heat increment Q gives ΔT = Q/(m cₚ). A later melt experiment must first supply the
pressure-, water- and composition-dependent solidus, then debit latent heat for each
kilogram melted. Bound melt by available mass and energy. Debit the donor and credit
retained, transported or erupted material exactly once, including any associated heat.
Compare to a no-melt control. Do not infer melting from a flux or deposit mantle
dissipation in the brittle lid. There is no new melt production in Phase 1.

### Assumed parameters and sensitivity

All new values below are **design choices** except the oceanic transform sensitivity
case cited above. Use the same inputs in isolated manufactured tests and frozen
development snapshots. Change one factor at a time, then check the weakest and strongest
joint cases. Do not search for a viscosity that merely erases a selected maximum.

| Quantity | Initial value | Sensitivity and observable |
| --- | --- | --- |
| Existing basal η/d | 5 × 10¹⁴ Pa s/m | Held fixed. Check work by quadrature. |
| Extensional ηₑ, H and W | 10¹⁹ Pa s, 50 and 100 km | 0.1× and 10× viscosity, half and twice W. Measure opening work and ordinary spreading. |
| Brittle thickness limit | 10 km | 5 and 15 km. Check strength scaling and seismic moment. |
| μ_eff, v₀ | 0.05, 0.1 cm/yr | 0.01 and 0.1, then 0.01 and 1 cm/yr. Check stress, slip and stability. |
| Support refresh displacement | 0.25 local widths | 0.125 and 0.5. Check residence time and integrated work. |
| G, Δσ | 30 GPa, 3 MPa | Half and twice separately. Check complete cycles and residual moment. |
| χ, radiated fraction of dynamic pool | 0 and 0.5 | Ocean transforms 0.10, 0.15, 0.20. Radiation fractions 0 and 1 bound the split. |

### Fallback ladder and cost

1. Correct any demonstrable driving-force, area or lifetime defect first. Re-establish
   the baseline after each such correction. Retain the work diagnostics even if this
   resolves the speed excursions.
2. If physically supported, add the opening and loaded-slip laws separately before
   combining them. If one fails its mechanism test, retain only a passing mechanism
   in the regime it covers. Record unsupported surfaces explicitly.
3. If boundary geometry, work closure or runtime fails, retain offline attribution
   alone. Do not turn a disabled law into an arbitrary drag or a velocity ceiling.
   A different model needs a new owner decision.

Geometry and power are linear in the number of occupied nodes and front samples.
Each nonlinear iteration adds another coupled solve. The initial estimate for a
three-iteration solve is two extra motion solves plus geometry refreshes. If motion
costs 10% of a step, that alone adds roughly 20%. Localize recomputation and reuse
matrix factorizations where valid. Subcycling can dominate. Measure it separately.

## Detailed design (provisional touchpoints)

| Code | Responsibility |
| --- | --- |
| `backend/app/contact_fronts.py`, `ContactFront` | Sample shared geometry and carry segment identity through remapping. |
| `backend/app/torque.py`, `_solve_plates_quasistatic_impl`, `basal_drag_coefficients`, `ridge_push_force_vectors_n` | Audit active support, signs and existing forces. Assemble pair blocks and record final traction work. |
| `backend/app/quasistatic.py`, `solve_quasistatic_contacts` | Preserve pin reactions and normal yield. Add an outer iteration for the new laws. |
| New `backend/app/interface_work.py` | Implement pure SI kernels, source and destination ledgers, moment and release accounting. |
| `backend/app/world.py`, `step_world_progress` | Coordinate geometry refresh, transfers and subinterval clocks. Finalize each accepted interval once. |
| `backend/app/faults.py`, `_generate_earthquakes` | Produce one representative boundary catalog from the moment budget when enabled. |
| `backend/unit_tests/` | Extend `test_torque.py`, `test_quasistatic.py`, `test_contact_fronts.py`, `test_world_stepping.py`, `test_faults.py`, `test_persistence.py`. Add `test_interface_work.py`. |

The offline phase adds no saved state. Before activation give old worlds an explicit
legacy mode and initialize new energy accounts, residual moment, cycle work and event
indices to zero on opt-in. Never reconstruct past heating from saved angular velocities.
Serialize only aggregate ledgers and live segment state. Check save/load mid-cycle,
replay determinism and transfers on deletion. Update the architecture, plate,
lithosphere, ledger and compatibility guides alongside the corresponding implementation.

## Assumptions and uncertainty

The observed boundary bands do not resolve fault width, contact stress, pore water,
temperature or actual rupture area. A cell tagged oceanic can carry a complicated
column. A computed speed in the band does not prove two solid surfaces touch. The
extensional proxy neglects non-Newtonian weakening, melt supply and three-dimensional
flow. Accepting it would not validate its temperature consequences. The seismic budget
is a coarse cycle average, not a forecast of event times. Rare extremes and late topology
are sensitive to seed, step size, background erosion and resolution.

## Acceptance criteria

These are proposed engineering tolerances, not inferred geological constants.
Each gate permits **three iterations**. One is one code or parameter change plus a
development rerun. Noise repeats do not count. Record each result, including failures,
before proceeding. Exhaustion stops that path for review. No gate has run. The four
observational replays motivate the design and do not count as acceptance.

### Diagnosis before implementation

- [ ] **D1 — Are the forces applied to the right material for the right time?**
  Regenerate the four recorded peak windows, also capturing the full state before each
  peak and the previous step. From each identical state compare 1 × 1 Myr, 2 × 0.5 Myr
  and 4 × 0.25 Myr. Refresh all motion and deformation on the short steps. Follow the
  original material through transfers, recording disappearance time bounds. Include
  every incident front and both plate sides, neighboring lithology, present footprint,
  normal and shear rate, age, ridge reference, power, overlap, yield and solver residual.
  Require ≥95% of incident length accounted for on both sides with ≤1% discrepancy
  in common length. Otherwise improve geometry first. Test density 1 and 2 on
  manufactured equivalents with the same physical shape. Do not match plate IDs
  between independently generated worlds.
- [ ] **D2 — Which mechanism is missing?** On these snapshots compare the current
  load with a spatially integrated pressure reference and the converged footprint
  integral. Require zero net torque for uniform pressure on a closed ring to 10⁻⁸
  of summed absolute moments. If the magnitude of ridge work or basal resistance
  changes by >20% under corrected quadrature, correct that term first. If cumulative
  absolute driving work changes by >20% between 1 and 4 steps solely from loss of
  support, prioritize contact lifetime. Distinguish this from a change in velocity
  on surviving support. Reassess before testing a new law.
- [ ] On valid remaining interfaces, integrate candidate dissipation on the **control**
  trajectory as an opportunity estimate only. Require support throughout the charged
  interval and ≥10% of positive incident driving work in at least one window for
  each proposed resistance. Require a sliding case with independent evidence of
  contact pressure for friction. Otherwise retain only attribution there. A large
  rotation rate alone cannot pass. Repeat on both shorter schedules. If the choice
  changes, refine the event interval before selecting a mechanism.

### MVS verification and comparison

- [ ] **M1 — Mechanics and energy.** Test co-rotation, co-moving mantle, opposing slip,
  pure opening, closing without slip, prescribed rotation, duplicate samples, reversed
  pair order, active-set transitions and zero load. Pair torques cancel to 10⁻¹⁰
  relative, dissipation is nonnegative and the normalized torque residual is ≤10⁻⁸.
  Per-interval mechanical and heat partition errors are ≤10⁻⁸ of summed absolute
  terms with a 1 J denominator floor. No unexplained material loss, no new melting,
  no duplicate contact work. Reproduce the analytic isolated laws at 1 and 0.25 Myr.
- [ ] **M2 — Does the model slow the observed slip?** Compare matched controls, each
  supported mechanism alone and their combination. Use the four D1 windows at 1, 0.5
  and 0.25 Myr. Primary metrics are integrated opening and absolute along-strike
  slip over the same supported portions, weighted by common length and time. Record
  actual occupied-node speeds and losses of support independently. Require ≥20%
  reduction in the targeted component in at least one supported window per selected
  law, the same direction on each schedule, and ≤10% change in integrated work
  between the two finer schedules. A missing interface cannot score as zero slip.
  Report the full distribution, including any acceleration of neighbors.
- [ ] **M3 — Controls and cost.** Use the first five
  [development seeds](../analysis/issue958/development-seeds.json), density 1, 50 Myr,
  1 and 0.5 Myr steps, plates only. Preserve the per-seed area-weighted median occupied
  speed within 10% in at least four worlds. Require no new torque failures or material
  ledger regressions and no increase in the pooled 99th percentile of occupied speeds.
  Check 10 Myr at density 2 at both step sizes. Repeat generation and 2 Myr of coupled
  evolution on the first two development seeds at both step sizes. Require median
  step overhead ≤20% on a quiet host with three paired timing repeats, save growth
  ≤2%, peak RSS growth ≤10%, and identical legacy results when disabled.
- [ ] **M4 — Earthquake accounting.** Test a partial cycle, many cycles in one step,
  changing contact length, splits, merges, deletion, restart mid-cycle and zero coupling.
  Under constant prescribed loading, 1 × 1 Myr and 100 × 0.01 Myr must agree in
  completed cycles and cumulative work and moment within 10⁻⁸ relative. No radiation
  from steady creep and no duplicate event for an existing fault.
- [ ] **Acceptance only.** Freeze parameters. Run the M3 plates-only density-1 schedule
  once on the [held-out cohort](../analysis/issue958/heldout-seeds.json), requiring
  the same invariants and ordinary-speed tolerance on ≥80% of seeds. No tuning on
  this set. Recheck the four original 500 Myr histories at 1 and 0.5 Myr, reporting
  tails, total energy, land area, craton and plate histories per seed. Compare rates
  per Myr and area-time distributions, not the recurrence of a particular plate ID.

### Refinement targets

Compare predicted transform moment rates, thermal structure and spreading-rate
distributions with independent observations in matching regimes before claiming Earth
realism. Introduce thermal weakening or melt feedback only after independently checking
the thermal reservoirs, spatial support and transport. A new load law that needs a
generic speed cutoff fails the purpose of this proposal.

## Falsification criteria

- [ ] If accounting for the pressure integral, footprint and contact lifetime removes
  the excess motion, reject missing friction as the explanation for those events.
  Keep the corrected geometry and the work audit.
- [ ] If the sampled rock is separating or the loaded surfaces have no sideways
  motion, reject fault friction there. If there is no physical spreading zone,
  reject the extensional law there too.
- [ ] If increasing a candidate resistance lowers only the angular metric, moves
  the spike to a neighbor, or erases ordinary motion, reject it as a solution.
- [ ] If consistent partitions require negative heat, unobserved energy input,
  or seismic release exceeding the budget, reject that partition before exposing
  events. Revise the mechanism or retain the existing catalog.

## References

- <a id="ref-neves2003"></a> Neves, Searle & Bott (2003). Easter microplate dynamics. [JGR](https://doi.org/10.1029/2001JB000908)
- <a id="ref-geffroy2023"></a> Geffroy et al. (2023). Role of mantle drag on the tectonics of subduction zones. [Tectonics](https://doi.org/10.1029/2023TC008018)
- <a id="ref-ligi2008"></a> Ligi et al. (2008). Three-dimensional passive mantle flow beneath mid-ocean ridges. [GJI](https://doi.org/10.1111/j.1365-246X.2008.03931.x)
- <a id="ref-harper2023"></a> Harper, Luttrell & Sandwell (2023). Ridge propagation and the stability of small mid-ocean ridge offsets. [JGR](https://doi.org/10.1029/2023JB027443)
- <a id="ref-ligi2022"></a> Ligi et al. (2022). Generation and evolution of the oceanic lithosphere in the North Atlantic. [Publisher](https://doi.org/10.1007/s40766-022-00035-0)
- <a id="ref-rice2006"></a> Rice (2006). Heating and weakening of faults during earthquake slip. [JGR](https://doi.org/10.1029/2005JB004006)
- <a id="ref-boettcher2004"></a> Boettcher & Jordan (2004). Earthquake scaling relations for mid-ocean ridge transform faults. [JGR](https://doi.org/10.1029/2004JB003110)
- <a id="ref-kanamori2004"></a> Kanamori (2004). The diversity of the physics of earthquakes. [Proceedings of the Japan Academy B](https://doi.org/10.2183/pjab.80.297)
