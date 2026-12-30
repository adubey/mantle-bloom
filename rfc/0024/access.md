# RFC 0024 — Phase 2A draft for a separate decision

**Outside Phase 1.** This proposal needs the [native log](reporting.md)
and parity checks. It does not depend on completing the startup
investigation. The pilot, scorer and cohort runs require new approval
and a separate cost estimate.

### When averaging creates a spill

Supply 100 m³ uniformly over one residence time to two empty,
lossless reaches in series, each with the same fixed residence
time. Disable initialization. The receiving lake has 12 m³ free.

| Calculation | Reaches lake by the end | Lake spill |
|---|---:|---:|
| One native sweep with the first release averaged over the step | 100/e² ≈ 13.5335 m³ | 1.5335 m³ |
| Continuous flow through both reservoirs | 100(3/e − 1) ≈ 10.3638 m³ | 0 m³ |
| Ten equal native substeps carrying both stocks forward | 10.3945 m³ | 0 m³ |

The Phase 1 log should retain the one-step posting if captured. The expected native
spill equals the observed spill. A clear outlet establishes only
**access given the imposed native settlement volumes and opening
state**. Mark the 1.5335 m³ unsupported by continuous input in this
fixture. Do not award physical delivery, arrival or work on the
strength of the access test. Without independent time-resolved
supply bounds leave actual delivery unresolved, even in one step.

Throughout this draft *verified* means **verified access under those
inputs**. *Blocked* means impossible even with those inputs.
Phase 2B tests the supply assumption independently.

### Access pilot

