# RFC 0016: Land water: a root-zone store, groundwater loss and exchange, and a river inventory

- **Status:** Accepted (revised 2026-12-09 to generalize the scope from one lumped store and lake flicker to a root-zone store, groundwater loss and exchange, and a river inventory, after exploration [#1208](https://github.com/adubey/mantle-bloom/issues/1208); revised 2026-11-27 after RFC 0015 was implemented; revised 2026-11-01 to bound G0 and G1 to liquid land water until RFC 0015 completes; revised 2026-11-01 to permit the interim ledger implementation while G0 remains blocked; revised 2026-10-31 after G0 full-precipitation ledger blocked)
- **Date:** 2026-10-30
- **Revisions:** dated entries, newest first, are in the [Revision note](#revision-note) near the end.
- **Related:** #718 (exploration); #723 (tracking); #1208 (Earth-map exploration that motivates this revision); #725 (G0 river inventory); #731 (overflow routing); #732 (interim glacier ledger); #738 (interim glacier ledger implementation); #751 and #895 (G1b screens); #754 (lake flicker); #867 and #882 (outlet incision bounds and the hosted stop-gap); #680 (standalone follow-up on hold; formerly RFC 0014 G8); [PR #721](https://github.com/adubey/mantle-bloom/pull/721) (RFC 0014 withdrawal proposal); #675 (flicker characterization); #544 (RFC 0015 tracking); #552 (enclosed-basin calving); #1206 (two-layer moisture transport); [RFC 0015](0015-frozen-water-in-physical-units.md) (implemented); [RFC 0019](abandoned/0019-conservative-atmospheric-moisture.md) (withdrawn); [RFC 0022](0022-annual-climate-wind-and-lfpm.md); design principles 1, 3, 4, 5, 6, 8 and 9

## Problem

Mantle-Bloom has no land-water memory, no water-limited plant use and no groundwater loss. In `hydrology.compute_hydrology`, rain on previously wet lake area goes directly to lake supply. On dry area the Fu–Budyko relation immediately partitions precipitation into routed runoff and implied evapotranspiration, using `open_water_evaporation_mm` (300 + 60·T mm/yr) as potential evaporation for land. There is no soil-water inventory, no infiltration, no recharge, and no water leaving a lake or pit except by evaporation and spill. The persisted `soil_depth` is geomorphic regolith thickness, not soil moisture or water capacity.

The climate module recycles a vegetation moisture proxy into humidity, estimated as a biome-weighted share of previous local precipitation. It is not a transpiration flux withdrawn from land storage, and plants are not water-limited. Climate runs before hydrology, so a withdrawn transpiration flux can reach diagnostic humidity only on the next step.

Rivers carry physical discharge in m³/s, but `discharge_m3_s` is a through-flow rate. The water held in each river cell was not represented until RFC 0016's G0 added a conservative per-reach inventory (the `river_water_*` fields of the hydrology cache). `channel_depth` and `channel_width` describe geomorphic incision and width, not the wetted cross-section.

Three observations motivate the revision:

1. **Lake flicker (the original motivation).** Large lakes switch between full and empty within a step ([#675](https://github.com/adubey/mantle-bloom/issues/675), [#754](https://github.com/adubey/mantle-bloom/issues/754)). These events did not identify a groundwater cause.
2. **The Earth-like map after one step (new).** An Earth world built from ETOPO 2022 has no lakes at step 0. After 20,000 years it has hundreds of lakes where Earth has none, a dry Great Lakes region, and tiny discharge at the Mississippi, Ganges and Yellow mouths (see Evidence). The owner's intent is that water should be absorbed by land, plants should grow and transpire it, and runoff should reach rivers with a lag; the Great Lakes do not need to be full at step 0 and can fill as water accumulates.
3. **A first G1b run (new).** The paired screen on windows A, D and E found the one-store treatment "material" in four range arms, but only through window E's connectivity trace, which a ±0.2% runoff sham also moves, and windows D and E did not respond to a 30–50% rise in land rain ([G1b result](../analysis/rfc0016/README.md#g1b-result)).

These are scope-specific omissions against principle 1 (physical processes rather than proxies) and principle 8 (each process follows its own physics). They are not a claim that the model violates whole-atmosphere conservation: diagnostic precipitation is intentionally an external forcing to the terrestrial budget.

### Evidence

The source trace and decision history are in [#718](https://github.com/adubey/mantle-bloom/issues/718). Current hydrology computes source volumes in m³/yr, routes them through the land graph and reports discharge in m³/s. Lakes have a prognostic volume solve and ledger. RFC 0015's physical snowfall, snowmelt, glacier and meltwater accounting is implemented, and RFC 0016's G0 and G1 remain scoped to liquid land water.

**Earth-map exploration ([#1208](https://github.com/adubey/mantle-bloom/issues/1208), [`analysis/issue1208/`](../analysis/issue1208/README.md)).** All runs start from one ETOPO-2022 world (`earth-etopo2022`, SHA-256 `a707bbd6…25b7`) on origin/main `022ac4dc`, are deterministic, and close their lake and land-water ledgers to under 3e-14. The reference stepped save was made with two 10,000-year steps; my control reproduced a different count (316 bodies and 4.36 Mkm² against the save's 282 and 3.5 Mkm²) for reasons not yet found, so comparisons are between arms, not with that save.

| Arm (land lake area is wet land nodes) | Bodies | Land lake area, Mkm² | Change | Ocean discharge, 10⁶ m³/s |
|---|---|---|---|---|
| control, 2 × 10 kyr | 316 | 4.36 | | 1.47 |
| land runoff × 0.5 | 306 | 3.93 | −10% | 0.88 |
| lake loss +0.3 m/yr, water not returned | 285 | 3.63 | −17% | 1.45 |
| outlet cutting allowed for threatened pits (#867's bound) | 284 | 3.54 | −19% | 1.48 |
| outlet cutting allowed for every pit | 250 | 2.87 | −34% | 1.46 |
| lake solve with 100-year slices and no early stop | 316 | 4.36 | 0% | |
| 4 × 5 kyr, 10 × 2 kyr, 20 × 1 kyr | 371, 376, 394 | 6.04, 5.76, 6.11 | +38%, +32%, +40% | |

What this does and does not show:

- **Supply is not the lever on lake extent.** Halving land runoff cuts discharge by 40% and lake area by 10%. A store that only delays water cannot change a settled lake state at all, because at the fixed point supply equals outflow whatever the delay; it changes the transient. Only a loss, such as seepage out of a lake or transpiration from a store, can change a pit's settled balance.
- **Lakes fill fast compared with the lake solve's slices.** From the empty Earth map, lake volume reaches 50%, 90% and 99% of its step-1 value after 1,000, 2,000 and 6,000 years in the default 1,000-year slices, and after 200, 1,200 and 4,700 years in 100-year slices; the two runs end 0.3% apart. For lakes with positive net supply the median fill time is 46 years, 73% fill in under 100 years and 96% in under 1,000 years ([#1208 step 5](../analysis/issue1208/README.md#step-5-lake-fill-times-and-lateral-capacity)). Lake volume also falls by a third between step 1 (423,000 km³) and step 2 (283,000 km³), for a reason not yet found.
- **The lake solve is settled; the step dependence is elsewhere.** A finer lake solve gives the identical lake state. Lake area jumps by about 35–40% between 10 kyr and 5 kyr steps and then stays flat down to 1 kyr, so something refreshed once per step (climate, erosion, breaching or silting) sets a threshold. That cause is not found.
- **The largest lakes sit in basins that real rivers drain through narrow outlets.** In the control these are the Pannonian basin (about 250,000 km², 100 m deep), the Columbia Plateau (about 147,000 km², 761 m deep), two Amazon-lowland bodies and Lower Egypt. Allowing outlet cutting drains Columbia (−72%) and Lower Egypt (−91%) and, for every pit, much of the Amazon lowlands, but not the Pannonian lake (−13% to −15%). Outlet cutting at the #867 bound is an extreme allowance, not a physical rate. The Aral–Caspian region is a real closed basin, so part of the lake area is not spurious.
- **Total lake volume is not the problem on this world.** The control holds about 277,000 km³, within a factor of 1.4 of the Earth's lake volume I recall (unverified here), while its area is 1.6 times Earth's. The 15-times-Earth volume in mature worlds ([#882](https://github.com/adubey/mantle-bloom/issues/882)) is a separate, long-run problem that this RFC cannot yet address.
- **Limits.** One world, deterministic single runs, a lost-water leak arm, one value per knob, a noisy mouth-discharge readout, and a control that does not match the reference save.

**G1b and the older flicker evidence.** The first paired screen ([analysis](../analysis/rfc0016/README.md#g1b-result)) found D's and E's events unchanged to within 0.002% under a 30–50% rise in land rain, and A's event moved by the law's runoff pattern (up to 14%) rather than by storage (the store holds about 0.04% of an event's |ΔV|). The coupled arms raised land rain by 38–51% because the current atmosphere multiplies recycled moisture; only coupling off approximates redistribution. RFC 0019, which was to fix this, is withdrawn, and RFC 0022's linear-feedback precipitation model is accepted. The second G1b run ([#895](https://github.com/adubey/mantle-bloom/issues/895)) never started.

## Proposed solutions

Nature partitions precipitation among interception, evaporation, plant uptake, soil storage, surface runoff, recharge and groundwater discharge. Storage and discharge depend on soil and aquifer properties, topography, river stage and geology. Saturation excess produces surface runoff, and groundwater contributions to rivers depend on hydraulic connection and head. Lakes can gain or lose groundwater depending on local gradients [[Krasnostein & Oldham, 2004]](#ref-krasnostein2004), and storage–discharge relations are not universally linear [[Botter et al., 2009]](#ref-botter2009).

Four findings bear on a model at Mantle-Bloom's resolution and step length.

- **Time scales.** A root-zone store of about a metre reaches a repeating annual balance within a few years, much shorter than the lake solve's 100–1,000-year slices. Groundwater responds more slowly; global analytical estimates give response times of order a century [[Cuthbert et al., 2019]](#ref-cuthbert2019) (secondary sources only; the paper's numbers are not verified here). A linear estimate `S_y L² / (π² T)` with specific yield 0.1 and aquifer half-width 50 km gives 8 years at a transmissivity of 0.1 m²/s, 80 years at 0.01 and 800 years at 0.001 (assumed values). A lag of tens to hundreds of years is therefore resolvable inside a 10 kyr step by the lake solve's slices, and it changes the transient, not the settled state. Capacity then matters through seasonality [[Milly, 1994]](#ref-milly1994), and the non-steady Budyko extensions add a storage term only when storage changes over the interval [[Moussa & Lhomme, 2016]](#ref-moussa2016).
- **Groundwater can be a large loss from a lake.** For four closed or nearly closed lakes in the northeast Twin Cities metro, a USGS groundwater-flow model found that evaporation and lake water flowing to underlying aquifers together accounted for 97 to 100 percent of water losses at White Bear, Big Marine and Snail lakes and 65 percent at Lake Elmo; the release names the aquifer share as the larger loss at White Bear, Elmo and Snail lakes [[USGS, 2017]](#ref-usgs2017). These are small humid-climate lakes in glacial deposits; they are not evidence for large dryland basins.
- **Land models treat groundwater as a separate store tied to rivers and lakes**, in the TOPMODEL lineage and its successors. CLM5, which describes its hydrology in [[Lawrence et al., 2019]](#ref-lawrence2019), replaced an unlimited bulk aquifer with a finite soil column that has a bedrock, zero-flux bottom (from a CESM working-group presentation; the paper's own text is not verified here).
- **Head-resolved water-table models need data Mantle-Bloom lacks.** Mapped water-table depth uses a Darcy-based model with observations, terrain and sea level [[Fan et al., 2013]](#ref-fan2013), and global permeability and porosity maps come from lithology [[Gleeson et al., 2014]](#ref-gleeson2014). Mantle-Bloom has no lithology map, conductivity, porosity or aquifer geometry.

**A. Keep immediate Fu–Budyko runoff and implied ET.** This is the control arm. It cannot test storage, plant water limitation or groundwater loss.

**B. One effective per-node store with saturation excess (the earlier recommendation).** One persistent store per node, filled after ET, with only the excess routed. *For:* a simple test of "water is absorbed first". *Against:* at 10–100 kyr steps the store reaches repeating balance within a few years, so persistence adds nothing; one scalar conflates plant-accessible soil water with deeper groundwater; it has no loss, so it cannot change an equilibrium pit lake; and G1b found no robust effect.

**C. Separate the three processes and test each (recommended).**

- **Part 1, a root-zone soil store with water-limited transpiration.** A seasonal bucket run to its repeating year on dry unfrozen land, as preregistered in G1a, replacing the Fu–Budyko partition there. It delivers "water is absorbed, plants grow and transpire".
- **Part 2, groundwater as an equilibrium loss and exchange.** Seepage out of lakes and pits through the lake bed, returned as groundwater discharge to lower ground. It is derived each step from the state, not stored, because the system is at steady state at these time scales.
- **Part 3, a head-resolved aquifer.** Water-table elevation, conductivity and head-driven flow. Deferred.

*For:* each part has its own mechanism, ledger term and gate; Part 1 follows the owner's stated intent and has a frozen law and a built treatment; Part 2 is the only part that can change an equilibrium lake balance. *Against:* Part 2's conductance has no source-supported global value and Mantle-Bloom has no lithology; the lagged-runoff aspect of the owner's intent cannot be represented at these steps (see Design); and Part 1's effect on lakes is predicted to be small.

**D. A head-resolved aquifer now.** *Against:* no conductivity, porosity or aquifer geometry, and 65 km nodes are coarse for it. Deferred until Parts 1 and 2 show that the missing distinction matters.

**Recommendation: C, phased, only through the gates below.** Part 1 and Part 2 are separate seams and may ship independently. A material result supports a scoped implementation but does not prove that groundwater is the unique cause of any lake pattern or set coefficients. A nonmaterial result rejects that part as a primary explanation for the tested outcomes, not the existence or broader importance of groundwater.

**Out of scope, and why.** Outlet incision (the Columbia, Egypt and Pannonian basins), the step-length threshold between 10 and 5 kyr, and the mature-world lake volume excess are not tested by this RFC. The first two are linked in the evidence above to separate mechanisms and need their own exploration or RFC; this RFC will report their effect on its readouts but not claim to fix them.

## Design

### Boundary and stores


### Stores and the three parts

The sections of this design share one boundary, the liquid land water of G0 and G1, and one ledger. Parts 1 and 2 add terms to it; Part 3 is not designed here.

**Part 1: the root-zone store.** The law is the one frozen by G1a ([analysis](../analysis/rfc0016/README.md#g1a-preregistration)); this RFC does not reopen it. In short, for each dry, unfrozen land node a monthly bucket of capacity `C` is run to its repeating year with Oudin potential demand, FAO-56 water stress `β(S)` and a Köppen transpiration share `f`, and `S` above `C` leaves as saturation excess. Actual evaporation and transpiration are debited once each, from the store plus current rain. The treatment replaces the Fu–Budyko partition and `open_water_evaporation_mm` as land demand on those nodes only.

Changes from the earlier design:

- **The store is not a persistent field.** Because the repeating year is reached within a few years and the step is 10–100 kyr, `S` is a diagnostic of the step's forcing, not saved state. The opening `S` is recomputed from the checkpoint's climate and recorded as an initial inventory, as in G1a. Persistence is reconsidered only if a gate shows a step shorter than a few years must be supported. This removes the per-node save field, its remapping and its old-save initialization from the earlier design.
- **Lagged runoff is representable, as a transient inside each step.** The lake solve integrates in slices of 100–1,000 years (`lake_step_years`), carrying lake state between slices, and lakes fill in a median of 46 years, so a groundwater or soil lag of tens to hundreds of years is visible within a step. Because forcing is constant within a step, a lag changes only how fast a lake approaches its settled level; the settled state is unchanged. The lag of a root-zone store (under a year) is far below one slice and is already equilibrated. A groundwater lag of 100–1,000 years would span 1–10 slices and up to a quarter of a 10 kyr step, so it matters for 10 kyr steps and little for 100 kyr steps. Representing it needs state that persists across slices within a step and, if the lag is long compared with the step, across steps. G2b measured it: the lag changes the transient only (see its result), so no persistent field is added.
- **Transpiration reaches humidity one step later**, replacing `_vegetation_transpiration_source`, as in G1a. The first G1b run showed that coupling to the current atmosphere multiplies recycled water. The coupled arm therefore stays off (control humidity source) until a coupling gate passes against RFC 0022's linear-feedback precipitation model; see G2.

**Part 2: groundwater loss and exchange.** Let a lake at node `i` have wet area `A_i` (m²) and surface level `h_i` (m). In the lake solve, each slice removes a seepage volume

`Seep_i = min( q_i · A_i · Δt , available lake water )`, with `q_i = κ_i · max(h_i − z_out,i, 0)` (m/yr),

where `κ_i` (1/yr) is a lake-bed conductance per metre of head and `z_out,i` is the elevation at which the seepage emerges. Seepage acts on the implicit level inside the lake solve, like evaporation, so it is integrated along the level's path and does not depend on the step length (#757). The water is not lost: it is delivered, in the same slice, as groundwater discharge to the destination node, which is the lake's resolved outlet target (`outlet_target_idx`) when one exists and otherwise the lowest node on the ring of terrain just outside the basin. From there it joins the existing routing. If the destination is ocean, it is booked in `Q_ocean`; otherwise it is an internal transfer. Both choices of destination are design choices to be tested in G3, not literature values.

Part 2 has no persistent state. A lake's seepage is a function of the current level and conductance, so nothing is stored or remapped. A conductance `κ_i` needs a lithology proxy and has no source-supported global value in Mantle-Bloom; G3a must source a range and a proxy or Part 2 stays blocked.

**Scale check (measured on the Earth-map control, [#1208 step 5](../analysis/issue1208/README.md#step-5-lake-fill-times-and-lateral-capacity)).** An upper bound on steady seepage is the lateral flow the aquifer can carry away, `T · (Δh / ℓ) · W`, with `T` the transmissivity, `Δh` the lake level minus the lowest ground within two or three rings of nodes (median 99 m and 240 m, at distances of about 130–200 km), and `W` the perimeter of a circle of equal area. Over the 316 lake bodies, the median body loses 0.1% (two rings) to 0.2% (three rings) of its external supply at `T` = 0.001 m²/s, 1–2% at 0.01 and 11–18% at 0.1; the share of bodies losing at least 10% is 2%, 15–21% and 51–61% at those three values. The transmissivity needed to carry away half of a lake's net supply has a median of 0.13–0.17 m²/s. A definition of head with one ring gave zero for most lakes, because a lake filled to its rim has no head above its outlet, and is not used. These are upper bounds with assumed geometry; the external supply excludes water arriving from upstream lakes, which understates supply for downstream lakes and overstates their share. The earlier statement that node-scale groundwater is a thousand times too weak was too strong: it holds near `T` = 0.001 m²/s but not near 0.1 m²/s, which a productive sand-and-gravel, karst or fractured-basalt aquifer can reach. Part 2 therefore matters where the aquifer is permeable enough, and the same permeable aquifers respond within a few years to a few decades, faster than a 100-year slice. G3 must show that a source-supported transmissivity for the relevant rock reaches this range; otherwise Part 2 is falsified as a lake-balance mechanism.

**Part 3: deferred.** A head-resolved aquifer needs conductivity, porosity and aquifer geometry that the model does not have. It is reconsidered only if G3 shows that the Part 2 loss matters but its destination or head dependence cannot be set without a water table.

### Minimum Viable Solution and fallback ladder

**Phase 1 (MVS), two independent seams.** Seam 1 is Part 1 behind a flag with coupling off: the frozen G1a law replaces Fu–Budyko on dry unfrozen land and the control humidity source stays. Seam 2 is Part 2: conserving lake seepage with the simplest source-supported conductance (one value per node class). MVS gates are conservation, ledger closure, runtime and a clear directional improvement over control on Earth-referenced readouts; tighter Earth matching is a refinement target tracked as follow-up issues.

**Fallback ladder.** Rungs are pre-authorized: stepping down needs no owner decision, and any other change does.

- Part 1: (i) the G1a seasonal bucket with biome transpiration share and its coupled humidity; (ii) the same law with coupling off; (iii) control Fu–Budyko with an added transpiration share of its ET, no store; (iv) no change.
- Part 2: (i) conductance from a lithology proxy with outlet-target destination; (ii) one uniform conductance with the same destination; (iii) uniform conductance with the ring-node destination only; (iv) no change.

### Boundary (carried over)

Diagnostic climate precipitation is an imposed terrestrial input in each arm. Climate remains diagnostic: experimental transpiration is used as a humidity source one step later, and the resulting precipitation may differ between arms. The paired result therefore measures the total effect of the groundwater package, including its climate moisture-recycling path; it does not close atmospheric or ocean water.

**G0/G1 boundary: liquid land water.** Their ledger and treatment cover rain, liquid land reservoirs and the outflows from them. Snow and glacier ice remain outside these gates' boundary, even though RFC 0015's physical frozen-water behavior is now implemented. G0 and G1 results are therefore claims about liquid-water effects, not tests of the frozen-water budget.

The ledger's inputs are `P_rain`, diagnostic rain on land in physical units, and `M_scaled`, the existing model-unit glacier melt. `M_scaled` keeps its routed path in both arms, because the control has it, and is reported separately; it is about 1e-5 of input in the diagnosis windows. It is neither physical melt nor recharge.

Since this boundary leaves physical snowmelt out, G1 under-represents catchments fed by snow. The frozen-precipitation screen below bounds that: for each target lake, measure `P_frozen / (P_frozen + P_rain)` over its upstream catchment and the window, where the catchment is every land node whose `flow_target` path reaches the target component. That uses the existing `is_frozen` partition.

The interim partition and account below remain inert reporting. They have no gate role under this boundary.

RFC 0015's physical precipitation partition and glacier accounts are now implemented. The interim partition and account described here record the diagnostic bridge used before that implementation; they have no role in G0/G1 and must not be layered onto or confused with the production ice ledger. Their earlier bookkeeping did not feed back into ice dynamics, erosion, hydrology routing or sea level. The groundwater treatment remains scoped to liquid water on dry, non-ice land.

For this interim account, use one persistent whole-world balance in m³, not a per-node tracer. The report is whole-world, and released glacier water is deliberately not routed, so per-lake provenance would not change the gate. Initialize the opening balance from the checkpoint's existing model ice volume divided by `hydrology.WATER_TO_ICE`. This makes the legacy ice inventory explicit in physical-water-equivalent units; it is a diagnostic conversion, not a claim that the current ice model has physical mass balance. On each interval, add `P_frozen,retained`, the physical frozen precipitation retained as snow/ice. Release a proportional share of the resulting account balance using the fraction of opening model-ice volume lost to melt, calving, overflow and the depth guard, capped to [0, 1]; split released account volume among those named destinations in proportion to their model-ice outflows. If opening model ice is zero, release zero from the account. The identity is `G₁ − G₀ = P_frozen,retained − R_glacier`. Frozen precipitation that melts on bare ground is a separate immediate outward term, `R_bare_snow`; thus `P_diag = P_rain + P_frozen,retained + R_bare_snow`. Never subtract model-unit melt volumes from physical precipitation.

Book `R_glacier` as a named ledger-only outward transfer, split into meltwater and calving; book bare-ground snowmelt as a separate immediate ledger-only outward transfer. Neither enters runoff, river or lake supply, ocean inventory, `eustasy.trapped_water_volume_m3`, or the ice solver. Closure that includes these transfers is diagnostic bookkeeping closure, not a claim that the released water's physical destination or sea-level effect is simulated. Report them separately; if either is large, the physical water path remains unresolved. The G0 control comparison must show that adding the account leaves lake volume, target-event ΔV, glacier depth and sea level unchanged within replay tolerance.

Keep the current `IceLedger.meltwater_m3` contribution to the control's routed flow unchanged and report it separately as `M_scaled`, the existing model-unit glacier source. It is neither the physical precipitation input nor a term to subtract from `R_glacier`. The control ledger reports its boundary inputs as `P_diag` plus `M_scaled`, with `M_scaled` shown separately; this makes the preserved control source explicit while the interim account closes the missing frozen-precipitation part of the diagnostic budget.

### Per-cell river water estimate

Both control and treatment require a comparable in-channel inventory. For each routed reach, let `V_r,i` be persistent river water (m³), `I_i` its interval-mean inflow (m³/s), and `τ_i = L_i / U_i` its travel time, where `L_i` is the geodesic length of the flow edge (m) and `U_i` is a separately sourced physical reach velocity (m/s). A candidate linear-reservoir law is `dV_r,i/dt = I_i − V_r,i/τ_i`, with reach outflow `Ȯ_i = V_r,i/τ_i`. For constant interval-mean inflow over `Δt` seconds, integrate exactly: `V₁ = V₀ exp(−Δt/τ_i) + I_i τ_i (1 − exp(−Δt/τ_i))`; then book interval outflow as `O_i = V₀ + I_i Δt − V₁`. This makes each reach update conservative; route `O_i` to its downstream reach, lake or ocean. `Q_i L_i / U_i` is only the steady-flow inventory implied by this law, not a sufficient checkpoint-to-checkpoint storage history. Convert annualized model rates to m³/s before the update. Hydraulic geometry relates width, depth and velocity to discharge, but its coefficients vary with channel setting [[Leopold & Maddock, 1953]](#ref-leopoldmaddock1953) [[Singh, 2003]](#ref-singh2003). Manning-based depth estimates require channel width, slope, roughness and uniform-flow assumptions; they can be unreliable at confluences, constrictions and backwater controls [[Neal et al., 2021]](#ref-neal2021).

Do not use `compute_river_speed` as U_i: it is explicitly unitless. Do not treat `channel_depth` as water depth or `channel_width` as active wetted width without an independently justified mapping; they persist as geomorphic fields. Persist one extensive `V_r,i` for each eligible routed reach, including a reach with zero current inflow but remaining stored water; do not use `is_river`, which is a presentation threshold over high-discharge nodes, as the storage mask. Exclude lake and ocean storage already counted in their own reservoirs. Initialize old saves at the registered checkpoint with `V_r,i = Q_i τ_i` where the saved routed flow is positive, zero otherwise, and record this as the starting inventory (not an interval input); thereafter evolve only by the conservative reach law.

The river inventory remains an uncertain, source-supported hydraulic estimate, not a calibrated channel model. `V_r,i = Q_i τ_i` supplies a reproducible checkpoint initialization and steady-flow comparison; only the persistent state updated by the equation above enters the closed budget. G0 must choose and document the physical velocity/geometry method and uncertainty range, demonstrate equal-and-opposite reach transfers and interval closure in the control, and compare at least two plausible parameterizations. Verify the same transfer identity in both paired arms before interpreting G1. If an implementation cannot retain and update `V_r,i` conservatively, no river-inclusive closure or groundwater-effect conclusion is valid; revise the state/routing design before G1.

### Whole-land water ledger

Report all disjoint reservoirs as interval volumes in m³:
- root-zone store `sum_i S_i` (Part 1; a diagnostic of the repeating year, so its interval change is the opening-state difference and is zero in steady state);
- persistent river water `sum_i V_r,i`;
- lake liquid volume and lake ice water equivalent;
- snow and glacier ice water equivalent, only after the frozen-water merge.

For each interval, close `ΔW_liquid = P_rain + M_scaled - ET_soil - T - E_river - E_lake - S_lake_ice - Q_ocean`.
All terms are integrated volumes over the interval. `P_rain` is the arm's own diagnostic rain on land, and residuals are normalized by `P_rain + M_scaled`. `ET_soil` excludes separately reported transpiration `T`; in the control it is the dry-area Budyko ET. `E_river`, `E_lake` and `S_lake_ice` are river evaporation, open-water evaporation and lake-ice sublimation. `Q_ocean` is river export and exported lake overflow. Infiltration/recharge, saturation excess, groundwater-to-river transfer, river-to-lake transfer and lake spill within the boundary are internal transfers and cancel in the total. Stranded overflow is not an allowed sink: it must be zero to the #731 tolerance.

The frozen-water merge replaces this with `ΔW_land = P_diag - ET_soil - T - E_river - E_lake - S_snow/ice - Q_ocean`, where `P_diag` is rain plus snow, `Q_ocean` adds calving, and snow and glacier melt are internal transfers.

The river term must include both estimated storage change and routed loss/export. A change in `V_r` is not an unexplained residual or an additional input. Store-internal transfers must be equal and opposite, and no volume may be counted in groundwater, river and lake reservoirs at once. Record source categories (direct rain, groundwater saturation overflow, scaled melt, and bare-ground snowmelt after the frozen-water merge) through routing sufficiently to report how much of each target lake's supply came from the upstream groundwater treatment.

Lake seepage (Part 2) is an internal transfer from a lake to its destination node and cancels in the total; if the destination is ocean it joins `Q_ocean`. It is booked as a named term in the lake ledger so it can never be mistaken for evaporation, and the destination volume must equal the seepage in every interval.

### Diagnosis gates

Gates run in this order. **Every gate that runs a stepped simulation states its step size and reports at least one other.** The default iteration budget is 3 per gate (one iteration is one code or knob change plus a rerun on the evaluation cohort; noise-only replicates do not count).

**Gate status.** G0, the frozen-precipitation screen and G1a passed and are unchanged. G1b's first run is recorded and read as a diagnosis, not a pass. The second G1b run (#895) is retired. G2, G2b and G3 are new.

**G0 — conservative river inventory and control ledger (passed).** The original text follows, because the other gates depend on its definitions.

**G0 — conservative river inventory and control ledger.** Before the groundwater treatment:
1. Establish and document the river residence-time source and its uncertainty range. Choose at least two source-supported hydraulic parameterizations for `U_i`, calculate `τ_i`, and implement one persistent extensive river-water state per routed reach with the linear-reservoir update above. A derived `Q_i τ_i` snapshot without this state and update is not eligible for the strict water ledger.
2. At the registered diagnosis checkpoints, initialize control river state from saved `Q_i τ_i` and record the initial inventory. Run the current control hydrology through each interval, recording local water input, per-reach inflow, state change, outflow and routed destination. Every reach must satisfy `V₁ − V₀ = I_i Δt − O_i` within floating-point tolerance; internal transfers must cancel globally.
3. Extend the control ledger to groundwater (zero), persistent river water and lake liquid/ice. Reproduce the control on the fixed A/B/C windows with normalized interval liquid residual ≤0.1% of `P_rain + M_scaled`, and stranded overflow at #731's tolerance. Report each river parameterization's effect on its inventory and target-lake supply.
4. Report `P_rain` and `M_scaled` separately, and don't subtract `M_scaled` from any physical term.
5. Rerun the river, cap and velocity arms on the source commit that G1 will use. That commit becomes G1's pin, and its measured target ΔVs replace the registered ones.
6. Run the frozen-precipitation screen on A/B/C on that commit. A window passes at a frozen share of at most 10%. This limit is a design choice set before measurement, not a literature value. A window above it can't answer G1's question under this boundary: replace it, preregistered with its hash before any treatment, or hold it for the frozen-water merge. G1b needs three passing windows.

If the river law, source-supported range, initial-state rule, control comparison or liquid ledger fails, stop before any G1 treatment. Do not substitute a discharge snapshot or an unbooked inventory change.

G0 and the first G1b run used #680's A/B/C windows, replaced by A, D and E and then by the three windows selected in #871, on the replacement checkpoints in [`analysis/rfc0016/README.md`](../analysis/rfc0016/README.md#checkpoint-and-accounting-readiness), because the registered files are lost. Every run report records the saved-world hashes and the pinned production source commit. G2 and G3 use the Earth-map development world instead (see below). Do not use held-out saves to select the river or ET ranges. #680's distinct local porewater and shoreline-exchange screens remain on hold and must not be rerun.


**G1a — pre-register land ET and transpiration response (passed).** The frozen law is in the [G1a preregistration](../analysis/rfc0016/README.md#g1a-preregistration). It is Part 1's law.

**G1b — first paired whole-upstream screen (run; retired as a gate).** The 84-run matrix on windows A, D and E is recorded in the [G1b result](../analysis/rfc0016/README.md#g1b-result). On the owner's #680 rule the package is "material" in four range arms, but each depends on E's trace, which a ±0.2% runoff sham also moves. D's and E's events are unchanged under a 30–50% rise in land rain. G1b is not repeated on the #871 windows, because the screen's coupling arm needs a conserving atmosphere that no longer has an owner, and #1208 found the lake outcomes insensitive to supply (see Evidence).

**G2 — Earth-map screen of the root-zone store (Part 1).**

- **Cohort.** The `earth-etopo2022` world (hash above), a development world; held-out mature saves stay untouched. Control and treatment (frozen G1a central values) with coupling off, paired, on the pinned source commit. Schedules: two 10 kyr steps (the reference save's schedule) and twenty 1 kyr steps, plus four 5 kyr steps because #1208 found the lake count steps up between 10 and 5 kyr. Record the control's reproduction of the reference save's counts or state why it differs.
- **Arms.** The G1a one-at-a-time range arms on `C`, `p`, `D` and `f`, a sham (control with runoff × 1.002 and × 0.998), and a coupling arm (humidity on) reported separately and not counted.
- **Readouts (Earth-referenced).** Lake bodies and land lake area by size class (1–2, 3–10 and over 10 nodes); area within 6° of the Pannonian, Columbia, Amazon-lowland and Lower Egypt basins; discharge into the ocean and at the Mississippi, Ganges, Yellow and Amazon mouths; land ET divided by land precipitation and land runoff divided by precipitation, compared with Earth values that must be taken from a source verified at preregistration; humidity and land rain; the liquid ledger.
- **MVS criteria (all required).** Liquid ledger closes to 0.1% of `P_rain + M_scaled` in every arm; actual ET never exceeds available water; the sham moves no readout by more than its own noise; median step time within +10% of control at density 4; land ET and runoff ratios no further from the preregistered Earth values than the control's.
- **Prediction (preregistered here, a design choice informed by #1208).** The treatment changes land lake area by less than 10% on every schedule, because #1208 found supply is not the lever. A change of at least 10% in two schedules is reported as a finding that revises that reading.
- **Not counted as a pass.** Reproducing flicker events; they are no longer a gate.

**G2b — lag screen (Part 1 and groundwater).** Before any persistent store is designed, test whether a lag changes the settled state or only the transient. On the Earth-map development world, add a linear store between land runoff and lake supply with time constant `τ` of 10, 100 and 1,000 years (a scratch probe, not a candidate model), integrated inside the lake solve's slices, with the water returned in full. Schedules: 2 × 10 kyr and 20 × 1 kyr, at 100-year lake slices without early stop. Readouts: volume and area after every slice, settled lake bodies and area, ocean discharge, and ledger closure. **Prediction (a design choice):** the settled lake area changes by less than 2% for every `τ`, and the time to 90% of final volume lengthens by roughly `τ`. If the settled state moves by 5% or more, the lag matters beyond the transient and the store needs its own persistent state and gate. If neither readout moves, drop the lag from the design and say so.

**G2b result (2026-12-10, [#1208](https://github.com/adubey/mantle-bloom/issues/1208), [`analysis/issue1208/README.md`](../analysis/issue1208/README.md#g2b-lag-screen)).** Run as preregistered on `earth-etopo2022`, origin/main `022ac4dc`, with an empty store at step 1. On 2 × 10 kyr the settled lake area, bodies and end volume are identical to control to four digits for `τ` of 10, 100 and 1,000 years, and the time to 90% of step-1 volume lengthens from 1,200 years to 1,200, 1,300 and 2,700 years. On 20 × 1 kyr the settled area differs by +0.08%, +0.00% and +0.89% and end volume by +1.6%, +0.1% and +2.1%, non-monotonically, while the lake volume in steps 1–10 differs from control by up to a quarter for `τ` = 1,000 years and converges by step 12. Predictions (1) and (2) held; prediction (3), that the store holds under 2% of lake-side water, was ill-posed: a store of constant inflow holds inflow × `τ`, which is 1.7, 17 and 170 times the lake volume for the three lags. **Decision:** the lag changes the transient and the time to fill, not the settled state, so no persistent lag store enters the design. A transient lag is a refinement target for how fast lakes fill after a cold start, such as the Great Lakes, and is reconsidered only if a gate needs the first few thousand years of a run to be right.

**G3 — groundwater seepage screen (Part 2).**

- **G3a, source and preregister.** Before any run, source a conductance range and a proxy for it, and a destination rule, with the sources verified in their own text. Freeze the lake-solve change (the `Seep` term above), its bounds, the destination options, and the readouts. If no source-supported range exists, G3 is blocked and the blocked state is recorded; do not tune a value on the Earth map. The scale check above must be repeated with the sourced range, and the result stated before G3b; a sourced transmissivity below about 0.01 m²/s for the relevant rock blocks G3b.
- **G3b, paired Earth-map screen.** Control against seepage at the low, central and high conductance, with the outlet-target destination and with the ring-node destination, and one arm that does not return the water (as in #1208, to show what return changes). Same schedules, cohort, readouts and sham as G2. Include the 0.3 m/yr uniform loss arm only as a link to #1208.
- **MVS criteria (all required).** Ledger closes to 0.1%, with seepage as a named internal transfer that cancels in the total and the destination volume equal to the seepage; ocean discharge changes by no more than 5% at the central value; no negative lake volume; step time within +10%.
- **Material, a design choice set before measurement.** At the central source-supported value, land lake area falls by at least 15% on the 2 × 10 kyr schedule and on one of the finer schedules, with the large-body count and the named-basin areas reported. #1208's single unreturned 0.3 m/yr loss gave −17%; the threshold is not derived from it.
- **Reading.** If seepage is material and rivers hold, Part 2 is supported for implementation as Seam 2. If it is below the threshold at every source-supported value, seepage is deprioritized as a lake-balance mechanism, not groundwater as a whole. A result that needs an unsupported conductance is invalid.

**G4 — held-out validation (after G2 and G3 settle design and parameters).** At least three held-out mature saves disjoint from all diagnosis and tuning, scored once. Report lake storage and count, land water partition, river discharge, budget residual, and uncertainty. This gate also reports whether the long-run lake volume excess of mature worlds moves, without making that a pass criterion.

**G5 — combined arm (optional, preregistered when reached).** Parts 1 and 2 together, and with the outlet-bound knob from #867, to test whether the removable shares in #1208 add. It is not required for either seam.


### Timestep, bounds, units and knobs

Use physical units throughout: water depth in m, cell area in m², inventory in m³, discharge in m³/s, annual forcing in m³/yr, seepage rate in m/yr, conductance in 1/yr and interval duration in years. Clamp fractions to [0, 1], stores to [0, `C`], seepage to the lake's available water, and all flux volumes to nonnegative values. Bounds never delete water: saturation excess and seepage are explicitly routed.

**Timestep robustness.** Part 1's repeating year makes its fluxes independent of step length once the year repeats, and the interval closes exactly (G1a point 8). Part 2's seepage acts inside the lake solve on the implicit level and is integrated along the level's path; the G3 arms run at three schedules and G2's lake result is read at each. #1208 shows that the lake outcome on this world depends on the schedule through something this RFC does not own, so a gate result at one schedule is not read as timestep invariance. G2 and G3 report each readout at every schedule and flag any sign change.

**Knobs.**

| Knob | Part | Start | Source | Tuning |
|---|---|---|---|---|
| `C`, `p`, `D`, `f` | 1 | G1a values | G1a table (Gupta 2023, FAO-56, Wei 2017; `D` and the desert `f` are design choices) | one-at-a-time range arms on the Earth-map development world only |
| coupling flag | 1 | off | design choice | enabled only after a coupling gate against RFC 0022's LFPM |
| `κ_i` (1/yr) and its proxy | 2 | none yet | G3a must source it | low, central and high arms on the development world; never tuned on held-out saves |
| destination rule | 2 | outlet target, else lowest ring node | design choice | both options in G3b |
| materiality thresholds | 2, 3 | 10% and 15% in lake area | design choices set before measurement | not tuned |

No global capacity, hydraulic roughness, active channel geometry, land-PET coefficient or conductance is chosen by this RFC beyond G1a's frozen values. Storage observations for the upper metre show large variation [[Gupta et al., 2023]](#ref-gupta2023); they are not estimates of combined soil-plus-groundwater capacity. Global recharge and baseflow estimates show that groundwater can matter to rivers, with broad model spread, but are not transferable per-node rates [[Xie et al., 2024]](#ref-xie2024). Keep capacity, demand and conductance separate and tune them only on diagnosis cases. Never tune against held-out saves.

### Save compatibility and expected cost

Part 1 adds no saved field: `S` is recomputed from each step's forcing. Part 2 adds none either; seepage is derived from the lake level and conductance. The only saved water state is the one RFC 0016's G0 already added, the per-reach river inventory, which is conservatively remapped and initialized from `Q_i τ_i` for old saves. The interim glacier-water scalar is as described under Boundary and stays outside eustasy; RFC 0015's physical accounts are not layered under it. If a later gate requires a persistent store, it must be a water-equivalent extensive field, conserved through remapping and initialized to a documented rule; that revision comes first.

Cost: the monthly bucket is `O(N)` per step with a closed-form solve and a repeat-year loop, and seepage is `O(lake nodes)` inside an existing solve. Gates measure the median step time at density 4 against the paired control with a target of at most +10%. Reuse the existing flow graph and routing; do not add a whole-world traversal without measuring it.

## Detailed design (provisional touchpoints)

- `backend/app/hydroclimate/hydrology.py`: `_partition_precipitation_sources` (the Fu–Budyko call that Part 1 replaces on dry unfrozen land, using `breaching.runoff_mm` and `open_water_evaporation_mm`), `compute_hydrology`, `_route_external_water_sources`, and the `lake_open_evaporation_m_per_yr` and `LakeClimate` construction that Part 2 extends with a seepage rate and destination. River inventory and flow-edge geometry already exist (`river_water_*`).
- `backend/app/hydroclimate/lakes.py`: `solve_lakes_prognostic` and `LakeStepLedger` (add a `seepage_m3` term and its destination delivery without double booking), `LakeClimate`.
- `backend/app/hydroclimate/breaching.py`: `runoff_mm` is the control law; leave it unchanged for the control arm.
- `backend/app/hydroclimate/climate.py`: `_vegetation_transpiration_source` and `compute_humidity`, replaced by store-derived transpiration only on the coupling arm.
- `bin/debug/rfc0016_land_store.py` (exists): the G1a treatment. `bin/debug/replay_rfc0016_river_water.py` and `score_rfc0016_g1b.py` (exist): the G1b replay and scorer. `analysis/issue1208/probe_arms.py` (exists): the Earth-map arms, to be promoted to `bin/debug/` with a usage docstring when G2 starts.
- Tests: `backend/unit_tests/test_hydrology.py`, `test_lakes.py`, `test_climate.py`. Add checks for the repeating-year fluxes, nonnegative bounded stores, seepage never exceeding available water, seepage delivered exactly once, and full ledger closure.
- Docs: `docs/simulation-model/lakes-and-rivers.md`, `docs/simulation-model/wind-and-rain.md`, `docs/architecture.md` and `docs/related-work.md` (a land-hydrology paragraph).

## Assumptions and uncertainty

- The target is land-water partition, plant water limitation and lake and river outcomes. Diagnostic precipitation is not an atmospheric water store.
- The Earth-map evidence is one world, one set of deterministic runs, and a control that does not reproduce the reference save. The reasons for that mismatch are unknown and may include a different commit or flags.
- The statement that a delay cannot change a settled lake state is a consequence of constant forcing within a step; it does not hold for the transient, which the lake solve's slices can resolve. A lag changes the settled state only if forcing changes within the step or the step is shorter than the lag.
- Part 2's scale check is measured on the Earth-map control's actual lakes but uses assumed transmissivities, a head defined over two or three rings of nodes, a circular perimeter and external supply that excludes upstream-lake spill. It is an upper bound on lateral seepage, not a prediction, and G3a must redo it with sourced transmissivities.
- The USGS lake-loss figures are from small humid-climate lakes in glacial sediments and come from a model, not measurement; they show that seepage can dominate a lake's losses, not how much a desert basin leaks.
- Potential land ET, store capacity and timing are not calibrated, and `open_water_evaporation_mm` is not a land demand law. Earth global statistics are sanity checks only; lithology, soil, relief and climate differ on synthetic worlds.
- River water storage is uncertain because the model lacks wetted geometry and a physical reach velocity. The inventory is a hydraulic estimate whose uncertainty is explicit and whose changes reconcile with the ledger.
- Because transpiration changes diagnostic humidity and rain one step later, a coupled arm may differ in precipitation. The coupling arm is not a pass criterion until an atmosphere that conserves moisture is available.
- The liquid boundary leaves physical snowmelt out, so spring melt is absent from cold catchments. The frozen-precipitation screen limits where that matters. The interim glacier account is inert reporting, as before.
- Outlet incision, the step-length threshold and the mature-world lake volume are separate mechanisms and may mask or dominate Part 1 and Part 2 effects on lakes.

## Acceptance criteria

Diagnosis gates come first.

- [x] **G0 ledger and river inventory:** the conservative reach-state law and source range are established and the control reproduces on fixed windows with all inventories reconciled, normalized residual ≤0.1% of `P_rain + M_scaled`, stranded overflow at #731's tolerance.
- [x] **Frozen-precipitation screen:** frozen share over each target catchment at most 10% on three windows.
- [x] **G1a ET/transpiration preregistration:** frozen before any paired run.
- [x] **G1b first screen:** run and recorded; read as a diagnosis, not a pass (see the gate text). The second G1b run is retired.
- [ ] **G2 Earth-map root-zone screen:** the MVS criteria above hold on all three schedules, with the sham reported and the prediction (less than 10% change in lake area) recorded against its outcome. Step sizes: 10 kyr × 2 and 1 kyr × 20, plus 5 kyr × 4.
- [x] **G2b lag screen:** the lag arms ran at both schedules with the preregistered readouts; the settled state is unchanged and only the transient and time to fill move (see the G2b result).
- [ ] **G3a source and preregistration:** a conductance range, proxy and destination rule are sourced and frozen, or the blocked state is recorded.
- [ ] **G3b Earth-map seepage screen:** the MVS criteria hold; materiality (at least 15% fewer lake area at the central value on two schedules) is reported with the discharge change. Same step sizes as G2.
- [ ] **Liquid-ledger closure:** root-zone store, river inventory, lakes and seepage close to ≤0.1% of `P_rain + M_scaled` per interval, each volume has one owner, and internal transfers cancel.
- [ ] **Frozen-water merge (RFC 0015 implemented):** add snow and glacier water from RFC 0015's physical accounts, replacing the interim account, close `P_diag` to ≤0.1%, add bare-ground snowmelt to `L_i`, and rerun G2 and G3b to report whether the conclusion changes. This does not block either seam.
- [ ] **Interim account stays inert:** lake volume, glacier depth and sea level match the control within replay tolerance, and the account stays out of eustasy.
- [ ] **Store and seepage bounds:** `S` stays in [0, `C`]; seepage never exceeds available lake water; saturation excess and seepage are routed and delivered once.
- [ ] **ET and climate coupling:** actual ET never exceeds available water; transpiration is in the land sink once and, when coupling is enabled after its own gate, reaches humidity exactly one step later.
- [ ] **Timestep sensitivity:** G2 and G3 readouts reported at every schedule with sign changes flagged; owner-approved tolerance set before the acceptance run.
- [ ] **Held-out validation (G4):** at least three held-out mature saves, scored once.
- [ ] **Runtime:** median full-step time at density 4 within +10% of matched control.
- [ ] **Compatibility:** old saves load with no new saved field; river inventory initialization as in G0; new saves round-trip the river inventory.
- [ ] **Docs:** the three docs pages and the related-work paragraph updated with the implemented seams.

## Falsification criteria

- If no source-supported river geometry or velocity range can be established, the river inventory cannot support the ledger. (Satisfied by G0; kept for any regression.)
- If the ledger cannot close with the store, river inventory and seepage, or its residual changes materially across equivalent schedules, the corresponding part is not a defensible reservoir. Stop before interpreting lake or river outcomes.
- **Part 1.** If every source-supported setting changes land lake area, land runoff ratio and land ET ratio by less than their noise on every schedule, conclude that the root-zone store is not a primary cause of the tested outcomes and consider keeping it only for its plant-water and humidity role. If it improves no Earth-referenced readout, do not ship it as a default.
- **Part 2.** If no source-supported transmissivity for the relevant rock reaches about 0.1 m²/s (the value at which the median Earth-map lake could lose a tenth or more of its supply), or if every source-supported value stays below the 15% threshold in G3b, seepage is not a primary lake-balance mechanism and Part 2 is deprioritized. A conductance that matters only when it is outside its source-supported range invalidates the screen; revise the range and preregister it again.
- If seepage changes lake area but changes ocean discharge by more than 5% at the central value, the destination rule is wrong or the water is leaving the system; fix the destination, not the threshold.
- If the lake outcome is dominated by outlet incision or the step-length threshold so that neither part moves any readout beyond the sham, report that as an inability to test and open a separate exploration for those mechanisms before continuing.
- If a second, separately resolved store (an aquifer with head) is needed to meet both closure and the selected outcomes, revise to include Part 3; do not label a scalar as a water table.
- If no three windows pass the frozen-precipitation screen in a later flicker gate, keep that gate blocked until the frozen-water merge. Do not relax the limit after measuring.
- Do not route or tune the interim account's release to preserve a lake event.

## Revision note

- **2026-12-09 — proposed by [PR #1210](https://github.com/adubey/mantle-bloom/pull/1210) after exploration [#1208](https://github.com/adubey/mantle-bloom/issues/1208).** The earlier version proposed one persistent effective store per node with saturation-excess runoff, tested by a paired whole-upstream screen (G1b) on registered lake-flicker windows. The Earth-map exploration ([`analysis/issue1208/`](../analysis/issue1208/README.md)) found that halving land runoff cuts lake area by 10%, that a lake solve at 100-year slices gives the identical state, that lake area rises 32–40% when steps shorten from 10 kyr to 5 kyr or less, and that letting rivers cut outlets removes 19–34% of lake area and whole basins in two of four named regions but not the Pannonian lake. The first G1b run found D's and E's events unchanged under a 30–50% rise in land rain. RFC 0019, on which the second G1b run depended, was withdrawn. This revision generalizes the scope and replaces the lumped store with a three-part split, keeps G0, the frozen-precipitation screen and G1a, and replaces the flicker windows with Earth-map gates. Impact table below.
  - **Scope.** Previous: one effective per-node store and its effect on registered lake-flicker events. New: a root-zone store (Part 1), groundwater loss and exchange (Part 2) and a deferred head-resolved aquifer (Part 3), each with its own gate. Reason: the stores act on different outcomes and time scales, and #1208 found supply is not the lever on lake extent.
  - **Criterion change — persistent store.** Previous: a persistent per-node groundwater field `g_i` with remap conservation and an old-save zero initialization. New: no saved store; Part 1's `S` is recomputed from each step's forcing and Part 2 has no state. Reason: at 10–100 kyr steps a metre-scale store reaches its repeating year within a few years, so persistence adds only save-format risk. A persistent store returns only through a further revision.
  - **Criterion change — G1b (second run, #895) retired.** Previous: a paired whole-upstream screen on the three #871 windows after the final-pin G0 replay, blocked on RFC 0019's resolution. New: not run; replaced by G2 (Part 1) and G3 (Part 2) on the Earth-map development world, at schedules 2 × 10 kyr, 4 × 5 kyr and 20 × 1 kyr. Reason: RFC 0019 is withdrawn, the first G1b run showed D and E do not respond to supply and E's trace is noise-dominated, and the flicker windows are no longer the target outcome.
  - **Criterion change — materiality.** Previous: ≥10% change in event |ΔV| or a two-consecutive-output connectivity mismatch in at least two of three windows (#680's rule). New: for G3, ≥15% fewer land lake area at the central source-supported conductance on two schedules with ocean discharge within 5%; for G2, a preregistered prediction of less than 10% change in lake area, reported as a finding rather than as a pass or fail. Reason: the outcome of interest is lake and river patterns on an Earth map, and the thresholds are design choices set before measurement, not literature values.
  - **Criterion change — new gates and MVS.** Previous: none for Earth-map readouts, a seeded-conductance loss, or a fallback ladder. New: G2, G3a, G3b, G4 (held-out) and an optional G5, with Seam 1 and Seam 2 and a fallback ladder per part. Reason: RFC lifecycle requires MVS gates and a ladder, and the parts are separately shippable.
  - **Result — G2b.** The lag screen ran on 2026-12-10: no persistent lag store enters the design (see the G2b result under Diagnosis gates).
  - **Criterion change — lag gate (new, after owner review).** Previous: none. New: G2b tests whether a groundwater or soil lag changes the settled lake state or only the transient, before any persistent store is designed. Reason: the owner pointed out that the lake solve runs in 100–1,000-year slices, which can resolve a lag; [#1208 step 5](../analysis/issue1208/README.md#step-5-lake-fill-times-and-lateral-capacity) measured median lake fill times of 46 years and a median lateral seepage capacity of 0.1–0.2% of supply at `T` = 0.001 m²/s but 11–18% at 0.1 m²/s. The draft's statements that lagged runoff is not representable and that groundwater is a thousand times too weak were withdrawn.
  - **Coupling.** Previous: transpiration coupled to humidity in the treatment. New: coupling off by default until a gate against RFC 0022's linear-feedback precipitation model passes. Reason: the first G1b run showed the current atmosphere multiplies recycled moisture.
  - **Unchanged.** G0 and its passed status, the frozen-precipitation screen, G1a's law, the liquid land boundary, the interim glacier account's inert role, the frozen-water merge criterion, the held-out rule and the 10% runtime budget.
  - **Not changed here.** Whether outlet incision, the 10→5 kyr step threshold or the mature-world lake volume excess should be handled by this or another RFC is not decided. Evidence is in #1208.

- **2026-11-27 — RFC 0015 implemented** ([completion PR #1052](https://github.com/adubey/mantle-bloom/pull/1052); tracking #544; scale report in [PR #1051](https://github.com/adubey/mantle-bloom/pull/1051)). RFC 0015's physical precipitation partition, glacier accounts and meltwater routing now exist in production. The RFC 0016 G0/G1 boundary remains liquid land water as designed; its frozen-water merge criterion is now eligible and must consume the production account without double-counting the interim scalar. No RFC 0016 acceptance threshold changed.
- **2026-11-01 — proposed by [PR #743](https://github.com/adubey/mantle-bloom/pull/743) after the owner chose to bound RFC 0016 to liquid land water.** [#732](https://github.com/adubey/mantle-bloom/issues/732) showed that the interim glacier account can't support full-precipitation closure: its terms cancel, so closure can't fail, and its balance and release aren't physical. Debugging traced that to model ice, not the ledger: the account opens 50,000× above the ice that sea level counts, because accumulation is scaled and stock isn't, and model ice loses 2–55× its accumulation per step ([findings](https://github.com/adubey/mantle-bloom/blob/main/analysis/rfc0016/README.md#why-the-account-releases-so-much)). RFC 0015's physical accounts are the real fix, and #554 and most of #544 are still open. G1's treatment only touches liquid water on dry, ice-free land, so this revision makes liquid water G0's and G1's boundary now, and merges glacier ice after RFC 0015 completes. Separately, [#734](https://github.com/adubey/mantle-bloom/pull/734) and [#736](https://github.com/adubey/mantle-bloom/pull/736) changed the control, so G1 pins current source instead of `f4438e1`. See the PR impact table.
  - **Criterion change — G0 closure.** Previous: close `P_diag` plus `M_scaled` to ≤0.1% with the interim glacier account, and G0 can't pass until RFC 0015 replaces that account. New: close the liquid land ledger to ≤0.1% of `P_rain + M_scaled`. Frozen precipitation is outside the boundary. Reason: only this ledger can fail, and only this water enters the treatment.
  - **Criterion change — frozen-precipitation screen (new).** Previous: none. New: before G1, measure the frozen share of precipitation over each target lake's upstream catchment; at most 10% in a window. Reason: a liquid-only store under-represents cold catchments, so a window above the limit can't answer G1's question.
  - **Criterion change — window replacement.** Previous: only for an input or data-integrity reason. New: a window that fails the frozen screen may also be replaced, preregistered before any treatment. Reason: that window can't be tested under this boundary.
  - **Criterion change — lost events.** Previous: none. New: a window whose target event no longer occurs on the pinned source may also be replaced, preregistered before any treatment. Reason: [#736](https://github.com/adubey/mantle-bloom/pull/736) changed the climate noise, and window B's reversal no longer occurs ([results](https://github.com/adubey/mantle-bloom/blob/main/analysis/rfc0016/README.md#liquid-g0-rerun)).
  - **Criterion change — G1 source pin.** Previous: `f4438e1` and the registered checkpoint hashes. New: the commit of the final G0 control replay and the replacement checkpoint hashes. Target ΔVs are those that replay measures. Reason: #734 and #736 moved the control, and the registered checkpoint files are lost.
  - **Criterion change — treatment input.** Previous: `L_i` includes eligible bare-ground snowmelt. New: `L_i` is liquid rain only. `M_scaled` stays routed surface flow in both arms and never enters the store. Reason: physical snowmelt doesn't exist in the model until RFC 0015.
  - **Criterion change — interim account.** Previous: its closure and stability were G0 criteria. New: it stays inert reporting, with no gate role. Reason: closure holds by construction.
  - **Criterion change — frozen-water merge (new).** Previous: none. New: after RFC 0015 completes, add snow and glacier water to the ledger, close `P_diag` to ≤0.1%, add bare-ground snowmelt to `L_i`, and report whether that changes the G1 conclusion. This doesn't block G1 or implementation. Reason: the owner's decision to merge glacier ice later.
- **2026-11-01 — proposed by [PR #739](https://github.com/adubey/mantle-bloom/pull/739) after [PR #738](https://github.com/adubey/mantle-bloom/pull/738) measured the accepted interim account.** The account identity, precipitation partition, control invariance and full-ledger residual with #734 applied pass, but the checkpoint-derived opening balance makes account change exceed retained input by factors of 52, 17 and 25 on windows A, B and C; ledger-only outward release exceeds external input by factors of 7.4, 2.3 and 3.1. The current falsification criterion therefore blocks G0's interpretation of this ledger, although the account remains inert and does not change ice, lakes or sea level. This revision permits the bookkeeping implementation in #738 to land when its identity and control-invariance checks pass, while keeping G0 blocked and prohibiting G1 until RFC 0015 supplies physical glacier accounts and the water path is resolved. The exception is temporary and does not pass or waive any RFC 0016 diagnosis gate.
  - **Criterion change — interim account stability and release magnitude.** Previous: a ledger-only release too large to support the stated G0 interpretation stops G0 and requires resolving the glacier account before proceeding. Proposed: the account implementation may land as inert diagnostic bookkeeping if its identity and control-invariance checks pass; report the balance changes and releases, but treat the oversized release as a failed G0 interpretation. G0 remains blocked, G1 cannot start, and RFC 0015's physical account must replace this bridge before G0 can be passed. Reason: PR #738 demonstrates the accepted ledger identity and unchanged-control behavior while also showing that its diagnostic opening conversion produces releases too large to interpret physically.
- **2026-10-31 — proposed by [PR #733](https://github.com/adubey/mantle-bloom/pull/733) after the G0 full-precipitation ledger was blocked.** The earlier plan required RFC 0015's physical snow/glacier accounts for full precipitation closure and allowed a separately labelled rain-only interim ledger. PR #729's [G0 replay](https://github.com/adubey/mantle-bloom/pull/729) found that the control otherwise reconciles but leaves 5.77% of input stranded in window A, 3.16% in B and 0.11% in C; #731 owns that routing defect. Current glacier accumulation also remains in scaled model units, so diagnostic frozen precipitation is absent from the water ledger. This revision proposes a diagnostic glacier-water account for G0 only: it books physical frozen precipitation, follows fractional losses from unchanged model ice history, and reports released water as an explicit ledger-only outward transfer. It does not route that release or change ice dynamics, sea level or G1. RFC 0015 remains the eventual physical glacier-account replacement and is unchanged. See the PR impact table for affected gates and issues.


## References


- <a id="ref-krasnostein2004"></a>
Krasnostein, A. L., & Oldham, C. E. (2004). Predicting wetland water storage. *Water Resources Research*, 40, W10203. [doi](https://doi.org/10.1029/2003WR002899)

- <a id="ref-leopoldmaddock1953"></a>
Leopold, L. B., & Maddock, T. (1953). The hydraulic geometry of stream channels and some physiographic implications. *U.S. Geological Survey Professional Paper 252*. [doi](https://doi.org/10.3133/pp252)

- <a id="ref-singh2003"></a>
Singh, V. P. (2003). Downstream hydraulic geometry relations: 1. Theoretical development. *Water Resources Research*, 39(6), 1146. [doi](https://doi.org/10.1029/2003WR002484)

- <a id="ref-neal2021"></a>
Neal, J., Hawker, L., Savage, J., Durand, M., Bates, P., & Sampson, C. (2021). Estimating river channel bathymetry in large scale flood inundation models. *Water Resources Research*, 57, e2020WR028301. [doi](https://doi.org/10.1029/2020WR028301)

- <a id="ref-gupta2023"></a>
Gupta, S., Lehmann, P., Bickel, S., Bonetti, S., & Or, D. (2023). Global mapping of potential and climatic plant-available soil water. *Journal of Advances in Modeling Earth Systems*, 15, e2022MS003277. [doi](https://doi.org/10.1029/2022MS003277)

- <a id="ref-xie2024"></a>
Xie, J., Liu, X., Jasechko, S., et al. (2024). Majority of global river flow sustained by groundwater. *Nature Geoscience*, 17, 770–777. [doi](https://doi.org/10.1038/s41561-024-01483-5)

- <a id="ref-botter2009"></a>
Botter, G., Porporato, A., Rodriguez-Iturbe, I., & Rinaldo, A. (2009). Nonlinear storage-discharge relations and catchment streamflow regimes. *Water Resources Research*, 45, W10427. [doi](https://doi.org/10.1029/2008WR007658)

- <a id="ref-milly1994"></a>
Milly, P. C. D. (1994). Climate, soil water storage, and the average annual water balance. *Water Resources Research*, 30(7), 2143–2156. [doi](https://doi.org/10.1029/94WR00586)

- <a id="ref-moussa2016"></a>
Moussa, R., & Lhomme, J.-P. (2016). The Budyko functions under non-steady-state conditions. *Hydrology and Earth System Sciences*, 20, 4867–4879. [doi](https://doi.org/10.5194/hess-20-4867-2016)

- <a id="ref-cuthbert2019"></a>
Cuthbert, M. O., Gleeson, T., Moosdorf, N., et al. (2019). Global patterns and dynamics of climate–groundwater interactions. *Nature Climate Change*, 9, 137–141. [doi](https://doi.org/10.1038/s41558-018-0386-4)

- <a id="ref-usgs2017"></a>
U.S. Geological Survey (2017, September 6). Groundwater pumping and precipitation can affect lake levels in the Twin Cities (technical announcement, citing Scientific Investigations Report 2016-5139). [usgs.gov](https://www.usgs.gov/news/technical-announcement/groundwater-pumping-precipitation-can-affect-lake-levels-twin-cities)

- <a id="ref-lawrence2019"></a>
Lawrence, D. M., Fisher, R. A., Koven, C. D., et al. (2019). The Community Land Model version 5: description of new features, benchmarking, and impact of forcing uncertainty. *Journal of Advances in Modeling Earth Systems*, 11, 4245–4287. [doi](https://doi.org/10.1029/2018MS001583)

- <a id="ref-fan2013"></a>
Fan, Y., Li, H., & Miguez-Macho, G. (2013). Global patterns of groundwater table depth. *Science*, 339, 940–943. [doi](https://doi.org/10.1126/science.1229881)

- <a id="ref-gleeson2014"></a>
Gleeson, T., Moosdorf, N., Hartmann, J., & van Beek, L. P. H. (2014). A glimpse beneath Earth's surface: GLobal HYdrogeology MaPS (GLHYMPS) of permeability and porosity. *Geophysical Research Letters*, 41, 3891–3898. [doi](https://doi.org/10.1002/2014GL059856)
