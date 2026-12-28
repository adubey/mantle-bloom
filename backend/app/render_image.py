"""Server-side rasterization for `GET /world/render`: bakes a requested "kind of map"
(elevation fill, plate-boundary/pole/velocity overlay, or raw per-plate node dots) directly
into a PNG at the client's requested resolution, rather than shipping the underlying
projected coordinates as JSON and letting the frontend draw them onto a `<canvas>` (the old
design -- see git history / docs/api-reference.md for what that wire format used to look
like). This module is a close port of what `frontend/src/MapCanvas.tsx` used to compute
client-side: same transform, same per-view drawing rules, just onto a Pillow image instead
of a 2D canvas context.

Moving rendering server-side also lifts a constraint the old JSON format was stuck with: the
render grid used to be deliberately coarsened (see GRID_SPACING_KM below) purely to keep the
wire payload small, since every grid point was serialized as JSON numbers. A PNG's size
depends on how compressible its *pixels* are, not on how many simulation samples went into
it, so there's no payload-size reason to keep the grid coarse -- it's a free-standing
"looks good rendered" choice now, independent of resolution requested.
"""

from __future__ import annotations

import base64
from collections import deque
import concurrent.futures
import copy
import functools
import io
import logging
import os
import threading
import time
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from fractions import Fraction
from typing import Protocol, TypeVar

from . import compute_threads

import av

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from . import _render_rust, climate_status, cratons, flow_arrows, geometry, healpix_grid, lithosphere, mantle, plates, plumes, projections, trace
from .hydroclimate import biomes, climate, coastline, geology, hydrology, ice_sheet, sea_ice, volcanism
from . import node_sampling, planet
from .elevation_lines import DEFAULT_NODE_DENSITY, PLANET_RADIUS_KM, effective_is_continental_from_codes, line_spacing_rad
from .spatial_index import SpatialIndex
from .world import PROGRESS_HEARTBEAT_INTERVAL_S, HeartbeatClock, World, step_world


@dataclass(frozen=True)
class MapRenderRequest:
    """Immutable options needed to prepare one map render."""

    projection: str
    view: str
    width: int
    height: int
    view_rotation: np.ndarray
    show_mountains: bool = False
    show_plains_plateaus: bool = False
    smooth_sea_ice: bool = True
    soft_sea_ice_edge: bool = True

    def __post_init__(self) -> None:
        rotation = np.array(self.view_rotation, dtype=float, copy=True)
        rotation.setflags(write=False)
        object.__setattr__(self, "view_rotation", rotation)


_RenderSnapshot = TypeVar("_RenderSnapshot")


class MapRenderer(Protocol[_RenderSnapshot]):
    """Prepare from live world state, then render only the detached snapshot (#1371)."""

    def prepare(self, world: World, request: MapRenderRequest) -> _RenderSnapshot | None: ...

    def render(self, snapshot: _RenderSnapshot, *, want_rgb: bool = False) -> tuple[bytes | None, np.ndarray | None]: ...


class RustMapRenderer(MapRenderer[_render_rust.RenderSnapshot]):
    """MapRenderer backed by the existing immutable Rust render snapshot."""

    def prepare(self, world: World, request: MapRenderRequest) -> _render_rust.RenderSnapshot | None:
        if not _render_rust.can_render_rust(
            world, request.projection, request.view,
            orig_render_map_png=_ORIG_RENDER_MAP_PNG, current_render_map_png=_render_map_png,
        ):
            return None
        return _render_rust.build_render_snapshot(
            world, request.projection, request.view, request.width, request.height,
            request.view_rotation,
            show_mountains=request.show_mountains,
            show_plains_plateaus=request.show_plains_plateaus,
            smooth_sea_ice=request.smooth_sea_ice,
            soft_sea_ice_edge=request.soft_sea_ice_edge,
            stroke_scale_override=float(_STROKE_SCALE.get()),
        )

    def render(
        self, snapshot: _render_rust.RenderSnapshot, *, want_rgb: bool = False,
    ) -> tuple[bytes | None, np.ndarray | None]:
        return _render_rust.render_snapshot(snapshot, want_png=True, want_rgb=want_rgb)


map_renderer: MapRenderer[_render_rust.RenderSnapshot] = RustMapRenderer()

# Climate views draw from climate.py's own fixed (H, W) grid, not the render grid below --
# see climate.py's module docstring for why. Handled by a separate code path
# (_render_climate_view) rather than threading a third data source through render_png's
# existing elevation/plates machinery. The app shows these fields as overlays on the
# Elevation/Biome/Combined maps instead (map_overlays.py, #1132); the standalone views remain
# for the API, recordings and debugging.
CLIMATE_VIEWS =("temperature", "wind", "oceanCurrents", "humidity", "precipitation")


def view_needs_climate(view: str) -> bool:
    """Whether `view` is drawn from the world's climate (so it needs one): the standalone climate
    views, the biome and combined maps, and the climate overlay layers. Elevation, plates,
    resources, soil, boundaries and plate motion are terrain and plate state."""
    from . import map_overlays  # imports this module, so not at the top

    return view in CLIMATE_VIEWS or view in climate_status.CLIMATE_GUEST_VIEWS or view in map_overlays.CLIMATE_OVERLAY_LAYERS


# Neither "combined" nor "biome" is a CLIMATE_VIEWS member: both render on the fine
# _biome_fields grid (see biome_grid_dimensions, scaled by World.climate_density -- the same
# "Very High" detail the Elevation/Points views get from World.node_density), not on
# climate.py's own coarser simulation grid or the even coarser atmosphere-CFD HEALPix grid the
# CLIMATE_VIEWS renderers resample onto. "combined" leans on biome classification for its
# land coloring; "biome" is that classification shown directly as a legible mosaic. Both are
# dispatched to their own renderers (_render_combined_view / _render_biome_view) in render_png.
# Resources/Soil Quality (see geology.py/volcanism.py) are node-cloud-derived like elevation/
# plates, not climate-grid-derived -- see _resource_fields -- but get their own tuple/dispatch
# branch (_render_resource_view) rather than folding into VIEWS' first group directly, since
# they share a render path with each other (one shared fine-grid resample) but not with
# elevation/plates' own render-grid machinery.
RESOURCE_VIEWS = ("resources", "soilQuality")
# "speckle" is a debug-only diagnostic overlay (see
# docs/debugging/map-views.md#speckle-coastal-dither-overlay
# and _render_speckle_view): a node-cloud view like "platesDetail", not a climate- or
# biome-grid view, so it sits with the plate/elevation group here.
# "geomorph" is also node-cloud-derived, but from last step's erosion breakdown
# (World.erosion_cache) rather than any persistent plate field -- its own dispatch branch
# (_render_geomorph_view), a debug view for the per-step erosion/deposition lumpiness that's
# invisible in every other view (see GitHub issue #123 / docs/debugging/map-views.md).
# "elevReason" is node-cloud-derived from a persistent per-node field
# (the `elev_change_reason` field -- the ELEV_CHANGE_* code for whatever process last moved
# that node's elevation past elevation_lines.ELEV_CHANGE_MIN_DELTA_M), its own dispatch
# branch (_render_elev_reason_view). A categorical debug view built to answer "why is so much
# of this world flat: never uplifted, or actively planed down" (see docs/debugging/map-views.md).
# "overlapAge" is node-cloud-derived from the `overlap_onset_years` field (the year each
# still-overlapping node first went over another plate -- merge_split.update_overlap_tracking),
# its own dispatch branch (_render_overlap_age_view). See docs/debugging/map-views.md.
# "nodeAge" ("Added/Removed Points") composites two independent node-cloud layers: live nodes
# coloured by how recently they were created (the `node_created_years` field) and no-longer-
# live nodes coloured by how recently they were removed (World.removed_points_log, since a
# removed node has no live node to carry a field on). Its own dispatch branch
# (_render_node_age_view). See docs/debugging/map-views.md.
# "craton" is node-cloud-derived from the craton fields (cratons.py): where the cratons are,
# which predate the simulation and which formed during it, and how far each quiet continental
# interior's formation clock has run. Its own dispatch branch (_render_craton_view).
# "plumes" is node-cloud-derived from the plume fields (plumes.py): the heat halo
# (`plume_heat_myr`) ramping ember-to-orange and live head plateau (`plateau_crust_m`)
# tinting green, with live plume positions and head/tail footprints overlaid as rings
# (orange head ring at PLUME_HEAD_RADIUS_KM, blue tail ring at PLUME_TAIL_RADIUS_KM
# fading with tail age). Its own dispatch branch (_render_plumes_view).
DEBUG_VIEWS = ("plates", "platesDetail", "speckle", "geomorph", "elevReason", "overlapAge", "crustType", "nodeAge", "craton", "plumes")
# Elevation, Biome and Elevation & Biome are tessellated-only map views now. Their old
# server-drawn rasterizations remain internal for the public /view maps, lessons and the small
# globe thumbnail, but are no longer requestable as /render or /animate views.
VIEWS = CLIMATE_VIEWS + RESOURCE_VIEWS + DEBUG_VIEWS
# Transparent RGBA layers (not standalone maps, so not in VIEWS -- /world/render accepts them,
# /world/animate doesn't) that the client-drawn "Plates & Faults" view composites under its own
# vector geometry. See _render_overlay_layer.
LAYER_VIEWS = ("cratonLayer", "waterLayer")

BACKGROUND_RGB = (11, 16, 32)  # #0b1020
# Muddier/less saturated than ocean blue (elevation_colors' own deep-water stop) -- a lake
# should read as visibly distinct from the open ocean, not just "more blue."
LAKE_COLOR_RGB = (58, 92, 122)
# A basin large enough to classify sea tier (hydrology.HydrologyFields.is_sea, see
# lakes._classify_tier) draws this instead of LAKE_COLOR_RGB -- more saturated and closer to
# open-ocean blue than the muddy lake color, since it's meant to read as "basically a sea," but
# with a distinct teal cast so it's still legible as its own enclosed body next to true open
# ocean at a glance.
SEA_COLOR_RGB = (42, 128, 140)
# River overlay color (#4dd8e6) -- the color a river's color blend (see
# RIVER_COLOR_BLEND_MIN_FRACTION below) tints toward. See _draw_rivers and _rivers_to_draw:
# every is_river network is a drawing candidate (no top-N-networks cap), gated on an absolute
# "is this even a real, visible channel" floor (RIVER_VISIBLE_MIN_WIDTH_M); elevation views
# also apply the physical-length minor-network filter below. Color and
# line width are deliberately driven by two *different* notions of "how big":
#
# - Color blend is a *percentile rank* of channel_width among this render's own currently-
#   visible drawn segments, not a fraction of any fixed physical scale. Both an absolute
#   fraction of MAX_CHANNEL_WIDTH_M and a fraction of each segment's own network's widest point
#   were tried and rejected: confirmed directly against a real 60My-old run that is_river's own
#   selection (hydrology.RIVER_FLOW_PERCENTILE -- only the top decile-ish of land discharge
#   ever qualifies) already means most *drawn* segments sit close to whatever denominator you
#   pick, so either absolute approach reads as uniformly bright with barely any visible
#   head-to-mouth gradient or confluence "gets bluer" moment. A percentile rank is, by
#   construction, spread evenly from RIVER_COLOR_BLEND_MIN_FRACTION (this render's own
#   narrowest visible channel) to 1.0 (its widest) regardless of how clustered the raw
#   channel_width values happen to be -- and it's still exactly monotonic in channel_width, so
#   a real confluence (a genuine local width increase) still visibly brightens everything
#   downstream of it.
# - Line width is gated on a *percentile rank of physical discharge* (not channel_width) among this
#   same drawn population, requiring the top RIVER_WIDE_MIN_PERCENTILE (a steep bar, so only a
#   genuine few ever widen) -- deliberately a different field than color's own channel_width
#   rank. channel_width turned out to have essentially no discriminating power left at world
#   maturity: confirmed directly against the same real 60My-old run, where the *median*
#   channel_width across every currently-drawn segment already sits at 4959 of the 5000
#   physical cap (channel_width only ever grows, never shrinks, see erosion.py) -- so almost
#   any fixed real-meters threshold below the cap either catches "most of the map" or catches
#   nothing, with no meaningful few-percent band in between. Physical discharge has no such
#   artificial ceiling and is recomputed from each step's area-weighted routing, so its
#   percentile rank still separates a world's few truly major rivers once channel_width has
#   saturated for most of what's drawn.
#
# The River Inspector uses the same physical-length visibility rule as the elevation map, but
# not the map views' discharge floor (RIVER_VISIBLE_MIN_FLOW_M3_S), and retains its explicit,
# scale-independent discharge readout.
RIVER_COLOR_RGB = (77, 216, 230)
RIVER_LINE_WIDTH_PX = 1.0
# Widest drawn line, at flow-percentile-rank 1.0 (see RIVER_WIDE_MIN_PERCENTILE), is this many
# multiples of RIVER_LINE_WIDTH_PX. 2 rather than the earlier 3: near an ice margin, several
# widened parallel trunks fused into one cyan mat (#933).
RIVER_LINE_WIDTH_MAX_MULT = 2.0
# A light Gaussian blur of just the river-line mask before compositing the river color in by
# the blurred mask's own value as a per-pixel alpha -- the same cheap-AA idea
# CELL_BLUR_RADIUS_PX already uses for cell edges (see that constant's own comment), just
# applied to a line mask instead of the filled-cell raster. Blurring only the (single-channel)
# mask and then blending a flat color by it, rather than Gaussian-blurring the drawn RGBA line
# directly, avoids the dark fringing a naive blur would produce against a transparent
# backdrop, and leaves whatever was already drawn underneath (coastline, plate boundaries)
# untouched -- unlike blurring the whole image, which would re-soften those too. Each line is
# drawn at a gray level equal to its own blend fraction (not always full 255) rather than a
# flat presence/absence mask, so the same blur-then-composite arithmetic that already
# antialiases a line's edges also carries the width-driven color blend straight through it.
RIVER_BLUR_RADIUS_PX = 0.6

# A channel narrower than this is a creek -- skipped entirely rather than drawn, the same
# "would only change the map by an imperceptible amount" optimization issue #190 asked for,
# just expressed directly in physical channel_width now that color is a per-render percentile
# rank rather than a direct function of it.
RIVER_VISIBLE_MIN_WIDTH_M = 100.0
# The Elevation, Biome and Elevation & Biome maps (hide_short_networks) and the River Inspector
# omit networks shorter than the old 30-node cutoff at default density; the Plates views don't.
# The cutoff is a fixed angular length (30 default-density node spacings), so it does not move
# with node density and its physical metres scale with the world's radius; issue #355.
# Every map view that draws rivers draws only networks whose mouth discharge is above this, so
# the map shows major rivers rather than every qualifying stream. A fixed physical floor, unlike
# the old node-density-scaled network-rank cap. The River Inspector doesn't use
# this floor, so smaller networks can still be found and inspected there; issue #508.
RIVER_VISIBLE_MIN_FLOW_M3_S = 10_000.0
# The floor on the percentile-rank color fraction above (RIVER_COLOR_BLEND_MIN_FRACTION) plus
# (1 - floor) * (this segment's own percentile rank, see RIVER_COLOR_RGB's own comment) -- so
# even this render's own narrowest visible channel still reads as a pale, visible trickle
# rather than fading all the way to indistinguishable-from-land-color. The blend tops out at
# RIVER_COLOR_BLEND_MAX_FRACTION, not 1.0: RIVER_COLOR_RGB is far lighter and more saturated
# than any land color, so at full strength a river glowed against dark forest (#933). Both
# are then scaled by how much of the segment is water at all (RIVER_WATER_MIN_PERCENTILE).
RIVER_COLOR_BLEND_MIN_FRACTION = 0.4
RIVER_COLOR_BLEND_MAX_FRACTION = 0.7
# A river is drawn as carved ground in its upper reaches and turns into water gradually
# downstream (#933). Segments below this physical-discharge percentile rank (among this
# render's drawn segments) get no river color at all, only the canyon shade below. Above it
# the water share of a segment rises as ((rank - min) / (1 - min)) ** RIVER_WATER_RAMP_GAMMA,
# reaching 1 at the render's highest-flow segment, and the canyon shade falls by the same
# share. A hard switch at one percentile was tried and rejected: the line visibly jumped
# between the two looks at a single node. Discharge rather than channel_width for the same
# reason line width uses it (see RIVER_COLOR_RGB's comment).
RIVER_WATER_MIN_PERCENTILE = 0.3
RIVER_WATER_RAMP_GAMMA = 2.0
# The canyon look: land under the line keeps its own hue and saturation and loses this
# fraction of its HSV value, so it reads as a valley cut into that land, not as water. 0.3 and
# 0.22 were tried and read as drawn-on dark lines.
RIVER_CANYON_SHADE = 0.15
# Drawn course only; routing is untouched. Steepest-descent routing on a smooth slope runs
# dead straight along the mesh for many nodes (#935). Each interior river node is drawn
# displaced sideways by up to this many node spacings, by a fixed pseudo-random amount per
# location, then relaxed toward its upstream and downstream neighbours RIVER_SMOOTH_PASSES
# times. Larger displacements (1.2 to 4 spacings) were tried and looked invented.
RIVER_MEANDER_AMPLITUDE = 0.6
RIVER_SMOOTH_PASSES = 1
# Only the top (1 - RIVER_WIDE_MIN_PERCENTILE) of drawn segments by physical-discharge percentile rank
# ever draw wider than 1px, ramping from 0 extra width at this floor to full
# RIVER_LINE_WIDTH_MAX_MULT at percentile-rank 1.0 (this render's single highest-flow drawn
# segment) -- see RIVER_COLOR_RGB's own comment for why discharge rather than channel_width.
# 0.97 (a steep top-3% bar) is a starting point calibrated by eye against a real run rather
# than any hard requirement -- issue #190 asked for multi-pixel width to stay rare and reserved
# for genuinely major rivers, not for a specific percentage.
RIVER_WIDE_MIN_PERCENTILE = 0.97
# A multi-pixel line's drawn cross-section is two nested passes rather than one flat bar: a
# full-width "halo" at a dimmer fill, then a narrower "core" at the segment's own full color
# painted on top -- so the outer edge of a wide river visibly blends toward the land color
# while its centerline stays close to full river-blue, instead of the whole width reading as
# one flat, uniformly-blended slab. Only applies once a segment actually draws wider than 1px
# (RIVER_WIDE_MIN_PERCENTILE) -- an ordinary 1px line is unaffected, still just a single pass
# at its own color-blend fill.
RIVER_CORE_WIDTH_FRACTION = 0.5
RIVER_HALO_FILL_FRACTION = 0.55


# A pale icy blue-white -- deliberately distinct from both elevation_colors' own high-peak
# white/gray stops and LAKE_COLOR_RGB's darker muddy blue, so a glaciated node never reads
# as "just a tall mountain" or "just a lake" at a glance.
GLACIER_COLOR_RGB = (221, 240, 245)
# The Elevation view's grounded-glacier tone: GLACIER_COLOR_RGB times hillshade times
# BASE + RANGE * clip((surface - sea level) / FULL_ELEVATION_M, 0, 1), so a low glacier tongue
# reads slightly darker than the top of an ice sheet. The Rust renderer (render/mod.rs) repeats
# these literals, and the 3D globe's shader gets them through globe_mesh.palette.
GLACIER_TONE_BASE = 0.93
GLACIER_TONE_RANGE = 0.07
GLACIER_TONE_FULL_ELEVATION_M = 4500.0
# A hot, saturated red-orange -- distinct from elevation_colors' own high-peak browns/whites
# and from both LAKE_COLOR_RGB/GLACIER_COLOR_RGB's cool blues, so a volcanic node reads as
# "active/recent volcanism" at a glance rather than blending into ordinary high terrain.
VOLCANO_COLOR_RGB = (207, 63, 28)

# Elevation view's "Mountains" / "Plains & Plateaus" legend toggles (see
# _classify_terrain_relief / main.py's show_mountains/show_plains_plateaus render params).
# Unlike LAKE_COLOR_RGB/GLACIER_COLOR_RGB above these are blended as a translucent wash
# (TERRAIN_OVERLAY_ALPHA) rather than a flat swap -- the whole point is to highlight which
# part of the hypsometric map is which, not to hide the elevation colour underneath. A dusty
# red for rugged terrain and a warm ochre for the flat remainder, both clearly distinct from
# the cool lake/glacier overlays and from the volcano marker.
MOUNTAIN_OVERLAY_RGB = (196, 64, 56)
PLAINS_PLATEAU_OVERLAY_RGB = (214, 188, 74)
TERRAIN_OVERLAY_ALPHA = 0.35

# erosion.py's channel_depth/channel_width are real, persistent, monotonically-growing fields
# (a mature river can carve up to erosion.MAX_CHANNEL_DEPTH_M = 2000m deep and
# erosion.MAX_CHANNEL_WIDTH_M = 5000m wide). Rather than a flat darken applied on top of the
# already-computed display color (the old approach, issue #190's own before-state), a
# channelized node's incision is subtracted from the elevation `_hillshade_for_world` fits its
# local surface gradient through (see that function) -- so a real canyon reads as a genuinely
# *lit* relief feature, shadowed/highlighted the same directional way a mountain ridge already
# is, rather than a uniform dark line. Gated on channel_width -- "deep AND wide enough" -- so
# an early, narrow trickle's still-modest channel_depth doesn't visibly gouge the land before
# the channel is actually a mature, multi-Myr feature, and so a channel that's real and deep
# but too skinny for this node spacing to resolve stays invisible, matching how a real relief
# map sampled this coarsely wouldn't show it either.
CHANNEL_INCISION_MIN_DEPTH_M = 80.0
CHANNEL_INCISION_MIN_WIDTH_M = 250.0
CHANNEL_INCISION_WIDTH_RANGE_M = 400.0


def _channel_incision_m(channel_depth: np.ndarray, channel_width: np.ndarray) -> np.ndarray:
    """How many meters of `channel_depth` to subtract from a node's own elevation before
    `_hillshade_for_world` fits a local surface gradient through it -- see
    CHANNEL_INCISION_MIN_DEPTH_M's own comment. Depth counts past CHANNEL_INCISION_MIN_DEPTH_M
    (a shallow channel incises nothing); width is a 0-1 visibility ramp from
    CHANNEL_INCISION_MIN_WIDTH_M to that plus CHANNEL_INCISION_WIDTH_RANGE_M (a channel
    narrower than the floor incises nothing regardless of depth -- `_compute_hillshade`'s own
    HILLSHADE_MIN_MULT/MAX_MULT clip is what keeps an already-exaggerated deep incision from
    lighting as pure black/white, not a cap here)."""
    depth_excess = np.clip(channel_depth - CHANNEL_INCISION_MIN_DEPTH_M, 0.0, None)
    width_visibility = np.clip((channel_width - CHANNEL_INCISION_MIN_WIDTH_M) / CHANNEL_INCISION_WIDTH_RANGE_M, 0.0, 1.0)
    return depth_excess * width_visibility
# Coastline: drawn on views that have no other land/ocean cue at all (temperature/humidity/
# precipitation's color scales carry no land information on their own, unlike elevation's
# hypsometric coloring) -- see coastline.py. A single fixed color would vanish against parts
# of some of those scales (temperature's own white/black extremes in particular), so this is
# always drawn as a dark halo pass first, then a light line on top -- the same "halo" trick
# real maps use for a boundary that has to stay legible over an arbitrary backdrop color.
COASTLINE_COLOR_RGB = (235, 235, 235)
COASTLINE_HALO_RGB = (15, 15, 15)
COASTLINE_LINE_WIDTH_PX = 1.1
COASTLINE_HALO_WIDTH_PX = 2.6

# Resources view (see geology.py/volcanism.py): a muted, deliberately low-saturation
# land/ocean backdrop -- distinct from every other view's own colors -- so the three
# resource overlays (blended in on top by richness fraction, see _render_resources_view)
# read as the whole point of this view rather than competing with a busy backdrop.
RESOURCE_LAND_BACKDROP_RGB = np.array([82, 76, 68], dtype=float)
RESOURCE_OCEAN_BACKDROP_RGB = np.array([22, 32, 48], dtype=float)
COAL_COLOR_RGB = np.array([28, 24, 22], dtype=float)  # near-black charcoal
OIL_GAS_COLOR_RGB = np.array([92, 56, 14], dtype=float)  # dark amber/brown-black crude
MINERAL_COLOR_RGB = np.array([175, 62, 205], dtype=float)  # vivid purple -- ore veins

# Soil Quality view: barren bare rock -> rich, near-black fertile soil (real chernozem
# "black earth" is the visual reference). fertility (see _render_soil_view) is already
# [0, 1], so these stops are keyed on that directly rather than a physical unit.
_SOIL_STOP_V = np.array([0.0, 0.15, 0.35, 0.6, 1.0], dtype=float)
_SOIL_STOP_RGB = np.array(
    [
        (168, 150, 120),  # barren -- pale rocky tan
        (150, 120, 80),  # poor -- thin dry soil
        (120, 90, 55),  # moderate
        (80, 58, 36),  # fertile
        (35, 26, 18),  # rich -- dark, organic-and-mineral-rich earth
    ],
    dtype=float,
)
SOIL_OCEAN_BACKDROP_RGB = np.array([18, 28, 55], dtype=float)

# Visual constants below are all in pixel terms tuned at this reference width; render_png
# scales them by (requested width / REFERENCE_WIDTH_PX) so a higher-resolution request (e.g.
# doubling it for a sharper, same-*displayed*-size map) doesn't also make lines/dots/padding
# look proportionally thinner -- see render_png's `px` scale factor.
REFERENCE_WIDTH_PX = 1100
PADDING_PX = 20

# Multiplies every line width and marker size (not padding or the cell blur). The globe draws
# its Behrmann source map wider than the image it returns and shrinks strokes back by this
# much, so its lines are no thicker than a flat map's (#497).
_STROKE_SCALE: ContextVar[float] = ContextVar("_STROKE_SCALE", default=1.0)


def _stroke_scale(width: int) -> float:
    """Line-width/marker multiplier for a `width`-pixel render (see REFERENCE_WIDTH_PX)."""
    return float(width / REFERENCE_WIDTH_PX * _STROKE_SCALE.get())
POLE_RADIUS_PX = 5
ARROWHEAD_LENGTH_PX = 7
NODE_DOT_RADIUS_PX = 1.6
BOUNDARY_LINE_WIDTH_PX = 1.5
ARC_LINE_WIDTH_PX = 1.5
# Cells are drawn slightly larger than their measured half-extent so adjacent cells overlap
# a hair rather than risk a hairline gap from floating-point rounding. A ratio, not a pixel
# size, so it does not scale with requested resolution.
CELL_OVERLAP_FACTOR = 1.15
# The rotation-rate indicator (see _draw_rotation_arc) is a fixed-pixel-radius arc drawn
# around the pole marker itself, its length (degrees of arc) scaled between these two bounds
# by how fast the plate is moving relative to mantle.MAX_PLATE_RATE -- always at least a
# little visible, never more than most of a full circle.
ARC_RADIUS_PX = POLE_RADIUS_PX * 3.0
ARC_MIN_EXTENT_DEG = 40.0
ARC_MAX_EXTENT_DEG = 300.0
# How far (radians) from the displayed pole to sample a point for measuring the arc's true
# sweep direction once projected (see _draw_rotation_arc) -- small enough to stay a good
# local approximation of the tangent at the pole itself, far enough that its projection
# doesn't degenerate to a near-zero-length step.
ARC_DIRECTION_SAMPLE_RAD = 0.05

# Resolution of the render grid (see _render_grid_arrays), swept on a plate-independent
# global grid so the map's coverage never depends on how sparse any one plate's own line
# data looks once projected -- a fixed, display-oriented constant, deliberately *not* tied
# to plates.TARGET_LINE_SPACING_RAD (the simulation's physics resolution): the render grid
# only needs to look smooth once rasterized, which a resolution change in the physics has no
# bearing on. 100km (rather than a coarser value) is affordable now that this is a fully
# server-side numpy-slice fill (see _fill_rects) instead of one JSON number per point on the
# wire: ~117ms -> ~220ms per 2200x1222 render, for visibly smoother coastlines (confirmed
# side by side -- 250km left blocky, stair-stepped edges even at this canvas size).
GRID_SPACING_KM = 100.0
GRID_SPACING_RAD = GRID_SPACING_KM / plates.PLANET_RADIUS_KM

# The Biome/Combined/Resources/Soil-Quality views' own render grid (see _biome_fields/
# _resource_fields) -- a fixed-shape equirectangular grid, like climate.py's native one, but
# swept at roughly GRID_SPACING_KM resolution (scaled by a world's own World.climate_density,
# see biome_grid_dimensions below) instead of climate's coarser native simulation grid, so a
# biome map reads with elevation-view-level detail even at climate_density's own default
# (1.0). This is purely a render-time upsample of climate.py's already-computed temperature/
# precipitation fields (see _bilinear_resample) plus a fresh nearest-node resample of the
# actual elevation data at this finer resolution for land/ocean/lake/glacier (see
# _biome_fields) -- the same technique _render_grid_arrays already uses for elevation.
BIOME_GRID_HEIGHT = round(np.pi / GRID_SPACING_RAD)
BIOME_GRID_WIDTH = round(2 * np.pi / GRID_SPACING_RAD)