Start with the fixtures and the first 10 and 100 kyr calls on the
[Phase 1 generated world](reporting.md#schedules-and-cohorts). First
measure the shares of handoff volume and sending basins with floor
bypasses. Separate ordinary runoff from stored lake releases.
Report ranges for retention and loss, uncertain phase, path ambiguity
and unassignable senders. Report the best achievable coverage by
volume and by basin even if every other check passed.

Time independent route reconstruction, path searches and joint
allocation bounds separately from replay. Measure RAM, scratch,
slices and calls. Price both schedules and a fresh validation cohort.
If the pilot suggests structural gaps, revise the measurement or
limit the claim before requesting any further run. Publish proposed
floors for volume and basin count separately. Freeze these, the
cost ceiling and untouched test seeds by owner decision **after**
the pilot and before scoring. Pilot data never count as validation.

### Destination coverage

Freeze these comparisons before inspecting either cohort.

| Question | Compare | Consequence of disagreement |
|---|---|---|
| What did the control do? | Report against live outputs and the separate [reference replay](reporting.md#two-offline-passes) | Fail P1-accounts for a missed or misreported event |
| Did the control follow its own rule? | Actual settlement against independent native reconstruction | Record a model defect even if the report passes |
| Could water reach that outlet? | Actual source and selected path against [hydraulic access](#access-to-the-outlet) | Distinguish a proven obstruction from incomplete evidence |
| Would another rule change the basin? | Grade versus channel preference | Defer this #935 and #1274 sensitivity to extended diagnosis |

#### Reconstruct the native route

Use an independent implementation with the same lake elevation, prior
channel depths, ocean mask and neighbor order. Among strictly lower
neighbors choose the deepest channel strictly over 5 m. If none qualifies,
take the lowest neighbor. Keep the first in native order on exact ties.
Distance plays no role. Ocean cells and pits initially have no target.

Rebuild the hierarchy on the native passes. Apply the acyclic floor
overrides for source routing, then separately reconstruct the final spill
and floor overrides for overflow. Resolve cycles and non-storing nodes as
in each sweep. Check the wet precipitation path separately. Follow actual
volumes through storage and loss to first settlement. Compare requested
target, effective edge, first recipient and later correction individually.
For an internal credit check the route through the far cell
to the credited pool as well as the outlet itself. A volume in transit has a
known handoff but no invented arrival. Keep it in the arrival audit.
Use neither display paths nor the observer's answers as inputs.

#### How much should the river release?

Compute the expected transfer E independently at each floor bypass,
even if the river reported no outflow. Use the reconstructed graph
and storage rules above. For each reservoir sweep rebuild opening
stock S, including [initialization](reporting.md#the-river-at-reload),
and incoming volumes by class. Start from the supplied forcing and
propagate expected releases in sweep order. Reconstruct residence
time τ from the effective edge length and the sweep's discharge input
using the [native limits](../../backend/app/hydroclimate/hydrology_routing.py).
Use great-circle length in metres (minimum 1 m) divided by
0.19 × Q^0.29 with Q in m³/s. Clip τ to 1 s through one model
year and use the upper limit for nonpositive Q.
Never infer it from the observed closing stock.

On a storing reach let x be elapsed seconds divided by τ and
d = 1 − exp(−x). For x > 0 and total incoming volume I, in m³,

- expected closing stock = S × (1 − d) + I × d/x,
- gross release from opening stock = S × d,
- gross release from each incoming class = its volume × (1 − d/x).

Use `-expm1(-x)` for d and the small-x limit for the passing
fraction (x/2 to first order). A zero-duration storing reach releases
nothing. A non-storing land reach passes the entire opening stock
and input. Apply clipped runoff loss to runoff and prior water,
including released stock, and clipped melt loss to melt. E is the
sum **after** losses. Treat terminal settlement, drowned stock and
the separate wet precipitation path under their own native rules.
Check both river sweeps separately. Use observed stock and losses
only for reconciliation. At a mismatch show the first divergent
reach and distinguish its effects downstream from new defects.

#### Count each handoff once

Freeze candidate amounts in the reference replay before reading
the report. The unmodified control supplies call outputs for parity.
It does not expose per-slice state. Use the separate replay's changes
in stocks and accounts to identify native amounts O, including floor
bypasses and unbooked credits. Compute amounts due E independently
from the inputs and measured boundary states below. Keep both even
when one is zero.

Match by source account, activation, sweep and supported time window
**before** comparing outlets and recipients. Pair the same source debit
only once. Preserve expected and observed destinations, matching common
routes first and pairing any identifiable redirected remainder. Never
offset unrelated debits or match across activations. For inseparable
splits use bounds over feasible pairings and withhold uncertain credit.
Collapse holds, retries, returns and reissues. Count a later spill
from a different storage account as a new handoff. Exclude proven bookkeeping, mask changes and artificial
disposals. Include the source sweep's floor bypasses even when there is
no lake posting. Check three quantities independently.

- **Amount due.** Reconstruct the **native** active outlet and expected
  volume E independently of the posting being tested. Do this before
  checking phase or physical access. For a full lake use the combined
  liquid and lake-ice column in water-equivalent m³. Take the positive
  part of opening stock plus fresh inputs and matched native credits,
  less withdrawals, loss, other disjoint commitments and closing capacity.
  Keep even a blocked upstream credit here. Only the separate
  [physical calculation](#can-a-blocked-credit-cause-a-second-spill)
  restricts what that credit can support downstream. Split at changes
  of capacity or ownership. Choose the calculation **by debit account**.
  For a river bypass use the [reservoir rule](#how-much-should-the-river-release).
  A lake body with `drains_at_floor` has capacity at the dry level,
  even with no river flow. Use the lake equation with zero capacity,
  its own opening column and any pending or deferred credits consumed
  there. Exclude bypassed runoff. An export to an ocean cell can skip
  river routing altogether. If routed onward, link the overflow sweep
  to the original release. Do not issue a second lake debit. Separate opening
  excess from ongoing supply. A reachable exit alone implies no volume.
- **Amount accounted for.** With expected E and native O count
  max(E, O) once. Keep the unmatched difference unresolved and
  publish the signed discrepancy. A missing observation of a real
  event fails P1-accounts. A native deficit faithfully observed
  is a model finding. For the matched min(E, O), test mobile liquid
  and access to the actual recipient. If the native choice differs
  from the independent rule, flag that mismatch separately from
  physical access. Never count the same amount twice for two defects.
- **Uncertainty.** Bound volume in **handoff m³**. Starting at each
  activation, propagate an upper bound for the first distinct exit
  from opening stock, fresh inputs and possible receipts, less proven
  non-transfer sinks. Count the unresolved portion at that hop and
  carry possible receipts into later accounts. Deduct a matched amount
  only at its own hop. Do not add the same opening volume on successive
  passes. Holds, returns and reissues belong to the original hop.
  For alternative paths maximize the sum of handoff volumes over
  feasible allocations with a shared source budget. Use the time-ordered
  graph of activations and possible receipts. A conservative finite
  upper bound is acceptable if labeled. If a cycle, unknown topology
  or missing limit prevents bounding the number or size of subsequent
  handoffs, withhold the score.

For example, 6 m³ can leave A for B and later B for C. Both exits
are uncertain. With 90 m³ certified elsewhere, coverage is at most
90/(90 + 6 + 6) = 88.24%. A hold followed by reissue of the same
6 m³ to B yields 90/96 = 93.75%. Only the second case clears 90%.

#### What the percentage means

For every candidate amount classify each portion once.

| Class | Requirement |
|---|---|
| Verified (V) | A matched amount, enough mobile liquid and a path from source to observed recipient |
| Blocked (B) | A matched amount that demonstrably lacks liquid or a traversable path under the recorded conditions |
| Unresolved (U) | Everything else, including missing evidence, unmatched volume and conservative upper bounds |

A failed search on an incomplete graph proves nothing. Require a
known obstacle on every admissible route or a definite liquid deficit
to count B. A known wrong destination is a model finding regardless
of class. No blocked or unresolved water earns hydraulic work,
delivery or a physical rate.

**Every score assumes each step’s native opening state and imposed
settlement volumes.** Carry physical constraints [through the entire step](#where-does-the-blocked-water-go).
Start the next check from its recorded opening state. Label all sums
as conditional checks of individual transfers. They cannot certify
the history of a parcel or cumulative physical delivery across steps.

For every cohort and schedule publish three distinct results.

1. **Reporting coverage** = (V + B) / (V + B + U). Report
   development and validation separately on each matched schedule.
   Use the lower bound if allocation is ambiguous. An empty or
   unbounded denominator is inconclusive. At 75 verified, 20 blocked
   and 5 unresolved m³ this volume score is 95%.
2. **Conditional access** = V / (V + B + U), 75% in that example.
   Publish B and U in m³ and as shares. Flag B above 10% for model
   diagnosis without failing a faithful report. A claim covering all
   choices in those steps requires full verification and zero recipient
   mismatches. Also publish gross native postings including repeated
   visits as a separate accounting diagnostic.
3. Report unique tier-cap, ice-only and closed-root disposal with no
   physical crossing **outside** the hydraulic denominator. Also publish
   the fraction of unique water affected by such disposal. Within a
   call follow each origin to its final disposition, counting the union
   of hydraulic and disposal volumes once. A rim spill followed by cap
   disposal enters the hydraulic test for the first hop and this union
   only once. Use the upper affected fraction for inseparable shares.
   Sum per-call volumes over the schedule. Publish known disposal
   alongside the hydraulic result. Above 10% flag high disposal and limit
   interpretation to verified hydraulic transfers. A high known share
   does not fail reporting. If the fraction cannot be bounded, withhold
   the disposal fraction and any interpretation of the combined
   system. Keep the verified subtotal. A zero union is empty.

#### Can one wet world carry the test?

The earlier proposal suggested ≥90% pooled coverage, six of seven
worlds individually at ≥90%, and 90% of sending basins at ≥90%.
Treat these as pilot comparisons only. A separate basin-count rule
must retain small and uncertain senders even if volume coverage
is excellent. A river carrying 91 m³ can pass the volume test alongside nine
unresolved 1 m³ streams. Only one of ten basins passes.

Count one sending basin per world and call for each native drainage
leaf with a candidate exit, including a floor bypass. Identify leaves
from the input hierarchy and floor catchments independently of postings.
Assign each outgoing hop once to the basin containing its departure
cell. Group repeat exits there. Use the same V, B and U volume score
within each basin. For ambiguous pooled exits count every possible
sender as unresolved for this test, retaining the shared volume only
once in the pooled score. Withhold the count score if senders cannot
be bounded. List dry and other no-candidate basins and their areas
separately. These tests cannot establish how much land lost access
to the ocean.

Use gross `lake_cap_overflow_m3` and `sea_cap_overflow_m3` in the pilot
to flag large disposals. Never substitute gross counters for the union.
Show historical starts separately. Future timing studies have their own threshold.

### Access to the outlet

Check three things separately. Was enough liquid mobile? Could it
reach and cross this rim? Could the credited recipient receive it?
Keep the native entries even when a check fails.

#### How much could flow?

Capture opening liquid and remaining lake ice separately in metres
of water equivalent after the first glacier handoff. Use the liquid
argument to `_lake_cap_handoff_mask` and the cap after
`_transfer_lake_cap`. Check their sum against `lake_opening_column`.
Record wet precipitation and the frozen share passed to
`advance_lake_ice`. Keep snow already handed to the ice march out of
both. Check the [two snowfall locations](reporting.md#snow-on-a-wet-slope)
before attributing either share.

The native balance uses the combined column. For the physical check
use a **separate liquid budget** at each transfer. Start with mobile
liquid and add liquid receipts and independently dated thaw only up
to that event. Deduct evaporation, freezing and prior liquid outflows.
Sublimation consumes ice. Never infer thaw from clipping the closing
cap to the remaining column. Glacier coverage alone cannot establish
the state of lake ice.

Bound each share over allocations consistent with those stocks,
losses and times. For a posted volume V with liquid available to this transfer in
[L, U], at most min(V, U) can flow. The excess is proven blocked.
Only min(V, L) can qualify for verification if both path checks pass.
If the path is clear, keep the remainder unresolved. A proven
barrier blocks only the volume it can stop even after accounting for
[water that backs up](#where-does-the-blocked-water-go). Where phase or timing is unknown,
widen the bounds. Carry debits through mergers and splits. Competing
outlets must share the same stock. Only certify amounts supported
simultaneously, never the sum of competing maxima. Reject impossible
bounds for diagnosis. The later phase rewrite cannot repair the proof.

#### Where does the blocked water go?

A failed crossing changes **both** sides. Keep a separate physical
balance from the opening state through the accepted lake trial and both
river sweeps. Carry it across slices and passes. Keep the
native accounts unchanged.

For each feasible allocation follow the available supply as far as
it can travel. If 10 m³ reaches a ridge and only q m³ crosses, credit
q downstream and retain 10 − q at the last reachable location, before
further losses. If the ridge lies beyond the rim, that location may
be a hollow between lakes. Never put the same water on both sides.
An unsupported debit creates no water to retain. Ice stays ice unless
there is evidence of thaw.

Recompute head, storage, competing exits and connectivity as water
accumulates, including during the transfer being tested. A blockage
must hold over the full range of attainable levels for the portion
counted as blocked. Carry the resulting bounds forward. If backwater
could change a route or level and the effect cannot be bounded,
mark every dependent amount unresolved until independent evidence
restores a bound. Never reset to the native capped level mid-step.
See the [two-slice test](#ridges-on-either-side-of-a-transfer).

**Stop at the world-step boundary.** Start the next check from its
native opening state. For example, let an empty lake of capacity
10 m³ receive a blocked credit of 10 m³ and close full on paper.
Next step it gets 10 m³ of genuine inflow and exports 10 m³ through
a clear outlet. Require a blocked first receipt and a second export
verified **only given the recorded full opening**. Starting physically
empty would instead give zero spill across the two steps. Test that
the report makes no claim of verified access across those steps.

#### Can a blocked credit cause a second spill?

Keep the native accounts intact. In a separate physical calculation
carry admissible receipt bounds into **both storage and head** before
assessing the next exit. A blocked input contributes zero, a verified
one its proven amount and an unresolved one its feasible range.
Carry the same constraints through storage changes, splits and merges.
Recompute reachable level, available liquid and surplus from these
bounds, including losses and competing withdrawals. Reserve the
recorded closing stock before certifying any surplus. If the available
supply cannot cover that stock, record the shortfall and allow no
surplus for that allocation. Never let a native
credit alone raise the physical level to the sill. For unresolved
cycles or topology changes without safe bounds withhold verification.

Let B start with 100 m³ of liquid, 104 m³ capacity and no local supply
or loss. A posts 10 m³ to B over a barrier above every attainable
level, even if A retains all 10 m³. Preserve the 10 m³
credit and B's 6 m³ export. In the physical calculation B stays below
the sill. Both transfers are blocked. If A's contribution is instead
0–10 m³, B's possible overflow is 0–6 m³. Verify none of it. With
the full 10 m³ verified and a clear exit, verify all 6 m³.

Repeat with B opening and closing full and A posting 6 m³. A clear
exit and a lake full of liquid still prove no delivery if the receipt
is blocked or uncertain. Lower the ridge and verify all 6 m³.

#### Can water reach the selected rim?

Replay native routing on its original **directed** neighbor lists.
For physical access use the **undirected union** as in `lake_components`.
Include an edge if either endpoint lists the other. Compute each
passage from its original neighbors before taking the union. Use the
higher passage at the interface, raised to either glacier surface
where applicable. If the native interface array is absent use the
higher endpoint elevation. Report the volume using one-way entries separately.

Check lake ice on **every** transit cell on both sides, even a cell
that contributes no water. A glacier mask alone cannot rule out a
bed-frozen seal. Require evidence of a liquid path beneath or around
the ice, prior thaw or enough head to overtop it. With an intact
full-width seal across the only path, no thaw and no liquid underneath,
test a flat 1 m² transit cell at 0 m. At the native density ratio,
0.917 m³ water equivalent gives 1 m of ice. A head of 0.8 m cannot
pass. Repeat without ice and require access. On partial or uncertain
footprints mark access unresolved unless the path can be established
independently. Never infer seal geometry from a mean depth alone.

Start at the contributing wet cells and use the supported water
level. Flood only within the connected sending pool and independently
established transit cells. Test each interior pass at or below that
level. Remove the nominated exit from this search and test it last.
An ocean cell, entry to another receiving account or any earlier exit
ends the path. Never leave and re-enter the sender through such a
terminal. Catchment membership alone cannot supply a wet connection.

For a dry bypass use the local source surface, actual path, post-loss
flow and intervening storage. Require downhill or level access to the
near node and positive drop across the exit. Account for unfilled
depressions on the way. A zero-storage flag cannot establish that
a partly wet cell has no room below the sill. Without evidence of
a through path leave that share unresolved.

#### Can the water reach the credited pool?

From the far cell follow a connected route to the **actual receiving
water**, including every pass inside the receiving catchment. Start
with the available head at the crossing. Never regain lost head on
the way down. Require a lower receiving head, sufficient water to
fill intermediate storage, and no earlier settlement. A direct ocean
entry ends at that cell. A reach receipt proves entry to the river
only. Keep water still in transit distinct from final delivery.

For an ocean recipient compare the available exit head with the
**sea surface at routing time**, in the same datum. A deep seabed
cannot supply the drop. Keep the subsequent sea-level update separate.
If the surface is unknown, withhold verification. Test an isolated
outlet with water at 110 m and a submerged bed at 80 m. Hold the
path and mask fixed. With no earlier barrier, loss or alternative
exit, require positive drop at sea level 109 m. At 110 and 111 m
require no gravity-driven crossing while the source head stays fixed.

For an internal credit, `leaf_of_node[target]` identifies the recipient
the solver chose. It cannot prove that pool was reachable. Record
evidence for the rim and for receipt separately. Count only the whole
handoff in the [coverage score](#count-each-handoff-once).
If every admissible path is blocked, classify the amount as blocked.
If evidence is incomplete, leave it unresolved. Split at a change of
head, ownership or connectivity. Never choose a substitute outlet to
make the test pass.

### When a posting proves a crossing

Classify each hop after the slice settles.
A spill into a tier-capped receiver followed by export has two mechanisms,
even when the solver passes the same volume straight through. A valid
index or `is_spilling` alone proves neither flow direction nor volume.

- Require [access from the source](#access-to-the-outlet), a
  connected near/far pair at the selected owner's rim, head
  above the receiver, and an independent volume balance from opening
  and closing storage, capacity, sources, withdrawals and accepted inputs.
  Verify the head ordering over the claimed transfer. If the solver
  lacks this evidence report an unresolved direction or amount. Separate
  throughflow from net release of opening stock.
- A verified floor drain carrying current supply at zero storage is
  throughflow, with no storage release. A floor flag alone proves no
  edge. Bookkeeping, artificial cap disposal, round-off at or below
  `_SPILL_FLOOR_M3`, invalid targets and cycle breaks earn no crossing.
- For bodies that merge in the slice group opposing, deferred and
  reissued postings by their pooled component. Keep every posting.
  Classify returns as merge settlement unless independent levels and
  storage establish actual reversal. Where the directed volume cannot
  be separated, report it as unresolved, even if both targets are real
  neighboring rims. Never infer a transfer from the order of visits.

Report unresolved groups, posted gross volume and independently known
accessible volume separately. Even a verified path needs independent
timing and supply evidence before use for arrival, surge or cutting
power. The access summary must be invariant to traversal order
when the physical inputs and outcome are unchanged.

### Routing fixtures

Use the [native floor setup](reporting.md#routing-fixtures) for the
following proposed access checks. The percentages exercise the
arithmetic only.

| Fixture | Required observation |
|---|---|
| Balanced but missing release | Give a storing floor reach 100 m³ opening stock, no inflow or loss and duration τ. Expect 36.788 m³ left and 63.212 m³ released. Inject a native result that holds all 100 and routes zero. A faithful report passes accounts, flags the defect and includes this sender. With 90 m³ verified elsewhere require 90/153.212 ≈ 58.74% coverage. |
| Wrong recipient | A owes B 10 m³ but sends that debit to C over a verified path. Require a single 10 m³ candidate, all verified for physical access to C, and one routing defect. Alter the report alone to name B and fail accounts. |
| Hidden ridge | Preserve the posting in the example below. Count it as blocked, with zero verified volume. Lower the interior pass and repeat. |
| One-way rim | Let only the near node list the far node. Verify the downhill transfer over a clear pass and report it in the one-way subtotal. Repeat with a one-way interior link, then remove both directions and fail access. |
| Frozen lake | On 1 m² with a newly lowered 1 m³ capacity, open with 1.8 m³ liquid or 1.8 m³ water equivalent frozen to bed. Use a clear outlet, lower receiver and no glacier handoff, inflow, loss or thaw. Require the same 0.8 m³ native export in both runs. Verify only the liquid one. Count the frozen one as blocked. |
| Partial phase evidence | Against 10 m³ posted on an open path, bound mobile water at 4–7 m³. Require 4 verified, 3 blocked and 3 unresolved. Repeat with frozen wet precipitation and competing exits. |
| Classification | From 75 m³ verified, 20 blocked and 5 unresolved require 95% coverage, 75% verified and a high blocked share. Delete evidence for the barrier and require 75% coverage. |
| Dry fork | From 100 m choose between bare 90 m at 50 km and 95 m at 60 km with a 6 m channel. Native takes the second, grade the first. Require native fidelity to fail on a swapped report. Repeat at exactly 5 m channel depth and with equal elevations. |
| Missing spill | With 90 m³ certified and a separate 11 m³ due but absent, require 90/101 ≈ 89.1% coverage. If losses consume all 11 before spill, require 90/90. |
| Blocked spill | Post the same 11 m³ across a proven ridge. Require native E = O = 11, 100% reporting coverage and only 90/101 verified access. |
| Two hops | With 90 m³ known and 6 m³ unresolved at each of A → B and B → C, require 90/102 ≈ 88.24%. One hold and reissue instead gives 90/96 = 93.75%. |
| Artificial disposal | For 90 m³ hydraulic and 10 separate m³ disposed, require 100% hydraulic coverage and 10% affected. With 11 disposed flag high disposal. If 10 came from the 90, use 10/90. Retain known results. |
| Stored water at a floor outlet | Open a newly breached flat lake with 11 m³ liquid, zero river stock, no initialization, no forcing or loss, and a clear direct ocean exit. Expect lake E = 11 and river E = 0. Retaining all 11 gives O = 0, so with 90 m³ verified elsewhere score 90/101 and include the sender. A correct release gives 101/101. |
| Concurrent river bypass | Repeat with 7 m³ of post-loss river throughflow. The two debits total 18 m³. If only the 7 m³ leaves, score 97/108 including the other 90. Repeat with a pending lake credit and with the lake debit routed onward through a reach. |
| Wet snowfall | Repeat the two-cell Phase 1 test. Where a spill depends on that snow, leave it unresolved unless phase and ownership are independently established. |

#### Ridges on either side of a transfer

**Sending side.** Use a line with elevations [100, 140, 180, 105, 0] m,
last cell ocean, channel depths [0, 6, 70, 0, 0] m and no ice.
Passages are [100, 134, 110, 105, 0] m. Native channel preference
routes 2 → 1 → 0. Supply only cell 0 at 110 m head. The chosen
2 → 3 rim at 110 m is inaccessible across 134 m. In the paired case
lower the interior passage to 110 m, holding the tested rim and path
fixed. Require access at equality with positive downstream drop.

**Two slices.** Keep the 134 m barrier. Give the sending pool
1 m² of flat storage, starting at 110 m, no other exit, no losses
and negligible transit storage. Add 20 m³ per slice. Keep both
native postings of 20 m³ at the 110 m rim. The first cannot cross.
Retaining it raises the pool to 130 m. Of the next 20 m³, 4 m³
fills the remaining space to the barrier. At most 16 m³ can pass.
With no evidence of how much of that remainder passed, require
24 m³ blocked and 16 m³ unresolved across the two postings. Verify
none. Reporting coverage for those postings is 60%.

**False shortcut.** Call the same cells S–I–N–R–O. Add S–X–O–Y–N
with X at 110 m and Y at 95 m, both unnotched. Use a stable order
with N first and R before Y in N's neighbors to test the same N → R
edge. Although the added path clears 110 m, the ocean O is terminal.
The water cannot re-enter N through Y. Keep the posting blocked until
the interior barrier I falls to 110 m.

**Receiving side.** Mirror the ridge. Use elevations
[90, 140, 180, 105, 80, 200, 0] m and channel depths
[0, 6, 70, 0, 0, 0, 0] m, last cell ocean. Cell 4 at 110 m
can supply 3 → 2. The solver credits the lake at 0, whose level
is 100 m. But 2 → 1 requires 134 m. Record accessible rim, blocked
receipt and zero verified access. Lower that pass to 110 m and
require access given sufficient supply, no losses and no earlier
settlement.

#### Floor storage

In the breached pair with ±10 m relief, a sill at the center elevation
leaves 2.5 m mean depth below it under the native relief curve. This
explains why an empty floor flag alone is insufficient. Keep the
100 m³ native bypass in the log. If the below-sill capacity alone could hold all
100 m³, access is unresolved. In a flat, empty, zero-capacity case
with a connected downhill path and sufficient liquid, verify access
for all 100 m³.

**Bound the share that could be withheld.** For a proven single
connected route with no other exits, an open sill and a lower
recipient, let C be the maximum unfilled storage along it and L an
upper bound on additional losses over the interval. For post-loss
supply V, at least max(0, V − C − L) must clear storage under the
imposed inputs, assuming no other retention or transit delay.
Include any possible closing transit stock in C. Never subtract the
same loss twice. If the route, sinks or capacity cannot be bounded,
withhold this lower bound. It cannot prove arrival time.

For example, a 62.5 km square with 2.5 m mean space below the sill
holds 9.77 × 10⁹ m³, equivalent to 0.031 m³/s over 10 kyr.
If at most half is wet while filling and evaporation is bounded
by 1 m/yr on that half, the loss bound adds 61.9 m³/s. With
620 m³/s sustained supply and those assumptions, just over 90%
clears those two deductions. Test this synthetic limit and a
smaller inflow entirely inside the bound. Use actual area and
loss bounds for the pilot. Change no solver rule.
