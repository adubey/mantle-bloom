# Hydrology and glaciation

[Back to the Simulation Model index](../simulation-model.md).

Hydrology is the movement and storage of water on land. Rain and melting ice flow downhill,
feed streams, collect in low areas, and eventually reach the ocean. Mantle-Bloom approximates
this by connecting nearby terrain cells into a graph: each cell is a point in the data, and
an edge says which other cells it can send water to. This works with the irregular cell
layout carried by moving plates.

![A conceptual watershed with callouts for a glacier, basal meltwater river, upper lake basin, spillway between basins, river outlet, and ocean.](../img/issue-514/hydrology-glacier-lakes-river-annotated.svg)

*Conceptual watershed. The arrows trace meltwater beneath the glacier, through connected
basins, and downriver to the ocean. Real drainage is more complex than this scene, and the
image is not a simulation render.*

Real rivers branch, flood, and change their channels at finer scales than this simulation
resolves. **Discharge** means the volume of water passing a place per unit time; the code
records it in cubic metres per second.

The details below use **basin** for land that drains toward one low area, **spill point** for
the lowest route water can take out of a filled basin, and **catchment** for all terrain
upstream of a location. These are useful map-reading terms as well as code concepts.

## Hydrology: rivers and lakes (`hydrology.py`)

This module routes water over the cells that already make up the terrain. Those cells do
not form a rectangular grid, so the code first connects each cell to nearby cells. Water
then follows the lowest available routes, collects in enclosed basins, and adds to the
downstream flow as it moves. The algorithms need connected neighbors (a graph), not rows
and columns: a regular grid is only one way to define neighbors. This module builds its
neighbor graph by finding the nearest cells across the whole planet (`FLOW_NEIGHBOR_COUNT =
8`, the same technique `erosion.py` already uses for its own whole-world slope pass), then
runs the same three algorithms directly on it.