def biome_grid_dimensions(climate_density: float) -> tuple[int, int]:
    """(height, width) for the Biome/Combined/Resources/Soil-Quality views' own render grid,
    scaled by a world's own World.climate_density the same direct-per-dimension way
    climate.grid_dimensions scales climate.py's native simulation grid -- density=2.0 means
    literally double BIOME_GRID_HEIGHT and double BIOME_GRID_WIDTH (4x the cells), matching
    the UI's own "double the density in each dimension" framing. BIOME_GRID_HEIGHT/WIDTH
    above stay as the density=1.0 reference values (also still the exact grid used by any
    caller not aware of climate_density -- there is none left after this change, but keeping
    them as plain names rather than folding them into this function preserves the "reference
    value the runtime one is scaled from" precedent plates.TARGET_LINE_SPACING_RAD and
    climate.GRID_HEIGHT/WIDTH both already set)."""
    spacing_rad = GRID_SPACING_RAD / climate_density
    return round(np.pi / spacing_rad), round(2 * np.pi / spacing_rad)

# A fixed categorical palette so each plate reads as a distinct region across
# generate/step calls (plate_id is stable within one world's lifetime).
PLATE_PALETTE = np.array(
    [
        (230, 25, 75), (60, 180, 75), (255, 225, 25), (67, 99, 216), (245, 130, 49),
        (66, 212, 244), (240, 50, 230), (188, 246, 12), (250, 190, 190), (70, 153, 144),
        (230, 190, 255), (154, 99, 36), (255, 250, 200), (128, 0, 0), (170, 255, 195),
        (128, 128, 0), (255, 216, 177), (0, 0, 117), (169, 169, 169), (255, 255, 255),
    ],
    dtype=np.uint8,
)

# A simple hypsometric tint: deep blue -> shallow blue -> coastal green -> tan -> brown ->
# pale rocky gray peaks. Kept in sync with the elevation color table in
# backend/rust/src/render/raster.rs (enforced by unit_tests/test_render_rust.py;
# frontend/src/elevationColor.ts was deleted). Deliberately no
# stop here is pure (255, 255, 255) white, even at the highest peaks -- white is reserved
# exclusively for actual ice cover (GLACIER_COLOR_RGB, applied as an overlay below) so it
# reads unambiguously as "glaciated," not "merely high/rocky."
# The whole ocean ramp stays blue right up to the waterline: the 0 stop is a pale light
# blue (shallowest water), and the sandy beach tan sits just above sea level (the +40 stop)
# so it colors the first sliver of dry land rather than bleeding back into shallow water.
_ELEVATION_STOP_E = np.array([-11000, -4000, -1500, -200, 0, 40, 200, 1200, 3000, 6000, 9000], dtype=float)
_ELEVATION_STOP_RGB = np.array(
    [
        (10, 10, 40), (15, 40, 110), (40, 110, 190), (90, 160, 205), (150, 195, 222),
        (205, 205, 155), (90, 150, 60), (170, 160, 90), (120, 90, 60), (195, 188, 178),
        (222, 217, 210),
    ],
    dtype=float,
)


def elevation_colors(elevations: np.ndarray, sea_level_m: float = 0.0) -> np.ndarray:
    """Vectorized elevation -> RGB: piecewise-linear interpolation through the hypsometric
    stops above, clamped at the ends (numpy.interp's default behavior already matches the
    old manual clamp). `sea_level_m` (World.sea_level_m, live-adjustable -- see
    World.sea_level_m/main.py's /world/controls) shifts every stop together, so the
    ocean/land color transition (the stop at 0) always tracks the *current* sea level rather
    than the fixed elevation value 0 -- the whole point of a real-time sea-level control is
    seeing the coastline visibly rise or recede on this same map."""
    channels = [np.interp(elevations - sea_level_m, _ELEVATION_STOP_E, _ELEVATION_STOP_RGB[:, c]) for c in range(3)]
    return np.clip(np.round(np.stack(channels, axis=-1)), 0, 255).astype(np.uint8)


# Spectral rainbow, degrees C: white at the cold end, violet -> indigo -> blue -> green ->
# yellow -> orange -> red through the middle, black at the hot end -- white/black are hard
# bounds (climate.py's land/air temperature can reach LAND_TEMP_MIN_C + LAND_TEMP_RANGE_C =
# 35, so the hottest cells do clamp to solid black, same as the coldest already clamp to
# solid white -- an intentional saturation effect, not a range that quietly clips real data
# without visual indication). green/yellow/red/black are pinned to specific requested
# values (0/10/20/30); violet/indigo/blue fill the -60..0 span evenly, orange sits at the
# midpoint of yellow and red since no exact value was requested for it.
_TEMPERATURE_STOP_C = np.array([-60.0, -45.0, -30.0, -15.0, 0.0, 10.0, 15.0, 20.0, 30.0])
_TEMPERATURE_STOP_RGB = np.array(
    [
        (255, 255, 255),  # white, -60
        (148, 0, 211),  # violet
        (75, 0, 130),  # indigo
        (0, 0, 255),  # blue
        (0, 200, 0),  # green
        (255, 255, 0),  # yellow
        (255, 140, 0),  # orange
        (255, 0, 0),  # red
        (0, 0, 0),  # black, +30
    ],
    dtype=float,
)

# Dry (tan) -> humid (deep teal/blue), g/kg. climate.py's humidity_g_kg runs [~0.25, MAX_HUMIDITY_G_KG=18.8].
_HUMIDITY_STOP_G_KG = np.array([0.0, 4.0, 8.0, 12.0, 16.0, 18.8], dtype=float)
_HUMIDITY_STOP_RGB = np.array(
    [
        (120, 100, 60), (170, 150, 90), (140, 170, 110), (70, 150, 140), (30, 100, 140), (15, 60, 110),
    ],
    dtype=float,
)

# Dry (tan) -> wet (dark blue), mm/year. climate.py's precipitation_mm typically runs 0-2000
# over most land, up to ~3400 in the ITCZ convergence belt (see compute_moisture_flux_convergence).
# Stops scaled 2x from an earlier 0-3000 range so the legend's max reads 6000, keeping the
# same relative color distribution rather than just extending the darkest stop's clamp range.
_PRECIPITATION_STOP_MM = np.array([0, 500, 1200, 2400, 4000, 6000], dtype=float)
_PRECIPITATION_STOP_RGB = np.array(
    [
        (180, 160, 100), (200, 190, 110), (140, 180, 90), (60, 140, 90), (40, 90, 150), (20, 40, 120),
    ],
    dtype=float,
)


# Geomorph Rate debug view (see _render_geomorph_view): this step's net per-node elevation
# change (erosion.ErosionResult.net_elevation_change_m -- erosion minus every deposition
# pathway, no tectonics). A diverging scale centred on 0 -- warm/brown where the step
# net-lowered a node (degradation), cool/blue where it net-raised one (aggradation), a flat
# near-neutral grey in the +-few-metre band so only the lumps stand out. Keyed in metres per
# step; +-60 m spans the p10/p90 of the near-sea-level checkerboard band the view exists to
# expose (see GitHub issue #122), with everything past that clamped to the end stops.
_GEOMORPH_STOP_M = np.array([-60.0, -20.0, -4.0, 0.0, 4.0, 20.0, 60.0], dtype=float)
_GEOMORPH_STOP_RGB = np.array(
    [
        (120, 42, 20),  # strong erosion -- dark red-brown
        (206, 96, 44),  # erosion -- burnt orange
        (224, 200, 170),  # mild erosion -- pale tan
        (232, 232, 232),  # ~no net change -- neutral grey
        (168, 206, 214),  # mild deposition -- pale cyan
        (52, 132, 184),  # deposition -- mid blue
        (18, 52, 112),  # strong deposition -- deep blue
    ],
    dtype=float,
)


def _interp_colors(values: np.ndarray, stops: np.ndarray, stop_rgb: np.ndarray) -> np.ndarray:
    channels = [np.interp(values, stops, stop_rgb[:, c]) for c in range(3)]
    return np.clip(np.round(np.stack(channels, axis=-1)), 0, 255).astype(np.uint8)


def temperature_colors(celsius: np.ndarray) -> np.ndarray:
    return _interp_colors(celsius, _TEMPERATURE_STOP_C, _TEMPERATURE_STOP_RGB)


def humidity_colors(humidity_g_kg: np.ndarray) -> np.ndarray:
    return _interp_colors(humidity_g_kg, _HUMIDITY_STOP_G_KG, _HUMIDITY_STOP_RGB)


def precipitation_colors(precipitation_mm: np.ndarray) -> np.ndarray:
    return _interp_colors(precipitation_mm, _PRECIPITATION_STOP_MM, _PRECIPITATION_STOP_RGB)


def soil_fertility_colors(fertility: np.ndarray) -> np.ndarray:
    return _interp_colors(fertility, _SOIL_STOP_V, _SOIL_STOP_RGB)


def geomorph_colors(net_change_m: np.ndarray) -> np.ndarray:
    return _interp_colors(net_change_m, _GEOMORPH_STOP_M, _GEOMORPH_STOP_RGB)


# Elevation-change provenance debug view (see _render_elev_reason_view): one flat colour per
# elevation_lines.ELEV_CHANGE_* code, index == code, hand-synced with ELEV_CHANGE_LABELS and
# with the frontend's ELEV_REASON_ENTRIES (legendData.ts). Warm hues = crust being built
# (tectonics/volcanism), cool blues = crust being planed down / buried (erosion/deposition/
# coastal/marine), pale = ice, plain grey = untouched since generation.
_ELEV_REASON_RGB = np.array(
    [
        (112, 112, 120),  # 0  NONE -- untouched since generation
        (150, 28, 28),    # 1  COLLISION -- dark red
        (198, 120, 110),  # 2  COLLISION_FAR_FIELD -- legacy dusty red
        (214, 118, 40),   # 3  SUBDUCTION_ARC -- orange
        (86, 44, 110),    # 4  TRENCH -- purple
        (198, 160, 30),   # 5  TRANSFORM -- gold
        (22, 150, 130),   # 6  RIFT -- teal
        (24, 110, 96),    # 7  NEW_CRUST -- dark teal
        (232, 50, 40),    # 8  VOLCANO -- hot red
        (150, 90, 50),    # 9  EROSION -- brown
        (60, 140, 200),   # 10 DEPOSITION -- blue
        (122, 190, 226),  # 11 COASTAL_LEVELING -- light blue
        (28, 80, 140),    # 12 MARINE -- deep blue
        (212, 232, 244),  # 13 GLACIAL_FLATTEN -- pale ice
        (70, 200, 176),   # 14 LAKE_SILT -- aqua
        (120, 190, 90),   # 15 FAULT_NORMAL -- yellow-green (intraplate extension)
        (176, 60, 90),    # 16 FAULT_REVERSE -- magenta-red (intraplate shortening)
        (230, 190, 70),   # 17 FAULT_STRIKE_SLIP -- warm yellow (wrench)
        (224, 130, 24),   # 18 VOLCANIC_PLAIN -- burnt orange (distinct from VOLCANO's hot red)
        (232, 90, 190),   # 19 LATERAL_MAGMA -- hot pink (melt arriving far from its own source)
    ],
    dtype=np.uint8,
)


def elev_reason_colors(codes: np.ndarray) -> np.ndarray:
    idx = np.clip(np.round(np.asarray(codes)).astype(int), 0, len(_ELEV_REASON_RGB) - 1)
    return _ELEV_REASON_RGB[idx]


# Per-node crust-type debug view (see _render_crust_type_view). Ordinary oceanic/continental
# nodes get the same muted land/ocean tones every other debug view's coastline reference
# uses; the two "anomaly" categories (a node whose own composition disagrees with the plate
# it sits on -- see plates.CRUST_TYPE_VIEW_*) get bright, unmissable highlight colours, since
# they're the rare, diagnostically interesting case this view exists to surface.
_CRUST_TYPE_RGB = np.array(
    [
        (28, 60, 120),    # 0 OCEANIC (ordinary) -- muted blue
        (90, 130, 60),    # 1 CONTINENTAL (ordinary) -- muted green
        (255, 140, 0),    # 2 OCEANIC_ANOMALY (oceanic node on a continental plate) -- bright orange
        (230, 30, 220),   # 3 CONTINENTAL_ANOMALY (continental node on an oceanic plate) -- bright magenta
    ],
    dtype=np.uint8,
)


def crust_type_colors(codes: np.ndarray) -> np.ndarray:
    idx = np.clip(np.round(np.asarray(codes)).astype(int), 0, len(_CRUST_TYPE_RGB) - 1)
    return _CRUST_TYPE_RGB[idx]


# Overlap Age debug view (see _render_overlap_age_view): how long (Myr) each node has been
# continuously sitting on top of another plate's territory -- elapsed_years minus
# the `overlap_onset_years` field, drawn only for nodes currently overlapping. A sequential
# ramp, pale where the overlap is fresh (this is transient envelope slop, self-correcting)
# deepening to magenta where it has been stuck for tens of Myr (a real stalled collision the
# merge path never resolves -- docs/debugging/map-views.md). Clamped at 60 Myr.
_OVERLAP_AGE_STOP_MYR = np.array([0.0, 2.0, 10.0, 30.0, 60.0], dtype=float)
_OVERLAP_AGE_STOP_RGB = np.array(
    [
        (250, 244, 190),  # brand-new -- pale yellow
        (252, 205, 120),  # a few Myr -- amber
        (232, 126, 74),   # ~10 Myr -- orange
        (196, 52, 96),    # ~30 Myr -- deep rose
        (120, 20, 110),   # 60+ Myr stuck -- magenta-purple
    ],
    dtype=float,
)

# Gap-age layer, composited into the same "overlapAge" view alongside (never instead of) the
# overlap-age dots above -- see _render_overlap_age_view and gaps.GapTrack. Deliberately a
# disjoint cool teal/blue ramp so "this plate is stuck on top of another" (warm, above) and
# "there is a persistent uncovered gap here" (cool, below) are never visually confusable at a
# glance. Same 60 Myr clamp as the overlap-age ramp, for the same "healthy world" reasoning.
_GAP_AGE_STOP_MYR = np.array([0.0, 2.0, 10.0, 30.0, 60.0], dtype=float)
_GAP_AGE_STOP_RGB = np.array(
    [
        (200, 245, 240),  # brand-new gap -- pale teal
        (120, 220, 210),  # a few Myr -- teal
        (50, 170, 190),   # ~10 Myr -- cyan-blue
        (20, 100, 160),   # ~30 Myr -- deep blue
        (10, 40, 100),    # 60+ Myr stuck -- navy
    ],
    dtype=float,
)


def overlap_age_colors(age_myr: np.ndarray) -> np.ndarray:
    return _interp_colors(age_myr, _OVERLAP_AGE_STOP_MYR, _OVERLAP_AGE_STOP_RGB)


def gap_age_colors(age_myr: np.ndarray) -> np.ndarray:
    return _interp_colors(age_myr, _GAP_AGE_STOP_MYR, _GAP_AGE_STOP_RGB)


# "Added/Removed Points" (nodeAge) debug view (see _render_node_age_view): two independent
# sequential ramps composited over the same muted backdrop overlapAge uses -- warm for how
# recently a still-live node was created (the `node_created_years` field), cool/blue for how
# long ago a now-gone node was removed (World.removed_points_log). Deliberately disjoint from
# _OVERLAP_AGE_STOP_RGB's own yellow-orange-magenta ramp so the two debug views are never
# confusable even glanced at side by side. Both clamped at 20 Myr -- older activity is exactly
# as uninteresting to this view as "no recent activity at all", so it fades to backdrop instead
# of a saturated top-of-ramp colour that would otherwise read as "still happening now".
_NODE_ADDED_STOP_MYR = np.array([0.0, 1.0, 5.0, 20.0], dtype=float)
_NODE_ADDED_STOP_RGB = np.array(
    [
        (255, 250, 200),  # just added -- pale warm
        (255, 200, 90),   # ~1 Myr -- amber
        (230, 120, 30),   # ~5 Myr -- burnt orange
        (150, 60, 10),    # 20 Myr -- dark rust
    ],
    dtype=float,
)
_NODE_REMOVED_STOP_MYR = np.array([0.0, 1.0, 5.0, 20.0], dtype=float)
_NODE_REMOVED_STOP_RGB = np.array(
    [
        (210, 240, 255),  # just removed -- pale cool
        (120, 200, 240),  # ~1 Myr -- sky blue
        (50, 120, 210),   # ~5 Myr -- deep blue
        (20, 40, 110),    # 20 Myr -- navy
    ],
    dtype=float,
)


def node_added_colors(age_myr: np.ndarray) -> np.ndarray:
    return _interp_colors(age_myr, _NODE_ADDED_STOP_MYR, _NODE_ADDED_STOP_RGB)


def node_removed_colors(age_myr: np.ndarray) -> np.ndarray:
    return _interp_colors(age_myr, _NODE_REMOVED_STOP_MYR, _NODE_REMOVED_STOP_RGB)


def plate_colors(plate_ids: np.ndarray) -> np.ndarray:
    return PLATE_PALETTE[np.asarray(plate_ids, dtype=int) % len(PLATE_PALETTE)]


def _project_points(projection: str, world_pts: np.ndarray) -> np.ndarray:
    """World unit vectors (N, 3) -> projected (x, y), shape (N, 2)."""
    lat, lon = geometry.xyz_to_latlon(world_pts)
    x, y = projections.project(projection, lat, lon)
    return np.stack([x, y], axis=-1)


def _project_offset(projection: str, world_pts: np.ndarray, reference_lon: np.ndarray) -> np.ndarray:
    """Like _project_points, but for a point known to be a *small* true angular step away
    from another point whose own longitude is `reference_lon` -- e.g. measuring a cell's
    extent by projecting a nearby offset. `xyz_to_latlon`'s atan2 jumps from +pi to -pi at
    the antimeridian, so two points a tiny 3D distance apart can still land on opposite sides
    of that jump (this becomes common, not a rare edge case, once the view can rotate
    arbitrarily -- the seam can fall anywhere). Longitude is unwrapped to the representative
    within pi of `reference_lon` before projecting, since a true small step should always be
    representable that way; ordinary data-point projection (_project_points) has no such
    reference and doesn't need this -- there, the seam simply *is* the map's left/right edge,
    correctly."""
    lat, lon = geometry.xyz_to_latlon(world_pts)
    lon = reference_lon + ((lon - reference_lon + np.pi) % (2 * np.pi) - np.pi)
    x, y = projections.project(projection, lat, lon)
    return np.stack([x, y], axis=-1)


def _rotate(world_pts: np.ndarray, view_rotation: np.ndarray) -> np.ndarray:
    """Applies the current view rotation to real world positions -- `view_rotation @ p` for
    each column-vector p, vectorized over row-shaped points as `world_pts @ view_rotation.T`
    (see geometry.py's to_world for the same row/column convention). Named `view_rotation`
    (not just `rotation`) throughout this module to keep it unambiguous next to
    `_plate_tectonics`'s unrelated `rotation_arc` (a plate's own Euler-pole tectonic
    rotation). This is a pure render-time transform: it only ever runs on positions
    immediately before they're projected to pixels, never on anything climate.py uses for
    actual physics (insolation, Coriolis, latitude-banded wind/currents all key off the
    true, un-rotated planetary frame -- see docs/simulation-model/maps-and-inspectors.md)."""
    return world_pts @ view_rotation.T


def _render_nodes(world: World) -> node_sampling.NodeFields | None:
    """Collect fields only after erosion settles. A step/load clears this render cache.

    Direct topology edits outside a step can change the count (#1374). Compare
    per-plate counts without gathering the entire position array on a cache hit.
    """
    if world.node_kdtree_cache is not None:
        node_sampling.retain_node_count(world, sum(p.node_count() for p in world.plates))
        if world.node_kdtree_cache is not None:
            return world.node_kdtree_cache[:3]
    fields = plates.collect_all_points(world.plates)
    if fields is None:
        node_sampling.invalidate_geometry(world)
    return fields


def _node_cloud_and_tree(world: World) -> node_sampling.RenderCloud | None:
    """Raw render tuple. Its identity keys the globe mesh between steps."""
    if not hasattr(world, "plates"):  # Geometry-only mesh callers supply a prebuilt tuple.
        return world.node_kdtree_cache
    fields = _render_nodes(world)
    return None if fields is None else node_sampling.render_cloud(world, fields)


def _sampled_cloud(world: World) -> tuple[np.ndarray, np.ndarray, np.ndarray, node_sampling.NodeSampler] | None:
    """Return the aligned render arrays and only the sampling capability."""
    fields = _render_nodes(world)
    return None if fields is None else (*fields, node_sampling.render_sampler(world, fields))


# Real-world radius (not a fixed neighbour *count*) so the mountain/plain split reads the same
# regardless of World.node_density -- a fixed k of nearest neighbours would cover a much
# smaller real neighbourhood at high density than at low, silently changing what "mountain"
# means between two otherwise-identical worlds. Threshold picked by sampling the relief
# distribution this produces on a long-run save (GitHub issue #120, "Land fraction slowly
# declines"): land relief over a 50 km neighbourhood is overwhelmingly near 0 (most land is
# genuinely flat at this scale) with a clearly separated rugged tail, and the resulting
# mountain share is fairly insensitive to the exact cutoff across a wide range around it.
TERRAIN_RELIEF_RADIUS_KM = 50.0
MOUNTAIN_RELIEF_THRESHOLD_M = 400.0

_TERRAIN_NONE = 0
_TERRAIN_MOUNTAIN = 1
_TERRAIN_PLAINS_PLATEAU = 2


def _classify_terrain_relief(
    all_points: np.ndarray, all_elevation: np.ndarray, tree: node_sampling.NeighborhoodIndex, sea_level_m: float,
    planet_radius_m: float = plates.PLANET_RADIUS_KM * 1000.0,
) -> np.ndarray:
    """Per-node terrain class for the Elevation view's "Mountains" / "Plains & Plateaus"
    legend toggles: `_TERRAIN_MOUNTAIN` or `_TERRAIN_PLAINS_PLATEAU` for every land node
    (mutually exclusive, together covering all of it -- matching the toggles' own "the rest of
    the land" framing), `_TERRAIN_NONE` for ocean. The split is on local *relief* (ruggedness),
    not raw elevation -- a high, flat plateau is not a mountain, and a low coastal bluff is not
    a plain, the same distinction real geomorphology uses. The search uses the existing
    small-angle approximation, passing radius in metres divided by planet radius in
    metres as the dimensionless chord threshold in either sampling mode."""
    n = len(all_points)
    if n == 0:
        return np.zeros(0, dtype=np.uint8)
    radius_chord = TERRAIN_RELIEF_RADIUS_KM * 1000.0 / float(planet_radius_m)
    # Flat CSR rows rather than a Python list per node (#1042). Every row holds at least the
    # node itself, so no `reduceat` segment is empty.
    indptr, indices = tree.query_ball_point_csr(all_points, radius_chord)
    near = np.asarray(all_elevation, dtype=np.float64)[indices]
    relief = np.maximum.reduceat(near, indptr[:-1]) - np.minimum.reduceat(near, indptr[:-1])
    is_land = all_elevation > sea_level_m
    codes = np.full(n, _TERRAIN_NONE, dtype=np.uint8)
    codes[is_land] = np.where(relief[is_land] >= MOUNTAIN_RELIEF_THRESHOLD_M, _TERRAIN_MOUNTAIN, _TERRAIN_PLAINS_PLATEAU)
    return codes


# Hillshade: a per-node brightness multiplier from a fixed, planet-fixed light direction (not
# tied to view_rotation -- the shading is baked onto the terrain like a real relief map, so
# rotating the view turns the "photograph" itself rather than re-lighting it). Every land
# elevation view was, until this, colored by nothing but height band + a slight elevation-based
# brightness blend (see RELIEF_BLEND_MAX) -- no directional shading at all, so a real carved
# valley or ridge (erosion.py already carves them into `elevation`, see that module) had no
# visual cue distinguishing it from flat ground at the same height. This is a cheap per-node
# estimate, not a physically exact one: `_compute_hillshade` fits a local
# tangent-plane gradient through each node's own HILLSHADE_NEIGHBOR_COUNT nearest neighbors
# (least-squares over their real east/north offsets and elevation differences -- the same
# "build a local linear model from nearby samples" idea `hydrology`/`erosion`'s own
# neighbor-based slope already use, just fit through several neighbors at once instead of only
# the single steepest/lowest one, since a directional light needs a real 2D surface normal,
# not just a scalar slope magnitude).
HILLSHADE_NEIGHBOR_COUNT = 8
# Classic cartographic default (upper-left light) -- azimuth measured clockwise from true
# north, altitude above the horizon.
HILLSHADE_SUN_AZIMUTH_DEG = 315.0
HILLSHADE_SUN_ALTITUDE_DEG = 45.0
# Vertical exaggeration applied to the fitted gradient before lighting it -- standard practice
# for any continental/planetary-scale relief map, real ones included: a genuine mountain range
# here is a few thousand meters of relief spread over tens of km of node spacing (confirmed
# directly against a real run -- even land in the 95th percentile of ruggedness fits a rise/run
# slope of only ~0.02-0.03, a 1-2 degree tilt from horizontal), which a true-to-scale normal
# vector lights almost exactly like flat ground -- the same reason real-world hillshade maps at
# this scale always exaggerate relief rather than rendering it true-scale. Picked so that
# 95th-percentile-rugged land reads as a clearly lit slope (tilt on the order of 30-40 degrees)
# without turning ordinary gentle terrain into visible speckle -- a from-scratch starting point
# like every other coefficient in this codebase, not a physical constant. Checked directly
# against a real run: a first pass at 20.0 was confirmed too subtle to read as real relief once
# blended at HILLSHADE_STRENGTH below and softened by the view's own post-fill blur
# (CELL_BLUR_RADIUS_PX) -- 30.0 is where a real mountain belt's own light/shadow pattern
# becomes clearly legible without turning ordinary gentle land into visible speckle.
HILLSHADE_VERTICAL_EXAGGERATION = 30.0
# How much the directional shading modulates the existing hypsometric color: 0 would leave
# every view exactly as before, 1 would let illumination swing the full ratio a Lambertian
# surface implies. 0.85 is a starting point -- strong enough that a real valley/ridge reads
# clearly, short of blowing out a steep sunlit slope to solid white or a shadowed one to solid
# black, which would fight the existing hypsometric color the whole point is to keep legible.
HILLSHADE_STRENGTH = 0.85
HILLSHADE_MIN_MULT = 0.45
HILLSHADE_MAX_MULT = 1.5


def _compute_hillshade(
    all_points: np.ndarray, all_elevation: np.ndarray, tree: node_sampling.NeighborhoodIndex,
    planet_radius_m: float = plates.PLANET_RADIUS_KM * 1000.0,
) -> np.ndarray:
    """Per-node brightness multiplier (1.0 = unlit-neutral, i.e. this node's local surface is
    exactly as bright as flat ground) from a fixed sun direction -- see the module comment
    above. Fits each node's own local surface gradient (dz/d(east), dz/d(north), meters per
    real meter) by least squares through its `HILLSHADE_NEIGHBOR_COUNT` nearest neighbors'
    real tangent-plane offsets and elevation differences, rather than picking a single
    steepest/lowest neighbor the way `erosion.compute_slope`/`hydrology`'s own flow-direction
    slope do -- a directional light needs a genuine local surface normal (two components), not
    one scalar magnitude. Falls back to a neutral (all-1.0) result when there are too few nodes
    to fit any real neighborhood."""
    n = len(all_points)
    if n <= HILLSHADE_NEIGHBOR_COUNT:
        return np.ones(n)

    _, neighbor_idx = tree.query(all_points, k=HILLSHADE_NEIGHBOR_COUNT + 1, workers=plates.query_workers(n))
    neighbor_idx = neighbor_idx[:, 1:]  # column 0 is always the point itself, at distance 0

    east, north = geometry.local_tangent_frame_batch(all_points)
    offset = all_points[neighbor_idx] - all_points[:, None, :]  # (n, k, 3) chord vectors
    meters = float(planet_radius_m)
    de = np.einsum("nkj,nj->nk", offset, east) * meters
    dn = np.einsum("nkj,nj->nk", offset, north) * meters
    d_elev = all_elevation[neighbor_idx] - all_elevation[:, None]

    # Least-squares plane fit z = gx*de + gy*dn through the origin (each node's own elevation
    # is the local zero) -- the 2x2 normal-equations system, solved directly since a 2x2 solve
    # per node is cheap and avoids a per-node linalg.solve call.
    sxx = np.einsum("nk,nk->n", de, de)
    syy = np.einsum("nk,nk->n", dn, dn)
    sxy = np.einsum("nk,nk->n", de, dn)
    sxz = np.einsum("nk,nk->n", de, d_elev)
    syz = np.einsum("nk,nk->n", dn, d_elev)
    det = sxx * syy - sxy * sxy
    degenerate = np.abs(det) < 1e-6
    safe_det = np.where(degenerate, 1.0, det)
    gx = np.where(degenerate, 0.0, (syy * sxz - sxy * syz) / safe_det) * HILLSHADE_VERTICAL_EXAGGERATION
    gy = np.where(degenerate, 0.0, (sxx * syz - sxy * sxz) / safe_det) * HILLSHADE_VERTICAL_EXAGGERATION

    normal = np.stack([-gx, -gy, np.ones_like(gx)], axis=-1)
    normal = normal / np.linalg.norm(normal, axis=-1, keepdims=True)

    az = np.radians(HILLSHADE_SUN_AZIMUTH_DEG)
    alt = np.radians(HILLSHADE_SUN_ALTITUDE_DEG)
    sun = np.array([np.cos(alt) * np.sin(az), np.cos(alt) * np.cos(az), np.sin(alt)])

    illum = np.clip(normal @ sun, 0.0, None)
    flat_illum = np.sin(alt)
    ratio = illum / flat_illum
    shade = 1.0 + HILLSHADE_STRENGTH * (ratio - 1.0)
    return np.clip(shade, HILLSHADE_MIN_MULT, HILLSHADE_MAX_MULT)


