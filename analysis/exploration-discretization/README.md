# Where the grid and clock change the answer

Simulation audit • 2026-12-30 • [source snapshot](https://github.com/adubey/mantle-bloom/tree/9b919ff164bb4443b08c6e1388b6c5565d6b661f) • companion to [draft RFC 0028](../../rfc/0028-resolution-aware-processes.md)

**Start with the two climate boundaries, fault retirement and lake sediment.**
Each has a counterexample with an answer we can specify before changing the code.
Three more area corrections are independently testable. The most striking
rate issue is volcanic eruption counting. Its fix needs a decision about
overlapping deposits, so start with a measurement.

This is a source audit of world stepping, tectonics, magma, faults, surface
processes, climate, ice, water, soil and reporting, including the native kernels
behind the relevant Python calls. I compared the paths with open issues,
RFCs and past investigations. Numbers below are deductions for specified inputs
unless linked to an earlier run. No new planet replay, effect-size ranking on
real worlds or proposed parameter calibration is implied.

## What qualifies as a small independent issue?

One owner can change a local rule while keeping the present physical inputs,
other processes, save schema and calibration fixed. A small deterministic
fixture must expose the old result. Test the changed quantity and its receiving
process. Results should agree to floating-point precision under a pure
repartition with identical inputs. Moving a shoreline or a fault is a separate
experiment. The letters below are local labels, not GitHub issues.

[Design principles](../../docs/design-principles.md) 3 and 5 govern elapsed time,
4 governs represented area and geometry, 6 governs material and 9 governs
measurement. Principle 11 matters especially for neighborhood searches. All
seven changes can be scoped without a shared timestep framework or a change
to an accepted RFC's gates.

## Seven independent model issues

### A. Stop mixing temperatures between opposite poles

**First choice. Principles 4 and 5.** The [annual land-air calculation](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/climate.py#L434-L464)
rolls rows as well as columns on a [cell-centered grid](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/climate_grid.py#L52-L68).
The first and last rows are neighbors in memory only. One pass gives each
neighbor 0.5 / 4 of the result. Adding 16 °C to one southernmost cell
therefore adds **2 °C** to the northernmost land cell in the same column.
[Surface processes read this temperature](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L855-L885).
The seasonal atmospheric solver uses its own temperature calculation.

- **Change** the latitude boundary of this scalar smoother only. Keep longitude
  periodic. A neighbor across a pole lies on the same end row half a turn away
  in longitude on an even-width grid. Specify an odd-width or tiny-grid fallback.
- **Test** both poles, an east-west seam impulse and a constant field. The far
  pole must see zero change, the correct local stencil must get the weight, and
  ocean temperatures must still equal their prescribed values. Check a sampled
  land temperature in [test_climate.py](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/unit_tests/test_climate.py).
- **Exclude** the physical diffusion length of the smoother, vector rotations,
  seasonal winds and the display votes discussed below.

### B. Make distance to a coast independent of the longitude seam

**First choice. Principle 4.** The [distance transform](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/rust/src/render/biomes.rs#L287-L376)
ends at both horizontal edges. [Continentality and distance to land](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/biomes.py#L1046-L1074)
use it on a globe. On a 360-column grid with only column 0 wet, land in
column 359 reads as 359 cells inland instead of one. With saturation at 12°,
that gives **1 instead of 1/12** for continentality. It changes the
[seasonal amplitude used in glacier melt](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L865-L877).
On all-land grids the generic transform also supplies a fictitious distance
from outside one corner.

- **Change** the geographic callers to use cyclic horizontal distance. Preserve
  the generic planar transform's contract. Use one implementation for the
  [Python binding](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/rust/src/render/mod.rs#L102-L112) and native biome calculation.
  Define uniform all-land continentality explicitly, with saturation as the
  natural limit. Preserve the all-ocean behavior.
- **Test** a one-column sea and its inverse. Roll the mask by arbitrary columns,
  undo the roll on the outputs and compare continentality, distance and seasonal
  amplitude. Test uniform masks and Python/native agreement. Measure extra memory
  at high density.
- **Exclude** latitude-dependent distance corrections. The existing equatorial
  pixel scale is a separate approximation. This is independent of A and of
  [#1420's rendering work](https://github.com/adubey/mantle-bloom/issues/1420).

### C. Give an expiring fault exactly its remaining active time

**First choice for time. Principles 3 and 5.** [Fault aging](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L675-L730)
adds the whole step's offset, retires the fault and then calls
[shear](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1559-L1596), [relief](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1686-L1742)
and [earthquake generation](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1814-L1848), all gated on activity.
A pre-existing normal fault with 0.25 Myr left at 3,000 m/Myr gets **3,000 m**
recorded over a 1 Myr step, with no active relief contribution. The remaining
slip is **750 m**. Retirement exactly at a step boundary also drops the final
relief interval.

- **Change** the active duration of existing intraplate faults. Derive it once
  from opening age and lifespan and use it for offset, shear demand, relief
  demand and the existing slip test before culling. Advance elapsed age through
  the full interval. Keep inactive scars available to ice unloading.
- **Test** one 1 Myr call, ten 100 kyr calls and four 250 kyr calls. The
  accumulated active time and offset must be identical. Compare uncapped relief
  demand on frozen geometry, including zero remaining time and exact expiry.
  Verify no scar acts twice and material transfers close in [test_faults.py](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/unit_tests/test_faults.py).
- **Exclude** changing earthquake recurrence, spawning, the shear remapper or
  boundary faults regenerated each step. New faults are spawned after aging.
  Their birth convention deserves a separate check. Coordinate regression
  timing with [#1419](https://github.com/adubey/mantle-bloom/issues/1419) if its
  performance work touches this loop.

### D. Spread lake sediment by bed area and water volume

**First choice for material. Principles 4 and 6.** A [quad cell has its own area](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/sparse_quad_patch.py#L511-L523).
[Lake redistribution](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L1228-L1319) gives half the
load equal shares per member and half in proportion to depth. The input
is volume. At equal water depth, 400 m³ settling on cells of 1 and 3 km² gives
200 m³ each. That produces **three times the deposit thickness** on the small
cell. Refining the large cell into three equal pieces removes the disparity.

- **Change** the two normalized weights to area and area × water depth,
  preserving the 50/50 mixture. Use that one rule for [ordinary and tagged
  loads](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L2385-L2395), [capped landslide deposits](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L2463-L2468)
  and [overflow redistribution](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L1543-L1576).
- **Test** for 100 and 300 m³ at equal depth. Split one cell into identical
  children, reaggregate and compare gross and continental volumes. Also test
  unequal depths, one full receiver, disconnected lakes and dry sinks.
  Retain existing capacity and unplaced-load handling in [test_erosion.py](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/unit_tests/test_erosion.py).
- **Exclude** lake water balance, lake silt production, landslide removal and
  river entrainment. This is downstream of [#1471](https://github.com/adubey/mantle-bloom/issues/1471)
  and distinct from [RFC 0024's proposed river solve](../../rfc/0024/space.md).

### E. Weight the rate and location of intraplate fault births by area

**Principles 4 and 5.** [Spawning](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L875-L918) multiplies a
plate's node-count fraction by mean stress weight, then samples sites by
placement weight alone. Two equal-area plates with uniform identical stress
and equal counts get half the expected births each. Subdividing every cell
of one plate into four shifts its share to **80%**. The same bias exists
between regions of one plate.

- **Change** the Poisson mean to use the integral of stress weight over the
  plate divided by total represented plate area. Multiply the separate site
  weights by cell area before normalization. Reuse cached areas. Preserve
  current treatment of overlapping plates, total rate coefficient and draws.
- **Test** expected counts and summed probability by region directly on
  one split patch with fixed stress, placement and overlap masks. Check equal
  cells, no eligible area and deterministic replay on a fixed mesh. A single
  random realization is a poor test of a rate.
- **Exclude** altered contact detection, overlap tolerance and spatial stress
  kernels. C changes existing faults. E changes the population entering them.

### F. Allocate lateral magma by the area of eligible crust

**Principles 4 and 6.** [Destination weights](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/magma_transport.py#L179-L235)
depend on distance and how thin the crust is. [The native allocator](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/rust/src/tectonics.rs#L325-L353)
uses area only after dividing a parcel among destinations. Two equal patches
at the same weight receive equal volumes. Represent one by four cells and it
gets **4/5 of the melt** before caps. [#257](https://github.com/adubey/mantle-bloom/issues/257)
corrected conversion from volume to thickness. The earlier choice of volume
shares still matters.

- **Change** the common weights once before normalization so identical
  thinness and distance imply identical requested thickness. Keep the 1,000 km
  range, shared rate cap, column headroom and parcel life unchanged.
- **Test** fixed weights before and after splitting one receiver, then
  exercise simultaneous parcels and a binding cap. Reconstruct total placed
  volume from actual crust growth and areas. Placed plus pending must equal
  input for non-expiring parcels. Keep the [Python and Rust paths](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/unit_tests/test_magma_transport.py)
  consistent. Time batching can be investigated separately.

### G. Use water area for coastal wave exposure

**Principles 4 and 11.** [Coastal openness](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L1658-L1691)
counts ocean samples inside 150 km and divides by the total count. This
fixes a search distance but still counts unequal cells equally. Four wet
and four dry equal-area cells give 0.5. Splitting the wet cells into four
each gives **0.8** with the same water area. The signal changes the
[height toward which a shoreline is cut or filled](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L2280-L2298).

- **Change** only the fraction inside the current neighborhood to use
  represented area. Keep the connectivity-aware mask and center-in-radius
  membership. Use bounded batches or a weighted spatial reduction so the
  cost does not grow into a global list of every neighbor pair.
- **Test** the half-water case with all centers comfortably inside the disk,
  uniform cells, an enclosed lake and all-wet/all-dry limits. Compare the
  resulting target height as well as the fraction. Benchmark the existing
  count-only path against the candidate at two terrain densities. Keep
  search radius, relief and sediment transport fixed.

## Two smaller reporting issues

These can be done without changing planet evolution.

1. **Keep polar biome votes local.** Both the [Python fallback](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/biomes.py#L1077-L1115)
   and the [Rust vote](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/rust/src/render/biomes.rs#L863-L939) let one pole vote on
   the other. Use a consistent local polar neighborhood and keep east-west
   wrap. Check the two-pass result on a deliberately marginal majority with
   the remote pole altered. Require Python/Rust parity. Isolate voting by
   supplying class IDs directly. This affects the cleaned map and reported
   classes. It does not fix the physical temperature in A.
2. **Report deposited magma in volume units.** The [event message](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/magma_transport.py#L279-L302)
   sums thicknesses in metres. One metre on each of four children reports
   four times the parent value. Report actual deposited km³ from the
   area integral, checked against placed parcel volume. Retain the node
   count as context. Test equal volume under refinement without changing
   allocation. Can ship separately or accompany F.

## Small investigations to scope before changing the model

These can each be measured in isolation. The proposed comparisons are
future work. Their purpose is to decide whether a small correction is justified.

| Priority and owner | Evidence and mechanism | Smallest useful deliverable |
|---|---|---|
| 1. [Vent eruptions](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/volcanism.py#L110-L177) | The [stated rate](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/volcanism.py#L41-L57) is 5 events/Myr. At multiplier 1 and one full Myr of active life, the expected **successful calls** are 0.993, 1.836, 3.935 and 4.877 at 1 Myr, 500 kyr, 100 kyr and 10 kyr. This follows from n × (1 − exp(−5/n)). The probability of at least one event over the whole interval stays the same. An active node receives at most one peak and one mineral increment per call. Aprons take a maximum inside the call. | Prescribe a single active vent, then two with overlapping aprons. Measure event count, mineral gain, peak, apron, buried cover and juvenile volume separately at those schedules. Check partial expiry. Decide whether the intended unit is a repeatable event or a coalesced episode before changing draws. Keep [eruption height calibration](https://github.com/adubey/mantle-bloom/issues/198) separate. |
| 2. [Wind-blown sediment](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L1082-L1123) | The target moves 40 km, then deposits at one nearest center. A straight regular transect with 125 km spacing returns the entire load to its source. At 62.5 km it moves 62.5 km. These are [nominal Earth spacings](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/elevation_lines.py#L190-L202), not measured local distances. | Fix wind and load. Sweep orientation, spacing and position within a cell. Report downwind center of mass, crosswind drift, fraction unmoved and tagged volume. If snapping dominates, test a local conservative split against those moments. Keep no-wind deposition local. |
| 3. [Rainfall recycling](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/coupled_climate.py#L88-L110) | Each new world time reads the previous rain to set land recycling. Repeated calls at the same time deliberately reuse the same earlier input. Shortening the step creates more feedback passes. The [water lesson](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/reservoir_run.py#L38-L61) has a separate damped reference. | Freeze terrain, seasonal winds, ocean temperature and humidity initialization after a prescribed rain change. Over 1 Myr compare one, two and ten distinct world times with the converged reference. Report area-weighted rain error, runoff and cost. Isolate recycling from ocean reuse and solver warm starts. |
| 4. [Magma batching](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/world.py#L1645-L1654) | Transport runs every four world steps. Its thickness cap already uses banked years. [Expiration](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/magma_transport.py#L248-L298) counts three consecutive unsuccessful firings. A parcel entering at the opening of a fresh four-step block with no receivers can thus survive to 12 Myr at 1 Myr steps or only 120 kyr at 10 kyr steps. Partial placement resets the counter. | Give a fixed parcel no destination until 0.5 Myr, then open one. Compare 10 kyr, 100 kyr and 1 Myr steps over 4 Myr. Vary the counter phase and include a save/reload. Separate pending, placed and expired volume. Decide the physical lifetime and old-save policy before replacing counters. |
| 5. [Cover consolidation](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L2692-L2709) | The newly settled column is present for the entire exponential consolidation interval. Under constant supply, material arriving at the very end has been aged as long as material present at the start. No input means the exponential itself composes correctly. | Start below, at and above 1,000 m of mobile cover. Feed a steady tagged load over 1 Myr in 1, 2 and 100 calls. Compare remaining cover with continuous input above the threshold at the current 20 Myr timescale. Check total crust and continental material unchanged by consolidation. First distinguish continuous supply from an opening pulse. |
| 6. [Gravity runout](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L995-L1059) | At slope 0.0025, full headroom and no capacity limit, each traversed downhill receiver settles 50% of passing debris. One versus four such receivers leaves 50% versus 6.25% to reach the next destination. This is separate from the landslide source and ordinary river sediment. | Feed equal debris at the entrance of a fixed-length reach. Compare the deposit centroid, ocean delivery and continental tag at 1, 2, 4 and 8 receivers. Add ice interception and a pit separately. Keep runout unchanged in #1471. |

## Keep these with the wider model decisions

| Mechanism | Why a local multiplier is premature |
|---|---|
| [Earthquake generation](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1814-L1876) and [ice unloading](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1914-L1984) | At 1,000 m/Myr a 100 kyr interval clears the 25 m slip threshold, while ten 10 kyr intervals miss it each time. The unloading threshold of 100 kPa also discards subthreshold increments. The two sources feed erosion at different times and both limit event counts. Decide how representative events, stress memory and exposure should interact. [#1471](https://github.com/adubey/mantle-bloom/issues/1471) intentionally holds generation fixed. |
| [Strike-slip displacement](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/faults.py#L1587-L1598) | Nearest-cell backtracing can round repeated subcell motion to zero. A correction must transport all affected fields and respect the existing volume balance. Compare marker displacement with the integrated slip on fixed geometry. C only corrects the active interval. |
| [Plate merging](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/merge_split.py#L577-L652) and [docking](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/quad_tectonics.py#L495-L518) | A continuously eligible pair rerolls per step. With fixed probability p, two chances give 2p − p². The size term also counts nodes. Docking draws depend on which cells arrive together and the minimum patch index. [RFC 0008](../../rfc/0008-craton-collision-jamming.md) records the merge limitation. Coordinate with [#1276](https://github.com/adubey/mantle-bloom/issues/1276) and [#969](https://github.com/adubey/mantle-bloom/issues/969) so a changed loss rate cannot conceal a changed birth rate. |
| [Rift thinning](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/rheology.py#L228-L241) and [melt onset](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/lithosphere_plate.py#L904-L945) | At fixed fractional rate r, one unclipped update uses 1 + rΔt, two use (1 + rΔt/2)². Melting, craton resistance, magmatic addition and floors make the threshold outcome consequential. Check the first crossing and the material budget before changing the strain convention. |
| [Heating and crustal melt](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/orogeny.py#L500-L550) | The thermal lag relaxes first. [Melt production](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/orogeny.py#L389-L408) applies the resulting hot zone over the interval. Compare a column that crosses 750 °C late with one already hot. Separately log when the 512-substep flow cap binds as spacing falls. The cap alone is no evidence of instability. |
| [Lake outlet incision](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/hydrology.py#L3012-L3041) | A connected lake's node count sets the artificial breach surge. Refining each wet cell into four quadruples that source at a fixed spilling node. It enters [incision demand](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/river_incision.py#L66-L84), separate from physical discharge. [RFC 0024](../../rfc/0024/experiments.md) already asks whether to keep the surge. Include the area comparison there. |
| [Shore and seabed placement](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L1126-L1225) and [bank fertility](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/geology.py#L217-L238) | Eight-neighbor spreading can shrink inside a fixed radius. Riverbank enrichment spans one neighbor ring. Compare the affected area and sediment travel distribution on the same terrain. Choosing a physical width needs a reference. Group bank fertility with the migrating-river investigation. |
| [Small ice bodies](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/rust/src/ice_step.rs#L866-L890) and [strait refreshes](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/ocean_reuse.py#L93-L99) | Fewer than three domain cells selects uniform ice. Eight shared wet cells qualify a basin for connectivity-triggered ocean refresh. Both guard a calculation that needs enough spatial samples. Hold physical geometry fixed across the thresholds and compare ice volume, discharge and refresh cost before replacing either guard with an area. |
| [Glacial flattening](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L891-L923) | Exchange uses height differences and a neighbor count. [Volume conversion](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/erosion.py#L2507-L2511) already respects area. Compare decay of a fixed-wavelength ridge on multiple meshes with identical ice. Determine the intended smoothing length separately from abrasion. |

## Checks that avoided duplicate work

- [Lake slices](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/hydrology.py#L231-L239) have a capped fallback,
  but the [world default](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/world.py#L657-L668) passes 1,000 years
  [explicitly](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/hydrology.py#L2952). A 1 Myr step on that
  path requests 1,000 slices. The fallback limit of 100 does not describe it.
- The [shelf grounding fix](../../analysis/issue1451/README.md) already reduced
  the reported production versus fixed-250-year ice gap on seed 997271774 from
  −31.4% to −0.26%. The small-domain test above asks a different question.
- [Seasonal sea ice](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/hydroclimate/sea_ice.py#L49-L76) uses degree-days per
  orbit and scales basal loss by orbital duration. [Mantle warm-up](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/mantle.py#L240-L257)
  already averages its exponential over the interval. [Craton formation](https://github.com/adubey/mantle-bloom/blob/9b919ff164bb4443b08c6e1388b6c5565d6b661f/backend/app/cratons.py#L616-L645)
  earns area credit and carries unspent credit subject to a stated ceiling.
  Preserve these as controls.
- [#1097](https://github.com/adubey/mantle-bloom/issues/1097) already records
  coastal rainfall differences between climate densities. A and B have exact
  boundary tests. Neither has been shown to explain that observation.

## Suggested order

Start A, C and D independently. B can proceed alongside A with separate
fixtures, then compare combined climate changes from the same opening state.
E and F can use the same idea of splitting a patch with a fixed weight field,
without sharing model code. G needs a cost comparison. Establish the baseline
for each changed process before combining branches. If only one investigation
is affordable, choose the eruption-count comparison. It directly tests the
difference between a rate and the chance that anything happens during a step.