**Persistence comes for free.** A fixed-grid tectonic model has plates moving relative to
its grid, so a persistent field like `channel_depth` needs deliberate semi-Lagrangian
advection every step just to keep following the crust. mantle-bloom's terrain nodes already
rotate exactly with their own plate, so `channel_depth`, `channel_width`, `lake_depth`,
`river_water_m`, `silt_depth` (see [Lakes](#lakes-are-an-explicit-tree) below), and `glacier_depth` (see
[Glaciation](#glaciation-hydrologypy)), stored as ordinary parallel arrays over the plate's cells right
alongside `elevation` itself (see [Why not a grid](foundations.md#why-not-a-grid)), get that same "just
works" persistence for free -- no advection scheme needed, since rotating a plate never
touches those arrays at all. Every cell edit carries them by their `SURFACE_FIELDS` remap
class: preserved where a cell survives, remapped by area, vote or carry where cells merge,
and reset to the field default on a genuinely new cell (generation, boundary advance,
gap fill -- new territory has no history to carry).

`flow_target`/`flow_accum`/`river_speed` are deliberately *not* persisted: recomputed fresh
every step, from that step's real climate -- purely this-step derived quantities, cached on
`World.hydrology_cache` only so a later same-turn caller (rendering) doesn't recompute them
again, the same reuse pattern `climate.compute_climate_cached` already established.
The cratons-first generator makes one zero-duration routing pass to populate that cache at
generation; the first simulation step replaces it with routing from that step's climate.
That pass sets `compute_hydrology`'s `history_years` (default: the step's `years`), the span
the breach budget reads, so pits a humid
basin would long since have filled or cut through drain at t = 0 (#218, see
[foundations](foundations.md)).

**Flow routing is computed once, not twice.** It would be simple enough to compute flow
routing twice per step -- once in `hydrology.py` for the real river_flow/rendering fields,
again inside `erosion.py` for the `water_accum` erosion itself needs -- but flow routing here
has no JIT and is comparatively expensive (confirmed: ~70-100ms on a world with a few
thousand land nodes, a real chunk of a step's total cost), so `erosion.py` computes it once
(`hydrology.compute_hydrology`) and reuses the result for both erosion and
`World.hydrology_cache`, rather than paying for it twice.

**Water units** (issue #355). Physical discharge and erosion-only breach forcing now drive the
river model, river presentation uses physical discharge and physical flow-edge length, and
lake silt reads the physical lake inflow (#363). The legacy route is only a fallback now.
Three kinds of water/forcing move along `flow_target`:

- **Physical water**, in m^3/yr: rain on the lagged wet fraction goes directly to lake storage.
  Rain on exposed dry ground incurs Budyko evapotranspiration and supplies runoff. Rain on
  the opening ice cover joins the glacier meltwater source in full. Bare-ground snowmelt
  joins dry runoff. Dry runoff transit loss is scaled by the dry cell fraction; glacier
  melt and rain on ice use the per-node transit loss. The breach gate preserves
  wet-cell rain as a separate loss-free supply when chained pits merge or pass overflow on.
  `HydrologyFields.lake_external_supply_m3_per_yr` and its wet-rain, dry-runoff and meltwater
  source arrays expose settled external supply before internal lake-to-lake transfers (#587).
  `HydrologyFields.lake_water_ledger` reports storage change, evaporation, overflow leaving lake
  bodies, internal transfers and a pre-routing residual in m³ for this step (#588). The
  residual closes the lake-system balance before exported overflow incurs downstream transit
  loss; `overflow_to_ocean_m3` reports the routed amount after that loss and is not substituted
  into the residual. Routed through-flow plus exported lake overflow is river discharge,
  `HydrologyFields.discharge_m3_s`, in m^3/s.
  River water is also persistent state (`river_water_m`, water-equivalent depth per terrain
  cell, remapped as an extensive field). Each routed reach uses `τ = L / U`, where `L` is its
  flow-edge length and the provisional mean-velocity estimate is `U = 0.19 Q^0.29` m/s from
  Raymond et al. (2012). Residence time is bounded to 1 second–1 year; the one-year maximum is
  an engineering cap for dry reaches, not a measured value. For interval-mean inflow `I`, the
  reservoir applies the exact constant-inflow update `V₁ = V₀ exp(−Δt/τ) + Iτ(1−exp(−Δt/τ))`,
  then routes `V₀ + IΔt − V₁` onward, so a steady reach delivers what `route_downstream` does.
  Each source keeps its own transit loss; water released from storage takes the runoff loss.
  Only dry routed reaches store water. Lake-covered nodes, sinks and flow-cycle nodes pass it
  on at once, so destinations match the plain routing and a volume never sits in two
  reservoirs. Exported lake overflow runs a second reservoir pass after the lake solve, so an
  outlet river holds its overflow's share, with its travel time set by the summed discharge.
  A save with no river state starts from its saved routed discharge times `τ`; that is initial
  state, not interval input. The terrain bootstrap has no interval, so it leaves the state alone.
  `river_water_ledger` exposes network closure and the maximum per-reach update residual, and
  water released from prior storage into a lake is its own lake-ledger source. `land_water_ledger`
  closes rain, melt, dry ET, evaporation, ocean export and river plus lake storage for one
  step and reports any exported lake overflow that could not be delivered to the ocean. A land
  sink or cycle settlement from exported lake overflow is transferred to the ocean when one
  exists (#731); if the world has no ocean node, the remainder is logged with its volume and node.
  Routed external supply that ends at a land sink with no active lake body is reported separately
  as `land_sink_settlement_m3`, using the active lake membership map before the solve. Missing
  supply at an owned lake cell therefore remains a residual.
  The land ledger balances the liquid inflows, outflows and storage terms in water equivalent.
- **Interim glacier water** (`World.glacier_water_account_m3`, `glacier_water_ledger`) tracks
  frozen precipitation and releases in physical m³ of water (RFC 0016 G0, #732). It uses
  opening dry-share snowfall and snowfall on bed-frozen lake cells. The retained share enters
  the balance, and bare-ground snowmelt is booked as outward. A save without a balance
  initializes it from opening glacier ice volume times `RHO_ICE / RHO_WATER`. The account
  releases the fraction of opening ice lost to melt, calving, overflow and the depth guard,
  capped at one. `full_land_water_residual_m3` combines it with the liquid ledger. The
  glacier account supplies diagnostics. Physical routing uses the glacier solver's meltwater.
- **Glacier meltwater** is the ice ledger's per-step volume (`IceLedger.meltwater_m3`: surface
  and basal melt, overflow, ice shed at the depth guard, and snow melting on bare ground)
  divided by the step length (`hydrology.meltwater_m3_per_yr`). Melted ice converts by mass
  (`RHO_ICE / RHO_WATER`). `IceStep.ice_release_depth_m` and `bare_snowmelt_depth_m` record
  each source in metres of ice over its cell. Integrating bare snowmelt over cell area gives
  `IceLedger.snow_melted_m3`. The glacier march sums this share over its intervals and
  extrapolates it at the same rate during settle-and-hold. The balance correction for
  a held glacier changes only glacier release. Calved ice goes directly to the ocean,
  and accumulation stays in the glacier.
- **Glacier drainage** moves ice release and rain on grounded ice to the glacier margin
  before the river and lake passes. Warm-based cells use hydraulic head
  `bed + (rho_ice / rho_water) * thickness`. A minimax flood finds the reachable filled
  level; each warm cell then follows its steepest downhill edge on that filled surface,
  including exposed neighbors, with the flood order breaking flat ties without cycles.
  Cold-based cells
  follow the ice-surface target until they enter warm-based ice or reach a margin. The
  reverse search uses the directed neighbor graph and retains a source at its node when
  it cannot find a margin; an interior cold sink is not an outlet. Ground routing receives
  water on the ice-free side of the margin. Meltwater at a marine margin enters the ocean
  directly and is included in ocean discharge, including when the optional multi-slice river
  march re-routes the terrain. The earlier breach gate uses ice rain as runoff along ground
  paths with transit loss, because glacier routing has not run yet.
- **Meltwater source budgets** report the current step's glacier release plus rain on ice,
  and bare-ground snowmelt, separately. `glacier_meltwater_ledger` and
  `bare_snowmelt_ledger` attribute each source to lake supply, ocean export, transit loss,
  land settlement, and the river storage retained from this step's input. The river ledger
  accounts for water already stored at the start of the step. Glacier input is measured before
  the ice-margin handoff, so its residual also exposes any loss or duplication in that routing
  pass. The source budgets are calculated using the same reach travel times and loss rules as
  the physical river pass. Unresolved ice drainage remains available to ground routing; if that
  fallback later reaches a lake or ocean, it counts as delivered, while the unresolved share is
  reported separately to bound that contribution.
  `glacier_drainage` counts filled warm-based hydraulic-head minima and connected filled
  regions, reports water entering those regions, and reports water with no route to a
  margin. A connected region can contain multiple minima. `warm_thick_surface_melt_m3` records surface melt
  routed from cells whose closing warm-based ice is thicker than 1 km.
- **Liquid water at cold sinks.** Runoff and glacier meltwater supply a lake at a cold
  sink. Its water column can hold liquid water and a seasonal cap (RFC 0015 D4 and D5).
  See [Glaciation](#glaciation-hydrologypy).
- **The breach surge** (`HydrologyFields.breach_surge`) is a spilling lake's erosive forcing,
  sized by the solved lake component's node count (`LAKE_BREACH_EROSION_COEFFICIENT`). It is never
  part of the discharge. Its separately-routed accumulation (`breach_surge_accum`) contributes to
  river erosion only and is cleared on flow cycles.

`route_downstream` reports water's destinations by name: retention, terminal sink settlement,
ocean export, cycle settlement, and transit evaporation. A flow-cycle remainder is still held at
the cycle's nodes for this pass, but callers can inspect that amount instead of treating it as an
ordinary sink. Exported lake water first follows the lake hierarchy; any terminal land volume
without a receiving lake body is credited to the global ocean budget as
`river_water_ledger.unlocated_ocean_export_m3`. This unresolved outlet contributes no spatial
river-mouth discharge. Deferred internal transfers are consumed by the receiving lake in the
normal flush; an exhausted flush raises an error instead of bypassing an untried owner.
A returned cap cycle can export only after that source-to-owner handoff completed a normal
body update and the current governing owner is still full.
If a world has no ocean node, hydrology
logs the remaining volume and node. This keeps the water budget explicit even when the flow graph
contains a spill edge that closes a cycle.

`flow_accum` and `water_deposited` come from the older routing: stacked mm/yr of liquid
precipitation, melt and breach surge, with in-transit evaporation that scales with step
length. They grow with node density as well as with rainfall. Every consumer has moved off
them:

| Consumer | Reads | Moves in |
|---|---|---|
| River erosion | physical discharge on the default-density reference scale + `breach_surge_accum` | #355 step 3 |
| Channel width, river speed, deposition gates and River/Lake Inspector flow values | physical discharge | #355 step 3 |
| Geology's river-mouth resource boost | physical discharge at ocean-mouth nodes | #355 step 3 |
| River selection and server-rendered styling | physical discharge | #355 step 4 |
| River network visibility | physical flow-edge length | #355 step 4 |
| Lake silt | each resolved body's step-integrated supply over its final wet area | #588 (builds on #363) |

No live consumer reads `flow_accum` or `water_deposited` any more; they remain only as the
fallback for hand-built fixtures and caches without `discharge_m3_s`.
The fixed reference cell area maps physical discharge back onto the old accumulated-mm/yr
scale at the default node density, making a fixed catchment independent of mesh density.
Because Budyko runoff is smaller than the old raw-precipitation source, the old numeric
erosion and width-growth coefficients did not preserve the default-density outcomes. Step 5
calibrated `RIVER_EROSION_COEFFICIENT` from 100 to 190 and `WIDTH_GROWTH_COEFFICIENT` from
50 to 75 against young and mature density-4 replays; the measured changes and the decision
to leave glacier coefficients alone are in [issue #355's analysis](../../analysis/issue355/README.md).
The breach surge uses the same reference scale for erosion but never contributes to reported
discharge, channel-width growth, deposition, geology or lake silt.

**The core algorithms**, all operating on the k-NN graph:

- **Basin-spill / spill routing** (`lakes.compute_spill_routing`): where a lake's overflow
  escapes to, and at what elevation, feeding `_compute_flow_direction`'s `should_spill` below.
  Formerly a *separate*, independently-computed multi-source Dijkstra priority-flood over bare
  terrain (`hydrology._compute_basin_spill`/`_basin_spill_kernel`, since removed) -- distinct
  from, and never reconciled with, `lakes.py`'s own catchment+Kruskal depression hierarchy
  (below), which is what actually decides lake *detection*/geometry. The two usually agreed
  closely but were evaluated at different times with different lag and could drift apart step
  to step (confirmed against a real save: a merged lake's own fresh water-balance resolution
  showed it hadn't yet reached its true rim, while the old kernel's stale, one-step-lagged
  threshold said it had already spilled). `compute_spill_routing` instead derives
  `filled_elevation`/`spill_target` directly from `lakes.py`'s own hierarchy -- see
  [Lakes](#lakes-are-an-explicit-tree) below for how, making that hierarchy the single source
  of truth for both where a lake *is* and where its water *goes*.
- **Depression breaching** (`breaching.py`, issue #297): before the hierarchy is built, one
  multi-source Dijkstra from the ocean gives every node the least total climb its water must
  make to reach the sea. Each climb costs the time to cut it: through whatever of the cell's
  loose mobile cover (`mobile_cover_m`) is left below its passage, at the weak-rock rate,
  then bedrock at the cell's own rate (slower on cratons). A channel deeper than the cover
  has already cut through it. Water crosses a cell at its *passage* elevation: its centre minus its
  `channel_depth` and any persisted breach notch, but never below its lowest neighbour.
  A pit is breached when three things hold:
  - its climb fits this step's carving budget: 10-100 m per 100 kyr, from craton to loose
    cover, scaled by step length;
  - every node on its path can be cut down to the pit's level within its own carving limit
    for the step, so a breached pit always drains;
  - it would overflow: the water reaching it, routed with the same per-node river losses the
    lakes use, exceeds the loss of a lake filled to its rim (`ENDORHEIC_DEMAND_FACTOR`), from
    the same seasonal open-water evaporation and ice-season sublimation the lake solve uses.
    Runoff comes from Fu's Budyko curve, and open-water evaporation rises with temperature.
    Steepest descent carries runoff only to the first pit downhill, so each pit hands its
    water on to the pit that steepest descent reaches from where its least-cost path leaves its
    catchment, upstream pits first (`breaching._overflows`, `_spill_exits`). If that spill
    point is at or below the receiving pit's lake level, the two are one lake: the receiver
    takes all the water and the flooded area, and the upstream pit is breached only if that
    lake overflows. Otherwise the upstream pit passes on its surplus, its inflow less the
    evaporation of a lake up to its own spill level. A pit downstream of a chain of pits is
    judged on the river flowing through them, not on its own catchment alone (issue #503).

  Other pits stay closed and are filled as lakes, so dry and arid basins stay real endorheic
  basins. The hierarchy's boundary edges use the notched passages
  (`build_lake_hierarchy(interface_pass_elevation=...)`), and a lake whose outlet is cut to
  its floor and leads lower holds no water. `erosion.py` keeps the notches in their own field,
  `breach_notch_depth_m`, as sub-cell relief, so a breach stays open on later steps. Only the
  passage elevation reads that field: `channel_depth`, which drives the channel boost,
  channel-preferring flow, river evaporation and rendering, records only rock actually carved.
  Both coarsen and merge by max. Channels and notches also fade: sediment and lake silt
  settling in a cell fill them back in (the notch first). Uplift *across* a channel also wears
  it away: how much more a cell rose since the last erosion pass than the cell it drains to,
  as a scarp or bulge rising across the channel's path would. Even uplift raises a channel with
  its banks and leaves it intact. Uplift is measured against `channel_reference_elevation_m`,
  the post-erosion elevation recorded each step. Set `hydrology.BREACH_DEPRESSIONS_ENABLED =
  False` for the old centre-only behaviour.

  <a id="river-substep-arms"></a>
  **Experimental river-substep arms (`river_substeps.py`, issue #867).** Off by default, and
  not a model change: `river_substeps.ARM` is a module knob (like `MARCH_GLACIERS`) that the
  driver `bin/debug/river_substep_arms.py` sets for one process. To run an arm in the full app, set
  `MANTLE_BLOOM_RIVER_ARM` (for example `outlet-bound`) and optionally `MANTLE_BLOOM_DEPTH_CAP_M`
  (metres; lifts `breaching.BREACH_MAX_NOTCH_M` and `erosion.MAX_CHANNEL_DEPTH_M` from 2000)
  before `./bin/restart.sh`; both are read once at import, unset means the production model and a
  bad value raises. The exploration asks whether
  rivers need intermediate chances to incise and reroute inside a 100 kyr step, after #866
  found that lost outlets needed a median 81 m cut while channels on the old route grew 0 m.
  Three arms form an assumption ladder, run from one checkpoint with the same tectonics:
  - *outlet bound*: a pit whose water reached the ocean last step (a threatened outlet, read
    from the previous routing resampled onto this step's nodes) may cut its least-climb route
    at 1 m/yr for the step, stopping at the cut the route needs (`breaching.OutletRelief`:
    the per-node limits and the summed-cost screen are raised for eligible pits only, the
    route stays the ordinary least-climb path, and the water gate still applies; the cost
    screen charges only the climb beyond each node's allowance, with the allowance taking
    the node's loose cover first). At 100 kyr steps the allowance exceeds the per-node notch
    ceiling, so this arm in effect lets every threatened pit with a finite route drain. `:all`
    makes every land pit eligible, which bounds what any incision rule could do.
  - *uplift bound*: the same trigger, with each node's allowance equal to its rise since the
    last erosion pass (`channel_reference_elevation_m`): a river that keeps pace with uplift.
  - *march*: `erosion.apply_erosion` replaces its one-shot river term with
    `river_substeps.march_rivers`, which splits the step into slices. Slice 0 reads the
    opening routing; each later slice re-breaches (with the time left in the step as its
    budget), rebuilds the depression hierarchy and flow directions on the terrain the earlier
    slices cut, re-routes the step's steady sources (dry runoff, meltwater, exported overflow,
    kept on `HydrologyFields.river_source_m3_per_yr` and never saved), and applies
    stream-power incision for its share of the step. The summed demand then goes through the
    ordinary cover-first, headroom-capped pipeline, and the step's drop cap rises to the
    march's own slice-by-slice cut where the valley deepened. Climate, the lake solve and the
    ice solve stay at their opening full-step values, so the water ledger closes on the
    opening routing; the published `flow_target`/`discharge_m3_s` are the last slice's. A
    one-slice march is the baseline bit for bit.
- **Partial-cell lake flooding** (`lakes.CellHypsometry`, issue #297): a cell's elevation is
  its mean, so its ground is taken as spread evenly over `elevation +/- relief`. The relief is
  half the mean height difference to its neighbours, capped at 500 m. A lake floods each cell
  gradually from its lowest ground, and `lake_depth` is the cell's mean water depth (water
  volume / cell area). Flooded area and volume therefore change continuously rather than by
  whole cells. Lake silt settles over the wet area in proportion to each cell's wet fraction.
- **Prognostic lake storage** (`lakes.solve_lakes_prognostic`, issue #588): lakes use real
  water-balance units and integrate water volume, liquid and lake ice together, through the
  timestep over the hierarchy.
  Inflow is the full wet share of precipitation on the lagged wet area (rain plus snow).
  Frozen-season wet snow can join the lake-ice cap; a visibly glaciated cell instead hands
  its cap to grounded glacier ice, with the same water-equivalent mass recorded in both
  systems' ledgers (#990). Dry
  runoff transit losses use a fixed per-node
  fraction at a 100 kyr reference step (`hydrology.river_transit_loss_fraction`), scaled by each
  cell's dry fraction. Glacier melt keeps the existing full per-node transit loss. The breach
  gate applies the same source-specific losses. Wet-cell precipitation travels through lake
  storage without land runoff or transit loss. Each leaf sink is held terminal while external
  supply is routed, so persisted spill state cannot route this step's full inflow past its lake.
  The solve starts from persisted liquid depth plus lake ice, limits evaporation and sublimation
  to the water available, promotes sibling basins when current-step water reaches their saddle,
  and routes only surplus above a rim or depth cap to the hierarchy's receiver. A parent
  supersedes its children as one body, so silt is deposited once from its step-integrated supply
  over its final wet area. Only overflow
  leaving the lake system enters downstream discharge; transfers between sibling basins stay
  internal. `should_spill`, `spill_target`, final water levels and `Lake.is_spilling` all come
  from this solve. The per-step ledger residual is external supply minus evaporation,
  sublimation, exported overflow and storage change; internal transfers are recorded separately
  and cancel globally.
  Lake losses use the sinusoidal seasonal cycle (#608). For a previously wet lake cell,
  hydrology recovers the lagged water-surface elevation from its persisted mean depth and
  `CellHypsometry`, then adjusts the cell's air temperature from bed to water surface with the
  climate lapse rate (RFC 0014 D3, #661). An enclosed lake below sea level uses air temperature;
  only cells connected to the open ocean use ocean temperature. A newly wet cell has no prior
  lake level and uses its bed-level air temperature for this step. `seasonal_fraction_above`
  gives the ice-free share of the year from that water-surface mean and the undamped seasonal
  amplitude (`A_w = A`, selected by G3). `seasonal_open_mean_c` gives the mean temperature
  during that open season. Open-water
  evaporation is `open_water_evaporation_mm(T_open) × f_free`, and ice-season sublimation is
  `0.6 m/yr × (1 − f_free)` (`LAKE_ICE_SUBLIMATION_M_PER_YR`). The two divide the year between
  them, so neither counts the other's season. Both act on the wet area at the solve's implicit
  level, so together they set one balanced level against supply, and the ledger books them
  separately (#757). Only open-water evaporation receives the up-to-30% shallow-margin
  boost (`SHALLOW_EVAPORATION_BOOST`). Dry-land Budyko runoff keeps its existing annual-mean
  potential evaporation. A lake with no ice-free season retains liquid water and balances
  supply against sublimation and overflow. Its cap growth is bounded by the lake-ice model.
  The prognostic solver integrates storage through each timestep, limits losses to available
  water, and books overflow above the rim or tier depth ceiling. Production substeps the
  solve (`hydrology.lake_substeps`, #875): the slice is the step's hundredth clamped to
  [50, 1000] yr — 50 yr at a 5 kyr step, 1000 yr at the 100 kyr production step — because
  losses charged at the end-of-slice level otherwise make one-step volumes depend on slice
  length (#853, principle 3). The count is capped at 100 substeps, so above 100 kyr steps
  slices grow past 1000 yr; convergence is claimed only at or below 100 kyr. Inside the
  solve, a settle-stop lumps the remainder into one slice once two slices move the depth
  field by at most 1e-4 in gross and the active body set is unchanged, and spilling bodies
  are unioned across slices so `is_spilling` keeps meaning "spilled during the step"
  (#506). The unit suite runs the solve unsliced (`hydrology.SUBSTEP_LAKES`, off in
  `conftest.py`, opt-in per test), like the glacier march knob. Tests can request explicit substeps for a finer
  partition. Each slice settles lake transfers and merges before the next slice begins
  (#768). A body receiving a late transfer, or replacing its children after a merge, restores
  the losses already charged to its cells and re-solves the combined available water over
  the same slice duration. Its new evaporation and sublimation replace the earlier charges;
  external supply is added only once. These transfer passes advance no additional time,
  but their receiving bodies still face the slice's full implicit loss balance. A bounded
  pass count exposes unresolved transfers or topology rather than accepting a partial solve;
  its error names the bodies entering and leaving the active set and the deferred leaves.
  Promotion also requires enough stored volume to support a common surface at the saddle;
  checking the floor cells alone can otherwise alternate between a merge and a split.
  That storage test has a relative tolerance of 1e-10, so each body's implicit level solve
  (`_integrate_body_volume`) converges until its storage error (level error times wet area)
  is 1e-13 of its stored volume, or its level is within a few float ulps, not until its
  budget residual is small against the water available. Over a long slice the available water
  is mostly the slice's losses, and a tolerance on it lets a body at its saddle pass the test
  as children but fail it as the merged body (#905). The residual left over is booked as
  loss, so storage plus loss is the body's available water. It is at most the larger of the
  storage tolerance and what the level's float floor leaves. A shallow body far above sea level
  can stop on that floor holding slightly more than its available water (about 1e-4 m³ at
  5,000 m), with its loss clamped to zero. There, the tolerance's margin over the saddle test
  isn't guaranteed. As a backstop, a flush pass that ends with no transfers in flight, in a
  state an earlier pass of the slice ended in, can only repeat. That state covers active and
  refreshed bodies, depths and charged losses, held surplus, capped bodies, owner handoffs and
  rerouted sources. The slice ends on that state and logs a warning.
- **Flow direction** (`_compute_flow_direction`): among each node's k nearest neighbors
  strictly below its own elevation (a downhill candidate), prefers whichever one already has
  the deepest established channel (`channel_depth > CHANNEL_PREFERENCE_THRESHOLD_M`),
  falling back to plain steepest descent only when *no* downhill candidate has a real channel
  yet -- real rivers meander within, and stay inside, their own existing valley rather than
  recalculating the mathematically steepest path every step. This is a mantle-bloom addition:
  distinct from (and upstream of) `erosion.py`'s own `channel_boost`,
  which only affects how *fast* a node erodes once water is already routed there, not *where*
  it gets routed to begin with. A sink is -1 if there's no downhill candidate at all -- unless
  the sink's water surface at the start of the step (last step's `lake_depth`, through
  `CellHypsometry`) has already reached its basin's spill point, or that spill point is at or
  below the sink's own centre (a breach notch cut to the floor), in which case it redirects to
  `spill_target`. After lake integration, final spill edges replace this lagged estimate for
  current-step overflow discharge. Cold nodes route water like any other: a node below `FREEZE_POINT_C` on the annual
  mean isn't a dead end (RFC 0014 D2(b), #539).
- **Spill routing** (`lakes.solve_lakes_prognostic`, issue #588): external sources are first
  routed to hierarchy leaf sinks with those sinks held terminal. The solver advances each
  active body through the step, sends overflow to the hierarchy-assigned receiver, and promotes
  siblings when current water reaches their shared saddle. Transfers into another lake stay
  internal; only overflow leaving the lake system becomes a downstream source. Channel paths
  determine where exported flow travels, while hierarchy membership determines which basin
  receives an internal transfer. Final `should_spill`, `flow_target`, `filled_elevation` and
  `spill_target` come from the resolved body state.
- **Downstream accumulation** (`route_downstream`, public -- `erosion.py` reuses it
  directly): a single forward sweep over land nodes in elevation-descending order,
  accumulating a source quantity (precipitation, for `flow_accum`; eroded material, for
  erosion's own deposition pass) along `flow_target` edges, weighted by a `retain_fraction`
  per edge (deposited locally, e.g. sediment) and, as of the moisture-recycling addition, a
  separate `loss_fraction` per edge (in-transit river evaporation, `RIVER_EVAPORATION_*`) --
  unlike a retained share, a lost share simply vanishes rather than being added to `deposited`,
  since it left as atmospheric moisture rather than staying in the channel. Correct in one
  pass because every node's target is guaranteed strictly lower, so it's always visited
  *later* in this same order.

### Which water below sea level is ocean

`connected_ocean_mask` labels the connected components of below-sea-level cells over the
hydrology neighbor graph. The largest component is always ocean. Any other component is an
enclosed ocean, and ocean too, when it covers at least `ENCLOSED_OCEAN_MIN_AREA_KM2`
(8 million km²). Every other below-sea-level component is land to hydrology: rivers pool there
as lakes and silt it in. `compute_hydrology` passes the cells' accounting areas and last
step's `is_ocean` resampled onto this step's cells (`sample_is_ocean`).

The rule is set by the body's size, not by its share of the largest one (#758). A
15.1 million km² basin of young, still-spreading oceanic crust on seed 910211954 was 4.7% of
the main ocean, so the earlier 5% share rule kept it a lake. It got no currents, ocean
temperature or ocean-strength humidity, and it filled to the 3,500 m sea-tier guard. The lake
model has no circulation or heat capacity for a body that size, so the ocean model is the
closer approximation for its climate. The cost is that its surface is held at sea level, as if
a strait narrower than the node graph joined it to the main ocean, whatever its real sill.
That basin's lowest pass is about 1.4 km above sea level at cell centres.

8 million km² is about half the Arctic Ocean and larger than any of Earth's marginal seas (the
largest, the Philippine and Coral Seas, are about 5 million km²).
On nine mature saves no other enclosed body exceeded 2.4 million km², except a 5.0 million km²
one on a world whose sea level stands at +4,856 m (`bin/debug/survey_enclosed_basins.py`,
`analysis/issue758/`). The rule doesn't test crust. A drowned continental shelf tens of millions
of km² across can split from the main ocean across a one-cell land bridge and rejoin it a step
later; a crust test made it a dry lake at each split, and eustasy moved sea level by 170 m in a
step to refill it.

**Hysteresis.** A component whose area was mostly ocean last step
(`ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION`, one half by area) stays ocean down to
`ENCLOSED_OCEAN_KEEP_AREA_KM2` (4 million km²). A body near the entry threshold therefore
doesn't change class when sea level or a strait moves its area by a few percent, and a sea
that splits off the main ocean stays ocean. The majority test matters because last step's
ocean arrives by nearest-neighbour resampling: a stray cell aliased across a one-cell ridge
must not latch a lake at the lower threshold. Each class change would move the body's whole
volume between the lake and ocean budgets.

**Water at reclassification.** On the step a lake's cells become ocean, whether by this
rule or by a rising sea reaching it, the lake solver exports their liquid water to the ocean
as orphaned storage, booked as overflow to the ocean. The solve opens with liquid and ice
together (#757), so lake ice on those cells goes with their water and is booked as melt in
`lake_water_ledger`. It leaves the trapped-water inventory in the same step and doesn't stay
as lake ice on the ocean. Eustasy then fills
the basin to sea level from the conserved total budget (`World.ocean_water_volume_m3`). Its
seeded ocean mask starts from this step's `is_ocean`, so the basin's volume below sea level
counts as ocean (see
[Eustatic sea level](surface-processes.md#eustatic-sea-level-eustasypy)). Sea level falls
when the basin needs more water than it held and rises when it held more.

From the next step on the basin has the main ocean's climate and hydrology, because every
consumer reads the cached `is_ocean`. (Climate runs before hydrology in a world step, so
the reclassification step's climate still treats it as a lake; the following step's climate
picks it up.) Climate gives it ocean currents, advected ocean temperature and
ocean evaporation (see [climate](climate.md)). Rivers end at its coast, and the coastline
and map views draw it as ocean. Glacier flotation (`ice_sheet.is_grounded`) takes water
depth as sea level minus bed only where `is_ocean`, so ice in a smaller enclosed basin below
sea level rests on its bed instead of calving (#552).

### Lakes are an explicit tree

**Conceptual diagram — catchment floors join at a saddle; a size-limited depth tier can leave the merged lake surface below that saddle, preserving separate child lakes.**

```mermaid
graph TD
    A["Catchment A<br/>minimum floor"] --> M["Merge tree<br/>saddle elevation"]
    B["Catchment B<br/>minimum floor"] --> M
    M --> P["Parent basin<br/>combined catchment"]
    P --> C[Size-based depth cap]
    C --> S[Lake surface below saddle]
    S --> K[Child lakes stay separate]
    M --> O[Spill / downstream basin]
```

The merge tree records nested catchments, floor minima and saddle elevations. Lake depth tiers
cap depth by basin size; a capped surface below the saddle does not inundate the higher
catchment, so child lakes remain separate. The sketch shows topology, not a numeric elevation
profile.

**Lakes are an explicit object tree (`lakes.py`, not `hydrology.py`)**, replacing an earlier
flat per-node flood-fill design (`update_lakes`/`_flood_fill_lake_extent`, since removed).
That design fixed a real bug of its own (letting every previously-wet node, not just the
literal sink, carry its own depth forward and become a flood-fill seed -- see the surrounding
history preserved in `hydrology.py`'s own module docstring), but even with two added rate
limits (a hop budget on growth into new territory, a hard cap on per-node depth change per
step) it only bounded how *fast* a lake's flood-fill could grow, not whether it ever reached a
real equilibrium: a sufficiently large, gently-sloped catchment could keep creeping outward
step after step without ever stopping. `lakes.py` instead computes each basin's actual
floor/rim geometry directly, so a lake's maximum extent is known immediately rather than
discovered incrementally, which is what actually fixes that runaway-growth failure mode.

The core data structure is `lakes.Lake`: an n-ary tree built by `build_lake_hierarchy`, a
two-phase algorithm -- a "depression hierarchy" / "watershed by immersion" technique (Barnes et
al.'s fill-spill-merge family), adapted from a regular grid to this codebase's k-NN graph
(with `hydroclimate/_lakes_rust.py` accelerating component grouping, steepest-descent catchment
roots, Kruskal merge-event ordering, and multi-member volume integration in Rust with a
transparent pure-Python fallback controlled by `MANTLE_BLOOM_DISABLE_RUST=1`):

- **Phase 1** assigns every node to the catchment of the true local minimum its own *pure*
  steepest descent (not `_compute_flow_direction`'s channel-biased version -- a routing
  concern, orthogonal to basin geometry) eventually drains to, or marks it as draining
  straight to the ocean if that chain never passes through a land local minimum first. Without
  this phase, a naive merge over every raw graph edge would wrongly treat every intermediate
  ridge/rim node passed on the way down to the ocean as its own trivial one-node "lake"
  (confirmed directly during development). Every genuine catchment gets a leaf `Lake` eagerly,
  not lazily on first merge -- a catchment that never merges with anything (a real, fully
  enclosed endorheic basin with no ocean anywhere reachable) would otherwise never get a `Lake`
  object at all, despite being exactly the "no known spill, could fill indefinitely" case this
  needs to represent.
- **Phase 2** walks catchment-boundary edges (weighted by `max(elevation[i], elevation[j])`,
  the saddle/col height a path between them is forced to cross) in ascending order,
  union-finding catchments together -- Kruskal's minimum-spanning-tree construction, except
  the "tree" being built is the *merge tree* of the elevation field itself. A lake's own
  `max_depth` is just the elevation of the very next merge event it takes part in, whether that
  unions it with a sibling lake (creating a parent, whose own `min_depth` is that same
  elevation -- "the point where the basins split") or with the ocean (finalizing it as a root)
  -- both are "reaching the top of the basin," one spilling to another basin, the other to the
  sea.

Each step, `compute_hydrology` builds this hierarchy fresh from current hydraulic terrain
(`lakes.build_lake_hierarchy`, using closing glacier surfaces when enabled and rock-bed
sub-cell relief) and reuses the same tree for initial routing,
lake integration and final spill metadata. External sources route to leaf sinks with those sinks
held terminal. `lakes.solve_lakes_prognostic` advances stored volume through the timestep using
an implicit update for evaporation and sublimation. It promotes siblings when the integrated
water reaches their shared saddle, and splits a merged body when its level falls below that
saddle. Spills go to the hierarchy-assigned receiver, independent of the channel that later
carries exported overflow. No cross-step `Lake` registry is needed: continuity comes from
persisted per-node `lake_depth` and `lake_ice_m`, not matching freshly rebuilt tree objects by
member overlap.

**Lake ice is a separate water-equivalent reservoir (RFC 0014 D2(c), #632, #757).** `lake_ice_m` is a persistent extensive surface field, stored apart from liquid `lake_depth`. Floating ice displaces its own mass of water, so the lake solve opens each step with liquid and ice together as one water column, and charges open-water evaporation and ice-season sublimation against that column. The readers of last step's lake before the solve (wet area for rain, water-surface temperature, spill routing, river reaches, the breach surge's lake size) read the same column, so a lake frozen to its bed still counts as a lake. `advance_lake_ice` then splits the solved column between ice and liquid. The ice layer's thickness integrates Stefan growth, snowfall, melt and sublimation from its prior thickness (`dh/dt = q/h + snowfall − loss`). Physical thickness is capped at 2 m (the 0.917 ice-to-water density ratio converts this to 1.834 m water equivalent) and by the column itself, so a cell the solve leaves dry keeps no ice. At production rates the layer settles within about a century, so a step of millennia ends it at equilibrium whatever its prior thickness. Only the net exchange between ice and liquid is booked per cell, as freezing or melting, so `freezing_m3` and `melting_m3` are far smaller than the gross seasonal throughput booked before #757; compare them only across builds on the same side of that change. Sublimation is booked once, by the solve, which keeps it in one water balance with evaporation and supply (#754). `lake_water_ledger` reports liquid and ice storage changes, evaporation and sublimation, and closes the liquid and ice sub-budgets separately as well as combined. Sublimation sits in the liquid budget, because ice lost at the surface is replaced by liquid freezing beneath. The 2 m cap is an owner-selected empirical assumption for non-permafrost lakes, not a ground-heat or permafrost calculation. Existing saves default the field to zero through the surface-field registry.

**Lake caps hand off to glaciers by mass ([RFC 0015 D4](../../rfc/0015-frozen-water-in-physical-units.md#d4-lakes-that-freeze-and-lakes-under-ice-with-rfc-0014)).** Snow over the wet fraction during freezing conditions adds to the cap within its thickness and water-depth bounds. The remaining wet precipitation supplies the lake. Snow on a cap frozen to bed can feed the glacier. A visible glacier takes the cap it covers, and a bare cap frozen to bed joins the glacier when the glacier's accumulation at that thickness covers its melt. The transfer clears the cap and converts its water-equivalent depth to physical ice depth using the ice-to-water density ratio. The lake ledger reports the water-equivalent volume leaving, and the glacier ice ledger reports the matching volume of ice received.

Visible glacier ice raises the terrain used for the lake hierarchy, hypsometry, and flow directions. Its surface can form a spill pass, while its footprint contributes no lake volume or wet area. Precipitation uses the opening geometry, and the lake hierarchy and liquid routing use the closing glacier surface. The [D4 diagnosis](../../analysis/issue990/README.md) found that opening geometry left more than 1% of global liquid lake volume under newly advanced ice in a single step. The closing geometry makes the lake solve move that displaced water through storage or spill in the same step. When every cell in a closed basin is glaciated, its overflow enters downstream routing at a leaf sink.

**Lakes accumulate silt.** `silt_depth` (a persistent per-node field, carried exactly like `lake_depth`) is a
small volume fraction (`SILT_ACCUMULATION_COEFFICIENT`, m^3 of silt per m^3 of water) of each
resolved body's step-integrated supply, settling once over its final wet area. A body's supply
is the external water reaching its own leaves plus overflow that entered from another final
body, so a spilling lake silts from its through-flow. Water counts once, on entering a body
(#693): transfers between a final body's own children are not supply, closed loops between
final bodies cancel, and each body's supply is bounded by the world's external supply for that
step, because a transfer can carry released storage as well as this step's water.
Water ledgers still book every transfer; only silt reads this count.
Because it's sized in m^3/yr, a catchment silts the same at any node density, and the breach
surge never reaches it (#363). The coefficient keeps the total silt laid down under the
earlier model-unit rule, which read `water_deposited`, on a reference replay
(`analysis/issue363/`). That old rule gave a spilling lake almost no silt beyond the surge. `erosion.py` folds each
step's `silt_deposited` straight into real terrain `elevation` (like every other deposition
pathway), so `build_lake_hierarchy` builds every hierarchy from bare `elevation` -- last
step's fill is already baked into it, no separate `elevation + silt_depth` effective floor
needed -- a small, low-inflow lake can plausibly silt in entirely over a long enough run: once
its floor has risen to meet the surrounding rim, it stops registering as a local minimum at
all (steepest descent no longer sees a depression there), and the lake disappears outright,
exactly the "reaches ground level" case a lake should eventually hit.

**Cold lakes keep their water.** The prognostic lake solver integrates a lake the same way whatever its
temperature: inflow, storage and spill continue under ice, as in Lake Untersee, Antarctica,
which has been ice-covered for centuries yet holds a 169 m deep basin fed by glacier melt
(RFC 0014 D2(b), #539). Every lake also silts from its resolved inflow. Seasonal ice cover
uses the D2(a) proxy above; physical lake ice is stored separately in the bounded D2(c)
reservoir described above.

### Lake vs. sea tiers: numerical depth guards by size

The model has a tier-specific depth guard based on the size of the land area draining into a
closed lake. This keeps small ponds and broad inland seas from being treated as the same
feature. The 1,800 m lake-tier and 3,500 m sea-tier values are numerical guards, not validated
physical depth limits. When a guard routes overflow, the solver emits one aggregate warning
for the step with the number of bodies and gross overflow by tier; the overflow remains booked
through the lake hierarchy and water ledger.

Before this, a closed basin's only depth limit was its own real geological rim (`max_depth` --
unbounded for a genuinely endorheic basin) -- so a large, gently-sloped drainage catchment
could keep filling for hundreds of My with nothing to say "this is now physically implausible."
Confirmed directly on a 286 My save (seed 931964976): the largest closed basin had grown to
~4.84M km^2 and 4,626 m deep, sitting right at its own real spill point -- 13x the Caspian
Sea's actual area and 4.5x Lake Baikal's actual (the real deepest lake's) depth. `lakes.py`
also had no notion that a basin this size should behave any differently from a five-node pond,
climatically or visually.

`lakes._classify_tier(members, prev_lake_depth, node_area_km2)` decides, per lake, per step,
whether it counts as **sea tier**: its own *prior* step's flooded extent (not the depth this
step is about to compute -- the same "read the already-persisted array" idiom `_already_merged`
uses for connected-water checks, avoiding a chicken-and-egg loop) covers at least
`SEA_MIN_FLOODED_AREA_KM2` (200,000 km^2 -- between the historical Aral Sea and the Caspian).
`node_area_km2` is derived once per call from `4*pi*R^2 / len(elevation)`, not a node count, so
the threshold is resolution-invariant without threading `world.node_density` into a module that
otherwise takes only bare arrays. Each tier gets its own numerical guard, combined with the real
rim by `solve_lakes_prognostic` (`cap_level = min(rim_level, floor + tier_depth)`) --
`LAKE_MAX_DEPTH_M` (1,800 m) for an ordinary basin and `SEA_MAX_DEPTH_M` (3,500 m) once
promoted. These are not observationally calibrated thresholds; G4 on three diagnosis saves
found repeated overflow on two of them. The owner retained them only as guards with warnings
(RFC 0014 D4, #553).

**Depth caps create overflow and can unmerge bodies.** The cap applies to every active body,
leaf or merged parent. If a capped lake cannot hold its integrated supply after evaporation, the
surplus leaves through its hierarchy outlet. If a merged body's level falls below its saddle,
it splits into its children without resetting their stored volumes. Sibling transfers enter the
hierarchy-assigned receiver and are booked once; the per-step ledger records those transfers
separately from external sources, evaporation, exported overflow and storage change. A basin
capped below the saddle it shares with a sibling full to that saddle cannot merge with it, and
each would spill to the other. The return flow's route depends on which body runs first, and
bodies run in descending floor order. If the capped basin runs first, the surplus leaves through
its outlet target. If the full sibling runs first, the surplus is held in the step's last
integration slice and exported once at the sink of the leaf that holds the capped basin's outlet
target, rather than resent on each zero-duration flush pass. Held surplus returns to the flush if
either body splits or merges away, since a split can leave a child with room (#696). A body
counts as spilling, and hands water to another body, only when its overflow in a slice exceeds
1e-9 m³. A smaller remainder is round-off at its cap and leaves at its outlet target. Otherwise
breached sibling pits, which store nothing, would pass it back and forth on every flush pass
without either being marked capped (#959). This is the
prognostic D1b path in RFC 0014 (#588), which replaces balanced-level resets and last-step merge
pins. Unit tests cover merge, split, cap overflow and budget closure.

**Sea tier reaches climate and rendering, not `hydrology.is_ocean`.**
`solve_lakes_prognostic` returns
a new `(N,) bool` `lake_is_sea` array (`HydrologyFields.is_sea`, same "recomputed fresh every
step, no persistent identity" contract as `lake_depth` itself), true for every currently-wet
member of a sea-tier lake. `climate.py`'s `_land_moisture_source` picks
`SEA_EVAPORATION_FRACTION` (1.0 of open-water humidity at the cell's air temperature, double
`LAKE_EVAPORATION_FRACTION`'s 0.5) over a sea cell, so a large enough basin
now visibly drives more downwind humidity -- the "generating humidity" a real inland sea does.
`render_image.py` draws a sea cell in a distinct, more saturated `SEA_COLOR_RGB` (both the
Biome/Combined grid and the Elevation/Plates lattice), with its own Combined-view alpha id
(`COMBINED_SEA_ID_CODE`) and legend row ("Salt Sea") for click-to-highlight. Deliberately
**not** folded into `hydrology.is_ocean`: no ocean currents, ocean-temperature advection, or
pelagic biome classification -- a sea tier basin is still a closed body, just one with
sea-strength evaporation and a sea-blue tint, not the connected-ocean machinery a genuinely
open, current-driven body assumes. `is_sea` isn't a value persisted on the plates themselves
(unlike `lake_depth`/`channel_depth`) -- both climate.py and render_image.py resample it from
`world.hydrology_cache` per call (`hydrology.sample_is_sea`), the same up-to-one-step-stale
tolerance and all-False-fallback contract `hydrology.sample_is_ocean` already established for
`is_ocean`.

A river's own `flow_target` can point at a node that's genuinely part of a lake (real inflow),
but a flooded node is never itself classified `is_river` -- checked against this step's
*final* lake extent, after `lakes.solve_lakes_prognostic` runs, not the flat land/ocean split alone -- so a
river's own classification ends at the lake's shore rather than jumping straight across the
water to whatever's on the far side, even though the water itself (`flow_target`/`flow_accum`)
still routes only the spill overflow downstream when the lake is spilling.

A spilling sink's `flow_target` is the node beyond its lake's rim (`spill_target`), or, in a
lake united within the step, that lake's lowest sink. That edge can span the whole lake, so it
isn't drawn as a straight line (#520). `hydrology.flow_segments`, which the map
(`render_image._draw_rivers`) and the River Inspector both use, draws such a spill hop
(`HydrologyFields.should_spill`, between nodes that aren't k-NN neighbours) along its spill
path: the fewest neighbour edges that never rise above the lowest pass between the sink and its
target. Across a basin with no visible water, the river is drawn through it. Where the path
reaches visible lake water, it's drawn only up to the water. `group_rivers` then ends the
upstream network there, with `mouth_type` `"lake"`, and the outflow is its own network
starting beyond the rim. The map's downstream fill-in (`_extend_drawn_rivers_downstream`)
stops at that mouth too, so a hidden outflow network isn't drawn. The search follows k-NN edges
in both directions, since the way over a rim may exist only as a reverse edge. It gives up
once the pass would climb more than `breaching.BREACH_MAX_NOTCH_M` above the sink's routed
spill level (`filled_elevation`), or after `SPILL_PATH_MAX_NODES` nodes, and a hop with no
spill path keeps its straight segment. Both searches are numba kernels
(`_spill_pass_level`, `_fewest_hops_path`). The paths are worked out once per
`HydrologyFields`, on first use, for every river hop (`_SpillPathCache`), and aren't saved
with it. A network's
`length_m` sums the drawn segments. Routing, discharge and lake inflow are unchanged.

**A spilling lake erodes its own outlet hard**, proportional to the lake's own surface area,
not just the ordinary precipitation-driven flow passing through that one channel node. Once a
sink's `should_spill` fires in `lakes.solve_lakes_prognostic`, `compute_hydrology` adds an extra
term into `water_source` right there -- `LAKE_BREACH_EROSION_COEFFICIENT` times the node count
of that solved lake's connected component (`_lake_component_sizes`, a union-find grouping over
the same k-NN graph flow routing uses; no separate "physical area" concept exists elsewhere in
this codebase, so node count is the same implicit area proxy `flow_accum` itself already
relies on). That extra term then rides `route_downstream` downstream through the whole outflow
channel exactly like real precipitation would, so it's already fully picked up by erosion.py's
existing river-erosion and channel-growth formulas with no changes needed there -- both
channel_depth and channel_width grow from it automatically. This models a real phenomenon a
plain per-node flow_accum can't: a large standing lake finding an outlet carries far more
erosive force at that point than an equivalent ordinary river of the same instantaneous
discharge, because the whole reservoir sits behind a narrow breach rather than just whatever
rain fell immediately upstream this step -- confirmed directly against a real generated world
that a several-hundred-node lake's breach source (in the low millions) dwarfs the handful of
millimeters of ordinary precipitation reaching that same point, carving its spillway down
hard rather than leaving a shallow, precipitation-scale groove.

That same surge is also added directly at the lake's own rim member (`Lake.outlet_node_idx`,
exposed by `lakes.compute_spill_routing` as `rim_node_idx` alongside `spill_target`) -- not
only at the sink it's routed from. The sink's own `flow_target` jumps straight to
`spill_target` (the node on the *far* side of the governing boundary edge, outside the lake
entirely), never actually passing through the lake's own rim member at all, and which of the
edge's two members is the higher one -- the real bottleneck a spillway has to cut through -- is
roughly a coin flip (confirmed directly with a small synthetic basin). A sink-only surge left
the true dam untouched, and its `max_depth` fixed, whenever the lake's own rim happened to be
that higher side: the lake could spill for the rest of a run without its cap ever dropping,
since `build_lake_hierarchy` recomputes that cap fresh from `elevation` every step. Injecting
the same term at both members erodes the true bottleneck regardless of which side it's on,
which is what actually lets a long-spilling lake grind its rim down and, given enough
simulated time, drain.

**Channel width** (`channel_width`, grown in `erosion.py` alongside `channel_depth`) is a
mantle-bloom addition: standard hydraulic-geometry scaling (width ~
discharge^0.5, the same discharge exponent `RIVER_EROSION_COEFFICIENT`'s own stream-power law
uses) but with no slope term at all -- width is driven by how much water passes through, not
by gradient, so a slow, wide lowland river and a narrow, steep mountain torrent can carry
comparable discharge without needing comparable width. Persistent, monotonically non-
decreasing, capped at `MAX_CHANNEL_WIDTH_M`, the same shape `channel_depth` already has,
rather than a stateless function of the current step's flow alone -- a river that temporarily
dries up doesn't instantly narrow either. Drives both river rendering's color/width blend and
the hillshade-carved-canyon effect below (issue #190) -- not surfaced in the River Inspector's
own per-river stats (`hydrology.RiverInfo`), which stays flow/topology-only.

**Rendering.** Both baked directly into the existing elevation/plates/platesDetail views
(no new map-view mode or API surface needed): lakes are always visible, with no separate
overlay toggle needed. Lake cells use
a muddier, less-saturated blue than open ocean (`render_image.LAKE_COLOR_RGB`) via the same
nearest-neighbor grid resample `_render_grid_arrays` already does for elevation/plate_id
(`plates.collect_all_lake_depth`, index-aligned with `plates.collect_all_points`'s own
output so both can share one `SpatialIndex` query). Rivers are drawn as short line segments, one
per drawn `is_river` node to its own `flow_target`. Which segments and how they look is
`render_image._rivers_to_draw`. Every map view that draws rivers, including animation frames,
keeps only the `hydrology.group_rivers` networks that `_river_network_is_drawn` accepts: mouth
discharge (`RiverInfo.flow_rate`, the figure the River Inspector shows) above the fixed
`RIVER_VISIBLE_MIN_FLOW_M3_S` floor of 10,000 m³/s, so the map shows major rivers rather than
every qualifying stream (issue #508). The floor is physical and independent of node density,
unlike the network-rank cap it replaces (`RIVER_DRAW_MAX_NETWORKS_BY_NODE_DENSITY`/
`RIVER_DRAW_MIN_FLOW_BY_NODE_DENSITY`), and there is no limit on how many networks pass it. It
reads the mouth, so a major river's headwaters stay drawn, and a river that loses water to
evaporation can peak above the floor upstream yet stay hidden. A dry world may draw no rivers.
The Elevation, Biome and Elevation & Biome maps also hide short networks (see the River
Inspector's length cutoff below); the Plates views don't. Within those networks, a node needs
a real downstream `flow_target` and a `channel_width` past the small
`RIVER_VISIBLE_MIN_WIDTH_M` creek floor. Downstream of a drawn segment, `is_river` nodes below the width floor are drawn too, to
the river's mouth, at the width of the drawn reach above them
(`_extend_drawn_rivers_downstream`): a river's last cells before the coast are often new or
reset cells whose channel is still narrower than the floor, and the line used to stop one to
three nodes short of the sea (issue #503). A node drawn in its own right keeps its own width. Color and line width are driven by two different, deliberately decoupled measures of "how
big". A third measure decides whether a segment is drawn as water at all (see "Canyon
headwaters" below).

- **Color** is a *percentile rank* of `channel_width` among this same render's own currently-
  drawn segments (`render_image._percentile_rank`), not a fraction of any fixed physical or
  per-network scale -- both were tried and rejected (see issue #190's discussion): `is_river`
  already only selects each catchment's own highest-flow tail, so most drawn segments sit close
  to whatever fixed denominator you pick, reading as uniformly bright with barely any visible
  head-to-mouth gradient. A percentile rank is spread evenly from `RIVER_COLOR_BLEND_MIN_FRACTION`
  (this render's own narrowest visible channel) to `RIVER_COLOR_BLEND_MAX_FRACTION` (its
  widest; 0.7 rather than full color, which glowed against dark land, issue #933) by construction, while
  staying exactly monotonic in `channel_width` -- so a real confluence (a genuine local width
  increase) still visibly brightens everything downstream of it toward the river-blue overlay
  color.
- **Line width** is a percentile rank of physical discharge instead, floored at a much steeper
  `RIVER_WIDE_MIN_PERCENTILE` (only a genuine top few percent of drawn segments ever widen past
  1px). Discharge, not `channel_width`, because `channel_width` only ever grows (see
  `erosion.py`) and, confirmed directly against a real 60My-old run, its *median* across every
  currently-drawn segment already sits within 1% of the physical `MAX_CHANNEL_WIDTH_M` cap --
  it has essentially no discriminating power left at world maturity, so an absolute
  `channel_width` threshold either caught most of the map or nothing. Physical discharge has no such
  ceiling and still meaningfully separates a world's few truly major rivers once `channel_width`
  has saturated for most of what's drawn.

A segment whose color percentile doesn't clear the visibility floor is skipped entirely before
either measure is computed -- the tint would be imperceptible, so there's no point paying for
the draw call -- which is what keeps drawing every network cheap even though there's no longer
a fixed cap on how many get considered. A segment that does draw wider than 1px gets a two-pass
cross-section (`RIVER_CORE_WIDTH_FRACTION`/`RIVER_HALO_FILL_FRACTION`): a full-width, dimmer
"halo" first, then a narrower full-color "core" on top, so its outer edge visibly blends toward
the land color while its centerline stays close to full river-blue, instead of reading as one
flat, uniformly-blended slab. The River Inspector also filters short networks for legibility,
using a 1,875 km physical-length cutoff (the former 30-node threshold at default
`node_density=4`). The cutoff stays fixed as mesh density changes. River selection itself uses
physical discharge, so breach-only erosion paths cannot appear as physical rivers.

**Canyon headwaters (issue #933).** A river is drawn as carved ground in its upper reaches
and turns into water gradually downstream. `render_image._river_water_fraction` ranks each
drawn segment's physical discharge among the render's drawn segments. Below
`RIVER_WATER_MIN_PERCENTILE` (0.3) a segment gets no river color: the land under the line
keeps its hue and saturation and loses `RIVER_CANYON_SHADE` (15%) of its HSV value. Above that
rank the water share rises as a power of the rank (`RIVER_WATER_RAMP_GAMMA`), reaching 1 at the
render's largest flow. The color blend above is multiplied by the water share, and the canyon
shade falls by the same share, so there is no node where the line switches look. The widest
line is `RIVER_LINE_WIDTH_MAX_MULT` = 2 times the base width.

**Drawn course (issue #933).** Steepest-descent routing on a smooth slope runs dead straight
along the mesh, sometimes for more than ten nodes (issue #935 tracks the routing). The map
bends the drawn line only: `render_image._river_course_points` displaces each interior river
node sideways by up to `RIVER_MEANDER_AMPLITUDE` (0.6) node spacings, by an amount fixed by
the node's position, then relaxes it toward its upstream and downstream neighbours
(`RIVER_SMOOTH_PASSES`). Heads and mouths stay on their nodes. Routing, discharge and the
River Inspector's data are unchanged.

These settings are the defaults of `render_image.RiverStyle`.
`bin/debug/river_style_sheet.py` renders one saved world under several styles side by side,
which is how the defaults were chosen.

**Canyons via hillshade (issue #190).** A channel deep past `CHANNEL_INCISION_MIN_DEPTH_M`
and wide past `CHANNEL_INCISION_MIN_WIDTH_M` (ramped over `CHANNEL_INCISION_WIDTH_RANGE_M`) has
that incision subtracted from its node's own elevation before `render_image._hillshade_for_world`
fits its local surface gradient -- so a real canyon shows up as genuinely lit/shadowed relief
the same directional way a mountain ridge already does, rather than the flat multiplicative
darken (`_channel_visible_shade`) this replaced. A channel that's deep but too narrow for this
node spacing to resolve stays invisible, matching how a real relief map sampled this coarsely
wouldn't show it either.

Confirmed live on a real run: river networks render as visibly branching, dendritic
drainage patterns converging toward coasts and lake basins, matching real-world drainage
network shapes; channel_depth grows from 0 to several hundred meters over tens of Myr
without instantly saturating at `MAX_CHANNEL_DEPTH_M`; lakes form, merge, split, and
fluctuate in count/depth across many steps rather than either vanishing or ratcheting
monotonically upward, staying a small fraction of a world's total land nodes even after many
steps rather than creeping to cover a whole continent; `is_river & is_lake` never overlaps on
a real stepped world (a river's own classification genuinely stops at a lake's shore).

## Glaciation (`hydrology.py`)

Glaciation tracks where snow and ice build up, how ice melts, and how thick ice moves downhill.
The model uses long simulation steps, so it estimates seasonal melting rather than calculating
every day of the year.

**Snowfall uses the seasonal snow share; melt uses an imputed seasonal cycle.**
`ice_sheet.snow_fraction` is the share of a sinusoidal year below the rain-snow threshold
`RAIN_SNOW_THRESHOLD_C` (1.0C): `1/2 + arcsin((T_rs - T) / A) / pi` where the half-amplitude
`A` covers the threshold, clipped to all-snow/all-rain outside it, with a continuous ramp
around the threshold where the amplitude vanishes (a zero-tilt world). Each cell's
precipitation splits once, into parts that sum to it (`hydrology.glacier_rain_partition_mm`):
the lake takes the wet share of rain and snow, with frozen-season snowfall able to add
cap mass. On the dry share the ice-covered part's snow is glacier
accumulation (by mass) while its rain runs off the ice, and the bare part's snow melts where
it falls within the step while its rain runs off. Runoff and the precipitation ledger use the
opening ice cover and surface temperature. The glacier mass balance recalculates the dry
share's snow fraction at each trial ice thickness, including lapse cooling. Frozen-season
snowfall on a cap that opens frozen to bed goes straight to glacier accumulation as snow.
The bed-frozen cap handoff tests whether those same precipitation inputs can sustain ice
at the cap's thickness (#1005).

A step spans thousands of years or more, so seasons are never stepped through, but their
effect on glacier melt is imputed (issue #275 phase 2). Each node gets a seasonal
half-amplitude from `biomes.seasonal_temp_amplitude` -- the same latitude x continentality x
axial-tilt synthesis Köppen classification uses ([Biomes](climate.md#biomes-biomespy)), plus a relief boost of
`_SEASON_RELIEF_GAIN_C_PER_KM` (2.5C/km above sea level, saturating at 8C) for the larger
swings of mountain valleys -- computed in `erosion.apply_erosion` and passed to
`compute_hydrology` as `seasonal_amplitude_at_nodes`. Surface melt then scales with the mean
positive degrees above `GLACIER_MELT_THRESHOLD_C` (0C) of a sinusoidal annual cycle around the
annual mean (`hydrology.seasonal_positive_degrees`, a closed-form positive-degree-day
integral). A valley at -8C with a 15C half-amplitude thaws every summer and melts; a maritime
cell at the same -8C with a 4C swing never does. The ice margin settles where a summer's
positive degrees just balance snowfall -- for typical precipitation, where the warmest month
sits a degree or two above freezing (about -12.5C annual mean under a 15C half-amplitude),
close to real glacier equilibrium lines. With zero amplitude (a tilt-0 world, or a caller that
passes none) melt starts at a 0C annual mean.

This replaced `GLACIER_ACCUMULATION_TEMP_C` (-10C), a fixed annual-mean floor below which ice
never melted -- a stand-in for seasons that kept permanent ice in high-amplitude continental
and mountain interiors whose summers are well above freezing, while melting ice in
low-amplitude places that never thaw. Ice formed where the annual mean is, say, -3C still
melts back at a real rate when its summer clears 0C.

**Rivers lose water in transit.** A river's flow loses a real, evaporating fraction of itself
every step (`RIVER_EVAPORATION_*`, applied as `route_downstream`'s `loss_fraction`, distinct
from `retain_fraction`'s locally-deposited share -- an evaporated share simply vanishes rather
than settling anywhere) -- warmer nodes lose more, capped well short of 1.0 so a single very
large step can't evaporate an entire river in one hop. In the legacy `flow_accum` routing, it's
excluded at a spilling lake's own breach node (`should_spill`, see
[Hydrology](#hydrology-rivers-and-lakes-hydrologypy)): that term already models a lake's
concentrated overflow surge sized purely from its own surface area, and shouldn't also lose a
further fraction to evaporation in the very same step it's cut loose. This evaporated water is
genuinely lost from the river system, and is exactly half of the "rivers, lakes, and vegetation
release moisture" ask (see [Climate](climate.md#climate-climatepy)'s own "Moisture recycling"
section for the other half -- that lost moisture actually reappearing as atmospheric humidity,
which for architectural reasons can't be the literal same-step amount this module evaporates,
since climate.py runs *before* this module each step).

- **Accumulation and melt rates** (physical units, RFC 0015 D1): `SurfaceClimate.rates`
  returns metres of ice per Myr at a trial thickness, from m/yr physical rates times 10^6
  at that one interface. Snowfall is the year's snow share of precipitation, on the
  lapse-corrected surface, by mass (`RHO_WATER / RHO_ICE`). Surface melt ablates that snow
  first at `DDF_SNOW_MM_WATER_PER_DAY_K` (4), then bare ice at `DDF_ICE_MM_WATER_PER_DAY_K`
  (8) with the degree-days left over. Basal melt is the net basal energy balance
  (`ice_sheet.basal_heat_w_m2`) converted by `W_M2_TO_M_ICE_PER_YR` (Y / (rho_i L_f)).
  Where these rates apply, and to how much ice, is the ice-body solve below.
- **Ice bodies and the volume contract** (`ice_sheet.py`, issue #353). Ice no longer flows one
  hop down the bed each step. Each step `ice_sheet.step_ice` groups ice into **bodies**:
  connected components, over the symmetrised k-NN graph, of nodes that hold ice or have positive
  surface balance at the reference surface (bed + last step's ice). A body's volume is
  conserved: its opening volume, `sum(glacier_depth * area)`, changes by exactly the step's
  accumulation less surface and basal melt, less calving and overflow. The ledger
  (`HydrologyFields.ice.ledger`, per body in `.bodies`) closes to round-off, and ice is never
  created. The Python fallback uses accurate summation for area-weighted glacier volumes and
  balance terms, reducing sensitivity to summation order near extent-solver thresholds.
- **Backward-Euler extent.** Each body's candidate extents form a nested family: `phi` is the
  signed graph distance from the edge of its positive-balance area S (negative inside, two
  scipy Dijkstra passes), and the extent at margin position `d` is every node with
  `phi <= d`. A substep solves `V(d) = V_open + dt * B(d)` for `d`, with B summed on the
  solved surface: snowfall accumulation where it snows, minus degree-day surface melt on
  the imputed seasonal cycle (see above), minus basal melt from the bed's energy balance
  at the trial thickness, with the surface `LAPSE_RATE_C_PER_KM` colder per km of ice.
  Positive-balance bare ground also feeds the body its snow. So accumulation
  *magnitude* matters, not just its sign. The root is bracketed by walking outward one edge
  at a time from last step's extent, and the one nearest it is kept: a higher sheet is
  colder, so B can change sign more than once, and the nearest root preserves Weertman
  (1961) hysteresis (a plateau that is bare stays bare; a covered one keeps its sheet).
  Last step's extent is the smallest one whose profile holds the opening volume, found by
  bisection over the domain. In the march it is looked for first around the body's margin
  from the previous substep (`margin_hints`), which finds the same extent with fewer
  profiles because V(d) is nondecreasing (#147).
- **End-of-step march** (RFC 0015 D3). Each step
  marches the ice there in substeps of 250 yr to 1 kyr (`hydrology._march_glacier`, each one an
  ordinary `step_ice` solve from the current ice). Between substeps the fast inputs are
  recomputed from it: frictional heat (damped: the mean of the last two substeps' heat),
  the mass-balance lapse surface (on the load-equilibrium deflection of the current ice),
  and sea level (re-solved from the current ice debit, with the ocean mask, anchored on
  the march's own current-step mask rather than last step's cache; Earth's forced straits
  stay connected). Grounding and flotation keep the opening bed, a one-step lag on the
  deflection; only the lapse correction sees the equilibrium target. Glacial abrasion is
  integrated from each interval's basal sliding. The working bed is lowered by the amount
  that can be removed from mobile cover and remaining Hc above the crustal floor, with
  cover counted inside the shared Hc headroom and craton resistance applied once to substrate,
  then used by the next solve. This matches the material transferred at the end of the step;
  raw demand and unapplied demand are logged and booked
  in the erosion budget. The basal yield-strength and frictional-heat inputs still use the
  step-opening mobile-cover field; erosion changes those basal inputs on the following step.
  The working bed includes surface lowering between intervals, but its isostatic response is
  deferred until the normal end-of-step material update. Each interval's ocean mask gates its
  abrasion before that cut changes the working bed or enters the accumulated transfer.
  Glacier abrasion is transferred before other subaerial erosion so
  the same headroom is not consumed twice. It is exempt from the shared neighbor-drop cap.
  Two settle tests run side by side, but neither ends the D3 march (#842; `settle_test` in the
  log says which).
  The pair test runs on non-overlapping substep pairs: when the last two pair-means differ
  by less than 0.1% three checks in a row the ice has reached diagnostic equilibrium. The
  trend test, added because pair-means of an exact limit cycle never coincide (#822),
  compares 30-substep window-mean depth fields. It records equilibrium once the change still to come
  (projected from the ratio of successive changes, and never more than the change times the
  windows left) is under 0.1%. While the change shrinks it doubles the substep, up to 1 kyr,
  and it drops back to 250 yr when the change jumps. A body of ice always marches the full
  step; equilibrium only guides interval adaptation. Every step logs substeps, marched/held years,
  settlement, the volume path, and any tipping-point growth (bounded
  `ice_sheet.MARCH_LOG`, last 64 entries). Each marched step warns about the depth guard
  at most once, on the summed ledger. The configured `max_substeps` marks when the former
  D2 cost guard would have fired; D3 preserves the current adaptive interval and keeps
  marching. `cap_fill` does not change this behavior. `World.simulate_glacier_march` (`false`
  in the UI's Controls, off by default
  for UI-created worlds) skips the march: the ice is solved once per step and frozen
  there. Abrasion still integrates that solve's sliding speed over the step, without bed
  feedback. A zero-duration call has no abrasion. A world with
  no ice and no snowfall takes the same one-solve fast path automatically (an
  endpoint solve is the identical answer there). Each substep's sea-level re-solve
  warm-starts its bisection around the last level (validated, same converged value),
  and the last substep skips its re-solve (nothing downstream reads it). Under a
  profiler, steps of `MARCH_PROFILE_MIN_YEARS` (5 kyr) or more record the march's
  discrete phases -- graph build, ice solves, sea-level re-solves -- as spans;
  shorter marches record none.
- **March cost options** (#822; all but the default are experimental). `ice_sheet.MARCH_COST`
  (a `MarchCost`, chosen by name from `ice_sheet.MARCH_COST_PRESETS`) selects the march.
  The production default, `trend-1k` (#842), is the march above with the trend settle test,
  a 1 kyr longest substep and a 2,000 km `dijkstra_limit_m` (#1100). The `d2` preset uses fixed-250 yr intervals with the pair
  equilibrium diagnostic and no trend or recurrence watch. Under D3 it still integrates the
  full interval march; it is not bit-identical to pre-D3 behavior. There is no environment
  variable or UI switch. The options compose:
  - `max_substeps` records when the former cost guard is reached. D3 continues with its
    current interval so bed feedback is not skipped. `cap_fill` and the `cap-hold` /
    `cap-endpoint` presets are compatibility labels only; they do not bound runtime or
    select different D3 behavior. Reaching the configured cap emits a warning and sets
    `MARCH_LOG.capped`.
  - Adaptive substeps (`adaptive`). The substep doubles after each settle pair whose
    pair-mean change is under 1%, up to 4 kyr, and drops back to 250 yr above 5%. Both
    substeps of a pair always share one length.
  - Cheaper substeps. `sea_level_skip_m` skips the sea-level re-solve while the ice
    debit has moved less than that many metres of sea level. `local_dijkstra` searches
    the inside distance on the positive set and its boundary only, which gives the
    same result as the full search; since #147 every search runs that way and the
    flag selects nothing. `dijkstra_limit_m` caps the outside distance's
    reach, and falls back to the full search when the cap would cut off a body member.
    The cap also bounds each body's domain, which the plastic solve sweeps, so it cuts
    most of a substep's cost. It moves results: a body's extent search bisects over its
    own domain's range of distances. Until #1100 the march never passed its options to
    the ice solve, so no march applied the cap.
  - Two extra equilibrium diagnostics, run beside the pair test. `recurrence` detects
    when the depth field repeats the one p substeps back (p <= 64), which catches exact
    limit cycles that pair means never settle. `trend` compares 30-substep window-mean
    depth fields and records equilibrium when projected change is under 0.1%. These
    diagnostics never hold the D3 march. While the change shrinks, `trend_grow` can double
    the interval up to `trend_max_substep_years` (1 kyr in the default, 4 kyr in
    `trend-adapt`); a jump drops it back to 250 yr.

  Every march log entry also records `capped`, `max_substep_years`, the sea-level
  re-solve/skip counts, and which test settled it (`settle_test`, with the cycle
  `period` for recurrence). The comparisons are in `analysis/issue822/`.
- **Plastic geometry.** Within an extent, the ice takes Nye's (1952) perfectly plastic
  profile, `|grad s| = c / H` with `c = tau_b / (rho_i g)` (11.1 m at 100 kPa) -- a geometry
  approximation, as ICESHEET (Gowan et al. 2016) uses it for reconstruction, not a claim that
  the ice is in steady state. It is solved by an ordered upwind (fast-marching-style) numba
  sweep on the symmetrised graph: each node takes the earliest arrival over its accepted
  neighbours of `((H_i + H_up) / 2) * (s_i - s_up) = c * dx`, which is exact along a straight
  flat-bed path, monotone, causal, and never divides by H. The margin sits inside each
  frontier edge, placed by interpolating `phi` to `d`, so V(d) is continuous and
  nondecreasing for the root find; a cell holds the ice on the halves of its edges (H^2
  linear along an edge, exact for Nye's flat-bed profile), so margin cells hold the right
  volume at 60-180 km spacing. On a flat bed the divide thickness and volume match Nye's
  analytic dome within 1% and 4% at node densities 0.5-4, on square and hexagonal lattices.
  A bed bump above the surface pokes through as a nunatak.
- **Yield stress and thermal state.** There is one thermal state: the bed is thawed
  where the net basal heat is >= 0 (`ice_sheet.basal_heat_w_m2`): geothermal heat `G`
  (60 mW/m^2) plus last step's frictional heat `tau_b u_b / Y` (lagged as a whole, damped
  across march substeps, from the hydrology cache's `IceStep`, 0 where it is missing),
  less the heat conducted up into colder ice, `k max(T_pmp - T_s, 0) / H`. `tau_b` is
  100 kPa on a frozen bed or bare rock, falling to 30 kPa on a thawed bed with
  `ICE_SOFT_BED_COVER_M` of mobile cover. Every reader uses its own thickness: melt at
  the trial thickness inside `rates()` (so it is zero exactly at the thaw boundary and
  continuous across it), membership at the opening thickness, the diagnostic at the
  closing one. Basal melt is that energy balance converted by `W_M2_TO_M_ICE_PER_YR`.
- **Bed and flotation.** The thickness solve and the flotation test use the unloaded bed,
  `elevation - ice_load_deflection_m`, which is the bed `lithosphere.grounded_ice_load_kg_m2` loads. A
  cell keeps ice only where that function would give it a load, so stored ice is grounded
  exactly where it loads its column. Water that floats ice is `sea level - bed` on
  connected ocean (`is_ocean`) and 0 elsewhere (`lithosphere.floating_water_depth_m`, #552):
  an enclosed pit below sea level holds no seawater, so ice in it grounds. Margin points with
  a bed below sea level on connected ocean carry the flotation thickness (a grounding line),
  so grounded marine ice keeps a real surface gradient. The mass-balance surface is the load-equilibrium deflection of the current
  ice plus the ice, recomputed every march substep.
- **Sinks.** Surface and basal melt, and snow that melts on bare ground, go into that step's
  `water_source` at the node where they melt and are routed as that step's meltwater, so rivers route them and lakes can trap them.
  A body that can't hold its volume even at its largest grounded extent is *saturated*: the
  excess calves if it has a marine margin (booked as `calved_m3`, never routed: it goes
  straight to the ocean), or leaves its margin as meltwater otherwise. Calving from a partly
  marine margin that isn't saturated is not modelled (a body keeps growing inland until it
  balances), so this under-states calving from Greenland-like sheets. Floating glacier ice
  calves. Ice in an enclosed basin outside the connected ocean grounds (#552), and eustasy
  counts it as stored water. The [floating sea-ice diagnostic](climate.md#floating-sea-ice-sea_icepy)
  has no glacier storage or eustatic debit.
- **Cold rivers and lake sinks (RFC 0015 D5, #991).** Rivers route liquid water through
  sub-zero reaches. Water settling at a cold sink feeds the lake's liquid-plus-ice budget.
  The lake cap follows D4's freezing, melt and handoff rules. Seasonal river ice cover and
  aufeis are omitted from the annual budget. Where water persists in a cold sink, D4's lake
  storage accounts for it. Land precipitation is booked as rain or snowfall, with snow stored
  as glacier ice or returned as meltwater, and with the lake's wet share in the lake budget.
- **Thickness guard.** `GLACIER_MAX_DEPTH_M` (5 km) caps the plastic profile itself, so a
  sheet too big for it gets a flat top and its volume spreads outward through the root find
  instead of being shed. A plastic divide is `sqrt(2 c L)` thick for a margin L from the
  divide: 3.3 km at 500 km and 4.7 km at 1000 km under 100 kPa. Ice shed at the guard is
  booked as `capped_m3`. The guard protects the numerical solve. A step that reaches it
  logs a warning (`ice_sheet.warn_if_capped`).
- **Small bodies.** A plastic profile on one or two cells is meaningless, so a body with room
  for fewer than `ICE_BODY_MIN_NODES` (3) cells -- counting the ground it could advance onto,
  not just the nodes it covers -- spreads its volume evenly over its own nodes, under the same
  backward-Euler contract. Counting room rather than current size matters: ice on one node can
  be kilometres thick, and held to that node it saturates and sheds the excess as meltwater
  every step.
- **Flux, velocity and sliding** (diagnostic only; volume moves through the body solve). The
  balance-flux source per cell is `(b - d(glacier_depth)/dt) * area` in m^3/yr, routed down
  the plastic surface with multiple-direction weights proportional to each lower neighbour's
  surface slope (Le Brocq et al. 2006: single-direction routing streaks balance flux into
  lines), clipped at zero. The depth-averaged velocity is `Q / (sqrt(area) * max(H, 10 m))`;
  on a uniform slab it matches the analytic balance velocity `b x / H`. Basal sliding is
  `ICE_SLIDING_FRACTION` (0.7) of it on a warm bed and zero on a frozen one. Mass balance
  is in physical units, so these are m/yr of real ice.
  Material riding the ice (`HydrologyFields.ice_flow_target`: glacial till, landslide debris
  on the ice) moves down the ice surface on visible ice and down the ground off it.
- **Erosion and flattening**: see [Erosion](surface-processes.md#erosion-erosionpy). Glacial
  abrasion integrates physical basal sliding through each ice-march interval and feeds the
  lowered working bed into the next solve (RFC 0015 D3); flattening is still driven by the
  *previous* step's `glacier_depth`.
- **Cost.** Two Dijkstra passes per step, then per body a few numba sweeps per root-find
  evaluation and one flux sweep, times the march's substeps (about 13-16 on a settled
  step, the whole step when it never settles). The median step-time cost is measured on
  the diagnosis replay for each implementation issue (see below).
- **Saves.** Nothing new is persisted: the opening volume comes from `glacier_depth`, the
  previous extent from where that ice sits, and last step's frictional heat from the
  hydrology cache's `IceStep` (0 where it is missing, e.g. on the first step after a
  load). An old save's ice is reshaped, body by body with its volume conserved, on its
  first step, so replay comparisons show a one-off jump there.
- **Ice loading** (issue #275 phase 3; `erosion.apply_erosion`,
  `lithosphere.ice_load_deflection`): grounded ice sinks its column. The load is the ice's
  mass per area (`RHO_ICE` = 917 kg/m³) less the water it displaces on connected ocean below sea level
  (`lithosphere.grounded_ice_load_kg_m2`), so floating sea ice and ice shelves load nothing.
  The deflection is the loaded column's `isostatic_elevation` minus the unloaded one's, about
  0.28 m per metre of ice on land and deeper once the depression is submerged. Glacial
  isostatic adjustment takes ~10 kyr, so each step the column is in equilibrium with its
  current ice. The applied depression is stored per node in `ice_load_deflection_m`, and
  elevation moves by only its change each step, so meltback rebounds the surface by exactly
  what loading took. `lithosphere.sync_plate_elevation` keeps it when it recomputes
  elevation from Hc/Hm. `ErosionResult.ice_load_pa`/`ice_load_change_pa` expose the vertical
  load and this step's loading or unloading. Unloading can trigger earthquakes on nearby
  faults; see [Faults](tectonics.md#faults) (`trigger_unloading_earthquakes`, phase 5).

**Deliberately left out**: no rendering as a distinct color/
layer beyond the same `LAKE_COLOR_RGB`-style baking treatment lakes get (mantle-bloom has no
SNOW biome, so this uses its own `GLACIER_COLOR_RGB`, distinct from both `LAKE_COLOR_RGB` and
`elevation_colors`' own high-peak white/gray stops, applied the same nearest-neighbor-grid-resample way as lakes via
`plates.collect_all_glacier_depth`), no stepped seasonal cycle (seasons are imputed into melt
only; accumulation is still annual-mean-gated, with no seasonal rain/snow split). Issue #353
also leaves out physical mass-balance units, calving from partly marine margins, seasonal
basal hydrology (Schoof 2010), longitudinal stress coupling (its 1-10 ice-thickness length,
Kamb & Echelmeyer 1986, is below node spacing), ice-shelf buttressing, and coupling the
geothermal flux to Hm.

Confirmed live on a real run: glaciers form and grow preferentially at cold (polar)
latitudes, visually distinct from both lakes and high-elevation terrain on the rendered map;
population size and total ice depth fluctuate across steps as plates rotate glaciated nodes
in and out of genuinely cold regions, rather than growing monotonically or vanishing
outright.

**Ice ages.** `World.ice_age_period_years` sets the period of the climate's raised-cosine
cooling. The cooling is zero at generation and every whole period and peaks at
`ICE_AGE_MAX_COOLING_C` halfway through each cycle. The cooled climate drives snowfall
and glacier mass balance, and increases diagnosed floating sea ice through the
[D6 balance](climate.md#floating-sea-ice-sea_icepy). Eustasy counts grounded marine
glaciers only by their ice above flotation. The derived floating sea ice carries no
stored thickness or sea-level debit. [Eustatic sea level](surface-processes.md#eustatic-sea-level-eustasypy)

## River Inspector

The River Inspector draws river paths and lets the user select one to see its flow and outlet.
It is a way to inspect current model data, not a separate river simulation.

A third interactive map mode, same "raw JSON, client renders it" philosophy as
[Plate Inspector](rendering-and-inspectors.md#plate-inspector): `GET /worlds/{world_id}/rivers` returns every distinct river
network's flow-edge segments plus mouth metadata, plus the current coastline
(`coastline_segments` -- see [Coastline](#coastline-coastlinepy); this view has no filled backdrop at
all, so without it there'd be no land/ocean/lake cue whatsoever), as plain JSON, and
`frontend/src/RiverInspector.tsx` renders and drives the interaction entirely client-side --
reusing the same `rotationDrag.ts` gesture (rotation is shared with `MapCanvas`/
`PlateInspector` via one lifted `App.tsx` state, so switching views preserves orientation),
plus click-to-select and Tab/Shift+Tab to cycle through rivers.

**There is no "a river" concept anywhere else in the codebase before this feature.**
`hydrology.py`'s `is_river` is (and remains) a flat per-node boolean mask -- the top ~7%
(`RIVER_FLOW_PERCENTILE`) of land physical discharge, plus every still-positive downstream node
along a selected channel. Transit evaporation can lower discharge below the percentile threshold
partway to the mouth; extending the mask downstream across that positive-flow path prevents the
River Inspector from splitting one routed channel into disconnected networks. A land node not
itself under visible ice but with at least one neighbor that is (`GLACIER_VISIBLE_DEPTH_M`), and
that's actually carrying real outflow this step (`discharge_m3_s > 0`), is also selected as a
source before that downstream extension. Rivers commonly begin right where a glacier's
meltwater first emerges from the ice, but a fresh headwater has, by definition, no upstream
tributaries yet, so it can easily fail to clear the ordinary percentile threshold on its own
even though it's a perfectly real river source -- this gives such a stream a visible source
right at the glacier's edge instead of only appearing once downstream tributaries happen to
push it over the percentile cut. With no grouping into distinct networks otherwise.
`hydrology.group_rivers` adds
that grouping with union-find over `flow_target` edges restricted to nodes that are `is_river`
on *both* ends. Adjacent selected nodes stay in one component; disconnected selected segments
remain separate. Grouping is recomputed
fresh from `world.hydrology_cache` on every `/worlds/{world_id}/rivers` (and `/worlds/{world_id}/river_at`) call
rather than persisted -- `hydrology_cache` itself is already at most one step stale by design,
and grouping it is cheap, so a `river_id` is only ever meaningful against the most recent
`/worlds/{world_id}/rivers` response for that reason, not a stable identity across steps (unlike
`plate_id`, which survives a plate's whole lifetime). `App.tsx` resets `selectedRiverId` on
every step for the same reason, not just on generate.

**A network's mouth is its downstream-most member.** **`mouth_type`** reads
`is_ocean`/`lake_depth` off *what the mouth's own `flow_target` points at*, not off the mouth
itself -- the mouth can never itself carry standing water, so checking its own lake_depth
would make `"lake"` unreachable and silently mislabel a river ending at a lake as `"ocean"`
instead (a real bug an earlier version of this had, since fixed): `"other"` only when
`flow_target` is exactly `-1` (a true, still-unresolved, not-yet-spilling dry sink -- one
`lakes.solve_lakes_prognostic` integrates stored volume every step, so this
reads as `"lake"` on its own the moment that basin's water crosses
`LAKE_MIN_VISIBLE_DEPTH_M`).

The API's `flow_rate` is the physical discharge at this mouth in m^3/s
(`HydrologyFields.discharge_m3_s`). `length_m` is the summed geodesic length of its flow edges.
This same discharge field supplies each Lake Inspector inflow/outflow summary. The Inspector's
`speed` remains a stylized, unitless comparison value.

**`num_tributaries` is an original definition** -- nothing existing to build on. Counts each
member's in-network in-degree (how
many *other* members flow directly into it); a member with in-degree 0 is a headwater, a
separate source stream with nothing upstream of it in this network. A single unbranched
channel has exactly one headwater (itself) and zero tributaries; each additional headwater is
one more distinct stream joining the network somewhere along its course, so
`num_tributaries = headwater_count - 1`.

**Speed** reuses `hydrology.compute_river_speed` (moved there from `erosion.py`, which only
ever consumed it, so `group_rivers` could share it
without a `hydrology.py -> erosion.py` reverse import) evaluated at the mouth, against
`_slope_to_flow_target`'s rise/run to the mouth's own `flow_target` -- the same slope
definition glacier flow already uses, distinct from (but conceptually the same kind of
quantity as) `erosion.py`'s own separate `SLOPE_NEIGHBOR_COUNT`-based slope.

**Rendering**: every river is always drawn as a set of flow-edge line segments (a flat edge
list, not an ordered polyline -- a network can branch), dim for every river and bright,
thicker for the selected one, mirroring Plate Inspector's dim/bright split. Each segment is
projected with the same "unwrap the second point's longitude relative to the first's own"
technique `render_image.py`'s `_draw_rivers` already uses server-side (`_project_offset`),
the two-point analogue of `ScreenProjector.loop` (`screenProjector.ts`, which unwraps a whole
loop relative to its own center) -- needed because a naive independent projection of both endpoints can bow
a short edge all the way across the map at the antimeridian seam. **The selected river's mouth
draws a ring** (`ctx.arc`, a new drawing primitive Plate Inspector doesn't need at all),
colored by `mouth_type` (`ocean`/`lake`/`other` each a distinct hue) so the endpoint
classification is visible at a glance, not just in the sidebar text.

**Click-to-select** is a server round trip (`GET /worlds/{world_id}/river_at`), the same nearest-node
`SpatialIndex` hit-test pattern as `plate_at` (`hydrology.river_at`, searching every network's own
member points at once) -- there's no shape to point-in-polygon test against, only a sparse
node cloud, so this is the natural fit rather than a departure from the pattern. No baked-PNG
elevation backdrop, matching Plate Inspector's own confirmed "the shapes are the whole visual"
choice, rather than adding one just for this view.

## Lake Inspector

The Lake Inspector shows lakes and their drainage basins. Selecting land can also reveal a dry
basin or tell the user that water drains directly to the ocean.

A fourth interactive map mode, same "raw JSON, client renders it" philosophy as
[River Inspector](#river-inspector): `GET /worlds/{world_id}/lakes` returns every currently-visible lake's
basin info as plain JSON, and `frontend/src/LakeInspector.tsx` renders and drives the
interaction entirely client-side -- reusing the same rotation gesture and Tab/Shift+Tab
cycling pattern as the other inspectors, plus a click that always resolves to *something*
useful (the user's own spec: click a lake and see its inflows and where its water would spill
out; click ordinary dry land and see "the basin nonetheless," including its own lowest point).

**A "lake" here means one connected component of `lake_depth >
hydrology.LAKE_MIN_VISIBLE_DEPTH_M` nodes** -- exactly the mask `render_image.py`/`coastline.py`
already use to draw standing water, grouped via `hydrology.lake_components` (an undirected
union-find over the k-NN flow graph, factored out of what used to be `_lake_component_sizes`'s
own private tally so `main.py` could reuse the real grouping, not just a count). This is a
different unit than `lakes.Lake` itself: a `Lake` is a node in the depression *hierarchy* --
one basin's own catchment, dry or wet, geometric regardless of whether water currently reaches
it -- while a Lake Inspector "lake" is specifically the *currently-manifested* connected body
of standing water, which can span more than one `Lake` once several small basins have merged.
`main._smallest_lake_containing` bridges the two: given a wet component, it walks this step's
freshly-rebuilt hierarchy (`lakes.build_lake_hierarchy`, same "recomputed fresh, not persisted"
philosophy `group_rivers` already follows) top-down for the smallest tree node whose own
`members` fully contains that component -- the basin exactly as currently manifested, so its
own `outlet_node_idx`/`max_depth` is the *current* rim, not an interior saddle that's already
flooded by an earlier merge.

**A lake's displayed extent is its wet members only, not its whole geometric catchment.** A
`Lake`'s own `members` routinely includes dry higher ground on the way down to the basin's
floor (see `lakes.py`'s own docstring) -- drawing all of it as "lake" would both misrepresent
what's actually underwater and mean a click near the lake's own edge could land on a dry
catchment member and read back as a plain basin instead (confirmed directly while building
this: the very first version did exactly that on a small, newly-formed lake). `main.
_lake_basin_summary` filters to `fields.lake_depth`-wet members before reporting `member_xyz`/
`member_count`/`floor_xyz` whenever `is_lake` is true; a dry basin has no such distinction to
make, so it keeps reporting its whole catchment.

**A land click always resolves to a basin, not just a lake hit.** `GET /worlds/{world_id}/lake_at` finds
the node nearest the click, then classifies it into one of four `kind`s: `"lake"` (currently
flooded -- same info shape as a `/worlds/{world_id}/lakes` entry), `"basin"` (dry land that's still part of
a real catchment -- `main._leaf_lakes_by_node` maps every catchment-owning node straight to its
own leaf `Lake`, no hierarchy walk needed since a dry click doesn't need to align with any
currently-merged water body), `"no_basin"` (an ordinary hillslope whose steepest-descent chain
reaches the ocean without ever passing a local minimum -- `lakes.py`'s own `_OCEAN_CATCHMENT`,
never part of any basin at all), or `"ocean"`. Every non-ocean, non-no_basin case reports the
same shape: `floor_xyz`/`floor_elevation_m` (the basin's own lowest point) and
`outlet_xyz`/`outlet_elevation_m` -- "the lowest point of the edge of the basin," the saddle a
river out of it would source from, `null` for an unresolved closed/endorheic basin with no
known spill (a legitimate state, not missing data), plus every `RiverInfo` (see
[River Inspector](#river-inspector)) whose own mouth lands somewhere in the basin, regardless
of that river's own `mouth_type` label -- both `"lake"` and `"other"` read as "a river that
ends here" from the basin's own point of view. A basin's own *outflow* is looked up the
opposite way -- by which river network (if any) owns the node just outside the governing rim
(`Lake.outlet_target_idx`), since that's where the basin's own water actually exits, not where
some other river happens to end -- and reported as a full `RiverSummary`-shaped
`outflow_river`, `null` whenever there's no live outflow to show (closed basin, not currently
spilling, or a spill too fresh to have grown its own river network yet).

**Rendering** is a point cloud, not traced shapes: each lake's own wet members (and, for a
selected dry basin, its whole catchment) are drawn as dots, dim for every lake and bright for
the selected basin, mirroring Plate Inspector's dim/bright split -- there's no natural polygon
outline for a scattered k-NN node group the way a plate's own boundary line already gives one
for free. The selected basin's floor and outlet (and every inflowing river's own mouth) each
draw a ring, the same drawing primitive River Inspector's mouth marker uses, so "where would
this basin drain out" is visible at a glance rather than only in the sidebar text. When the
basin actually has a live `outflow_river`, its full segment path is drawn too -- River
Inspector's own river color, at its own "selected" line width -- so a spilling lake's actual
outflow reads as a real river leaving the basin, not just another ring at the rim. The same
`coastline_segments` River Inspector already fetches is reused rather than a second copy, since
`/worlds/{world_id}/lakes` computes the identical boundary -- both endpoints expose it independently
(matching `/worlds/{world_id}/rivers`' own precedent) but the frontend only needs to fetch it once.
`LakeInspector.tsx` projects each of those coastline edges with the same two-point,
antimeridian-safe technique River Inspector's own segments use (unwrap the second endpoint's
longitude relative to the first's -- see River Inspector's own Rendering section above): an
earlier version projected each endpoint independently here, which drew a spurious line clear
across the whole canvas whenever a rotated view put the seam across a coastline edge (a bug,
since fixed).

## Coastline (`coastline.py`)

The coastline is the boundary between land and ocean at the current sea level. The model
shares the same coastline segments across map views so that climate and river displays line
up with the terrain.

The temperature/humidity/precipitation views and the River Inspector all needed a coastline
for the same reason: none of them have any other land/ocean cue at all. The elevation/plates
views show it implicitly through hypsometric coloring, and rivers/lakes draw directly onto
that same backdrop, but a climate value's color scale (or the River Inspector's otherwise
blank canvas) carries no land information on its own -- confirmed live: without this, a river
network on the River Inspector was just a handful of disconnected cyan squiggles floating on
black, with no way to tell where the coast actually was.

**Traced on climate.py's own grid, not the node cloud.** A coastline is inherently about
*land shape*, which needs a "here or not" decision at every point on the sphere -- climate's
`(H, W)` grid already covers the whole sphere densely and uniformly (see
[Climate](climate.md#climate-climatepy)), exactly what's needed, and `world.climate_cache` is already there to
reuse (same one-step-stale caching philosophy as everywhere else that reuses it) rather than
building a second grid just for this.

**Land, ocean, and lake are three separate categories, not two.** `climate.py` has no lake
concept of its own (see its "deliberately not ported" list), so lake-ness is resampled onto
that same grid here, the same nearest-node `SpatialIndex` technique
`climate._sample_elevation_and_crust` already uses for elevation. The first version of this
folded "land" and "lake" into one combined category contrasted only against ocean -- which
turned out wrong the moment it was tested against an inland lake (one entirely surrounded by
land, the common case): both sides of that boundary read as the same "land-or-lake" value, so
no segment was ever drawn there at all. Fixed by keeping all three categories distinct
(`0=ocean, 1=lake, 2=land`) and tracing an edge wherever *any* pair of adjacent cells
disagrees -- ocean/land (the ordinary coastline), land/lake (an inland lake's own shoreline),
and ocean/lake (a lake that happens to sit right at the coast). A lake mask is also masked to
`~is_ocean` first: `is_lake` and `is_ocean` are two independent nearest-neighbor resamples (of
`hydrology_cache.points` and the plate node cloud respectively), so they can disagree right at
a coastline -- ocean always wins that conflict, rather than a cell reading as both at once.

**A rectilinear trace, not a smoothed contour.** For every pair of horizontally- or
vertically-adjacent grid cells whose category disagrees, the shared edge between them (half a
cell-step in from each of their centers) is one coastline segment -- deliberately matching the
grid's own existing visual language everywhere else it's drawn (render_image.py's
`_fill_rects`, itself rectangular per cell) rather than introducing a marching-squares-style
smoothing pass this codebase has no other use for. Segments are a flat edge list, not an
ordered polyline or closed loop, matching the same `(point_a, point_b)` convention
`hydrology`'s river edges already use -- land/lake shapes aren't simple loops (a lake can sit
inside a landmass that itself isn't one), so there's no ordering to preserve anyway.

**Two consumers, one computation.** `render_image._draw_coastline` projects each segment
(reusing `_project_offset`, same antimeridian-seam handling `_draw_rivers` already needs, for
the same reason: a real, short step between two adjacent grid points can still land on
opposite sides of the seam once the view can rotate arbitrarily) and strokes it into the
temperature/humidity/precipitation PNGs, plus a legend entry. `GET /worlds/{world_id}/rivers` sends the
same segments as `coastline_segments` (world-space xyz, same shape as `river.segments`) for
the River Inspector to project and draw itself -- see [River Inspector](#river-inspector).
Both call `coastline.compute_coastline_segments` directly rather than each re-deriving the
land/ocean/lake grid their own way, so the coastline a climate view bakes into its PNG and the
one the River Inspector draws client-side are always exactly the same shape.

**A single fixed line color would vanish against parts of the temperature gradient's own
white/black extremes** (see [Render image](rendering-and-inspectors.md#render-image-render_imagepy)'s temperature stops), so this is
always drawn as a dark halo pass first, then a lighter line on top -- the same "halo" trick
real maps use for a boundary that has to stay legible over an arbitrary backdrop color, ported
identically to both the server-side PNG stroke and the River Inspector's canvas stroke.