def _grounded_glacier_depth(world: World, points: np.ndarray, elevation: np.ndarray) -> np.ndarray:
    depth = plates.collect_all_glacier_depth(world.plates)
    if not np.any(depth > 0.0):
        return depth
    ocean = hydrology.sample_is_ocean(world, points, elevation <= world.sea_level_m)
    unloaded_bed = elevation - plates.collect_all_ice_load_deflection(world.plates)
    grounded = ice_sheet.is_grounded(depth, unloaded_bed, world.sea_level_m, ocean)
    return np.where(grounded, depth, 0.0)


@dataclass(frozen=True)
class _SurfaceIce:
    glacier_depth_m: np.ndarray
    lake: np.ndarray
    sea: sea_ice.SeaIce

    @property
    def glacier(self) -> np.ndarray:
        return self.glacier_depth_m >= hydrology.GLACIER_VISIBLE_DEPTH_M

    @property
    def floating(self) -> np.ndarray:
        return (self.lake | self.sea.perennial) & ~self.glacier

    def display_biome(self, climate_ids: np.ndarray) -> np.ndarray:
        ids = np.where(self.sea.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION, biomes.POLAR_SEA_ICE, climate_ids)
        return np.where(self.glacier | self.lake, biomes.ICE_CAP, ids)

    def temperature(self, air_temperature_c: np.ndarray, ocean_temperature_c: np.ndarray, is_ocean: np.ndarray) -> np.ndarray:
        glacier_air = climate.air_temperature_at_elevation(air_temperature_c, 0.0, self.glacier_depth_m)
        open_surface = np.where(is_ocean & (self.glacier_depth_m == 0.0), ocean_temperature_c, glacier_air)
        return np.where(self.sea.perennial, self.sea.temperature_c, open_surface)


def _perennial_lake_on_surface(
    world: World, fields: climate.ClimateFields, xyz: np.ndarray,
    row: np.ndarray, col: np.ndarray, elevation: np.ndarray, lake_depth: np.ndarray, lake_cap: np.ndarray,
) -> np.ndarray:
    if not np.any(lake_cap > 0.0):
        return lake_cap > 0.0
    perennial = hydrology.sample_perennial_lake_ice(world, xyz)
    if perennial is not None:
        return perennial & (lake_cap > 0.0)
    # A saved cap can predate the lake solve's display mask. Estimate its water surface
    # from the stored column until the next hydrology step provides the resolved mask.
    water_elevation = elevation + lake_depth + lake_cap
    temperature = climate.air_temperature_at_elevation(
        fields.air_temperature_c[row, col], fields.elevation_m[row, col], water_elevation,
    )
    continentality = biomes.grid_continentality(fields.is_ocean)[row, col]
    forcing = climate.forcing_for_fields(world, fields)
    amplitude = biomes.seasonal_temp_amplitude(
        fields.lat_deg[row], continentality, forcing.effective_axial_tilt_deg,
        relief_m=elevation - world.sea_level_m,
        **forcing.seasonal_kwargs("land"),
    )
    return (lake_cap > 0.0) & (hydrology.seasonal_fraction_above(temperature, amplitude) == 0.0)


def _display_lake_depth(world: World) -> np.ndarray:
    """The plates' lake depths as a map may draw them: none while the routing that filled them no
    longer describes the plate geometry (`hydrology.display_is_stale`, #1295). The stored depths
    themselves, and the water they hold, are untouched."""
    depth = plates.collect_all_lake_depth(world.plates)
    return np.zeros_like(depth) if hydrology.display_is_stale(world) else depth


def _display_lake_ice(world: World) -> np.ndarray:
    """`_display_lake_depth`'s counterpart for the lakes' ice caps."""
    cap = plates.collect_all_lake_ice(world.plates)
    return np.zeros_like(cap) if hydrology.display_is_stale(world) else cap


def _surface_ice(
    world: World, fields: climate.ClimateFields | None, xyz: np.ndarray,
    elevation: np.ndarray, glacier_depth: np.ndarray, lake_depth: np.ndarray, lake_cap: np.ndarray, is_ocean: np.ndarray,
    *, smooth_sea_ice: bool = True,
    lat_deg: np.ndarray | None = None,
    ocean_temperature_c: np.ndarray | None = None,
) -> _SurfaceIce:
    """Ice on the surface. `fields=None` (no current climate) leaves the grounded glaciers, which
    are plate state, and draws no lake or sea ice: where those freeze is the climate's to say."""
    if fields is None:
        return _SurfaceIce(glacier_depth, np.zeros(is_ocean.shape, dtype=bool), sea_ice.SeaIce.absent(is_ocean.shape))
    lat, lon = geometry.xyz_to_latlon(xyz)
    lat_d = np.degrees(lat)
    lon_d = np.degrees(lon)
    row, col = climate.grid_cell_indices(lat_d, lon_d, fields.is_ocean.shape)
    lake = _perennial_lake_on_surface(world, fields, xyz, row, col, elevation, lake_depth, lake_cap)
    ocean_water = is_ocean & (glacier_depth == 0.0)
    if smooth_sea_ice:
        if lat_deg is not None and ocean_temperature_c is not None:
            sea = sea_ice.climate_grid_balance(
                world, lat_deg, ocean_temperature_c, ocean_water,
                forcing=climate.forcing_for_fields(world, fields),
            )
        else:
            sea = sea_ice.sample_smooth(world, fields, lat_d, lon_d, ocean_water)
    else:
        sea = sea_ice.sample(world, fields, row, col, ocean_water)
    return _SurfaceIce(glacier_depth, lake & ~is_ocean, sea)


def _point_surface_ice(
    world: World, fields: climate.ClimateFields | None, xyz: np.ndarray,
    bed: np.ndarray, is_ocean: np.ndarray,
    *, smooth_sea_ice: bool = True,
) -> tuple[np.ndarray, _SurfaceIce, np.ndarray | None, np.ndarray]:
    """Sample bed and ice at true points using the same nearest-node data as the maps."""
    cloud = _sampled_cloud(world)
    if cloud is None:
        zero = np.zeros_like(bed)
        return bed, _surface_ice(world, fields, xyz, bed, zero, zero, zero, is_ocean, smooth_sea_ice=smooth_sea_ice), None, is_ocean
    points, elevation, owner, sampler = cloud
    idx = sampler.indices(xyz)
    bed = elevation[idx]
    glacier = _grounded_glacier_depth(world, points, elevation)[idx]
    lake = _display_lake_depth(world)[idx]
    cap = _display_lake_ice(world)[idx]
    is_ocean = hydrology.sample_is_ocean(world, xyz, bed <= world.sea_level_m)
    return bed, _surface_ice(world, fields, xyz, bed, glacier, lake, cap, is_ocean, smooth_sea_ice=smooth_sea_ice), owner[idx], is_ocean


def _terrain_surface_sample(world: World, xyz: np.ndarray) -> dict:
    """`sample_surface_at` for a world with no current climate: the terrain, ocean, glacier and
    plate at the point, and every climate field `None` (the inspector says "unavailable"),
    rather than a historical climate presented as current (GitHub #1295)."""
    bed, ice, owner, is_ocean = _point_surface_ice(world, None, xyz, np.zeros(1), np.ones(1, dtype=bool))
    return {
        "elevation_m": float((bed + ice.glacier_depth_m)[0]),
        "bed_elevation_m": float(bed[0]),
        "is_ocean": bool(is_ocean[0]),
        "biome_id": None,
        "biome": None,
        "surface_climate": None,
        "temperature_c": None,
        "precipitation_mm": None,
        "sea_ice_state": None,
        "sea_ice_fraction": None,
        "plate_id": None if owner is None else int(owner[0]),
    }


@compute_threads.bounded
def sample_surface_at(world: World, lat_deg: float, lon_deg: float) -> dict:
    """Point-inspector values at one geographic location (RFC 0015 D7). The climate fields are
    `None` while the world has no current climate (`_terrain_surface_sample`)."""
    fields = climate.optional_climate(world)
    lat = np.array([lat_deg])
    lon = np.array([lon_deg])
    xyz = geometry.latlon_to_xyz(np.radians(lat), np.radians(lon))
    if fields is None:
        return _terrain_surface_sample(world, xyz)
    row, col = climate.grid_cell_indices(lat, lon, fields.is_ocean.shape)
    bed, ice, owner, is_ocean = _point_surface_ice(
        world, fields, xyz, fields.elevation_m[row, col], fields.is_ocean[row, col],
    )
    temperature = ice.temperature(fields.air_temperature_c[row, col], fields.ocean_temperature_c[row, col], is_ocean)
    precipitation = fields.precipitation_mm[row, col]
    climate_ids = fields.biome_ids[row, col]
    coast_mismatch = bool(is_ocean[0] != fields.is_ocean[row[0], col[0]])
    if ice.glacier_depth_m[0] > 0.0 or ice.lake[0] or (coast_mismatch and not is_ocean[0]):
        continentality = biomes.grid_continentality(fields.is_ocean)[row, col]
        forcing = climate.forcing_for_fields(world, fields)
        climate_ids = biomes.classify_koppen(
            temperature, precipitation, lat, continentality, forcing.effective_axial_tilt_deg,
            **forcing.seasonal_kwargs("land"),
        )
    elif coast_mismatch or ice.sea.perennial[0] or climate_ids[0] == biomes.POLAR_SEA_ICE:
        coast_distance = biomes.grid_dist_to_land_rad(fields.is_ocean)[row, col]
        climate_ids = biomes.classify_pelagic(
            temperature, lat, dist_to_land_rad=coast_distance,
            planet_radius_km=planet.radius_km(world),
        )
    biome_id = int(ice.display_biome(climate_ids)[0])
    sea_state = "perennial" if ice.sea.perennial[0] else "seasonal" if ice.sea.seasonal[0] else "ice-free"
    return {
        "elevation_m": float((bed + ice.glacier_depth_m)[0]),
        "bed_elevation_m": float(bed[0]),
        "is_ocean": bool(is_ocean[0]),
        "biome_id": biome_id,
        "biome": biomes.BIOME_NAMES[biome_id],
        "surface_climate": biomes.BIOME_NAMES[int(climate_ids[0])],
        "temperature_c": float(temperature[0]),
        "precipitation_mm": float(precipitation[0]),
        "sea_ice_state": sea_state if is_ocean[0] and ice.glacier_depth_m[0] == 0.0 else None,
        "sea_ice_fraction": float(ice.sea.fraction[0]),
        "plate_id": None if owner is None else int(owner[0]),
    }


def _cached_hillshade(world: World, count: int) -> np.ndarray | None:
    """A shade-first render can cache brightness without a render tuple (#1374)."""
    node_sampling.retain_node_count(world, count)
    cached = world.node_hillshade_cache
    if cached is None:
        return None
    mode, radius_m, shade = cached
    # Mode changes can move the sampled coast beneath ice. Radius changes
    # scale the horizontal offsets in the slope fit. Neither moves the nodes.
    if mode != node_sampling.resample_mode(world) or radius_m != planet.radius_m(world):
        return None
    return shade


def _hillshade_for_world(world: World, glacier_depth: np.ndarray | None = None) -> np.ndarray | None:
    """Shade the incised bed or grounded ice surface using exact neighbors.

    Cache until geometry, elevation or sea-level controls change. The fitted
    surface uses the current ocean mask to decide which ice is grounded.
    """
    count = len(glacier_depth) if glacier_depth is not None else sum(p.node_count() for p in world.plates)
    cached = _cached_hillshade(world, count)
    if cached is not None:
        return cached
    fields = _render_nodes(world)
    if fields is None:
        return None
    all_points, all_elevation, _all_owner = fields
    tree = node_sampling.neighborhood(world, all_points)
    all_channel_depth = plates.collect_all_channel_depth(world.plates)
    all_channel_width = plates.collect_all_channel_width(world.plates)
    incised_elevation = all_elevation - _channel_incision_m(all_channel_depth, all_channel_width)
    if glacier_depth is None:
        glacier_depth = _grounded_glacier_depth(world, all_points, all_elevation)
    surface = np.where(glacier_depth > 0.0, all_elevation + glacier_depth, incised_elevation)
    radius_m = planet.radius_m(world)
    result = _compute_hillshade(all_points, surface, tree, planet_radius_m=radius_m)
    world.node_hillshade_cache = (node_sampling.resample_mode(world), radius_m, result)
    return result


def _shaded_glacier_rgb(shade: np.ndarray) -> np.ndarray:
    """`GLACIER_COLOR_RGB` scaled by a per-cell brightness multiplier (the Elevation/Combined
    glacier overlays' own `shade`, each built its own way -- see their call sites) and clipped
    to a valid color range. Factored out purely so the two call sites can't drift apart on the
    arithmetic itself; each still decides its own `shade` array (whether/where hillshade
    applies at all differs between the two views)."""
    return np.clip(np.array(GLACIER_COLOR_RGB, dtype=np.float32)[None, :] * shade[:, None], 0, 255)


def _surface_ice_colors(
    colors: np.ndarray, ice: _SurfaceIce, hillshade: np.ndarray, glacier_tone: np.ndarray | float,
    *, soft_sea_ice_edge: bool = True,
) -> np.ndarray:
    """Floating ice reads flat. Grounded ice takes the slope of its own surface (#1014)."""
    glacier = ice.glacier.reshape(-1)
    lake = (ice.lake & ~ice.glacier).reshape(-1)
    sea_weight = (
        ice.sea.perennial_cover.reshape(-1)
        if soft_sea_ice_edge
        else ice.sea.perennial.reshape(-1).astype(float)
    )
    sea_weight = np.where(glacier | lake, 0.0, sea_weight)
    out = colors.astype(float, copy=False)
    if np.any(sea_weight > 0.0):
        ice_flat = np.array(GLACIER_COLOR_RGB, dtype=float)
        w = sea_weight[:, None]
        out = out * (1.0 - w) + ice_flat * w
    solid = glacier | lake
    if np.any(solid):
        shade = np.where(glacier, hillshade * glacier_tone, 1.0)
        out = np.where(solid[:, None], _shaded_glacier_rgb(shade), out)
    return out


def _render_grid_arrays(
    world: World, projection: str, view_rotation: np.ndarray, include_terrain_relief: bool = False,
    *, include_surface_ice: bool = False, smooth_sea_ice: bool = True,
) -> tuple | None:
    """A uniform lat/lon grid covering the whole sphere (GRID_SPACING_RAD, independent of
    any plate's own line spacing), each cell assigned its nearest elevation node's elevation,
    owning plate, lake_depth, glacier_depth, is_volcano, is_sea, and hillshade -- see
    docs/simulation-model/maps-and-inspectors.md. Returns flat concatenated (projected_xy, elevation,
    plate_id, lake_depth, glacier_depth, is_volcano, is_sea, cell_half_width, cell_half_height,
    hillshade) arrays, or None for an empty world. channel_depth/channel_width aren't among
    them -- their only consumer here used to be the flat channel-darken effect
    `_hillshade_for_world` now folds directly into `hillshade` instead (see
    `_channel_incision_m`), so there's nothing left downstream to resample them for. Unlike the
    other per-node fields here, `is_sea` isn't a value persisted on the
    plates themselves -- it's `lakes._classify_tier`'s own per-step read of the hydrology
    cache, resampled per lattice chunk the same way `_biome_fields` resamples it for its own
    grid (`hydrology.sample_is_sea`); `hillshade` likewise isn't persisted -- it's
    `_hillshade_for_world`'s own per-node result (cached on `World.node_hillshade_cache`),
    resampled here with the same nearest-node `idx` every other per-cell field uses.

    `include_terrain_relief` (default `False`, every caller but the Elevation view's own
    "Mountains"/"Plains & Plateaus" toggles) appends one more array, each cell's
    `_classify_terrain_relief` code -- computed once per node and sampled onto the grid with
    the exact same nearest-node `idx` every other per-cell field already uses here, so it's
    guaranteed pixel-aligned with the elevation this same call returns. `False` returns the
    same 10-tuple. `include_surface_ice` appends D6/D7's ice fields after any terrain-relief code.

    Cell half-extents are measured per cell, not per row: at the identity rotation, a row of
    constant true latitude also has constant apparent latitude, so one measurement per row
    was enough (see git history for that older version). Once the view can be rotated
    arbitrarily that's no longer true -- a true-latitude row can span very different apparent
    positions depending on longitude, so cell size becomes a genuinely per-cell property.
    Measured via the cell's four *corners* (half a cell-step away on each diagonal), not its
    edge-midpoint neighbors: a rotation can turn what was an axis-aligned cell into a rotated
    or skewed quadrilateral, and a rotated square's axis-aligned bounding box is set by its
    corners, not by how far its edge midpoints sit from its center (which underestimates it,
    by a factor approaching sqrt(2) at a 45-degree rotation -- confirmed directly: this is
    what was producing widespread pinhole gaps under rotation before this was corner-based).
    Each corner is one extra projection call covering the whole row at once (four extra calls
    total per row, not per cell -- cells just no longer share a single measurement), via
    _project_offset rather than _project_points: once the view can rotate arbitrarily, the
    antimeridian seam (where xyz_to_latlon's atan2 jumps from +pi to -pi) can land anywhere
    within a row -- not a rare edge case, since the seam is a full line across the whole
    sphere that the grid's dense sweep is guaranteed to cross somewhere -- and a naive
    small-angle offset can still land on the far side of it, producing a wildly wrong extent
    (confirmed directly: this was the source of a handful of huge false cells smearing all
    the way across the render). _project_offset keeps the corner's longitude unwrapped
    relative to the cell's own center, which a true small step should always permit."""
    node_cloud = _sampled_cloud(world)
    if node_cloud is None:
        return None
    all_points, all_elevation, all_owner, sampler = node_cloud
    all_lake_depth = _display_lake_depth(world)
    all_glacier_depth = _grounded_glacier_depth(world, all_points, all_elevation)
    all_is_volcano = plates.collect_all_volcano_visible(world.plates)
    all_hillshade = _hillshade_for_world(world, all_glacier_depth)
    all_lake_cap = _display_lake_ice(world) if include_surface_ice else None
    xyz_chunks, cap_chunks = [], []
    all_terrain_relief = None
    if include_terrain_relief:
        relief_tree = node_sampling.neighborhood(world, all_points)
        all_terrain_relief = _classify_terrain_relief(
            all_points, all_elevation, relief_tree, world.sea_level_m, planet_radius_m=planet.radius_m(world),
        )

    # At the default node_density, GRID_SPACING_RAD (100km) is already finer than the
    # physics resolution (line_spacing_rad(1.0) = 125km), so it's the effective
    # resolution ceiling. At a higher node_density (e.g. 4x), the physics data itself gets
    # finer than 100km -- capping this render grid at the fixed 100km spacing regardless
    # made "Elevation" look visibly blockier than "Plates (details)" (which draws the raw
    # physics nodes directly, see render_png's `detail_lines`) even though both are drawing
    # the exact same underlying data. Taking the finer of the two keeps this view at least
    # as sharp as the data actually supports, without wasting resolution at the default
    # density where 100km was already the tighter bound.
    grid_spacing_rad = min(GRID_SPACING_RAD, line_spacing_rad(world.node_density))

    xy_chunks, elev_chunks, owner_chunks, lake_chunks, glacier_chunks, volcano_chunks, sea_chunks, hw_chunks, hh_chunks, hillshade_chunks, terrain_chunks = (
        [], [], [], [], [], [], [], [], [], [], [],
    )
    for phi, theta_candidates, world_pts in plates.iter_local_lattice(np.eye(3), spacing_rad=grid_spacing_rad):
        idx = sampler.indices(world_pts)
        rotated = _rotate(world_pts, view_rotation)
        xy = _project_points(projection, rotated)
        xy_chunks.append(xy)
        elev_chunks.append(all_elevation[idx])
        owner_chunks.append(all_owner[idx])
        lake_chunks.append(all_lake_depth[idx])
        glacier_chunks.append(all_glacier_depth[idx])
        if all_lake_cap is not None:
            xyz_chunks.append(world_pts)
            cap_chunks.append(all_lake_cap[idx])
        volcano_chunks.append(all_is_volcano[idx])
        # Not a persisted per-node field like the others above (see HydrologyFields.is_sea's
        # own comment) -- resampled straight from the hydrology cache per chunk, the same
        # hydrology.sample_is_sea used for the Biome grid (_biome_fields).
        sea_chunks.append(hydrology.sample_is_sea(world, world_pts, np.zeros(len(world_pts), dtype=bool)))
        hillshade_chunks.append(all_hillshade[idx] if all_hillshade is not None else np.ones(len(world_pts)))
        if all_terrain_relief is not None:
            terrain_chunks.append(all_terrain_relief[idx])

        _, center_lon = geometry.xyz_to_latlon(rotated)
        half_dtheta = grid_spacing_rad / max(np.cos(phi), 1e-3) / 2
        half_dphi = grid_spacing_rad / 2

        corner_steps = []
        for dphi_sign in (1.0, -1.0):
            for dtheta_sign in (1.0, -1.0):
                corner_local = geometry.local_xyz(
                    np.full_like(theta_candidates, phi + dphi_sign * half_dphi),
                    theta_candidates + dtheta_sign * half_dtheta,
                )
                corner_xy = _project_offset(projection, _rotate(corner_local, view_rotation), center_lon)
                corner_steps.append(corner_xy - xy)

        hw_chunks.append(np.max([np.abs(s[:, 0]) for s in corner_steps], axis=0))
        hh_chunks.append(np.max([np.abs(s[:, 1]) for s in corner_steps], axis=0))

    result = (
        np.concatenate(xy_chunks, axis=0),
        np.concatenate(elev_chunks, axis=0),
        np.concatenate(owner_chunks, axis=0),
        np.concatenate(lake_chunks, axis=0),
        np.concatenate(glacier_chunks, axis=0),
        np.concatenate(volcano_chunks, axis=0),
        np.concatenate(sea_chunks, axis=0),
        np.concatenate(hw_chunks, axis=0),
        np.concatenate(hh_chunks, axis=0),
        np.concatenate(hillshade_chunks, axis=0),
    )
    if include_terrain_relief:
        result = result + (np.concatenate(terrain_chunks, axis=0),)
    if include_surface_ice:
        xyz = np.concatenate(xyz_chunks)
        ocean = hydrology.sample_is_ocean(world, xyz, result[1] <= world.sea_level_m)
        ice = _surface_ice(
            world, climate.optional_climate(world), xyz, result[1], result[4],
            result[3], np.concatenate(cap_chunks), ocean, smooth_sea_ice=smooth_sea_ice,
        )
        result = result + (ice,)
    return result


