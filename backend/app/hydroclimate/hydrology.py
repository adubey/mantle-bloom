"""Rivers, lakes, and glaciers: flow routing, basin/lake detection, ice accumulation/melt/
flow, and downstream flow accumulation over the world's current node cloud.

A fixed grid's regular 8-neighbor adjacency would give flow routing, depression filling, and
downstream accumulation a natural substrate, but mantle-bloom's world is instead an irregular
per-plate node cloud. Steepest-descent flow direction and elevation-ordered downstream
accumulation turn out not to actually need a *grid*, only a *graph*: this module builds one via
a whole-world k-nearest-neighbor query (the same technique reassign.py/erosion.py already use
for their own whole-world passes), then runs both algorithms directly on it. Depression
filling/basin-spill -- deciding where a lake's overflow escapes to once full -- is instead
derived from `lakes.py`'s own catchment+Kruskal depression hierarchy
(`lakes.compute_spill_routing`), not a separately-computed priority-flood pass over this
module's own graph: an earlier version of this module *did* run its own independent
multi-source-Dijkstra priority-flood here (`_compute_basin_spill`, since removed), but it
could drift out of sync with `lakes.py`'s own, physically-correct hierarchy -- see
`lakes.compute_spill_routing`'s own docstring for the real, save-file-confirmed drift this
caused, and `compute_hydrology`'s own docstring for the resulting step order.

Glacier ice is solved by `ice_sheet.py` (issue #353): volume conserved per ice body, shaped
by a plastic ice-sheet profile. This module calls it and owns the result's place in the step
(meltwater out to the rivers). Material riding the ice has its own target (`ice_flow_target`,
on HydrologyFields) rather than water's: down the ice surface on the ice, and down the ground
off it. Liquid water flows on through cold nodes to whatever sink it reaches, where it pools
as a lake (RFC 0014 D2(b), #539).

**Persistence.** A grid-based approach where plates move relative to fixed cells would need a
persistent field like channel_depth to be deliberately advected (semi-Lagrangian, every step)
to keep following the crust -- mantle-bloom's plate-local surface nodes sidestep that
entirely, since they already rotate exactly with their own plate. lake_depth and glacier_depth,
stored as ordinary surface fields right alongside elevation itself (see surface_fields.py),
get that same "just works" persistence for free: no advection scheme needed, since rotating a
plate never touches those arrays at all. flow_target/flow_accum/river_speed are deliberately
*not* persisted -- they're recomputed fresh every step, from that step's real climate, purely
this-step derived quantities, cached on World (see World.hydrology_cache) only so a later
same-turn caller (rendering, stats) doesn't recompute them again.

**Flow routing is computed once, not twice.** Recomputing flow routing separately for
rendering fields and for the water_accum erosion needs would be an accepted redundancy under
a JIT compiler, where the repeated pass is cheap. Flow routing here has no JIT and is
comparatively expensive, so this module computes it once and erosion.py reuses the same
result, rather than duplicating a cost that's real here. This module owns lake and glacier
*state transitions* (this step's final lake_depth/glacier_depth, both returned via
HydrologyFields) -- erosion.py only reads glacier_depth (for its own glacier-erosion/
flattening terms) and channel_depth (which erosion.py itself owns, since it's the module that
actually carves it).

**Lakes are an explicit object tree, not a flat per-node approximation** -- see `lakes.py`
(`lakes.Lake`, `lakes.build_lake_hierarchy`, `lakes.solve_lakes_prognostic`), and that same tree is now
also what drives spill *routing* here, not just water-balance bookkeeping (see above). An
earlier version of this
module tracked lakes purely as a flood-fill over `lake_depth`, seeded from every node that held
water last step and rate-limited per step (a hop cap on growth into new territory, a cap on
per-node depth change) so a large lake's size changed gradually rather than snapping instantly
to whatever a step's basin geometry technically allowed. That bounded *rate* but not *extent* --
a sufficiently large, gently-sloped catchment could keep creeping outward step after step
without ever reaching a real equilibrium (the user-reported bug this rewrite fixes). `lakes.py`
instead computes each basin's actual floor/rim geometry directly (a depression-hierarchy /
priority-flood-plus technique), so a lake's maximum extent is known immediately rather than
discovered incrementally, and still projects down into this same flat `lake_depth` array
afterward so every other consumer here (`is_river` below, `group_rivers`, and
render_image.py/coastline.py/erosion.py outside this module) keeps reading it unchanged. A
river's flow_target can point at a node that's part of a lake (real inflow), but a flooded node
itself is never classified `is_river` -- a river ends at the lake's shore rather than its
classification continuing straight across the water to whatever's on the far side (see
`compute_hydrology`).
Flow *routing* itself also isn't pure steepest descent: `_compute_flow_direction` prefers a
downhill neighbor that already has a real, established channel over the literal lowest one,
so a river stays in its own valley rather than recalculating the mathematically steepest path
every step -- real rivers meander within, not across, their banks.

**A lake that finds a way out erodes its outlet hard.** Once a lake is actively spilling
(`should_spill`, from `_compute_flow_direction`), `compute_hydrology` injects extra "water"
at its sink sized by the lake's own connected surface area (node count), which then rides
`route_downstream` through the whole outflow channel like real precipitation would -- so
erosion.py's existing river-erosion and channel-growth formulas, unchanged, carve that
spillway into a real, deep channel proportional to how big the lake behind it actually is,
not just the trickle of ordinary flow passing through that one point (see
`LAKE_BREACH_EROSION_COEFFICIENT`).
"""

from __future__ import annotations

import contextlib
import heapq
import logging
import os

from collections import deque
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from . import ice_sheet

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

from .. import cratons, geometry, healpix_grid, trace
from . import _glacier_rust, _lakes_rust, _routing_rust, _spill_path_rust, breaching, lakes, river_substeps
from ..elevation_lines import DEFAULT_NODE_DENSITY, PLANET_RADIUS_KM, line_spacing_rad
from ..spatial_index import SpatialIndex
from ..plates import (
    Plate,
    cached_node_position_tree,
    collect_all_accounting_areas_m2,
    collect_all_breach_notch_depth,
    collect_all_channel_depth,
    collect_all_channel_width,
    collect_all_elevation,
    collect_all_glacier_depth,
    collect_all_ice_load_deflection,
    collect_all_lake_depth,
    collect_all_lake_ice,
    collect_all_river_water,
    collect_all_silt_depth,
    gather_node_positions,
    query_workers,
)

if TYPE_CHECKING:
    from ..world import World
    from .ice_sheet import GlacierWaterLedger, IceStep

_logger = logging.getLogger(__name__)

# Same 8-neighbor D8 structure as a regular grid's adjacency -- the graph every algorithm
# below runs on.
FLOW_NEIGHBOR_COUNT = 8

# Top ~7% of land physical discharge counts as "a river" -- used for both rendering and the
# major_river_fraction stat. Raised from an earlier 88.0 (top ~12%): at that lower bar a
# world's full drainage tree, down to its thinnest low-volume headwater tributaries, all
# registered as "a river" -- correct on a topographic map, but visually noisy on this one,
# and it let a tributary earn a place in the River Inspector's ranked list on hardly any flow
# at all. The major stems (which clear this same threshold by a wide margin at every point
# along their course) are unaffected; only the smallest branch tributaries -- exactly what
# should need to prove themselves with real accumulated flow before joining the display -- drop
# out.
RIVER_FLOW_PERCENTILE = 93.0

# How established a downhill neighbor's own channel needs to be before flow direction
# prefers it over the literal steepest candidate -- see _compute_flow_direction. Deliberately
# far below erosion.CHANNEL_BOOST_REFERENCE_M (200m, where channel_boost saturates): this
# only needs to detect "a real channel exists here at all," not "a mature one," so routing
# starts favoring it as soon as there's genuine, non-noise incision.
CHANNEL_PREFERENCE_THRESHOLD_M = 5.0

# Threshold above which a node's lake_depth counts as "a visible lake" -- used both for
# rendering (render_image.py, coastline.py) and for excluding flooded nodes from is_river/
# group_rivers below. The lake water balance (`lakes.LakeClimate`, `lakes.solve_lakes_prognostic`)
# lives in lakes.py alongside the Lake tree -- see this module's own
# docstring and lakes.py's own module docstring for why.
LAKE_MIN_VISIBLE_DEPTH_M = 1.0

# Lake-solve slice cap (#875, principle 3): the solver charges evaporation and
# sublimation at the end-of-slice level for the whole slice, so a filling lake
# overpays on a long slice and the result depends on slice length (#853). The
# slice is the step's hundredth, clamped to [50, 1000] yr: 50 yr at a 5 kyr
# step, 250 yr at 25 kyr, 1000 yr at the 100 kyr production step, each
# converged to 1% in the #853 windows. No solver equation, state or parameter
# changes; only the partition of the step changes. The count is capped at
# LAKE_MAX_SUBSTEPS: convergence is only claimed at or below the 100 kyr
# production step, so above it slices grow past 1000 yr rather than paying
# unbounded slices per step (1 Myr stress steps included).
LAKE_MAX_SLICE_YEARS = 1000.0
LAKE_MIN_SLICE_YEARS = 50.0
LAKE_MAX_SUBSTEPS = 100


def lake_substeps(years: float, step_years: float | None = None) -> int:
    """Substeps for `years`: when `step_years` is given (#999), honor that slice size
    without the LAKE_MAX_SUBSTEPS cap; otherwise use the #875 default partition."""
    if years <= 0.0:
        return 1
    if step_years is not None:
        return max(1, int(np.ceil(years / max(float(step_years), 1e-6))))
    slice_years = min(LAKE_MAX_SLICE_YEARS, max(LAKE_MIN_SLICE_YEARS, years / 100.0))
    return min(LAKE_MAX_SUBSTEPS, max(1, int(np.ceil(years / slice_years))))

# `connected_ocean_mask`'s rule for a below-sea-level body that isn't joined to the largest
# one: it is ocean too when it is ocean-sized, at least `ENCLOSED_OCEAN_MIN_AREA_KM2`, not by
# its share of the largest body (#758). The old rule (5% of the largest component's nodes) left
# a 15.1 million km^2 basin of young, still-spreading oceanic crust a lake at 4.7%: no currents,
# ocean temperature or ocean-strength humidity, and the share moved whenever the main ocean
# did. A body cut off from the main ocean is still an ocean at this size, for climate: the lake
# model has no circulation or heat capacity to give a body the size of the Arctic Ocean. The
# cost is that its surface is held at sea level, as a strait too narrow for the node graph
# would hold it, whatever its real sill (that basin's sits about 1.4 km above sea level at node
# centres).
#
# Area alone, not crust: a drowned continental shelf tens of millions of km^2 across splits
# from and rejoins the main ocean across a one-cell land bridge, and a crust test made it a dry
# lake each time it split, moving sea level by 170 m in one step
# (test_sea_level_and_land_carry_over_and_the_world_keeps_stepping's 41-47 million km^2 shelf).
# 8 million km^2 is about half the Arctic Ocean and larger than any of Earth's marginal seas
# (the Philippine and Coral Seas, about 5 million km^2). It sits in a wide gap on nine mature
# saves: no other enclosed body exceeded 2.4 million km^2 except a 5.0 million km^2 one on a
# world whose sea level stands at +4,856 m, and the basin above is 15.1 million
# (`bin/debug/survey_enclosed_basins.py`, `analysis/issue758/`).
# In km^2 rather than nodes, so the rule doesn't move with node density (design principle 4).
ENCLOSED_OCEAN_MIN_AREA_KM2 = 8.0e6

# Hysteresis: a body that held last step's ocean stays ocean down to this area. Without it a
# body near the threshold flips class whenever sea level or a strait moves its area a few
# percent, and every flip moves its whole volume between the lake and ocean budgets -- the
# flicker the old share rule was itself introduced to stop (an 11,151-node basin oscillating
# in and out of the lake list as the strait to the main ocean opened and closed). The same
# test keeps a piece that splits off the main ocean as ocean. Half the entry area, still above
# every enclosed lake the survey found.
ENCLOSED_OCEAN_KEEP_AREA_KM2 = 4.0e6

# "Held last step's ocean" means most of the body was ocean, not any one cell (#758 review):
# `prior_ocean` is a nearest-neighbour resample, so a cell or two can alias across a
# one-cell ridge, and a single aliased cell must not drop a 4-8 million km^2 lake to the
# keep-area threshold -- latched, its own cells become next step's prior and it would hold
# itself ocean until it shrank under the keep area. A body that splits off the main ocean
# overlaps almost completely, so a majority (by area) keeps it ocean.
ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION = 0.5

# A spilling lake's outlet channel erodes based on the *lake's* own surface area, not just
# the ordinary precip-routed flow passing through that one node. Real overflowing lakes carry
# far more erosive force at their outlet than an equivalent plain river of the same
# instantaneous discharge -- the whole standing body sits behind a narrow breach, not just
# whatever rain happened to fall immediately upstream this step -- and this is what actually
# cuts a lake's spillway down into a real gorge over time rather than a shallow trickle-carved
# groove. Expressed as an extra term added directly into `water_source` (in the same units as
# precipitation) at whichever sink node is spilling this step, sized by node-count of that
# lake's connected component (see `_lake_component_sizes` -- no separate "physical area"
# concept exists anywhere else in this codebase, so node count is the same implicit area
# proxy `flow_accum` itself already relies on). It then rides the ordinary `route_downstream`
# machinery downstream through the whole outflow channel to the sea exactly like real
# precipitation would, so erosion.py's existing river-erosion/channel-width formulas pick it
# up completely unchanged -- both channel_depth and channel_width grow from it automatically,
# "digging a deep channel out" without needing a second, parallel erosion pathway.
#
# This same term is *also* added directly at the lake's own rim node (`rim_breach_source`
# below, keyed by `lakes.compute_spill_routing`'s own `rim_node_idx`) -- not just at the sink
# it's routed from. The sink's own flow_target jumps straight to `spill_target` (the far side
# of the boundary edge, outside the lake), never actually passing through the lake's own rim
# member (`outlet_node_idx`) at all -- so a dam whose *lake-side* rim happens to be the higher
# of the two boundary nodes (confirmed directly: a small synthetic basin reproduces this,
# roughly a coin flip which side is higher) never received one erosive drop from this
# mechanism, and so never wore down -- the lake could spill for the rest of the run without
# its actual cap (`max_depth`, recomputed fresh from `elevation` every step -- see lakes.py's
# own docstring) ever dropping. A real spillway erodes right at the pinch point, whichever
# side of it happens to be taller; injecting the same source at both nodes erodes the true
# bottleneck regardless of which one that is, which is what actually lets a long-spilling lake
# grind its own rim down and, eventually, drain.
LAKE_BREACH_EROSION_COEFFICIENT = 4000.0

# Glaciers use flat per-Myr rates (linear in dt_myr), not an exponential-decay formula like
# the lake evaporation rate above -- so they don't blow up the same way at mantle-bloom's
# larger typical step size -- a bigger step just melts/grows proportionally more, same
# character as every other elevation delta in this codebase (boundary.py's uplift/trench
# rates are also flat per-Myr rates applied directly).
#
# A step spans far more than a year, so seasons aren't stepped through, but their effect on
# melt is imputed. Each node's annual cycle is taken as a sinusoid of its annual-mean
# temperature with a half-amplitude synthesized from latitude, continentality, relief and
# axial tilt (`biomes.seasonal_temp_amplitude`, passed in by erosion.py), and surface melt
# scales with that cycle's mean positive degrees above GLACIER_MELT_THRESHOLD_C
# (`seasonal_positive_degrees`) -- a positive-degree-day melt model. A valley whose annual
# mean is -8C but whose summer peaks at +7C melts every summer; a maritime cell at the same
# -8C with a 4C swing never thaws. With zero amplitude (a tilt-0 world, or a caller that
# passes none) this reduces to melt above an annual mean of 0C.
#
# Melt still competes with accumulation every step, so the ice margin settles where a
# summer's positive degrees just balance that node's snowfall -- for typical precipitation,
# where the warmest-month mean is a degree or two above freezing (about an annual mean of
# -12.5C under a 15C half-amplitude), close to where real glacier equilibrium lines sit.
#
# FREEZE_POINT_C is the real phase-change point: precipitation on a node whose annual mean is
# below it falls as snow rather than rain (see compute_hydrology). It doesn't freeze liquid
# water: rivers and lakes stay liquid at any temperature (RFC 0014 D2(b), #539). Snow on a node
# between the two thresholds (annual mean below 0C, summer above it) still melts back every
# step, so it doesn't build a permanent glacier.
FREEZE_POINT_C = 0.0
LAKE_ICE_SUBLIMATION_M_PER_YR = 0.6
GLACIER_MELT_THRESHOLD_C = 0.0
GLACIER_MELT_RATE_M_PER_MYR = 400.0
GLACIER_MELT_REFERENCE_DEGREES_C = 20.0
GLACIER_MELT_MAX_FACTOR = 3.0
GLACIER_VISIBLE_DEPTH_M = 10.0
# The #990 diagnosis crossed D4's 1% threshold for liquid under newly visible ice.
LAKES_USE_CLOSING_GLACIER_ICE = True

# A hard ceiling on per-node ice depth, kept as a guard (issue #353). Ice is shaped by
# ice_sheet.py's plastic profile now, whose divide thickness is sqrt(2 c L) for a sheet whose
# margin is L from its divide: 3.3 km at L = 500 km and 4.7 km at L = 1000 km under 100 kPa,
# so only sheets wider than about 1100 km reach it. The excess is shed into the step's
# meltwater (mass-conserving into the river system, not deleted). ~1.5x the thickest ice
# sheet on real Earth.
GLACIER_MAX_DEPTH_M = 5000.0

# River evaporation: a fraction of a river's own downstream flux evaporates at every node it
# passes through this step -- warmer nodes lose a bigger fraction, up to
# RIVER_EVAPORATION_MAX_FRACTION (capped well short of 1.0 so a single very large step can't
# evaporate a river's entire flow in one hop). This is the "evaporation decreases the amount of
# water in rivers" half of the moisture-recycling ask; the *other* half -- that lost water
# actually reappearing as atmospheric humidity -- lives in climate.py's own land-surface
# moisture source, not here: climate.py runs strictly *before* this module each step (it
# produces the precipitation/temperature this module consumes), so this step's real
# evaporation loss can't feed back into this same step's climate. climate.py's own term is a
# same-step stand-in sized from the *persisted* channel_depth instead (see that module's own
# docstring for why that isn't circular). The per-Myr loss rate scales linearly with step length.
RIVER_EVAPORATION_REFERENCE_TEMP_C = 25.0
RIVER_EVAPORATION_RATE_PER_MYR = 0.2
RIVER_EVAPORATION_MAX_FRACTION = 0.6

# River speed -- a stylized, unitless quantity (faster where slope is steeper and discharge is
# larger); discharge is first mapped to the default-density reference scale below. Lives here
# rather than erosion.py so the River Inspector's per-river mouth speed can share it without a
# hydrology.py -> erosion.py reverse import.
RIVER_SPEED_COEFFICIENT = 4.0
RIVER_SPEED_DISCHARGE_EXPONENT = 0.2

# Issue #297 part 1: least-cost depression breaching (see breaching.py). When on, each step's
# depression hierarchy uses notched passage elevations: established channels plus the notches
# this step invents through pits cheap enough to carve. Pits too costly to carve stay closed
# and are filled by lakes.py as before.
BREACH_DEPRESSIONS_ENABLED = True

# March the glaciers to their end-of-step state (RFC 0015 D2, #789). Tests whose
# setup needs long tectonic steps but assert nothing about ice set this False, so a
# 1 Myr step doesn't pay a full 4000-substep march (#806: a single such test cost
# ~20 min); production and every other test run with the march on. Off takes the
# same zero-length path as years ~= 0: one opening-state solve, ice frozen for the step.
MARCH_GLACIERS = True

# Substep the lake solve (#875), same test-knob pattern as MARCH_GLACIERS above:
# production runs with it on; the unit suite turns it off in conftest (one slice,
# the pre-#875 path) except tests that opt back in, because up to
# LAKE_MAX_SUBSTEPS slices per step otherwise dominate suite time.
SUBSTEP_LAKES = True


_RIVER_REACH_READOUTS = (
    "river_water_inflow_m3", "river_water_outflow_m3", "river_water_routed_m3",
    "river_water_evaporation_m3", "river_water_residual_m3", "river_water_initial_m3",
)
# Step-transient inputs the #867 river march re-routes, set on HydrologyFields as plain
# attributes (never saved; see its `__getstate__` comment).
_MARCH_READOUTS = ("river_source_m3_per_yr", "river_transit_loss", "breach_water_balance", "breach_carve_rate")


@dataclass
class HydrologyFields:
    """Everything derived from one whole-world flow-routing pass, all shape (N,) aligned
    with `points`/`elevation` -- one flat array per field over the irregular node cloud, in
    place of a grid. `plates_in_order` is every plate that contributed nodes, in the same
    order those nodes appear in every array here -- see plates.gather_node_positions --
    letting a caller (geology.py) bulk-collect/write-back further per-node fields without
    needing per-node plate/line identity itself. `lake_depth`/`glacier_depth` are already this
    step's *final* values (state-transition owned by this module, see module docstring) -- a
    caller doesn't need to call anything else to get the up-to-date depth."""

    points: np.ndarray
    elevation: np.ndarray
    is_ocean: np.ndarray
    neighbor_idx: np.ndarray  # (N, FLOW_NEIGHBOR_COUNT)
    flow_target: np.ndarray  # (N,) int, index into these same arrays; -1 = sink or ocean
    flow_accum: np.ndarray  # (N,) legacy stacked-mm/yr routing, fallback for caches without discharge_m3_s
    water_deposited: np.ndarray  # (N,) legacy water settled here, same fallback
    filled_elevation: np.ndarray  # (N,) minimal-bottleneck elevation to reach open ocean
    spill_target: np.ndarray  # (N,) one-hop basin-escape neighbor index; -1 = none/ocean
    is_river: np.ndarray  # (N,) bool -- top RIVER_FLOW_PERCENTILE of land discharge_m3_s
    lake_depth: np.ndarray  # (N,) this step's final standing lake depth
    glacier_depth: np.ndarray  # (N,) this step's final accumulated ice depth
    plates_in_order: list[Plate]
    # This step's lake merge/split transitions from lakes.solve_lakes_prognostic, as structured
    # `lakes.LakeEvent`s. erosion.py runs them through `lakes.summarize_lake_events` (which
    # collapses the near-sea-level coastal-pond churn a dithering low-relief shelf produces)
    # and logs the resulting lines via World.log_event -- see compute_hydrology. Defaulted
    # (rather than a required positional field) so every existing HydrologyFields call site
    # that predates lakes.py, including hand-built test fixtures, keeps working unchanged.
    lake_events: list["lakes.LakeEvent"] = field(default_factory=list)
    # Cumulative silt thickness laid down under standing water, end of this step
    # (`prev_silt_depth + silt_deposited`), persisted on plates -- purely an informational
    # record: lake floors are not measured against it, because `silt_deposited` below is folded
    # straight into real `elevation` by erosion.py, as mobile cover. erosion.py caps what it
    # persists at the cell's mobile cover, so stripped silt leaves the record. Also defaulted,
    # see lake_events' own comment for why.
    silt_depth: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # This step's per-node silt *increment* (lakes.solve_lakes_prognostic) -- erosion.py adds it directly
    # into terrain `elevation`, so a lake/endorheic basin genuinely fills in over time. Always
    # >= 0, nonzero only under standing water this step. Defaulted, same reasoning as above.
    silt_deposited: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # This step's fully-resolved depression hierarchy (`lakes.build_lake_hierarchy`), built
    # from the lake-routing surface in `hypsometry` and integrated against opening lake storage, exposed
    # here rather than discarded so a caller needing basin floor/outlet/current-water info
    # (main.py's Lake Inspector) can read it straight off these already-resolved `Lake` objects
    # instead of rebuilding its own hierarchy -- which is more than a wasted computation:
    # depression-hierarchy topology is sensitive enough to small elevation shifts (e.g.
    # rebuilding *after* erosion has folded in this step's silt/deposition) that the two
    # rebuilds can genuinely disagree on which basin merged with which -- confirmed directly as
    # a real bug this way: a lake whose reported `outlet_elevation_m` sat *below* its own
    # `floor_elevation_m`. Also defaulted, same backward-compatibility reasoning as
    # `lake_events`/`silt_depth` above.
    lake_forest: list["lakes.Lake"] = field(default_factory=list)
    # The `CellHypsometry` `lake_forest` was resolved against, kept for the same reason: a
    # lake's lowest ground is `hypsometry.dry_level(members)`, below `Lake.floor_elevation`
    # (the lowest cell *mean*) by the floor cell's sub-cell relief, and a lake wet only in that
    # low ground has its surface below `floor_elevation` (issue #344). None until hydrology
    # has run with it. Defaulted, same reasoning as `lake_events` above.
    hypsometry: "lakes.CellHypsometry | None" = None
    # Ice's own downhill flow target: the ground's flow_target off the ice, and down the ice
    # surface on it (`_ice_surface_flow_target`). erosion.py routes glacially-eroded till along this, not
    # flow_target, so it travels with the ice's real flow path out to the glacier's melting
    # margin (a terminal moraine/outwash deposit) instead of being stranded wherever it was
    # scoured. Also defaulted, same backward-compatibility reasoning as lake_events above.
    ice_flow_target: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int64))
    # True wherever lake_depth is standing water AND lakes._classify_tier currently reads that
    # body as sea tier (large enough, see lakes.SEA_MIN_FLOODED_AREA_KM2) rather than lake tier
    # -- climate.py's own moisture source and render_image.py's overlay both key off this the
    # same way they already key off lake_depth. Also defaulted, same backward-compatibility
    # reasoning as lake_events above -- a cache loaded from a save written before this field
    # existed has none of it, so every reader treats a shape-0/mismatched array as "no sea
    # anywhere" via the same guard sample_is_ocean already uses for a stale/absent cache.
    is_sea: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    # Prior-step channel_width (erosion.py still owns growing it -- same one-step-stale
    # tolerance as channel_depth elsewhere in this module), aligned with points/elevation.
    # render_image.py's `_draw_rivers` reads this directly so it stays a pure function of
    # HydrologyFields alone, rather than re-deriving it from world.plates the way
    # render_image.py's node-cloud-aligned fields (elevation, channel_depth for hillshade) do --
    # unlike those, HydrologyFields is unit-tested via hand-built fixtures fully decoupled from
    # any real Plate. Also defaulted, same backward-compatibility reasoning as is_sea above --
    # a cache loaded from a save written before this field existed has none of it, so a reader
    # detects the shape-0/mismatched array as "stale/absent" the same way is_sea's own guard does.
    channel_width: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # This step's new breach notches (breaching.breach_depressions), in metres. erosion.py adds
    # them to the persisted breach_notch_depth_m so that the next step's passage elevation
    # keeps them. Empty when breaching is off. Defaulted, for the same backward-compatibility
    # reason as is_sea.
    breach_notch_m: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # This step's glacier solve (issue #353): the ice ledger, per-body budgets, plastic
    # thickness, thermal state, balance flux and sliding speed erosion.py abrades with.
    # `glacier_depth` above already includes it. A plain None default (a class attribute),
    # so a cache pickled before this field existed still reads as "no ice diagnostics".
    ice: "IceStep | None" = None
    # Physical river discharge (issue #355, see "Water units" below): land-node through-flow
    # and ocean-mouth inflow of the m^3/yr runoff-plus-meltwater routing, in m^3/s. Plain None
    # default, like `ice`, so a cache pickled before this existed still loads.
    discharge_m3_s: np.ndarray | None = None
    # Nodes whose `flow_target` is a spill rather than steepest descent: a filled basin's sink
    # routed to its outlet, or a united lake's sinks pooled at its lowest one. Such an edge can
    # span a whole lake, so river drawing follows the spill path instead (`flow_segments`,
    # #520). Plain None default, like `ice`, so a cache pickled before this existed still loads.
    should_spill: np.ndarray | None = None
    # This step's breach-surge sources (`lake_breach_source + rim_breach_source`), in model
    # units. They're kept out of `discharge_m3_s`, but they still reach every consumer of the
    # legacy `flow_accum`/`water_deposited` routing (see "Water units").
    breach_surge: np.ndarray | None = None
    # Routed breach forcing in model units, aligned with the drainage graph. River erosion
    # consumes it separately from physical discharge; other legacy consumers retain the
    # combined routing until their own migration. None keeps older pickled caches readable.
    breach_surge_accum: np.ndarray | None = None
    # External water settled in the hierarchy before lake-to-lake spill transfers. Wet-cell
    # rain is routed within the lake at zero transit loss; dry runoff uses dry-area-scaled
    # transit loss, while glacier melt keeps its full per-node loss. D1's resolver can transfer these source terms internally without
    # counting the same water twice in the world ledger (#587).
    lake_external_supply_m3_per_yr: np.ndarray = field(default_factory=lambda: np.zeros(0))
    lake_external_wet_precip_m3_per_yr: np.ndarray = field(default_factory=lambda: np.zeros(0))
    lake_external_dry_runoff_m3_per_yr: np.ndarray = field(default_factory=lambda: np.zeros(0))
    lake_external_meltwater_m3_per_yr: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # Water released from last step's river inventory, whichever source first supplied it (#725).
    lake_external_river_storage_m3_per_yr: np.ndarray = field(default_factory=lambda: np.zeros(0))
    lake_water_ledger: "lakes.LakeStepLedger | None" = None
    # Water-equivalent cap state, appended to preserve prior positional constructor fields.
    lake_ice_m: np.ndarray = field(default_factory=lambda: np.zeros(0))
    # D7's display-only mask from the same freezing season that drove this lake solve.
    perennial_lake_ice: np.ndarray | None = None
    # Opt-in event accounting; omitted from saves because it is a transient diagnostic.
    lake_solve_trace: "lakes.LakeSolveTrace | None" = None
    lake_trace_node_ids: np.ndarray | None = None
    # Persistent river water-equivalent depth and its step budgets (RFC 0016 G0, #725).
    river_water_m: np.ndarray = field(default_factory=lambda: np.zeros(0))
    river_water_ledger: "RiverWaterLedger | None" = None
    land_water_ledger: "LandWaterLedger | None" = None
    glacier_water_ledger: "GlacierWaterLedger | None" = None
    # This step's per-reach volumes in m^3, not saved. `river_water_inflow_m3` is the routed
    # inflow plus local sources; outflow is before transit loss, routed after it.
    river_water_inflow_m3: np.ndarray | None = None
    river_water_outflow_m3: np.ndarray | None = None
    river_water_routed_m3: np.ndarray | None = None
    river_water_evaporation_m3: np.ndarray | None = None
    river_water_residual_m3: np.ndarray | None = None
    river_water_initial_m3: np.ndarray | None = None
    glacier_meltwater_ledger: "MeltwaterSourceLedger | None" = None
    bare_snowmelt_ledger: "MeltwaterSourceLedger | None" = None
    warm_thick_surface_melt_m3: float | None = None
    glacier_drainage: "GlacierDrainageDiagnostics | None" = None
    # Not fields: `compute_hydrology` also sets the `_MARCH_READOUTS` attributes (the step's
    # steady land water sources, their transit loss, the breach gate's water balance and
    # bedrock rates) for the #867 river march (`river_substeps.march_rivers`), which re-routes
    # them on the terrain its slices cut. Plain attributes, like `_spill_path_cache`, so
    # neither a pickle nor a v5 save carries them; every step's own `compute_hydrology`
    # sets them before erosion asks for the march, so a loaded cache never needs them.

    def __deepcopy__(self, memo: dict) -> "HydrologyFields":
        """Preserve live readouts/traces across in-memory snapshots (unlike `__getstate__`)."""
        import copy

        cls = self.__class__
        result = cls.__new__(cls)
        memo[id(self)] = result
        for k, v in self.__dict__.items():
            setattr(result, k, copy.deepcopy(v, memo))
        return result

    def __getstate__(self) -> dict:
        # The spill-path drawing cache (`_spill_path_cache`) is rebuilt on first use, so a save
        # never carries paths from older drawing rules.
        state = self.__dict__.copy()
        state.pop("_spill_path_cache", None)
        state.pop("lake_solve_trace", None)
        state.pop("lake_trace_node_ids", None)
        for key in _RIVER_REACH_READOUTS + _MARCH_READOUTS:
            state.pop(key, None)
        return state


