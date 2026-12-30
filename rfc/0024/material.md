# RFC 0024 — Moving outlets and material accounting

Part of [Stages 3a and 3b](../0024-edge-river-channels.md#delivery-sequence).
Use the [water handoff](water.md) on every retry. Stage 3a carries the
imported floor under displacement, native erosion, burial and retirement.
Stage 3a preserves native gross demand. In 3a set managed X = 0.
Partitioning changes which material supplies that demand. Measure this
effect separately from persistence on a matched native-geometry arm.
Only 3b replaces native river demand with a cut on a particular edge.

## Opening geometry

Update floors **before** hierarchy construction, groundwater routing or
slope evaluation. Start from the previous physical owner stored with each
record. Track signed, applied vertical displacement U of that owner's rock
frame from each tectonic, fault, isostatic and thermal writer. Keep separate
records for both endpoints. Apply U of the old owner even if the other
bank moves differently. Re-evaluate control after each writer. At a switch
split the motion at equality, retain the common absolute floor and use the
successor's displacement only from then on. While the banks remain
equal, retain the previous material owner, advance their common motion
and [suspend managed cutting](outlets.md#g2-what-moves-a-floor). For discontinuous replacement,
invalidate if the original crossing cannot be located. Never difference
against an unset `channel_reference_elevation_m` or estimate U from the
net change of terrain.

For pure translation F_open = F_prev + U_owner. In `volcanism.py`
use the applied surface proxy lava_m = max(ΔZ, 0) on erupting cells.
For an erupting cell set F_open = F_prev + ΔZ. A uniform blanket
preserves relief, a simplification distinct from preferential sediment
infill. Intrusive uplift alone translates the frame without sealing
cover. Crustal backing already supports the rise. For ΔZ = 300 m,
ΔHc = 1,800 m and initial relief 30 m require F to rise 300 m with
relief unchanged. Lava stays crust.

Use the native seal fraction
s = clip(lava_m / `mobile_cover.VOLCANIC_SEAL_THICKNESS_M`, 0, 1)
with the existing 20 m scale. Transfer fraction s of **each** local
cover volume and its continental component into local substrate.
Reconcile those sums against the single `mobile_cover.end` call for
`volcanic_buried_m3`. Never debit twice. Test 10 m of lava over 200 m
and 5 m of cover. Require 100 m and 2.5 m sealed respectively, matching
the native area-weighted totals and tags. Test zero and full sealing.

For cap trimming use actual clipped changes and the traced material fate.
If displacement and replacement cannot be separated, retire the record
before solving. Check translation on unequal moving plates, owner swap,
an unset reference, a clipped peak and volcanic burial.

## Local material

Partition the owner's surface into disjoint footprints
and remainder. Reserve a fixed area P at creation, reducing competing new
requests proportionally to fit. Freeze it until an actual area or ownership
change. Split initial cover, substrate and their continental components by area.
Keep extensive partition shares as subsets of the parent inventories.
The background owns exactly the residual. A 3 km²
strip under 1 m of cover has only 3 million m³ available even when the
remaining 3,997 km² is still covered. Strip that stock first. At exhaustion
continue with the bedrock rate for time remaining. Verify two cuts versus
one continuous cut and reload, including a tagged cover and half the
requested substrate available.

**Unlocated work in 3a and later.** Apply a cell-wide accepted depth D
to each partition of area Pₖ, including background. Allocate at most
Pₖ D there. Strip Pₖ min(Hₖ,D) of local cover, then take the remainder
from that partition's accessible substrate. Apply strength and limits
once. Never redirect a shortfall to a covered neighbor. Reduce the
parent debit and dependent fluxes if the request cannot be met. This
rule covers basal abrasion, leveling, flattening, overflow scour,
unlocated ordinary river work, rain, weathering and seismic erosion.
Use it on ordinary R3 partitions too. Located work charges only its
own area. Total cover versus substrate removed can change relative
to a well-mixed column even when gross removal agrees.

For a 3 km² strip with 20 m of cover in an otherwise bare 4,000 km²
cell, D = 0.015 m removes 45,000 m³ of cover and 59,955,000 m³ of
background rock. The floor loses 0.015 m and retains 19.985 m of
cover. With 0.5 m of background cover and D = 0.515 m, require
0.515 m on the strip. Test each unlocated pathway independently.

**Provenance and routing.** Compute actual continental removal per
partition and process, using the local cover fraction and then native
continental-first withdrawal from that partition's substrate. Debit
each inventory before the next withdrawal. Reserve competing demands
proportionally within each remaining local stock and column limit,
splitting at exhaustion. Preserve tags on each path until actual mixing.
Replace the shared cell-wide `tag` for partitioned cells. The background
uses only its own remaining stocks and withdrawals. Combine volumes,
including their continental components, only for the column ledgers.

In 3b exclude managed river requests **before** native `strip_cover`
and `applied_scale`. Keep the center-drop cap for native work. Limit
managed cuts by connected drop, local availability and relief. Build
`water_routed_amount` from ordinary sources alone. Add P X/A to the
background river debit once in `applied_river` for accounting only.
Never subtract it again. Inject P X and its own continental load at
the downstream channel vertex. With purely continental channel cover
and oceanic uplands require 9 million m³ of managed cover removal
and 1 million m³ of background removal to deliver 9 and 0 million m³
of continental material on their respective routes. Reverse the tags,
test exhaustion and compare each output before and after reload.

Follow the accepted channel chain, including the correct settlement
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

Consolidation transfers cover and its tag into local substrate.
On overlap-preserving remap transfer shares by physical overlap, shrinking
or expanding with the intersection. Material on newly occupied area comes
from the local residual only. On owner change, deletion or uncertain
lineage return all shares to the old column before its own remap, then reserve
on the new owner from its real inventory. Never transport cover merely
because the controlling bank changes. Audit clipping, resets, splits,
merges and every other parent writer. Check 0 ≤ tagged ≤ stock per material and partition. Require exact closure
against all parent totals. Include both substrate fields in G7.

## Closing geometry

Track F in the same datum as the bank Z. Compute g as signed net applied
geomorphic column change. Measure rebound as the actual clipped elevation
change across the rock update minus g, before ice loading. Use the actual
change J of stored ice-load deflection after limits. Keep both separate
from opening displacement. Let X be the managed fluvial cut, Xᵤ the sum of other
actual withdrawals on this strip divided by P, and Y its settled thickness.
Use

    F′ = F_open + rebound + J − X − Xᵤ + Y
    d′ = Z′ − F′

After **every** writer retire the record at d′ ≤ 0. Return its remaining
cover and tag to the background partition without changing either column
total. Rebuild connectivity and settle in-transit water before continuing.
A 35 m mean loss confined to the banks eliminates a 30 m gorge. Test repeated retirement,
reload, upper depth violations from displacement and adjacent unaffected
divides. Reject or shorten managed work before it can violate a bound.

Z′ includes the full cell response once. Include basal abrasion and later ice work once in Xᵤ. Test equal vertical translation of bank and bed under ice loading and
unloading without erosion. With no rebound or uplift, Z = 150 m and F = 120 m,
5 m mean bank loss confined outside the strip leaves F = 120 m.
Uniform 5 m loss gives F = 115 m with unchanged relief. The 3 m strip cut above alone gives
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

Distinguish water leaving the lake from water that can drive the cut.
Use seconds, m³ and m³/s throughout the water solve. Let I be incoming
supply minus withdrawals **before** capacity changes. At a full outlet
let Ċ₀ be the instantaneous signed change of capacity with that outlet's
own cut frozen. Compute available throughflow first.

    Q_drive = max(0, min(I, I − Ċ₀))
    r = accepted lowering rate from Q_drive at the current slope
    Q_out = max(0, I − dC/dt) including the accepted cut

For a fixed bed apart from that outlet, dC/dt = Ċ₀ − A_wet r.
Require lowering not to increase capacity in this segment. Rebuild
on a controller change. If not full, stop cutting and spilling and
integrate free storage until contact. At I ≤ 0 no self-cut is possible.
An externally shrinking capacity can still displace water. When
I − dC/dt < 0 leave the rim and integrate the deficit. Split at zero,
exhaustion, competing outlets and changes of head. Use the actual
connected volume curve, including bed and area changes.

Only Q_drive powers this sill. Route **all** Q_out downstream, including
storage release. Report ∫√Q_out dt and ∫√Q_drive dt separately. Never
recycle the cut's own release into its instantaneous demand. In a
cascade, discharge delivered from upstream counts as incoming supply
at a distinct lower sill, even when it came from released storage.
Track its origin through settlement. Require a strictly downstream
order so none of it can power the cut that released it.
At a pooled or reversing path without a unique upstream order stop
managed cutting until the topology is resolved. This conservative
choice leaves self-accelerating breach physics outside 3b.

For a full 1,000 km² lake prescribe 1 m linear sill retreat over T
seconds with steady I ≥ 0. Require Q_out = I + 10⁹/T, one extra km³
delivered, physical work T√Q_out and potential cutting work T√I.
Use prescribed motion alone here. Separately test a free sill with
fixed coefficients r = α√Q_drive, Ċ₀ = 0. At I = 0 require r = 0.
Reduce I by 100× and require a tenfold rate decrease with caps off,
even on a 100,000 km² lake under both calibrations. Test I < 0 with
and without imposed motion. Check both schedules, a final-segment
change, downstream lag, reload and exact storage debit. Require the
free lowering rate to approach zero as supply goes to zero.

## Local solve and outer placement

Split `hydrology.compute_hydrology` into preparation and retryable
routing, called from `erosion.apply_erosion`. Preparation runs the existing
`_march_glacier` and unmanaged `breach_depressions` once. Freeze positions,
datum, climate, ice, breach results and known non-fluvial demands.
Preserve the march's cell-wide basal abrasion with native cover and
`craton_keep`. Of the ice withdrawals reserve only this abrasion before the retry
snapshot. Reserve each partition's area share under the rule above.
Test a bare strip beside deep tagged cover. Require the same imposed
abrasion, zero strip cover removal and identical totals across retries.
Exclude reservations from subsequent headroom. Distribute recorded melt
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
incision. Consume a tie event once. A tied crossing advances with
zero managed demand until an independent change breaks the tie.
Replay joined components from opening state on unexpected contact.
Use 64 restarts per component per outer interval, counting retries across
joins. Compare against full subdivision and require identical unrelated
basins when another component splits.

After subaerial erosion follow native outer placement order. Charge
the leveling grind before `flatten_removed`, both cover first. Book
received material separately. Run mass wasting, marine spread and
cap overflow once. Apply
`carry.scour_m` during `_carry_overflow` at actual placement.
Charge both late withdrawals by local area and actual available
material. Compute `carry.scour_cover_m` and tagged output from those
charges within the carry sweep before forwarding any load. Add accepted strip depths to Xᵤ at that boundary only and
include the column changes in g once. Test zero basal abrasion with positive flattening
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