@functools.lru_cache(maxsize=8)
def _biome_grid(height: int, width: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """climate.py's `_build_grid` lat/lon/world_xyz construction (row 0 = north pole,
    increasing southward; column increasing eastward, wrapping), at the render grid's own
    (finer) shape -- see BIOME_GRID_HEIGHT/WIDTH.

    Pure function of (height, width), so it's `lru_cache`d -- every renderer rebuilds the
    same lat/lon/xyz arrays for a given grid size, and across animation frames the size never
    changes. Callers treat the returned arrays as read-only."""
    return climate._build_grid(height, width)


def _bilinear_resample(
    field: np.ndarray, src_lat_deg: np.ndarray, src_lon_deg: np.ndarray, dst_lat_deg: np.ndarray, dst_lon_deg: np.ndarray
) -> np.ndarray:
    """Upsamples a coarse (H, W) equirectangular field onto a finer (H2, W2) lat/lon grid by
    bilinear interpolation -- gives the Biome/Combined views' render grid (see
    BIOME_GRID_HEIGHT/WIDTH) a smoothly-varying temperature/precipitation field instead of
    climate.py's native grid's hard 2-degree cell boundaries, without re-running the
    simulation at a finer resolution. `src_lat_deg`/`src_lon_deg` are assumed uniformly
    spaced (true of climate.py's `_build_grid`, the only source this is ever called with).
    Latitude is clamped at the poles (not periodic); longitude wraps (periodic, matching the
    sphere's own topology) -- handled with explicit row/column index math rather than a
    generic scipy.interpolate call specifically so the two axes can differ that way. Keep
    this index convention in sync with `sea_ice._bilinear_sample_points`."""
    src_h, src_w = field.shape
    row_step = 180.0 / src_h
    row_f = np.clip((90.0 - dst_lat_deg) / row_step - 0.5, 0, src_h - 1)
    row0 = np.floor(row_f).astype(int)
    row1 = np.clip(row0 + 1, 0, src_h - 1)
    row_t = (row_f - row0)[:, None]

    col_step = 360.0 / src_w
    lon_norm = ((dst_lon_deg + 180.0) % 360.0) - 180.0
    col_f = (lon_norm + 180.0) / col_step - 0.5
    col0 = np.floor(col_f).astype(int) % src_w
    col1 = (col0 + 1) % src_w
    col_t = (col_f - np.floor(col_f))[None, :]

    f00 = field[np.ix_(row0, col0)]
    f01 = field[np.ix_(row0, col1)]
    f10 = field[np.ix_(row1, col0)]
    f11 = field[np.ix_(row1, col1)]
    top = f00 * (1 - col_t) + f01 * col_t
    bot = f10 * (1 - col_t) + f11 * col_t
    return top * (1 - row_t) + bot * row_t


def _biome_fields(
    world: World, grid_h: int, grid_w: int, *, smooth_sea_ice: bool = True,
    current: climate.ClimateFields | None = None,
):
    """The fine equirectangular grid shared by the Biome and Combined views: elevation/lake
    depth/glacier depth are a fresh nearest-node resample of the actual plate data at this
    grid's resolution (the same cKDTree technique _render_grid_arrays already uses for the
    Elevation/Plates views, via the same plates.collect_all_* helpers), so land/ocean/lake/
    glacier all line up with the Elevation view's own at matching detail; temperature/
    precipitation are bilinearly upsampled (_bilinear_resample) from climate.py's own
    coarser, fixed-shape simulation grid (see climate.compute_climate_cached) rather than
    resimulated at this resolution. Returns (lat_deg (H,), lon_deg (W,), world_xyz (H,W,3),
    elevation_m, is_ocean, air_temperature_c, ocean_temperature_c, precipitation_mm,
    lake_depth, surface_ice, is_sea, hillshade), all aligned to (H, W) besides the first three.
    channel_depth/channel_width aren't among them -- see _render_grid_arrays' own docstring
    for why there's nothing left downstream to resample them for. Unlike lake_depth/
    glacier_depth, `is_sea` isn't a
    persisted per-node field on the plates themselves -- it's `lakes._classify_tier`'s own
    per-step read, resampled from the hydrology cache the same way `is_ocean` already is
    (`hydrology.sample_is_sea`, same one-step-stale tolerance and all-False fallback);
    `hillshade` likewise isn't persisted -- see `_hillshade_for_world`'s own docstring --
    resampled here with the same nearest-node `idx` every other per-cell field uses (all-1.0,
    i.e. unlit-neutral, wherever there's no node cloud to compute it from)."""
    lat_deg, lon_deg, world_xyz = _biome_grid(grid_h, grid_w)
    flat_xyz = world_xyz.reshape(-1, 3)
    shape = (grid_h, grid_w)

    node_cloud = _sampled_cloud(world)
    if node_cloud is None:
        elevation_m = np.zeros(shape)
        is_ocean = np.ones(shape, dtype=bool)
        lake_depth = np.zeros(shape)
        glacier_depth = np.zeros(shape)
        lake_cap = np.zeros(shape)
        is_sea = np.zeros(shape, dtype=bool)
        hillshade = np.ones(shape)
    else:
        all_points, all_elevation, _owner, sampler = node_cloud
        all_lake_depth = _display_lake_depth(world)
        all_lake_cap = _display_lake_ice(world)
        all_glacier_depth = _grounded_glacier_depth(world, all_points, all_elevation)
        all_hillshade = _hillshade_for_world(world, all_glacier_depth)
        idx = sampler.indices(flat_xyz)
        elevation_m = all_elevation[idx].reshape(shape)
        lake_depth = all_lake_depth[idx].reshape(shape)
        lake_cap = all_lake_cap[idx].reshape(shape)
        glacier_depth = all_glacier_depth[idx].reshape(shape)
        hillshade = all_hillshade[idx].reshape(shape) if all_hillshade is not None else np.ones(shape)
        # Connectivity-aware: an enclosed interior pit below sea level renders as lake/land, not
        # as ocean (and so no longer as an Intertidal Zone). See hydrology.connected_ocean_mask.
        is_ocean = hydrology.sample_is_ocean(world, world_xyz, elevation_m <= world.sea_level_m)
        is_sea = hydrology.sample_is_sea(world, world_xyz, np.zeros(shape, dtype=bool))

    fields = current if current is not None else climate.require_climate(world)
    air_temp = _bilinear_resample(fields.air_temperature_c, fields.lat_deg, fields.lon_deg, lat_deg, lon_deg)
    ocean_temp = _bilinear_resample(fields.ocean_temperature_c, fields.lat_deg, fields.lon_deg, lat_deg, lon_deg)
    precip = _bilinear_resample(fields.precipitation_mm, fields.lat_deg, fields.lon_deg, lat_deg, lon_deg)

    ice = _surface_ice(
        world, fields, world_xyz, elevation_m, glacier_depth, lake_depth, lake_cap, is_ocean,
        smooth_sea_ice=smooth_sea_ice, lat_deg=lat_deg, ocean_temperature_c=ocean_temp,
    )
    return (
        lat_deg, lon_deg, world_xyz, elevation_m, is_ocean, air_temp, ocean_temp, precip,
        lake_depth, ice, is_sea, hillshade,
    )


def _resource_fields(world: World, grid_h: int, grid_w: int):
    """Fine equirectangular grid (same shape/construction as _biome_fields, see _biome_grid)
    for the Resources/Soil Quality views: coal/oil-gas/mineral deposit richness and soil
    depth/mineral-content/organic-content, each a fresh nearest-node resample of the actual
    plate data (plates.collect_all_* helpers) -- these views need none of climate.py's own
    fields, unlike Biome/Combined, so this is a separate, narrower resample rather than
    bloating _biome_fields' own return shape for views that don't need it. Both node-cloud
    fields (unlike climate.py's) are always defined, even before the first step -- soil/
    resources simply read as all-zero/barren then, same as any other freshly generated
    world's persistent fields (channel_depth, silt_depth, ...)."""
    lat_deg, lon_deg, world_xyz = _biome_grid(grid_h, grid_w)
    flat_xyz = world_xyz.reshape(-1, 3)
    shape = (grid_h, grid_w)

    node_cloud = _sampled_cloud(world)
    if node_cloud is None:
        z = np.zeros(shape)
        return lat_deg, lon_deg, world_xyz, np.ones(shape, dtype=bool), z, z, z, z, z, z

    _all_points, all_elevation, _owner, sampler = node_cloud
    idx = sampler.indices(flat_xyz)
    is_ocean = hydrology.sample_is_ocean(world, world_xyz, (all_elevation[idx].reshape(shape)) <= world.sea_level_m)

    def resample(collector) -> np.ndarray:
        return collector(world.plates)[idx].reshape(shape)

    soil_depth = resample(plates.collect_all_soil_depth)
    soil_mineral = resample(plates.collect_all_soil_mineral_content)
    soil_organic = resample(plates.collect_all_soil_organic_content)
    coal = resample(plates.collect_all_coal_deposit)
    oil_gas = resample(plates.collect_all_oil_gas_deposit)
    mineral = resample(plates.collect_all_mineral_deposit)
    return lat_deg, lon_deg, world_xyz, is_ocean, soil_depth, soil_mineral, soil_organic, coal, oil_gas, mineral


def _fit_view(all_xy: np.ndarray, width: int, height: int, padding_px: float) -> tuple[float, float, float]:
    """`(scale, offset_x, offset_y)` that fit projected points `all_xy` (N, 2) inside the
    image, `padding_px` from every edge, centred (see `_to_pixels`)."""
    min_x, min_y = all_xy.min(axis=0)
    max_x, max_y = all_xy.max(axis=0)
    data_w = max(max_x - min_x, 1e-9)
    data_h = max(max_y - min_y, 1e-9)
    scale = min((width - 2 * padding_px) / data_w, (height - 2 * padding_px) / data_h)
    offset_x = width / 2 - scale * (min_x + max_x) / 2
    offset_y = height / 2 + scale * (min_y + max_y) / 2
    return scale, offset_x, offset_y


@functools.lru_cache(maxsize=None)
def _sphere_extent(projection: str) -> np.ndarray:
    """The full sphere's projected bounding box, `[[min_x, min_y], [max_x, max_y]]`, sampled on
    the same 1-degree lat/lon lattice rotation.ts's computeExtent uses, so a fit to it matches
    the frontend's render transform. A grid's cell centres stop half a cell short of the poles
    and the antimeridian, so fitting them instead left climate views a few pixels off what the
    frontend unprojects clicks with (#497)."""
    lat, lon = np.meshgrid(np.radians(np.linspace(-90.0, 90.0, 181)), np.radians(np.linspace(-180.0, 180.0, 361)))
    x, y = projections.project(projection, lat, lon)
    return np.array([[x.min(), y.min()], [x.max(), y.max()]])


def _fit_and_project_sphere(
    flat_xyz: np.ndarray, projection: str, view_rotation: np.ndarray, width: int, height: int, padding_px: float,
) -> tuple[np.ndarray, np.ndarray, float, float, float]:
    """Fits the view's scale/offset to a full sphere's projected extent (identical regardless
    of rotation -- rotation only permutes which physical points land at which lat/lon, never
    changes the set of lat/lon values a full sphere covers) and projects `flat_xyz` (N, 3) to
    pixel-space `centers` (N, 2). Shared by `_project_climate_grid`'s (H, W) equirectangular
    grid and `_project_healpix_grid`'s flat (npix,) HEALPix point cloud, so every view places
    the sphere identically and never rescales or re-centers relative to one another when the
    user switches views."""
    flat_xy = _project_points(projection, _rotate(flat_xyz, view_rotation))

    scale, offset_x, offset_y = _fit_view(_sphere_extent(projection), width, height, padding_px)

    centers = _to_pixels(scale, offset_x, offset_y, flat_xy)
    return centers, flat_xy, scale, offset_x, offset_y


# Small ring of recently-computed `_project_climate_grid` results. The projection geometry is
# a pure function of (grid size, projection, view rotation, output dimensions, padding) -- none
# of which change across the frames of an animation or across a static-camera re-render -- yet
# rebuilding it runs ~8 full-grid projection passes (each a 30-iteration Newton solve over the
# whole 1.28 M-point grid). Keyed on the exact rotation bytes so a new-but-equal rotation array
# still hits. Cleared wholesale rather than LRU-evicted since it never holds more than a couple
# of live entries in practice. See docs/profiling.md.
_PROJECT_GRID_CACHE: dict = {}
_PROJECT_GRID_CACHE_MAXSIZE = 8


def _project_climate_grid(
    lat_deg: np.ndarray, lon_deg: np.ndarray, world_xyz: np.ndarray,
    projection: str, view_rotation: np.ndarray, width: int, height: int, padding_px: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float]:
    """Projects a full-sphere equirectangular (H, W, 3) grid to pixel space: fits the view's
    scale/offset to the whole sphere's projected extent via `_fit_and_project_sphere`, then
    returns each cell's pixel center and its per-cell axis-aligned half-extent in pixels
    (corner-based, not edge-midpoint-based -- see _render_grid_arrays' own docstring for why
    that's required once the view can rotate). Shared by every CLIMATE_VIEWS renderer and the
    Biome/Combined views' own finer grid (see BIOME_GRID_HEIGHT/WIDTH) so they all place the
    sphere identically and never rescale or re-center relative to one another when the user
    switches views.

    `lat_deg`/`lon_deg`/`world_xyz` are always a `_biome_grid(grid_h, grid_w)` result (every
    call site builds them that way), so the output is fully determined by grid size + the
    scalar/string/rotation args -- which is what `_PROJECT_GRID_CACHE` keys on. Result arrays
    are treated as read-only by callers."""
    grid_h, grid_w = world_xyz.shape[:2]
    key = (
        grid_h, grid_w, projection, np.asarray(view_rotation).tobytes(),
        int(width), int(height), round(float(padding_px), 6),
    )
    cached = _PROJECT_GRID_CACHE.get(key)
    if cached is not None:
        return cached
    result = _compute_projected_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px
    )
    if len(_PROJECT_GRID_CACHE) >= _PROJECT_GRID_CACHE_MAXSIZE:
        _PROJECT_GRID_CACHE.clear()
    _PROJECT_GRID_CACHE[key] = result
    return result


def _compute_projected_climate_grid(
    lat_deg: np.ndarray, lon_deg: np.ndarray, world_xyz: np.ndarray,
    projection: str, view_rotation: np.ndarray, width: int, height: int, padding_px: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float, float, float]:
    """Uncached body of `_project_climate_grid` -- see that function's docstring."""
    grid_h, grid_w = world_xyz.shape[:2]
    flat_xyz = world_xyz.reshape(-1, 3)

    centers, flat_xy, scale, offset_x, offset_y = _fit_and_project_sphere(
        flat_xyz, projection, view_rotation, width, height, padding_px
    )

    xy_grid = flat_xy.reshape(grid_h, grid_w, 2)
    _, center_lon_grid = geometry.xyz_to_latlon(_rotate(flat_xyz, view_rotation))
    center_lon_grid = center_lon_grid.reshape(grid_h, grid_w)

    half_dlat_deg = 180.0 / grid_h / 2
    half_dlon_deg = 360.0 / grid_w / 2
    lat_grid_deg = np.repeat(lat_deg[:, None], grid_w, axis=1)
    lon_grid_deg = np.repeat(lon_deg[None, :], grid_h, axis=0)

    def _corner_xy(dlat: float, dlon: float) -> np.ndarray:
        xyz = geometry.latlon_to_xyz(np.radians(lat_grid_deg + dlat), np.radians(lon_grid_deg + dlon))
        rotated = _rotate(xyz.reshape(-1, 3), view_rotation)
        return _project_offset(projection, rotated, center_lon_grid.reshape(-1)).reshape(grid_h, grid_w, 2)

    corner_steps = [
        _corner_xy(dlat_sign * half_dlat_deg, dlon_sign * half_dlon_deg) - xy_grid
        for dlat_sign in (1.0, -1.0)
        for dlon_sign in (1.0, -1.0)
    ]
    half_w = np.max([np.abs(s[..., 0]) for s in corner_steps], axis=0).reshape(-1) * scale * CELL_OVERLAP_FACTOR
    half_h = np.max([np.abs(s[..., 1]) for s in corner_steps], axis=0).reshape(-1) * scale * CELL_OVERLAP_FACTOR

    return centers, half_w, half_h, scale, offset_x, offset_y


def _project_healpix_grid(
    grid: "healpix_grid.HealpixGrid", projection: str, view_rotation: np.ndarray, width: int, height: int, padding_px: float,
) -> tuple[np.ndarray, float, float, float, float]:
    """First pass for HEALPix fields. Equal-area squares keep small cells visible.
    Near the poles and seams their projected footprints leave gaps, which
    _fill_sphere resolves from the underlying grid (#502).
    """
    centers, _, scale, offset_x, offset_y = _fit_and_project_sphere(
        grid.world_xyz, projection, view_rotation, width, height, padding_px
    )
    pixel_area_sr = grid.pixel_area_m2 / grid.planet_radius_m**2
    angular_radius_rad = np.sqrt(pixel_area_sr / np.pi)
    # A half-width above 0.5 keeps both rounded bounds distinct, even at ties (#1109).
    half_px = max(0.51, float(scale * angular_radius_rad * CELL_OVERLAP_FACTOR))
    return centers, half_px, scale, offset_x, offset_y


def _plate_tectonics(projection: str, plate, view_rotation: np.ndarray) -> dict:
    """Pole marker, rotation arc, and boundary outline for a plate -- everything the
    "Plates"/"Plates (details)" views draw besides the elevation-fill/node dots. `pole_xyz`
    inside `rotation_arc` is deliberately left in the *true* (un-rotated) frame -- it's
    combined with `omega` (also true-frame) for tangent/sweep-direction geometry in
    _draw_rotation_arc, which applies `view_rotation` itself at the point each of those
    intermediate points gets projected, same as everywhere else in this module."""
    speed = float(np.linalg.norm(plate.omega))

    pole = None
    rotation_arc = None
    if speed > 1e-15:
        # The true Euler pole -- real rotation axes are frequently nowhere near the plate
        # they belong to (this is physically normal, not a bug), so this can land anywhere
        # on the map. The pole marker is colored by plate (see render_png) specifically so
        # it still reads as "belonging to" the right plate even when it's drawn far away.
        pole_xyz = plate.omega / speed
        pole = _project_points(projection, _rotate(pole_xyz[None, :], view_rotation))[0]

        max_rate = mantle.rate_for_radius(
            mantle.MAX_PLATE_RATE,
            float(getattr(plate, "planet_radius_m", mantle.PLANET_RADIUS_M)) / 1000.0,
        )
        intensity = np.clip(speed / max_rate, 0.3, 1.0)
        rotation_arc = {
            "pole_xyz": pole_xyz,
            "omega": plate.omega,
            "extent_deg": ARC_MIN_EXTENT_DEG + intensity * (ARC_MAX_EXTENT_DEG - ARC_MIN_EXTENT_DEG),
        }

    outline_world = plate.get_bounding_polygon()
    boundary = _project_points(projection, _rotate(outline_world, view_rotation)) if len(outline_world) > 0 else np.zeros((0, 2))

    return {"pole": pole, "rotation_arc": rotation_arc, "boundary": boundary}


def _to_pixels(scale: float, offset_x: float, offset_y: float, xy: np.ndarray) -> np.ndarray:
    """(N, 2) projected coords -> (N, 2) pixel coords. y is flipped: projected y grows
    "up" (north), image y grows down, same as MapCanvas.tsx's old toPixel."""
    px = scale * xy[:, 0] + offset_x
    py = -scale * xy[:, 1] + offset_y
    return np.stack([px, py], axis=-1)


def _fill_rects_kernel(
    pixels: np.ndarray, x0: np.ndarray, x1: np.ndarray, y0: np.ndarray, y1: np.ndarray, colors: np.ndarray
) -> None:
    """Paint in input order so overlapping cells retain last-write-wins semantics.

    Rust handles the usual contiguous uint8 buffer. This NumPy fallback also supports
    other dtypes and strided buffers when Rust is disabled or unavailable (#1043).
    """
    for i in range(x0.shape[0]):
        if x1[i] > x0[i] and y1[i] > y0[i]:
            pixels[y0[i]:y1[i], x0[i]:x1[i]] = colors[i]


def _fill_rects(
    pixels: np.ndarray, centers: np.ndarray, half_w, half_h, colors: np.ndarray,
    *, coverage: np.ndarray | None = None,
) -> None:
    """Fills each point's axis-aligned rectangle (centers[i] +/- (half_w, half_h)) directly
    into the pixel buffer (see `_fill_rects_kernel`). Used for both the render-grid cells and
    (in "Plates (details)") the per-node dots -- at tens of thousands of points, painting each
    rect directly is far cheaper than one Pillow draw call per point."""
    if len(centers) == 0:
        return
    height, width, channels = pixels.shape
    half_w = np.broadcast_to(np.asarray(half_w, dtype=float), (len(centers),))
    half_h = np.broadcast_to(np.asarray(half_h, dtype=float), (len(centers),))
    x0 = np.clip(np.round(centers[:, 0] - half_w).astype(np.intp), 0, width)
    x1 = np.clip(np.round(centers[:, 0] + half_w).astype(np.intp), 0, width)
    y0 = np.clip(np.round(centers[:, 1] - half_h).astype(np.intp), 0, height)
    y1 = np.clip(np.round(centers[:, 1] + half_h).astype(np.intp), 0, height)
    # `colors` reaches here as (N, channels) in assorted dtypes (uint8 lookups, int64 from
    # np.where on RGB tuples, float blends) -- normalize to the buffer's dtype and layout once
    # so the kernel is a single specialization.
    colors = np.ascontiguousarray(colors).reshape(len(centers), -1).astype(pixels.dtype, copy=False)
    if coverage is not None:
        # Use exactly the same rounded bounds. A valid cell can have the background colour.
        _render_rust.fill_rects(coverage, x0, x1, y0, y1, np.ones((len(centers), 1), dtype=np.uint8))
    if pixels.dtype == np.uint8 and pixels.flags["C_CONTIGUOUS"]:
        _render_rust.fill_rects(pixels, x0, x1, y0, y1, colors)
        return
    _fill_rects_kernel(pixels, x0, x1, y0, y1, colors)


def _fill_sphere(
    pixels: np.ndarray, centers: np.ndarray, half_w, half_h, colors: np.ndarray,
    projection: str, view_rotation: np.ndarray,
    grid: healpix_grid.HealpixGrid | tuple[int, int] | np.ndarray,
    *, lattice_fit: tuple[float, float, float] | None = None,
) -> np.ndarray:
    """Paint a continuous flat map and return its pixel-centre outline (#502).

    Retain the original rectangle order wherever it painted a cell. At a pole or
    longitude seam the centre of a missing cell can be far away on the page, so
    recover its colour on the sphere before adding strokes or blurring the map.
    """
    height, width = pixels.shape[:2]
    # Both passes use flat cell indices, even for a grid of colours (#1420).
    colors = np.asarray(colors).reshape(len(centers), pixels.shape[2])
    coverage = np.zeros((height, width, 1), dtype=np.uint8)
    _fill_rects(pixels, centers, half_w, half_h, colors, coverage=coverage)

    extent = _sphere_extent(projection)
    scale, cx, cy = _fit_view(extent, width, height, PADDING_PX * width / REFERENCE_WIDTH_PX)
    x = (np.arange(width) + 0.5 - cx) / scale
    y = (cy - np.arange(height) - 0.5) / scale
    lat, limit = projections.flat_row(projection, y)
    # Include centres exactly on the outline despite roundoff in the inverse (#502).
    eps = 1e-12
    inside = (np.abs(y) <= extent[1, 1] + eps)[:, None] & (np.abs(x) <= limit[:, None] + eps)
    rows, cols = np.nonzero(inside & (coverage[:, :, 0] == 0))
    if not len(rows):
        return inside

    # The plate lattice has a different number of samples per row. Its projected
    # coordinates already include the view rotation, so query it in that frame.
    if isinstance(grid, np.ndarray):
        # Plate maps fit the points they draw. Only the coverage mask uses the
        # full extent, so a repaired colour lines up with its painted neighbours.
        assert lattice_fit is not None
        scale, cx, cy = lattice_fit
        x = (np.arange(width) + 0.5 - cx) / scale
        lat, limit = projections.flat_row(projection, (cy - np.arange(height) - 0.5) / scale)
        point_lat, point_limit = projections.flat_row(projection, grid[:, 1])
        tree = SpatialIndex(geometry.latlon_to_xyz(point_lat, np.pi * grid[:, 0] / point_limit))

    batch = 65536
    for start in range(0, len(rows), batch):
        r, c = rows[start:start + batch], cols[start:start + batch]
        xyz = geometry.latlon_to_xyz(lat[r], np.pi * x[c] / limit[r])
        if isinstance(grid, np.ndarray):
            _, indices = tree.query(xyz)
        else:
            true_lat, true_lon = geometry.xyz_to_latlon(xyz @ view_rotation)
            if isinstance(grid, tuple):
                i, j = climate.grid_cell_indices(np.degrees(true_lat), np.degrees(true_lon), grid)
                indices = i * grid[1] + j
            else:
                indices = grid.ang2pix(true_lon, true_lat)
        pixels[r, c] = colors[indices]
    return inside


def _stroke_robust_loop(draw: ImageDraw.ImageDraw, pixel_pts: np.ndarray, color: tuple[int, int, int], width_px: float) -> None:
    """A plate's live outline (Plate.outline_world) is built from many short consecutive
    hops, but a plate whose local frame happens to put its own pole -- or the map
    projection's antimeridian -- inside its territory can still produce one or two segments
    that are wildly longer than the rest once projected. Rather than draw those as a
    straight line across the map, break the path there: find the typical (median) segment
    length for this loop and skip drawing anything far longer than that."""
    n = len(pixel_pts)
    if n < 2:
        return
    next_pts = np.roll(pixel_pts, -1, axis=0)
    seg_lengths = np.hypot(*(next_pts - pixel_pts).T)
    median = float(np.median(seg_lengths))
    break_threshold = max(median * 6, 20)
    line_width = max(int(round(width_px)), 1)
    for i in range(n):
        if seg_lengths[i] <= break_threshold:
            draw.line([tuple(pixel_pts[i]), tuple(next_pts[i])], fill=color, width=line_width)


def _draw_arrow_head(draw: ImageDraw.ImageDraw, tip: np.ndarray, direction: np.ndarray, color, length_px: float) -> None:
    """A small filled triangle at `tip`, pointing along the (already unit-length)
    `direction`, in pixel space."""
    angle = np.arctan2(direction[1], direction[0])
    p1 = tip - length_px * np.array([np.cos(angle - np.pi / 6), np.sin(angle - np.pi / 6)])
    p2 = tip - length_px * np.array([np.cos(angle + np.pi / 6), np.sin(angle + np.pi / 6)])
    draw.polygon([tuple(tip), tuple(p1), tuple(p2)], fill=color)


def _draw_rotation_arc(
    draw: ImageDraw.ImageDraw,
    projection: str,
    arc_info: dict,
    scale: float,
    offset_x: float,
    offset_y: float,
    pixel_scale: float,
    view_rotation: np.ndarray,
) -> None:
    """A fixed-radius arc around the pole marker, swept in the plate's actual rotational
    direction (see below) by an angle representing its rotation rate (arc_info["extent_deg"],
    set in _plate_tectonics), with an arrowhead at the moving end -- replaces the old
    straight velocity arrow from the plate's seed point. Centering it on the pole (a single
    already-projected point, unlike the old arrow's separately-projected endpoint) also
    means it can no longer straddle a projection discontinuity the way the old arrow
    occasionally did near the antimeridian.

    **Sweep direction.** Image y grows down and projections aren't guaranteed to preserve
    on-screen handedness, so "clockwise" can't just be assumed from the sign of omega --
    it's measured directly: take a point near the pole, find its true tangential velocity
    (omega x point, the same formula boundary.py's closing_rate uses elsewhere), project
    both the point and a small step along that velocity into pixel space, and see whether
    the angle (around the pole, in PIL's arc-angle convention) increased or decreased.
    """
    pole_xyz = arc_info["pole_xyz"]
    omega = arc_info["omega"]
    extent_deg = arc_info["extent_deg"]

    pole_px = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(pole_xyz[None, :], view_rotation)))[0]

    helper = np.array([1.0, 0.0, 0.0]) if abs(pole_xyz[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    tangent_dir = geometry.normalize(np.cross(pole_xyz, helper))
    near_point = np.cos(ARC_DIRECTION_SAMPLE_RAD) * pole_xyz + np.sin(ARC_DIRECTION_SAMPLE_RAD) * tangent_dir
    velocity = np.cross(omega, near_point)
    if np.linalg.norm(velocity) < 1e-15:
        return
    step_point = geometry.normalize(near_point + 1e-4 * velocity)

    near_px = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(near_point[None, :], view_rotation)))[0]
    step_px = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(step_point[None, :], view_rotation)))[0]

    angle_near = np.degrees(np.arctan2(near_px[1] - pole_px[1], near_px[0] - pole_px[0]))
    angle_step = np.degrees(np.arctan2(step_px[1] - pole_px[1], step_px[0] - pole_px[0]))
    delta = ((angle_step - angle_near + 180) % 360) - 180  # signed shortest angular step

    radius = ARC_RADIUS_PX * pixel_scale
    if delta >= 0:
        start_deg, end_deg, head_angle, tangent_sign = angle_near, angle_near + extent_deg, angle_near + extent_deg, 1.0
    else:
        start_deg, end_deg, head_angle, tangent_sign = angle_near - extent_deg, angle_near, angle_near - extent_deg, -1.0

    color = (255, 255, 255)
    bbox = [pole_px[0] - radius, pole_px[1] - radius, pole_px[0] + radius, pole_px[1] + radius]
    draw.arc(bbox, start_deg, end_deg, fill=color, width=max(int(round(ARC_LINE_WIDTH_PX * pixel_scale)), 1))

    head_rad = np.radians(head_angle)
    head_px = pole_px + radius * np.array([np.cos(head_rad), np.sin(head_rad)])
    tangent_px = tangent_sign * np.array([-np.sin(head_rad), np.cos(head_rad)])
    _draw_arrow_head(draw, head_px, tangent_px, color, ARROWHEAD_LENGTH_PX * pixel_scale)


# Super arrows (#805): a few long arrows along the prevailing flow, found by
# flow_arrows.trace_flow_arrows, in place of one short arrow per sampled cell. Body widths
# are pixels at REFERENCE_WIDTH_PX, scaled by speed between the two bounds (square root, so
# a slow arrow is still readable next to a jet).
FLOW_ARROW_BODY_MIN_PX = 1.6
FLOW_ARROW_BODY_MAX_PX = 4.6
# The body tapers from this fraction of its full width at the tail to full width over the
# first FLOW_ARROW_TAPER_FRACTION of its length, so a run reads as starting thin and
# swelling toward the head.
FLOW_ARROW_TAIL_WIDTH_FRACTION = 0.25
FLOW_ARROW_TAPER_FRACTION = 0.6
# The head is a triangle with its point at the tip and its flat base further out than the
# body on both sides. Sizes are multiples of the body's full width, with a floor so a thin
# arrow still gets a visible head.
FLOW_ARROW_HEAD_LENGTH_RATIO = 3.0
FLOW_ARROW_HEAD_HALF_WIDTH_RATIO = 1.5
FLOW_ARROW_HEAD_MIN_LENGTH_PX = 7.0
FLOW_ARROW_HEAD_MAX_FRACTION = 0.35  # of the arrow's on-screen length
# A dark halo under each arrow keeps it legible where it crosses land or a light swell ring.
FLOW_ARROW_HALO_PX = 1.2
FLOW_ARROW_HALO_RGBA = (6, 10, 24, 170)
# PIL draws polygons without anti-aliasing, so arrows go on a layer this many times larger
# and are shrunk onto the map, which smooths their edges. Above
# FLOW_ARROW_SUPERSAMPLE_MAX_PIXELS (a 1920x1080 frame, or a globe's wider Behrmann source)
# the factor drops to FLOW_ARROW_SUPERSAMPLE_LARGE: at 3840x1920 the layer adds about 630 MB
# of peak memory at 3x against 320 MB at 2x, and MP4 export renders many such frames, while
# edges at that size need less smoothing.
FLOW_ARROW_SUPERSAMPLE = 3
FLOW_ARROW_SUPERSAMPLE_LARGE = 2
FLOW_ARROW_SUPERSAMPLE_MAX_PIXELS = 1920 * 1080
SWELL_MARKER_RADIUS_PX = 4.0
WIND_ARROW_COLOR = (230, 230, 255)
# Ocean current arrows are colored by the actual sea-surface temperature sampled along
# each streamline (cold blue at -2 C through teal at 14 C to warm red at 27 C), so
# freezing polar currents never appear red solely because they angle poleward (#234).
CURRENT_SST_COLOR_STOPS: tuple[tuple[float, tuple[int, int, int]], ...] = (
    (-2.0, (70, 150, 255)),
    (6.0, (90, 210, 235)),
    (14.0, (120, 225, 180)),
    (21.0, (255, 195, 95)),
    (27.0, (255, 95, 65)),
)
NEUTRAL_CURRENT_COLOR = (120, 222, 204)  # fallback when no SST grid is available (#1132)
CLIMATE_OCEAN_BACKDROP_RGB = np.array([18, 28, 55], dtype=np.uint8)
CLIMATE_LAND_BACKDROP_RGB = np.array([40, 46, 34], dtype=np.uint8)


def _split_at_seams(px: np.ndarray, width_px: float) -> list[np.ndarray]:
    """Cut a projected polyline where one step jumps across the map, which happens where the
    path crosses the projection's seam (the antimeridian of the current view)."""
    if len(px) < 2:
        return [px]
    seg = np.hypot(*np.diff(px, axis=0).T)
    threshold = max(20.0 * float(np.median(seg)), 0.1 * width_px)
    cuts = np.flatnonzero(seg > threshold) + 1
    return [piece for piece in np.split(px, cuts) if len(piece) >= 2]


def _tapered_body(piece: np.ndarray, start_s: float, end_s: float, total_s: float, body_px: float, pad_px: float) -> np.ndarray | None:
    """Polygon for the part of a polyline `piece` (whose first point is `start_s` pixels along
    the whole arrow) that lies before `end_s`, with the half-width taper from the tail."""
    seg = np.hypot(*np.diff(piece, axis=0).T)
    s = start_s + np.concatenate([[0.0], np.cumsum(seg)])
    keep = s <= end_s
    if np.count_nonzero(keep) < 2:
        return None
    pts, s = piece[keep], s[keep]
    tangent = np.gradient(pts, axis=0)
    tangent /= np.maximum(np.hypot(tangent[:, 0], tangent[:, 1]), 1e-9)[:, None]
    normal = np.stack([-tangent[:, 1], tangent[:, 0]], axis=-1)
    ramp = np.clip(s / max(FLOW_ARROW_TAPER_FRACTION * total_s, 1e-9), 0.0, 1.0)
    ramp = ramp * ramp * (3 - 2 * ramp)  # smoothstep, so the taper has no visible kink
    half = 0.5 * body_px * (FLOW_ARROW_TAIL_WIDTH_FRACTION + (1 - FLOW_ARROW_TAIL_WIDTH_FRACTION) * ramp) + pad_px
    return np.concatenate([pts + normal * half[:, None], (pts - normal * half[:, None])[::-1]])


def _head_length(body_px: float, min_head_px: float, drawn_px: float) -> float:
    """An arrow head's length: a multiple of the body width, at least `min_head_px`, and at most
    FLOW_ARROW_HEAD_MAX_FRACTION of the `drawn_px` arrow so a short arrow isn't all head."""
    return min(max(FLOW_ARROW_HEAD_LENGTH_RATIO * body_px, min_head_px), FLOW_ARROW_HEAD_MAX_FRACTION * drawn_px)