@dataclass
class RiverWaterLedger:
    """Per-step whole-network river inventory budget, all volumes in m^3. Evaporation is the
    in-transit loss the routing has always charged; it now comes out of the reach outflow.
    `land_settlement_m3` reached a land sink or lake sink. Reach transfers are internal.
    `unlocated_ocean_export_m3` is the subset of ocean export without a resolved river mouth."""

    input_m3: float
    lake_overflow_m3: float
    initial_storage_m3: float
    final_storage_m3: float
    gross_outflow_m3: float
    evaporation_m3: float
    land_settlement_m3: float
    ocean_export_m3: float
    residual_m3: float
    max_reach_residual_m3: float
    unlocated_ocean_export_m3: float = 0.0


@dataclass
class MeltwaterSourceLedger:
    """Destinations of one step's new meltwater input, in m³ (#1019).

    River storage is the share of this step's input retained in reaches. Water already
    in a reach at the start is accounted for by the river ledger, independently of these
    source budgets.
    """

    input_m3: float
    lake_supply_m3: float
    land_settlement_m3: float
    ocean_export_m3: float
    transit_loss_m3: float
    river_storage_m3: float

    @property
    def residual_m3(self) -> float:
        return (
            self.input_m3 - self.lake_supply_m3 - self.land_settlement_m3
            - self.ocean_export_m3 - self.transit_loss_m3 - self.river_storage_m3
        )


@dataclass
class GlacierDrainageDiagnostics:
    """Filled hydraulic pits, connected filled regions and interval throughput (#1019)."""

    filled_pit_count: int
    filled_region_count: int
    filled_pit_throughput_m3: float
    unresolved_m3: float


@dataclass
class RiverRoutingResult:
    """Reservoir update and routed interval volumes aligned to HydrologyFields nodes."""

    initial_storage_m3: np.ndarray
    storage_m3: np.ndarray
    outflow_m3: np.ndarray
    routed_m3: np.ndarray
    settled_runoff_m3: np.ndarray
    settled_meltwater_m3: np.ndarray
    settled_prior_storage_m3: np.ndarray
    cycle_settlement_m3: np.ndarray
    ocean_export_m3: np.ndarray
    evaporation_m3: np.ndarray
    inflow_m3: np.ndarray
    reach_residual_m3: np.ndarray
    ledger: RiverWaterLedger

    @property
    def settled_m3(self) -> np.ndarray:
        return self.settled_runoff_m3 + self.settled_meltwater_m3 + self.settled_prior_storage_m3


@dataclass
class LandWaterLedger:
    """RFC 0016 G0 rain-only land budget for one step, in m^3 (#725). This is an interim
    boundary: snow accumulation and ice storage are outside it, and `meltwater_m3` now enters
    in physical water (RFC 0015 D1, #789: ice converts by mass), so its closure is not the
    full G0 gate (see `full_land_water_residual_m3`). Rain and melt on grounded marine
    ice are included in the inputs and ocean export.
    `stranded_overflow_m3` is lake overflow that could not be delivered to the ocean, for
    example because a world has no ocean node. With a receiving ocean, terminal sink and cycle
    settlements from exported overflow are transferred there (#731). `residual_m3` is what
    remains after these named destinations. `land_sink_settlement_m3` separately records routed
    external supply that reaches a land sink with no active lake body."""

    rain_m3: float
    meltwater_m3: float
    dry_et_m3: float
    river_evaporation_m3: float
    lake_evaporation_m3: float
    lake_sublimation_m3: float
    ocean_export_m3: float
    river_storage_change_m3: float
    lake_liquid_change_m3: float
    lake_ice_change_m3: float
    stranded_overflow_m3: float
    land_sink_settlement_m3: float
    lake_to_glacier_m3: float = 0.0

    @property
    def residual_m3(self) -> float:
        return (
            self.rain_m3 + self.meltwater_m3 - self.dry_et_m3 - self.river_evaporation_m3
            - self.lake_evaporation_m3 - self.lake_sublimation_m3 - self.ocean_export_m3
            - self.river_storage_change_m3 - self.lake_liquid_change_m3 - self.lake_ice_change_m3
            - self.stranded_overflow_m3 - self.land_sink_settlement_m3 - self.lake_to_glacier_m3
        )


def full_land_water_residual_m3(land: LandWaterLedger, glacier: "GlacierWaterLedger") -> float:
    """RFC 0016 G0's diagnostic precipitation ledger: the rain-only budget plus frozen input,
    less the interim account's growth and the release it books outward (#732). The scaled
    `land.meltwater_m3` stays a separate input, and nothing subtracts it from frozen water.

    The frozen terms cancel by construction, so this equals `land.residual_m3` to floating
    point: it can't show the account is right, only name every term. The account's own checks
    are its partition, `GlacierWaterLedger.residual_m3` and the size of its release."""
    return (
        land.residual_m3 + glacier.external_input_m3 + glacier.lake_cap_transfer_m3
        - (glacier.closing_m3 - glacier.opening_m3) - glacier.outward_m3
    )


def partition_precipitation_m3(
    precipitation_mm: np.ndarray, is_frozen: np.ndarray, area_m2: np.ndarray, years: float
) -> tuple[np.ndarray, np.ndarray]:
    """(liquid, frozen) physical volume per node over `years`, RFC 0016 G0's partition of the
    diagnostic precipitation on the existing mask, before any scaled glacier conversion (#732)."""
    volume_m3 = np.clip(precipitation_mm, 0.0, None) / 1000.0 * area_m2 * years
    return np.where(is_frozen, 0.0, volume_m3), np.where(is_frozen, volume_m3, 0.0)


# Residence-time ceiling for a reach with almost no flow: an engineering regularization so
# stored water drains from a dry reach, not a measured hydraulic value (RFC 0016 G0, #725).
RIVER_MAX_RESIDENCE_SECONDS = 365.25 * 24.0 * 60.0 * 60.0


def _gather_nodes(
    world: "World",
    node_cloud: tuple[np.ndarray, list[Plate]] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray, list[Plate]]:
    """Every node's world position, elevation, prior lake_depth, prior glacier_depth, prior
    channel_depth, prior channel_width, prior silt_depth, and whether it's ocean (the bare
    `elevation <= world.sea_level_m` test -- `compute_hydrology` refines this to a
    connectivity-aware mask once the k-NN graph exists, see `connected_ocean_mask`),
    concatenated, alongside the ordered list of plates that contributed
    them -- same shape as erosion.py's/bathymetry.py's own _gather_nodes. channel_depth/
    channel_width are read-only here (erosion.py still owns growing both) -- flow direction
    just needs to know where an established channel already is (see
    _compute_flow_direction), and channel_width is carried through purely so
    `HydrologyFields.channel_width` (render_image.py's river-color-blend input) doesn't need
    its own separate world.plates read. `node_cloud`, when
    passed (see compute_hydrology), reuses an already-gathered (points, plates_in_order) pair
    instead of re-deriving every node's world position from scratch -- see
    plates.gather_node_positions's own docstring for why."""
    points, plates_in_order = node_cloud if node_cloud is not None else gather_node_positions(world.plates)
    if not plates_in_order:
        empty = np.zeros(0)
        return np.zeros((0, 3)), empty, empty, empty, empty, empty, empty, np.zeros(0, dtype=bool), []
    elevation = collect_all_elevation(plates_in_order)
    prev_lake_depth = collect_all_lake_depth(plates_in_order)
    prev_glacier_depth = collect_all_glacier_depth(plates_in_order)
    prev_channel_depth = collect_all_channel_depth(plates_in_order)
    prev_channel_width = collect_all_channel_width(plates_in_order)
    # The silt record describes lake silt still in the mobile cover (see erosion.py), so it
    # never reads more than the cover holds -- tectonics can strip cover between steps.
    prev_silt_depth = np.minimum(
        collect_all_silt_depth(plates_in_order),
        np.concatenate([p.collect("mobile_cover_m") for p in plates_in_order]),
    )
    is_ocean = elevation <= world.sea_level_m
    return (
        points, elevation, prev_lake_depth, prev_glacier_depth, prev_channel_depth, prev_channel_width,
        prev_silt_depth, is_ocean, plates_in_order,
    )


def _build_neighbor_graph(points: np.ndarray, world: "World | None" = None) -> np.ndarray:
    n = len(points)
    k = min(FLOW_NEIGHBOR_COUNT, n - 1)
    # `world`, when passed (compute_hydrology's own per-step call does), shares this tree via
    # plates.cached_node_position_tree with every other per-step full-node-cloud query
    # (climate.py's own resample, erosion.py's slope/earthquake/wind-deposit queries) instead
    # of rebuilding an equivalent one from scratch -- see that function's own docstring.
    # `world=None` (connected_ocean_mask's own fallback build, and direct unit-test calls)
    # builds a fresh index, queried exactly once (one batched k-NN query over every node at
    # once). Either way, an exact k-nearest-neighbor search -- results unchanged.
    tree = (
        cached_node_position_tree(world, points)
        if world is not None
        else SpatialIndex(points)
    )
    _, neighbor_idx = tree.query(points, k=k + 1, workers=query_workers(n))
    # Column 0 is always the point itself, at distance 0. Dropping it leaves a strided view;
    # one contiguous int64 copy here saves every Rust kernel that reads the table from
    # copying it again on each call (#1043).
    return np.ascontiguousarray(neighbor_idx[:, 1:], dtype=np.int64)


def _below_sea_components_kernel(below: np.ndarray, neighbor_idx: np.ndarray) -> np.ndarray:
    """Union-find over the `neighbor_idx` edges joining two `below` nodes, labelled in
    order of each component's lowest node index."""
    n, k = neighbor_idx.shape
    parent = np.arange(n)
    for i in range(n):
        if not below[i]:
            continue
        for j in range(k):
            nb = neighbor_idx[i, j]
            if not below[nb]:
                continue
            ri = i
            while parent[ri] != ri:
                parent[ri] = parent[parent[ri]]
                ri = parent[ri]
            rj = nb
            while parent[rj] != rj:
                parent[rj] = parent[parent[rj]]
                rj = parent[rj]
            if ri != rj:
                parent[ri] = rj
    labels = np.empty(n, dtype=np.int32)
    root_label = np.full(n, -1, dtype=np.int32)
    count = 0
    for i in range(n):
        r = i
        while parent[r] != r:
            parent[r] = parent[parent[r]]
            r = parent[r]
        if root_label[r] < 0:
            root_label[r] = count
            count += 1
        labels[i] = root_label[r]
    return labels


def _below_sea_components(below: np.ndarray, neighbor_idx: np.ndarray, *, rust_graph=None) -> np.ndarray:
    """Connected-component label per node over the `neighbor_idx` edges joining two
    below-sea-level nodes. Shared by `connected_ocean_mask` and
    `force_earth_strait_connections`, which must agree on the components.

    A union-find over the neighbor table (#147: the glacier march asks once per substep,
    and building a sparse graph for `scipy.sparse.csgraph.connected_components` each time
    cost more than the labelling). Labels are numbered by each component's lowest node,
    as scipy numbers them, so callers that pick a component by label see no change."""
    if _glacier_rust.RUST_AVAILABLE:
        return _glacier_rust.below_sea_components(below, neighbor_idx, rust_graph=rust_graph)
    return _below_sea_components_kernel(
        np.ascontiguousarray(below, dtype=np.bool_), np.ascontiguousarray(neighbor_idx, dtype=np.int64)
    )


def connected_ocean_mask(
    points: np.ndarray,
    elevation: np.ndarray,
    sea_level_m: float,
    neighbor_idx: np.ndarray | None = None,
    *,
    areas_m2: np.ndarray | None = None,
    prior_ocean: np.ndarray | None = None,
    rust_graph=None,
) -> np.ndarray:
    """Per-node bool, True only where a node is both below sea level *and* part of the world
    ocean -- the single largest connected below-sea-level body, plus any other body that is an
    enclosed ocean (`_enclosed_ocean_components`: at least `ENCLOSED_OCEAN_MIN_AREA_KM2`, or
    `ENCLOSED_OCEAN_KEEP_AREA_KM2` for a body that was ocean last step; see those constants for
    why). Found by a connected-components pass
    (`scipy.sparse.csgraph`, same tool `plates.node_components` uses) over the k-NN graph
    restricted to below-sea-level nodes. Every *other* below-sea-level region -- an enclosed
    interior depression that erosion or plate deformation dropped beneath sea level without
    ever connecting it to open water -- comes back False, so hydrology treats it as an ordinary
    endorheic basin (rivers pool there and silt it in, see lakes.py) and biome/climate code
    stops painting it as shallow ocean.

    `areas_m2` is each node's area (equal cells over the sphere when omitted), and
    `prior_ocean` last step's ocean resampled onto these nodes (no hysteresis when omitted). `neighbor_idx` (this module's own FLOW_NEIGHBOR_COUNT graph) is reused when
    passed, else a fresh graph is built from `points`. Returns the bare `elevation <=
    sea_level_m` mask unchanged when there are too few nodes to build a graph, or when every
    below-sea-level node is already one connected body -- the ordinary single-ocean world, the
    common case."""
    below = elevation <= sea_level_m
    n = len(elevation)
    if areas_m2 is not None and len(areas_m2) != n:
        raise ValueError(f"areas_m2 has {len(areas_m2)} entries for {n} nodes")
    if prior_ocean is not None and len(prior_ocean) != n:
        raise ValueError(f"prior_ocean has {len(prior_ocean)} entries for {n} nodes")
    if n == 0 or not below.any() or below.all():
        return below
    if neighbor_idx is None:
        if n <= FLOW_NEIGHBOR_COUNT:
            return below
        neighbor_idx = _build_neighbor_graph(points)

    if _glacier_rust.RUST_AVAILABLE:
        return _glacier_rust.connected_ocean_mask(
            elevation,
            sea_level_m,
            neighbor_idx,
            areas_m2=areas_m2,
            prior_ocean=prior_ocean,
            enclosed_min_area_km2=ENCLOSED_OCEAN_MIN_AREA_KM2,
            enclosed_keep_area_km2=ENCLOSED_OCEAN_KEEP_AREA_KM2,
            planet_radius_km=PLANET_RADIUS_KM,
            rust_graph=rust_graph,
        )

    labels = _below_sea_components(below, neighbor_idx)

    below_idx = np.nonzero(below)[0]
    below_labels = labels[below_idx]
    if np.unique(below_labels).size <= 1:
        return below  # every below-sea-level node is one connected ocean already
    counts = np.bincount(below_labels)
    # The largest component (by area, matching the enclosed-basin rule below; on a
    # variable-density node cloud the largest by node count need not be the largest body)
    # is always ocean, whatever its floor -- the enclosed-basin rule only gates whether some
    # *other* component also counts, and must not demote the whole ocean to "no ocean at
    # all" on a small world, toy test fixtures included.
    qualifies, component_area_m2 = _enclosed_ocean_components(
        below_idx, below_labels, len(counts), n,
        areas_m2=areas_m2, prior_ocean=prior_ocean,
    )
    qualifies[component_area_m2.argmax()] = True
    ocean_labels = np.nonzero(qualifies)[0]
    return below & np.isin(labels, ocean_labels)


def _enclosed_ocean_components(
    below_idx: np.ndarray,
    below_labels: np.ndarray,
    n_labels: int,
    n: int,
    *,
    areas_m2: np.ndarray | None,
    prior_ocean: np.ndarray | None,
) -> np.ndarray:
    """Per component label, whether it is an enclosed ocean: at least
    `ENCLOSED_OCEAN_MIN_AREA_KM2`, or `ENCLOSED_OCEAN_KEEP_AREA_KM2` when most of its area
    was ocean last step (`prior_ocean`; see `ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION`).
    Also returns each component's area in m^2, so the caller can pick the largest body by
    area rather than by node count."""
    node_area = (
        np.asarray(areas_m2, dtype=float)[below_idx] if areas_m2 is not None
        else np.full(len(below_idx), 4.0 * np.pi * (PLANET_RADIUS_KM * 1000.0) ** 2 / n)
    )
    area_m2 = np.bincount(below_labels, weights=node_area, minlength=n_labels)
    prior_ocean_area_m2 = (
        np.bincount(
            below_labels,
            weights=np.where(np.asarray(prior_ocean, dtype=bool)[below_idx], node_area, 0.0),
            minlength=n_labels,
        )
        if prior_ocean is not None else np.zeros(n_labels)
    )
    was_ocean = prior_ocean_area_m2 >= ENCLOSED_OCEAN_KEEP_OVERLAP_FRACTION * area_m2
    threshold_m2 = np.where(was_ocean, ENCLOSED_OCEAN_KEEP_AREA_KM2, ENCLOSED_OCEAN_MIN_AREA_KM2) * 1e6
    return area_m2 >= threshold_m2, area_m2


# (lon, lat) degrees on each side of a real strait narrower than this engine can ever resolve
# on its own -- see real_plates.py's own module comment for why Gibraltar specifically is
# narrower than even the "earth" premade world's exact coastline raster, a limit of the
# source cartographic data itself, not a bug in that bake. Only consulted for that one
# premade world (see `force_earth_strait_connections`'s caller) -- a coordinate this specific
# is never meaningful for a hand-drawn or procedurally generated world.
_FORCED_EARTH_STRAITS_LONLAT = [
    ((-6.5, 35.9), (-3.5, 35.9)),  # Gibraltar: just inside the Atlantic, just inside the Mediterranean
]


def force_earth_strait_connections(
    points: np.ndarray, is_ocean: np.ndarray, elevation: np.ndarray, sea_level_m: float, neighbor_idx: np.ndarray
) -> np.ndarray:
    """`is_ocean` (`connected_ocean_mask`'s own result) with every strait in
    `_FORCED_EARTH_STRAITS_LONLAT` counted as connected regardless of whether any node
    actually sits in the gap -- the "earth" premade world's one deliberate exception to
    letting node placement alone decide ocean connectivity (its caller gates this to that one
    premade world). Recomputes the same below-sea-level connected-components labeling
    `connected_ocean_mask` already did (cheap: the k-NN graph is already built) purely to find
    which component each strait's two sides falls in; a no-op for a strait where either side
    isn't actually below sea level this step (ice age glaciation, or plate motion has since
    pushed that coordinate above water), or where they're already connected (a node happens to
    sit in the gap; ordinary `connected_ocean_mask` output already has this right)."""
    n = len(elevation)
    below = elevation <= sea_level_m
    if n == 0 or not np.any(below):
        return is_ocean
    labels = _below_sea_components(below, neighbor_idx)

    tree = SpatialIndex(points)
    for (lon_a, lat_a), (lon_b, lat_b) in _FORCED_EARTH_STRAITS_LONLAT:
        side_xyz = geometry.latlon_to_xyz(np.radians([lat_a, lat_b]), np.radians([lon_a, lon_b]))
        _, (idx_a, idx_b) = tree.query(side_xyz)
        if not (below[idx_a] and below[idx_b]) or labels[idx_a] == labels[idx_b]:
            continue
        if is_ocean[idx_a] or is_ocean[idx_b]:
            is_ocean = is_ocean | (labels == labels[idx_a]) | (labels == labels[idx_b])
    return is_ocean


# Holds the most recent (hydro, query_xyz, idx, resample_mode) from either
# `sample_is_ocean`/`sample_is_sea` below, so a call to one immediately followed by a call to
# the other *for the same (hydrology cache, query points, resample mode)* -- climate.py's
# `_sample_elevation_and_crust` and render_image.py's `_biome_fields` both do exactly this,
# back-to-back, against the same `world_xyz` -- reuses the first call's tree/index build+query
# instead of repeating an identical one just to read out a different boolean field. Keyed by
# real object identity (`is`, not `id()`, which CPython can recycle once an object is freed)
# held in the tuple itself, so a mismatch can only ever cause an extra (still-correct) rebuild,
# never a stale hit. `resample_mode` (issue #133 phase 2) joins the key alongside identity, not
# just to pick the source below, but because it's plain data -- unlike `hydro`/`query_xyz`,
# comparing it by value rather than `is` is correct and cheap.
_LAST_NEAREST_HYDRO_NODE: tuple[object, object, np.ndarray, str] | None = None

# The cKDTree half of the cache above, held separately (and keyed on `hydro` alone, not also
# `query_xyz`) because a *different* query_xyz this same step -- the climate grid, then later
# the render grid, both resampling the same `hydro.points` -- still shouldn't pay a fresh
# ~130K-node tree build just because the point above's exact-match cache misses on
# `query_xyz`. Not stored as a field on `HydrologyFields` itself: `World.hydrology_cache` is
# part of the pickled save-file object graph (see persistence.py), so a tree living there
# would round-trip through every save/load for no benefit -- a plain module global, like
# `_LAST_NEAREST_HYDRO_NODE` above, never enters that graph at all. Same identity-keyed,
# worst-case-is-an-extra-rebuild safety as that cache.
_LAST_OCEAN_TREE: tuple[object, SpatialIndex] | None = None

# The "healpix" World.node_cloud_resample_mode analogue of _LAST_OCEAN_TREE above (issue #133
# phase 2) -- same module-global, not-on-World placement (and the same reasoning: a save/load
# round-trip through World.hydrology_cache would carry a HealpixGrid/NodePixelIndex for no
# benefit), split the same way plates.cached_node_healpix_index splits World's own pair: the
# HealpixGrid itself (keyed by nside, a pure function of hydro.points' node *count*) versus the
# per-hydro-cache scatter+fill population, since hydro.points only actually changes identity
# once per step_world (a new HydrologyFields object), the same cadence _LAST_OCEAN_TREE reuses
# at today.
_LAST_OCEAN_HEALPIX_GRID: tuple[int, healpix_grid.HealpixGrid] | None = None
_LAST_OCEAN_HEALPIX_INDEX: tuple[object, healpix_grid.NodePixelIndex] | None = None

# Issue #133 phase 4: phase 2 measured "healpix" mode's is_ocean disagreeing with "kdtree" in a
# dilated/eroded coastal band 16.1% of the time (vs. 0.03% interior) at the default 1:1
# node-count sizing -- real, not a formality, since this is exactly where is_ocean correctness
# matters most. A finer ocean grid was one of the two levers that write-up flagged (the other,
# an is_ocean-aware scatter tie-break, is unimplemented). Measured directly (throwaway spike,
# same seed=0/node_density=4.0/4-step world the phase 2/3 numbers above used): 2x -> 11.4%
# coastal, 4x -> 7.2%, 8x -> 5.4% -- diminishing returns, and 8x's one-time HealpixGrid.build()
# cost (~67s at this node count) makes it impractical. 4x was chosen as the best cost/accuracy
# trade: ~55% relative reduction in coastal mismatch for a per-`step_world` fill cost of
# ~65-90ms (vs. ~24ms at 1x) against a step that otherwise takes several *seconds* -- and the
# grid itself (unlike the fill) is built once per node-count bracket, not every step. Still not
# zero, so this alone doesn't clear the phase-4 default-flip gate; see docs/profiling.md's
# "Phase 4" section for the full numbers and that decision.
_OCEAN_NSIDE_OVERSAMPLE = 4


def _ocean_node_tree(hydro: "HydrologyFields") -> SpatialIndex:
    global _LAST_OCEAN_TREE
    cached = _LAST_OCEAN_TREE
    if cached is not None and cached[0] is hydro:
        return cached[1]
    tree = SpatialIndex(hydro.points)
    _LAST_OCEAN_TREE = (hydro, tree)
    return tree


def _ocean_node_healpix_index(hydro: "HydrologyFields") -> healpix_grid.NodePixelIndex:
    """The `"healpix"` counterpart to `_ocean_node_tree` immediately above -- see
    `_LAST_OCEAN_HEALPIX_GRID`/`_LAST_OCEAN_HEALPIX_INDEX`'s own comment for the caching split."""
    global _LAST_OCEAN_HEALPIX_GRID, _LAST_OCEAN_HEALPIX_INDEX
    cached_index = _LAST_OCEAN_HEALPIX_INDEX
    if cached_index is not None and cached_index[0] is hydro:
        return cached_index[1]
    nside = healpix_grid.nside_for_node_count(len(hydro.points), oversample=_OCEAN_NSIDE_OVERSAMPLE)
    cached_grid = _LAST_OCEAN_HEALPIX_GRID
    if cached_grid is not None and cached_grid[0] == nside:
        grid = cached_grid[1]
    else:
        grid = healpix_grid.build(nside)
        _LAST_OCEAN_HEALPIX_GRID = (nside, grid)
    index = healpix_grid.build_node_pixel_index(grid, hydro.points)
    _LAST_OCEAN_HEALPIX_INDEX = (hydro, index)
    return index


