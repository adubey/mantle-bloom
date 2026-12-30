# RFC 0024 — Provisional outlet experiments

Stages 2–4 are outside the [current decision](../0024-edge-river-channels.md).
The [sequence](experiments.md#delivery-sequence) and
[physical gates](experiments.md#provisional-physical-gates)
apply only after the relevant owner decision.

**C** gives a shared boundary its own crossing floor. **D** lowers
the passage through a whole cell. [Stage 2](#stage-2-fixed-outlets)
compares them on fixed terrain. [Stage 3](#stage-3-moving-outlets)
asks whether an outlet survives motion and can erode without losing
rock. [Stage 4](#stage-4-generated-planets) tests generated planets.

## Stage 2. Fixed outlets

### One outlet and a connected path

All elevations are metres in the terrain datum. For a mutual neighbor pair use
B = max(pᵢ,pⱼ) from native passages, then min(B,F) for an accepted crossing F,
then the maximum with any glacier surface on either side. Use sea level as a
separate boundary head in the same datum. Never add a sea-level shift to F.
Require finite heights and membership in **both** directed neighbor lists for
a new cut. Fill both array entries identically, including padded duplicates.
Retain native treatment on one-sided links and report the lost opportunities.
For example, passages 140 and 150 m, floor 120 m and ice surface 165 m give
a pass of 165 m. Retreat restores 120 m. At a sea head of 125 m the outlet
still needs at least 125 m of upstream head for seaward flow.
For D lower each mapped node passage once, then take the higher adjacent
passage. Test every incident side against the same connectivity constraints as C.

**Which sill controls?** A connected line alone is insufficient. From the wet
source to a receiving pool or the sea, minimize the **maximum** encountered pass
over admissible paths. Include the receiving head for flow direction. Use a
priority flood from actual inlet or pool seeds with search cost
max(cost so far, next pass), keeping predecessor edges and a stable key tie-break.
Do this before collapsing downhill catchments. The current Rust hierarchy
unions each catchment first and then looks only at its boundary. For affected
components replace that shortcut with a pass-ordered flood across interior
edges too. Merge only inundated components that connect at that height, and
retain the actual limiting edge even when it lies inside an old catchment.
If a candidate cannot supply such a route, reject that cut and recompute.
Recheck after infill, motion, ice change or a change in receiving head.
The ordinary receiver graph still descends strictly as in [#1265](https://github.com/adubey/mantle-bloom/issues/1265).
Only a lake transfer can reverse over a symmetric pass, and only from higher
water head to lower. At equality pool connected bodies or stop transfer.
Verify acyclicity after collapsing pools and adding spills, before accumulation.
Reject cyclic proposals even when a control fallback succeeds.

**One storage hierarchy.** Retain the native downhill roots as catchment
labels and potential pool seeds. Sort interior and boundary passes together
in a separate connectivity sweep. A transit vertex adds a connection, never
a leaf just because it is visited. Create storage leaves only for actual
depressions with positive connected capacity. Attach ordinary uphill
members to their seed with the minimum access level required to wet them.
At each wet union create a parent at the connecting height. Set child
`max_depth` and parent `min_depth` to that height in the common datum.
Use the leaf floor for leaf `min_depth`, the limiting exit for an open
root and no maximum for a closed root. Cache limiting edges separately
from outlet targets. Never duplicate shared member area.

**Storage behind an access pass.** Keep the entire native hypsometry
D(h), w(h) of every cell. Treat low ground isolated below its minimum
access level a as a separate potential pool until inundation connects
it. Use the same pass-ordered flood to group connected low cells below
a. A downhill escape below a drains a pocket first. Create a storage
child only for strictly positive trapped capacity below the lowest
actual exit. On a simple slope with no trapped pocket retain ordinary
runoff and admit each area once its local floor is wetted. Never give
a zero-capacity transit vertex a standing lake.

For a depression behind a, maintain its own head and extensive water.
At contact, hold the sending pool at a while its surplus fills that
child from its own level to a, accounting for child losses and any
lower exit. The deficit is the sum of area × D(a) less water already
present, never an instantaneous addition. Merge only when both sides
have reached the saddle. Where multiple pockets meet at one level
split excess by remaining connected capacity, re-evaluating at each
event. On drawdown split at the saddle using each child's actual
storage there. Share no cell between active children. Preserve it
through later isolation, remap and reload. No lower exit may bypass
the connected-path test. This replaces the single-level approximation
during filling. Each active body still has one water level.

For a 140 ±20 m cell behind a 130 m pass with no lower exit, storage
at contact needs 1.25 m mean depth if initially dry. With half that
input the source stays at 130 m and the child is below it. Once
merged, require 2.8125 m mean depth and 37.5% wet at 135 m, 20 m and
100% at 160 m, and 30 m and 100% at 170 m. Repeat with a = 170 m.
The cell then needs 30 m to connect and remains fully wet above a.
Check volume, losses and head through filling, reversal and reload,
including a previously wet child. No permanently excluded area.

Use one active-body/level map and the **native** depth and wet-area
curves on all paths. Keep the previous accepted geometry and ownership
for lagged reads. Reconstruct from conserved depths before changing
geometry. At zero depth do not infer a wet head from an inverse.
Use the body's solved level where active. Audit the following callers.

- In `lakes.py` cover `_active_bodies`, `governing_bodies`, capacity,
  `_sink_water_surface`, `_loss_by_node`, `lake_evaporation_m3_per_yr`,
  `_water_balance`, `CellHypsometry.wet_area` and the final
  `current_water_elevation` and silt wet fractions in
  `solve_lakes_prognostic`. Exercise the Rust hierarchy and loss path.
- In `hydrology.py` cover `_lagged_lake_wet_fraction` before precipitation
  partition, `_lake_water_surface_temperature_c` and `lake_surface_offset`
  in `compute_hydrology`. Preserve the opening partition through retries.
  Compare every `level_from_depth` and `wet_fraction` call with the
  independent pocket fixture, including both sides of a merge.

For flat cells split at their actual bed, not the access pass. Pass
the [pinned-level rule](experiments.md#provisional-experiments)
to the loss allocator. With losses 2 and 6 m³/s on either side and
supply 3 m³/s require one quarter of the incremental flux and no
storage jump. Enter from both sides and leave with supply 1 or 7.
Check node and total losses in split calls and after reload.

Keep `root.members` equal to the union of complete downhill catchments,
including transit cells. For groundwater set `root.outlet_target_idx`
to the first external node on the escape path whose downhill flow
cannot return. Preserve chained bypass, the `reach_km` limit and local
retention on closed roots. Keep the hydraulic edge and route separate.
Pass the same forest to `_acyclic_spill_outlets`, the temperature solver
and `groundwater_emergence`. Test a monotone slope without singleton
lakes, nested pits and both sides of a groundwater divide against the
independent oracle.

For centers 100, 140, 180, 150 m, then ocean, with passes 130, 125, 110,
105 m, prescribe 2 → 1 → 0 and 3 → sea on the surface. Members {0,1,2}
bypass to 3 absent a distance limit. The 110 m boundary cannot drain the
source at 110 m. Require 130 m and attribute work to 0 → 1. Raise the
second pass to 135 m and require control to switch to 1 → 2 with
unchanged groundwater target.

**How water traverses the path.** Keep `downhill_target` for hillslope
catchment assignment. Materialize a separate directed chain of reach
records for each active spill path. Never write the first hop alone into
the ordinary receiver array. In the example route overflow through
0 → 1 → 2 → 3 → sea, even where surface runoff drains 1 → 0. Each channel
record has its own share of storage and timed flow. At a dry intermediate
cell leave local rain and hillslope tributaries on native slopes. Only an
explicitly connected channel tributary joins the chain. Stop the chain at the first
wet interface connected to a receiving pool. Credit that pool and
re-evaluate its exit. This takes precedence over the [1 m reach cutoff](water.md#changes-of-owner).
Test 100 m³ arriving at a 0.5 m wet cell with a valid downhill target.
With a connected pool require one lake receipt and no onward reach
input. Isolate the puddle and require the opposite. Do not issue
an ordinary outflow for the same lake volume. Validate the combined graph
using distinct channel and surface vertices. Test a local tracer returning
to 0, a channel tracer reaching the sea, transit losses, work at 1 and 2,
and absence of a two-node loop. On deactivation drain residual in-transit
stock on the retained chain. If severed, hand it to the local water ledger
once with its loss share and no artificial work. Include these records in
remaps, reload and the stock audit.

Replace the drawn hop on managed paths with the verified chain.
Invalidate `_spill_path_cache` on any geometry or route change. Keep
`_spill_path` and `_spill_path_ceiling` for legacy display only.
Share pass heights and the reconstructed
path with the hierarchy, inspectors, spill search, generation fill, breach
search and optional rerouting. Keep the climb search for estimating rock
cost separate from hydraulic reachability. On a verified route charge only
remaining positive climb above entry height. A fully open path costs no cut.

**Capacity.** At the controlling level h integrate area × mean depth from
`CellHypsometry` over connected members, excluding glacier-covered storage.
For new cuts replace the floor test (`max_depth ≤ floor_elevation + 10⁻⁹ m`, where the leaf floor
is the minimum member elevation) in `_mark_floor_drains`
and supply routing. Bypass a pit only when connected storage at h is zero
to volume tolerance. A proposed lower drain needs the same connected-path
proof and a new capacity calculation. At center 100 m with ±20 m relief,
h = 100 m still holds 5 m mean depth at 50% wet area. Test h = 99.99, 100
and 100.01 m against the storage curve. Release only opening excess above
capacity. Later runoff must fill any remaining space before it can spill.

When two rivers cross a cell without joining, require evidence of a connected
path from each entry to its own exit. Probe a sparse list of paired ports as
in Earth v2 only if neither simple option preserves those paths. Conserve
each upstream stream's destination and assign local runoff once. Contract
only paths without intervening storage or branches. If the native graph
would have to mix distinct streams, disable those imports pending a separate
decision. A display projection cannot decide physical connectivity.

## Stage 3. Moving outlets

**3a** preserves geometry through motion and burial. Test that benefit
alone. **3b** adds incision only when [G0 estimates enough power](diagnosis.md#power-screen)
and the budget and erosion-forcing decisions have passed.

### G2. What moves a floor

**Path and owner.** The native route can jump from a sink straight to
`outlet_target_idx`. Its flow at `outlet_node_idx` can omit the spill. Use
G1's independently verified physical volume on the actual controlling edge, including physical
lake-to-lake spills. Exclude bookkeeping merges, mask transfers, cap dumps
and flushes from incision. A transfer into another lake earns no second
river input. Follow downstream reaches only where they actually carry water.

For C store the absolute floor F, with one controlling bank per crossing.
For D store one absolute bed per affected node and select the higher
effective passage on the controlling pair. A native side that controls a
mapped edge must acquire its own record before earning any new relief. Use the higher
reference bank for C or higher effective passage for D. Lock that
owner while the ordering is strict. Read cover, strength, available
rock and local deposition there.

**At equal heights suspend managed cutting on that crossing.** Keep
the previous material owner for bookkeeping. For a new record use
stable key order only to initialize ownership. Bracket the first tie,
accept the cut up to that instant and advance water and other writers
with zero managed demand. Resume only when independent motion or
deposition establishes a unique controller. Treat overlapping numerical
height bounds as a tie. Never retry the same zero-duration switch.
Report lost opportunity and excluded volume of flow in G2.

Test C with two 150 m banks, F = 120 m and P/A = 0.00075. Lowering
one bank by 0.00075 X would immediately hand control to the other.
Test D with two 120 m passages where a unilateral cut leaves the
maximum unchanged. Under positive flow require zero managed cut,
normal water delivery and forward progress for both. Repeat with key
permutation, reload, a tie reached mid-step and later independent uplift.

Never charge both endpoints or
give several edges the same `applied_river`. Aggregate flows sharing a physical
cut before computing demand. If distinct cuts compete in one column, scale
requests together by the remaining volume and preserve each accepted share.

### Incision calibration

Use `stream_power_demand_m` at [Q_drive](material.md#water-released-by-cutting) for managed sills and actual Q for ordinary reaches to define the native bare
rate R_native. Test two interpretations consistently on G2 and
[R3](refinements.md#r3-sediment-and-valley-fill) before caps.

- Local vertical rate R = R_native.
- Reference volume per unit length R = R_native W₀/w with W₀ = 62.5 km
  (reference area divided by reference length) and w the active strip
  width, wₛ on ordinary sediment corridors. Never use actual cell area
  to amplify the rate. An unclipped half-link then removes R_native W₀ L/2
  per unit time, regardless of width. This assumes one active strip.
  With R3 [share that volume](refinements.md#one-demand-per-half-link)
  across the managed and ordinary parts.

Use the [power screen](diagnosis.md#power-screen) to resolve the
choice. Report both depths and volumes. For slope use max(0, F − b)/ℓ,
where b is the higher of connected downstream bed and receiving water
head including sea level. Measure ℓ along the path between those two
elevation samples. To a receiving center use half the center link L
from C's interface and the full L from D's upstream center. Test equal
physical gradients and sensitivity to mapped versus approximate distances.
Require positive hydraulic drop and throughflow.
Exclude drowned and glacier-covered beds. Apply local cover erodibility,
substrate strength and channel boost once. Use current local relief d for
managed depth and boost. Use the existing width history for display and
the existing native depth for ordinary paths. Keep the 5 m preference on
native routing only. Never convert a mean thickness back into extra power.

At fixed Q, strength, exposure, boost and base, write the resulting rate
as K(F − b)/ℓ with K in m/Myr. Over Δ Myr integrate the head exactly.

    X = (F − b) × (1 − exp(−K Δ/ℓ))
    P = min(available land area, w L/2)
    removed volume = P X
    mean column debit = P X/A

A is column area. With varying inputs integrate the changing rate and
split at binding limits. Test a full versus partitioned e-folding time
(63.21% of initial drop) and convergence to this solution for frozen
coefficients. Compare instantaneous rates on the same physical slope
across densities. Compare integrated cuts on the same physical reach
partition with the downstream head profile held consistent. Comparing
isolated steps with different base distances would change the physics.

The strip represents only the half of a center-to-center link on the
controlling bank, from the owner's center to the shared interface. The
non-owning half has no second sill debit. Flow can reverse without
transferring ownership. This symmetric half-length is a
geometric approximation. Compare against mapped interface distances and
a full-length sensitivity case. R3 covers the full reach for transport.

Use a fixed 100 m active strip initially, independent of mesh and elapsed
time. The model's `channel_width` integrates growth over geological history
and has no established mapping to the instantaneous area being excavated.
Fixing the strip isolates that assumption. Test 50 and 200 m without tuning.
At A = 4,000 km² and L = 60 km, P = 3 km². A 3 m cut removes 9 million
m³ or 2.25 mm of cell mean. Doubling w doubles the uncapped local-law debit.
For a solitary strip under reference scaling it halves the cut at fixed initial slope for an
infinitesimal interval. If G3 or G4 changes verdict, report width dependence and
defer rollout. Reject the former A/P amplification of vertical rate.

Test two adjacent notches with equal bed and receiving head F = b.
Require zero cut there even with flow. Lower the terminal head, make
the receiving sill limiting and require work only on that downstream
drop. Once it falls below the upstream sill, recompute both slopes,
ownership and flow at the switch. Match each new debit to its own bank,
including the half-link and full-link cases. A closing global ledger
alone cannot detect a swap.

The [material contract](material.md) specifies opening translation
before the water solve, half-reach cover and tag ownership, settlement,
ice reservations, coupled capacity changes and local retries. Channel
sediment follows the same directed vertices as its water, even when
native surface flow points back to the source.

### Crossing identity and motion

Store a new sparse world table keyed by both ordered (int64 plate ID, int64
cell key) endpoints, with float64 floor, int32 path ID and direction hint.
D uses a single endpoint. Missing records convey absence. Resolve in batches
against sorted plate keys and check mutual adjacency each rebuild. A lattice
address can be reused. Remove incident entries **before** deletion or key reuse
through a common topology hook, including later growth in the same step.

- Translate both ends only for explicit one-to-one split mappings. Refinement
  retains a link only if the stored path uniquely identifies the crossing
  children. Without that information invalidate. On coarsening drop internal
  links, ambiguous continuations and conflicting duplicates.
- `quad_merge.merge` remaps many-to-many. Invalidate all links touching
  absorbed cells and altered survivor cells. Never infer a successor by
  averaging keys or taking the deepest donor. Recompute from surviving evidence.
- In `_open_rift` invalidate inserted and reworked cells, including
  stretch donors with unchanged keys, before any replacement or thinning.
  Return partitions to their parents before remapping inventories.
- Invalidate on retreat, interior carving, defragmentation, removal and any
  source or receiver affected by fault shear, even when keys are unchanged.
  New crust starts empty. Preserve water and tracer inventories using their
  own remappers. Test delete/recreate at the same key in a single call.

Log each reason. Rebuilt records start a new cohort and cannot rescue a
lost original. Include the loss of mutual adjacency and invalidation cost
in performance and survival measurements.

## Stage 4. Generated planets

### G3–G4. Where generated channels come from

Use paired draws and actual controlling edges. The historical 0.07 m/Myr
was a lowest-rim proxy. If interpreted as local vertical lowering, the new
3 km² strip on a 4,000 km² column implies 0.0000525 m/Myr cell mean.
The reference-volume reading gives 43.75 m/Myr locally at w = 100 m,
or 0.0328125 m/Myr mean. Concentrating an entire cell's removal here
would give 93 m/Myr locally. Reject that grid-dependent conversion.
A 300 m/Myr local ceiling corresponds
to 0.225 m/Myr mean. Report both units. A ceiling cannot supply missing
power. If measured demand is too small, accept the negative result.

1. **Persistence (G3 control experiment).** Carry verified existing notches
   forward without extra work. Record how often they reach a controlling rim
   and compare with shipped fill and native geometry under the same passing
   water and surge settings in both arms. Also report the unmodified upstream
   baseline separately. Hold all earlier-stage choices fixed in comparisons.
2. **Gradual incision (G4a).** First use the G2 slope along the connected
   outlet and its volume-limited stream power. Compare against the same
   geometry with the old slope. In a second arm apply the inherited carve
   rates only as an additional ceiling on that power-limited cut. Spend time
   first on remaining loose cover, then on bedrock according to strength.
   Allow incremental cuts even when the whole route fails the old single-step
   cost test, only while the controlling sill spills. Never bank unused time.
   A sustained 300 m/Myr ceiling permits at most 3 m in 10 kyr and 30 m in
   100 kyr given sufficient water power and material. A dry interval permits
   zero. Verify weaker flow cuts less with caps inactive. Stop each trial at
   the next change of controlling pass. Repeated lowering cannot bypass G2.
3. **Initial channels (G4b).** Add a pre-fill pass to the selected gradual
   arm. Use 1 Myr of synthetic history as an upper bound. On a positive
   full-lake balance, use only estimated surplus at the actual connected
   outlet. Require a continuous path to a lower receiver. Apply G2's volume
   and placement rules to the initial columns before seeding the baseline.
   Recompute fill, relief and routes. Report initial rock transfers and new
   initial fill separately. No water or elapsed world age carries over from
   this construction. Retain ordinary fill where no route is verified.

**Same land within each pair.** Use the last 100 kyr of each schedule.
Select the control footprint of lake bodies with actual hydraulic sill
transfer in that window, excluding cap, orphan and bookkeeping events.
Project both arms to the same equal-area grid using area overlaps and
matched physical coordinates at 1 Myr. Weight each cell by wet fraction
including lake ice and excluding ocean. Also track converted land separately
so drowning cannot score as drainage. On that footprint let C and T be
control and trial wet area at the endpoint, counting newly drowned former
wet land as still wet. Outside it let P be the integral of positive local
trial-minus-control wet area. To prevent apparent gains from water hidden
in the retained inventory, mark cells owning new retained surplus as fully
wet until that surplus is resolved. The net reduction is (C − T − P)/C. Zero C
is inconclusive. Freeze the footprint separately for each schedule, report
its overlap and repeat on the intersection for sensitivity. Report totals,
water-equivalent volume, size, aridity, destinations and new wet area for
all basins. Do not equate spilling with being spurious.