def _arrow_polygons(pieces: list[np.ndarray], body_px: float, pad_px: float, min_head_px: float) -> list[np.ndarray]:
    """Body and head polygons for one arrow drawn as on-screen `pieces` (tail first), each
    grown outward by `pad_px` (for the halo). A last piece too short to hold the head (an
    arrow ending just past the projection seam) is dropped, so the head goes at the end of
    the piece before it and the arrow keeps its direction."""
    lengths = [float(np.sum(np.hypot(*np.diff(p, axis=0).T))) for p in pieces]
    total = sum(lengths)
    if total <= 0:
        return []
    head_len = _head_length(body_px, min_head_px, total)
    while len(pieces) > 1 and lengths[-1] < head_len:
        pieces, lengths = pieces[:-1], lengths[:-1]
    # The head is capped by the length actually drawn, so size it again once the stub is gone.
    total = sum(lengths)
    head_len = _head_length(body_px, min_head_px, total)
    # The body runs a little into the head so no gap shows at the joint.
    body_end = total - 0.7 * head_len
    polygons = []
    start = 0.0
    for piece, length in zip(pieces, lengths):
        body = _tapered_body(piece, start, body_end, total, body_px, pad_px)
        if body is not None:
            polygons.append(body)
        start += length
    last, last_len = pieces[-1], lengths[-1]
    if last_len < head_len:
        return polygons
    tip = last[-1]
    seg = np.hypot(*np.diff(last, axis=0).T)
    from_tip = np.concatenate([[0.0], np.cumsum(seg[::-1])])[::-1]  # distance to the tip per point
    base = np.array([np.interp(head_len, from_tip[::-1], last[::-1, k]) for k in range(2)])
    direction = tip - base
    direction /= max(float(np.hypot(*direction)), 1e-9)
    normal = np.array([-direction[1], direction[0]])
    half_w = FLOW_ARROW_HEAD_HALF_WIDTH_RATIO * max(body_px, head_len / FLOW_ARROW_HEAD_LENGTH_RATIO) + pad_px
    tip = tip + direction * 2.0 * pad_px
    base = base - direction * pad_px
    polygons.append(np.array([tip, base + normal * half_w, base - normal * half_w]))
    return polygons


def _draw_flow_arrows(
    image: Image.Image,
    arrows: "list[flow_arrows.FlowArrow]",
    colors: list[tuple[int, int, int]],
    projection: str,
    scale: float,
    offset_x: float,
    offset_y: float,
    pixel_scale: float,
    view_rotation: np.ndarray,
) -> Image.Image:
    """Draw super arrows onto `image` (RGB) and return the result (see `flow_arrow_layer`)."""
    if not arrows:
        return image
    layer = flow_arrow_layer(image.size, arrows, colors, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)
    # Lanczos can undershoot even a lighter halo. Keep the standalone arrow and
    # both backdrops above the background in one channel after filtering (#502).
    red = [max(value, BACKGROUND_RGB[0] + 1) for value in range(256)]
    layer = layer.point(red + list(range(256)) * 3)
    return Image.alpha_composite(image.convert("RGBA"), layer).convert("RGB")


def flow_arrow_layer(
    size: tuple[int, int],
    arrows: "list[flow_arrows.FlowArrow]",
    colors: list[tuple[int, int, int]],
    projection: str,
    scale: float,
    offset_x: float,
    offset_y: float,
    pixel_scale: float,
    view_rotation: np.ndarray,
) -> Image.Image:
    """Super arrows on a transparent RGBA layer of `size`: each arrow is a tapered body along
    its spline plus a triangular head, over a dark halo, drawn supersampled and shrunk for
    smooth edges. Halos go down first so no arrow's halo cuts another's body, and faster
    arrows are drawn last so they sit on top. Shared by the standalone Wind/Ocean currents
    views and their map overlays (map_overlays.py, #1132)."""
    width, height = size
    if not arrows:
        return Image.new("RGBA", size, (0, 0, 0, 0))
    ss = FLOW_ARROW_SUPERSAMPLE if width * height <= FLOW_ARROW_SUPERSAMPLE_MAX_PIXELS else FLOW_ARROW_SUPERSAMPLE_LARGE
    layer = Image.new("RGBA", (width * ss, height * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    max_speed = max(a.mean_speed for a in arrows)
    order = np.argsort([a.mean_speed for a in arrows], kind="stable")
    shapes = []
    for i in order:
        arrow = arrows[i]
        px = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(arrow.points_xyz, view_rotation))) * ss
        pieces = _split_at_seams(px, width * ss)
        if not pieces:
            continue
        frac = np.sqrt(arrow.mean_speed / max_speed) if max_speed > 0 else 1.0
        body_px = (FLOW_ARROW_BODY_MIN_PX + (FLOW_ARROW_BODY_MAX_PX - FLOW_ARROW_BODY_MIN_PX) * frac) * pixel_scale * ss
        halo = FLOW_ARROW_HALO_PX * pixel_scale * ss
        min_head = FLOW_ARROW_HEAD_MIN_LENGTH_PX * pixel_scale * ss
        shapes.append((_arrow_polygons(pieces, body_px, halo, min_head), _arrow_polygons(pieces, body_px, 0.0, min_head), colors[i]))
    for halo_polys, _, _ in shapes:
        for poly in halo_polys:
            draw.polygon([tuple(p) for p in poly], fill=FLOW_ARROW_HALO_RGBA)
    for _, fill_polys, color in shapes:
        for poly in fill_polys:
            draw.polygon([tuple(p) for p in poly], fill=(*color, 255))
    return layer.resize(size, Image.Resampling.LANCZOS)


def _current_arrow_colors(
    arrows: "list[flow_arrows.FlowArrow]",
    ocean_temperature_c: np.ndarray | None = None,
) -> list[tuple[int, int, int]]:
    """Color each current arrow by mean actual SST [deg C] along its streamline (#234)."""
    if ocean_temperature_c is None or ocean_temperature_c.size == 0:
        return [NEUTRAL_CURRENT_COLOR] * len(arrows)
    h, w = ocean_temperature_c.shape
    ts = np.array([s[0] for s in CURRENT_SST_COLOR_STOPS], dtype=np.float64)
    cs = np.array([s[1] for s in CURRENT_SST_COLOR_STOPS], dtype=np.float64)
    colors: list[tuple[int, int, int]] = []
    for arrow in arrows:
        lat_rad, lon_rad = geometry.xyz_to_latlon(arrow.points_xyz)
        valid = np.isfinite(lat_rad) & np.isfinite(lon_rad)
        if not valid.any():
            colors.append(NEUTRAL_CURRENT_COLOR)
            continue
        rows, cols = climate.grid_cell_indices(np.degrees(lat_rad[valid]), np.degrees(lon_rad[valid]), (h, w))
        samples = ocean_temperature_c[rows, cols]
        finite = samples[np.isfinite(samples)]
        if finite.size == 0:
            colors.append(NEUTRAL_CURRENT_COLOR)
            continue
        t_mean = float(np.mean(finite))
        rgb = tuple(int(np.clip(round(float(np.interp(t_mean, ts, cs[:, k]))), 0, 255)) for k in range(3))
        colors.append((rgb[0], rgb[1], rgb[2]))
    return colors


def _draw_swell_markers(
    draw: ImageDraw.ImageDraw, swell_xyz: np.ndarray, projection: str, scale: float, offset_x: float, offset_y: float, pixel_scale: float,
    view_rotation: np.ndarray,
) -> None:
    if len(swell_xyz) == 0:
        return
    centers = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(swell_xyz, view_rotation)))
    r = SWELL_MARKER_RADIUS_PX * pixel_scale
    width_px = max(int(round(pixel_scale)), 1)
    for px, py in centers:
        draw.ellipse([px - r, py - r, px + r, py + r], outline=(255, 255, 255), width=width_px)


def _render_climate_view(
    world: World, projection: str, view: str, width: int, height: int, view_rotation: np.ndarray,
    *, smooth_sea_ice: bool = True,
) -> bytes:
    """Draw annual ClimateFields on the seasonal wind grid's HEALPix geometry.

    Scalars and backdrops are projected onto HEALPix cells. Streamlines use the
    geographic wind and current vectors on the latitude–longitude interface.
    The globe samples the facing hemisphere of a Behrmann render.
    """
    from .hydroclimate.climate_wind import cached_wind_grid, wind_nside_for_density

    pixel_scale = _stroke_scale(width)
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    pixels = np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8)

    cfields = climate.require_climate(world)
    grid = cached_wind_grid(wind_nside_for_density(world.climate_density), planet.radius_m(world))
    centers, half_px, scale, offset_x, offset_y = _project_healpix_grid(grid, projection, view_rotation, width, height, padding_px)

    def _to_healpix(field_hw: np.ndarray) -> np.ndarray:
        return healpix_grid.resample_from_equirect(grid, field_hw, cfields.lat_deg)

    if view == "humidity":
        cell_colors = humidity_colors(_to_healpix(cfields.humidity_g_kg))
    elif view == "precipitation":
        cell_colors = precipitation_colors(_to_healpix(cfields.precipitation_mm))
    elif view == "temperature":
        # D7 displays ice-surface temperature at glaciers and perennial sea ice.
        is_ocean_hp = _to_healpix(cfields.is_ocean)
        _, ice, _, point_is_ocean = _point_surface_ice(
            world, cfields, grid.world_xyz, _to_healpix(cfields.elevation_m), is_ocean_hp,
            smooth_sea_ice=smooth_sea_ice,
        )
        display_temp = ice.temperature(
            _to_healpix(cfields.air_temperature_c), _to_healpix(cfields.ocean_temperature_c), point_is_ocean,
        )
        cell_colors = temperature_colors(display_temp)
    else:  # Wind and ocean currents share a land/ocean backdrop.
        is_ocean_hp = _to_healpix(cfields.is_ocean)
        cell_colors = np.where(is_ocean_hp[:, None], CLIMATE_OCEAN_BACKDROP_RGB, CLIMATE_LAND_BACKDROP_RGB)

    _fill_sphere(pixels, centers, half_px, half_px, cell_colors, projection, view_rotation, grid)

    image = Image.fromarray(pixels, mode="RGB")
    draw = ImageDraw.Draw(image)

    if view in ("temperature", "humidity", "precipitation"):
        _draw_coastline(draw, world, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)

    if view == "wind":
        arrows = flow_arrows.trace_flow_arrows(
            cfields.wind_u, cfields.wind_v, np.ones_like(cfields.is_ocean), flow_arrows.WIND_PARAMS,
        )
        colors = [WIND_ARROW_COLOR] * len(arrows)
        image = _draw_flow_arrows(image, arrows, colors, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)
    elif view == "oceanCurrents":
        arrows = flow_arrows.trace_flow_arrows(cfields.current_u, cfields.current_v, cfields.is_ocean, flow_arrows.CURRENT_PARAMS)
        colors = _current_arrow_colors(arrows, cfields.ocean_temperature_c)
        image = _draw_flow_arrows(image, arrows, colors, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)
        draw = ImageDraw.Draw(image)
        swell_xyz = cfields.world_xyz[cfields.swell_rows, cfields.swell_cols]
        _draw_swell_markers(draw, swell_xyz, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)

    return _encode_image(image)


# Land colors blend toward the elevation-hypsometric shade by up to this fraction at the
# highest elevations -- a cheap "relief" cue (mountains read visibly lighter/rockier, matching
# real satellite natural-color imagery) without a full hillshade, which would need neighbor
# gradients the Biome/Combined grid's flat per-point sampling doesn't have on hand.
RELIEF_BLEND_MAX = 0.55
# Elevation (m above sea level) at which the relief blend reaches its max -- roughly
# ELEVATION_GRADIENT's own high-mountain stop, so full blend only kicks in near real peaks.
RELIEF_ELEVATION_RANGE_M = 6000.0

# The Combined ("Elevation & Biome") and Elevation views are both built from flat per-cell
# rectangles (_fill_rects) meant to read as a continuous true-color / hypsometric image
# rather than a legible data mosaic (Biome/Temperature/etc. lean into their own hard cell
# edges -- a viewer needs to tell one cell's exact color from its neighbor's). A light
# post-fill Gaussian blur softens those cell-edge jaggies into smooth coastlines/contours --
# cheap anti-aliasing, scaled by pixel_scale so it looks the same relative amount of soft at
# any requested resolution. Applied before rivers are drawn so their own lines stay crisp on
# top. For Combined it's applied only to the RGB channels -- the alpha id buffer (see
# COMBINED_LAKE_ID_CODE below) is left un-blurred so biome ids stay exact.
CELL_BLUR_RADIUS_PX = 1.0

# Combined's land shading spans a wide brightness range (see biomes.BIOME_SHADE_AMPLITUDE)
# and, near peaks, blends toward the elevation gradient on top of that; ocean is a blend of
# the pelagic-province color and the hypsometric depth shade -- far too much color spread for
# the frontend to tell which class a pixel is from its RGB alone. The Biome view's own colors
# now blend toward a boundary cell's runner-up class too (see biomes.smooth_biome_field_blend),
# so neither view's RGB alone reliably identifies a pixel's class. Both carry the per-pixel
# *dominant* (>50% share, see MIN_DOMINANT_SHARE) class id in the render's alpha channel
# instead: alpha = 255 - code, where code is 0 for a gap between cells, biome_id + 1
# (1..len(BIOME_NAMES), Köppen land classes then pelagic ocean classes) for a classified cell,
# or one of the two overlay codes below for open lakes and inland seas (Combined only).
# Ice uses the regular Ice Cap and Polar Sea Ice class ids on both maps.
# frontend/src/legendData.ts mirrors this mapping by hand
# (same precedent as its BIOME_RGB_ENTRIES) and MapCanvas.tsx reads the id straight from alpha
# -- exact, no RGB tolerance match -- then resets alpha to opaque before display (the
# ~212..255 spread is a data channel, never meant to actually composite). The alpha buffer is
# filled at cell resolution and left un-blurred (unlike the RGB image) so ids stay crisp at
# boundaries -- a blended pixel's *color* fades gradually, but which single class owns it for
# click-to-highlight purposes never does.
COMBINED_LAKE_ID_CODE = len(biomes.BIOME_NAMES) + 1
COMBINED_SEA_ID_CODE = len(biomes.BIOME_NAMES) + 3

# Combined's ocean color = the pelagic-province flat color blended toward the hypsometric
# depth shade by this fraction, so deep basins still darken and shelves still lighten (the
# photo-real bathymetry look) while every water cell still carries its province's hue.
OCEAN_PELAGIC_RELIEF_BLEND = 0.5


def _biome_blend_rgb(winner_ids: np.ndarray, winner_share: np.ndarray, runner_up_ids: np.ndarray) -> np.ndarray:
    """Flat (N, 3) float RGB: `winner_share` of winner_ids' own BIOME_COLORS entry plus the
    rest of runner_up_ids' -- the actual boundary-blending step (see
    biomes.smooth_biome_field_blend), shared by the Biome and Combined views. `winner_ids` /
    `runner_up_ids` any shape, `winner_share` the same shape, broadcasting against the (..., 3)
    color arrays via a trailing axis."""
    winner_rgb = biomes.BIOME_COLORS[winner_ids].astype(float)
    runner_up_rgb = biomes.BIOME_COLORS[runner_up_ids].astype(float)
    share = winner_share[..., None]
    return winner_rgb * share + runner_up_rgb * (1.0 - share)


def _classify_biome_grid(
    world: World, *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    current: climate.ClimateFields | None = None,
):
    """`_biome_fields` on the fine biome grid plus its smoothed biome classification
    (biomes.smooth_biome_field_blend). Returns `(fields, winner_ids, winner_share,
    runner_up_ids)`, the last three flattened to one entry per cell."""
    # Share one read with the tessellated land colours. Unstepped worlds may solve on each read (#1392).
    if current is None:
        current = climate.require_climate(world)
    fields = _biome_fields(
        world, *biome_grid_dimensions(world.climate_density), smooth_sea_ice=smooth_sea_ice, current=current,
    )
    lat_deg, _lon_deg, _xyz, bed, is_ocean, air_temp, ocean_temp, precip, _lake, ice, _is_sea, _hillshade = fields
    display_temp = ice.temperature(air_temp, ocean_temp, is_ocean)
    surface = bed + ice.glacier_depth_m
    has_sea_ice = ice.sea.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION
    climate_ocean = is_ocean & (ice.glacier_depth_m == 0.0)
    sea_ice_weight = (
        biomes.soft_sea_ice_weight(ice.sea.fraction, sea_ice.POLAR_SEA_ICE_FRACTION)
        if soft_sea_ice_edge
        else None
    )
    forcing = climate.forcing_for_fields(world, current)
    winner_ids, winner_share, runner_up_ids = biomes.smooth_biome_field_blend(
        display_temp, precip, surface, biomes.grid_slope(surface, lat_deg, planet.radius_km(world)), climate_ocean, world.sea_level_m,
        lat_deg=lat_deg, axial_tilt_deg=forcing.effective_axial_tilt_deg,
        **forcing.seasonal_kwargs("land"),
        has_sea_ice=has_sea_ice,
        sea_ice_weight=sea_ice_weight,
        planet_radius_km=planet.radius_km(world),
    )
    display_ids = ice.display_biome(winner_ids)
    flat_ice = ice.glacier | ice.lake if soft_sea_ice_edge else (ice.glacier | ice.lake | has_sea_ice)
    winner_share = np.where(flat_ice, 1.0, winner_share)
    return fields, display_ids.reshape(-1), winner_share.reshape(-1), runner_up_ids.reshape(-1)


def _encode_biome_cells(
    world: World, projection: str, width: int, height: int, view_rotation: np.ndarray, fields: tuple,
    colors: np.ndarray, id_code: np.ndarray,
) -> bytes:
    """Fills the biome grid's cells with `colors`, blurs them (CELL_BLUR_RADIUS_PX), draws the
    rivers on top, and carries each cell's class `id_code` in alpha (see COMBINED_LAKE_ID_CODE's
    comment) -- the shared output of the Biome and Combined views."""
    pixel_scale = _stroke_scale(width)
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    lat_deg, lon_deg, world_xyz = fields[:3]
    cell_alpha = (255 - id_code).astype(np.uint8)

    centers, half_w, half_h, scale, offset_x, offset_y = _project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px
    )
    # Keep each colour and its unblurred class ID together, including cells
    # recovered at the seam. Alpha 255 is reserved for the background (#502).
    rgba = np.full((height, width, 4), (*BACKGROUND_RGB, 255), dtype=np.uint8)
    cells = np.column_stack((colors, cell_alpha.reshape(-1)))
    _fill_sphere(rgba, centers, half_w, half_h, cells, projection, view_rotation, world_xyz.shape[:2])

    image = Image.fromarray(rgba[:, :, :3]).filter(ImageFilter.GaussianBlur(radius=CELL_BLUR_RADIUS_PX * width / REFERENCE_WIDTH_PX))
    image = _draw_rivers(
        image, world, projection, scale, offset_x, offset_y, pixel_scale, view_rotation,
        hide_short_networks=True,
    )
    image.putalpha(Image.fromarray(rgba[:, :, 3], mode="L"))

    return _encode_image(image)


