# RFC 0024 — Moving outlets and material accounting

Part of [Stages 3a and 3b](../0024-edge-river-channels.md#delivery-sequence).
Use the [water handoff](water.md) on every retry. Stage 3a carries the
imported floor under displacement, native erosion, burial and retirement.
It changes no native detachment law. In 3a set managed X = 0, preserve
native sediment sources and apply native bank lowering through Z. Only
3b replaces a native river debit with a cut on a particular edge.

## Opening geometry

Update floors **before** hierarchy construction, groundwater routing or
slope evaluation. Start from the previous physical owner stored with each
record. Track signed, applied vertical displacement U of that owner's rock
frame from each tectonic, fault, isostatic and thermal writer. Keep separate
records for both endpoints. Apply U of the old owner even if the other
bank moves differently. Re-evaluate control after each writer. At a switch
split the motion at equality, retain the common absolute floor and use the
successor's displacement only from then on. For discontinuous replacement,
invalidate if the original crossing cannot be located. Never difference
against an unset `channel_reference_elevation_m` or estimate U from the
net change of terrain.

For pure translation F_open = F_prev + U_owner. In `volcanism.py`
use the applied surface proxy lava_m = max(ΔZ, 0) on erupting cells.
Assume uniform lava cover. Move F by U + lava_m with U = ΔZ − lava_m.
Intrusive-only motion has lava_m = 0 and U = ΔZ. The crustal backing
ΔHc already supports the rise. Never subtract it as surface thickness.
For ΔZ = 300 m, ΔHc = 1,800 m and initial relief 30 m require F to rise
300 m with relief unchanged. Lava stays crust. Reconcile the actual
`mobile_cover.end` volcanic burial debit once across partitions in
proportion to available cover, carrying continental shares. Test a
partly sealed strip and an intrusive-only uplift separately.
For cap trimming use actual clipped changes and the traced material fate.
If displacement and replacement cannot be separated, retire the record
before solving. Check translation on unequal moving plates, owner swap,
an unset reference, a clipped peak and volcanic burial.

## Local material

Partition the owner's surface into disjoint footprints
and remainder. Reserve a fixed area P at creation, reducing competing new
requests proportionally to fit. Freeze it until an actual area or ownership
change. Split initial cover and continental cover by area. Store each
footprint's area, remaining cover volume and continental share as subsets
of the owner's stocks. The background owns exactly the residual. A 3 km²
strip under 1 m of cover has only 3 million m³ available even when the
remaining 3,997 km² is still covered. Strip that stock first. At exhaustion
continue with the bedrock rate for time remaining. Verify two cuts versus
one continuous cut and reload, including a tagged cover and half the
requested substrate available.

In 3b only, before common cell-wide `strip_cover` and `applied_scale`, exclude managed
river demand from native requests. Apply the center drop limit only to
native processes. Bound managed requests by connected drop, local material
and relief. Share remaining column headroom after glacier reservations
across all competing requests proportionally. Split at exhaustion and
recompute accepted amounts before posting. Debit the accepted river
volume once as P X/A in `applied_river`. Subtract the managed share from
the native `water_routed_amount` array before surface routing. Inject that
volume and its tag at the downstream channel vertex of the controlling
edge. Follow the accepted channel chain, including the correct settlement
and loss-of-flow endpoint, to a receiving pool, deposit or ocean mouth.
Never send channel load along a reverse surface receiver. In the 0 → 1 →
2 → 3 → sea fixture, retain native runoff and its load from 1 → 0. A
labeled channel load leaving 1 must go to 2 and reach 3 or a recorded
deposit. Require zero return to 0. Test capture enabled and disabled.
Respect lake capture. Count it once in column removal. Exclude the managed
share from cell-wide `carved_m` growth and legacy passage discounts, even
after retirement. In 3b disable duplicate notch writes and the surge
on the managed path, as tested in 1c. A flat pit
with a lower connected bed must still admit a managed cut. Test no discount
on an untouched divide at matched means through incision and reload.

Uniform thinning, other withdrawals and consolidation draw proportionally
from the available stocks of each class. Spatially located removals draw
from the affected partition only. Carry tags with actual withdrawals.
On overlap-preserving remap transfer shares by physical overlap, shrinking
or expanding with the intersection. Cover on newly occupied area comes
from the local residual only. On owner change, deletion or uncertain
lineage return shares to the old column before its own remap, then reserve
on the new owner from its real inventory. Never transport cover merely
because the controlling bank changes. Audit clipping, resets, splits,
merges and every other parent writer. Check 0 ≤ tagged ≤ cover per
partition and exact reconciliation with both parent totals.

## Closing geometry

Track F in the same datum as the bank Z. Compute g as signed net applied
geomorphic column change. Measure rebound as the actual clipped elevation
change across the rock update minus g, before ice loading. Use the actual
change J of stored ice-load deflection after limits. Keep both separate
from opening displacement. With X the local fluvial cut, Xᵢ independently
booked local basal abrasion, flattening and overflow scour, and Y local settled thickness, use

    F′ = F_open + rebound + J − X − Xᵢ + Y
    d′ = Z′ − F′

After **every** writer retire the record at d′ ≤ 0. Return its remaining
cover and tag to the background partition without changing either column
total. Rebuild connectivity and settle in-transit water before continuing.
A dry 35 m bank loss eliminates a 30 m gorge. Test repeated retirement,
reload, upper depth violations from displacement and adjacent unaffected
divides. Reject or shorten managed work before it can violate a bound.

Z′ includes the full cell response once. Use the reserved glacier withdrawal below for Xᵢ. Test equal vertical translation of bank and bed under ice loading and
unloading without erosion. With no rebound or uplift, Z = 150 m and F = 120 m,
dry bank loss of 5 m leaves F = 120 m. The 3 m strip cut above alone gives
Z′ = 149.99775 m and F′ = 117 m. Require X ≤ 10 m for b = 110 m.
With only 1 m of headroom at d = 1,999 m and P < A require X ≤ 1/(1 − P/A)
metres even with ample drop. Shorten requests before committing. Reject
imports outside 0 < d ≤ 2,000 m. Never lift a pre-existing drowned bed to b.

Use only final placement after redirection, including settled lake silt once.
A uniform blanket raises bank and floor equally. Instead allocate local
waterborne and lake deposits first to active depressions, leveling the
lowest strips first with ties shared by area. Add each allocation to local
cover with its actual tag. The area mean already rises by deposited volume/A.
For one strip of area P < A, a deposit V wholly on it reduces relief by
V(1/P − 1/A). A 30 m depression in the example closes at about 90.07 million m³
of settled material. Solve to
d′ = 0 with the moving mean and competing strips, retire filled records
and distribute excess uniformly. A strip spanning the whole column cannot
represent subcell relief. Use native column updates there. Test mixed silt,
redirected loads, uniform deposition and actual retirement. Retire invalid
records under motion without inventing a transfer.

## Water released by cutting

While full, a lake with time-dependent
capacity C(t) spills at net supply minus dC/dt. At negative surplus stop
spilling and integrate free volume. Recompute C from connected hypsometry
including changing bed and area. Solve Q, work, cut and capacity together
on private copies with time refinement. Use the first continuous physical
solution from zero incremental cut. Treat ambiguous or nonconvergent
feedback as an exhausted solve. Debit declining storage during the segment,
including the final one. Never queue it as a cap flush. For a full 1,000 km²
lake with fixed area and bed, prescribe 1 m linear sill retreat over T
seconds. At constant net supply I require discharge I + 10⁹/T m³/s, extra
delivery of 1 km³ at the sill and work T√(I + 10⁹/T). Check both schedules,
including a change ending exactly at the outer boundary and a downstream
reach with finite travel time. If W uses seconds, convert the elapsed
factor to Myr once before evaluating the erosion coefficient.

## Local solve and outer placement

Split `hydrology.compute_hydrology` into preparation and retryable
routing, called from `erosion.apply_erosion`. Preparation runs the existing
`_march_glacier` and unmanaged `breach_depressions` once. Freeze positions,
datum, climate, ice, breach results and known non-fluvial demands.
Preserve the march's cell-wide basal abrasion with native cover and
`craton_keep`. Of the ice withdrawals reserve only this abrasion before the retry
snapshot. Divide cover debit in proportion to each partition's available
cover, substrate by area within available headroom. For each strip use
its actual reserved volume divided by P for the first term of Xᵢ. This is an unlocated
cell-wide process. Never presume ice traversed a bare strip first.
Check a bare strip beside deep tagged cover against the same cell mean
without strips. Require unchanged glacier work, zero strip cover debit
and identical totals across retries. Exclude reservations from subsequent
headroom. Distribute recorded melt
and abrasion by event overlap, or uniformly by elapsed time for step totals.
Do not rerun a duration-thresholded breach on shorter trials. Keep global
marine spread, leveling and mass wasting outside the retry loop.
Apply final withdrawals against remaining stocks and return deposits
at the outer boundary, reconciling capacity and storage before commit.

Solve only connected components affected by active releases. Join components
that share water, material or placement capacity before solving. From a
private snapshot bracket changes of owner, binding limit, cover exhaustion,
spill, adjacency or competing outlet. Integrate smooth head changes within
the segment. Re-solve only affected lakes, reaches, local placement and
incision. Replay joined components from opening state on unexpected contact.
Use 64 restarts per component per outer interval, counting retries across
joins. Compare against full subdivision and require identical unrelated
basins when another component splits.

After subaerial erosion follow native outer placement order. Charge
the leveling grind before `flatten_removed`, both cover first. Book
received material separately. Run mass wasting, marine spread and
cap overflow once. Apply
`carry.scour_m` only when `_carry_overflow` has resolved placement.
Charge both late withdrawals to the current partitions with their
actual cover and substrate tags. Add each strip's accepted volumes
divided by P to Xᵢ at that boundary only. Include their net column
changes in g once. Test zero basal abrasion with positive flattening
and late scour, and the converse, through retries and reload. Reconcile each provisional deposit with
its final destination, including silt, so only the difference updates an
already charged strip. Rebuild all affected capacities. Treat a discrete
closing reduction as displacement at the boundary, separate from the
continuous capacity release above. Move excess once to the first connected
reach as opening stock for the next interval, to an adjacent pool, to
a named ocean cell or to the retained local inventory. Process direct
pool cascades in topological order until capacity holds. No elapsed time
means no new work, sediment demand or second silt credit. Persist boundary
stocks before a save. If a late change invalidates an assumed continuous
cut, reject the trial and use the fixed-geometry fallback from opening
state. Require a final-segment deposit and forced redirection fixture to
close with and without reload. Commit erosion once.
Repeat zero-time reconciliation for later changes through the final
column clamps, then follow the [sea-level sequence](water.md#sea-level-and-step-order).
