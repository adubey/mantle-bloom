# RFC 0024 — River shape, coastal sills and sediment

These experiments belong to [Lake & River](../0024-edge-river-channels.md).
Use its [controls](experiments.md#delivery-sequence),
[knobs](experiments.md#knobs-and-sensitivity) and
[physical gates](experiments.md#provisional-physical-gates).

Carry these into the tracking checklist even if a narrower MVS ships. Each uses the
same three-iteration limit, paired controls and common schedules unless specified.
Independent refinements cannot rescue a failed MVS gate.

## R1. River direction and shape

(`paths`, [#935](https://github.com/adubey/mantle-bloom/issues/935)). Repeat the four-save G0 protocol and
the two-density generated comparison. Report direction relative to local grid axes,
straight turns (<5°), longest straight distance, and staircases (opposing turns ≥20°
returning within 10°), river count, drainage area, lake area and terminal changes.
[Carried angular error](https://github.com/adubey/mantle-bloom/issues/935#issuecomment-8086068041) on 997271774 cut straight turns from 60.10% to 44.69% but raised
staircases from 10.87% to 21.39%. Terrain noise created pits. Avoid stochastic rerouting.
Try an outlet-aligned preference **among lower neighbors** only if G0 supports it.
Require ≥3 percentage points fewer straight turns with no increase in staircases in
at least three of four saves, no new loops and no loss of correct outlet identities.
Otherwise retain routing and test display-only curves with identical endpoints and fluxes.
Show map-scale corridors as well as local bends. For Earth separately score displayed
length matching mapped rivers within 64 km, unmatched drawn rivers, minor channels,
Great Lakes inflow and delivery through the St. Lawrence. Report misses explicitly.

## R2. Ocean-facing sills

(`coast`, [#835](https://github.com/adubey/mantle-bloom/issues/835)). Recover the
[controlled diagnostic](https://github.com/adubey/mantle-bloom/blob/aa362d36/analysis/issue835/README.md)
from that commit. Seed 23, eight plates, densities 2 and 4, fixed datum, exposed and
sheltered 0.5, 1 and 6 m sills, −30 and −1,500 m offshore floors. Run 100 kyr at 10
and 5 kyr. The original 1 m ablation breached at 20 kyr only while deleting rock.
At 400 m/Myr nominal wave attack, 10 kyr gives 4 m gross demand before exposure, limits,
rebound and refill. Instrument those terms, marine spread, source returns and coastal
leveling separately. Scaling removal to what was placed can leave net erosion
unchanged if rejected material previously returned to the source. Test an actual
change of destination. Keep the existing marine share of 0.5 and trace the ±45 m
coastal leveling band separately. Compute provisional `cap_room_vol` before
both marine spreading and coastal leveling, subtracting other committed
loads. Reserve in native execution order across the two passes. Recheck
the combined reservations at final cap carry and reduce source removal if
necessary. Test a shared last sink with only half the requested room.
Before lifting rock, reserve the capacity that
`erosion._spread_marine_sediment` can use on connected, lower ocean neighbors under
the existing distance and column limits. Redirect the otherwise returned share to
unused eligible capacity, respecting other donors' reservations. A −1,500 m floor
is outside the leveling band. Record which pathway can actually place rock there.
Limit removal by drop to connected water and by confirmed placement. Leave any
unplaceable share at source with provenance. Exclude returns to the sill from
net lowering. Use the same world-sea connectivity
test as eustasy. A freshwater outlet alone cannot make a marine strait.

Recover the [#813](https://github.com/adubey/mantle-bloom/issues/813) reconstruction and verify the full seed and controls against the
original capture before using the reported candidate 40746549. Rebuild through 0.6,
0.7 and at least 0.8 Myr with 100 and 10 kyr steps, terrain and climate densities 4,
fluid density 2. Follow the 276,240 km² component and both competing routes through the
next coastal pass. Report reconnection time or censoring. Accept a change only if the
exposed ≤1 m cases reconnect by the first accumulated net lowering sufficient to cross
the datum at both densities, sheltered controls do not open spuriously, and material
closes. Map barrier islands, marshes and deltas on both mature [#811](https://github.com/adubey/mantle-bloom/issues/811) saves. If the
effect requires new wave or tidal physics, retain control and propose that separately.

## R3. Sediment and valley fill

(`sediment`, [#367](https://github.com/adubey/mantle-bloom/issues/367)). The present speed test retains
15% of passing sediment at eligible nodes by default, regardless of transport capacity.
Test a rock-equivalent adaptation of SPACE
[[Shobe et al., 2017]](../0024-edge-river-channels.md#ref-shobe2017).
Both entrainment and settling act on the same physical corridor. With reach
length L (m) and effective width wₛ (m) use area Pₛ = wₛ L, intersected with
actual land. Apportion the strip by overlap across cells without duplication.
Use Pₛ for the represented area below. Cell area A converts accepted volume
to column mean only. Non-river hillslope supply enters once as Bₕ (m³/yr).

Use the same [incision calibration](outlets.md#incision-calibration)
as G2. For a 1 km ordinary corridor the local reading gives R_native,
the reference reading 62.5 R_native. In a 4,000 km² cell with a 60 km²
corridor the former preserves 1.5% of the native bare volume. The latter
preserves volume per reference length. Compare both with native demand
before cover and strength, using matched slope, discharge and channel
state. Report exposure, limits, local depth and total supply across
densities and half and double W₀. Defer R3 if the verdict changes
without independent rate evidence.

Persist an absolute corridor floor F, cover volume and continental share as ordinary reach
partitions even without a managed crossing. H is volume divided by Pₛ.
Initialize from the available parent by area. Apply the [partition
lifecycle](material.md#local-material) through overlap, remap, retirement,
new exposure and both save formats. In overlap the G2 strip owns its
own subset exclusively. Never allocate a second copy to ordinary cover.
Initialize F at the local bed once. Preserve the floor even when the
river dries. Apply measured frame displacement, rebound and local
withdrawals and deposits as in G2. Remap surviving corridors by overlap
and lineage. Retire only on physical filling or loss of the path, with
material reconciled first. Include the extra float64 per record in G7.

For corridor cover H (m), water Q (m³/yr), incoming solid load J (m³/yr)
and local bare demand R (m/yr) use

    f = exp(−H/H*)
    Eᵣ = craton_keep × R f
    Eₛ = 5 R (1 − f)
    B = Pₛ (Eᵣ + Eₛ) + Bₕ
    x = Pₛ V / Q
    outgoing = J exp(−x) + B (1 − exp(−x)) / x
    D = (J + B − outgoing) / Pₛ
    river contribution to dH/dt = D − Eₛ

For a fully shielded, uniform reach with Bₕ = 0, J = Q Eₛ/V gives
outgoing = J and D = Eₛ at any length. Use stable exponential differences.
At x = 0 pass all load. At Q = 0 suppress detachment and settle arriving
material locally. Apply the G2 cover and provenance partition to the corridor.

### One demand per half-link

Where a managed sill overlaps, split the full transport reach at the
interface. In the controlling half remove the area of the G2 strip from
ordinary detachment. Use only its accepted G2 load, injected downstream
of the sill. The ordinary width there is max(wₛ − w, 0), capped by
available land. If w ≥ wₛ no ordinary strip remains in that half.
The entire **non-owning** half uses R3. The higher controlling
bank can be downstream. Determine ownership before ordering transport.
For this approximation place the accepted sill load at the interface.
Settle incoming load over the upstream half, inject the sill load
once, then settle the combined load over the downstream half. Apply
each half's ordinary sources only there. Repeat in reverse flow with
the same physical owner, width and prescribed tagged sill debit.
The managed footprint and its debit must stay on that bank. With
distinct settling factors on each side, require the tagged fraction
at the outlet to equal exp(−x) for the new downstream half alone.

Under reference scaling allocate one potential volume per unit time
before applying strength, cover and caps. For an unclipped controlling
half let u = max(w, wₛ). Allocate fractions w/u to the managed strip
and (u − w)/u to ordinary erosion. Equivalently use W₀/u as the rate
multiplier for both strips, each with its own local bare rate. Clip
allocations to actual land area without redistributing unused demand.
A tied or inactive sill gets zero cut. Its share cannot increase the
ordinary rate. The local vertical law uses the same disjoint areas
with multiplier one.

For equal positive bare rates and no limits, w = 100 m and wₛ = 1 km
give 10% and 90% of R_native W₀ L/2. At w = 1 and 2 km require 100%
and 0% with the same total. Test both sides of equality, partial land
and an inactive managed strip. Integrate settling over the wetted corridor of each part
once, including the managed area if wet. Allocate its actual deposition
to G2 infill once. The two half-lengths sum to L. Keep a fixture with
labeled sill load, no duplicate upstream settling and the same total
area under segmentation.

### Settling and remaining relief

Using A V / Q in the old well-mixed proposal gives about 11%, 51% and 77%
retention for 4,000 km², V = 1 m/yr and Q = 1,000, 120 and 38 m³/s respectively.
Halving grid spacing quarters A and only doubles the reach count. The new
exponent adds over physical distance. Start with H* = 1 m, wₛ = 1 km and
V = 8 m/yr multiplied by the nonnegative `river_deposition_multiplier`.
These effective floodplain choices give roughly 1.5%, 12% and 33% retention
of upstream load over 60 km at those flows. They do not measure grain fall
speed or the gorge width. Report the distribution weighted by transported
mass and by reach at both densities before tuning.

Convert each accepted corridor depth to mean thickness by Pₛ/A.
Co-solve cover and its continental component by implicit midpoint in
downstream order. Re-evaluate exposure, entrainment and deposition at
the midpoint, splitting at stock exhaustion. Compare one step to two
half steps and halve until flux and cover agree within 0.1% (1 mm
height floor). Include 5 R Δt ≫ H* and smooth shielding through H*.
On failed convergence reject the trial and retain native transport.
Use the same transfer fractions for each provenance class, mixing cover by
available volume and preserving substrate origin. Include other cover inputs,
consolidation, glacial stripping, rain and seismic demand in the same update.
Scale competing withdrawals to available stock, split at exhaustion and bound
gross removal by accessible material. On ordinary reaches compute slope
and remaining drop to the next resolved bed or higher receiving head
b from the evolving F. Bound local net lowering (Eᵣ + Eₛ − D)Δt by
max(0, F − b). Update F by that actual lowering and the separate frame
terms. Never reset F to the cell mean on a new call. Apply
`drop_to_lowest_neighbor_m` only as an additional cell-mean stability
limit on total mean removal after area conversion. At either limit
re-solve placement, exposure and downstream load for the remaining time.

Prescribe a constant uncapped 25,000 m/Myr request, 100 m initial
drop, Pₛ/A = 0.015 and no deposition, uplift or rebound. In 100 kyr
and 10 × 10 kyr exhaust exactly 100 m of relief once, removing 1.5 m
of column mean. Require zero subsequent lowering against the same
base, including after reload. Repeat with evolving slope versus a
refined reference. Keep 0 ≤ continental cover ≤ H at every substep. Retain lake capture
and marine spread. Define `is_river_depositing` for geology by positive net
aggradation D > Eᵣ + Eₛ on river-sized reaches. Require no riparian boost on
a bare incising canyon with zero upstream or lateral supply.

Test bare detachment under both readings before deposition, shielded
bed, rising load through zero net deposition and tagged stock exhaustion. On real
two-dimensional meshes at densities 2 and 4 (cell area growing with the
square of spacing) trace the same corridor and split the same length with identical Q, initial cover mass,
upstream load and total uniformly distributed local sources. Require analytic
fixed-source outlet flux and the equilibrium J above to rounding on
unclipped straight fixtures. On the spherical meshes require ≤1% difference
in equilibrium outlet flux and total local supply at fixed slope and discharge.
Include a partial-cell edge and a tributary. Compare corridor depths separately
from grid means. For uniform evolving fixtures compare cover, bed change
and cumulative outlet flux with a refined solve, 1 Myr versus 10 × 100 kyr
and both densities within 1% (1 mm height floor). For varying H(s) with
x near one, compare each grid against temporal refinement of its own
resolved profile to the same tolerance. Report spatial error against a
common high-resolution solution and differences between densities separately.
Require G1–G2, paired land area,
crust, mantle, cover and pathway totals and incremental runtime ≤ one measured
downstream sweep. Otherwise retain current transport. Consider abrasion by
moving grains separately only if the measured response warrants it.