def _render_biome_view(
    world: World, projection: str, width: int, height: int, view_rotation: np.ndarray,
    *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> bytes:
    """"Biome": each cell's biome classification shown as a color mosaic (no relief shading or
    ocean hypsometry -- that's the Combined view), blended toward its runner-up class near a
    boundary rather than snapping hard between the two (see biomes.smooth_biome_field_blend and
    _biome_blend_rgb). Rendered on the same fine _biome_fields grid the Combined view uses
    (biome_grid_dimensions, scaled by World.climate_density), so at "Very High" detail it
    resolves biome boundaries as sharply as the Elevation/Points views resolve terrain.

    Output is RGBA like Combined -- see COMBINED_LAKE_ID_CODE's comment for why the dominant
    class id rides in alpha rather than RGB now that RGB itself blends across a boundary. A
    light post-fill blur (see CELL_BLUR_RADIUS_PX) further softens the cell-grid edges on top
    of the per-cell color blend; the alpha id buffer stays crisp."""
    fields, winner_ids, winner_share, runner_up_ids = _classify_biome_grid(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
    )
    colors = np.clip(np.round(_biome_blend_rgb(winner_ids, winner_share, runner_up_ids)), 0, 255).astype(np.uint8)
    return _encode_biome_cells(world, projection, width, height, view_rotation, fields, colors, winner_ids + 1)


def _render_combined_view(
    world: World, projection: str, width: int, height: int, view_rotation: np.ndarray,
    *, smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
) -> bytes:
    """"Combined": biome color for land, hypsometric ocean-depth shading for water (reusing
    elevation_colors, the same gradient the Elevation view itself uses) -- an approximation
    of what the planet would look like in true color from orbit, on the same fine grid the
    Biome view uses (see BIOME_GRID_HEIGHT/WIDTH and _biome_fields). Land color is first
    shaded by a continuous ramp over each cell's elevation *rank among other cells of the same
    biome* -- a wide shaded-relief swing that still shows up even for biomes confined to a
    narrow absolute elevation band (see biomes.biome_relative_shade_factor) -- then blended
    toward that same hypsometric shade at high elevation for a further cue at real peaks (see
    RELIEF_BLEND_MAX); lakes/glaciers are overlaid the same way the Elevation view itself
    draws them, and rivers are drawn on top the same way too (see _draw_rivers), all at this
    grid's own resolution. Biomes come from biomes.smooth_biome_field_blend (classification
    plus the stateless boundary-cleanup pass, same as the Biome view), and land/ocean color is
    blended toward a boundary cell's runner-up class the same way the Biome view is (see
    _biome_blend_rgb) before any of the shading below is applied on top.

    Output is RGBA: the alpha channel carries a per-pixel *dominant* (>50% share) biome/lake/
    inland-sea id (see COMBINED_LAKE_ID_CODE) so the frontend's click-to-highlight can identify a
    land cell despite the wide shaded-relief color spread and the boundary blend. Alpha is a
    data channel, not real transparency -- the client resets it to opaque before display."""
    fields, biome_ids, winner_share, runner_up_ids = _classify_biome_grid(
        world, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
    )
    _lat, _lon, _xyz, bed, is_ocean, _air, _sst, _precip, lake_depth, ice, is_sea, hillshade = fields
    elevation_m = bed + ice.glacier_depth_m
    biome_rgb = _biome_blend_rgb(biome_ids, winner_share, runner_up_ids)
    terrain_rgb = elevation_colors(elevation_m.reshape(-1), world.sea_level_m).astype(float)

    shade = biomes.biome_relative_shade_factor(biome_ids, elevation_m.reshape(-1))[:, None]
    shaded_biome_rgb = np.clip(biome_rgb * shade, 0, 255)

    relief_t = np.clip((elevation_m.reshape(-1) - world.sea_level_m) / RELIEF_ELEVATION_RANGE_M, 0.0, 1.0)
    blend = (relief_t * RELIEF_BLEND_MAX)[:, None]
    land_rgb = shaded_biome_rgb * (1 - blend) + terrain_rgb * blend
    # Directional hillshade (see the module comment above _compute_hillshade) -- land only: a
    # real orbital photo shows a water surface as flat regardless of the seafloor relief
    # beneath it, so this never touches ocean_rgb below.
    land_rgb = np.clip(land_rgb * hillshade.reshape(-1)[:, None], 0, 255)

    flat_ocean = is_ocean.reshape(-1)
    # Ocean: the pelagic-province color blended toward the hypsometric depth shade (see
    # OCEAN_PELAGIC_RELIEF_BLEND) so basins still darken and shelves lighten.
    ocean_rgb = biome_rgb * (1.0 - OCEAN_PELAGIC_RELIEF_BLEND) + terrain_rgb * OCEAN_PELAGIC_RELIEF_BLEND
    colors = np.where(flat_ocean[:, None], ocean_rgb, land_rgb)
    is_lake = ~flat_ocean & (lake_depth.reshape(-1) > hydrology.LAKE_MIN_VISIBLE_DEPTH_M)
    is_sea_cell = is_lake & is_sea.reshape(-1)
    if np.any(is_lake):
        lake_rgb = np.where(is_sea_cell[:, None], np.array(SEA_COLOR_RGB, dtype=float), np.array(LAKE_COLOR_RGB, dtype=float))
        colors = np.where(is_lake[:, None], lake_rgb, colors)
    colors = _surface_ice_colors(colors, ice, hillshade.reshape(-1), 1.0, soft_sea_ice_edge=soft_sea_ice_edge)
    colors = np.clip(np.round(colors), 0, 255).astype(np.uint8)

    # Per-cell class id -> alpha (see COMBINED_LAKE_ID_CODE's comment): every classified cell
    # (land Köppen or ocean pelagic) carries biome_id + 1. Inland water has its own codes,
    # except where permanent ice covers it and the Ice Cap code wins.
    id_code = biome_ids + 1
    id_code = np.where(is_lake, COMBINED_LAKE_ID_CODE, id_code)
    id_code = np.where(is_sea_cell, COMBINED_SEA_ID_CODE, id_code)
    frozen = (ice.glacier | ice.floating).reshape(-1)
    id_code = np.where(frozen, biome_ids + 1, id_code)
    return _encode_biome_cells(world, projection, width, height, view_rotation, fields, colors, id_code)


def _blend(backdrop: np.ndarray, color: np.ndarray, fraction: np.ndarray) -> np.ndarray:
    """Per-cell linear blend of a flat `color` into `backdrop`, weighted by `fraction`
    ([0, 1], one value per cell) -- the same "clamped-fraction color blend" shape
    _land_shade_factor's own relief blend in _render_combined_view already uses, reused here
    for the Resources view's sequential coal/oil-gas-then-minerals overlay (see
    _render_resources_view)."""
    return backdrop * (1.0 - fraction[:, None]) + color[None, :] * fraction[:, None]


def _render_resources_view(is_ocean: np.ndarray, coal: np.ndarray, oil_gas: np.ndarray, mineral: np.ndarray) -> np.ndarray:
    """Categorical-ish overlay: a muted, low-saturation land/ocean backdrop, then coal (land)
    or oil & gas (ocean -- coal and oil & gas never spatially overlap, since one is strictly
    land-only and the other strictly ocean-only, see geology.py) blended in by richness
    fraction, then minerals blended on top last (can co-occur with either, since volcanism
    isn't restricted by crust type) -- drawing minerals last makes the rarer, more "exciting"
    deposit visually prominent wherever it does co-occur, the same "later layer wins where it
    applies" precedent render_image.py's own lake-before-glacier draw order already sets."""
    backdrop = np.where(is_ocean.reshape(-1)[:, None], RESOURCE_OCEAN_BACKDROP_RGB[None, :], RESOURCE_LAND_BACKDROP_RGB[None, :])
    coal_t = np.clip(coal.reshape(-1) / geology.MAX_COAL_DEPOSIT_M, 0.0, 1.0)
    oil_gas_t = np.clip(oil_gas.reshape(-1) / geology.MAX_OIL_GAS_DEPOSIT_M, 0.0, 1.0)
    mineral_t = np.clip(mineral.reshape(-1) / volcanism.MAX_MINERAL_DEPOSIT_M, 0.0, 1.0)

    colors = _blend(backdrop, COAL_COLOR_RGB, coal_t)
    colors = _blend(colors, OIL_GAS_COLOR_RGB, oil_gas_t)
    colors = _blend(colors, MINERAL_COLOR_RGB, mineral_t)
    return np.clip(np.round(colors), 0, 255).astype(np.uint8)


def _render_soil_view(is_ocean: np.ndarray, soil_depth: np.ndarray, soil_mineral: np.ndarray, soil_organic: np.ndarray) -> np.ndarray:
    """Continuous heatmap: fertility = sqrt(mineral * organic), the same "richest soil needs
    *both* high mineral and high organic content" scoring geology.py's own module docstring
    describes -- a geometric mean rewards having both far more than either alone, unlike a
    plain average. Zeroed wherever there's no soil at all (bare rock has nothing to hold
    either component, regardless of what the now-physically-meaningless relaxed fractions
    say) or over ocean (soil is a land-only concept)."""
    has_soil = soil_depth.reshape(-1) > 0.0
    fertility = np.sqrt(np.clip(soil_mineral.reshape(-1), 0.0, 1.0) * np.clip(soil_organic.reshape(-1), 0.0, 1.0))
    fertility = np.where(has_soil & ~is_ocean.reshape(-1), fertility, 0.0)
    colors = soil_fertility_colors(fertility)
    return np.where(is_ocean.reshape(-1)[:, None], SOIL_OCEAN_BACKDROP_RGB.astype(np.uint8)[None, :], colors)


def _render_resource_view(world: World, projection: str, view: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "resources" or "soilQuality" (see RESOURCE_VIEWS) from the fine node-cloud
    resample _resource_fields provides -- structurally like _render_combined_view (same
    _biome_grid/_project_climate_grid machinery), but on data that
    exists independently of climate.py entirely, so (unlike Biome) this renders sensibly even
    before the first step has ever run."""
    padding_px = PADDING_PX * (width / REFERENCE_WIDTH_PX)
    pixels = np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8)

    lat_deg, lon_deg, world_xyz, is_ocean, soil_depth, soil_mineral, soil_organic, coal, oil_gas, mineral = _resource_fields(
        world, *biome_grid_dimensions(world.climate_density)
    )
    if view == "resources":
        colors = _render_resources_view(is_ocean, coal, oil_gas, mineral)
    else:
        colors = _render_soil_view(is_ocean, soil_depth, soil_mineral, soil_organic)

    centers, half_w, half_h, scale, offset_x, offset_y = _project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px
    )
    _fill_sphere(pixels, centers, half_w, half_h, colors, projection, view_rotation, world_xyz.shape[:2])

    image = Image.fromarray(pixels, mode="RGB")
    if view == "soilQuality":
        # A continuous color scale carries no land/ocean cue on its own, same reasoning
        # temperature/humidity/precipitation already have -- resources' own backdrop already
        # distinguishes land/ocean directly, so it doesn't need this.
        draw = ImageDraw.Draw(image)
        _draw_coastline(draw, world, projection, scale, offset_x, offset_y, _stroke_scale(width), view_rotation)

    return _encode_image(image)


# --- Speckle / coastal-dither overlay (debug view; see docs/debugging/map-views.md) -------------------
# Every elevation node within SPECKLE_NEAR_BAND_M of sea level is drawn as a dot colored by
# how "checkerboarded" its immediate neighbourhood is: the fraction of its k nearest
# neighbours that sit on the *opposite* side of the waterline (land vs. ocean by raw
# elevation, no connectivity filter -- deliberately the same crude test the plate-geometry /
# coastal-speckle investigation scripts used, so a render matches what those printed). A
# clean shoreline reads as a calm-coloured thread one node wide; a drowned shelf that dithers
# land<->ocean pixel-by-pixel lights up hot and, past SPECKLE_FLAG_FRACTION, gets an oversized
# magenta marker. Everything else is just a muted land/ocean backdrop.
#
# Note the metric's natural scale: k nearest neighbours on an (irregular) 2D node cloud, so a
# perfect land/ocean checkerboard averages ~0.5 (the orthogonal neighbours flip, the diagonal
# ones don't), random dither also ~0.5, and a coherent shoreline stays well under ~0.35. Only
# a genuinely isolated node -- one land speck ringed entirely by ocean, or vice versa --
# approaches 1.0. SPECKLE_FLAG_FRACTION targets those; the colour ramp puts the ~0.5
# checkerboard zone firmly in "hot" territory below it.
SPECKLE_NEAR_BAND_M = 120.0
SPECKLE_NEIGHBOR_K = 8
SPECKLE_FLAG_FRACTION = 0.75
SPECKLE_LAND_BACKDROP_RGB = np.array([54, 58, 46], dtype=np.uint8)
SPECKLE_OCEAN_BACKDROP_RGB = np.array([24, 34, 52], dtype=np.uint8)
SPECKLE_FLAG_RGB = (255, 0, 200)
_SPECKLE_STOP_F = np.array([0.0, 0.2, 0.35, 0.5, 1.0], dtype=float)
_SPECKLE_STOP_RGB = np.array(
    [
        (60, 130, 90),   # calm -- the whole neighbourhood agrees, a clean coastline
        (150, 180, 70),
        (240, 205, 70),  # some disagreement
        (240, 140, 50),  # ~checkerboard / random dither
        (230, 50, 50),   # approaching a fully isolated speck
    ],
    dtype=float,
)


def speckle_colors(fraction: np.ndarray) -> np.ndarray:
    return _interp_colors(np.asarray(fraction, dtype=float), _SPECKLE_STOP_F, _SPECKLE_STOP_RGB)


def coastal_dither_fraction(
    points: np.ndarray, elevation: np.ndarray, sea_level_m: float
) -> tuple[np.ndarray, np.ndarray]:
    """Per-node coastal-dither metric, both arrays shape (N,): `fraction[i]` is the share of
    node i's SPECKLE_NEIGHBOR_K nearest neighbours (excluding itself) that lie on the opposite
    side of `sea_level_m` from node i, and `near[i]` flags nodes within SPECKLE_NEAR_BAND_M of
    sea level (the band the overlay actually draws). `fraction` is 0 for every node outside
    that band -- it's only computed where `near`. A node whose `fraction` reaches
    SPECKLE_FLAG_FRACTION sits in a genuine land/ocean checkerboard rather than on a coherent
    shoreline."""
    elevation = np.asarray(elevation, dtype=float)
    points = np.asarray(points, dtype=float)
    is_land = elevation > sea_level_m
    near = np.abs(elevation - sea_level_m) < SPECKLE_NEAR_BAND_M
    fraction = np.zeros(len(points), dtype=float)

    k = min(SPECKLE_NEIGHBOR_K + 1, len(points))  # +1: query returns the node itself first
    if k < 2 or not np.any(near):
        return fraction, near

    _, idx = SpatialIndex(points).query(points[near], k=k)
    idx = np.atleast_2d(idx)[:, 1:]  # drop the self column
    fraction[near] = np.mean(is_land[idx] != is_land[near][:, None], axis=1)
    return fraction, near


class _DotOverlayCanvas:
    """The muted land/ocean backdrop (the Elevation view's full-sphere grid) that the speckle,
    overlapAge and nodeAge debug views draw their dot layers on. The view is fitted to the grid
    plus every point in `overlay_xy`, so no dot falls off the edge."""

    def __init__(
        self, world: World, grid: tuple, overlay_xy: list[np.ndarray], width: int, height: int, projection: str,
        view_rotation: np.ndarray,
    ) -> None:
        xy, elev, _owner, _lake, _glacier, _volcano, _is_sea, half_w, half_h, _hillshade = grid
        self.world, self.projection, self.view_rotation = world, projection, view_rotation
        self.pixel_scale = _stroke_scale(width)
        padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
        all_xy = np.concatenate([xy, *overlay_xy], axis=0)
        self.scale, self.offset_x, self.offset_y = _fit_view(all_xy, width, height, padding_px)
        self.pixels = np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8)
        backdrop = np.where(
            (elev <= world.sea_level_m)[:, None], SPECKLE_OCEAN_BACKDROP_RGB, SPECKLE_LAND_BACKDROP_RGB
        )
        cell_scale = self.scale * CELL_OVERLAP_FACTOR
        _fill_sphere(
            self.pixels, self.to_pixels(xy), half_w * cell_scale, half_h * cell_scale, backdrop,
            projection, view_rotation, xy, lattice_fit=(self.scale, self.offset_x, self.offset_y),
        )

    def to_pixels(self, xy: np.ndarray) -> np.ndarray:
        return _to_pixels(self.scale, self.offset_x, self.offset_y, xy)

    def dots(self, xy: np.ndarray, radius_px: float, colors: np.ndarray) -> None:
        _fill_rects(self.pixels, self.to_pixels(xy), radius_px, radius_px, colors)

    def encode(self, coastline: bool) -> bytes:
        image = Image.fromarray(self.pixels, mode="RGB")
        if coastline:
            _draw_coastline(
                ImageDraw.Draw(image), self.world, self.projection, self.scale, self.offset_x, self.offset_y,
                self.pixel_scale, self.view_rotation,
            )
        return _encode_image(image)


def _blank_image(width: int, height: int) -> bytes:
    return _encode_image(Image.fromarray(np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8), mode="RGB"))


def _render_speckle_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders the "speckle" debug view -- see coastal_dither_fraction and the constants above.
    Uses the same full-sphere render grid as the Elevation view for a muted land/ocean
    backdrop, then overlays one dot per near-sea-level node from the raw plate node cloud
    (like "platesDetail"), coloured by that node's coastal-dither fraction."""
    grid = _render_grid_arrays(world, projection, view_rotation) if world.plates else None
    node_cloud = _render_nodes(world)
    if grid is None or node_cloud is None:
        return _blank_image(width, height)

    all_points, all_elevation, _owner = node_cloud
    node_xy = _project_points(projection, _rotate(all_points, view_rotation))
    canvas = _DotOverlayCanvas(world, grid, [node_xy], width, height, projection, view_rotation)

    fraction, near = coastal_dither_fraction(all_points, all_elevation, world.sea_level_m)
    if np.any(near):
        near_xy = node_xy[near]
        near_frac = fraction[near]
        flagged = near_frac >= SPECKLE_FLAG_FRACTION
        base_r = NODE_DOT_RADIUS_PX * canvas.pixel_scale
        colors = speckle_colors(near_frac)
        canvas.dots(near_xy[~flagged], base_r, colors[~flagged])
        if np.any(flagged):
            flag_colors = np.tile(np.array(SPECKLE_FLAG_RGB, dtype=np.uint8), (int(flagged.sum()), 1))
            canvas.dots(near_xy[flagged], base_r * 2.0, flag_colors)

    return canvas.encode(coastline=False)


def _render_overlap_age_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders the "overlapAge" debug view (see docs/debugging/map-views.md): a muted land/ocean
    backdrop (same full-sphere grid as the Elevation view) overlaid with two independent dot
    layers. The first, warm (yellow -> magenta), is one dot per node that is *currently*
    sitting on top of another plate's territory, coloured by how long it has been --
    `world.elapsed_years - the `overlap_onset_years` field`, stamped by
    merge_split.update_overlap_tracking. The second, cool (teal -> navy), is one dot per
    `world.gap_tracks` entry -- a still-uncovered lattice cluster, coloured by how long it's
    persisted (`gaps.reconcile_gap_tracks`) -- deliberately a disjoint hue from the first so
    "stuck overlap" and "persistent gap" are never confusable at a glance even though both can
    appear on the same map. Answers "where is the trouble, and since when" that the Plate
    Inspector's single per-pair fraction can't. All-backdrop (no dots of either colour) is the
    healthy case, and also what a save predating these fields shows until it is stepped."""
    grid = _render_grid_arrays(world, projection, view_rotation) if world.plates else None
    collected = plates.collect_all_points(world.plates) if world.plates else None
    if grid is None or collected is None:
        return _blank_image(width, height)

    all_points, _all_elevation, _ = collected
    onset = plates.collect_all_overlap_onset_years(world.plates)
    node_xy = _project_points(projection, _rotate(all_points, view_rotation))

    gap_xyz = np.array([t.centroid_xyz for t in world.gap_tracks]) if world.gap_tracks else np.zeros((0, 3))
    gap_xy = _project_points(projection, _rotate(gap_xyz, view_rotation)) if len(gap_xyz) else np.zeros((0, 2))
    canvas = _DotOverlayCanvas(world, grid, [node_xy, gap_xy], width, height, projection, view_rotation)

    overlapping = onset > 0.0
    if np.any(overlapping):
        age_myr = (world.elapsed_years - onset[overlapping]) / 1e6
        canvas.dots(node_xy[overlapping], NODE_DOT_RADIUS_PX * canvas.pixel_scale, overlap_age_colors(age_myr))

    if len(gap_xyz):
        gap_age_myr = np.array([(world.elapsed_years - t.first_seen_years) / 1e6 for t in world.gap_tracks])
        # One dot per gap *cluster* centroid, not per uncovered lattice point -- cheap (no
        # extra whole-sphere sweep at render time) and enough to place a persistent notch at a
        # glance; a bit larger than an ordinary node dot since it stands in for a whole
        # cluster, not a single node.
        canvas.dots(gap_xy, NODE_DOT_RADIUS_PX * canvas.pixel_scale * 1.5, gap_age_colors(gap_age_myr))

    return canvas.encode(coastline=True)


def _render_node_age_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders the "nodeAge" ("Added/Removed Points") debug view (see docs/debugging/map-views.md): the
    same muted land/ocean backdrop as overlapAge, overlaid with two independent dot layers --
    warm dots for still-live nodes created recently (the `node_created_years` field, via
    `plates.collect_all_node_created_years`; the -1.0 "predates tracking" sentinel, negative
    genesis rock ages, and anything past `_NODE_ADDED_STOP_MYR`'s top stop are left as plain
    backdrop), and cool dots for
    `World.removed_points_log` entries -- nodes no longer part of any plate, drawn at their
    last known position rather than resampled onto the render grid the way a live node is.
    All-backdrop (no dots) means nothing has been created or removed recently, which is the
    common case between bursts of boundary activity, not necessarily unhealthy the way an
    empty overlapAge is."""
    grid = _render_grid_arrays(world, projection, view_rotation) if world.plates else None
    collected = plates.collect_all_points(world.plates) if world.plates else None
    if grid is None or collected is None:
        return _blank_image(width, height)

    all_points, _all_elevation, _ = collected
    created = plates.collect_all_node_created_years(world.plates)
    node_xy = _project_points(projection, _rotate(all_points, view_rotation))

    removed_points = np.array([p for p, _, _ in world.removed_points_log]) if world.removed_points_log else np.zeros((0, 3))
    removed_years = np.array([t for _, t, _ in world.removed_points_log]) if world.removed_points_log else np.zeros(0)
    removed_xy = _project_points(projection, _rotate(removed_points, view_rotation)) if len(removed_points) else np.zeros((0, 2))
    canvas = _DotOverlayCanvas(world, grid, [node_xy, removed_xy], width, height, projection, view_rotation)

    r = NODE_DOT_RADIUS_PX * canvas.pixel_scale
    # This view tracks recent cell creation, not geological rock age: negative starting ages
    # are older than t=0 and remain part of the muted backdrop (#744).
    added_mask = (created >= 0.0) & ((world.elapsed_years - created) <= _NODE_ADDED_STOP_MYR[-1] * 1e6)
    if np.any(added_mask):
        age_myr = (world.elapsed_years - created[added_mask]) / 1e6
        canvas.dots(node_xy[added_mask], r, node_added_colors(age_myr))

    if len(removed_points):
        recent = (world.elapsed_years - removed_years) <= _NODE_REMOVED_STOP_MYR[-1] * 1e6
        if np.any(recent):
            age_myr = (world.elapsed_years - removed_years[recent]) / 1e6
            canvas.dots(removed_xy[recent], r, node_removed_colors(age_myr))

    return canvas.encode(coastline=True)


def _render_resampled_view(
    world: World, projection: str, width: int, height: int, view_rotation: np.ndarray,
    cell_colors: Callable[[np.ndarray], np.ndarray | None],
    extra_draw: Callable[[ImageDraw.ImageDraw, float, float, float, float], None] | None = None,
) -> bytes:
    """Renders a debug view that colours each cell of the fine biome render grid (see
    biome_grid_dimensions) with `cell_colors(flat_xyz)`, given the cells' un-rotated
    positions, and overlays the coastline for orientation. `cell_colors` returning None
    (a world with no plates) draws the plain background. `extra_draw`, when given,
    paints on top with the same projection fit (draw, scale, offset_x, offset_y,
    pixel_scale) -- the plumes view's footprint rings use it."""
    pixel_scale = _stroke_scale(width)
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    pixels = np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8)

    grid_h, grid_w = biome_grid_dimensions(world.climate_density)
    lat_deg, lon_deg, world_xyz = _biome_grid(grid_h, grid_w)
    colors = cell_colors(world_xyz.reshape(-1, 3))
    if colors is None:
        return _encode_image(Image.fromarray(pixels, mode="RGB"))

    centers, half_w, half_h, scale, offset_x, offset_y = _project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px
    )
    _fill_sphere(pixels, centers, half_w, half_h, colors, projection, view_rotation, world_xyz.shape[:2])

    image = Image.fromarray(pixels, mode="RGB")
    draw = ImageDraw.Draw(image)
    _draw_coastline(draw, world, projection, scale, offset_x, offset_y, pixel_scale, view_rotation)
    if extra_draw is not None:
        extra_draw(draw, scale, offset_x, offset_y, pixel_scale)
    return _encode_image(image)


def _nearest_node_indices(world: World, flat_xyz: np.ndarray) -> np.ndarray | None:
    """Index into the plates' collected node arrays of the node nearest each of `flat_xyz`,
    looked up in the true (un-rotated) frame -- _project_climate_grid applies view_rotation
    later, at projection time. None for a world with no plates."""
    node_cloud = _sampled_cloud(world)
    if node_cloud is None:
        return None
    _all_points, _all_elev, _owner, sampler = node_cloud
    idx = sampler.indices(flat_xyz)
    return idx


def _render_geomorph_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "geomorph" (see VIEWS): every node coloured by its net elevation change over
    the last step -- erosion.ErosionResult.net_elevation_change_m off World.erosion_cache,
    nearest-node resampled onto the same fine grid the Biome/Resources views use, coloured by
    the diverging geomorph_colors scale (warm = the step net-lowered this node, cool = it
    net-raised it). The point of the view is that per-step deposition in the near-sea-level
    band is wildly lumpy -- a +200 m spike on one node, ~0 on its neighbour -- which drives
    the coastal checkerboard but is invisible in every other view (see GitHub issue #122).

    erosion_cache is None until the world has been stepped once with climate & biomes on (and
    on a freshly loaded save, which doesn't persist it) -- then this draws a flat neutral
    field with just the coastline for orientation, rather than erroring like Biome does."""

    def cell_colors(flat_xyz: np.ndarray) -> np.ndarray:
        result = world.erosion_cache
        if result is None or len(result.points) == 0:
            net_change = np.zeros(len(flat_xyz))
        else:
            _, idx = SpatialIndex(result.points).query(flat_xyz, workers=plates.query_workers(len(flat_xyz)))
            net_change = result.net_elevation_change_m[idx]
        return geomorph_colors(net_change)

    # The diverging scale carries no land/ocean cue on its own (same reasoning as soilQuality/
    # the climate heatmaps) -- and erosion vs deposition straddles the shoreline, so the
    # coastline is exactly the reference a viewer needs to read this view.
    return _render_resampled_view(world, projection, width, height, view_rotation, cell_colors)


def _render_elev_reason_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "elevReason" (see DEBUG_VIEWS): every node coloured by its
    the `elev_change_reason` field code -- the process (tectonic, volcanic, or geomorphic)
    that last moved that node's elevation past elevation_lines.ELEV_CHANGE_MIN_DELTA_M.
    Nearest-node resampled onto the same fine grid the Biome/Geomorph views use, coloured by
    the flat categorical elev_reason_colors palette, coastline overlaid for orientation.

    Unlike "geomorph", this reads a *persistent* field, so it survives save/load and step to
    step -- but it starts all-NONE (grey) on a world that has never been stepped since this
    field was added (an older save included), filling in over the next few steps. The point
    of the view: large NONE / EROSION / COASTAL-LEVELING expanses on land tell you the flat
    terrain was never tectonically built (or is being actively worn/planed down), whereas
    COLLISION / SUBDUCTION_ARC / TRANSFORM belts are where relief is still being made."""

    def cell_colors(flat_xyz: np.ndarray) -> np.ndarray | None:
        idx = _nearest_node_indices(world, flat_xyz)
        return None if idx is None else elev_reason_colors(plates.collect_all_elev_change_reason(world.plates)[idx])

    return _render_resampled_view(world, projection, width, height, view_rotation, cell_colors)


def _render_crust_type_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "crustType" (see DEBUG_VIEWS): every node coloured by its own effective crust
    type (the `crust_type_code` field, resolved against its owning plate's
    nominal crust_type -- see plates.collect_all_crust_type_view_codes), with the rare nodes
    whose own composition actually *disagrees* with their plate highlighted in bright colours.
    Those are exactly the places rift decompression melting or gap-fill (docs/
    simulation-model.md) laid down crust of a different type than the plate they sit on -- a
    drowned continental margin that melted through to real oceanic crust, a volcanic island on
    an oceanic plate, or a gap-fill patch adopted from a bordering coastline. Same
    nearest-node-resampled-onto-the-biome-grid technique as "elevReason"."""

    def cell_colors(flat_xyz: np.ndarray) -> np.ndarray | None:
        idx = _nearest_node_indices(world, flat_xyz)
        return None if idx is None else crust_type_colors(plates.collect_all_crust_type_view_codes(world.plates)[idx])

    return _render_resampled_view(world, projection, width, height, view_rotation, cell_colors)


# Craton debug view (see _render_craton_view). Oceanic crust is dark; ordinary continental crust
# is grey, warming toward amber as its craton formation clock runs (a proto-craton); cratons are
# deep red if seeded at generation, orange if they formed during the run, faded toward grey as
# their cratonic share of the column thins. Belts -- welded or rifted crust that never forms
# craton (cratons.belt_mask, RFC 0009) -- are teal.
CRATON_VIEW_OCEANIC_RGB = np.array((24, 38, 72), dtype=float)
CRATON_VIEW_CONTINENTAL_RGB = np.array((128, 126, 118), dtype=float)
CRATON_VIEW_PROTO_RGB = np.array((214, 186, 96), dtype=float)
CRATON_VIEW_SEEDED_RGB = np.array((150, 34, 40), dtype=float)
CRATON_VIEW_FORMED_RGB = np.array((232, 112, 38), dtype=float)
CRATON_VIEW_BELT_RGB = np.array((40, 150, 140), dtype=float)
# Open ocean on the "waterLayer" overlay (lakes/seas keep LAKE_COLOR_RGB / SEA_COLOR_RGB).
WATER_LAYER_OCEAN_RGB = (40, 90, 170)

# Plume debug view (see _render_plumes_view): heated halo ramps from ember to bright
# orange with plume_heat_myr; live plume-head plateau (plateau_crust_m) is green;
# live heads get an orange footprint ring, tails a blue one fading with tail age.
PLUME_VIEW_OCEANIC_RGB = np.array((24, 38, 72), dtype=float)
PLUME_VIEW_CONTINENTAL_RGB = np.array((128, 126, 118), dtype=float)
PLUME_VIEW_HEAT_HOT_RGB = np.array((255, 150, 40), dtype=float)
PLUME_VIEW_PLATEAU_RGB = np.array((90, 200, 120), dtype=float)
PLUME_VIEW_HEAD_RGB = (255, 90, 40)
PLUME_VIEW_TAIL_RGB = np.array((120, 160, 255), dtype=float)
PLUME_VIEW_TAIL_OLD_RGB = np.array((40, 55, 90), dtype=float)


def craton_colors(
    continental: np.ndarray, craton_m: np.ndarray, formed_years: np.ndarray, stable_myr: np.ndarray, belt: np.ndarray | None = None
) -> np.ndarray:
    """Per-node craton view colour -- see the CRATON_VIEW_* constants."""
    proto = np.clip(stable_myr / cratons.CRATON_FORMATION_MYR, 0.0, 1.0)[:, None]
    colors = CRATON_VIEW_CONTINENTAL_RGB + proto * (CRATON_VIEW_PROTO_RGB - CRATON_VIEW_CONTINENTAL_RGB)
    if belt is not None:
        colors = np.where(belt[:, None], CRATON_VIEW_BELT_RGB, colors)
    craton_rgb = np.where((formed_years < 0.0)[:, None], CRATON_VIEW_SEEDED_RGB, CRATON_VIEW_FORMED_RGB)
    share = (0.35 + 0.65 * cratons.strength(craton_m))[:, None]
    colors = np.where((craton_m > 0.0)[:, None], CRATON_VIEW_CONTINENTAL_RGB + share * (craton_rgb - CRATON_VIEW_CONTINENTAL_RGB), colors)
    colors = np.where(continental[:, None], colors, CRATON_VIEW_OCEANIC_RGB)
    return colors.astype(np.uint8)


def _render_craton_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "craton" (see DEBUG_VIEWS) -- same nearest-node-resampled-onto-the-biome-grid
    technique as "crustType"."""

    def cell_colors(flat_xyz: np.ndarray) -> np.ndarray | None:
        idx = _nearest_node_indices(world, flat_xyz)
        if idx is None:
            return None
        live = [p for p in world.plates if p.node_count() > 0]
        continental = np.concatenate(
            [effective_is_continental_from_codes(p.collect("crust_type_code"), p.crust_type == "continental") for p in live]
        )
        fields = {
            name: np.concatenate([p.collect(name) for p in live])
            for name in ("craton_crust_m", "craton_formed_years", "stable_continental_myr")
        }
        belt = np.concatenate([cratons.belt_mask(p, world.elapsed_years) for p in live])
        return craton_colors(
            continental[idx],
            fields["craton_crust_m"][idx],
            fields["craton_formed_years"][idx],
            fields["stable_continental_myr"][idx],
            belt[idx],
        )

    return _render_resampled_view(world, projection, width, height, view_rotation, cell_colors)


def plume_colors(heat_myr: np.ndarray, plateau_m: np.ndarray, continental: np.ndarray) -> np.ndarray:
    """Per-node plumes view colour -- see the PLUME_VIEW_* constants: heat halo ramps
    ember-to-orange with `plume_heat_myr`, live head plateau tints green by thickness."""
    frac = np.clip(np.asarray(heat_myr, dtype=float) / plumes.PLUME_HEAT_MYR, 0.0, 1.0)[:, None]
    colors = np.where(
        continental[:, None],
        PLUME_VIEW_CONTINENTAL_RGB + frac * (PLUME_VIEW_HEAT_HOT_RGB - PLUME_VIEW_CONTINENTAL_RGB),
        PLUME_VIEW_OCEANIC_RGB + frac * (PLUME_VIEW_HEAT_HOT_RGB - PLUME_VIEW_OCEANIC_RGB),
    )
    # Display-only tint scale, not a physics threshold: full green at 5 km of plateau.
    share = np.clip(np.asarray(plateau_m, dtype=float) / 5000.0, 0.0, 1.0)[:, None]
    colors = colors + share * (PLUME_VIEW_PLATEAU_RGB - colors) * 0.65
    return colors.astype(np.uint8)


def _plume_cell_colors(world: World, flat_xyz: np.ndarray) -> np.ndarray | None:
    """Node heat + plateau resampled onto the render grid; None with no plates."""
    idx = _nearest_node_indices(world, flat_xyz)
    if idx is None:
        return None
    live = [p for p in world.plates if p.node_count() > 0]
    continental = np.concatenate(
        [effective_is_continental_from_codes(p.collect("crust_type_code"), p.crust_type == "continental") for p in live]
    )
    heat = np.concatenate([p.collect("plume_heat_myr") for p in live])
    plateau = np.concatenate([p.collect("plateau_crust_m") for p in live])
    return plume_colors(heat[idx], plateau[idx], continental[idx])


def _draw_plume_markers(
    draw: ImageDraw.ImageDraw, world: World, projection: str, scale: float, offset_x: float, offset_y: float,
    pixel_scale: float, view_rotation: np.ndarray,
) -> None:
    """Live plume positions and footprints (RFC 0007, #583): an orange ring at the head
    radius around head-active plumes, a blue ring at the tail radius around tail-stage
    ones, fading with tail age, each with a centre dot. Rings are sampled small
    circles in 3D so they stay true on every projection. Stage-based: a head plume
    whose head is exhausted draws the tail ring, while the stats census still counts
    it as a head (origin-based) -- see plumes.diagnostics."""
    if not world.mantle_plumes:
        return
    earth_m = planet.radius_m(world)
    width_px = max(int(round(pixel_scale)), 1)
    dot_r = max(2.0 * pixel_scale, 2.0)
    angles = np.linspace(0.0, 2.0 * np.pi, 49)
    up = np.array([0.0, 0.0, 1.0])
    for plume in world.mantle_plumes:
        pos = np.asarray(plume.position, dtype=float)
        pos = pos / max(float(np.linalg.norm(pos)), 1e-12)
        head_stage = not plume.is_tail_only and plume.head_remaining_m3 > 0.0
        if head_stage:
            radius_rad = plumes.PLUME_HEAD_RADIUS_KM * 1000.0 / earth_m
            color = PLUME_VIEW_HEAD_RGB
        else:
            radius_rad = plumes.PLUME_TAIL_RADIUS_KM * 1000.0 / earth_m
            span = max(float(plume.tail_end_years - plume.tail_start_years), 1e-9)
            age = float(np.clip((world.elapsed_years - plume.tail_start_years) / span, 0.0, 1.0))
            color = tuple(int(v) for v in PLUME_VIEW_TAIL_RGB + age * (PLUME_VIEW_TAIL_OLD_RGB - PLUME_VIEW_TAIL_RGB))
        axis = up if abs(float(pos @ up)) < 0.9 else np.array([1.0, 0.0, 0.0])
        e1 = np.cross(pos, axis)
        e1 = e1 / max(float(np.linalg.norm(e1)), 1e-12)
        e2 = np.cross(pos, e1)
        ring = (
            np.cos(radius_rad) * pos[None, :]
            + np.sin(radius_rad) * (np.cos(angles)[:, None] * e1[None, :] + np.sin(angles)[:, None] * e2[None, :])
        )
        pts = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(ring, view_rotation)))
        draw.line([tuple(p) for p in pts], fill=color, width=width_px)
        cx, cy = _to_pixels(scale, offset_x, offset_y, _project_points(projection, _rotate(pos[None, :], view_rotation)))[0]
        draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=color)