def _nearest_hydro_node_idx(hydro: "HydrologyFields", query_xyz: np.ndarray, resample_mode: str = "kdtree") -> np.ndarray:
    """Nearest-node index from last step's `hydro.points` for each `query_xyz` point --
    `resample_mode` (`World.node_cloud_resample_mode`, issue #133 phase 2) picks `_ocean_node_tree`
    (`cKDTree`, default) or `_ocean_node_healpix_index` (`NodePixelIndex`); folded into the
    single-entry cache key below alongside `hydro`/`query_xyz` identity so a mode flip
    mid-process (e.g. a test flipping `World.node_cloud_resample_mode`) can't serve a stale
    cross-mode hit."""
    global _LAST_NEAREST_HYDRO_NODE
    cached = _LAST_NEAREST_HYDRO_NODE
    if cached is not None and cached[0] is hydro and cached[1] is query_xyz and cached[3] == resample_mode:
        return cached[2]
    flat_xyz = np.asarray(query_xyz).reshape(-1, 3)
    source = _ocean_node_healpix_index(hydro) if resample_mode == "healpix" else _ocean_node_tree(hydro)
    _, idx = source.query(flat_xyz, workers=query_workers(len(flat_xyz)))
    _LAST_NEAREST_HYDRO_NODE = (hydro, query_xyz, idx, resample_mode)
    return idx


def sample_is_ocean(world: "World", query_xyz: np.ndarray, fallback_is_ocean: np.ndarray) -> np.ndarray:
    """Connectivity-aware `is_ocean` (see `connected_ocean_mask`) resampled onto arbitrary
    `query_xyz` (any shape, trailing axis 3) from last step's `world.hydrology_cache` --
    nearest-node, the same self-contained cKDTree resample `coastline._lake_mask_on_grid` does
    for lake_depth (a fresh query here, not the caller's own `idx`, so it stays correct even
    when plate topology changed between that cache and this call). `fallback_is_ocean` (a bare
    `elevation <= sea_level_m` mask the caller already has) is returned unchanged before the
    first step, when no hydrology cache exists yet; the result otherwise has
    `fallback_is_ocean`'s shape. Resamples through `_nearest_hydro_node_idx` under
    `world.node_cloud_resample_mode` (issue #133 phase 2) the same way every other node-cloud
    resample in this codebase now does."""
    hydro = getattr(world, "hydrology_cache", None)
    if hydro is None or len(hydro.points) == 0 or len(hydro.is_ocean) != len(hydro.points):
        return fallback_is_ocean
    idx = _nearest_hydro_node_idx(hydro, query_xyz, getattr(world, "node_cloud_resample_mode", "kdtree"))
    return hydro.is_ocean[idx].reshape(fallback_is_ocean.shape)


def sample_is_sea(world: "World", query_xyz: np.ndarray, fallback_is_sea: np.ndarray) -> np.ndarray:
    """Same resample-from-cache contract as `sample_is_ocean` immediately above, for
    `HydrologyFields.is_sea` (lakes.py's sea-tier classification, see `lakes._classify_tier`):
    climate.py's own moisture source and render_image.py's overlay both need this on their own
    grid the same way they already need `is_ocean`/`lake_depth`. `fallback_is_sea` (all-False
    -- nothing is a sea before the world's first hydrology pass) is returned unchanged when no
    cache exists yet, or when a loaded cache predates this field (`HydrologyFields.is_sea`'s own
    comment -- an old save's cached object simply has no such attribute at all)."""
    hydro = getattr(world, "hydrology_cache", None)
    hydro_is_sea = getattr(hydro, "is_sea", None) if hydro is not None else None
    if hydro is None or len(hydro.points) == 0 or hydro_is_sea is None or len(hydro_is_sea) != len(hydro.points):
        return fallback_is_sea
    idx = _nearest_hydro_node_idx(hydro, query_xyz, getattr(world, "node_cloud_resample_mode", "kdtree"))
    return hydro_is_sea[idx].reshape(fallback_is_sea.shape)


def sample_perennial_lake_ice(world: "World", query_xyz: np.ndarray) -> np.ndarray | None:
    """Read the lake solve's D7 mask, when the cache records it (#1014)."""
    hydro = world.hydrology_cache
    mask = getattr(hydro, "perennial_lake_ice", None)
    if hydro is None or mask is None or mask.shape != (len(hydro.points),) or len(hydro.points) == 0:
        return None
    idx = _nearest_hydro_node_idx(hydro, query_xyz, world.node_cloud_resample_mode)
    return mask[idx].reshape(query_xyz.shape[:-1])


def lake_components(is_lake: np.ndarray, neighbor_idx: np.ndarray) -> list[np.ndarray]:
    """Every connected `is_lake` component (as an array of member node indices) via union-find
    over `neighbor_idx`'s edges, treated as **undirected** here even though the k-NN graph
    itself isn't strictly symmetric (a node isn't guaranteed to be among its own neighbor's k
    nearest). Unlike `_flood_fill_lake_extent`'s directed traversal (fine for its own purpose,
    spreading a water *level* outward from a seed), a same-lake grouping needs two lake nodes
    joined by only a one-directional edge to still read as the same lake, not be split apart by
    an accident of which node happens to list the other as one of its own nearest neighbors.
    Shared building block for `_lake_component_sizes` (below) and main.py's Lake Inspector
    (`GET /world/lakes`/`GET /world/lake_at`), which needs the actual per-lake node groups, not
    just their sizes."""
    n = len(is_lake)
    if not np.any(is_lake):
        return []
    if _lakes_rust.RUST_AVAILABLE:
        indptr, members = _lakes_rust.lake_components(is_lake, neighbor_idx)
        if len(members) == 0:
            return []
        return np.split(members, indptr[1:-1])

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    lake_list = is_lake.tolist()
    neighbor_list = neighbor_idx.tolist()
    for i in range(n):
        if not lake_list[i]:
            continue
        for j in neighbor_list[i]:
            if lake_list[j]:
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[ri] = rj

    lake_idx = np.nonzero(is_lake)[0]
    groups: dict[int, list[int]] = {}
    for i in lake_idx.tolist():
        groups.setdefault(find(i), []).append(i)
    return [np.array(members, dtype=np.int64) for members in groups.values()]


def _lake_component_sizes(is_lake: np.ndarray, neighbor_idx: np.ndarray) -> np.ndarray:
    """Per-node size (node count) of the connected `is_lake` component containing that node, 0
    for every non-lake node -- see `lake_components`, which this just tallies."""
    n = len(is_lake)
    sizes = np.zeros(n, dtype=np.int64)
    for members in lake_components(is_lake, neighbor_idx):
        sizes[members] = len(members)
    return sizes


# In-transit river evaporation on real-unit (m^3/yr) fluxes -- the breach gate and the lake
# inflow -- is a property of the river, not of the step. Those paths take the per-node loss
# at this reference step length (`river_transit_loss_fraction`). The model-unit routing of
# `water_source` keeps `river_evaporation_fraction`'s step-scaled rule.
RIVER_TRANSIT_LOSS_REFERENCE_YEARS = 100_000.0


def river_evaporation_fraction(temperature_c: np.ndarray, years: float, excluded: np.ndarray) -> np.ndarray:
    """Share of the water passing through each node lost to in-transit river evaporation this
    step (see RIVER_EVAPORATION_*), zero where `excluded`."""
    years_myr = years / 1_000_000.0
    fraction = np.clip(temperature_c / RIVER_EVAPORATION_REFERENCE_TEMP_C, 0.0, 1.0) * RIVER_EVAPORATION_RATE_PER_MYR * years_myr
    return np.where(excluded, 0.0, np.clip(fraction, 0.0, RIVER_EVAPORATION_MAX_FRACTION))


def river_transit_loss_fraction(temperature_c: np.ndarray, excluded: np.ndarray) -> np.ndarray:
    """Per-node in-transit evaporation for real-unit fluxes, independent of step length (see
    RIVER_TRANSIT_LOSS_REFERENCE_YEARS)."""
    return river_evaporation_fraction(temperature_c, RIVER_TRANSIT_LOSS_REFERENCE_YEARS, excluded)


# Water units (issue #355). Three kinds of water move along `flow_target`:
# - Physical water, in m^3/yr: precipitation on the lagged wet fraction goes directly to lake
#   storage; dry-area Budyko runoff (`breaching.runoff_mm`) and glacier meltwater
#   (`meltwater_m3_per_yr`) are routed. Dry runoff uses dry-area-scaled transit loss; meltwater
#   keeps the existing per-node transit loss. The source split is exposed on `HydrologyFields` for the
#   D1 lake resolver. Routed through-flow is river discharge, reported in m^3/s
#   (`HydrologyFields.discharge_m3_s`).
# - Glacier meltwater comes from the step's ice ledger. Surface melt, basal melt, overflow,
#   guard shedding and bare-ground snowmelt convert from ice volume to water with the
#   density ratio. Calving goes to the ocean and accumulation stays in the glacier.
# - Liquid water reaching a cold sink enters the lake balance (#539, #991).
# - The breach surge (`HydrologyFields.breach_surge`) is a spilling lake's erosive forcing.
#   It's sized by node count (LAKE_BREACH_EROSION_COEFFICIENT) and is in model units. It is
#   never physical discharge.
# `flow_accum`/`water_deposited` are the legacy routing: stacked mm/yr of liquid
# precipitation, melt and breach surge, with step-scaled evaporation. Step 3 moved erosion,
# width, speed, Inspector flow values and the geology river-mouth boost to physical discharge
# (erosion also gets separately-routed `breach_surge_accum`), and lake silt reads the physical
# lake inflow (#363). No live consumer reads the legacy fields now: they remain only as the
# fallback for hand-built fixtures and caches without `discharge_m3_s`.
SECONDS_PER_YEAR = 3.15576e7
# A reference cell area maps physical catchment discharge back to the old stacked-rainfall
# scale at the default node density. Keeping the old scalar calibration on this fixed area
# preserves its default-density meaning while making a fixed catchment independent of the
# actual node density. The square-spacing estimate is intentionally a reference, not a claim
# about each irregular node's true accounting area.
RIVER_REFERENCE_CELL_AREA_M2 = (PLANET_RADIUS_KM * 1000.0 * line_spacing_rad(DEFAULT_NODE_DENSITY)) ** 2


def discharge_m3_s_to_flow_accum_mm_yr(discharge_m3_s: np.ndarray) -> np.ndarray:
    """Map physical discharge to the legacy mm/yr-equivalent scale at default node density."""
    return np.clip(np.asarray(discharge_m3_s, dtype=float), 0.0, None) * SECONDS_PER_YEAR * 1000.0 / RIVER_REFERENCE_CELL_AREA_M2


def flow_accum_mm_yr_to_discharge_m3_s(flow_accum_mm_yr: np.ndarray | float) -> np.ndarray:
    """Convert the legacy accumulated mm/yr scalar to discharge at the reference cell area."""
    return np.clip(np.asarray(flow_accum_mm_yr, dtype=float), 0.0, None) * RIVER_REFERENCE_CELL_AREA_M2 / (SECONDS_PER_YEAR * 1000.0)


def _extend_river_mask_downstream(
    is_river: np.ndarray,
    flow_target: np.ndarray,
    discharge_m3_s: np.ndarray,
    is_ocean: np.ndarray,
    is_lake: np.ndarray,
) -> np.ndarray:
    """Keep a qualifying river connected to its mouth across positive-flow transit losses.

    Physical discharge can decrease downstream through evaporation, so applying the percentile
    independently at every node can punch gaps in an otherwise-real channel. Once a node is
    selected, include its positive-discharge downstream path up to the first ocean, lake, or dry
    node. The shared visited set keeps this linear in the routed graph even when many selected
    headwaters feed the same mainstem.
    """
    selected = np.array(is_river, dtype=bool, copy=True)
    visited: set[int] = set()
    for source in np.flatnonzero(selected):
        node = int(source)
        while True:
            target = int(flow_target[node])
            if (
                target < 0
                or target >= len(selected)
                or is_ocean[target]
                or is_lake[target]
                or discharge_m3_s[target] <= 0.0
                or target in visited
            ):
                break
            visited.add(target)
            selected[target] = True
            node = target
    return selected


def meltwater_m3_per_yr(melt_m: np.ndarray, areas_m2: np.ndarray, years: float) -> np.ndarray:
    """Glacier meltwater as a rate in m^3/yr: `ice_sheet.step_ice`'s per-node melt (metres of
    ice over the cell, summed over the step) times cell area, divided by the step length. Its
    total over all nodes is `IceLedger.meltwater_m3 / years`. Ice converts by mass (RFC 0015
    D1, #789): a metre of ice is RHO_ICE / RHO_WATER metres of water."""
    from . import ice_sheet as _ice_sheet

    return _ice_sheet.RHO_ICE / _ice_sheet.RHO_WATER * melt_m * areas_m2 / max(years, 1.0)


def _lagged_lake_wet_fraction(
    prev_lake_depth: np.ndarray, hypsometry: "lakes.CellHypsometry"
) -> np.ndarray:
    """Recover each cell's flooded area fraction from persisted mean depth (#587).

    The lake depth is the mean over sub-cell relief, so treating every positive depth as a
    fully wet cell overstates direct rain on shallow lake margins.
    """
    wet_fraction = np.zeros(len(prev_lake_depth), dtype=float)
    wet_idx = np.flatnonzero(prev_lake_depth > 0.0)
    if len(wet_idx):
        level = hypsometry.level_from_depth(prev_lake_depth[wet_idx], wet_idx)
        wet_fraction[wet_idx] = hypsometry.wet_fraction(level, wet_idx)
    return wet_fraction