def _render_plumes_view(world: World, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders "plumes" (see DEBUG_VIEWS): the `plume_heat_myr` halo and live head
    plateau (`plateau_crust_m`) resampled onto the biome grid, with live plume
    positions and head/tail footprints overlaid as rings via `extra_draw`."""
    return _render_resampled_view(
        world, projection, width, height, view_rotation,
        lambda flat_xyz: _plume_cell_colors(world, flat_xyz),
        lambda draw, scale, offset_x, offset_y, pixel_scale: _draw_plume_markers(
            draw, world, projection, scale, offset_x, offset_y, pixel_scale, view_rotation
        ),
    )


def _render_overlay_layer(world: World, layer: str, projection: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    """Renders one of LAYER_VIEWS: a transparent RGBA PNG the client-drawn "Plates & Faults"
    view composites under its vector geometry (PlatesAndFaults.tsx). "cratonLayer" paints only
    craton cells, in craton_colors' own seeded/formed hues and fade; "waterLayer" paints open
    ocean and visible lakes/seas opaque, the client choosing how translucent to draw it. Same
    nearest-node resample onto the biome grid as _render_craton_view."""
    pixels = np.zeros((height, width, 4), dtype=np.uint8)
    node_cloud = _sampled_cloud(world)
    if node_cloud is None:
        return _encode_image(Image.fromarray(pixels, mode="RGBA"))
    _points, all_elevation, _owner, sampler = node_cloud
    grid_h, grid_w = biome_grid_dimensions(world.climate_density)
    lat_deg, lon_deg, world_xyz = _biome_grid(grid_h, grid_w)
    idx = sampler.indices(world_xyz.reshape(-1, 3))
    live = [p for p in world.plates if p.node_count() > 0]
    if layer == "cratonLayer":
        craton_m = np.concatenate([p.collect("craton_crust_m") for p in live])[idx]
        formed_years = np.concatenate([p.collect("craton_formed_years") for p in live])[idx]
        rgb = craton_colors(np.ones(len(idx), dtype=bool), craton_m, formed_years, np.zeros(len(idx)))
        visible = craton_m > 0.0
    else:
        elevation = all_elevation[idx].reshape(grid_h, grid_w)
        is_ocean = hydrology.sample_is_ocean(world, world_xyz, elevation <= world.sea_level_m).reshape(-1)
        is_lake = _display_lake_depth(world)[idx] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        is_sea = hydrology.sample_is_sea(world, world_xyz, np.zeros((grid_h, grid_w), dtype=bool)).reshape(-1)
        rgb = np.where(
            is_lake[:, None],
            np.where(is_sea[:, None], np.array(SEA_COLOR_RGB), np.array(LAKE_COLOR_RGB)),
            np.array(WATER_LAYER_OCEAN_RGB),
        )
        visible = is_ocean | is_lake
    colors = np.concatenate([rgb, np.where(visible, 255, 0)[:, None]], axis=1)
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    centers, half_w, half_h, _scale, _offset_x, _offset_y = _project_climate_grid(
        lat_deg, lon_deg, world_xyz, projection, view_rotation, width, height, padding_px
    )
    # Only the painted cells -- cells overlap (CELL_OVERLAP_FACTOR), so a transparent one would
    # punch holes in its painted neighbours.
    n = len(centers)
    _fill_rects(pixels, centers[visible], np.broadcast_to(half_w, (n,))[visible], np.broadcast_to(half_h, (n,))[visible], colors[visible])
    return _encode_image(Image.fromarray(pixels, mode="RGBA"))


def _render_thickness_view(world: World, projection: str, view: str, width: int, height: int, view_rotation: np.ndarray) -> bytes:
    field = "crustal_thickness_m" if view == "hc" else "mantle_lithosphere_thickness_m"
    gravity = planet.gravity_m_s2(world)
    cap = (
        lithosphere.max_crustal_thickness_m(gravity) if view == "hc"
        else lithosphere.max_mantle_lithosphere_thickness_m(gravity)
    )

    def cell_colors(flat_xyz: np.ndarray) -> np.ndarray | None:
        idx = _nearest_node_indices(world, flat_xyz)
        if idx is None:
            return None
        sampled = np.concatenate([p.collect(field) for p in world.plates])[idx]
        fraction = np.clip(sampled / cap, 0.0, 1.0)
        colors = np.stack((35 + 175 * fraction, 55 + 120 * fraction, 105 - 65 * fraction), axis=-1).astype(np.uint8)
        colors[sampled >= cap - 1e-6] = (255, 35, 210)
        return colors

    return _render_resampled_view(world, projection, width, height, view_rotation, cell_colors)


@dataclass(frozen=True)
class RiverStyle:
    """How _draw_rivers paints the selected segments. The defaults are the map's look; see
    each default's constant for what it does and why. bin/debug/river_style_sheet.py renders
    one world under several of these side by side, which is how the defaults were chosen
    (#933)."""

    alpha_min: float = RIVER_COLOR_BLEND_MIN_FRACTION
    alpha_max: float = RIVER_COLOR_BLEND_MAX_FRACTION
    water_min_percentile: float = RIVER_WATER_MIN_PERCENTILE
    water_ramp_gamma: float = RIVER_WATER_RAMP_GAMMA
    canyon_shade: float = RIVER_CANYON_SHADE
    meander_amplitude: float = RIVER_MEANDER_AMPLITUDE
    smooth_passes: int = RIVER_SMOOTH_PASSES
    wide_min_percentile: float = RIVER_WIDE_MIN_PERCENTILE
    width_max_mult: float = RIVER_LINE_WIDTH_MAX_MULT


RIVER_STYLE = RiverStyle()


def _percentile_rank(values: np.ndarray) -> np.ndarray:
    """0..1 percentile rank of each element of `values` among the others in the same array
    (0 = the smallest, 1 = the largest) via a double argsort -- evenly spread by construction
    regardless of how clustered the raw values happen to be, unlike a fraction of any single
    fixed scale. Ties get distinct adjacent ranks (which of two exactly-equal values ends up
    higher is arbitrary but stable); a single-element input returns 0.0 for it."""
    order = np.argsort(values)
    rank = np.empty(len(values))
    rank[order] = np.arange(len(values))
    return rank / max(len(values) - 1, 1)


def _river_network_is_long_enough(
    river: hydrology.RiverInfo, planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> bool:
    """Whether a network clears the fixed-angle length cutoff (30 default-density node spacings)."""
    if river.length_m is None:
        # Preserve hand-built pre-length fixtures; computed river networks always set length_m.
        return len(river.member_idx) >= 30 or river.num_tributaries >= 5
    cutoff = 30.0 * float(planet_radius_m) * line_spacing_rad(DEFAULT_NODE_DENSITY)
    return river.length_m >= cutoff


def _river_network_is_drawn(
    river: hydrology.RiverInfo, hide_short_networks: bool,
    planet_radius_m: float = PLANET_RADIUS_KM * 1000.0,
) -> bool:
    """Whether a map view draws this network: its mouth discharge is above
    RIVER_VISIBLE_MIN_FLOW_M3_S in every view, and it is also long enough in the views that
    hide short networks."""
    if river.flow_rate <= RIVER_VISIBLE_MIN_FLOW_M3_S:
        return False
    return not hide_short_networks or _river_network_is_long_enough(river, planet_radius_m)


def _extend_drawn_rivers_downstream(
    hydro, drawn: np.ndarray, channel_width: np.ndarray, mouths: set[int]
) -> tuple[np.ndarray, np.ndarray]:
    """Draws every river node downstream of a drawn one, all the way to its mouth. A river's
    last nodes before the coast are often new or reset cells whose channel hasn't grown past
    RIVER_VISIBLE_MIN_WIDTH_M yet, so the line used to stop one to three nodes short of the
    sea, a river to nowhere (issue #503). Only nodes below that floor are filled in, and they
    take the width of the drawn reach above them; a node drawn in its own right keeps its own
    width, so a river that narrows downstream is still drawn narrowing.

    The walk stops at the network's mouth (`mouths`, every `group_rivers` mouth_idx). A sink
    whose spill crosses a lake is a mouth whose `flow_target` is a river node of the outflow
    network beyond the rim, and that network is drawn or hidden on its own merits (#520)."""
    original = drawn
    drawn = drawn.copy()
    width = channel_width.astype(float).copy()
    flow_target = hydro.flow_target
    is_river = hydro.is_river
    for source in np.flatnonzero(original).tolist():
        node = source
        while True:
            target = int(flow_target[node])
            if node in mouths or target < 0 or original[target] or drawn[target] or not is_river[target] or flow_target[target] < 0:
                break
            drawn[target] = True
            width[target] = width[node]
            node = target
    return drawn, width


def _river_discharge_m3_s(hydro) -> np.ndarray:
    """Per-node physical discharge, from the legacy field when that is all a fixture has."""
    discharge_m3_s = hydro.discharge_m3_s
    if discharge_m3_s is None or len(discharge_m3_s) != len(hydro.points):
        # Hand-built internal fixtures may still carry only the legacy field.
        discharge_m3_s = hydrology.flow_accum_mm_yr_to_discharge_m3_s(hydro.flow_accum)
    return discharge_m3_s


def _river_water_fraction(hydro, river_idx: np.ndarray, style: RiverStyle = RIVER_STYLE) -> np.ndarray:
    """How much of each drawn river node's segment is water, in [0, 1]; the rest is canyon.
    See RIVER_WATER_MIN_PERCENTILE."""
    flow_percentile = _percentile_rank(_river_discharge_m3_s(hydro)[river_idx])
    ramp = np.clip((flow_percentile - style.water_min_percentile) / max(1.0 - style.water_min_percentile, 1e-9), 0.0, 1.0)
    return np.where(flow_percentile < style.water_min_percentile, 0.0, ramp**style.water_ramp_gamma)


def _rivers_to_draw(
    world: World, hide_short_networks: bool = False, style: RiverStyle = RIVER_STYLE
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Selects which river segments the general-purpose map views draw, how strongly each
    tints toward RIVER_COLOR_RGB, and how much (if at all) each widens past 1px.

    Returns (src_idx, color_alpha, width_frac): `src_idx` is each drawn river node, whose flow
    edge (`hydro.flow_target[src_idx]`, guaranteed >= 0) _draw_rivers draws as one segment, or
    as several along a spill path (`hydrology.flow_segments`). `color_alpha` is in [RIVER_COLOR_BLEND_MIN_FRACTION, RIVER_COLOR_BLEND_MAX_FRACTION], a percentile rank of this
    segment's own channel_width among every other segment drawn in this same call -- see
    RIVER_COLOR_RGB's own comment for why a rank beats a fixed fraction here. `width_frac` is
    in [0, 1], a percentile rank of this segment's own physical discharge (not channel_width -- see
    RIVER_COLOR_RGB's own comment for why) among the same drawn population, floored at
    RIVER_WIDE_MIN_PERCENTILE (0 below it, an ordinary 1px line) and reaching 1 at this call's
    single highest-flow segment.

    Candidates are the is_river networks (hydrology.py's top RIVER_FLOW_PERCENTILE of land
    physical discharge) that _river_network_is_drawn accepts: mouth discharge above the fixed
    RIVER_VISIBLE_MIN_FLOW_M3_S floor, so a dry world may draw no rivers at all, and with
    `hide_short_networks` also long enough. There is no cap on how many networks qualify.
    Individual segments whose channel is too narrow to be a visible river
    (RIVER_VISIBLE_MIN_WIDTH_M) are then dropped, except downstream of a drawn reach, which
    keeps the per-segment ImageDraw loop in _draw_rivers cheap.

    A stale/pre-#190 hydrology_cache (loaded from an old save, or a hand-built test fixture
    that doesn't set channel_width) has no channel_width of the right shape -- treated the same
    as "no cache at all," same guard convention as hydrology.sample_is_sea's own stale-cache
    check."""
    hydro = hydrology.display_cache(world)
    channel_width = getattr(hydro, "channel_width", None) if hydro is not None else None
    if hydro is None or channel_width is None or len(channel_width) != len(hydro.points):
        return np.empty(0, dtype=np.int64), np.empty(0), np.empty(0)

    discharge_m3_s = _river_discharge_m3_s(hydro)
    visible_mask = hydro.is_river & (hydro.flow_target >= 0) & (channel_width >= RIVER_VISIBLE_MIN_WIDTH_M)
    # No network's mouth can clear the discharge floor if no river node does, so skip grouping.
    if not np.any(discharge_m3_s[hydro.is_river] > RIVER_VISIBLE_MIN_FLOW_M3_S):
        return np.empty(0, dtype=np.int64), np.empty(0), np.empty(0)
    drawn_members = np.zeros(len(hydro.points), dtype=bool)
    rivers = hydrology.group_rivers(hydro)
    for river in rivers:
        if _river_network_is_drawn(river, hide_short_networks, planet.radius_m(world)):
            drawn_members[river.member_idx] = True
    visible_mask &= drawn_members
    if not np.any(visible_mask):
        return np.empty(0, dtype=np.int64), np.empty(0), np.empty(0)
    visible_mask, channel_width = _extend_drawn_rivers_downstream(
        hydro, visible_mask, channel_width, {river.mouth_idx for river in rivers}
    )
    candidates = np.where(visible_mask)[0]

    color_percentile = _percentile_rank(channel_width[candidates])
    color_alpha = style.alpha_min + (style.alpha_max - style.alpha_min) * color_percentile

    flow_percentile = _percentile_rank(discharge_m3_s[candidates])
    width_frac = np.clip((flow_percentile - style.wide_min_percentile) / (1.0 - style.wide_min_percentile), 0.0, 1.0)

    return candidates.astype(np.int64), color_alpha, width_frac


def _river_course_points(hydro, river_idx: np.ndarray, style: RiverStyle, spacing_rad: float) -> np.ndarray:
    """Unit-sphere positions to draw each node at: `hydro.points`, with the interior nodes of
    the drawn rivers displaced and smoothed per `style` (see RIVER_MEANDER_AMPLITUDE). Heads
    and mouths stay where the routing put them, so a river still starts and ends on its nodes."""
    points = np.asarray(hydro.points, dtype=float)
    if style.meander_amplitude <= 0.0 and style.smooth_passes <= 0:
        return points
    points = points.copy()
    discharge = _river_discharge_m3_s(hydro)
    drawn = np.zeros(len(points), dtype=bool)
    drawn[river_idx] = True
    # Each node's main upstream neighbour: its largest drawn inflow (the last write wins).
    upstream = np.full(len(points), -1, dtype=np.int64)
    by_flow = river_idx[np.argsort(discharge[river_idx], kind="stable")]
    upstream[hydro.flow_target[by_flow]] = by_flow
    downstream = hydro.flow_target[river_idx]
    interior = river_idx[(upstream[river_idx] >= 0) & drawn[downstream]]
    up, down = upstream[interior], hydro.flow_target[interior]
    if style.meander_amplitude > 0.0 and len(interior):
        here = points[interior]
        side = np.cross(here, points[down] - points[up])
        side /= np.maximum(np.linalg.norm(side, axis=1, keepdims=True), 1e-12)
        # A hash of the node's own position, so the same place always bends the same way.
        noise = np.modf(np.abs(np.sin(here @ np.array([127.1, 311.7, 74.7])) * 43758.5453))[0] * 2.0 - 1.0
        points[interior] = here + side * (noise * style.meander_amplitude * spacing_rad)[:, None]
    for _ in range(int(style.smooth_passes)):
        points[interior] = 0.5 * points[interior] + 0.25 * (points[up] + points[down])
    points[interior] /= np.linalg.norm(points[interior], axis=1, keepdims=True)
    return points


def drawn_river_segments(
    world: World, hide_short_networks: bool = True, style: RiverStyle = RIVER_STYLE,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Per-segment geometry and styling for the 2D map views and the tessellated WebGL line pass.

    Returns ``(from_xyz, to_xyz, water_alpha, canyon_alpha, width_frac)`` with ``(N, 3)``
    unit-sphere endpoints along the meandered/smoothed courses (``_river_course_points``) and
    length-``N`` arrays: ``water_alpha`` in ``[0, RIVER_COLOR_BLEND_MAX_FRACTION]``,
    ``canyon_alpha`` in ``[0, 1]`` (``1 - water_frac``), and ``width_frac`` in ``[0, 1]``.
    """
    hydro = hydrology.display_cache(world)
    if hydro is None:
        empty_pts = np.empty((0, 3), dtype=float)
        empty_val = np.empty(0, dtype=float)
        return empty_pts, empty_pts, empty_val, empty_val, empty_val
    river_idx, color_alpha, width_frac = _rivers_to_draw(world, hide_short_networks=hide_short_networks, style=style)
    if len(river_idx) == 0:
        empty_pts = np.empty((0, 3), dtype=float)
        empty_val = np.empty(0, dtype=float)
        return empty_pts, empty_pts, empty_val, empty_val, empty_val
    water_frac = _river_water_fraction(hydro, river_idx, style)
    # A spill hop is drawn along its spill path, so one node can own several segments (#520).
    from_idx, target_idx, owner, _ = hydrology.flow_segments(hydro, river_idx)
    course = _river_course_points(hydro, river_idx, style, line_spacing_rad(world.node_density))
    water_alpha = color_alpha[owner] * water_frac[owner]
    canyon_alpha = 1.0 - water_frac[owner]
    return course[from_idx], course[target_idx], water_alpha, canyon_alpha, width_frac[owner]


def _draw_rivers(
    image: Image.Image, world: World, projection: str, scale: float, offset_x: float, offset_y: float, pixel_scale: float, view_rotation: np.ndarray,
    hide_short_networks: bool = False,
    style: RiverStyle = RIVER_STYLE,
) -> Image.Image:
    """Draws each selected river segment (see _rivers_to_draw for which segments and how
    strongly each tints toward RIVER_COLOR_RGB) as a short line from a river node to its own
    downstream flow target, or, for a spill hop, along its spill path (hydrology.flow_segments).
    Each segment is a real, short 3D hop between two adjacent-in-the-flow-graph nodes, so _project_offset (not two independent _project_points
    calls) keeps it from being wrongly split across the antimeridian seam -- same technique
    _render_grid_arrays' own corner measurements already rely on.

    Takes and returns a plain Image (rather than drawing onto a caller-owned
    ImageDraw.ImageDraw, like _draw_coastline and the other _draw_* helpers do) because
    antialiasing the lines here needs the mask-blur-then-composite done in pixel-array space --
    see RIVER_BLUR_RADIUS_PX. Callers must rebind their own ImageDraw to the returned image
    before drawing anything else on top."""
    course_from, course_to, color_alpha, canyon_alpha, width_frac = drawn_river_segments(
        world, hide_short_networks=hide_short_networks, style=style,
    )
    if len(course_from) == 0:
        return image
    canyon_fill = np.round(255 * canyon_alpha).astype(int)

    width_px = np.maximum(
        np.round(pixel_scale * RIVER_LINE_WIDTH_PX * (1.0 + (style.width_max_mult - 1.0) * width_frac)).astype(int), 1
    )
    # Each line is drawn at a gray level equal to its own color-blend fraction rather than
    # always full 255 -- the mask-blur-then-composite below already treats the mask value as a
    # per-pixel blend-toward-river-color alpha, so a narrow channel's line lands closer to
    # the land color underneath it and a wide one lands closer to full river-blue, with no
    # separate compositing pass needed for the color blend.
    fill_value = np.clip(np.round(255 * color_alpha), 0, 255).astype(int)
    halo_fill_value = np.clip(np.round(fill_value * RIVER_HALO_FILL_FRACTION), 0, 255).astype(int)
    core_width_px = np.maximum(np.round(width_px * RIVER_CORE_WIDTH_FRACTION).astype(int), 1)

    from_points = _rotate(course_from, view_rotation)
    to_points = _rotate(course_to, view_rotation)
    _, from_lon = geometry.xyz_to_latlon(from_points)
    from_xy = _project_points(projection, from_points)
    to_xy = _project_offset(projection, to_points, from_lon)

    from_px = _to_pixels(scale, offset_x, offset_y, from_xy)
    to_px = _to_pixels(scale, offset_x, offset_y, to_xy)

    mask = Image.new("L", image.size, 0)
    mask_draw = ImageDraw.Draw(mask)
    canyon_mask = Image.new("L", image.size, 0)
    canyon_draw = ImageDraw.Draw(canyon_mask)
    for (x1, y1), (x2, y2), w, f, core_w, halo_f, canyon in zip(
        from_px, to_px, width_px, fill_value, core_width_px, halo_fill_value, canyon_fill
    ):
        if canyon:
            canyon_draw.line([(x1, y1), (x2, y2)], fill=int(canyon), width=1)
        if f == 0:
            continue
        if w > 1:
            # A wide river's own cross-section: a full-width, dimmer "halo" first, then a
            # narrower full-color "core" painted on top -- see RIVER_CORE_WIDTH_FRACTION's own
            # comment. An ordinary 1px line (the vast majority of drawn segments) skips this
            # entirely and is just one pass at its own color-blend fill, same as before.
            mask_draw.line([(x1, y1), (x2, y2)], fill=int(halo_f), width=int(w))
            mask_draw.line([(x1, y1), (x2, y2)], fill=int(f), width=int(core_w))
        else:
            mask_draw.line([(x1, y1), (x2, y2)], fill=int(f), width=int(w))
    blur = ImageFilter.GaussianBlur(radius=RIVER_BLUR_RADIUS_PX * pixel_scale)

    # Scaling R, G and B by one factor changes only the HSV value: hue and saturation stay the
    # land's own, so a canyon reads as carved ground rather than as water (RIVER_CANYON_SHADE).
    canyon_px = (np.asarray(canyon_mask.filter(blur), dtype=np.float32) / 255.0)[:, :, None]
    base_rgb = np.asarray(image, dtype=np.float32) * (1.0 - style.canyon_shade * canyon_px)
    alpha_px = (np.asarray(mask.filter(blur), dtype=np.float32) / 255.0)[:, :, None]
    blended = base_rgb * (1.0 - alpha_px) + np.array(RIVER_COLOR_RGB, dtype=np.float32) * alpha_px
    return Image.fromarray(np.clip(np.round(blended), 0, 255).astype(np.uint8), mode="RGB")


def _draw_coastline(
    draw: ImageDraw.ImageDraw, world: World, projection: str, scale: float, offset_x: float, offset_y: float, pixel_scale: float, view_rotation: np.ndarray
) -> None:
    """Draws the land/lake-vs-ocean boundary (see coastline.compute_coastline_segments) as a
    dark-halo-plus-light-line stroke, so it stays legible over any backdrop color. Each
    segment is a real, short step between two adjacent grid-cell corners, so _project_offset
    (not two independent _project_points calls) keeps it from being wrongly split across the
    antimeridian seam -- same technique _draw_rivers already uses for the same reason."""
    point_a, point_b = coastline.compute_coastline_segments(world)
    if len(point_a) == 0:
        return

    from_points = _rotate(point_a, view_rotation)
    to_points = _rotate(point_b, view_rotation)
    _, from_lon = geometry.xyz_to_latlon(from_points)
    from_xy = _project_points(projection, from_points)
    to_xy = _project_offset(projection, to_points, from_lon)

    from_px = _to_pixels(scale, offset_x, offset_y, from_xy)
    to_px = _to_pixels(scale, offset_x, offset_y, to_xy)
    halo_width_px = max(int(round(COASTLINE_HALO_WIDTH_PX * pixel_scale)), 1)
    line_width_px = max(int(round(COASTLINE_LINE_WIDTH_PX * pixel_scale)), 1)
    segments = list(zip(from_px, to_px))
    for (x1, y1), (x2, y2) in segments:
        draw.line([(x1, y1), (x2, y2)], fill=COASTLINE_HALO_RGB, width=halo_width_px)
    for (x1, y1), (x2, y2) in segments:
        draw.line([(x1, y1), (x2, y2)], fill=COASTLINE_COLOR_RGB, width=line_width_px)


@compute_threads.bounded
def render_png(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None = None,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> bytes:
    """Render `view` of `world` in `projection`, at `width`x`height` pixels, as PNG bytes.
    Mirrors what MapCanvas.tsx used to compute client-side from raw coordinate JSON -- this
    is now the only place that drawing logic lives. `view_rotation` (default identity, i.e.
    today's behavior exactly, center at lat=0/lon=0) is a pure render-time transform -- see
    _rotate's docstring and docs/simulation-model/maps-and-inspectors.md.

    `show_mountains`/`show_plains_plateaus` are the Elevation view's own legend toggles (see
    _classify_terrain_relief) -- silently ignored on every other view, both default `False`
    (an ordinary render pays no extra cost for them). `smooth_sea_ice` evaluates D6 sea ice
    at display resolution using bilinearly interpolated SST; `soft_sea_ice_edge` softens the
    transition between sea ice and open ocean."""
    if view_rotation is None:
        view_rotation = np.eye(3)
    request = MapRenderRequest(
        projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
        smooth_sea_ice, soft_sea_ice_edge,
    )
    snap = map_renderer.prepare(world, request)
    if snap is not None:
        png_bytes, _ = map_renderer.render(snap)
        assert png_bytes is not None
        return png_bytes
    return render_python_png(
        world, projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
        smooth_sea_ice, soft_sea_ice_edge,
    )


@compute_threads.bounded
def render_python_png(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> bytes:
    """Render only with the Python drawing path, without preparing a detached snapshot."""
    if projection == projections.GLOBE:
        return _render_globe(
            world, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
            smooth_sea_ice, soft_sea_ice_edge,
        )
    return _render_map_png(
        world, projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
        smooth_sea_ice, soft_sea_ice_edge,
    )


def _globe_transform(width: int, height: int) -> tuple[float, float, float]:
    """`(scale, offset_x, offset_y)` placing the unit disc in a `width`x`height` image -- the
    same bounding-box fit every other projection gets, which rotation.ts's getRenderTransform
    reproduces client-side."""
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    return _fit_view(_sphere_extent(projections.GLOBE), width, height, padding_px)


def _globe_source_size(width: int, height: int) -> tuple[int, int]:
    """The Behrmann map `_render_globe` resamples: wide enough that its x scale (scale_f *
    cos_phi0) is the globe's radius in pixels, capped at twice the requested size. Its padding
    grows with its width, so solve width = 2 pi radius_px + 2 * PADDING_PX * width / REFERENCE_WIDTH_PX."""
    radius_px = max(_globe_transform(width, height)[0], 1.0)
    cos_phi0 = np.cos(projections.BEHRMANN_STANDARD_PARALLEL)
    map_width = int(np.ceil(2 * np.pi * radius_px / (1 - 2 * PADDING_PX / REFERENCE_WIDTH_PX)))
    map_width = min(map_width, 2 * max(width, height))
    map_padding_px = PADDING_PX * map_width / REFERENCE_WIDTH_PX
    map_height = int(np.ceil((map_width - 2 * map_padding_px) / (np.pi * cos_phi0 * cos_phi0) + 2 * map_padding_px))
    return map_width, map_height


def _globe_source_rows(y: np.ndarray, scale: float, cy: float, height: int) -> np.ndarray:
    # Just inside the limb, rounding can select a pixel centred in the padding (#502).
    cos_phi0 = np.cos(projections.BEHRMANN_STANDARD_PARALLEL)
    # A tiny source may have no interior pixel centre. Keep the middle rows (#1420).
    first = min(int(np.ceil(cy - scale / cos_phi0 - 0.5)), (height - 1) // 2)
    return np.clip(np.floor(cy - scale * y / cos_phi0), first, height - 1 - first).astype(np.intp)


def _render_globe(
    world: World,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    show_mountains: bool,
    show_plains_plateaus: bool,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> bytes:
    """The "globe" projection (#497): render the view in Behrmann, then resample it onto the
    orthographic disc of the facing hemisphere, so every view (and the Record path) gets a
    globe without each renderer learning to hide the far side.

    Behrmann's y is sin(lat), exactly the orthographic y, so only x is resampled. The map is
    rendered at the width that matches the globe's pixels per radian of longitude at the
    disc's centre, so the middle of the globe is no blurrier than a flat map; its strokes are
    scaled back down (`_STROKE_SCALE`) so lines come out as thick as on a flat map of the
    requested size. Sampling is nearest-neighbour so the Combined/Biome views' alpha-encoded
    biome ids survive."""
    scale, offset_x, offset_y = _globe_transform(width, height)
    cos_phi0 = np.cos(projections.BEHRMANN_STANDARD_PARALLEL)
    map_width, map_height = _globe_source_size(width, height)
    map_padding_px = PADDING_PX * map_width / REFERENCE_WIDTH_PX
    # At the disc's centre one map pixel spans one globe pixel across and cos^2(phi0) of one
    # down; scaling strokes by the geometric mean of the two keeps them at a flat map's weight.
    stroke_token = _STROKE_SCALE.set(float(width / (map_width * cos_phi0)))
    try:
        flat = Image.open(io.BytesIO(_render_map_png(
            world, "behrmann", view, map_width, map_height, view_rotation, show_mountains, show_plains_plateaus,
            smooth_sea_ice, soft_sea_ice_edge,
        )))
    finally:
        _STROKE_SCALE.reset(stroke_token)
    source = np.asarray(flat)
    map_scale, map_offset_x, map_offset_y = _fit_view(_sphere_extent("behrmann"), map_width, map_height, map_padding_px)

    xs = (np.arange(width) + 0.5 - offset_x) / scale
    ys = (offset_y - (np.arange(height) + 0.5)) / scale
    x, y = np.meshgrid(xs, ys)
    on_disc = x * x + y * y <= 1.0
    depth = np.sqrt(np.clip(1.0 - x * x - y * y, 0.0, 1.0))
    lon = np.arctan2(x, depth)
    map_x = np.clip(np.floor(map_scale * lon * cos_phi0 + map_offset_x), 0, map_width - 1).astype(np.intp)
    map_y = _globe_source_rows(y, map_scale, map_offset_y, map_height)

    # The map's own corner is its background, alpha included (Combined/Biome encode ids there).
    out = np.broadcast_to(source[0, 0], (height, width) + source.shape[2:]).copy()
    out[on_disc] = source[map_y[on_disc], map_x[on_disc]]
    return _encode_image(Image.fromarray(out, mode=flat.mode))


def _render_map_png(  # noqa: C901
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> bytes:
    """render_png for the flat (one-to-one) projections."""
    pixel_scale = _stroke_scale(width)
    padding_px = PADDING_PX * width / REFERENCE_WIDTH_PX
    blank = np.full((height, width, 3), BACKGROUND_RGB, dtype=np.uint8)

    if view in CLIMATE_VIEWS:
        return _render_climate_view(world, projection, view, width, height, view_rotation, smooth_sea_ice=smooth_sea_ice)
    if view == "biome":
        return _render_biome_view(
            world, projection, width, height, view_rotation,
            smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
        )
    if view == "combined":
        return _render_combined_view(
            world, projection, width, height, view_rotation,
            smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
        )
    if view in RESOURCE_VIEWS:
        return _render_resource_view(world, projection, view, width, height, view_rotation)
    if view == "speckle":
        return _render_speckle_view(world, projection, width, height, view_rotation)
    if view == "geomorph":
        return _render_geomorph_view(world, projection, width, height, view_rotation)
    if view == "elevReason":
        return _render_elev_reason_view(world, projection, width, height, view_rotation)
    if view == "overlapAge":
        return _render_overlap_age_view(world, projection, width, height, view_rotation)
    if view == "crustType":
        return _render_crust_type_view(world, projection, width, height, view_rotation)
    if view in ("hc", "hm"):
        return _render_thickness_view(world, projection, view, width, height, view_rotation)
    if view == "craton":
        return _render_craton_view(world, projection, width, height, view_rotation)
    if view == "plumes":
        return _render_plumes_view(world, projection, width, height, view_rotation)
    if view in LAYER_VIEWS:
        return _render_overlay_layer(world, view, projection, width, height, view_rotation)
    from . import map_overlays  # imports this module, so not at the top

    if view in map_overlays.OVERLAY_LAYERS:
        return map_overlays.render_overlay_layer(world, view, projection, width, height, view_rotation)
    if view == "nodeAge":
        return _render_node_age_view(world, projection, width, height, view_rotation)

    if not world.plates:
        return _encode_image(Image.fromarray(blank, mode="RGB"))

    show_terrain_relief = view == "elevation" and (show_mountains or show_plains_plateaus)
    grid = (
        _render_grid_arrays(
            world, projection, view_rotation, show_terrain_relief,
            include_surface_ice=view == "elevation", smooth_sea_ice=smooth_sea_ice,
        )
        if view in ("elevation", "plates")
        else None
    )
    tectonics = {p.plate_id: _plate_tectonics(projection, p, view_rotation) for p in world.plates}

    detail_lines = []  # (projected_xy, elevation) per non-empty plate, "platesDetail" only --
    # one chunk per plate: each chunk is independently projected/colored/filled with no
    # node-connecting drawing.
    if view == "platesDetail":
        for plate in world.plates:
            points, elevation = plate.all_points_and_elevation()
            if len(points) == 0:
                continue
            xy = _project_points(projection, _rotate(points, view_rotation))
            detail_lines.append((xy, elevation))

    # Bounding box over every coordinate this view will draw (matches the old client-side
    # computation) so switching views never rescales or re-centers the map.
    bbox_chunks = []
    if grid is not None:
        bbox_chunks.append(grid[0])
    for info in tectonics.values():
        if len(info["boundary"]) > 0:
            bbox_chunks.append(info["boundary"])
        if info["pole"] is not None:
            bbox_chunks.append(info["pole"][None, :])
        # The rotation arc itself isn't included here: it's a fixed-pixel-radius decoration
        # drawn around the pole point after the transform is already fixed (see
        # _draw_rotation_arc), not additional world-space data to fit on screen.
    for xy, _ in detail_lines:
        bbox_chunks.append(xy)

    if not bbox_chunks:
        return _encode_image(Image.fromarray(blank, mode="RGB"))

    all_xy = np.concatenate(bbox_chunks, axis=0)
    scale, offset_x, offset_y = _fit_view(all_xy, width, height, padding_px)

    pixels = blank.copy()

    if grid is not None:
        xy, elev, owner, lake_depth, glacier_depth, is_volcano, is_sea, half_w, half_h, hillshade, *rest = grid
        terrain_relief = rest[0] if show_terrain_relief else None
        surface_ice = rest[-1] if view == "elevation" else None
        elev = elev + glacier_depth if surface_ice is not None else elev
        centers = _to_pixels(scale, offset_x, offset_y, xy)
        hw_px = half_w * scale * CELL_OVERLAP_FACTOR
        hh_px = half_h * scale * CELL_OVERLAP_FACTOR
        colors = elevation_colors(elev, world.sea_level_m) if view == "elevation" else plate_colors(owner)
        # Directional hillshade (see the module comment above _compute_hillshade, and
        # _channel_incision_m for how a deep-and-wide-enough channel already shows up as real
        # carved relief within it) lights every cell by its own local surface normal --
        # "elevation" only: "plates" is a categorical mosaic with no elevation-relief
        # information to light in the first place.
        if view == "elevation":
            cell_shade = hillshade
            if np.any(cell_shade != 1.0):
                colors = np.clip(np.round(colors.astype(np.float32) * cell_shade[:, None]), 0, 255).astype(np.uint8)
        # "Mountains" / "Plains & Plateaus" legend toggles: a translucent wash (not a flat
        # swap, unlike the lake/glacier/volcano overlays below) so the hypsometric colour
        # underneath stays legible -- the point is to show *which* land is which, not to hide
        # the elevation. Applied before those flat overlays so a lake/glacier still fully wins
        # over a terrain tint wherever both would otherwise apply.
        if terrain_relief is not None:
            for code, on, rgb in (
                (_TERRAIN_MOUNTAIN, show_mountains, MOUNTAIN_OVERLAY_RGB),
                (_TERRAIN_PLAINS_PLATEAU, show_plains_plateaus, PLAINS_PLATEAU_OVERLAY_RGB),
            ):
                mask = on & (terrain_relief == code)
                if np.any(mask):
                    blended = colors.astype(np.float32) * (1.0 - TERRAIN_OVERLAY_ALPHA) + np.array(rgb, dtype=np.float32) * TERRAIN_OVERLAY_ALPHA
                    colors = np.where(mask[:, None], np.clip(np.round(blended), 0, 255).astype(np.uint8), colors)
        # Baked directly into the raster rather than a separate overlay/toggle: always
        # visible, no separate overlay needed, and a lake (or a glacier) is meaningful on
        # every view that shows terrain at all (matches how ocean itself isn't specially
        # toggle-able either).
        # Volcano is skipped on "elevation" specifically -- its saturated red used to
        # overwrite the actual hypsometric elevation color at every volcanic node, defeating
        # the point of an elevation view there (see VOLCANO_COLOR_RGB's own callers below);
        # it's still drawn on "plates", a categorical view with no elevation information to
        # lose. Glacier drawn last so ice wins on the rare cell where more than one overlay
        # would apply (a lake that just froze this same step still shows lake_depth from the
        # previous render's snapshot for one extra frame in the worst case, and a volcano
        # cold enough to glaciate should read as ice-covered, not lava-red) -- ice is the
        # more physically current/visually dominant state there.
        is_lake = lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
        if np.any(is_lake):
            is_sea_cell = is_lake & is_sea
            lake_rgb = np.where(is_sea_cell[:, None], np.array(SEA_COLOR_RGB, dtype=np.uint8), np.array(LAKE_COLOR_RGB, dtype=np.uint8))
            colors = np.where(is_lake[:, None], lake_rgb, colors)
        if view != "elevation" and np.any(is_volcano):
            colors = np.where(is_volcano[:, None], np.array(VOLCANO_COLOR_RGB, dtype=np.uint8), colors)
        if surface_ice is not None:
            # Keep the ice palette while letting altitude and the ice surface's own
            # slope distinguish a low glacier tongue from the top of an ice sheet.
            glacier_tone = GLACIER_TONE_BASE + GLACIER_TONE_RANGE * np.clip(
                (elev - world.sea_level_m) / GLACIER_TONE_FULL_ELEVATION_M, 0.0, 1.0,
            )
            colors = np.rint(
                _surface_ice_colors(colors, surface_ice, hillshade, glacier_tone, soft_sea_ice_edge=soft_sea_ice_edge)
            ).astype(np.uint8)
        else:
            colors = np.where(
                (glacier_depth >= hydrology.GLACIER_VISIBLE_DEPTH_M)[:, None], GLACIER_COLOR_RGB, colors,
            ).astype(np.uint8)
        _fill_sphere(
            pixels, centers, hw_px, hh_px, colors, projection, view_rotation, xy,
            lattice_fit=(scale, offset_x, offset_y),
        )

    if detail_lines:
        dot_radius = NODE_DOT_RADIUS_PX * pixel_scale
        for xy, elev in detail_lines:
            centers = _to_pixels(scale, offset_x, offset_y, xy)
            colors = elevation_colors(elev, world.sea_level_m)
            _fill_rects(pixels, centers, dot_radius, dot_radius, colors)

    image = Image.fromarray(pixels, mode="RGB")
    if view == "elevation":
        # Same cheap post-fill anti-aliasing the Combined view uses (see CELL_BLUR_RADIUS_PX):
        # the hypsometric raster reads as a continuous surface, so softening the cell-grid
        # jaggies -- before rivers/graticule go on top -- makes coastlines and contours match
        # what "Elevation & Biome" shows. "plates" stays un-blurred: it's a categorical mosaic.
        image = image.filter(ImageFilter.GaussianBlur(radius=CELL_BLUR_RADIUS_PX * width / REFERENCE_WIDTH_PX))
    image = _draw_rivers(
        image, world, projection, scale, offset_x, offset_y, pixel_scale, view_rotation,
        hide_short_networks=view == "elevation",
    )
    draw = ImageDraw.Draw(image)

    if view in ("plates", "platesDetail"):
        for plate in world.plates:
            info = tectonics[plate.plate_id]
            color = tuple(int(c) for c in plate_colors(np.array([plate.plate_id]))[0])

            if len(info["boundary"]) > 0:
                boundary_px = _to_pixels(scale, offset_x, offset_y, info["boundary"])
                _stroke_robust_loop(draw, boundary_px, color, BOUNDARY_LINE_WIDTH_PX * pixel_scale)

            if view == "plates" and info["rotation_arc"] is not None:
                _draw_rotation_arc(draw, projection, info["rotation_arc"], scale, offset_x, offset_y, pixel_scale, view_rotation)

            if view == "plates" and info["pole"] is not None:
                px, py = _to_pixels(scale, offset_x, offset_y, info["pole"][None, :])[0]
                r = POLE_RADIUS_PX * pixel_scale
                # Filled with the plate's own color (matching its boundary/arc) rather than
                # a fixed color, with a white outline for contrast against the fill -- since
                # the pole can land anywhere on the map (see _plate_tectonics), color is what
                # ties a pole marker back to the plate it belongs to.
                draw.ellipse([px - r, py - r, px + r, py + r], fill=color, outline=(255, 255, 255), width=1)

    # No server-side legend here -- see the "No server-side legend" comment in
    # _render_climate_view above; the same client-side overlay covers elevation/plates/
    # platesDetail too.
    return _encode_image(image)


_ORIG_RENDER_MAP_PNG = _render_map_png


def _encode_image(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def render_png_base64(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None = None,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> str:
    return base64.b64encode(
        render_png(
            world, projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
            smooth_sea_ice, soft_sea_ice_edge,
        )
    ).decode("ascii")


def render_python_png_base64(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None = None,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> str:
    if view_rotation is None:
        view_rotation = np.eye(3)
    return base64.b64encode(
        render_python_png(
            world, projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
            smooth_sea_ice, soft_sea_ice_edge,
        )
    ).decode("ascii")


_ORIG_RENDER_PNG = render_png
_ORIG_RENDER_PNG_BASE64 = render_png_base64


# How long each animation frame is shown, milliseconds -- matches frontend/src/App.tsx's own
# PLAY_INTERVAL_MS, so a saved video plays back at the same pace clicking Play already does.
ANIMATION_FRAME_DURATION_MS = 400
# The playback frame rate that duration implies (5/2 fps at 400ms/frame). H.264 is happy with
# a low fps; PyAV's add_stream wants an exact rational rate, not a float.
ANIMATION_FPS = Fraction(1000, ANIMATION_FRAME_DURATION_MS)
# libx264 quality knob (0 lossless .. 51 worst). 20 is visually lossless for a flat-shaded
# map at this scale while keeping the file a small fraction of the equivalent GIF's size.
ANIMATION_CRF = "20"
# Same heartbeat interval world.py's generate/step streams use (#611) -- a slow frame
# batch reads as alive, not stalled, to the frontend's 3-minute idle watchdog.
ANIMATION_HEARTBEAT_INTERVAL_S = PROGRESS_HEARTBEAT_INTERVAL_S


@compute_threads.bounded
def _run_cancellable_step(
    world: World,
    step_fn: Callable[[World, float], None],
    step_years: float,
    stop_event: threading.Event | None,
) -> bool:
    """Run one `step_fn(world, step_years)` under `stop_event` cancellation.

    Stages mutations on an in-memory copy so `world` is never left half-stepped or
    observed in a torn state by lock-free readers if cancelled. Returns True if the step
    completed and was committed to `world`, False if `stop_event` cancelled it.
    """
    if stop_event is None:
        step_fn(world, step_years)
        return True
    if stop_event.is_set():
        return False
    working = copy.deepcopy(world)
    try:
        with trace.cancellation_scope(stop_event):
            step_fn(working, step_years)
        world.__dict__.update(working.__dict__)
        return True
    except trace.StepCancelled:
        return False
    finally:
        working = None


def _encode_png_to_mp4(png_bytes: bytes, enc_w: int, enc_h: int, stream, container) -> None:
    frame_img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    if frame_img.size != (enc_w, enc_h):
        frame_img = frame_img.crop((0, 0, enc_w, enc_h))
    av_frame = av.VideoFrame.from_ndarray(np.asarray(frame_img), format="rgb24")
    for packet in stream.encode(av_frame):
        container.mux(packet)


@compute_threads.bounded
def _encode_rgb_to_mp4(rgb24: np.ndarray, enc_w: int, enc_h: int, stream, container) -> None:
    if rgb24.shape[1] != enc_w or rgb24.shape[0] != enc_h:
        rgb24 = rgb24[:enc_h, :enc_w, :]
    av_frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb24), format="rgb24")
    for packet in stream.encode(av_frame):
        container.mux(packet)


class _ParallelRustPreviewRenderer:
    """Renders intermediate step previews on a background thread via Rust without holding the session lock."""

    def __init__(
        self,
        projection: str,
        view: str,
        width: int,
        height: int,
        view_rotation: np.ndarray | None,
        on_preview: Callable[[bytes, float, dict | None, float | None], None],
    ) -> None:
        self._projection = projection
        self._view = view
        self._width = width
        self._height = height
        self._view_rotation = None if view_rotation is None else np.array(view_rotation, copy=True)
        self._on_preview = on_preview
        self._closed = threading.Event()
        self._floor_lock = threading.Lock()
        self._min_elapsed_years = float("-inf")
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="animate-preview")
        self._pending: concurrent.futures.Future | None = None

    def advance_floor(self, elapsed_years: float) -> None:
        with self._floor_lock:
            if elapsed_years > self._min_elapsed_years:
                self._min_elapsed_years = elapsed_years

    def maybe_submit(self, world: World, seconds_per_step: float | None) -> None:
        if self._closed.is_set():
            return
        if self._pending is not None and not self._pending.done():
            return
        snap = _render_rust.build_render_snapshot(
            world, self._projection, self._view, self._width, self._height, self._view_rotation
        )
        if snap is None:
            return
        elapsed_years = world.elapsed_years
        stats = copy.deepcopy(world.stats_history[-1]) if world.stats_history else None
        self._pending = self._pool.submit(self._render_one, snap, elapsed_years, stats, seconds_per_step)

    def _render_one(
        self,
        snap: _render_rust.RenderSnapshot,
        elapsed_years: float,
        stats: dict | None,
        seconds_per_step: float | None,
    ) -> None:
        with self._floor_lock:
            if self._closed.is_set() or elapsed_years < self._min_elapsed_years:
                return
        try:
            png_bytes, _ = _render_rust.render_snapshot(snap, want_png=True, want_rgb=False)
            if png_bytes is None:
                return
            with self._floor_lock:
                if self._closed.is_set() or elapsed_years < self._min_elapsed_years:
                    return
                self._min_elapsed_years = elapsed_years
                # Publish before a newer heartbeat or frame can advance the floor (#1409).
                self._on_preview(png_bytes, elapsed_years, stats, seconds_per_step)
        except Exception:  # noqa: BLE001 -- preview render must never fail the real animation
            logging.getLogger(__name__).debug("intermediate Rust animation preview render failed", exc_info=True)

    def close(self) -> None:
        self._closed.set()
        self._pool.shutdown(wait=True)


def _render_rust_frame_pair(snap: _render_rust.RenderSnapshot) -> tuple[bytes, np.ndarray]:
    png_bytes, rgb24 = _render_rust.render_snapshot(snap, want_png=True, want_rgb=True)
    assert png_bytes is not None and rgb24 is not None
    return png_bytes, rgb24


def _flush_pending_frame(pending_frame, enc_w: int, enc_h: int, stream, container) -> tuple[int, bytes, float]:
    prev_num, prev_elapsed, prev_future = pending_frame
    png_bytes, rgb24 = prev_future.result()
    _encode_rgb_to_mp4(rgb24, enc_w, enc_h, stream, container)
    return prev_num, png_bytes, prev_elapsed


def _flush_pending_box(
    pending_box: list,
    frames_box: list[int],
    enc_w: int,
    enc_h: int,
    stream,
    container,
    preview_renderer: _ParallelRustPreviewRenderer | None,
) -> tuple[int, bytes, float] | None:
    pending_frame = pending_box[0]
    if pending_frame is None:
        return None
    pending_box[0] = None
    prev_num, prev_png, prev_elapsed = _flush_pending_frame(pending_frame, enc_w, enc_h, stream, container)
    frames_box[0] = prev_num
    if preview_renderer is not None:
        preview_renderer.advance_floor(prev_elapsed)
    return prev_num, prev_png, prev_elapsed


@compute_threads.bounded
def _render_sync_frame(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None,
    enc_w: int,
    enc_h: int,
    stream,
    container,
    *,
    rust_eligible: bool,
) -> bytes:
    if rust_eligible:
        snap = _render_rust.build_render_snapshot(world, projection, view, width, height, view_rotation)
        if snap is not None:
            png_bytes, rgb24 = _render_rust_frame_pair(snap)
            _encode_rgb_to_mp4(rgb24, enc_w, enc_h, stream, container)
            return png_bytes
    png_bytes = render_png(world, projection, view, width, height, view_rotation)
    _encode_png_to_mp4(png_bytes, enc_w, enc_h, stream, container)
    return png_bytes


def _run_animation_step_batch(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    step_fn,
    step_years: float,
    steps_per_frame: int,
    stop_event,
    step_durations: deque[float],
    on_step_timing: Callable[[float], None] | None,
    on_preview: Callable[[bytes, float, dict | None, float | None], None] | None,
    preview_renderer: _ParallelRustPreviewRenderer | None,
    clock: HeartbeatClock,
    frame_num: int,
    num_frames: int,
    pending_box: list,
    frames_box: list[int],
    enc_w: int,
    enc_h: int,
    stream,
    container,
):
    """Run one frame's `steps_per_frame` steps, flushing any finished prior frame before newer output."""
    stopped_early = False
    for step_idx in range(steps_per_frame):
        t0 = time.monotonic()
        if not _run_cancellable_step(world, step_fn, step_years, stop_event):
            stopped_early = True
            break
        step_durations.append(time.monotonic() - t0)
        seconds_per_step = sum(step_durations) / len(step_durations)
        if on_step_timing is not None:
            on_step_timing(seconds_per_step)
        if pending_box[0] is not None and pending_box[0][2].done():
            flushed = _flush_pending_box(
                pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
            )
            if flushed is not None:
                prev_num, prev_png, prev_elapsed = flushed
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                clock.stamp()
        if on_preview is not None and step_idx < steps_per_frame - 1:
            if pending_box[0] is not None:
                prev_num, prev_png, prev_elapsed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                clock.stamp()
            if preview_renderer is not None:
                preview_renderer.maybe_submit(world, seconds_per_step)
            else:
                preview_png = render_png(world, projection, view, width, height, view_rotation)
                preview_stats = world.stats_history[-1] if world.stats_history else None
                on_preview(preview_png, world.elapsed_years, preview_stats, seconds_per_step)
                clock.stamp()
        if clock.due():
            if pending_box[0] is not None:
                prev_num, prev_png, prev_elapsed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
            if preview_renderer is not None:
                preview_renderer.advance_floor(world.elapsed_years)
            yield ("heartbeat", frame_num, num_frames, world.elapsed_years)
    return stopped_early


class Mp4FrameEncoder:
    """An in-memory H.264/MP4 writer fed one frame at a time (shared by the server-rendered
    `stream_animation_mp4` and the client-rendered tessellated recordings).

    H.264's yuv420p pixel format needs even dimensions, so an odd width/height is cropped by a
    single pixel rather than rejected. `+faststart` relocates the moov atom to the front so a
    <video> element can begin playback before the whole blob has arrived."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width - (width % 2), height - (height % 2)
        self._buf = io.BytesIO()
        self.container = av.open(self._buf, mode="w", format="mp4")
        self.stream = self.container.add_stream("libx264", rate=ANIMATION_FPS)
        self.stream.width, self.stream.height = self.width, self.height
        self.stream.pix_fmt = "yuv420p"
        # Frame threading changes decoded pixels and can overlap a later step
        # after encode() returns. Keep the same serial codec in all modes (#1409).
        self.stream.codec_context.thread_count = 1
        self.stream.options = {"crf": ANIMATION_CRF, "movflags": "+faststart"}

    def add_rgb(self, rgb24: np.ndarray) -> None:
        _encode_rgb_to_mp4(rgb24, self.width, self.height, self.stream, self.container)

    @compute_threads.bounded
    def flush(self) -> None:
        for packet in self.stream.encode():
            self.container.mux(packet)

    def close(self) -> None:
        """Idempotent; must run even for an abandoned run, or the native libx264 context leaks."""
        self.container.close()

    def getvalue(self) -> bytes:
        return self._buf.getvalue()


def stream_animation_mp4(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    step_years: float,
    steps_per_frame: int,
    num_frames: int,
    step_fn=step_world,
    stop_event=None,
    on_preview: Callable[[bytes, float, dict | None, float | None], None] | None = None,
    on_step_timing: Callable[[float], None] | None = None,
    parallel_render: bool | None = None,
    on_frame_boundary: Callable[[int, float], None] | None = None,
):
    """Generator driving the "Record" toolbar action. Renders `world`'s progress in
    `view`/`projection` as an H.264/MP4 video -- frame 0 is the world's current state, and
    each of the `num_frames - 1` frames after it is `steps_per_frame` real `step_fn` calls of
    `step_years` further along -- i.e. each frame costs `steps_per_frame` genuine simulation
    steps, only the last of which gets rendered/encoded, the same as clicking Step
    `steps_per_frame` times and only then looking at the map. This is deliberately *not* one
    bigger `step_fn(world, steps_per_frame * step_years)` call: plate deformation, erosion,
    and volcanism's per-step eruption-chance roll all key off individual step calls, so a
    coarser render cadence (a bigger `steps_per_frame`) still simulates at the same
    granularity as `step_years` alone would, it just skips rendering most of the intermediate
    states. `steps_per_frame=1` makes every frame a real step, while the UI defaults to 10.
    So this permanently advances `world` by
    `(num_frames - 1) * steps_per_frame * step_years` years total (see main.py's
    `/world/animate` -- deliberately not a side-effect-free preview, same "the map really did
    move forward" semantics manually clicking Step that many times would have).

    `stop_event` (a `threading.Event`, checked before and cooperatively during every
    `step_fn` call via `trace.cancellation_scope` -- see main.py's `animation_stop_event` /
    POST /world/animate/stop) lets a caller end the run early without losing the video:
    once set, any in-progress step is cancelled and rolled back to its pre-step whole-step
    state (so `world` is never left half-stepped), any already-rendered or currently
    rendering frame is kept, and the loop breaks so the encoder flushes and returns a
    complete (just shorter) MP4. This is what backs the frontend's "keep going until Stop
    is pressed" animation mode -- `num_frames` there is still a real, finite ceiling (so
    an unattended run can't loop forever), just one the caller isn't expected to reach.

    Yields `("progress", frames_done, num_frames, frame_png_bytes, elapsed_years)` as each
    frame finishes encoding -- `elapsed_years` is `world.elapsed_years` *after* that frame's
    step, so a caller can drive a live elapsed-time counter off the stream instead of it
    sitting frozen until the whole run (and its final world summary) completes -- then a
    final `("done", mp4_bytes, stopped_early, error)` carrying the video, whether
    `stop_event` ended the run early, and an error string if a step or render failed
    after at least one frame. By default for Rust-eligible views (`parallel_render=None`),
    background frame rendering overlaps the next frame's steps, so `("progress", ...)` for
    frame `k` can arrive mid-batch after `world` has already begun stepping frame `k + 1`.
    Callers that persist world checkpoints or drain queued controls must therefore act inside
    `on_frame_boundary(frame_num, elapsed_years)` (invoked synchronously right before queuing
    the background render at the exact end of frame `k`) rather than on `"progress"` receipt.
    While a frame's step batch runs, yields `("heartbeat", frame, num_frames, elapsed_years)`
    whenever more than ANIMATION_HEARTBEAT_INTERVAL_S has passed since the last yield:
    a batch of slow steps with no other output tripped the client's idle watchdog
    (#611), and these imageless ticks reset that timer without checkpointing or
    rendering a partially-stepped frame. Streaming frame-by-frame lets the caller
    show a real progress bar -- and paint each frame onto the live map -- instead of
    blocking the client on one opaque request that can take minutes on
    a big world (up to num_frames frames, each up to steps_per_frame step_world calls + one
    render).

    MP4 replaces the animated GIF this used to emit: an order of magnitude smaller on the
    wire for the same frames, and no 256-color quantization (the GIF path had to quantize
    every frame against the first frame's palette just to stop static regions flickering).
    H.264's yuv420p pixel format needs even dimensions, so an odd requested width/height is
    cropped by a single pixel here rather than rejected upstream."""
    encoder = Mp4FrameEncoder(width, height)
    enc_w, enc_h = encoder.width, encoder.height
    stream, container = encoder.stream, encoder.container

    rust_eligible = (
        render_png is _ORIG_RENDER_PNG
        and _render_rust.can_render_rust(
            world,
            projection,
            view,
            orig_render_map_png=_ORIG_RENDER_MAP_PNG,
            current_render_map_png=_render_map_png,
        )
    )
    if parallel_render is None:
        use_parallel = rust_eligible and os.environ.get("MANTLE_BLOOM_PARALLEL_RENDER") != "0"
    else:
        use_parallel = bool(parallel_render) and rust_eligible

    # Do not pipeline a second CPU-intensive task alongside a bounded step.
    use_parallel = use_parallel and compute_threads.LIMIT is None
    stopped_early = False
    failure = None
    frames_box = [0]
    clock = HeartbeatClock()
    step_durations: deque[float] = deque(maxlen=10)
    preview_renderer = (
        _ParallelRustPreviewRenderer(projection, view, width, height, view_rotation, on_preview)
        if (on_preview is not None and use_parallel)
        else None
    )
    frame_pool = (
        concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="animate-render")
        if (use_parallel and num_frames > 2)
        else None
    )
    pending_box: list = [None]
    try:
        try:
            for i in range(num_frames):
                if i > 0:
                    stopped_early = yield from _run_animation_step_batch(
                        world, projection, view, width, height, view_rotation,
                        step_fn, step_years, steps_per_frame, stop_event,
                        step_durations, on_step_timing, on_preview, preview_renderer,
                        clock, i + 1, num_frames,
                        pending_box, frames_box, enc_w, enc_h, stream, container,
                    )
                    if stopped_early:
                        break
                flushed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                if flushed is not None:
                    prev_num, prev_png, prev_elapsed = flushed
                    yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                    clock.stamp()
                snap = (
                    _render_rust.build_render_snapshot(world, projection, view, width, height, view_rotation)
                    if (
                        frame_pool is not None
                        and 0 < i < num_frames - 1
                        and not (stop_event is not None and stop_event.is_set())
                    )
                    else None
                )
                if snap is not None:
                    assert frame_pool is not None
                    fut = frame_pool.submit(_render_rust_frame_pair, snap)
                    pending_box[0] = (i + 1, world.elapsed_years, fut)
                    if on_frame_boundary is not None:
                        on_frame_boundary(i + 1, world.elapsed_years)
                else:
                    png_bytes = _render_sync_frame(
                        world, projection, view, width, height, view_rotation,
                        enc_w, enc_h, stream, container, rust_eligible=rust_eligible,
                    )
                    frames_box[0] = i + 1
                    if preview_renderer is not None:
                        preview_renderer.advance_floor(world.elapsed_years)
                    yield ("progress", i + 1, num_frames, png_bytes, world.elapsed_years)
                    clock.stamp()
            flushed = _flush_pending_box(
                pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
            )
            if flushed is not None:
                prev_num, prev_png, prev_elapsed = flushed
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
        except Exception as exc:  # noqa: BLE001 -- preserve completed frames on a failed step or render
            if pending_box[0] is not None:
                try:
                    _flush_pending_box(
                        pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                    )
                    # Do NOT yield ("progress", ...): when a step fails mid-batch, `world` may be
                    # half-stepped, so yielding "progress" would make main._animate_message_line
                    # checkpoint a mid-batch world (#638). Keep the encoded MP4 frame only.
                except Exception:  # noqa: BLE001 -- original failure takes precedence
                    pass
            if not frames_box[0]:
                raise
            logging.getLogger(__name__).exception("animation failed after frame %s", frames_box[0])
            failure = f"{type(exc).__name__}: {exc}"

        encoder.flush()  # libx264's remaining buffered frames
    finally:
        if preview_renderer is not None:
            preview_renderer.close()
        if frame_pool is not None:
            frame_pool.shutdown(wait=True)
        # A disconnected client abandons this generator mid-loop (see main.py's animate
        # GeneratorExit path): the encoder context must still be closed, or each abandoned
        # run leaks a native libx264 context. Closed exactly once -- normal completion
        # reaches this same finally instead of closing inline above.
        encoder.close()
    yield ("done", encoder.getvalue(), stopped_early, failure)