def _partition_precipitation_sources(
    liquid_precip_mm: np.ndarray,
    evaporation_mm: np.ndarray,
    areas_m2: np.ndarray,
    wet_fraction: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return direct wet-cell rain, dry-cell runoff and dry-cell Budyko ET in m³/yr.

    Budyko runoff is evaluated at the full cell precipitation and then area-partitioned, as
    required for a partly flooded cell: rain over water goes directly to the lake while only
    the dry share incurs land evapotranspiration (#587).
    """
    wet = np.clip(np.asarray(wet_fraction, dtype=float), 0.0, 1.0)
    liquid = np.clip(np.asarray(liquid_precip_mm, dtype=float), 0.0, None)
    full_area_input = liquid / 1000.0 * areas_m2
    dry = 1.0 - wet
    full_runoff = breaching.runoff_mm(liquid, evaporation_mm) / 1000.0 * areas_m2
    runoff = full_runoff * dry
    direct_wet = full_area_input * wet
    dry_et = (full_area_input - full_runoff) * dry
    return direct_wet, runoff, dry_et


def _compute_flow_direction(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    neighbor_idx: np.ndarray,
    water_surface_offset: np.ndarray,
    filled_elevation: np.ndarray,
    spill_target: np.ndarray,
    prev_channel_depth: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Flow target per node, among its k nearest neighbors strictly below its own elevation
    (a downhill candidate) -- preferring whichever candidate already has the deepest
    established channel (`prev_channel_depth > CHANNEL_PREFERENCE_THRESHOLD_M`), falling back
    to plain steepest descent only when *no* downhill candidate has a real channel yet. Real
    rivers meander within, and stay inside, their own existing valley rather than
    recalculating the mathematically steepest path every step -- this is that preference
    applied to routing itself, distinct from (and upstream of) erosion.py's own
    channel_boost, which only affects how *fast* a node erodes once water is already flowing
    there. -1 if there's no downhill candidate at all (a sink) -- unless the sink's current
    water surface (elevation + `water_surface_offset`, the previous step's water surface above
    the cell's centre, a one-step-lagged "memory" of the water surface; compute_hydrology
    recovers it from lake_depth through lakes.CellHypsometry) has already reached its
    basin's true spill point, in which case it redirects to spill_target instead of staying
    a dead-end sink forever. Ocean nodes are never routed (they're a destination, not a
    source).

    Also returns `should_spill`, the exact per-node mask of which sinks got redirected this
    way -- `compute_hydrology` needs this specific mask (not something recomputed after the
    fact from `flow_target == spill_target`, which could false-positive on an ordinary
    steepest-descent node that happens to coincide with a neighboring basin's spill_target) to
    know which lakes just found a real outlet, for the breach-erosion term (see its own
    docstring in `compute_hydrology`).

    The target routes liquid on the ground even at sub-zero annual mean. At an ice margin
    it also receives material routed off the glacier surface (#539, #991)."""
    if _routing_rust.RUST_AVAILABLE:
        return _routing_rust.flow_direction(
            elevation, is_ocean, neighbor_idx, water_surface_offset, filled_elevation,
            spill_target, prev_channel_depth, CHANNEL_PREFERENCE_THRESHOLD_M,
        )
    n = len(elevation)
    neighbor_elev = elevation[neighbor_idx]  # (n, k)
    own_elev = elevation[:, None]
    lower_mask = neighbor_elev < own_elev

    steepest_masked = np.where(lower_mask, neighbor_elev, np.inf)
    steepest_col = np.argmin(steepest_masked, axis=1)
    rows = np.arange(n)
    has_lower = np.isfinite(steepest_masked[rows, steepest_col])

    neighbor_channel = prev_channel_depth[neighbor_idx]  # (n, k)
    channelized_mask = lower_mask & (neighbor_channel > CHANNEL_PREFERENCE_THRESHOLD_M)
    has_channelized = np.any(channelized_mask, axis=1)
    channel_masked = np.where(channelized_mask, neighbor_channel, -np.inf)
    channel_col = np.argmax(channel_masked, axis=1)

    best_col = np.where(has_channelized, channel_col, steepest_col)
    flow_target = np.where(has_lower, neighbor_idx[rows, best_col], -1).astype(np.int64)

    is_sink = (flow_target < 0) & ~is_ocean
    water_surface = elevation + water_surface_offset
    # A rim at or below the sink's own centre (a breach notch cut to the floor, issue #297)
    # spills whatever water the sink holds. The water surface of a partly wet cell sits below
    # its centre (CellHypsometry), so testing it against a centre-height rim held a breached
    # pit's first shallow water forever -- and with it rivers of up to 13,000 m^3/s (#503).
    should_spill = is_sink & ((water_surface >= filled_elevation) | (filled_elevation <= elevation))
    flow_target = np.where(should_spill, spill_target, flow_target).astype(np.int64)
    flow_target = np.where(is_ocean, -1, flow_target).astype(np.int64)
    return flow_target, should_spill


def _flow_edge_length_m(points: np.ndarray, flow_target: np.ndarray) -> np.ndarray:
    """Geodesic length of each node's flow edge, floored at 1 m (1 m for a node with no target)."""
    safe_target = np.where(flow_target >= 0, flow_target, 0)
    run_m = geometry.angular_distance(points, points[safe_target]) * PLANET_RADIUS_KM * 1000.0
    return np.where(flow_target >= 0, np.maximum(run_m, 1.0), 1.0)


def _slope_to_flow_target(points: np.ndarray, elevation: np.ndarray, flow_target: np.ndarray) -> np.ndarray:
    """Dimensionless rise/run from each node to its own flow_target (0 for a node with no
    target) -- the slope a river's mouth speed uses (see group_rivers), distinct from
    erosion.py's own SLOPE_NEIGHBOR_COUNT=4 "lowest of k neighbors" slope: it follows
    `flow_target` (this module's own k=FLOW_NEIGHBOR_COUNT graph), not erosion's separate,
    smaller neighborhood."""
    has_target = flow_target >= 0
    safe_target = np.where(has_target, flow_target, 0)
    drop = np.where(has_target, elevation - elevation[safe_target], 0.0)
    return np.where(has_target, np.clip(drop, 0.0, None) / _flow_edge_length_m(points, flow_target), 0.0)


def compute_river_speed(slope: np.ndarray, discharge_m3_s: np.ndarray | float) -> np.ndarray:
    """Stylized, unitless speed using physical discharge on the default-density reference scale."""
    flow_scale = discharge_m3_s_to_flow_accum_mm_yr(np.asarray(discharge_m3_s, dtype=float))
    return RIVER_SPEED_COEFFICIENT * np.sqrt(np.clip(slope, 0.0, None)) * np.power(flow_scale, RIVER_SPEED_DISCHARGE_EXPONENT)


def _routing_order(elevation: np.ndarray, is_ocean: np.ndarray, flow_target: np.ndarray) -> tuple[list[int], list[int]]:
    """Land nodes in an order where every node comes before its own flow_target, plus any
    nodes on a flow cycle. Each node has one outgoing edge, so a cycle cannot drain to a sink.

    Elevation-descending is such an order whenever every land->land edge runs strictly
    downhill, which is the common case. But spill routing (a filled lake's outlet) and ice
    routing (`ice_flow_target`, judged against elevation + lake + ice) can point a node at a
    higher neighbour, and an elevation sweep then adds that node's flux to a target it already
    visited -- flux that is never passed on or deposited (issue #275: ~0.1% of routed
    sediment and ~9% of glacier-carried sediment silently vanished per step). In that case
    this falls back to Kahn's algorithm, highest available node first, so the order still
    matches the elevation sweep wherever the graph allows."""
    land_indices = np.nonzero(~is_ocean)[0]
    targets = flow_target[land_indices]
    land_edge = targets >= 0
    land_edge[land_edge] = ~is_ocean[targets[land_edge]]
    if not np.any(elevation[targets[land_edge]] >= elevation[land_indices[land_edge]]):
        return land_indices[np.argsort(-elevation[land_indices])].tolist(), []

    # NumPy's downhill sort preserves its tie order; NaNs keep Python's heap
    # behavior, while off-ice infinities do not prevent native routing (#1046).
    if (
        _routing_rust.has_kernel("routing_order_rs")
        and not np.any(np.isnan(elevation[land_indices]))
    ):
        return _routing_rust.routing_order(elevation, is_ocean, flow_target)

    n = len(elevation)
    indegree = np.bincount(targets[land_edge], minlength=n)
    heap = [(-float(elevation[i]), int(i)) for i in land_indices[indegree[land_indices] == 0]]
    heapq.heapify(heap)
    flow_target_list = flow_target.tolist()
    is_ocean_list = is_ocean.tolist()
    indegree_list = indegree.tolist()
    elevation_list = elevation.tolist()
    order = []
    while heap:
        _, i = heapq.heappop(heap)
        order.append(i)
        target = flow_target_list[i]
        if target >= 0 and not is_ocean_list[target]:
            indegree_list[target] -= 1
            if indegree_list[target] == 0:
                heapq.heappush(heap, (-elevation_list[target], target))
    if len(order) == len(land_indices):
        return order, []
    placed = np.zeros(n, dtype=bool)
    placed[order] = True
    return order, land_indices[~placed[land_indices]].tolist()


def flow_cycles(flow_target: np.ndarray) -> list[np.ndarray]:
    """Every cycle in the `flow_target` graph, as an array of its nodes. Pointer doubling
    finds one node on each cycle (whatever doesn't end at -1 after `n` hops sits on one); a
    short walk from it lists the rest."""
    n = len(flow_target)
    if n == 0:
        return []
    jump = np.append(np.where(flow_target >= 0, flow_target, n), n)
    hops = 1
    while hops < n:
        jump = jump[jump]
        hops *= 2
    ends = jump[:n]
    cycles: list[np.ndarray] = []
    seen: set[int] = set()
    for start in np.unique(ends[ends < n]).tolist():
        if start in seen:
            continue
        cycle = [start]
        node = int(flow_target[start])
        while node != start:
            cycle.append(node)
            node = int(flow_target[node])
        seen.update(cycle)
        cycles.append(np.asarray(cycle, dtype=np.int64))
    return cycles


@dataclass(frozen=True)
class DownstreamRoutingResult:
    """Named outcomes from one downstream routing pass.

    Iteration preserves the historical two- or three-array unpacking interface, while the
    named destination arrays make cycle settlement visible to callers that audit a budget.
    `deposited` remains the compatibility sum of retained material and terminal settlements.
    """

    through_flux: np.ndarray
    deposited: np.ndarray
    retained: np.ndarray
    sink_settlement: np.ndarray
    ocean_export: np.ndarray
    cycle_settlement: np.ndarray
    evaporated: np.ndarray
    erosion_only_flux: np.ndarray | None = None
    residual: float = 0.0

    def __iter__(self):
        yield self.through_flux
        yield self.deposited
        if self.erosion_only_flux is not None:
            yield self.erosion_only_flux

    def __len__(self) -> int:
        return 3 if self.erosion_only_flux is not None else 2

    def __getitem__(self, index: int) -> np.ndarray:
        return tuple(iter(self))[index]


def _apply_downstream_node_losses(
    node: int,
    through_flux: list[float],
    erosion_only_flux: list[float] | None,
    loss: list[float],
    retain: list[float],
    deposited: list[float],
    retained: list[float],
    evaporated: list[float],
) -> None:
    evaporated_here = through_flux[node] * loss[node]
    through_flux[node] -= evaporated_here
    evaporated[node] += evaporated_here
    if erosion_only_flux is not None:
        erosion_only_flux[node] -= erosion_only_flux[node] * loss[node]
    retained_here = through_flux[node] * retain[node]
    through_flux[node] -= retained_here
    deposited[node] += retained_here
    retained[node] += retained_here


def route_downstream(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    flow_target: np.ndarray,
    source_amount: np.ndarray,
    retain_fraction: np.ndarray | None = None,
    loss_fraction: np.ndarray | None = None,
    erosion_only_source_amount: np.ndarray | None = None,
) -> DownstreamRoutingResult:
    """Single forward sweep over land nodes in elevation-descending order, accumulating
    `source_amount` downstream along `flow_target` edges. Correct in one pass because every
    node's target is visited *later* in this same order -- see `_routing_order` for the
    spill/ice edges that point uphill and the topological order used when they exist. `loss_fraction` is an in-transit evaporative loss (see
    hydrology.RIVER_EVAPORATION_* constants): unlike `retain_fraction`, which *deposits* the
    retained share locally (sediment settling out of the flow), a lost share simply vanishes
    -- it isn't added to `deposited` at all, since it left as atmospheric moisture, not as
    material staying in the channel. Applied first, at every node's own turn, before
    retention -- so, like flow_accum itself, the lost fraction compounds along a long flow
    path rather than being taken once at the very end. The result's `through_flux` and
    `deposited` arrays preserve the old return values. It also names retained volume, dead-end
    settlement, ocean export, cycle settlement, evaporation and the residual; callers auditing
    a budget must inspect these destinations instead of inferring them from `deposited`. When
    `erosion_only_source_amount` is supplied, it is propagated beside the primary source with
    the same losses but without retention/deposition, and remains the third item when unpacked."""
    n = len(elevation)
    if _routing_rust.has_kernel("route_downstream_rs"):
        order, stuck = _routing_order(elevation, is_ocean, flow_target)
        arrays = _routing_rust.route_downstream(
            order, stuck, flow_target, is_ocean, source_amount,
            retain_fraction if retain_fraction is not None else np.zeros(n),
            loss_fraction if loss_fraction is not None else np.zeros(n), erosion_only_source_amount,
        )
        through, deposited, retained, sink, export, cycle, evaporated, erosion = arrays
        source_total = float(np.where(~is_ocean, source_amount, 0.0).sum())
        residual = source_total - (
            sum(retained.tolist()) + sum(sink.tolist()) + sum(export.tolist())
            + sum(cycle.tolist()) + sum(evaporated.tolist())
        )
        return DownstreamRoutingResult(
            through, deposited, retained, sink, export, cycle, evaporated,
            erosion if erosion_only_source_amount is not None else None, residual,
        )
    through_flux = np.where(~is_ocean, source_amount, 0.0).astype(np.float64).tolist()
    erosion_only_flux = (
        np.where(~is_ocean, erosion_only_source_amount, 0.0).astype(np.float64).tolist()
        if erosion_only_source_amount is not None
        else None
    )
    deposited = [0.0] * n
    retained = [0.0] * n
    sink_settlement = [0.0] * n
    ocean_export = [0.0] * n
    cycle_settlement = [0.0] * n
    evaporated = [0.0] * n
    retain = (retain_fraction if retain_fraction is not None else np.zeros(n)).tolist()
    loss = (loss_fraction if loss_fraction is not None else np.zeros(n)).tolist()
    is_ocean_list = is_ocean.tolist()
    flow_target_list = flow_target.tolist()

    order, stuck = _routing_order(elevation, is_ocean, flow_target)
    for i in order:
        _apply_downstream_node_losses(
            i, through_flux, erosion_only_flux, loss, retain, deposited, retained, evaporated
        )

        target = flow_target_list[i]
        if target < 0:
            deposited[i] += through_flux[i]
            sink_settlement[i] += through_flux[i]
            continue
        if is_ocean_list[target]:
            deposited[target] += through_flux[i]
            ocean_export[target] += through_flux[i]
        else:
            through_flux[target] += through_flux[i]
            if erosion_only_flux is not None:
                erosion_only_flux[target] += erosion_only_flux[i]
    # A node on a flow cycle has no valid place in the sweep. Apply its losses and retention,
    # then name the remainder as cycle settlement instead of making it indistinguishable from
    # ordinary sink settlement (#731).
    for i in stuck:
        _apply_downstream_node_losses(
            i, through_flux, erosion_only_flux, loss, retain, deposited, retained, evaporated
        )
        deposited[i] += through_flux[i]
        cycle_settlement[i] += through_flux[i]
        if erosion_only_flux is not None:
            erosion_only_flux[i] = 0.0

    source_total = float(np.where(~is_ocean, source_amount, 0.0).sum())
    residual = source_total - (
        sum(retained) + sum(sink_settlement) + sum(ocean_export) + sum(cycle_settlement) + sum(evaporated)
    )
    if erosion_only_flux is not None:
        erosion_only_result = np.array(erosion_only_flux)
    else:
        erosion_only_result = None
    return DownstreamRoutingResult(
        np.array(through_flux), np.array(deposited), np.array(retained), np.array(sink_settlement),
        np.array(ocean_export), np.array(cycle_settlement), np.array(evaporated), erosion_only_result,
        residual,
    )


def _deliver_unowned_river_overflow_to_ocean(route: RiverRoutingResult, is_ocean: np.ndarray):
    """Give exported lake water that stops on land a named ocean destination (#731).

    Lake-to-lake transfers are resolved in `lakes.solve_lakes_prognostic`. Any remainder
    settled by the river pass at a land sink or cycle has no lake body to receive it, so credit
    it to the ocean. Return any remainder and its node for the no-ocean warning.
    """
    land_settlement = route.settled_m3.copy()
    land_settlement[is_ocean] = 0.0
    nodes = np.flatnonzero(land_settlement > 0.0)
    if not len(nodes):
        return 0.0, -1
    ocean_nodes = np.flatnonzero(is_ocean)
    total = float(land_settlement.sum())
    if not len(ocean_nodes):
        return total, int(nodes[np.argmax(land_settlement[nodes])])

    # Global ocean credit has no resolved river mouth (#731). Keep it out of spatial
    # settlement arrays so geology and saved-discharge initialization see only real outlets.
    for settled_source in (
        route.settled_runoff_m3, route.settled_meltwater_m3, route.settled_prior_storage_m3,
    ):
        settled_source[~is_ocean] = 0.0
    route.ledger.unlocated_ocean_export_m3 += total
    route.cycle_settlement_m3[~is_ocean] = 0.0
    route.routed_m3[nodes] = 0.0
    route.ledger.land_settlement_m3 = 0.0
    route.ledger.ocean_export_m3 += total
    route.ledger.residual_m3 = (
        route.ledger.input_m3 + route.ledger.initial_storage_m3 - route.ledger.final_storage_m3
        - route.ledger.evaporation_m3 - route.ledger.ocean_export_m3
    )
    return 0.0, -1


def _warn_if_stranded_overflow(volume_m3: float, node_idx: int) -> None:
    if volume_m3 > 0.0:
        _logger.warning("Lake overflow stranded on land: %.6g m^3 total; largest settlement at node %d", volume_m3, node_idx)


def _route_external_water_sources(
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    targets: np.ndarray,
    dry_runoff_m3: np.ndarray,
    wet_precip_m3: np.ndarray,
    meltwater_m3: np.ndarray,
    dry_transit_loss: np.ndarray,
    transit_loss: np.ndarray,
) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Route physical sources with their own transit-loss rules (#587)."""
    return {
        "dry_runoff": route_downstream(
            elevation, is_ocean, targets, dry_runoff_m3, loss_fraction=dry_transit_loss
        ),
        "meltwater": route_downstream(
            elevation, is_ocean, targets, meltwater_m3, loss_fraction=transit_loss
        ),
        "wet_precip": route_downstream(
            elevation, is_ocean, targets, wet_precip_m3, loss_fraction=np.zeros(len(elevation))
        ),
    }


def river_residence_time_s(length_m: np.ndarray, discharge_m3_s: np.ndarray) -> np.ndarray:
    """Reach travel time `L/U` from Raymond et al.'s (2012) mean velocity `U = 0.19 Q^0.29`,
    bounded by RIVER_MAX_RESIDENCE_SECONDS for vanishing discharge (RFC 0016 G0, #725)."""
    length = np.maximum(np.asarray(length_m, dtype=float), 1.0)
    velocity = 0.19 * np.power(np.clip(np.asarray(discharge_m3_s, dtype=float), 0.0, None), 0.29)
    residence = np.full(np.broadcast_shapes(length.shape, velocity.shape), RIVER_MAX_RESIDENCE_SECONDS)
    np.divide(length, velocity, out=residence, where=velocity > 0.0)
    return np.clip(residence, 1.0, RIVER_MAX_RESIDENCE_SECONDS)


def _sweep_river_reaches_python(
    order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
):
    """The reservoir form of `route_downstream`: each node in `order` applies the exact
    constant-inflow update, then loses and passes on its outflow as that sweep would. A node
    that doesn't store water passes on all it receives (`storage_0` included). Mutates the
    source arrays, which accumulate inflow as the sweep moves down."""
    n = len(target)
    storage_1 = np.zeros(n)
    gross_out = np.zeros(n)
    routed = np.zeros(n)
    settled_runoff = np.zeros(n)
    settled_melt = np.zeros(n)
    settled_prior = np.zeros(n)
    ocean_export = np.zeros(n)
    evaporation = np.zeros(n)
    inflow = np.zeros(n)
    residual = np.zeros(n)
    for i in order:
        total_in = runoff[i] + melt[i] + prior[i]
        inflow[i] = total_in
        pass_fraction = 1.0
        released = storage_0[i]
        if stores[i] and dt_s > 0.0:
            ratio = dt_s / tau_s[i]
            drained = -np.expm1(-ratio)
            released = storage_0[i] * drained
            held = total_in * drained / ratio
            storage_1[i] = storage_0[i] - released + held
            pass_fraction = 1.0 - drained / ratio
        elif stores[i]:
            released = 0.0
            pass_fraction = 0.0
            storage_1[i] = storage_0[i]
        out_runoff = runoff[i] * pass_fraction
        out_melt = melt[i] * pass_fraction
        out_prior = prior[i] * pass_fraction + released
        gross_out[i] = out_runoff + out_melt + out_prior
        residual[i] = storage_0[i] + total_in - storage_1[i] - gross_out[i]
        # Water released from storage is mostly channel runoff, so it takes the runoff loss.
        kept_runoff = out_runoff * (1.0 - runoff_loss[i])
        kept_melt = out_melt * (1.0 - melt_loss[i])
        kept_prior = out_prior * (1.0 - runoff_loss[i])
        routed[i] = kept_runoff + kept_melt + kept_prior
        evaporation[i] = gross_out[i] - routed[i]
        downstream = target[i]
        if downstream < 0:
            settled_runoff[i] += kept_runoff
            settled_melt[i] += kept_melt
            settled_prior[i] += kept_prior
        elif is_ocean[downstream]:
            settled_runoff[downstream] += kept_runoff
            settled_melt[downstream] += kept_melt
            settled_prior[downstream] += kept_prior
            ocean_export[downstream] += routed[i]
        else:
            runoff[downstream] += kept_runoff
            melt[downstream] += kept_melt
            prior[downstream] += kept_prior
    return (
        storage_1, gross_out, routed, settled_runoff, settled_melt, settled_prior, ocean_export,
        evaporation, inflow, residual,
    )


def _sweep_river_reaches(
    order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
):
    arrays = (order, target, is_ocean, stores, tau_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss)
    dtypes = (np.int64, np.int64, bool, bool, np.float64, np.float64, np.float64, np.float64,
              np.float64, np.float64, np.float64)
    if (
        _routing_rust.has_kernel("sweep_river_reaches_rs")
        and all(isinstance(a, np.ndarray) and a.dtype == dtype and a.flags.c_contiguous
                for a, dtype in zip(arrays, dtypes, strict=True))
        and all(a.flags.writeable for a in (runoff, melt, prior))
        and not any(np.shares_memory(arrays[i], b) for i in (6, 7, 8)
                    for j, b in enumerate(arrays) if i != j)
    ):
        return _routing_rust.sweep_river_reaches(
            order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
        )
    return _sweep_river_reaches_python(
        order, target, is_ocean, stores, tau_s, dt_s, storage_0, runoff, melt, prior, runoff_loss, melt_loss,
    )


def route_river_reservoirs(
    points: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    flow_target: np.ndarray,
    stores_water: np.ndarray,
    runoff_m3_per_yr: np.ndarray,
    meltwater_m3_per_yr: np.ndarray,
    prior_storage_m3: np.ndarray,
    discharge_m3_s: np.ndarray,
    years: float,
    runoff_loss: np.ndarray,
    meltwater_loss: np.ndarray,
    *,
    initial_discharge_m3_s: np.ndarray | None = None,
) -> RiverRoutingResult:
    """Integrate RFC 0016's conservative linear reservoir over each routed reach (#725).

    `V1 = V0 e^(-dt/tau) + I tau (1 - e^(-dt/tau))`, and the outflow `V0 + I dt - V1` goes to the
    reach's own target. A steady reach therefore delivers exactly what `route_downstream` does.
    `discharge_m3_s` sets each reach's travel time, so the update stays linear in its inflow.
    Only `stores_water` reaches hold water: lake-covered nodes, sinks and flow cycles pass it on
    unchanged, so lake and river reservoirs stay disjoint and destinations match the control.
    Water left on a node that stopped being a reach moves on, into a lake or the ocean.
    `initial_discharge_m3_s` starts storage at `Q tau(Q)`, booked as initial state, not as input.
    """
    n = len(flow_target)
    interval_years = max(float(years), 0.0)
    target = np.asarray(flow_target, dtype=np.int64).copy()
    is_ocean = np.asarray(is_ocean, dtype=bool)
    order, stuck = _routing_order(elevation, is_ocean, target)
    target[stuck] = -1
    sweep_order = np.asarray(order + stuck, dtype=np.int64)
    stores = np.asarray(stores_water, dtype=bool) & (target >= 0) & ~is_ocean
    tau_s = river_residence_time_s(_flow_edge_length_m(points, target), discharge_m3_s)

    storage_0 = np.maximum(np.asarray(prior_storage_m3, dtype=float), 0.0).copy()
    if initial_discharge_m3_s is not None:
        initial_q = np.maximum(initial_discharge_m3_s, 0.0)
        initial_tau_s = river_residence_time_s(_flow_edge_length_m(points, target), initial_q)
        storage_0 = np.where(stores, initial_q * initial_tau_s, 0.0)
    initial_storage = storage_0.copy()
    initial_total = float(storage_0.sum())
    # Land that drowned this step hands its river water straight to the ocean.
    drowned_m3 = np.where(is_ocean, storage_0, 0.0)
    storage_0[is_ocean] = 0.0

    runoff = np.where(is_ocean, 0.0, np.maximum(runoff_m3_per_yr, 0.0)) * interval_years
    melt = np.where(is_ocean, 0.0, np.maximum(meltwater_m3_per_yr, 0.0)) * interval_years
    input_total = float(runoff.sum() + melt.sum())
    (
        storage_1, outflow, routed, settled_runoff, settled_melt, settled_prior, ocean_export,
        evaporation, inflow, reach_residual,
    ) = _sweep_river_reaches(
        sweep_order, target, is_ocean, stores, tau_s, interval_years * SECONDS_PER_YEAR, storage_0,
        runoff, melt, np.zeros(n),
        np.clip(np.asarray(runoff_loss, dtype=float), 0.0, 1.0),
        np.clip(np.asarray(meltwater_loss, dtype=float), 0.0, 1.0),
    )
    settled_prior += drowned_m3
    ocean_export += drowned_m3
    outflow += drowned_m3

    final_total = float(storage_1.sum())
    evaporation_total = float(evaporation.sum())
    ocean_total = float(ocean_export.sum())
    settled = settled_runoff + settled_melt + settled_prior
    cycle_settlement = np.zeros(n)
    cycle_settlement[stuck] = settled[stuck]
    land_settlement = float(settled[~is_ocean].sum())
    ledger = RiverWaterLedger(
        input_m3=input_total,
        lake_overflow_m3=0.0,
        initial_storage_m3=initial_total,
        final_storage_m3=final_total,
        gross_outflow_m3=float(outflow.sum()),
        evaporation_m3=evaporation_total,
        land_settlement_m3=land_settlement,
        ocean_export_m3=ocean_total,
        residual_m3=(
            input_total + initial_total - final_total - evaporation_total - ocean_total
            - land_settlement
        ),
        max_reach_residual_m3=float(np.abs(reach_residual).max()) if n else 0.0,
    )
    return RiverRoutingResult(
        initial_storage, storage_1, outflow, routed, settled_runoff, settled_melt, settled_prior,
        cycle_settlement, ocean_export, evaporation, inflow, reach_residual, ledger,
    )


def _meltwater_source_ledger(
    source_m3_per_yr: np.ndarray,
    source_loss: np.ndarray,
    points: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    targets: np.ndarray,
    river_reach: np.ndarray,
    discharge_m3_s: np.ndarray,
    years: float,
    lake_owned: np.ndarray,
    *,
    ocean_source_m3_per_yr: float = 0.0,
    input_m3_per_yr: float | None = None,
) -> MeltwaterSourceLedger:
    """Attribute this interval's source through the linear river reservoirs (#1019).

    `input_m3_per_yr` may retain the pre-routing input so the glacier ledger also checks
    the mass transferred from the ice drainage graph to ground routing.
    """
    zeros = np.zeros(len(source_m3_per_yr))
    routed = route_river_reservoirs(
        points, elevation, is_ocean, targets, river_reach, zeros, source_m3_per_yr,
        zeros, discharge_m3_s, years, source_loss, source_loss,
    )
    settled = routed.settled_meltwater_m3
    return MeltwaterSourceLedger(
        input_m3=(
            routed.ledger.input_m3 + ocean_source_m3_per_yr * years
            if input_m3_per_yr is None else input_m3_per_yr * years
        ),
        lake_supply_m3=float(settled[~is_ocean & lake_owned].sum()),
        land_settlement_m3=float(settled[~is_ocean & ~lake_owned].sum()),
        ocean_export_m3=routed.ledger.ocean_export_m3 + ocean_source_m3_per_yr * years,
        transit_loss_m3=routed.ledger.evaporation_m3,
        river_storage_m3=routed.ledger.final_storage_m3,
    )


def _merge_river_passes(runoff: RiverRoutingResult, overflow: RiverRoutingResult) -> RiverWaterLedger:
    """One network budget for the runoff pass and the exported-overflow pass that follows it.
    The overflow pass's input is water the lake ledger already debited as it left."""
    first, second = runoff.ledger, overflow.ledger
    return RiverWaterLedger(
        input_m3=first.input_m3,
        lake_overflow_m3=second.input_m3,
        initial_storage_m3=first.initial_storage_m3 + second.initial_storage_m3,
        final_storage_m3=first.final_storage_m3 + second.final_storage_m3,
        gross_outflow_m3=first.gross_outflow_m3 + second.gross_outflow_m3,
        evaporation_m3=first.evaporation_m3 + second.evaporation_m3,
        land_settlement_m3=first.land_settlement_m3 + second.land_settlement_m3,
        ocean_export_m3=first.ocean_export_m3 + second.ocean_export_m3,
        residual_m3=first.residual_m3 + second.residual_m3,
        max_reach_residual_m3=max(first.max_reach_residual_m3, second.max_reach_residual_m3),
        unlocated_ocean_export_m3=first.unlocated_ocean_export_m3 + second.unlocated_ocean_export_m3,
    )


def seasonal_positive_degrees(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = GLACIER_MELT_THRESHOLD_C) -> np.ndarray:
    """Year-averaged degrees above `threshold_c` of a sinusoidal annual cycle with annual mean
    `mean_c` and half-amplitude `amplitude_c`: mean of max(mean + amplitude * cos(t) -
    threshold, 0) over t. Closed form, with d = mean - threshold and phi = arccos(-d /
    amplitude) the half-width of the above-threshold part of the cycle:
    (d * phi + sqrt(amplitude^2 - d^2)) / pi when |d| < amplitude, d when the whole year is
    above, 0 when it's all below. Zero amplitude reduces to max(d, 0). Smooth and increasing
    in both `mean_c` and `amplitude_c` (for d < amplitude)."""
    d = np.asarray(mean_c, dtype=float) - threshold_c
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    d, amp = np.broadcast_arrays(d, amp)
    out = np.clip(d, 0.0, None)
    partial = np.abs(d) < amp
    if np.any(partial):
        dp, ap = d[partial], amp[partial]
        out[partial] = (dp * np.arccos(-dp / ap) + np.sqrt(ap * ap - dp * dp)) / np.pi
    return out


def seasonal_fraction_above(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Fraction of a sinusoidal year spent above `threshold_c` (issue #608).

    The above-threshold interval is `2 * phi`, where `phi = arccos(-d / amplitude)` and
    `d = mean - threshold`. With no seasonal swing, the whole year is above only when the
    mean is strictly above the threshold. At exactly the threshold with zero amplitude, use
    the 0.5 limit as amplitude approaches zero from above.
    """
    d = np.asarray(mean_c, dtype=float) - threshold_c
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    d, amp = np.broadcast_arrays(d, amp)
    fraction = np.where(d > 0.0, 1.0, np.where((d == 0.0) & (amp == 0.0), 0.5, 0.0))
    partial = (amp > 0.0) & (np.abs(d) < amp)
    if np.any(partial):
        fraction[partial] = np.arccos(np.clip(-d[partial] / amp[partial], -1.0, 1.0)) / np.pi
    return np.clip(fraction, 0.0, 1.0)


def seasonal_open_mean_c(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Mean temperature during the above-threshold part of a sinusoidal year (#608)."""
    mean = np.asarray(mean_c, dtype=float)
    amp = np.clip(np.asarray(amplitude_c, dtype=float), 0.0, None)
    mean, amp = np.broadcast_arrays(mean, amp)
    d = mean - threshold_c
    open_mean = np.full(d.shape, threshold_c, dtype=float)
    always_open = d >= amp
    open_mean[always_open] = mean[always_open]
    partial = (amp > 0.0) & (d > -amp) & (d < amp)
    if np.any(partial):
        phi = np.arccos(np.clip(-d[partial] / amp[partial], -1.0, 1.0))
        open_mean[partial] = mean[partial] + amp[partial] * np.sin(phi) / phi
    return open_mean


def seasonal_freezing_degrees(mean_c: np.ndarray, amplitude_c: np.ndarray, threshold_c: float = FREEZE_POINT_C) -> np.ndarray:
    """Year-averaged degrees below `threshold_c` in a sinusoidal cycle (#608)."""
    return seasonal_positive_degrees(threshold_c - np.asarray(mean_c, dtype=float), amplitude_c, 0.0)


def _lake_water_surface_temperature_c(
    air_temperature_at_bed_c: np.ndarray,
    ocean_temperature_c: np.ndarray,
    is_ocean: np.ndarray,
    elevation_m: np.ndarray,
    previous_lake_depth_m: np.ndarray,
    hypsometry: "lakes.CellHypsometry",
    air_temperature_elevation_m: np.ndarray | None = None,
) -> np.ndarray:
    """Water temperature from last step's lake level and the connected-ocean mask (RFC 0014
    D3, #661). `lake_depth` is mean depth over sub-cell relief, so recover its water level
    through the same hypsometry used by the lake solve rather than adding depth to bed height.
    The temperature correction uses the air lapse rate between the bed and that surface."""
    from . import climate

    surface_elevation_m = np.asarray(elevation_m, dtype=float).copy()
    wet_idx = np.flatnonzero(np.asarray(previous_lake_depth_m) > 0.0)
    if len(wet_idx):
        surface_elevation_m[wet_idx] = hypsometry.level_from_depth(previous_lake_depth_m[wet_idx], wet_idx)
    air_at_water_surface_c = climate.air_temperature_at_elevation(
        air_temperature_at_bed_c,
        elevation_m if air_temperature_elevation_m is None else air_temperature_elevation_m,
        surface_elevation_m,
    )
    return np.where(is_ocean, ocean_temperature_c, air_at_water_surface_c)


LAKE_ICE_MAX_THICKNESS_M = 2.0
LAKE_ICE_DENSITY_RATIO = 917.0 / 1000.0


def _lake_ice_thickness_m(
    h0: np.ndarray, q: np.ndarray, loss_rate: np.ndarray, cap_m: float, years: float,
    accumulation_rate: np.ndarray | float = 0.0,
) -> np.ndarray:
    """Integrate ``dh/dt = q/h + accumulation_rate - loss_rate`` to `years`.

    Stefan growth competes with ablation and snowfall. For constant rates the exact time
    integral is monotone between the opening thickness and equilibrium, so each cell bisects
    on it. A cap below equilibrium is reached in finite time; otherwise equilibrium is an
    asymptote and bisection stays strictly between the endpoints (#990)."""
    h = h0.copy()
    linear = np.broadcast_to(np.asarray(accumulation_rate, dtype=float), h.shape) - loss_rate
    no_growth = q <= 0.0
    h[no_growth] = np.clip(h0[no_growth] + linear[no_growth] * years, 0.0, cap_m)
    stefan_only = (linear == 0.0) & ~no_growth
    h[stefan_only] = np.minimum(np.sqrt(h0[stefan_only] ** 2 + 2.0 * q[stefan_only] * years), cap_m)
    equilibrium = np.divide(q, -linear, out=np.full_like(q, np.inf), where=linear < 0.0)
    at_equilibrium = (linear < 0.0) & np.isclose(h0, equilibrium, rtol=1e-14, atol=1e-14)
    active = (q > 0.0) & ~stefan_only & ~at_equilibrium
    for growing in (True, False):
        is_growing = (linear >= 0.0) | (h0 < equilibrium)
        indices = np.flatnonzero(active & (is_growing if growing else ~is_growing))
        if not len(indices):
            continue
        eq = equilibrium[indices]
        start_h = h0[indices]
        slope = linear[indices]
        limit_h = np.minimum(eq, cap_m) if growing else eq
        limit_h = np.where(slope >= 0.0, cap_m, limit_h)

        conduction = q[indices]
        denom0 = conduction + slope * start_h

        def elapsed(candidate):
            delta = candidate - start_h
            x = np.maximum(slope * delta / denom0, -1.0 + 1e-15)
            small = np.abs(x) < 1e-3
            regular = ~small
            time = np.empty_like(delta)
            time[regular] = (
                delta[regular] - conduction[regular] / slope[regular] * np.log1p(x[regular])
            ) / slope[regular]
            # Expand the integral of (start_h + delta*u)/(1 + x*u) over u in [0, 1].
            # The closed form subtracts nearly equal terms as x approaches zero (#1005).
            t = x[small]
            constant = 1.0 + t * (-0.5 + t * (1.0 / 3.0 + t * (-0.25 + t / 5.0)))
            ramp = 0.5 + t * (-1.0 / 3.0 + t * (0.25 + t * (-0.2 + t / 6.0)))
            time[small] = delta[small] / denom0[small] * (start_h[small] * constant + delta[small] * ramp)
            return time

        low = np.minimum(start_h, limit_h)
        high = np.maximum(start_h, limit_h)
        for _ in range(52):
            mid = 0.5 * (low + high)
            reached = elapsed(mid) < years
            if growing:
                low, high = np.where(reached, mid, low), np.where(reached, high, mid)
            else:
                low, high = np.where(reached, low, mid), np.where(reached, mid, high)
        safe_limit = np.where(limit_h == eq, np.nextafter(eq, start_h), limit_h)
        hit_cap = (
            (limit_h == cap_m) & ((slope >= 0.0) | (limit_h < eq)) & (elapsed(safe_limit) <= years)
        )
        h[indices] = np.where(hit_cap, limit_h, 0.5 * (low + high))
    return np.clip(h, 0.0, cap_m)


def advance_lake_ice(
    prior_ice_we_m: np.ndarray,
    lake_water_m: np.ndarray,
    area_m2: np.ndarray,
    mean_c: np.ndarray,
    amplitude_c: np.ndarray,
    ice_cover_fraction: np.ndarray,
    years: float,
    *,
    frozen_snow_we_m: np.ndarray | float = 0.0,
    glacier_covered: np.ndarray | bool = False,
) -> tuple[np.ndarray, np.ndarray, dict[str, float]]:
    """Split each cell's solved lake water between its capped ice layer and liquid (#757).

    `lake_water_m` is the lake solve's closing column, liquid and ice together in
    water-equivalent metres. The solve opened with the prior ice in that column and has already
    charged ice-season sublimation against it, beside open-water evaporation. So this books no
    sublimation and no gross throughput: the layer exchanges only its net change with the
    liquid. Its thickness follows ``dh/dt = q/h - loss`` from the prior thickness, where Stefan
    growth competes with melt and sublimation thinning, capped at `LAKE_ICE_MAX_THICKNESS_M` and
    by the column itself, so a cell the solve left dry keeps no ice. At production rates the
    layer settles within about a century, so a step of millennia ends it at equilibrium
    whatever its prior thickness. Returns `(ice, liquid, budget)`: depths in water-equivalent
    metres, budget in m³."""
    area = np.asarray(area_m2, dtype=float)
    ice = np.clip(np.asarray(prior_ice_we_m, dtype=float), 0.0, None)
    water = np.clip(np.asarray(lake_water_m, dtype=float), 0.0, None)
    ratio = LAKE_ICE_DENSITY_RATIO
    dt = max(float(years), 0.0)
    base_target = ice
    target_with_snow = ice
    snowfall_rate = np.zeros_like(ice)
    if dt > 0.0 and len(ice):
        rho_i = 917.0
        latent_heat = 334_000.0
        conductivity = 2.1
        fdd_c_days_yr = seasonal_freezing_degrees(mean_c, amplitude_c) * 365.25
        pdd_c_years = seasonal_positive_degrees(mean_c, amplitude_c, GLACIER_MELT_THRESHOLD_C)
        q = conductivity * fdd_c_days_yr * 86_400.0 / (rho_i * latent_heat)
        melt_rate = (GLACIER_MELT_RATE_M_PER_MYR / 1.0e6) * np.clip(
            pdd_c_years / GLACIER_MELT_REFERENCE_DEGREES_C, 0.0, GLACIER_MELT_MAX_FACTOR
        )
        sublimation_rate = LAKE_ICE_SUBLIMATION_M_PER_YR * np.clip(ice_cover_fraction, 0.0, 1.0) / ratio
        loss_rate = melt_rate + sublimation_rate
        base_target = ratio * _lake_ice_thickness_m(
            ice / ratio, q, loss_rate, LAKE_ICE_MAX_THICKNESS_M, dt
        )
        snowfall_we = np.broadcast_to(np.asarray(frozen_snow_we_m, dtype=float), ice.shape)
        snowfall_rate = np.maximum(snowfall_we, 0.0) / dt / ratio
        target_with_snow = ratio * _lake_ice_thickness_m(
            ice / ratio, q, loss_rate, LAKE_ICE_MAX_THICKNESS_M, dt, snowfall_rate
        )
    base_target = np.where(glacier_covered, 0.0, base_target)
    target_with_snow = np.where(glacier_covered, 0.0, target_with_snow)
    phase_ice = np.minimum(base_target, water)
    # The lake solve counted snowfall in the whole water column. The ODE integrates it as a
    # rate alongside freezing and ablation; only the resulting cap increment is reported as
    # retained snow, with the rest remaining liquid (#990).
    cap_limit = np.minimum(water, ratio * LAKE_ICE_MAX_THICKNESS_M)
    phase_ice = np.minimum(phase_ice, cap_limit)
    # Added snowfall can only increase the cap. Preserve that ordering at round-off.
    new_ice = np.maximum(phase_ice, np.minimum(target_with_snow, cap_limit))
    snow_ice = new_ice - phase_ice
    change = phase_ice - ice
    budget = {
        "snowfall_m3": float(np.dot(snow_ice, area)),
        "ice_storage_change_m3": float(np.dot(new_ice - ice, area)),
        "freezing_m3": float(np.dot(np.clip(change, 0.0, None), area)),
        "melting_m3": float(np.dot(np.clip(-change, 0.0, None), area)),
    }
    return new_ice, water - new_ice, budget


def _ice_surface_flow_target(
    ice_surface: np.ndarray, neighbor_idx: np.ndarray, glacier_depth: np.ndarray, ground_target: np.ndarray
) -> np.ndarray:
    """Where material riding the ice moves next (issue #353 section 6): on visible ice, the
    steepest descent of the ice surface (elevation + ice); elsewhere, or on an ice-surface
    pit, `ground_target` (the ground's own downhill path)."""
    on_ice = glacier_depth >= GLACIER_VISIBLE_DEPTH_M
    neighbor_surface = ice_surface[neighbor_idx]
    lower = np.where(neighbor_surface < ice_surface[:, None], neighbor_surface, np.inf)
    col = np.argmin(lower, axis=1)
    rows = np.arange(len(ice_surface))
    has_lower = np.isfinite(lower[rows, col])
    return np.where(on_ice & has_lower, neighbor_idx[rows, col], ground_target).astype(np.int64)


def _glacier_water_targets(
    bed: np.ndarray,
    thickness: np.ndarray,
    glacier_depth: np.ndarray,
    warm_based: np.ndarray,
    neighbor_idx: np.ndarray,
    ground_target: np.ndarray,
    is_ocean: np.ndarray | None = None,
    points: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Find acyclic routes to an ice margin and filled hydraulic potential in metres.

    Warm ice uses a minimax flood of hydraulic head. Cold ice contributes only its
    ice-surface edge to the reverse search. A node without a route to a margin stays a
    terminal, so its water remains accounted for in ground routing (#1019).
    """
    from . import ice_sheet

    n, k = neighbor_idx.shape
    if k == 0:
        return np.full(n, -1, dtype=np.int64), np.full(n, np.inf)
    on_ice = glacier_depth >= GLACIER_VISIBLE_DEPTH_M
    if not np.any(on_ice):
        return np.full(n, -1, dtype=np.int64), np.full(n, np.inf)
    warm = on_ice & warm_based
    # Cold ice follows surface edges; head there only orders the shared flood.
    head = bed + (ice_sheet.RHO_ICE / ice_sheet.RHO_WATER) * thickness
    cold_targets = _ice_surface_flow_target(bed + thickness, neighbor_idx, glacier_depth, ground_target)
    rows = np.repeat(np.arange(n), k)
    cold_nodes = np.flatnonzero(on_ice & ~warm & (cold_targets >= 0))
    reverse = coo_matrix(
        (
            np.ones(len(rows) + len(cold_nodes), dtype=np.int8),
            (np.concatenate((neighbor_idx.ravel(), cold_targets[cold_nodes])), np.concatenate((rows, cold_nodes))),
        ),
        shape=(n, n),
    ).tocsr()
    targets = np.full(n, -1, dtype=np.int64)
    levels = np.full(n, np.inf)
    settled_order = np.full(n, -1, dtype=np.int64)
    heap = []
    off_ice_bed = np.where(~on_ice[neighbor_idx], bed[neighbor_idx], np.inf)
    exit_col = np.argmin(off_ice_bed, axis=1)
    exit_bed = off_ice_bed[np.arange(n), exit_col]
    warm_exit = warm & np.isfinite(exit_bed)
    ocean = np.zeros(n, dtype=bool) if is_ocean is None else is_ocean
    cold_exit = on_ice & ~warm & (
        ((cold_targets >= 0) & ~on_ice[np.maximum(cold_targets, 0)])
        | ((cold_targets < 0) & ocean)
    )
    for node in np.flatnonzero(warm_exit | cold_exit):
        if warm_exit[node]:
            levels[node] = max(head[node], exit_bed[node])
        else:
            targets[node] = cold_targets[node]
            levels[node] = head[node]
        heapq.heappush(heap, (float(levels[node]), int(node)))

    settled = np.zeros(n, dtype=bool)
    next_order = 0
    while heap:
        level, node = heapq.heappop(heap)
        if level != levels[node] or settled[node]:
            continue
        settled[node] = True
        settled_order[node] = next_order
        next_order += 1
        for upstream in reverse.indices[reverse.indptr[node]:reverse.indptr[node + 1]]:
            if not on_ice[upstream] or (not warm[upstream] and cold_targets[upstream] != node):
                continue
            candidate = max(level, head[upstream])
            if candidate < levels[upstream]:
                levels[upstream] = candidate
                if not warm[upstream]:
                    targets[upstream] = node
                heapq.heappush(heap, (float(candidate), int(upstream)))

    # The minimax flood decides which water level can reach an outlet. Choose the actual
    # D8 edge afterward on that filled surface: the first margin seed need not be the
    # steepest exit for a higher-head cell when another filled route is lower (#1019).
    if points is None:
        edge_length_m = np.ones((n, k), dtype=float)
    else:
        edge_length_m = np.maximum(
            geometry.angular_distance(np.asarray(points)[:, None, :], np.asarray(points)[neighbor_idx])
            * PLANET_RADIUS_KM * 1000.0,
            1.0,
        )
    candidate_surface = np.where(on_ice[neighbor_idx], levels[neighbor_idx], bed[neighbor_idx])
    candidate_order = np.where(on_ice[neighbor_idx], settled_order[neighbor_idx], -1)
    lower = candidate_surface < levels[:, None]
    flat_toward_outlet = (candidate_surface == levels[:, None]) & (
        ~on_ice[neighbor_idx]
        | ((candidate_order >= 0) & (candidate_order < settled_order[:, None]))
    )
    usable = (
        (neighbor_idx != np.arange(n)[:, None]) & (lower | flat_toward_outlet)
        & np.isfinite(candidate_surface) & warm[:, None] & settled[:, None]
    )
    slope = np.full((n, k), -np.inf)
    drop = np.zeros((n, k), dtype=float)
    np.subtract(levels[:, None], candidate_surface, out=drop, where=usable)
    np.divide(drop, edge_length_m, out=slope, where=usable)
    best_slope = np.max(slope, axis=1)
    tied = usable & (slope == best_slope[:, None])
    rank = np.where(tied, candidate_order, np.iinfo(np.int64).max)
    best_col = np.argmin(rank, axis=1)
    has_target = np.any(usable, axis=1)
    rows_with_target = np.flatnonzero(has_target)
    targets[rows_with_target] = neighbor_idx[rows_with_target, best_col[rows_with_target]]
    return targets, levels


def _route_glacier_water_to_margin(
    source: np.ndarray, on_ice: np.ndarray, targets: np.ndarray, head: np.ndarray,
) -> np.ndarray:
    """Move ice-derived water to margin nodes; leave off-ice sources where they fell."""
    if not np.any(on_ice):
        return source.copy()
    unresolved = on_ice & ~np.isfinite(head) & (source > 0.0)
    if np.any(unresolved):
        _logger.warning(
            "Glacier drainage has no route to a margin at %d source nodes (%.6g m^3/yr)",
            np.count_nonzero(unresolved), float(source[unresolved].sum()),
        )
    routed = route_downstream(head, ~on_ice, targets, source)
    return np.where(on_ice, 0.0, source) + routed.deposited


def _glacier_drainage_diagnostics(
    source: np.ndarray,
    on_ice: np.ndarray,
    warm_based: np.ndarray,
    bed: np.ndarray,
    thickness: np.ndarray,
    neighbor_idx: np.ndarray,
    targets: np.ndarray,
    levels: np.ndarray,
    years: float,
) -> GlacierDrainageDiagnostics:
    """Count filled local minima and water entering connected filled regions (#1019)."""
    from . import ice_sheet

    head = bed + (ice_sheet.RHO_ICE / ice_sheet.RHO_WATER) * thickness
    filled = on_ice & warm_based & np.isfinite(levels) & (levels > head)
    unresolved = float(source[on_ice & ~np.isfinite(levels)].sum()) * years
    nodes = np.flatnonzero(filled)
    if not len(nodes):
        return GlacierDrainageDiagnostics(0, 0, 0.0, unresolved)

    n, k = neighbor_idx.shape
    rows = np.repeat(np.arange(n), k)
    adjacency = coo_matrix(
        (np.ones(len(rows), dtype=np.int8), (rows, neighbor_idx.ravel())), shape=(n, n),
    ).tocsr()
    region_count, _ = connected_components(adjacency[nodes][:, nodes], directed=False)
    pit_count = _filled_hydraulic_pit_count(head, filled, on_ice & warm_based, neighbor_idx)
    through = route_downstream(levels, ~on_ice, targets, source).through_flux
    safe_targets = np.maximum(targets, 0)
    enters = on_ice & ~filled & (targets >= 0) & filled[safe_targets]
    throughput = float(source[filled].sum() + through[enters].sum()) * years
    return GlacierDrainageDiagnostics(pit_count, int(region_count), throughput, unresolved)


def _filled_hydraulic_pit_count(
    head: np.ndarray, filled: np.ndarray, warm: np.ndarray, neighbor_idx: np.ndarray,
) -> int:
    """Count filled local-minimum plateaus, including each pit in a shared region."""
    nodes = np.flatnonzero(warm)
    n, k = neighbor_idx.shape
    rows = np.repeat(np.arange(n), k)
    cols = neighbor_idx.ravel()
    equal = warm[rows] & warm[cols] & (head[rows] == head[cols])
    plateaus = coo_matrix(
        (np.ones(int(equal.sum()), dtype=np.int8), (rows[equal], cols[equal])), shape=(n, n),
    ).tocsr()
    count, labels = connected_components(plateaus[nodes][:, nodes], directed=False)
    lower_neighbor = np.any(warm[neighbor_idx[nodes]] & (head[neighbor_idx[nodes]] < head[nodes, None]), axis=1)
    has_lower = np.bincount(labels, weights=lower_neighbor.astype(int), minlength=count) > 0
    has_unfilled = np.bincount(labels, weights=(~filled[nodes]).astype(int), minlength=count) > 0
    return int(np.count_nonzero(~has_lower & ~has_unfilled))


def glacier_rain_partition_mm(
    precipitation_mm: np.ndarray,
    wet_fraction: np.ndarray,
    ice_cover: np.ndarray,
    snow_ground: np.ndarray,
    snow_ice: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Split each cell's precipitation into disjoint parts that sum to it (RFC 0015 D1, #789).

    Returns (lake, ice snow, ice rain, bare snow, bare rain) in mm: the lake's wet share `w`
    of `P`; on the dry share, the ice-covered part `c` takes snow `f_snow(ice)` as glacier
    accumulation and rain `(1 - f_snow(ice))` as water on the ice, and the bare part takes
    snow `f_snow(ground)` (melted where it falls within the step) and rain as runoff. The
    lake's snow share stays with D4's cap hand-off (out of scope here); everything else is
    routed or booked below, so no liquid water is deleted.
    """
    p = np.asarray(precipitation_mm, dtype=float)
    w = np.clip(np.asarray(wet_fraction, dtype=float), 0.0, 1.0)
    c = np.clip(np.asarray(ice_cover, dtype=float), 0.0, 1.0)
    dry = (1.0 - w) * p
    lake = w * p
    ice_snow = dry * c * np.asarray(snow_ice, dtype=float)
    ice_rain = dry * c * (1.0 - np.asarray(snow_ice, dtype=float))
    bare_snow = dry * (1.0 - c) * np.asarray(snow_ground, dtype=float)
    bare_rain = dry * (1.0 - c) * (1.0 - np.asarray(snow_ground, dtype=float))
    return lake, ice_snow, ice_rain, bare_snow, bare_rain


def _opening_frictional_heat(
    world: "World",
    points_xyz: np.ndarray,
    mobile_cover_m: np.ndarray,
) -> np.ndarray:
    """Last step's frictional heat (W/m^2) from the hydrology cache's IceStep, 0 where the
    cache has nothing to read (RFC 0015 D1, #789). The cache holds last step's yield stress
    inputs and sliding speed; they are resampled onto this step's nodes by nearest
    neighbour -- the same `_nearest_hydro_node_idx` resample every other cache read uses
    -- so a moved node cloud re-indexes instead of zeroing out (#806 review)."""
    from . import ice_sheet as _ice_sheet

    query = np.asarray(points_xyz).reshape(-1, 3)
    n = query.shape[0]
    zeros = np.zeros(n)
    hydro = getattr(world, "hydrology_cache", None)
    ice = getattr(hydro, "ice", None) if hydro is not None else None
    if hydro is None or ice is None:
        return zeros
    sliding = getattr(ice, "sliding_speed_m_per_yr", None)
    warm = getattr(ice, "warm_based", None)
    if (
        sliding is None
        or warm is None
        or len(getattr(hydro, "points", ())) != len(np.asarray(sliding))
        or len(np.asarray(warm)) != len(np.asarray(sliding))
    ):
        return zeros
    idx = _nearest_hydro_node_idx(
        hydro, query, getattr(world, "node_cloud_resample_mode", "kdtree")
    )
    tau_b = _ice_sheet.yield_stress_pa(
        np.asarray(mobile_cover_m, dtype=float), np.asarray(warm, dtype=bool)[idx]
    )
    return _ice_sheet.frictional_heat_w_m2(tau_b, np.asarray(sliding, dtype=float)[idx])


def _snow_can_start_ice(
    depth: np.ndarray,
    dry_precip_mm: np.ndarray,
    bed_frozen_snow_mm: np.ndarray,
    temperature_at_nodes: np.ndarray,
    seasonal_amplitude: np.ndarray,
) -> bool:
    """Whether any snowfall could start ice from the opening state: the march fast
    path's guard (review of #806). True with ice on the ground, snowfall on a bed-frozen
    lake, or dry precipitation where the opening snowfall rate is positive. The solve runs
    at the lapse target, which with no ice load can only be warmer than the opening deflection,
    so zero opening snowfall stays zero all step."""
    from . import ice_sheet

    if depth.any():
        return True
    snow_open = ice_sheet.snow_fraction(
        np.asarray(temperature_at_nodes, dtype=float), np.asarray(seasonal_amplitude, dtype=float)
    )
    return bool(
        np.any((np.asarray(dry_precip_mm, dtype=float) > 0.0) & (snow_open > 0.0))
        or np.any(np.asarray(bed_frozen_snow_mm, dtype=float) > 0.0)
    )


def _march_sea_level(
    world: "World",
    elevations: np.ndarray,
    hyps_areas: np.ndarray,
    total_water: float,
    lakes_trapped: float,
    to_water: float,
    areas: np.ndarray,
    depth: np.ndarray,
    sea_level: float,
    ocean_mask: np.ndarray,
    neighbor_idx: np.ndarray,
    points: np.ndarray,
    elevation: np.ndarray,
    warm_half_width_m: float,
    flood_adjacency: tuple[np.ndarray, np.ndarray] | None = None,
    rust_graph=None,
) -> tuple[float, np.ndarray]:
    """One march substep's sea-level re-solve from the current ice debit, with the
    ocean mask (review of #806): the re-solve anchors on the march's own current-step
    mask and graph, not last step's cache (which also degrades to the
    connectivity-blind mask on a changed node cloud), and the mask keeps Earth's
    forced straits connected. The bisection warm-starts around the last level
    (validated, same converged value). `flood_adjacency` is the march's once-built
    `eustasy.flood_adjacency(neighbor_idx)` (#147). The ice debit follows eustasy's
    rule, above flotation at the level being solved (RFC 0015 D6, #917), so this
    re-solve and `eustasy.update_sea_level` agree on the same state. Returns the new
    (sea level, ocean mask)."""
    from . import eustasy

    ice_water_m = to_water * depth
    debit = float(np.dot(areas, ice_water_m))
    sea_level = eustasy._solve_sea_level_connected(
        world, elevations, hyps_areas, max(0.0, total_water - lakes_trapped - debit),
        seed_is_ocean=ocean_mask, seed_neighbor_idx=neighbor_idx,
        bracket=(sea_level - warm_half_width_m, sea_level + warm_half_width_m),
        seed_adjacency=flood_adjacency, ice_water_m=ice_water_m,
        rust_graph=rust_graph,
    )
    ocean_mask = connected_ocean_mask(
        points, elevation, sea_level, neighbor_idx, areas_m2=areas, prior_ocean=ocean_mask, rust_graph=rust_graph,
    )
    if getattr(world, "premade_world_id", None) == "earth":
        ocean_mask = force_earth_strait_connections(points, ocean_mask, elevation, sea_level, neighbor_idx)
    return sea_level, ocean_mask


def _adapt_substep_years(cost, sub: float, base: float, last_change: float | None) -> float:
    """The next settle pair's substep length under the adaptive march (#822): grow while
    the pair-mean change is small, drop back to the D2 substep on a jump, else keep."""
    if last_change is None:
        return sub
    if last_change > cost.adaptive_shrink_above:
        return base
    if last_change < cost.adaptive_grow_below:
        return min(sub * cost.adaptive_growth, max(cost.adaptive_max_substep_years, base))
    return sub


def _march_ice_debit_m3(
    to_water: float, areas: np.ndarray, depth: np.ndarray,
    elevation: np.ndarray, sea_level: float, ocean_mask: np.ndarray,
) -> float:
    """Ice volume above flotation (`max(0, 0.917 H - D)`) over `ocean_mask` at `sea_level`,
    matching eustasy's debit so `sea_level_skip_m` bounds the actual sea-level move (#917)."""
    w = to_water * depth
    d = np.where(ocean_mask, np.clip(sea_level - elevation, 0.0, None), 0.0)
    return float(np.dot(areas, np.clip(w - d, 0.0, None)))


def _sea_level_debit_moved(cost, debit_m3: float, resolved_debit_m3: float, areas: np.ndarray, ocean_mask: np.ndarray) -> bool:
    """Whether the ice debit has moved enough since the last re-solve to re-solve sea
    level again (#822): at least `sea_level_skip_m` of sea level spread over the current
    ocean. A zero threshold always re-solves (the D2 march)."""
    if cost.sea_level_skip_m <= 0.0:
        return True
    ocean_area = float(np.dot(areas, ocean_mask))
    if ocean_area <= 0.0:
        return True
    return abs(debit_m3 - resolved_debit_m3) / ocean_area >= cost.sea_level_skip_m


class _SettleWatch:
    """The #822 extra settle tests beside D2's pair test (`MarchCost.recurrence`,
    `MarchCost.trend`). `observe` takes each substep's closing depth and returns
    (settled, next substep length or None); the diagnostic window sizes remain bounded
    by the former D2 hold window so comparisons retain the same settle history."""

    def __init__(self, cost, areas: np.ndarray, base_sub: float, hold_window: int, patience: int):
        self.cost = cost
        self.patience = patience
        self.areas = areas
        self.base_sub = base_sub
        self.hold_window = hold_window
        self.settled_by: str | None = None
        self.period: int | None = None
        self._snaps: deque = deque(maxlen=cost.recurrence_max_period + 1)
        self._hits = 0
        self._block_sum: np.ndarray | None = None
        self._block_n = 0
        self._prev_block: np.ndarray | None = None
        self._prev_change: float | None = None
        self.trend_changes: list[float] = []

    @property
    def window(self) -> int:
        """How many recent substeps to retain for recurrence and trend diagnostics."""
        span = self.cost.recurrence_max_period * 2 if self.cost.recurrence else 0
        return max(self.hold_window, span, self.cost.trend_window if self.cost.trend else 0)

    def _rel(self, a: np.ndarray, b: np.ndarray) -> float:
        return float(self.areas @ np.abs(a - b)) / max(float(self.areas @ a), 1.0)

    def _recurs(self, depth: np.ndarray, volumes: list[float]) -> bool:
        # A copy: the march rebinds `depth` each substep today, but an in-place update
        # would silently corrupt every stored snapshot (#839 review).
        self._snaps.append(depth.copy())
        tol = self.cost.recurrence_tol
        period = None
        for p in range(1, len(self._snaps)):
            # A cheap volume screen first; only a matching volume pays the field check.
            if abs(volumes[-1] - volumes[-1 - p]) > tol * max(volumes[-1], 1.0):
                continue
            if self._rel(depth, self._snaps[-1 - p]) < tol:
                period = p
                break
        self._hits = self._hits + 1 if period is not None and period == self.period else int(period is not None)
        self.period = period
        if self._hits < self.patience:
            return False
        # Whole periods only, at least the D2 window when the march is long enough for it.
        whole = max(1, min(-(-self.hold_window // period), (len(volumes) - 1) // period))
        self.hold_window = period * whole
        self.settled_by = "recurrence"
        return True

    def _trend(self, depth: np.ndarray, sub: float, remaining: float) -> tuple[bool, float | None]:
        cost = self.cost
        self._block_sum = depth.copy() if self._block_sum is None else self._block_sum + depth
        self._block_n += 1
        if self._block_n < cost.trend_window:
            return False, None
        block = self._block_sum / self._block_n
        self._block_sum, self._block_n = None, 0
        prev, self._prev_block = self._prev_block, block
        if prev is None:
            return False, None
        change = self._rel(block, prev)
        self.trend_changes.append(change)
        prev_change, self._prev_change = self._prev_change, change
        if prev_change is None:
            return False, None
        ratio = change / prev_change if prev_change > 0.0 else (0.0 if change == 0.0 else np.inf)
        windows_left = remaining / max(sub * cost.trend_window, 1e-9)
        to_come = change * ratio / (1.0 - ratio) if ratio < 1.0 else change * windows_left
        settled = min(to_come, change * windows_left) < cost.trend_tol
        if settled:
            self.hold_window = cost.trend_window
            self.settled_by = "trend"
        if ratio > cost.trend_shrink_ratio:
            return settled, self.base_sub
        if ratio < 1.0 and cost.trend_grow:
            grown = min(sub * cost.adaptive_growth, max(cost.trend_max_substep_years, self.base_sub))
            return settled, grown
        return settled, None

    def observe(self, depth: np.ndarray, volumes: list[float], sub: float, remaining: float) -> tuple[bool, float | None]:
        if self.cost.recurrence and self._recurs(depth, volumes):
            return True, None
        if self.cost.trend:
            return self._trend(depth, sub, remaining)
        return False, None


# Maximum single-substep bed cut (m) under which Resolve may hold the settled ice state
# without missing material bed-lowering feedback (RFC 0015 D3, PR #1000 review).
MARCH_RESOLVE_MAX_BED_CUT_M = 1.0e-2


def _march_settled_or_capped(
    stop_on_settle: bool,
    settled: int,
    settle_patience: int,
    watch_settled: bool,
    max_bed_cut_m: float,
    substeps: int,
    max_march_substeps: int | None,
) -> bool:
    """True when the glacier march has settled or reached its max substep cap."""
    if max_march_substeps is not None and substeps >= max_march_substeps:
        return True
    if not stop_on_settle or max_bed_cut_m > MARCH_RESOLVE_MAX_BED_CUT_M:
        return False
    return settled >= settle_patience or watch_settled


def _check_user_max_cap(
    max_march_substeps: int | None,
    substeps: int,
    remaining: float,
    settle_diagnostic_fired: bool,
    max_bed_cut_m: float,
) -> bool:
    """Return True when the user's max substep cap ended an unsettled march, warning on active bed cut."""
    user_capped = (
        max_march_substeps is not None
        and substeps >= max_march_substeps
        and remaining > 1e-6
        and not settle_diagnostic_fired
    )
    if user_capped and max_bed_cut_m > MARCH_RESOLVE_MAX_BED_CUT_M:
        _logger.warning(
            "glacier march reached glacier_max_substeps=%d while bed cut %.3f m > %.3f m; "
            "holding and scaling unsettled flows for remaining %.0f yr",
            max_march_substeps, max_bed_cut_m, MARCH_RESOLVE_MAX_BED_CUT_M, remaining,
        )
    return user_capped


def _hold_remainder(
    recent: list[tuple],
    remaining: float,
    ledger_total,
    frozen: list[float],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Extrapolate the settled window over the remaining years. Scale glacial losses
    to balance the fixed closing stock, and extrapolate bare-ground snowmelt at its own
    rate (#1019). Return glacier release, surface melt, bare-ground snowmelt, and calving."""
    span = sum(r[0] for r in recent)
    scale = remaining / span
    hold_ice_melt = np.zeros_like(recent[0][1])
    hold_surface_melt = np.zeros_like(hold_ice_melt)
    hold_bare_snowmelt = np.zeros_like(hold_ice_melt)
    hold_calved = np.zeros_like(hold_ice_melt)
    hold_flows: dict[str, float] = {}
    for _, ice_release, sub_surface_melt, sub_bare_snowmelt, sub_calved, sub_ledger, sub_frozen in recent:
        hold_ice_melt += ice_release * scale
        hold_surface_melt += sub_surface_melt * scale
        hold_bare_snowmelt += sub_bare_snowmelt * scale
        hold_calved += sub_calved * scale
        for key in ("accumulation_m3", "surface_melt_m3", "basal_melt_m3", "calved_m3", "overflow_m3", "snow_melted_m3", "capped_m3"):
            hold_flows[key] = hold_flows.get(key, 0.0) + getattr(sub_ledger, key) * scale
        frozen[0] += sub_frozen.land_m3 * scale
        frozen[1] += sub_frozen.ocean_retained_m3 * scale
        frozen[2] += sub_frozen.retained_m3 * scale
        frozen[3] += sub_frozen.bare_melted_m3 * scale

    ice_loss_keys = ("surface_melt_m3", "basal_melt_m3", "calved_m3", "overflow_m3", "capped_m3")
    hold_acc = hold_flows.get("accumulation_m3", 0.0)
    hold_ice_loss = sum(hold_flows.get(key, 0.0) for key in ice_loss_keys)

    if hold_ice_loss > 0.0:
        loss_factor = hold_acc / hold_ice_loss
        for key in ice_loss_keys:
            hold_flows[key] = hold_flows.get(key, 0.0) * loss_factor
        hold_calved *= loss_factor
        hold_ice_melt *= loss_factor
        hold_surface_melt *= loss_factor
    else:
        hold_flows["accumulation_m3"] = 0.0

    for key, value in hold_flows.items():
        setattr(ledger_total, key, getattr(ledger_total, key) + value)
    return hold_ice_melt, hold_surface_melt, hold_bare_snowmelt, hold_calved


def _apply_march_abrasion(
    sliding_speed_m_per_yr: np.ndarray,
    dt: float,
    multiplier: float,
    ocean_mask: np.ndarray,
    cover_remaining: np.ndarray,
    substrate_headroom: np.ndarray,
    craton_keep: np.ndarray,
    raw_abrasion_depth: np.ndarray,
    abrasion_depth: np.ndarray,
    working_elevation: np.ndarray,
) -> float:
    """Book one interval's glacial abrasion against cover and substrate headroom in place.
    Returns the maximum bed cut (m) across all nodes for this interval."""
    if _glacier_rust.RUST_AVAILABLE:
        return _glacier_rust.apply_march_abrasion(
            sliding_speed_m_per_yr, dt, multiplier, ocean_mask, cover_remaining,
            substrate_headroom, craton_keep, raw_abrasion_depth, abrasion_depth, working_elevation,
        )
    from . import glacier_erosion

    raw = glacier_erosion.abrasion_depth_m(sliding_speed_m_per_yr, dt, multiplier)
    raw = np.where(ocean_mask, 0.0, raw)
    raw_abrasion_depth += raw
    cover_cut = np.minimum(raw, cover_remaining)
    substrate_demand = np.clip(raw - cover_cut, 0.0, None)
    substrate_take = np.minimum(substrate_demand, substrate_headroom)
    substrate_cut = substrate_take * craton_keep
    interval_abrasion = cover_cut + substrate_cut
    cover_remaining -= cover_cut
    substrate_headroom -= substrate_cut
    abrasion_depth += interval_abrasion
    working_elevation -= interval_abrasion
    return float(interval_abrasion.max(initial=0.0))


def _worst_substep_move(volumes: list[float]) -> float:
    """Largest one-substep change in global ice volume, as a fraction of the volume before
    it. #741's drop signature is one substep moving the volume by over 20%; the log's
    volume path is subsampled, so it can't show that on its own (#842)."""
    moves = [abs(b - a) / max(a, 1.0) for a, b in zip(volumes, volumes[1:])]
    return round(max(moves), 6) if moves else 0.0


def _march_substep_climate(
    working_elevation: np.ndarray,
    deflection_f64: np.ndarray,
    ref_depth: np.ndarray,
    ref_heat: np.ndarray,
    sea_level: float,
    ocean_mask: np.ndarray,
    crust_h_m: np.ndarray,
    mantle_h_m: np.ndarray,
    rho_crust: np.ndarray,
    temp_nodes_f64: np.ndarray,
    dry_precip_f64: np.ndarray,
    amp_f64: np.ndarray,
    dry_snow_mm: np.ndarray,
    bed_frozen_snow_mm: np.ndarray,
):
    from .. import lithosphere
    from . import ice_sheet

    if _glacier_rust.RUST_AVAILABLE:
        temperature, frozen = _glacier_rust.march_substep_prep(
            working_elevation, deflection_f64, ref_depth, sea_level, ocean_mask,
            crust_h_m, mantle_h_m, rho_crust, temp_nodes_f64,
        )
    else:
        unloaded_bed = working_elevation - deflection_f64
        load = lithosphere.grounded_ice_load_kg_m2(ref_depth, unloaded_bed, sea_level, ocean_mask)
        target = lithosphere.ice_load_deflection(crust_h_m, mantle_h_m, rho_crust, load)
        temperature = ice_sheet.air_temperature_at_elevation(temp_nodes_f64, deflection_f64, target)
        frozen = (temperature < FREEZE_POINT_C) | (ref_depth >= GLACIER_VISIBLE_DEPTH_M)
    return ice_sheet.SurfaceClimate(
        dry_precip_f64, temperature, amp_f64,
        frozen, np.asarray(ref_heat, dtype=float),
        dry_snow_mm=dry_snow_mm, bed_frozen_snow_mm=bed_frozen_snow_mm,
    )


def _initialize_melt_diagnostics(ice, node_count: int) -> None:
    """Keep zero-march ice sources as arrays for downstream accounting (#1019)."""
    for name in ("ice_release_depth_m", "bare_snowmelt_depth_m", "surface_melt_depth_m"):
        if getattr(ice, name) is None:
            setattr(ice, name, np.zeros(node_count))


def _march_glacier(
    world: "World",
    points: np.ndarray,
    neighbor_idx: np.ndarray,
    areas_m2: np.ndarray,
    elevation: np.ndarray,
    deflection_m: np.ndarray,
    prev_glacier_depth: np.ndarray,
    dry_precip_mm: np.ndarray,
    dry_snow_mm: np.ndarray,
    bed_frozen_snow_mm: np.ndarray,
    temperature_at_nodes: np.ndarray,
    seasonal_amplitude: np.ndarray,
    opening_heat_w_m2: np.ndarray,
    mobile_cover_m: np.ndarray,
    is_ocean: np.ndarray,
    plates_in_order,
    years: float,
) -> tuple[np.ndarray, np.ndarray, "ice_sheet.IceStep"]:
    """March ice and integrate D3 basal abrasion through the world step (RFC 0015 D3).

    Each interval solves from the current ice and working bed. After the solve, raw physical
    abrasion is integrated from that interval's basal sliding. The working bed is lowered by
    the share available from mobile cover and Hc headroom after craton resistance, matching
    the depth reserved for the final material transfer by erosion.apply_erosion. Ice
    membership, yield stress, frictional heat and the mass-balance lapse surface are
    recomputed between intervals. The sea-level bracket, membership loop and deflection
    loop of the old endpoint solve stay deleted. Grounding and flotation keep the opening deflection
    (a one-step lag); only the lapse correction sees the equilibrium target each interval.

    MARCH_COST still selects substep adaptation, sea-level skips and distance-search
    options. Settle tests remain diagnostic and may adapt interval lengths, but cannot hold
    time at equilibrium: ongoing abrasion changes the working bed and may move the ice away
    from that state. A configured max_substeps records when the D2 cost guard is reached;
    D3 preserves the current adaptive interval instead of filling the remainder with a held
    state or one endpoint solve.

    Every interval is a full ice solve and may trigger a sea-level re-solve. A world with
    no ice and no snowfall still takes a one-solve fast path. Re-solves warm-start their
    bisection around the last level, and the final interval skips its re-solve because
    eustasy resolves after the step. D3's runtime is measured against D2 on the G3 diagnosis
    replays.
    """
    from .. import lithosphere
    from ..plates import collect_all_crustal_thickness, collect_all_mantle_lithosphere_thickness
    from . import eustasy, ice_sheet

    n = len(points)
    areas = np.asarray(areas_m2, dtype=float)
    # Half-width of the warm bracket the march hands each substep's sea-level re-solve
    # (#806 review): the level moves centimetres over 250 yr, so a +/-25 m window
    # around the last level brackets the root, validated, and cuts ~50 bisection
    # iterations to ~8. A miss falls back to the full range, same converged value
    # either way.
    warm_half_width_m = 25.0
    # Profiling detail for slow marches only (#801, #822): per-phase spans split the
    # recorded tree into graph build vs ice solves vs sea-level re-solves, which otherwise
    # all hide inside "Resolving rivers and lakes". Gated on the step's expected cost
    # (MARCH_PROFILE_MIN_YEARS), not on a recorder: trace.span is already free without
    # one, and the gate keeps short marches out of recorded trees.
    profile_march = float(years) >= ice_sheet.MARCH_PROFILE_MIN_YEARS

    def _phase(label: str):
        return trace.span(label, trace.HYDRO) if profile_march else contextlib.nullcontext()

    # The node cloud never moves mid-march, so one graph serves every substep's
    # step_ice (which otherwise rebuilds it twice per call, ~19% of a long march).
    with _phase("Building the glacier-march graph"):
        march_graph = ice_sheet.symmetric_graph(np.asarray(points), np.asarray(neighbor_idx))
        march_step_m = ice_sheet.median_edge_m(march_graph)
        neighbor_idx = np.asarray(neighbor_idx)
        rust_graph = _glacier_rust.build_march_graph(march_graph, march_step_m, neighbor_idx)
    depth = np.clip(np.asarray(prev_glacier_depth, dtype=float), 0.0, None).copy()
    heat = np.asarray(opening_heat_w_m2, dtype=float)
    if heat.shape != (n,):
        heat = np.zeros(n)
    sea_level = float(world.sea_level_m)
    ocean_mask = np.asarray(is_ocean, dtype=bool).copy()
    # With no connected ocean the debit has no reservoir to re-solve against (an all-land
    # synthetic world); freezing sea level there keeps the march from drowning the land it
    # is relaxing. Eustasy still resolves the budget after the step.
    has_ocean = bool(ocean_mask.any())
    # Like the graph above, the flood's edge lists are fixed for the march: built once
    # here instead of inside every re-solve (#147).
    flood_adjacency = eustasy.flood_adjacency(neighbor_idx) if has_ocean else None
    crust_h_m = np.ascontiguousarray(collect_all_crustal_thickness(plates_in_order), dtype=np.float64)
    mantle_h_m = np.ascontiguousarray(collect_all_mantle_lithosphere_thickness(plates_in_order), dtype=np.float64)
    rho_crust = np.ascontiguousarray(
        np.concatenate([lithosphere.node_crust_density(p.collect("crust_type_code"), p.crust_type) for p in plates_in_order]),
        dtype=np.float64,
    )
    craton_keep = np.ascontiguousarray(
        1.0 - cratons.CRATON_EROSION_RESISTANCE * cratons.strength(
            np.concatenate([p.collect("craton_crust_m") for p in plates_in_order])
        ),
        dtype=np.float64,
    )
    removable_hc_m = np.where(
        crust_h_m > 0.0,
        np.clip(crust_h_m - lithosphere.MIN_CRUSTAL_THICKNESS_M, 0.0, None),
        np.inf,
    )
    cover_remaining = np.ascontiguousarray(
        np.minimum(
            np.clip(np.asarray(mobile_cover_m, dtype=float), 0.0, None),
            removable_hc_m,
        ),
        dtype=np.float64,
    )
    # Match erosion.apply_erosion's source order: glacier removes loose cover first, then
    # substrate above the Hc floor scaled by craton resistance. The interval bed feedback
    # must not include rock the final material transfer cannot remove.
    substrate_headroom = np.ascontiguousarray(np.clip(removable_hc_m - cover_remaining, 0.0, None), dtype=np.float64)
    working_elevation = np.ascontiguousarray(elevation, dtype=np.float64).copy()
    elevations = working_elevation
    deflection_f64 = np.ascontiguousarray(deflection_m, dtype=np.float64)
    dry_precip_f64 = np.ascontiguousarray(dry_precip_mm, dtype=np.float64)
    temp_nodes_f64 = np.ascontiguousarray(temperature_at_nodes, dtype=np.float64)
    amp_f64 = np.ascontiguousarray(seasonal_amplitude, dtype=np.float64)
    mobile_f64 = np.ascontiguousarray(mobile_cover_m, dtype=np.float64)
    _, hyps_areas = eustasy.hypsometry(world)
    to_water = ice_sheet.RHO_ICE / ice_sheet.RHO_WATER
    # Everything eustasy holds out of the ocean except the ice, which the march re-debits
    # from its own `depth` at each re-solve (above flotation, RFC 0015 D6).
    lakes_trapped = eustasy.other_trapped_water_volume_m3(world)
    # A world without a conserved ocean inventory yet (synthetic test worlds) opens one from
    # its current state, the way eustasy does on a real step.
    total_water = world.ocean_water_volume_m3
    if total_water is None:
        total_water = eustasy.water_volume_for_sea_level(world, sea_level) + eustasy.trapped_water_volume_m3(world)
    total_water = float(total_water)

    cost = ice_sheet.MARCH_COST

    def solve_once(sub_years: float, ref_depth: np.ndarray, ref_heat: np.ndarray, margin_hint_m: np.ndarray | None = None):
        climate = _march_substep_climate(
            working_elevation, deflection_f64, ref_depth, ref_heat, sea_level, ocean_mask,
            crust_h_m, mantle_h_m, rho_crust, temp_nodes_f64, dry_precip_f64, amp_f64,
            dry_snow_mm, bed_frozen_snow_mm,
        )
        return ice_sheet.step_ice(
            points, neighbor_idx, areas, working_elevation, deflection_f64, sea_level, depth,
            climate, mobile_f64, ocean_mask, sub_years,
            warn=False, graph=march_graph, graph_step_m=march_step_m, margin_hint_m=margin_hint_m,
            # The march's own cost options, so its distance-search reach applies: until
            # #1100 no march solve was given them, and every substep searched the whole
            # eligible graph.
            cost=cost, rust_graph=rust_graph,
        )

    if years <= 1e-6:
        new_depth, melt, ice = solve_once(0.0, depth, heat)
        _initialize_melt_diagnostics(ice, n)
        ice.abrasion_depth_m = np.zeros(n)
        ice.raw_abrasion_depth_m = np.zeros(n)
        ice_sheet.warn_if_capped(ice.ledger)
        ice_sheet.MARCH_LOG.append({
            "substeps": 0, "marched_years": 0.0, "held_years": 0.0, "settled": True,
            "last_change": 0.0, "sea_level_m": sea_level,
            "volume_path_km3": [round(float(np.dot(depth, areas)) / 1e9, 6)], "tipping_growth": None,
        })
        return new_depth, melt, ice

    # Fast path (review of #806): with no ice on the ground and no snowfall that could
    # start any, the march would run its minimum 8 substeps only to settle on an
    # exactly-unchanged volume. One endpoint solve over the whole step is the same
    # answer (what main ran): at fixed zero ice every melt/ledger term is linear in
    # dt. Most suite fixtures are iceless, which is most of the suite slowdown.
    if not _snow_can_start_ice(depth, dry_precip_mm, bed_frozen_snow_mm, temperature_at_nodes, seasonal_amplitude):
        new_depth, melt, ice = solve_once(float(years), depth, heat)
        _initialize_melt_diagnostics(ice, n)
        ice.abrasion_depth_m = np.zeros(n)
        ice.raw_abrasion_depth_m = np.zeros(n)
        ice_sheet.warn_if_capped(ice.ledger)
        ice_sheet.MARCH_LOG.append({
            "substeps": 0, "marched_years": float(years), "held_years": 0.0, "settled": True,
            "last_change": 0.0, "sea_level_m": sea_level,
            "volume_path_km3": [round(float(np.dot(depth, areas)) / 1e9, 6)], "tipping_growth": None,
        })
        return new_depth, melt, ice

    ice_release_total = np.zeros(n)
    surface_melt_total = np.zeros(n)
    bare_snowmelt_total = np.zeros(n)
    calved_total = np.zeros(n)
    ledger_total = ice_sheet.IceLedger(opening_m3=float(np.dot(depth, areas)))
    volumes = [ledger_total.opening_m3]
    pair_changes: list[float] = []
    settled = 0
    substeps = 0
    elapsed = 0.0
    prev_depth, prev_heat = depth.copy(), heat.copy()
    last_change: float | None = None
    ice = None
    glacier_step_years = float(getattr(world, "glacier_step_years", ice_sheet.MARCH_SUBSTEP_YEARS))
    glacier_stop_mode = getattr(world, "glacier_stop_mode", "exhaust")
    stop_on_settle = glacier_stop_mode in ("resolve", "max")
    raw_max_substeps = getattr(world, "glacier_max_substeps", None)
    max_march_substeps = (
        max(1, int(raw_max_substeps)) if glacier_stop_mode == "max" and raw_max_substeps is not None else None
    )
    base_sub = min(glacier_step_years, years)
    sub = base_sub
    capped = False
    watch = _SettleWatch(cost, areas, base_sub, ice_sheet.MARCH_HOLD_WINDOW, ice_sheet.MARCH_SETTLE_PATIENCE)
    resolves = skipped_resolves = 0
    resolved_debit = _march_ice_debit_m3(to_water, areas, depth, working_elevation, sea_level, ocean_mask)
    max_dt = 0.0
    frozen_land_total = 0.0
    frozen_ocean_retained_total = 0.0
    frozen_retained_total = 0.0
    frozen_bare_melted_total = 0.0
    abrasion_depth = np.zeros(n)
    raw_abrasion_depth = np.zeros(n)
    max_hold_window = max(
        ice_sheet.MARCH_HOLD_WINDOW,
        cost.trend_window if cost.trend else 0,
        cost.recurrence_max_period if cost.recurrence else 0,
        2,
    )
    recent: deque[tuple] = deque(maxlen=max_hold_window)
    while elapsed < years - 1e-6:
        trace.check_cancelled()
        dt = min(sub, years - elapsed)
        ref_depth = 0.5 * (depth + prev_depth)
        ref_heat = 0.5 * (heat + prev_heat)
        max_dt = max(max_dt, dt)
        with _phase("Solving march ice"):
            # Each body's margin barely moves in a substep, so the last solve's margins
            # tell this one where to look for its opening extent (#147, same answer).
            hints = None if ice is None else ice_sheet.margin_hints(n, ice.bodies)
            new_depth, _, ice = solve_once(dt, ref_depth, ref_heat, hints)
        _initialize_melt_diagnostics(ice, n)
        max_bed_cut_m = _apply_march_abrasion(
            ice.sliding_speed_m_per_yr, dt, world.glacier_erosion_multiplier,
            ocean_mask, cover_remaining, substrate_headroom, craton_keep,
            raw_abrasion_depth, abrasion_depth, working_elevation,
        )
        substeps += 1
        elapsed += dt
        ice_release_total += ice.ice_release_depth_m
        surface_melt_total += ice.surface_melt_depth_m
        bare_snowmelt_total += ice.bare_snowmelt_depth_m
        calved_total += ice.calved_m3
        frozen_land_total += ice.frozen_precipitation.land_m3
        frozen_ocean_retained_total += ice.frozen_precipitation.ocean_retained_m3
        frozen_retained_total += ice.frozen_precipitation.retained_m3
        frozen_bare_melted_total += ice.frozen_precipitation.bare_melted_m3
        for key, value in vars(ice.ledger).items():
            if key not in ("opening_m3", "closing_m3", "capped_nodes"):
                setattr(ledger_total, key, getattr(ledger_total, key) + value)
        ledger_total.capped_nodes = max(ledger_total.capped_nodes, ice.ledger.capped_nodes)
        if stop_on_settle:
            recent.append((
                dt, ice.ice_release_depth_m, ice.surface_melt_depth_m, ice.bare_snowmelt_depth_m,
                ice.calved_m3, ice.ledger, ice.frozen_precipitation,
            ))
        prev_depth, depth = depth, new_depth
        prev_heat, heat = heat, ice_sheet.frictional_heat_w_m2(
            ice_sheet.yield_stress_pa(np.asarray(mobile_cover_m, dtype=float), ice.warm_based),
            ice.sliding_speed_m_per_yr,
        )
        # The last substep's re-solve feeds no further solve (each solve reads the
        # previous substep's level) and nothing downstream reads the march's own
        # level or mask -- eustasy re-solves after the step -- so it is pure
        # overhead, likewise the diagnostic log entry it would refresh (#806 review).
        # `elapsed` already includes this substep's `dt`, so this is true exactly
        # when years remain after it.
        if has_ocean and elapsed < years - 1e-6:
            debit = _march_ice_debit_m3(to_water, areas, depth, working_elevation, sea_level, ocean_mask)
            if _sea_level_debit_moved(cost, debit, resolved_debit, areas, ocean_mask):
                with _phase("Re-solving march sea level"):
                    sea_level, ocean_mask = _march_sea_level(
                        world, elevations, hyps_areas, total_water, lakes_trapped, to_water,
                        areas, depth, sea_level, ocean_mask, neighbor_idx, points, working_elevation,
                        warm_half_width_m, flood_adjacency, rust_graph=rust_graph,
                    )
                resolved_debit = _march_ice_debit_m3(to_water, areas, depth, working_elevation, sea_level, ocean_mask)
                resolves += 1
            else:
                skipped_resolves += 1
        volumes.append(float(np.dot(depth, areas)))
        # Settle on non-overlapping pairs only ("after each pair", RFC 0015 D2): checking
        # every substep tests overlapping windows, which settle on correlated pairs and can
        # freeze a still-moving sheet for most of the step (#806 review).
        if substeps % 2 == 0 and len(volumes) >= 5:
            pair_now = 0.5 * (volumes[-1] + volumes[-2])
            pair_before = 0.5 * (volumes[-3] + volumes[-4])
            last_change = abs(pair_now - pair_before) / max(pair_before, 1.0)
            pair_changes.append(last_change)
            settled = settled + 1 if last_change < ice_sheet.MARCH_SETTLE_TOLERANCE else 0
            if _march_settled_or_capped(
                stop_on_settle, settled, ice_sheet.MARCH_SETTLE_PATIENCE, False,
                max_bed_cut_m, substeps, max_march_substeps,
            ):
                break
            # Pair boundaries only, so both substeps of a pair share one length (#822).
            if cost.adaptive:
                sub = _adapt_substep_years(cost, sub, base_sub, last_change)
        # The #822 recurrence and trend tests (no-ops at the D2 default).
        watch_settled, watch_sub = watch.observe(depth, volumes, sub, years - elapsed)
        if _march_settled_or_capped(
            stop_on_settle, settled, ice_sheet.MARCH_SETTLE_PATIENCE, watch_settled,
            max_bed_cut_m, substeps, max_march_substeps,
        ):
            break
        sub = sub if watch_sub is None else watch_sub
        if not capped and cost.max_substeps is not None and substeps >= cost.max_substeps and elapsed < years - 1e-6:
            capped = True
            # D3 cannot fill the remaining interval with a held state or one endpoint solve.
            # Keep the current adaptive interval: resetting to base_sub would turn this cost
            # diagnostic into a slowdown amplifier after the cap is reached.
            _logger.warning(
                "glacier march reached max_substeps=%d; D3 continues at %.0f yr intervals "
                "(cap_fill=%s is ignored)",
                cost.max_substeps, sub, cost.cap_fill,
            )
    remaining = max(years - elapsed, 0.0)
    if stop_on_settle and remaining > 1e-6 and recent:
        frozen = [frozen_land_total, frozen_ocean_retained_total, frozen_retained_total, frozen_bare_melted_total]
        hold_ice_release, hold_surface_melt, hold_bare_snowmelt, hold_calved = _hold_remainder(
            list(recent)[-watch.hold_window:], remaining, ledger_total, frozen,
        )
        frozen_land_total, frozen_ocean_retained_total, frozen_retained_total, frozen_bare_melted_total = frozen
        ice_release_total += hold_ice_release
        surface_melt_total += hold_surface_melt
        bare_snowmelt_total += hold_bare_snowmelt
        calved_total += hold_calved
        _apply_march_abrasion(
            ice.sliding_speed_m_per_yr, remaining, world.glacier_erosion_multiplier,
            ocean_mask, cover_remaining, substrate_headroom, craton_keep,
            raw_abrasion_depth, abrasion_depth, working_elevation,
        )
    ledger_total.closing_m3 = float(np.dot(depth, areas))
    # The interim glacier-water account (RFC 0016 G0, #732) reads one step's frozen
    # precipitation: the march sums every substep so it sees the whole step, not just the
    # final interval.
    frozen_precipitation = ice_sheet.FrozenPrecipitation(
        land_m3=frozen_land_total,
        ocean_retained_m3=frozen_ocean_retained_total,
        retained_m3=frozen_retained_total,
        bare_melted_m3=frozen_bare_melted_total,
    )
    tipping_growth = None
    if settled < ice_sheet.MARCH_SETTLE_PATIENCE and len(pair_changes) >= 2 and pair_changes[0] > 0.0:
        tipping_growth = pair_changes[-1] / pair_changes[0]
    settle_diagnostic_fired = settled >= ice_sheet.MARCH_SETTLE_PATIENCE or watch.settled_by is not None
    user_capped = _check_user_max_cap(max_march_substeps, substeps, remaining, settle_diagnostic_fired, max_bed_cut_m)
    ice_sheet.MARCH_LOG.append({
        "substeps": substeps, "marched_years": elapsed, "held_years": max(remaining, 0.0),
        "settled": settle_diagnostic_fired,
        "capped_by": "max" if user_capped else ("cost" if capped else None),
        "settle_test": watch.settled_by or ("pair" if settled >= ice_sheet.MARCH_SETTLE_PATIENCE else None),
        "period": watch.period if watch.settled_by == "recurrence" else None,
        "trend_changes": [round(c, 8) for c in watch.trend_changes[-8:]],
        "last_change": None if last_change is None else round(last_change, 6), "sea_level_m": sea_level,
        "volume_path_km3": [round(v / 1e9, 6) for v in volumes[:: max(1, len(volumes) // 25)]],
        "worst_substep_move": _worst_substep_move(volumes),
        "raw_glacial_abrasion_m3": float(np.dot(raw_abrasion_depth, areas)),
        "applied_glacial_abrasion_m3": float(np.dot(abrasion_depth, areas)),
        "unapplied_glacial_abrasion_m3": float(np.dot(raw_abrasion_depth - abrasion_depth, areas)),
        "tipping_growth": None if tipping_growth is None else round(tipping_growth, 6),
        "capped": capped, "max_substep_years": max_dt,
        "sea_level_resolves": resolves, "sea_level_skipped": skipped_resolves,
    })
    _logger.info(
        "glacier march: %d substeps, %.0f marched + %.0f held of %.0f yr, settled=%s, last_change=%s",
        substeps, elapsed, max(remaining, 0.0), years,
        settle_diagnostic_fired, last_change,
    )
    ice.calved_m3 = calved_total
    ice.ice_release_depth_m = ice_release_total
    ice.surface_melt_depth_m = surface_melt_total
    ice.bare_snowmelt_depth_m = bare_snowmelt_total
    ice.ledger = ledger_total
    ice.abrasion_depth_m = abrasion_depth
    ice.raw_abrasion_depth_m = raw_abrasion_depth
    # One cap warning per step on the summed ledger, not one per substep (#806 review).
    ice_sheet.warn_if_capped(ledger_total)
    ice.frozen_precipitation = frozen_precipitation
    return depth, ice_release_total + bare_snowmelt_total, ice


def _lake_terrain(
    bed: np.ndarray, glacier_depth: np.ndarray, areas: np.ndarray, neighbor_idx: np.ndarray,
) -> "lakes.CellHypsometry":
    """Use glacier surfaces for routing, while sub-cell relief stays on the rock bed (#990)."""
    glacier = glacier_depth >= GLACIER_VISIBLE_DEPTH_M
    surface = bed + np.where(glacier, glacier_depth, 0.0)
    hypsometry = lakes.CellHypsometry.from_terrain(surface, areas, neighbor_idx)
    hypsometry = replace(hypsometry, relief_m=lakes.subcell_relief(bed, neighbor_idx))
    return replace(hypsometry, glacier_mask=glacier) if glacier.any() else hypsometry


def _lake_interface_pass(hypsometry, neighbor_idx, interface_pass):
    """A bedrock notch cannot lower the spill pass below the glacier surface (#990)."""
    glacier = hypsometry.glacier_mask
    if interface_pass is None or glacier is None:
        return interface_pass
    surface = hypsometry.elevation
    floor = np.where(glacier, surface, -np.inf)
    return np.maximum(interface_pass, np.maximum(floor[:, None], floor[neighbor_idx]))


def _bed_frozen_cap(lake_depth: np.ndarray, lake_ice_m: np.ndarray) -> np.ndarray:
    return (lake_ice_m > 0.0) & (lake_depth <= 0.0)


def _lake_cap_handoff_mask(
    glacier_depth, lake_depth, lake_ice_m, is_ocean, dry_precip_mm, bed_frozen_snow_mm,
    temperature_c, seasonal_amplitude, *, allow_bare,
):
    from . import ice_sheet

    # Once the column is frozen to bed, snowfall can sustain glacier ice across the cell.
    # Test the actual thickness and the D1 balance, using the march's opening water
    # partition so the lake's share of precipitation cannot sustain the glacier (#1005).
    visible = (glacier_depth >= GLACIER_VISIBLE_DEPTH_M) & ~is_ocean
    bare = _bed_frozen_cap(lake_depth, lake_ice_m) & ~is_ocean & ~visible & allow_bare
    idx = np.flatnonzero(bare)
    climate = ice_sheet.SurfaceClimate(
        dry_precip_mm[idx], temperature_c[idx], seasonal_amplitude[idx], np.ones(len(idx), dtype=bool),
        bed_frozen_snow_mm=bed_frozen_snow_mm[idx],
    )
    thickness = glacier_depth[idx] + lake_ice_m[idx] * ice_sheet.RHO_WATER / ice_sheet.RHO_ICE
    accumulation, surface_melt, basal_melt = climate.rates(thickness)
    visible[idx] = accumulation >= surface_melt + basal_melt
    return visible & (lake_ice_m > 0.0)


def _transfer_lake_cap(lake_ice_m, handoff, glacier_depth, ice, areas, melt=None):
    from . import ice_sheet

    cap = lake_ice_m[handoff]
    added_ice = cap * ice_sheet.RHO_WATER / ice_sheet.RHO_ICE
    transferred_m3 = float(np.dot(added_ice, areas[handoff]))
    new_depth = glacier_depth[handoff] + added_ice
    excess = np.maximum(new_depth - GLACIER_MAX_DEPTH_M, 0.0)
    if melt is None:
        # After lake routing only sub-visible ice can receive a cap, far below the glacier limit.
        if np.any(excess > 0.0):
            raise RuntimeError("Post-routing lake cap handoff would shed unrouted meltwater")
    else:
        melt[handoff] += excess
        if ice.ice_release_depth_m is None:
            ice.ice_release_depth_m = np.zeros_like(glacier_depth)
        ice.ice_release_depth_m[handoff] += excess
    glacier_depth[handoff] = new_depth - excess
    ice.thickness[handoff] = np.minimum(
        np.maximum(ice.thickness[handoff] + added_ice, glacier_depth[handoff]), GLACIER_MAX_DEPTH_M,
    )
    ice.covered[handoff] = glacier_depth[handoff] / ice.thickness[handoff]
    capped_m3 = float(np.dot(excess, areas[handoff]))
    ice.ledger.capped_m3 += capped_m3
    ice.ledger.capped_nodes += int(np.count_nonzero(excess))
    ice.ledger.closing_m3 += transferred_m3 - capped_m3
    ice.ledger.lake_cap_transfer_m3 += transferred_m3
    lake_ice_m[handoff] = 0.0
    return float(np.dot(cap, areas[handoff]))


@trace.traced("Resolving rivers and lakes", trace.HYDRO, user=True)
def compute_hydrology(
    world: "World",
    precipitation_at_nodes: np.ndarray,
    temperature_at_nodes: np.ndarray,
    years: float,
    node_cloud: tuple[np.ndarray, list[Plate]] | None = None,
    seasonal_amplitude_at_nodes: np.ndarray | None = None,
    history_years: float | None = None,
    air_temperature_at_nodes: np.ndarray | None = None,
    ocean_temperature_at_nodes: np.ndarray | None = None,
    air_temperature_elevation_at_nodes: np.ndarray | None = None,
) -> HydrologyFields:
    """Runs the full flow-routing pipeline against the world's current node cloud and this
    step's climate. Opening wet area partitions precipitation before the glacier march.
    The lake hierarchy, spill routing, and flow directions use the closing glacier surface
    (#990). Runoff and meltwater feed prognostic lake storage and spill, merge, and split
    (`lakes.solve_lakes_prognostic`). The final lake extent determines river
    classification (excluding flooded lake nodes, so a river ends at a lake's shore
    rather than being treated as continuing through it). A lake that's actively spilling this
    step also adds `LAKE_BREACH_EROSION_COEFFICIENT`-scaled extra "water" into the legacy route
    at its own sink, sized by its connected lake's own node count (see that constant's own
    comment). River erosion receives this forcing from a separate sidecar accumulation;
    physical discharge, channel growth and river classification exclude it. `precipitation_at_nodes`/
    `temperature_at_nodes` are precomputed by the caller (erosion.py, which already needs the
    same climate-grid lookups for its own erosion terms) rather than looked up again here.
    Optional `air_temperature_at_nodes` and `ocean_temperature_at_nodes` let D3 compute lake
    water temperature after this function builds the current connected-ocean mask and the
    hypsometry needed to recover the lagged water surface. The optional air-temperature
    elevation identifies the terrain height where the sampled climate temperature applies;
    direct callers that omit these fields use their supplied temperature at node elevation.
    `node_cloud`, likewise, is erosion.py's own already-gathered (points, plates_in_order) pair (see
    plates.gather_node_positions), reused here instead of re-deriving every node's world
    position from scratch a second time this same step.

    Each cell's precipitation splits once, into parts that sum to it (RFC 0015 D1, #789):
    the lake takes the wet share, and on the dry share the ice-covered part's snow is glacier
    accumulation (by mass) while its rain runs off the ice, and the bare part's snow melts
    where it falls within the step while its rain runs off. The split uses the seasonal
    snow share below the rain-snow threshold, on the ground and on the opening ice surface
    (a one-step lag on the cover only). Liquid water is never frozen by the annual mean
    (RFC 0014 D2(b), #539): rivers flow on through cold nodes, water reaching a cold sink
    pools as a lake there, and a cold lake balances like any other. Glacier surface melt
    runs on the node's imputed seasonal cycle (`seasonal_amplitude_at_nodes`, see
    GLACIER_MELT_THRESHOLD_C's comment), so ice formed where only the annual mean is below
    freezing still melts back in summer. `None` means no seasonal swing anywhere.

    `history_years` (default `years`) is the span basins have had to cut outlets: it sets the
    breach carving budget. Lake storage uses the actual `years` timestep. Generation's zero-duration
    bootstrap passes a longer span, since its terrain stands for a drainage history it never
    ran: with no time to fill or carve, every pit ended a river (#218).

    `should_spill`, `Lake.is_spilling`, and `spill_target` are all published from the final
    prognostic solve. The initial flow directions still use persisted water to route external
    sources to their natural sinks; final directions then carry only overflow that leaves the
    lake system."""
    points, elevation, prev_lake_depth, prev_glacier_depth, prev_channel_depth, prev_channel_width, prev_silt_depth, is_ocean, plates_in_order = _gather_nodes(world, node_cloud=node_cloud)
    prev_river_water_m = collect_all_river_water(plates_in_order)
    if prev_river_water_m.shape != elevation.shape:
        prev_river_water_m = np.zeros_like(elevation)
    diagnostic_trace = os.environ.get("MANTLE_BLOOM_LAKE_LINEAGE_TRACE") == "1"
    # Surface keys are only unique within one plate; qualify them for cross-plate event tracing (#675).
    trace_node_ids = (
        np.concatenate([
            np.column_stack((
                nodes.node_ids[:, 0],
                np.full(len(nodes.node_ids), plate.plate_id, dtype=np.uint64),
            ))
            for plate in plates_in_order
            for nodes in (plate.surface_nodes(),)
        ], axis=0)
        if diagnostic_trace else None
    )
    n = len(points)
    if n <= FLOW_NEIGHBOR_COUNT:
        empty_i = np.zeros(n, dtype=np.int64)
        empty_f = np.zeros(n)
        return HydrologyFields(
            points, elevation, is_ocean, np.zeros((n, 0), dtype=np.int64), empty_i, empty_f, empty_f, empty_f, empty_i,
            np.zeros(n, dtype=bool), empty_f, empty_f, plates_in_order,
            silt_depth=prev_silt_depth, silt_deposited=np.zeros(n), ice_flow_target=empty_i,
            channel_width=prev_channel_width,
            river_water_m=prev_river_water_m,
        )

    neighbor_idx = _build_neighbor_graph(points, world=world)
    # `is_ocean` from _gather_nodes is the bare `elevation <= sea_level` test; refine it to
    # "below sea level *and* connected to the world ocean" now that the k-NN graph exists, so an
    # enclosed interior depression that dipped below sea level is routed/pooled/silted as an
    # endorheic basin (see connected_ocean_mask) rather than treated as a vanishing ocean sink.
    # An ocean-sized enclosed basin is ocean too (#758); last step's ocean, resampled onto this
    # step's nodes, gives that rule its hysteresis.
    areas = collect_all_accounting_areas_m2(plates_in_order, line_spacing_rad(world.node_density))
    is_ocean = connected_ocean_mask(
        points, elevation, world.sea_level_m, neighbor_idx,
        areas_m2=areas,
        prior_ocean=sample_is_ocean(world, points, np.zeros(n, dtype=bool)),
    )
    if world.premade_world_id == "earth":
        is_ocean = force_earth_strait_connections(points, is_ocean, elevation, world.sea_level_m, neighbor_idx)

    # Runoff passes through cold reaches and supplies lakes at sinks. The lake solver
    # splits a closing water column into liquid and a bounded ice cap (#539, #991).
    # Opening geometry determines precipitation's wet and dry shares. Glacier physics
    # and breach carving use the rock bed (#990).
    hypsometry = _lake_terrain(elevation, prev_glacier_depth, areas, neighbor_idx)
    prior_lake_ice_m = collect_all_lake_ice(plates_in_order)
    prev_lake_water_m = prev_lake_depth + prior_lake_ice_m
    lake_temperature_c = _lake_water_surface_temperature_c(
        temperature_at_nodes if air_temperature_at_nodes is None else air_temperature_at_nodes,
        temperature_at_nodes if ocean_temperature_at_nodes is None else ocean_temperature_at_nodes,
        is_ocean,
        elevation,
        prev_lake_water_m,
        hypsometry,
        air_temperature_elevation_at_nodes,
    )
    wet_fraction = _lagged_lake_wet_fraction(prev_lake_water_m, hypsometry)
    wet_fraction = np.where(is_ocean, 0.0, wet_fraction)
    dry_fraction = 1.0 - wet_fraction
    # One in-transit loss rule for all physical water (issue #355): the breach gate and the
    # routing below both use it, scaled to each cell's dry fraction. The ocean isn't a river,
    # so it loses nothing in transit. A spilling sink or its rim loses the same share as any
    # other node: the breach surge's own
    # exemption belongs to the legacy routing only.
    transit_loss = river_transit_loss_fraction(temperature_at_nodes, is_ocean)
    dry_transit_loss = transit_loss * dry_fraction
    fill_years = years if history_years is None else history_years
    seasonal_amplitude = (
        seasonal_amplitude_at_nodes if seasonal_amplitude_at_nodes is not None else np.zeros(n)
    )
    # D1's one partition of precipitation (RFC 0015 D1, #789): each cell's P splits into
    # disjoint parts that sum to P. The lake takes the wet share; on the dry share, the
    # ice-covered part's snow is glacier accumulation and its rain is water on the ice, and
    # the bare part's snow melts where it falls within the step while its rain runs off.
    # `f_snow` is the share of the year below the rain-snow threshold, on the ground and on
    # the opening ice surface; the breach gate below reads the same split at this opening
    # state (a one-step lag on the cover only), in place of the old `is_frozen` switch.
    from . import ice_sheet

    snow_ground = ice_sheet.snow_fraction(temperature_at_nodes, seasonal_amplitude)
    ice_lapsed = ice_sheet.air_temperature_at_elevation(temperature_at_nodes, 0.0, np.clip(prev_glacier_depth, 0.0, None))
    snow_ice = ice_sheet.snow_fraction(ice_lapsed, seasonal_amplitude)
    ice_cover_open = (prev_glacier_depth >= GLACIER_VISIBLE_DEPTH_M).astype(float)
    wet_precip_mm, ice_snow_mm, ice_rain_mm, bare_snow_mm, bare_rain_mm = glacier_rain_partition_mm(
        precipitation_at_nodes, wet_fraction, ice_cover_open, snow_ground, snow_ice,
    )
    # Wet precipitation feeds the lake solve as a whole column. The phase split below
    # retains frozen-season snowfall as cap mass without counting the input twice (#990).
    dry_rain_mm = ice_rain_mm + bare_rain_mm
    ice_free_fraction = seasonal_fraction_above(lake_temperature_c, seasonal_amplitude, FREEZE_POINT_C)
    frozen_surface_fraction = 1.0 - ice_free_fraction
    frozen_wet_snow_mm = wet_precip_mm * ice_sheet.snow_fraction(
        lake_temperature_c, seasonal_amplitude, FREEZE_POINT_C,
    )
    frozen_wet_snow_mm = np.where(frozen_surface_fraction > 0.0, frozen_wet_snow_mm, 0.0)
    march_active = MARCH_GLACIERS and world.simulate_glacier_march
    bed_frozen = _bed_frozen_cap(prev_lake_depth, prior_lake_ice_m)
    bed_frozen_snow_mm = np.where(bed_frozen & march_active & (years > 0.0), frozen_wet_snow_mm, 0.0)
    wet_precip_mm = wet_precip_mm - bed_frozen_snow_mm
    frozen_wet_snow_mm = frozen_wet_snow_mm - bed_frozen_snow_mm
    dry_share = np.clip(1.0 - np.asarray(wet_fraction, dtype=float), 0.0, 1.0)
    dry_precip_mm = dry_fraction * precipitation_at_nodes
    open_season_temperature_c = seasonal_open_mean_c(lake_temperature_c, seasonal_amplitude, FREEZE_POINT_C)
    lake_open_evaporation_m_per_yr = (
        breaching.open_water_evaporation_mm(open_season_temperature_c) / 1000.0 * ice_free_fraction
    )
    # Ice-season sublimation is a lake loss like open-water evaporation, so both act in the lake
    # solve and set one balanced level against supply (#757). Charged after the solve instead,
    # it stripped whole columns that the solve had just filled. The two split the year, open
    # water for `f_free` and ice for the rest, so neither counts the other's season.
    lake_sublimation_m_per_yr = LAKE_ICE_SUBLIMATION_M_PER_YR * (1.0 - ice_free_fraction)
    evaporation_mm = breaching.open_water_evaporation_mm(temperature_at_nodes)
    # Rain falling on ice enters glacier drainage in full (#1019). Budyko's land
    # evapotranspiration applies to the exposed dry ground, not the ice-covered share.
    bare_share = dry_share * (1.0 - ice_cover_open)
    bare_rain_intensity_mm = np.divide(
        bare_rain_mm, bare_share, out=np.zeros(n), where=bare_share > 0.0,
    )
    _, bare_runoff_m3, bare_et_m3 = _partition_precipitation_sources(
        bare_rain_intensity_mm, evaporation_mm, areas, np.zeros(n)
    )
    ice_rain_m3 = ice_rain_mm / 1000.0 * areas
    dry_runoff_m3 = bare_runoff_m3 * bare_share
    dry_et_m3 = bare_et_m3 * bare_share
    wet_precip_m3 = wet_precip_mm / 1000.0 * areas
    breach = None
    interface_pass = None
    breach_water = None
    breach_carve_rate = None
    if BREACH_DEPRESSIONS_ENABLED:
        craton_strength = cratons.strength(np.concatenate([p.collect("craton_crust_m") for p in plates_in_order]))
        mobile_cover = np.concatenate([p.collect("mobile_cover_m") for p in plates_in_order])
        # The gate sees the same water budget the lakes are balanced with below, as far as it
        # can before routing: liquid precipitation, and the same per-node river losses.
        breach_water = breaching.WaterBalance(
            bare_rain_intensity_mm, temperature_at_nodes, areas,
            loss_fraction=dry_transit_loss, dry_fraction=bare_share,
            direct_supply_m3_per_yr=wet_precip_m3,
            lake_evaporation_m_per_yr=lake_open_evaporation_m_per_yr,
            lake_sublimation_m_per_yr=lake_sublimation_m_per_yr,
            extra_runoff_m3_per_yr=ice_rain_m3,
        )
        breach_carve_rate = breaching.bedrock_carve_rate_m_per_myr(craton_strength)
        # The #867 bound arms (off by default) widen the carving allowance of threatened
        # outlets over the same span as the ordinary budget (`fill_years`, the bootstrap's
        # history too); see river_substeps.outlet_relief.
        relief = river_substeps.outlet_relief(world, points, elevation, plates_in_order, is_ocean, fill_years)
        breach = breaching.breach_depressions(
            elevation, is_ocean, neighbor_idx, prev_channel_depth,
            breach_carve_rate, fill_years,
            water=breach_water,
            mobile_cover_m=mobile_cover,
            prior_notch_m=collect_all_breach_notch_depth(plates_in_order),
            relief=relief,
        )
        river_substeps.note_breach(relief, breach, elevation, is_ocean, neighbor_idx)
        interface_pass = breaching.interface_pass_elevation(breach.passage_m, neighbor_idx)
    # The march sees snow from the dry share and from caps frozen to bed.
    # The floating sea-ice cap stays outside this glacier solve.
    _mobile_cover = np.concatenate([p.collect("mobile_cover_m") for p in plates_in_order])
    _opening_heat = _opening_frictional_heat(world, points, _mobile_cover)
    new_glacier_depth, melt, ice = _march_glacier(
        world, points, neighbor_idx, areas, elevation, collect_all_ice_load_deflection(plates_in_order),
        prev_glacier_depth, dry_precip_mm, ice_snow_mm + bare_snow_mm, bed_frozen_snow_mm,
        temperature_at_nodes, seasonal_amplitude, _opening_heat,
        _mobile_cover, is_ocean, plates_in_order,
        # The test knob forces the march off for ice-independent tests; the world flag lets
        # users do the same (World.simulate_glacier_march, off by default for UI worlds).
        # Both take the zero-length path: one opening-state solve, ice frozen for the step.
        years if march_active else 0.0,
    )
    # Hand off an opening cap only where closing glacier geometry can own it. Ice that
    # retreated or calved during the march cannot receive a lake cap after the guard ran.
    prior_cap = prior_lake_ice_m.copy()
    handoff = _lake_cap_handoff_mask(
        new_glacier_depth, prev_lake_depth, prior_cap, is_ocean, dry_precip_mm, bed_frozen_snow_mm,
        temperature_at_nodes, seasonal_amplitude, allow_bare=march_active,
    ) & (years > 0.0)
    lake_to_glacier_m3 = _transfer_lake_cap(prior_cap, handoff, new_glacier_depth, ice, areas, melt)
    lake_opening_column = prev_lake_depth + prior_cap
    if LAKES_USE_CLOSING_GLACIER_ICE and not np.array_equal(new_glacier_depth, prev_glacier_depth):
        hypsometry = _lake_terrain(elevation, new_glacier_depth, areas, neighbor_idx)
    lake_elevation = hypsometry.elevation
    lake_pass = _lake_interface_pass(hypsometry, neighbor_idx, interface_pass)
    forest = lakes.build_lake_hierarchy(lake_elevation, is_ocean, neighbor_idx, interface_pass_elevation=lake_pass)
    # Partial-cell flooding (issue #297): lake_depth is each cell's mean water depth over its
    # sub-cell relief, so the water surface is recovered through the same hypsometry rather
    # than as elevation + depth.
    filled_elevation, spill_target, _ = lakes.compute_spill_routing(
        forest, lake_elevation, lake_opening_column, hypsometry
    )
    # Water surface above each wet cell's centre, for _compute_flow_direction's spill test
    # (`elevation + offset >= filled_elevation`). It's the mean depth itself without relief.
    lake_surface_offset = np.zeros(n)
    exposed_opening_water = lake_opening_column > 0.0
    if hypsometry.glacier_mask is not None:
        exposed_opening_water &= ~hypsometry.glacier_mask
    wet_idx = np.flatnonzero(exposed_opening_water)
    lake_surface_offset[wet_idx] = hypsometry.level_from_depth(lake_opening_column[wet_idx], wet_idx) - lake_elevation[wet_idx]

    flow_target, _ = _compute_flow_direction(
        lake_elevation, is_ocean, neighbor_idx, lake_surface_offset, filled_elevation, spill_target, prev_channel_depth
    )
    # Off the ice, material riding the ice (glacial till, landslide debris) leaves along the
    # ground's own downhill path, as water does. On the ice it follows the ice surface instead
    # (set below, once this step's ice is solved).
    ice_flow_target = flow_target.copy()

    # Physical water (issue #355 "Water units"). Lakes use the prognostic real-unit balance
    # introduced in RFC 0014 D1b (#588):
    # wet-area precipitation goes straight to lake storage, while dry-area Budyko runoff and
    # glacier melt are routed along flow paths. Dry runoff's transit loss scales with dry area;
    # meltwater keeps the existing full per-node loss. Their
    # through-flow is river discharge; settled external sources feed the lakes below at any
    # temperature.
    bare_snowmelt_source_m3 = meltwater_m3_per_yr(ice.bare_snowmelt_depth_m, areas, years)
    ice_release_source_m3 = meltwater_m3_per_yr(ice.ice_release_depth_m, areas, years)
    dry_runoff_m3 += bare_snowmelt_source_m3
    on_ice = new_glacier_depth >= GLACIER_VISIBLE_DEPTH_M
    ice_water_targets, ice_water_head = _glacier_water_targets(
        elevation, ice.thickness, new_glacier_depth, ice.warm_based,
        neighbor_idx, flow_target, is_ocean, points,
    )
    meltwater_source_m3 = _route_glacier_water_to_margin(
        ice_release_source_m3 + ice_rain_m3, on_ice, ice_water_targets, ice_water_head,
    )
    # External sources must reach their natural leaf sinks before the prognostic solve. A
    # previously full lake can redirect its sink along the outlet edge in `flow_target`; make
    # each hierarchy leaf sink terminal for this source pass so persisted spill state cannot
    # route this step's entire supply past its lake (#588).
    source_targets = flow_target.copy()
    leaf_sinks = np.asarray(
        [
            leaf.sink_node_idx for leaf in lakes.iter_all_lakes(forest)
            if not leaf.children and not leaf.drains_at_floor
        ],
        dtype=np.int64,
    )
    leaf_sinks = leaf_sinks[(leaf_sinks >= 0) & (leaf_sinks < n)]
    source_targets[leaf_sinks] = -1
    routed_sources = _route_external_water_sources(
        lake_elevation, is_ocean, source_targets, dry_runoff_m3, wet_precip_m3, meltwater_source_m3,
        dry_transit_loss, transit_loss,
    )
    wet_through, wet_settled = routed_sources["wet_precip"]
    # The steady through-flow above sets each reach's travel time; the delivered water then
    # comes from the river reservoirs, so a change in `river_water_m` is booked (RFC 0016, #725).
    runoff_q_m3_s = (
        routed_sources["dry_runoff"][0] + routed_sources["meltwater"][0]
    ) / SECONDS_PER_YEAR
    # A zero-length call (the terrain bootstrap) has no interval to integrate: it reports the
    # steady rates through a nominal year and leaves river state alone.
    has_interval = years > 0.0
    interval_years = years if has_interval else 1.0
    river_reach = (
        ~is_ocean & (prev_lake_water_m <= LAKE_MIN_VISIBLE_DEPTH_M) & (source_targets >= 0)
        & (areas > 0.0) & has_interval
    )
    prior_river_storage_m3 = prev_river_water_m * areas * has_interval
    # A save with no river state starts from its own saved routed flow (RFC 0016). That flow
    # already includes exported overflow, so only this first pass initializes.
    initial_q_m3_s = None
    if has_interval and not np.any(prior_river_storage_m3 > 0.0):
        saved_q = getattr(world.hydrology_cache, "discharge_m3_s", None)
        initial_q_m3_s = saved_q if saved_q is not None and len(saved_q) == n else runoff_q_m3_s
    river_route = route_river_reservoirs(
        points, lake_elevation, is_ocean, source_targets, river_reach, dry_runoff_m3, meltwater_source_m3,
        prior_river_storage_m3, runoff_q_m3_s, interval_years, dry_transit_loss, transit_loss,
        initial_discharge_m3_s=initial_q_m3_s,
    )
    dry_settled = river_route.settled_runoff_m3 / interval_years
    melt_settled = river_route.settled_meltwater_m3 / interval_years
    river_storage_settled = river_route.settled_prior_storage_m3 / interval_years
    external_supply = wet_settled + dry_settled + melt_settled + river_storage_settled
    # Identify terminal land sinks independently of the solver's consumption ledger (#731).
    # Missing supply at an owned cell must remain visible as a residual.
    lake_owned = np.zeros(n, dtype=bool)
    for body in lakes.governing_bodies(forest, lake_elevation, lake_opening_column, hypsometry):
        lake_owned[body.members] = True
    glacier_meltwater_ledger = None
    bare_snowmelt_ledger = None
    if has_interval:
        glacier_meltwater_ledger = _meltwater_source_ledger(
            meltwater_source_m3, transit_loss, points, lake_elevation, is_ocean, source_targets,
            river_reach, runoff_q_m3_s, interval_years, lake_owned,
            ocean_source_m3_per_yr=float(meltwater_source_m3[is_ocean].sum()),
            input_m3_per_yr=float((ice_release_source_m3 + ice_rain_m3).sum()),
        )
        bare_snowmelt_ledger = _meltwater_source_ledger(
            bare_snowmelt_source_m3, dry_transit_loss, points, lake_elevation, is_ocean, source_targets,
            river_reach, runoff_q_m3_s, interval_years, lake_owned,
        )

    lake_climate = lakes.LakeClimate(
        inflow_m3_per_yr=external_supply,
        evaporation_m_per_yr=lake_open_evaporation_m_per_yr,
        sublimation_m_per_yr=lake_sublimation_m_per_yr,
        external_supply_m3_per_yr=external_supply,
        wet_precip_m3_per_yr=wet_settled,
        dry_runoff_m3_per_yr=dry_settled,
        meltwater_m3_per_yr=melt_settled,
        river_storage_m3_per_yr=river_storage_settled,
    )
    # D2(c) keeps lake ice as a separate water-equivalent reservoir, but a lake's level, losses
    # and spill depend on liquid and ice together. The solve integrates that whole column, and
    # `advance_lake_ice` then splits what is left between ice and liquid (#757). Ice on a cell
    # the solve empties goes with its water.
    lake_stop_mode = getattr(world, "lake_stop_mode", "resolve")
    lake_result = lakes.solve_lakes_prognostic(
        forest, lake_elevation, lake_opening_column, years, lake_climate, hypsometry,
        substeps=lake_substeps(years, getattr(world, "lake_step_years", None)) if SUBSTEP_LAKES else 1,
        stop_on_settle=lake_stop_mode != "exhaust",
        max_substeps=getattr(world, "lake_max_substeps", None) if lake_stop_mode == "max" else None,
        is_ocean=is_ocean,
        diagnostic_trace=diagnostic_trace,
        displaced_water_targets=source_targets,
    )
    lake_ice_m, lake_depth_after_phase, ice_budget = advance_lake_ice(
        prior_cap, lake_result.lake_depth, areas, lake_temperature_c,
        seasonal_amplitude, 1.0 - ice_free_fraction, years,
        frozen_snow_we_m=frozen_wet_snow_mm * max(years, 0.0) / 1000.0,
        glacier_covered=handoff | ((new_glacier_depth >= GLACIER_VISIBLE_DEPTH_M) & (years > 0.0)),
    )
    handoff = _lake_cap_handoff_mask(
        new_glacier_depth, lake_depth_after_phase, lake_ice_m, is_ocean, dry_precip_mm, bed_frozen_snow_mm,
        temperature_at_nodes, seasonal_amplitude, allow_bare=march_active,
    ) & (years > 0.0)
    lake_to_glacier_m3 += _transfer_lake_cap(lake_ice_m, handoff, new_glacier_depth, ice, areas)
    ice_flow_target = _ice_surface_flow_target(
        elevation + new_glacier_depth, neighbor_idx, new_glacier_depth, ice_flow_target,
    )
    lake_result.lake_depth[:] = lake_depth_after_phase
    flow_target = flow_target.copy()
    flow_target[leaf_sinks] = -1
    spilling_sinks = leaf_sinks[np.isin(leaf_sinks, np.flatnonzero(lake_result.should_spill))]
    flow_target[spilling_sinks] = lake_result.spill_target[spilling_sinks]
    should_spill = lake_result.should_spill
    filled_elevation = lake_result.filled_elevation
    spill_target = lake_result.spill_target
    rim_node_idx = lake_result.rim_node_idx

    # The erosion-only breach surge uses this step's resolved spill bodies and solved lake
    # extent (#506), so a basin that fills and spills within the step erodes its outlet now.
    solved_lake_water_m = lake_result.lake_depth + lake_ice_m
    lake_component_size = _lake_component_sizes(solved_lake_water_m > LAKE_MIN_VISIBLE_DEPTH_M, neighbor_idx)
    lake_breach_source = np.where(should_spill, LAKE_BREACH_EROSION_COEFFICIENT * lake_component_size, 0.0)
    rim_breach_source = np.zeros(n)
    spilling_idx = np.nonzero(should_spill)[0]
    has_rim = (rim_node_idx[spilling_idx] >= 0) & (rim_node_idx[spilling_idx] != spilling_idx)
    np.add.at(rim_breach_source, rim_node_idx[spilling_idx[has_rim]], lake_breach_source[spilling_idx[has_rim]])
    is_rim_breach = rim_breach_source > 0.0
    river_evap_fraction = river_evaporation_fraction(
        temperature_at_nodes, years, is_ocean | should_spill | is_rim_breach
    )
    breach_surge = lake_breach_source + rim_breach_source
    # The legacy erosion forcing reads the dry rain shares directly (they already exclude
    # the lake's wet share, so no second dry scaling), plus ice melt and the breach surge.
    water_source = dry_rain_mm + melt + breach_surge
    flow_accum, water_deposited, breach_surge_accum = route_downstream(
        lake_elevation,
        is_ocean,
        flow_target,
        water_source,
        loss_fraction=river_evap_fraction,
        erosion_only_source_amount=breach_surge,
    )

    # Only volume that actually escaped a lake enters downstream discharge. Internal
    # hierarchy transfers were already credited to their receiving basin by the solver.
    overflow_source = lake_result.overflow_m3 / max(years, 1e-30)
    steady_overflow_through, _ = route_downstream(
        lake_elevation, is_ocean, flow_target, overflow_source, loss_fraction=transit_loss
    )
    # The steady sources the #867 river march re-routes on its cut terrain (see
    # HydrologyFields.river_source_m3_per_yr); the march reads them off the cache below.
    march_source_m3_per_yr = dry_runoff_m3 + meltwater_source_m3 + overflow_source
    # Exported overflow is river water too, so an outlet river holds its share of `V = Q tau`.
    # It is a separate reservoir pass because lake supply had to be settled before the lake
    # solve produced it; the reservoir law is linear in inflow, so the two passes add.
    overflow_q_m3_s = steady_overflow_through / SECONDS_PER_YEAR
    overflow_route = route_river_reservoirs(
        points, lake_elevation, is_ocean, flow_target, river_reach, np.zeros(n), overflow_source,
        np.zeros(n), runoff_q_m3_s + overflow_q_m3_s, interval_years, transit_loss, transit_loss,
    )
    stranded_m3, stranded_node = _deliver_unowned_river_overflow_to_ocean(overflow_route, is_ocean)
    _warn_if_stranded_overflow(stranded_m3, stranded_node)
    overflow_settled = overflow_route.settled_m3 / interval_years
    overflow_settled[is_ocean] += overflow_source[is_ocean]
    # Keep the solver's residual: it closes the lake-system balance before exported overflow
    # incurs downstream transit loss. `overflow_to_ocean_m3` below reports the routed amount
    # after that loss, so it is intentionally not a term in this pre-routing residual.
    ledger = lake_result.ledger
    liquid_storage_change_m3 = float(np.dot(lake_result.lake_depth - prev_lake_depth, areas))
    phase_ledger = lakes.LakeStepLedger(
        external_supply_m3=ledger.external_supply_m3,
        evaporation_m3=ledger.evaporation_m3,
        overflow_to_ocean_m3=(
            float(overflow_settled[is_ocean].sum() * years) + overflow_route.ledger.unlocated_ocean_export_m3
        ),
        overflow_out_m3=ledger.overflow_out_m3,
        storage_change_m3=liquid_storage_change_m3,
        internal_transfer_m3=ledger.internal_transfer_m3,
        residual_m3=0.0,
        wet_precip_m3=ledger.wet_precip_m3,
        dry_runoff_m3=ledger.dry_runoff_m3,
        meltwater_m3=ledger.meltwater_m3,
        river_storage_m3=ledger.river_storage_m3,
        sublimation_m3=ledger.sublimation_m3,
        ice_storage_change_m3=float(np.dot(lake_ice_m - prior_lake_ice_m, areas)),
        glacier_transfer_m3=lake_to_glacier_m3,
        cap_snowfall_m3=ice_budget["snowfall_m3"],
        freezing_m3=ice_budget["freezing_m3"],
        melting_m3=ice_budget["melting_m3"],
    )
    # Close the liquid and ice sub-budgets separately. Since the ice layer only exchanges its net
    # change, the ice-only residual is zero by construction; the combined residual is the
    # solve's own. Sublimation sits in the liquid budget beside evaporation: the solve charged it
    # against the column, and the ice it takes is replaced by freezing liquid (#757).
    liquid_residual_m3 = (
        phase_ledger.external_supply_m3 - phase_ledger.evaporation_m3 - phase_ledger.sublimation_m3
        - phase_ledger.overflow_out_m3 - phase_ledger.storage_change_m3
        - phase_ledger.freezing_m3 + phase_ledger.melting_m3 - phase_ledger.cap_snowfall_m3
    )
    ice_residual_m3 = (
        phase_ledger.freezing_m3 - phase_ledger.melting_m3 + phase_ledger.cap_snowfall_m3
        - phase_ledger.glacier_transfer_m3 - phase_ledger.ice_storage_change_m3
    )
    lake_water_ledger = replace(phase_ledger, residual_m3=liquid_residual_m3 + ice_residual_m3)
    through_m3 = (river_route.routed_m3 + overflow_route.routed_m3) / interval_years + wet_through
    settled_m3 = river_route.settled_m3 / interval_years + wet_settled + overflow_settled
    settled_m3 += np.where(is_ocean, meltwater_source_m3, 0.0)
    river_water_m = (
        np.divide(river_route.storage_m3 + overflow_route.storage_m3, areas, out=np.zeros(n), where=areas > 0.0)
        if has_interval else prev_river_water_m
    )
    river_ledger = _merge_river_passes(river_route, overflow_route)
    land = ~is_ocean
    rain_m3 = (
        float((wet_precip_m3 + dry_runoff_m3 - bare_snowmelt_source_m3 + dry_et_m3)[land].sum())
        + float(ice_rain_m3.sum())
    ) * interval_years
    meltwater_m3 = (
        float(meltwater_m3_per_yr(melt, areas, years)[land].sum())
        + float(ice_release_source_m3[is_ocean].sum())
    ) * interval_years
    dry_et_total_m3 = float(dry_et_m3[land].sum()) * interval_years
    ocean_export_m3 = (
        river_route.ledger.ocean_export_m3 + phase_ledger.overflow_to_ocean_m3
        + float(wet_settled[is_ocean].sum()) * interval_years
        + float(meltwater_source_m3[is_ocean].sum()) * interval_years
    )
    land_water_ledger = None if not has_interval else LandWaterLedger(
        rain_m3=rain_m3,
        meltwater_m3=meltwater_m3,
        dry_et_m3=dry_et_total_m3,
        river_evaporation_m3=river_ledger.evaporation_m3,
        lake_evaporation_m3=phase_ledger.evaporation_m3,
        lake_sublimation_m3=phase_ledger.sublimation_m3,
        ocean_export_m3=ocean_export_m3,
        river_storage_change_m3=river_ledger.final_storage_m3 - river_ledger.initial_storage_m3,
        lake_liquid_change_m3=phase_ledger.storage_change_m3,
        lake_ice_change_m3=phase_ledger.ice_storage_change_m3,
        stranded_overflow_m3=overflow_route.ledger.land_settlement_m3,
        land_sink_settlement_m3=float(external_supply[land & ~lake_owned].sum()) * interval_years,
        lake_to_glacier_m3=lake_to_glacier_m3,
    )
    glacier_water_ledger = None if not has_interval else ice_sheet.update_glacier_water_account(
        world.glacier_water_account_m3, ice.ledger, ice.frozen_precipitation
    )
    through_m3[leaf_sinks] = 0.0

    # is_river isn't known yet -- it needs this step's *final* lake_depth (below) to exclude
    # flooded nodes, so fields is built with a placeholder here and finished after.
    fields = HydrologyFields(
        points, elevation, is_ocean, neighbor_idx, flow_target, flow_accum, water_deposited, filled_elevation, spill_target,
        np.zeros(n, dtype=bool), prev_lake_depth, new_glacier_depth, plates_in_order, ice_flow_target=ice_flow_target,
        lake_ice_m=lake_ice_m,
        perennial_lake_ice=(ice_free_fraction == 0.0) & (lake_ice_m > 0.0),
        lake_solve_trace=lake_result.trace,
        lake_trace_node_ids=trace_node_ids,
        channel_width=prev_channel_width,
        breach_notch_m=breach.notch_m if breach is not None else np.zeros(0),
        ice=ice,
        should_spill=should_spill,
        river_water_m=river_water_m,
        river_water_ledger=river_ledger,
        land_water_ledger=land_water_ledger,
        glacier_water_ledger=glacier_water_ledger,
        glacier_meltwater_ledger=glacier_meltwater_ledger,
        bare_snowmelt_ledger=bare_snowmelt_ledger,
        warm_thick_surface_melt_m3=(
            float(meltwater_m3_per_yr(ice.surface_melt_depth_m, areas, years)[
                on_ice & ice.warm_based & (ice.thickness > 1000.0) & np.isfinite(ice_water_head)
            ].sum()) * interval_years if has_interval else None
        ),
        glacier_drainage=(
            _glacier_drainage_diagnostics(
                ice_release_source_m3 + ice_rain_m3, on_ice, ice.warm_based, elevation,
                ice.thickness, neighbor_idx, ice_water_targets, ice_water_head, interval_years,
            ) if has_interval else None
        ),
        river_water_inflow_m3=river_route.inflow_m3 + overflow_route.inflow_m3,
        river_water_outflow_m3=river_route.outflow_m3 + overflow_route.outflow_m3,
        river_water_routed_m3=river_route.routed_m3 + overflow_route.routed_m3,
        river_water_evaporation_m3=river_route.evaporation_m3 + overflow_route.evaporation_m3,
        river_water_residual_m3=river_route.reach_residual_m3 + overflow_route.reach_residual_m3,
        river_water_initial_m3=river_route.initial_storage_m3,
    )
    # Ocean targets hold land-to-ocean flux in `settled_m3`, since ocean nodes are sinks rather
    # than members of the river routing graph. Expose mouth discharge there for shelf geology;
    # river networks themselves still report their last land node.
    fields.discharge_m3_s = np.where(is_ocean, settled_m3, through_m3) / SECONDS_PER_YEAR
    fields.river_source_m3_per_yr = march_source_m3_per_yr
    fields.river_transit_loss = transit_loss
    fields.breach_water_balance = breach_water
    fields.breach_carve_rate = breach_carve_rate
    fields.breach_surge = breach_surge
    fields.breach_surge_accum = breach_surge_accum
    fields.lake_external_supply_m3_per_yr = external_supply
    fields.lake_external_wet_precip_m3_per_yr = wet_settled
    fields.lake_external_dry_runoff_m3_per_yr = dry_settled
    fields.lake_external_meltwater_m3_per_yr = melt_settled
    fields.lake_external_river_storage_m3_per_yr = river_storage_settled
    fields.lake_water_ledger = lake_water_ledger
    fields.lake_depth = lake_result.lake_depth
    fields.lake_ice_m = lake_ice_m
    fields.silt_deposited = lake_result.silt_deposited
    fields.is_sea = lake_result.lake_is_sea
    fields.lake_events = lake_result.events
    fields.lake_forest = forest
    fields.hypsometry = hypsometry
    # Record only (erosion.py folds `silt_deposited` into real `elevation` and caps the
    # persisted silt_depth at the mobile cover holding it).
    fields.silt_depth = prev_silt_depth + fields.silt_deposited

    # A lake, however wide it's flooded, is never itself "a river" -- excluding it (not just
    # its own former sink node, every flooded node) is what makes a river actually end at a
    # lake's shore instead of its classification jumping straight across to whatever's on
    # the far side of the water.
    land = ~is_ocean
    is_lake = (fields.lake_depth + fields.lake_ice_m > LAKE_MIN_VISIBLE_DEPTH_M) & (new_glacier_depth < GLACIER_VISIBLE_DEPTH_M)
    is_river = np.zeros(n, dtype=bool)
    if np.any(land) and np.any(fields.discharge_m3_s[land] > 0):
        threshold = np.percentile(fields.discharge_m3_s[land], RIVER_FLOW_PERCENTILE)
        is_river = land & (fields.discharge_m3_s > 0) & (fields.discharge_m3_s >= threshold) & ~is_lake

    # Rivers commonly begin right where a glacier's meltwater first emerges from the ice --
    # a fresh headwater has, by definition, no upstream tributaries yet, so it can easily fail
    # to clear the ordinary discharge threshold above on its own even though it's a
    # perfectly real river source. A land node not itself under visible ice but with at least
    # one neighbor that is (GLACIER_VISIBLE_DEPTH_M, the same "real ice, not just a trace"
    # threshold rendering already uses) sits right at a glacier's edge; if it's actually
    # carrying real outflow this step (`discharge_m3_s > 0`, i.e. meltwater genuinely reached here),
    # it's marked is_river directly, giving that stream a visible source at the ice margin
    # instead of only appearing once downstream tributaries happen to push it over the
    # percentile cut.
    has_glacier_neighbor = np.any(new_glacier_depth[neighbor_idx] >= GLACIER_VISIBLE_DEPTH_M, axis=1)
    is_glacial_source = land & ~is_lake & (new_glacier_depth < GLACIER_VISIBLE_DEPTH_M) & has_glacier_neighbor & (fields.discharge_m3_s > 0)
    fields.is_river = _extend_river_mask_downstream(
        is_river | is_glacial_source,
        fields.flow_target,
        fields.discharge_m3_s,
        fields.is_ocean,
        is_lake,
    )
    return fields


@dataclass
class RiverInfo:
    """One connected drainage network within `HydrologyFields.is_river` -- the River
    Inspector's unit of selection. There's no such grouping concept anywhere else in this
    module; `is_river` is otherwise just a flat per-node boolean. `member_idx` indexes back
    into the *same* HydrologyFields arrays (points/elevation/discharge_m3_s/flow_target/...) this
    was built from, so a caller (main.py) resolves geometry/segments straight from those
    rather than this dataclass duplicating them."""

    member_idx: np.ndarray  # (M,) indices into the source HydrologyFields arrays
    mouth_idx: int  # index into the same arrays -- the network's downstream mouth member
    mouth_type: str  # "ocean" | "lake" | "other" (a dry interior sink)
    flow_rate: float  # physical discharge_m3_s at the mouth
    speed: float  # compute_river_speed at the mouth
    num_tributaries: int  # separate headwater branches feeding this network, see group_rivers
    length_m: float | None = None  # summed physical length; None only for legacy fixtures


def _spill_hops(fields: HydrologyFields, sources: np.ndarray) -> np.ndarray:
    """Which of `sources`' flow edges are spill hops: a spilling node routed to a node that
    isn't its k-NN neighbour. A cache pickled before `should_spill` was stored falls back to
    `flow_target == spill_target`, which misses only the united-lake pooling hops."""
    targets = fields.flow_target[sources]
    spilling = fields.should_spill
    if spilling is None or len(spilling) != len(fields.flow_target):
        # Only `sources`: the River Inspector calls this once per river.
        hop = (targets >= 0) & (targets == fields.spill_target[sources])
    else:
        hop = (targets >= 0) & spilling[sources]
    hop_sources, hop_targets = sources[hop], targets[hop]
    neighbour = (fields.neighbor_idx[hop_sources] == hop_targets[:, None]).any(axis=1)
    neighbour |= (fields.neighbor_idx[hop_targets] == hop_sources[:, None]).any(axis=1)
    hop[hop] = ~neighbour
    return hop


# A backstop on how many nodes one spill-path search may settle before it falls back to the
# straight segment (`_spill_path`); the climb ceiling usually stops a failing search sooner.
SPILL_PATH_MAX_NODES = 50_000


@dataclass
class _SpillPathCache:
    """Each river spill hop's drawn segments, worked out once per HydrologyFields (#520): the
    map, `group_rivers`, the River Inspector and the Lake Inspector all ask for the same hops,
    several times per request. `HydrologyFields.__getstate__` leaves it out of saves, so a save
    never carries paths from older drawing rules."""

    adjacency: tuple[np.ndarray, np.ndarray]
    # source -> (from_idx, to_idx, crosses_lake)
    paths: dict[int, tuple[np.ndarray, np.ndarray, bool]] = field(default_factory=dict)


def _drawn_spill_path(fields: HydrologyFields, adjacency: tuple[np.ndarray, np.ndarray], source: int) -> tuple[np.ndarray, np.ndarray, bool]:
    """One hop's drawn segments and whether it crosses a lake, see `flow_segments`."""
    target = int(fields.flow_target[source])
    path = np.array(_spill_path(fields, adjacency, source, target) or [source, target], dtype=np.int64)
    start, end = path[:-1], path[1:]
    wet = fields.lake_depth[path] > LAKE_MIN_VISIBLE_DEPTH_M
    # Every edge up to the first one under visible water.
    dry = np.logical_and.accumulate(~(wet[:-1] & wet[1:]))
    return start[dry], end[dry], not np.all(dry)


def _spill_path_cache(fields: HydrologyFields, hop_sources: list[int]) -> _SpillPathCache:
    """The fields' cache, with `hop_sources` filled in. The first call also fills in every
    river node's hop, so later callers asking about any river find it there."""
    cache = fields.__dict__.get("_spill_path_cache")
    if cache is None:
        cache = _SpillPathCache(_undirected_neighbours(fields.neighbor_idx))
        river_idx = np.flatnonzero(fields.is_river)
        hop_sources = hop_sources + river_idx[_spill_hops(fields, river_idx)].tolist()
        fields.__dict__["_spill_path_cache"] = cache
    for source in hop_sources:
        if source not in cache.paths:
            cache.paths[source] = _drawn_spill_path(fields, cache.adjacency, source)
    return cache


def _undirected_neighbours(neighbor_idx: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """`(indptr, indices)` of the k-NN graph with every edge in both directions. k-NN is
    directed, and a lake's rim edge is taken from either end (`lakes.build_lake_hierarchy`), so
    the way back over a rim, or from the sea up to its shore, may exist only as a reverse edge."""
    n, k = neighbor_idx.shape
    rows = np.repeat(np.arange(n), k)
    cols = neighbor_idx.ravel()
    graph = coo_matrix((np.ones(2 * n * k, dtype=np.int8), (np.concatenate([rows, cols]), np.concatenate([cols, rows]))), shape=(n, n)).tocsr()
    # scipy stores int32 indices when they fit; widened once here, the cached adjacency
    # passes to `spill_path_rs` without a copy per spill hop (#1043).
    return graph.indptr.astype(np.int64), graph.indices.astype(np.int64)


def _spill_path_ceiling(fields: HydrologyFields, source: int) -> float:
    """The highest a spill path from `source` can need to climb: its routed spill level
    (`filled_elevation`) plus the deepest breach notch, since a notched passage
    (`breaching.interface_pass_elevation`) routes the spill below the rim's raw elevation."""
    filled = float(fields.filled_elevation[source]) if len(fields.filled_elevation) == len(fields.elevation) else np.inf
    return filled + breaching.BREACH_MAX_NOTCH_M if np.isfinite(filled) else np.inf


def _spill_pass_level(indptr, indices, elevation, is_ocean, source, target, ceiling, max_nodes):
    """`_spill_path`'s minimax search fallback: the lowest pass between `source` and
    `target`, or inf if the search gives up."""
    n = len(elevation)
    best = np.full(n, np.inf)
    best[source] = elevation[source]
    heap = [(elevation[source], np.int64(source))]
    level = np.inf
    found = False
    explored = 0
    while len(heap) > 0:
        pass_m, node = heapq.heappop(heap)
        if node == target:
            level = pass_m
            found = True
            break
        if pass_m > best[node]:
            continue
        # The heap pops passes in rising order, so nothing left can come in under the ceiling.
        explored += 1
        if pass_m > ceiling or explored > max_nodes:
            break
        for j in range(indptr[node], indptr[node + 1]):
            nxt = np.int64(indices[j])
            if is_ocean[nxt] and nxt != target:
                continue
            candidate = max(pass_m, elevation[nxt])
            if candidate < best[nxt]:
                best[nxt] = candidate
                heapq.heappush(heap, (candidate, nxt))
    return level if found else np.inf


def _fewest_hops_path(indptr, indices, elevation, is_ocean, source, target, level):
    """`_spill_path`'s breadth-first search fallback: the fewest-hop path from `source` to
    `target` through nodes no higher than `level`."""
    n = len(elevation)
    came_from = np.full(n, -2, dtype=np.int64)
    came_from[source] = -1
    queue = np.empty(n, dtype=np.int64)
    queue[0] = source
    head, tail = 0, 1
    while head < tail and came_from[target] == -2:
        node = queue[head]
        head += 1
        for j in range(indptr[node], indptr[node + 1]):
            nxt = np.int64(indices[j])
            if came_from[nxt] == -2 and (nxt == target or not is_ocean[nxt]) and elevation[nxt] <= level:
                came_from[nxt] = node
                queue[tail] = nxt
                tail += 1
    length = 1
    node = target
    while came_from[node] >= 0:
        node = came_from[node]
        length += 1
    path = np.empty(length, dtype=np.int64)
    node = target
    for i in range(length - 1, -1, -1):
        path[i] = node
        node = came_from[node]
    return path


# The reference implementations as defined, so a test that monkeypatches either one also
# routes `_spill_path` through it rather than through the native kernel.
_REFERENCE_SPILL_PASS_LEVEL = _spill_pass_level
_REFERENCE_FEWEST_HOPS_PATH = _fewest_hops_path


def _spill_path_can_use_rust() -> bool:
    """True when the native spill-path kernel is loaded and neither reference search is
    monkeypatched."""
    return (
        _spill_path_rust.RUST_AVAILABLE
        and _spill_pass_level is _REFERENCE_SPILL_PASS_LEVEL
        and _fewest_hops_path is _REFERENCE_FEWEST_HOPS_PATH
    )


def _spill_path(fields: HydrologyFields, adjacency: tuple[np.ndarray, np.ndarray], source: int, target: int) -> list[int]:
    """The nodes a spill from `source` to `target` crosses over `adjacency`'s neighbour edges:
    the fewest hops among paths that never rise above the lowest pass between them (found
    first, by a minimax search), so the path runs across the basin floor and out over its rim.
    Ocean nodes other than `target` are excluded.

    Empty if `target` isn't reachable without climbing past `_spill_path_ceiling`, or within
    SPILL_PATH_MAX_NODES: an unreachable target would otherwise search every land node."""
    indptr, indices = adjacency
    elevation = np.asarray(fields.elevation, dtype=np.float64)
    is_ocean = np.asarray(fields.is_ocean, dtype=np.bool_)
    ceiling = float(_spill_path_ceiling(fields, source))
    if _spill_path_can_use_rust():
        return _spill_path_rust.spill_path(
            indptr, indices, elevation, is_ocean, source, target, ceiling, SPILL_PATH_MAX_NODES
        )
    level = _spill_pass_level(
        indptr, indices, elevation, is_ocean, source, target, ceiling, SPILL_PATH_MAX_NODES
    )
    if not np.isfinite(level):
        return []
    return _fewest_hops_path(indptr, indices, elevation, is_ocean, source, target, level).tolist()


def flow_segments(fields: HydrologyFields, sources: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """The river line segments drawn for the flow edges leaving `sources`, for the map and the
    River Inspector alike. An ordinary edge is one segment to `flow_target`. A spill hop
    (`_spill_hops`) can span a whole lake (#520: a 1,669 km edge drawn across an inland sea),
    so it's drawn along its spill path (`_spill_path`) instead. A path that reaches visible
    lake water is drawn only up to it: the river ends at the lake, and the outflow is its own
    network beyond the rim. Routing and discharge are unchanged; only the drawn geometry is.

    Returns `(from_idx, to_idx, owner, crosses_lake)`: one entry per segment, `owner` being the
    position in `sources` whose edge it draws, and per source, whether its edge crosses visible
    lake water, which `group_rivers` treats as the river's end. A hop with no spill path at all
    keeps its straight segment rather than ending the river."""
    sources = np.asarray(sources, dtype=np.int64)
    targets = fields.flow_target[sources]
    hop = _spill_hops(fields, sources)
    plain = np.flatnonzero((targets >= 0) & ~hop)
    from_parts, to_parts, owner_parts = [sources[plain]], [targets[plain]], [plain]
    crosses_lake = np.zeros(len(sources), dtype=bool)
    hop_positions = np.flatnonzero(hop).tolist()
    if hop_positions:
        cache = _spill_path_cache(fields, sources[hop_positions].tolist())
        for position in hop_positions:
            start, end, crosses_lake[position] = cache.paths[int(sources[position])]
            from_parts.append(start)
            to_parts.append(end)
            owner_parts.append(np.full(len(start), position, dtype=np.int64))
    return np.concatenate(from_parts), np.concatenate(to_parts), np.concatenate(owner_parts), crosses_lake


def group_rivers(fields: HydrologyFields) -> list[RiverInfo]:
    """Groups the flat `is_river` node mask into distinct connected drainage networks, via
    union-find over `flow_target` edges restricted to nodes that are `is_river` on *both*
    ends. Since river selection uses a percentile of physical discharge, joining neighboring
    selected nodes preserves the current flow topology without using the legacy accumulated
    rainfall field.

    A network's **mouth** is its downstream-most member. Its `flow_target` chain determines
    whether it empties into open ocean, a lake (excluded from `is_river` by the `~is_lake`
    term below), or a true dead-end sink. A cycle in a hand-built fixture falls back to the
    member with greatest physical discharge.

    **mouth_type** reads `lake_depth`/`is_ocean` off the chain starting at
    *`flow_target[mouth_idx]`* -- the node(s) the mouth actually empties into -- not off the
    mouth itself: `is_river` above always excludes lake nodes (`~is_lake`), so the mouth of a
    real river can never itself carry standing water, and checking the mouth's own
    (structurally always-dry) lake_depth here made `"lake"` effectively unreachable and
    silently mislabeled every river that actually ends at a lake as `"ocean"` instead (any real
    flow_target at all, lake or open sea, used to read as `"ocean"` outright -- confirmed
    directly: a hand-built fixture modeling a river ending at a lake only ever passed because it
    fabricated `is_river=True` on the flooded node itself, a state real `compute_hydrology`
    output can never produce). The chain walks *past* `flow_target[mouth_idx]` rather than
    stopping there because a wide, gently-sloped basin floor routinely crosses several more dry
    hops of real (currently-above-the-shoreline) catchment before actually reaching standing
    water -- stopping at one hop mislabeled a river ending in an almost-full lake as `"other"`
    (confirmed directly against a real save: a 636-node basin sitting at ~96% of its own rim,
    with only its lowest couple of nodes actually underwater, so the immediate mouth_target read
    as neither ocean nor lake even though the same chain reached real lake water two hops
    later). `"other"` is reserved for what it's meant to mean -- a genuine, still-unresolved dry
    interior sink (the chain runs out at `flow_target == -1` without ever crossing `is_ocean` or
    `LAKE_MIN_VISIBLE_DEPTH_M`, not yet spilling) -- whose storage the prognostic lake solver
    integrates every step regardless of this classification; once that basin's own
    water crosses `LAKE_MIN_VISIBLE_DEPTH_M` anywhere along the chain this same river correctly
    flips to `"lake"` on its own, no separate fix needed there.

    A spill hop that crosses visible lake water (`flow_segments`) is the one edge between river
    nodes that doesn't join them: the upstream network ends there with `mouth_type` `"lake"`,
    and the outflow is a separate network starting beyond the rim (#520). `length_m` sums the
    drawn segments, so a hop counts its spill path, not the straight line.

    **num_tributaries** (an original definition, with no existing precedent in this codebase
    to follow): counts each member's in-network in-degree (how many *other* members flow
    directly into it); a member with in-degree 0 is a headwater -- a separate source stream
    with nothing upstream of it in this network. A single unbranched channel has exactly one
    headwater (itself) and therefore zero tributaries; each additional headwater is one more
    distinct stream that joins the network somewhere along its course, so
    `num_tributaries = headwater_count - 1`."""
    river_idx = np.nonzero(fields.is_river)[0]
    if len(river_idx) == 0:
        return []

    river_list = river_idx.tolist()
    river_set = set(river_list)
    flow_target_list = fields.flow_target.tolist()

    seg_from, seg_to, seg_owner, crosses_lake = flow_segments(fields, river_idx)
    # A spill across visible lake water ends the river at the lake, as a river meeting a lake's
    # shore does; the outflow is its own network from the outlet on (#520).
    ends_at_lake = set(river_idx[crosses_lake].tolist())

    parent = {i: i for i in river_list}

    def find(x: int) -> int:
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:
            parent[x], x = root, parent[x]
        return root

    for i in river_list:
        target = flow_target_list[i]
        if target in river_set and i not in ends_at_lake:
            ra, rb = find(i), find(target)
            if ra != rb:
                parent[ra] = rb

    groups: dict[int, list[int]] = {}
    for i in river_list:
        groups.setdefault(find(i), []).append(i)

    slope_to_target = _slope_to_flow_target(fields.points, fields.elevation, fields.flow_target)
    edge_length_m = np.zeros(len(fields.points), dtype=float)
    np.add.at(
        edge_length_m,
        river_idx[seg_owner],
        geometry.angular_distance(fields.points[seg_from], fields.points[seg_to]) * PLANET_RADIUS_KM * 1000.0,
    )
    discharge_m3_s = fields.discharge_m3_s
    if discharge_m3_s is None or len(discharge_m3_s) != len(fields.flow_accum):
        # Hand-built fixtures and pre-step-1 caches have only the old stacked-mm/yr quantity.
        # Loaded saves with that cache are invalidated by main.load_world before reaching this
        # fallback; it keeps internal callers with legacy fixtures working.
        discharge_m3_s = flow_accum_mm_yr_to_discharge_m3_s(fields.flow_accum)

    rivers: list[RiverInfo] = []
    for members in groups.values():
        member_idx = np.array(members, dtype=np.int64)
        member_set = set(members)
        terminal_members = [member for member in members if flow_target_list[member] not in member_set or member in ends_at_lake]
        mouth_candidates = terminal_members or members
        # A cycle in a hand-built fixture has no terminal; use its greatest-discharge member.
        mouth_idx = max(mouth_candidates, key=lambda member: discharge_m3_s[member])

        # See this function's own docstring for why this reads the *target*'s state, not the
        # (structurally always-dry) mouth's own -- and why it walks the chain past that first
        # hop rather than stopping there. A wide, gently-sloped basin floor routinely crosses
        # several more dry hops (real, currently-above-the-shoreline catchment, not a bug -- see
        # lakes.py's own "members include dry higher ground" docstring) before actually reaching
        # standing water, so checking only mouth_target's own lake_depth mislabeled a river
        # ending in an almost-full lake as "other" (confirmed directly against a real save: a
        # 636-node basin sitting at ~96% of its own rim, with only its lowest couple of nodes
        # actually underwater -- mouth_target was still dry basin floor, but the same chain
        # reached real lake water two hops later). `visited` guards this since it walks live
        # per-step state rather than trusting the usual downhill-monotonic invariant to
        # terminate.
        mouth_type = "lake" if mouth_idx in ends_at_lake else "other"
        node = -1 if mouth_idx in ends_at_lake else int(fields.flow_target[mouth_idx])
        visited: set[int] = set()
        while node >= 0 and node not in visited:
            if fields.is_ocean[node]:
                mouth_type = "ocean"
                break
            if fields.lake_depth[node] > LAKE_MIN_VISIBLE_DEPTH_M:
                mouth_type = "lake"
                break
            visited.add(node)
            node = int(fields.flow_target[node])

        in_degree = {m: 0 for m in members}
        for m in members:
            t = flow_target_list[m]
            if t in member_set and m not in ends_at_lake:
                in_degree[t] += 1
        headwater_count = sum(1 for m in members if in_degree[m] == 0)

        length_m = float(np.sum(edge_length_m[member_idx]))

        rivers.append(
            RiverInfo(
                member_idx=member_idx,
                mouth_idx=mouth_idx,
                mouth_type=mouth_type,
                flow_rate=float(discharge_m3_s[mouth_idx]),
                speed=float(compute_river_speed(slope_to_target[mouth_idx], discharge_m3_s[mouth_idx])),
                num_tributaries=max(0, headwater_count - 1),
                length_m=length_m,
            )
        )
    return rivers


def river_at(fields: HydrologyFields, rivers: list[RiverInfo], query_xyz: np.ndarray) -> int | None:
    """Nearest-river-node lookup across every network's own member points -- the River
    Inspector's click hit-test, mirroring plates.nearest_plate_id. Returns an index into
    `rivers` (not a persistent id: rivers are regrouped fresh from the current
    hydrology_cache on every request, see main.py), or None if there are no rivers this
    step."""
    if not rivers:
        return None
    all_idx = np.concatenate([r.member_idx for r in rivers])
    owner = np.concatenate([np.full(len(r.member_idx), i, dtype=np.int64) for i, r in enumerate(rivers)])
    tree = SpatialIndex(fields.points[all_idx])
    _, nearest = tree.query(query_xyz.reshape(1, 3), k=1)
    return int(owner[int(nearest[0])])
