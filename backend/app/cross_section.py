"""Zoomable spherical-polar mantle cross-section renderer (#360, RFC 0023 Stage 1b).

Projects surface-sampled crust/lithosphere columns, mantle shells, plume conduits,
horizons (660 km transition zone and 2,890 km CMB), and (from Stage 1b Milestone 2)
passive 3-D slabs onto a radial spherical-polar wedge from 350 km to 2,890 km depth.
Surface-sampled mantle-flow directions are projected into the upper mantle (<= 660 km).
"""

from __future__ import annotations

import base64
import io
import math
from dataclasses import dataclass

from . import compute_threads

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

from . import contact_fronts, faults, geometry, mantle, orogeny, planet, plates, plumes, slabs
from .elevation_lines import (
    CRUST_TYPE_CONTINENTAL,
    CRUST_TYPE_INHERIT,
    PLANET_RADIUS_KM,
    line_spacing_rad,
)
from .hydroclimate import biomes, climate

ARC_LENGTH_KM = 3000.0
ARC_POSITION_COUNT = 120
SECTION_DEPTH_KM = 350.0
VERTICAL_EXAGGERATION = 2.0
MIN_DEPTH_KM = SECTION_DEPTH_KM
MAX_DEPTH_KM = slabs.Z_CMB_M / 1000.0
TRANSITION_ZONE_DEPTH_KM = slabs.Z_660_M / 1000.0
MIN_ARC_LENGTH_KM = 3000.0
MAX_ARC_LENGTH_KM = 9000.0
# Rock-like neutral colors so plates read as solid crust/lithosphere rather than water (#1318).
CRUST_OCEANIC = (96, 94, 90)
MANTLE_LITHOSPHERE = (74, 82, 74)
# Red-hot mantle colors (#1318) contrast sharply with cool plate/slab lithosphere and cyan flow arrows.
ASTHENOSPHERE = (176, 46, 38)
LOWER_MANTLE_FILL = (120, 28, 30)
HORIZON_660_COLOR = (196, 206, 224)
HORIZON_CMB_COLOR = (212, 168, 96)
HORIZON_OMIT_BAND_KM = 120.0
MIN_LABEL_GAP_PX = 12
ARC_SUBDIV_STEP_RAD = 0.02
BACKGROUND_COLOR = (14, 20, 34)
MAGMA_PALETTE = ((201, 61, 61), (244, 122, 60), (255, 214, 90))
SEA_LEVEL_COLOR = (83, 159, 203)
# Plume markers reuse the magma hues (per UX request): the head band/ellipse
# shares the stored-melt orange and the tail glyph the weak-magma red. The legend's
# separate "Mantle plume" / "Plume tail" keys disambiguate them from vents.
PLUME_HEAD_FILL = (244, 122, 60)
PLUME_TAIL_COLOR = (201, 61, 61)
# Interfaces are drawn this many times larger and box-filtered down, which antialiases them
# without touching flat fills; text is added afterwards so it stays crisp (#702).
SUPERSAMPLE = 3
# Arc samples per drawn column: below 1 so every sample owns a column for its glyph.
SAMPLES_PER_COLUMN = 0.7
# Continuous fields blend over this many node spacings. Copying the nearest node drew every
# interface as a staircase one node wide (#702).
KERNEL_RADIUS_SPACINGS = 2.0
KERNEL_NEIGHBOURS = 16
CONTINUOUS_FIELDS = (
    "elevation", "crustal_thickness_m", "mantle_lithosphere_thickness_m", "glacier_depth", "moho_thermal_lag_c",
)
# Schematic: the model stores no conduit width, and PLUME_TAIL_RADIUS_KM is a surface
# footprint, which would draw a blob rather than a conduit (#702).
PLUME_TAIL_CONDUIT_RADIUS_KM = 60.0
PLUME_TAIL_FILL = (214, 92, 70)
PLUME_TAIL_RIM = (120, 40, 34)
# Attached slabs match the basalt/peridotite rock plate lithosphere they originate from (#1318),
# visually reading as a continuous plate bending into the red-hot asthenosphere.
SLAB_ATTACHED_FILL = (78, 86, 78)
SLAB_ATTACHED_OUTLINE = (24, 28, 26)
SLAB_FLAT_FILL = (108, 112, 108)
SLAB_FLAT_HATCH = (206, 210, 204)
SLAB_DETACHED_SHALLOW = (102, 104, 100)
SLAB_DETACHED_DEEP = (68, 66, 66)
SLAB_DETACHED_OUTLINE = (28, 28, 28)
# Subtle rock-toned per-plate shade shifts (warm/cool charcoal & grey, no blue cast) so
# adjacent plates read as distinct across boundaries without looking like water (#1318).
# Index 0 is neutral so single-plate / default mocks preserve exact base colors.
_PLATE_SHADE_OFFSETS: tuple[tuple[int, int, int], ...] = (
    (0, 0, 0),
    (16, 12, 4),
    (-18, -16, -12),
    (20, 18, 14),
    (-10, -4, -10),
    (14, 4, -4),
)


def _plate_shade_tint(color: tuple[int, int, int] | np.ndarray, plate_id: int) -> tuple[int, int, int]:
    """Apply a subtle deterministic shade shift per plate_id so boundaries stand out (#1318)."""
    offset = _PLATE_SHADE_OFFSETS[abs(int(plate_id)) % len(_PLATE_SHADE_OFFSETS)]
    base = tuple(int(v) for v in color)
    return (
        max(0, min(255, base[0] + offset[0])),
        max(0, min(255, base[1] + offset[1])),
        max(0, min(255, base[2] + offset[2])),
    )
SLAB_INVENTORY_CORRIDOR_KM = 250.0
SLAB_STRIKE_PARALLEL_COS = 1e-4
SLAB_SUBDIV_MAX_KM = 100.0
GLYPH_OUTLINE = (45, 24, 24)


@dataclass(frozen=True)
class _SectionFrame:
    plane_axis: np.ndarray
    along_axis: np.ndarray
    plane_normal: np.ndarray
    center_angle: float
    half_arc_angle: float
    depth_km: float
    u: float
    arc_length_km: float
    ve: float
    width: int
    height: int
    output_width: int
    output_height: int
    surface_center_y: float
    horizontal_scale: float
    vertical_scale: float
    line: int
    margin_x: int
    margin_top: int
    margin_bottom: int
    planet_radius_km: float = PLANET_RADIUS_KM
    depth_scale: float = 1.0
    max_depth_km: float = MAX_DEPTH_KM
    transition_depth_km: float = TRANSITION_ZONE_DEPTH_KM


def section_geometry_params(
    depth_km: float, planet_radius_km: float = PLANET_RADIUS_KM,
) -> tuple[float, float, float, float]:
    """Return ``(clamped_depth_km, u, arc_length_km, ve)`` for a section depth.

    Raises ``ValueError`` for non-finite inputs so ``NaN``/``inf`` never slip past clamping.
    The depth range and arc length scale with the world's radius (RFC 0025 §1 interior
    geometry), keeping the angular wedge (and therefore the cross-section projection) the
    same at every radius instead of folding past 90 degrees on small planets.
    """
    value = float(depth_km)
    if not math.isfinite(value):
        raise ValueError("depth_km must be finite")
    scale = float(planet_radius_km) / PLANET_RADIUS_KM
    min_depth = MIN_DEPTH_KM * scale
    max_depth = MAX_DEPTH_KM * scale
    clamped = min(max(value, min_depth), max_depth)
    if clamped == min_depth:
        u = 0.0
    elif clamped == max_depth:
        u = 1.0
    else:
        u = math.log(clamped / min_depth) / math.log(max_depth / min_depth)
    ve = 2.0 ** (1.0 - u)
    arc_length_km = (MIN_ARC_LENGTH_KM + (MAX_ARC_LENGTH_KM - MIN_ARC_LENGTH_KM) * u) * scale
    return clamped, u, arc_length_km, ve


def _build_section_frame(
    plane_angle_deg: float,
    position_index: int,
    output_width: int,
    output_height: int,
    depth_km: float,
    line: int = SUPERSAMPLE,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> _SectionFrame:
    radius_km = float(planet_radius_km)
    depth_scale = radius_km / PLANET_RADIUS_KM
    clamped_depth, u, arc_length_km, ve = section_geometry_params(depth_km, radius_km)
    width, height = output_width * line, output_height * line
    plane = math.radians(plane_angle_deg)
    plane_axis = np.array([math.cos(plane), 0.0, math.sin(plane)], dtype=float)
    along_axis = np.array([0.0, 1.0, 0.0], dtype=float)
    plane_normal = np.cross(plane_axis, along_axis)
    center_angle = 2.0 * math.pi * position_index / ARC_POSITION_COUNT
    half_arc_angle = arc_length_km / (2.0 * radius_km)

    margin_x = line * max(16, round(output_width * 0.025))
    margin_top = line * max(30, round(output_height * 0.075))
    margin_bottom = line * max(45, round(output_height * 0.11))
    surface_center_y = float(margin_top + line * round(output_height * 0.08))
    arc_width = max((width - 2 * margin_x) * (690.0 / 820.0), 1.0)
    # Two-axis viewport fit keeps both the arc chord and the curved deep floor inside the
    # plotting window (height binds on compact 320x180 thumbnails at 2,890 km).
    width_fit = arc_width / (2.0 * radius_km * math.sin(half_arc_angle))
    available_height = max(float(height - margin_bottom) - surface_center_y, 1.0)
    depth_drop_km = ve * (radius_km - (radius_km - clamped_depth) * math.cos(half_arc_angle))
    height_fit = available_height / max(depth_drop_km, 1.0)
    horizontal_scale = min(width_fit, height_fit)
    vertical_scale = ve * horizontal_scale
    return _SectionFrame(
        plane_axis=plane_axis,
        along_axis=along_axis,
        plane_normal=plane_normal,
        center_angle=center_angle,
        half_arc_angle=half_arc_angle,
        depth_km=clamped_depth,
        u=u,
        arc_length_km=arc_length_km,
        ve=ve,
        width=width,
        height=height,
        output_width=output_width,
        output_height=output_height,
        surface_center_y=surface_center_y,
        horizontal_scale=horizontal_scale,
        vertical_scale=vertical_scale,
        line=line,
        margin_x=margin_x,
        margin_top=margin_top,
        margin_bottom=margin_bottom,
        planet_radius_km=radius_km,
        depth_scale=depth_scale,
        max_depth_km=MAX_DEPTH_KM * depth_scale,
        transition_depth_km=TRANSITION_ZONE_DEPTH_KM * depth_scale,
    )


def _project_arc_depth(
    frame: _SectionFrame,
    arc_angle: float | np.ndarray,
    depth_km: float | np.ndarray,
    elev_offset_km: float | np.ndarray = 0.0,
) -> tuple[float | np.ndarray, float | np.ndarray]:
    """Project spherical-polar ``(arc_angle, depth_km)`` along radii toward the planet center."""
    r_planet = frame.planet_radius_km
    radius = r_planet - depth_km + elev_offset_km
    x = frame.width / 2.0 + radius * np.sin(arc_angle) * frame.horizontal_scale
    y = (
        frame.surface_center_y
        + frame.ve * (r_planet - radius * np.cos(arc_angle)) * frame.horizontal_scale
    )
    return x, y


def _project_world_to_section(
    frame: _SectionFrame, xyz: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Project 3-D world vectors into ``(arc_dist_km, perp_km, tangent)``."""
    pts = np.asarray(xyz, dtype=float)
    single = pts.ndim == 1
    if single:
        pts = pts[None, :]
    norms = np.linalg.norm(pts, axis=1, keepdims=True)
    safe_norms = np.where(norms > 0.0, norms, 1.0)
    unit = pts / safe_norms
    center_dir = math.cos(frame.center_angle) * frame.plane_axis + math.sin(frame.center_angle) * frame.along_axis
    tangent_dir = -math.sin(frame.center_angle) * frame.plane_axis + math.cos(frame.center_angle) * frame.along_axis
    u_c = unit @ center_dir
    u_t = unit @ tangent_dir
    u_n = unit @ frame.plane_normal
    arc_angle = np.arctan2(u_t, u_c)
    arc_dist_km = arc_angle * frame.planet_radius_km
    perp_km = np.arcsin(np.clip(u_n, -1.0, 1.0)) * frame.planet_radius_km
    global_angle = frame.center_angle + arc_angle
    tangent = (
        -np.sin(global_angle)[:, None] * frame.plane_axis
        + np.cos(global_angle)[:, None] * frame.along_axis
    )
    if single:
        return arc_dist_km[0], perp_km[0], tangent[0]
    return arc_dist_km, perp_km, tangent


@dataclass(frozen=True)
class _RibbonSectionSegment:
    front_id: int
    arc_start_km: float
    arc_end_km: float
    z_top_km: float
    z_bot_km: float
    elev_offset_km: float
    h_perp_km: float
    dip_app_rad: float
    cos_theta: float
    is_flat: bool
    is_strike_parallel: bool
    source_plate_id: int = 0


@dataclass(frozen=True)
class _ProjectedParcel:
    arc_dist_km: float
    depth_km: float
    perp_km: float
    volume_m3: float
    rx_px: float
    ry_px: float
    color: tuple[int, int, int]


def _front_trace_world(
    front, plate_a, plate_b, spacing_rad: float, planet_radius_km: float = PLANET_RADIUS_KM,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, float, float] | None:
    """Build an ordered strike-binned centerline trace and finite extent for one front.

    Uses ``plate_a.frame`` for ``side_a_points`` and ``plate_b.frame`` for ``side_b_points``,
    and reuses ``contact_fronts._front_world_midpoint`` and ``_front_upper_normal``.
    Assumes a single straight strike axis ``s_hat`` (strongly hooked fronts >90 deg can fold bins).
    """
    u_raw = contact_fronts._front_upper_normal(front)
    if u_raw is None:
        return None
    parts = []
    if plate_a is not None and len(getattr(front, "side_a_points", ())):
        parts.append(geometry.to_world(plate_a.frame, front.side_a_points))
    if plate_b is not None and len(getattr(front, "side_b_points", ())):
        parts.append(geometry.to_world(plate_b.frame, front.side_b_points))
    if not parts:
        return None
    pts = np.concatenate(parts, axis=0)
    m = contact_fronts._front_world_midpoint(front, plate_a, plate_b)
    u_tan = np.asarray(u_raw, dtype=float) - float(np.dot(u_raw, m)) * m
    u_norm = float(np.linalg.norm(u_tan))
    if u_norm <= 1e-12:
        return None
    u_hat = u_tan / u_norm
    s_raw = np.cross(m, u_hat)
    s_norm = float(np.linalg.norm(s_raw))
    if s_norm <= 1e-12:
        return None
    s_hat = s_raw / s_norm

    s_coords = (pts - m) @ s_hat
    p_min, p_max = float(s_coords.min()), float(s_coords.max())
    # Honoring front.length_m (which carries a +spacing pad in contact_fronts) can extend
    # [s_min, s_max] slightly past the raw point span on each end (#1275 review).
    front_len_rad = max(float(getattr(front, "length_m", 0.0)), 0.0) / (float(planet_radius_km) * 1000.0)
    half_len = 0.5 * max(p_max - p_min, front_len_rad)
    s_mid = 0.5 * (p_min + p_max)
    s_min = min(p_min, s_mid - half_len)
    s_max = max(p_max, s_mid + half_len)

    bin_width = max(spacing_rad, 1e-4)
    bin_ids = np.floor((s_coords - p_min) / bin_width).astype(np.int64)
    vertices = []
    for bid in np.unique(bin_ids):
        mean = pts[bin_ids == bid].mean(axis=0)
        norm = float(np.linalg.norm(mean))
        if norm > 1e-12:
            vertices.append(mean / norm)
    if not vertices:
        return None
    return np.asarray(vertices, dtype=float), m, u_hat, s_hat, s_min, s_max


def _dedupe_crossings(
    crossings: list[np.ndarray], frame: _SectionFrame, spacing_km: float,
) -> list[np.ndarray]:
    if not crossings:
        return []
    ranked = sorted(
        ((float(_project_world_to_section(frame, p)[0]), p) for p in crossings),
        key=lambda item: item[0],
    )
    kept: list[tuple[float, np.ndarray]] = []
    for arc_km, p in ranked:
        if not kept or abs(arc_km - kept[-1][0]) > spacing_km:
            kept.append((arc_km, p))
    return [p for _, p in kept]


def _intersect_trace_with_plane(
    trace: np.ndarray, frame: _SectionFrame, spacing_rad: float,
    *, max_reach_km: float | None = 0.0,
) -> list[np.ndarray]:
    """Return deduplicated crossings whose down-dip reach can enter the visible arc,
    or the single closest vertex within ``spacing_rad`` off-plane.

    Passing ``max_reach_km=None`` retains all front-hemisphere crossings so oblique
    slabs (whose apparent run can exceed down-dip length) are culled only after
    computing signed exit and apparent run (#1275 review).
    """
    if len(trace) == 0:
        return []
    normal = frame.plane_normal
    signed = trace @ normal
    radius_km = frame.planet_radius_km
    spacing_km = spacing_rad * radius_km
    reach_km = (
        math.pi * radius_km * 0.5
        if max_reach_km is None
        else frame.half_arc_angle * radius_km + max(max_reach_km, 0.0) + spacing_km
    )
    crossings: list[np.ndarray] = []
    for k in range(len(trace) - 1):
        s0, s1 = float(signed[k]), float(signed[k + 1])
        if s0 * s1 > 0.0:
            continue
        denom = s0 - s1
        t = 0.5 if abs(denom) <= 1e-15 else float(np.clip(s0 / denom, 0.0, 1.0))
        q = trace[k] * (1.0 - t) + trace[k + 1] * t
        q_norm = float(np.linalg.norm(q))
        if q_norm <= 1e-12:
            continue
        q = q / q_norm
        arc_km = float(_project_world_to_section(frame, q)[0])
        if abs(arc_km) <= reach_km:
            crossings.append(q)
    if crossings:
        return _dedupe_crossings(crossings, frame, spacing_km)

    # No exact crossing in reach: accept the single closest vertex inside 1 node spacing.
    arc_km_all, _, _ = _project_world_to_section(frame, trace)
    visible = np.flatnonzero(np.abs(arc_km_all) <= reach_km)
    if len(visible) == 0:
        return []
    abs_signed = np.abs(signed[visible])
    best_idx = int(visible[int(np.argmin(abs_signed))])
    off_plane_rad = abs(math.asin(max(-1.0, min(1.0, float(signed[best_idx])))))
    if off_plane_rad > spacing_rad:
        return []
    q_proj = trace[best_idx] - float(signed[best_idx]) * normal
    norm = float(np.linalg.norm(q_proj))
    if norm <= 1e-12:
        return []
    return [q_proj / norm]


def _exit_run_km(
    s_int: float, s_min: float, s_max: float, sin_signed: float,
    planet_radius_km: float = PLANET_RADIUS_KM,
) -> float:
    """Return non-negative horizontal run along ``sign * t_sec`` before leaving ``[s_min, s_max]``."""
    if abs(sin_signed) <= 1e-9:
        return math.inf
    if sin_signed > 0.0:
        return max(0.0, (s_max - s_int) * float(planet_radius_km) / sin_signed)
    return max(0.0, (s_min - s_int) * float(planet_radius_km) / sin_signed)


def _sample_trench_elev_offset_km(
    world, p_int: np.ndarray, arc_int_km: float,
    arc_angles: np.ndarray | None, elev_km: np.ndarray | None,
) -> float:
    arc_rad = arc_int_km / planet.radius_km(world)
    # Use pre-sampled arc only when the crossing lies inside it; off-viewport trenches
    # sample directly at p_int instead of clamping to the edge column (#1275 review).
    if (
        arc_angles is not None
        and elev_km is not None
        and len(arc_angles) > 0
        and float(arc_angles[0]) <= arc_rad <= float(arc_angles[-1])
    ):
        return float(np.interp(arc_rad, arc_angles, elev_km))
    try:
        sampled, _, _ = _sample_fields(world, p_int[None, :])
    except ValueError:
        return 0.0
    sea_level = float(getattr(world, "sea_level_m", 0.0))
    return (float(sampled["elevation"][0]) - sea_level) / 1000.0


def _walk_strike_parallel(
    front_id: int,
    rows: slabs.SlabRibbon,
    arc_int_km: float,
    elev_offset_km: float,
    cos_theta: float,
    sin_signed: float,
    s_int: float,
    s_min: float,
    s_max: float,
    frame: _SectionFrame,
    source_plate_id: int = 0,
    fallback_deep_rad: float | None = None,
) -> list[_RibbonSectionSegment]:
    if abs(sin_signed) <= 1e-9:
        return []
    sign = 1.0 if cos_theta >= 0.0 else -1.0
    radius_km = frame.planet_radius_km
    half_arc_km = frame.half_arc_angle * radius_km
    max_slab_z_km = frame.depth_km + elev_offset_km
    # Apply sign before sorting so mirrored cuts (e.g., 89.999 vs 90.001 deg) match (#1275 review).
    p0 = arc_int_km + sign * ((s_min - s_int) * radius_km / sin_signed)
    p1 = arc_int_km + sign * ((s_max - s_int) * radius_km / sin_signed)
    a0 = max(-half_arc_km, min(p0, p1))
    a1 = min(half_arc_km, max(p0, p1))
    if a1 <= a0:
        return []
    # At the trench, a strike-parallel slice exposes a band of thickness h_perp_km (not the
    # full down-dip depth interval of the ribbon; #1275 review).
    for seg in slabs.walk_ribbon_geometry(rows, fallback_deep_rad=fallback_deep_rad):
        if seg.l_m <= 0.0:
            continue
        area = max(float(rows.area_m2[seg.row]), 0.0)
        vol = max(float(rows.volume_m3[seg.row]), 0.0)
        hm_km = (vol / area) / 1000.0 if area > 0.0 else 0.0
        if hm_km <= 0.0:
            continue
        dip_transition = slabs.Z_DIP_TRANSITION_M * frame.depth_scale
        dip_true = seg.dip_deep_eff_rad if seg.z_top_m >= dip_transition else seg.dip_shallow_eff_rad
        dip_app = math.atan(abs(cos_theta) * math.tan(dip_true))
        h_perp_km = hm_km * math.cos(dip_app) / max(math.cos(dip_true), 1e-3)
        z_bot_km = min(h_perp_km, max_slab_z_km)
        if z_bot_km <= 0.0:
            return []
        return [_RibbonSectionSegment(
            front_id=front_id,
            arc_start_km=a0,
            arc_end_km=a1,
            z_top_km=0.0,
            z_bot_km=z_bot_km,
            elev_offset_km=elev_offset_km,
            h_perp_km=h_perp_km,
            dip_app_rad=dip_app,
            cos_theta=cos_theta,
            is_flat=seg.is_flat,
            is_strike_parallel=True,
            source_plate_id=source_plate_id,
        )]
    return []


def _walk_crossing_segments(
    front_id: int,
    rows: slabs.SlabRibbon,
    arc_int_km: float,
    elev_offset_km: float,
    cos_theta: float,
    sin_signed: float,
    s_int: float,
    s_min: float,
    s_max: float,
    frame: _SectionFrame,
    *,
    source_plate_id: int = 0,
    fallback_deep_rad: float | None = None,
) -> list[_RibbonSectionSegment]:
    if abs(cos_theta) <= SLAB_STRIKE_PARALLEL_COS:
        return _walk_strike_parallel(
            front_id, rows, arc_int_km, elev_offset_km, cos_theta, sin_signed, s_int, s_min, s_max, frame,
            source_plate_id, fallback_deep_rad,
        )
    sign = 1.0 if cos_theta >= 0.0 else -1.0
    radius_km = frame.planet_radius_km
    h_max_km = _exit_run_km(s_int, s_min, s_max, sin_signed, radius_km)
    max_slab_z_km = frame.depth_km + elev_offset_km
    half_arc_km = frame.half_arc_angle * radius_km
    out: list[_RibbonSectionSegment] = []
    h_cum = 0.0

    for seg in slabs.walk_ribbon_geometry(rows, fallback_deep_rad=fallback_deep_rad):
        if seg.l_m <= 0.0:
            continue
        dip_transition = slabs.Z_DIP_TRANSITION_M * frame.depth_scale
        dip_true = seg.dip_deep_eff_rad if seg.z_top_m >= dip_transition else seg.dip_shallow_eff_rad
        dip_app = math.atan(abs(cos_theta) * math.tan(dip_true))
        z_top_km = seg.z_top_m / 1000.0
        z_bot_km = seg.z_bot_m / 1000.0
        if z_top_km >= max_slab_z_km or h_cum >= h_max_km:
            break
        dz = z_bot_km - z_top_km
        h_seg = dz / max(math.tan(dip_app), 1e-9)
        t_clip = 1.0
        if h_seg > 0.0 and h_cum + h_seg > h_max_km:
            t_clip = min(t_clip, (h_max_km - h_cum) / h_seg)
        if dz > 0.0 and z_top_km + dz > max_slab_z_km:
            t_clip = min(t_clip, (max_slab_z_km - z_top_km) / dz)
        h_end = h_cum + h_seg * t_clip
        z_end = z_top_km + dz * t_clip
        area = max(float(rows.area_m2[seg.row]), 0.0)
        vol = max(float(rows.volume_m3[seg.row]), 0.0)
        hm_km = (vol / area) / 1000.0 if area > 0.0 else 0.0
        if hm_km > 0.0 and (h_end > h_cum or z_end > z_top_km):
            s0 = arc_int_km + sign * h_cum
            s1 = arc_int_km + sign * h_end
            # Keep only segments whose horizontal extent touches the visible arc (trench may be off-screen).
            h_perp_km = hm_km * math.cos(dip_app) / max(math.cos(dip_true), 1e-3)
            if max(s0, s1) >= -half_arc_km - h_perp_km and min(s0, s1) <= half_arc_km + h_perp_km:
                out.append(_RibbonSectionSegment(
                    front_id=front_id,
                    arc_start_km=s0,
                    arc_end_km=s1,
                    z_top_km=z_top_km,
                    z_bot_km=z_end,
                    elev_offset_km=elev_offset_km,
                    h_perp_km=h_perp_km,
                    dip_app_rad=dip_app,
                    cos_theta=cos_theta,
                    is_flat=seg.is_flat,
                    is_strike_parallel=False,
                    source_plate_id=source_plate_id,
                ))
        # Always advance h_cum even for zero-thickness rows so deeper segments never stall (#1275 review).
        h_cum = h_end
        if t_clip < 1.0 - 1e-12:
            break
    return out


def _group_ribbons_by_front(ribbons: slabs.SlabRibbon) -> dict[int, slabs.SlabRibbon]:
    """Slice all fronts once in O(N) instead of scanning the full ribbon table per front."""
    grouped: dict[int, list[int]] = {}
    for row_idx, fid in enumerate(ribbons.front_id.tolist()):
        grouped.setdefault(int(fid), []).append(row_idx)
    return {
        fid: slabs.SlabRibbon(**{name: getattr(ribbons, name)[idxs] for name in slabs._RIBBON_FIELDS})
        for fid, idxs in grouped.items()
    }


def _ribbon_section_segments(
    world,
    frame: _SectionFrame,
    *,
    arc_angles: np.ndarray | None = None,
    elev_km: np.ndarray | None = None,
) -> list[_RibbonSectionSegment]:
    """Return pre-VE section-plane slab segments for all attached fronts intersecting ``frame``."""
    ribbons = getattr(world, "slab_ribbons", None)
    fronts = getattr(world, "contact_fronts", ()) or ()
    if ribbons is None or len(ribbons) == 0 or not fronts:
        return []
    spacing_rad = line_spacing_rad(world.node_density)
    by_id = {plate.plate_id: plate for plate in getattr(world, "plates", ())}
    by_front = _group_ribbons_by_front(ribbons)
    out: list[_RibbonSectionSegment] = []

    for front in fronts:
        if getattr(front, "attached_side", -1) < 0:
            continue
        rows = by_front.get(int(front.front_id))
        if rows is None or len(rows) == 0:
            continue
        plate_a = by_id.get(front.plate_ids[0])
        plate_b = by_id.get(front.plate_ids[1])
        attached_side = int(getattr(front, "attached_side", -1))
        # ContactFront.attached_side stores the subducting plate_id (not a 0/1 index; contact_fronts.py).
        attached_is_a = attached_side == int(front.plate_ids[0])
        upper_plate = plate_b if attached_is_a else plate_a
        attached_plate = plate_a if attached_is_a else plate_b
        source_plate_id = int(getattr(attached_plate, "plate_id", 0)) if attached_plate is not None else 0
        # Avoid bending ocean-under-ocean slabs at the continental fallback angle (#1315).
        upper_is_cont = (getattr(upper_plate, "crust_type", "continental") == "continental") if upper_plate is not None else True
        fallback_deep_rad = slabs.compute_dips_rad(upper_is_cont)[1]
        trace_info = _front_trace_world(
            front, plate_a, plate_b, spacing_rad, planet_radius_km=frame.planet_radius_km,
        )
        if trace_info is None:
            continue
        trace, m, u_hat, s_hat, s_min, s_max = trace_info
        seen_strike_spans: set[tuple[int, int]] = set()
        # Defer angular culling until _walk_crossing_segments knows the oblique apparent run (#1275 review).
        for p_int in _intersect_trace_with_plane(trace, frame, spacing_rad, max_reach_km=None):
            arc_int_km, _, t_sec = _project_world_to_section(frame, p_int)
            u_local = u_hat - float(np.dot(u_hat, p_int)) * p_int
            u_norm = float(np.linalg.norm(u_local))
            if u_norm <= 1e-12:
                continue
            u_local = u_local / u_norm
            cos_theta = float(np.clip(np.dot(u_local, t_sec), -1.0, 1.0))
            sign = 1.0 if cos_theta >= 0.0 else -1.0
            sin_signed = float(np.dot(sign * t_sec, s_hat))
            s_int = float(np.dot(p_int - m, s_hat))
            # Pre-cull off-viewport crossings before querying _sample_fields when finite strike exit
            # cannot reach the frame (#1275 review).
            half_arc_km = frame.half_arc_angle * frame.planet_radius_km
            if abs(cos_theta) > SLAB_STRIKE_PARALLEL_COS:
                h_max_km = _exit_run_km(s_int, s_min, s_max, sin_signed)
                if math.isfinite(h_max_km):
                    end_km = float(arc_int_km) + sign * h_max_km
                    if max(float(arc_int_km), end_km) < -half_arc_km - 200.0 or min(float(arc_int_km), end_km) > half_arc_km + 200.0:
                        continue
            elev_offset_km = _sample_trench_elev_offset_km(world, p_int, float(arc_int_km), arc_angles, elev_km)
            segs = _walk_crossing_segments(
                int(front.front_id), rows, float(arc_int_km), elev_offset_km,
                cos_theta, sin_signed, s_int, s_min, s_max, frame,
                source_plate_id=source_plate_id, fallback_deep_rad=fallback_deep_rad,
            )
            if segs and segs[0].is_strike_parallel:
                # Key strike-parallel dedupe on the emitted arc span so two disjoint in-plane
                # stretches of a curved front both render (#1275 review).
                key = (round(segs[0].arc_start_km), round(segs[0].arc_end_km))
                if key in seen_strike_spans:
                    continue
                seen_strike_spans.add(key)
            out.extend(segs)
    return out


def _subdivided_slab_polygon(
    seg: _RibbonSectionSegment, frame: _SectionFrame, max_step_km: float = SLAB_SUBDIV_MAX_KM,
) -> list[tuple[float, float]]:
    """Build a curved projected polygon for one slab segment with edge steps ``<= max_step_km``."""
    max_z = max(frame.depth_km + seg.elev_offset_km, 0.0)
    if seg.is_strike_parallel:
        span = abs(seg.arc_end_km - seg.arc_start_km)
        steps = max(2, int(math.ceil(span / max(max_step_km, 1.0))) + 1)
        arcs = np.linspace(seg.arc_start_km, seg.arc_end_km, steps)
        tx, ty = _project_arc_depth(frame, arcs / frame.planet_radius_km, seg.z_top_km, seg.elev_offset_km)
        bx, by = _project_arc_depth(frame, arcs[::-1] / frame.planet_radius_km, seg.z_bot_km, seg.elev_offset_km)
        return list(zip(tx.tolist(), ty.tolist())) + list(zip(bx.tolist(), by.tolist()))

    dh = seg.arc_end_km - seg.arc_start_km
    dz = seg.z_bot_km - seg.z_top_km
    length = math.hypot(dh, dz)
    if length <= 1e-9:
        return []
    # Anchor the upper face at the trench/centerline and offset the lower face downward-normal
    # so the slab top meets the sampled seafloor cleanly without poking above the ocean surface.
    nh = -dz / length * seg.h_perp_km
    nz = dh / length * seg.h_perp_km
    if nz < 0.0:
        nh, nz = -nh, -nz
    steps = max(2, int(math.ceil(length / max(max_step_km, 1.0))) + 1)
    t = np.linspace(0.0, 1.0, steps)
    top_s = seg.arc_start_km + dh * t
    top_z = np.clip(seg.z_top_km + dz * t, 0.0, max_z)
    bot_s = seg.arc_start_km + dh * t[::-1] + nh
    bot_z = np.clip(seg.z_top_km + dz * t[::-1] + nz, 0.0, max_z)
    tx, ty = _project_arc_depth(frame, top_s / frame.planet_radius_km, top_z, seg.elev_offset_km)
    bx, by = _project_arc_depth(frame, bot_s / frame.planet_radius_km, bot_z, seg.elev_offset_km)
    return list(zip(tx.tolist(), ty.tolist())) + list(zip(bx.tolist(), by.tolist()))


def _wedge_mask(frame: _SectionFrame, elev_km: np.ndarray, arc_angles: np.ndarray) -> Image.Image:
    mask = Image.new("L", (frame.width, frame.height), 0)
    mdraw = ImageDraw.Draw(mask)
    radius_km = frame.planet_radius_km
    surface_r = np.maximum(radius_km + elev_km, radius_km - frame.depth_km)
    top_edge = _subdivided_edge(frame, arc_angles, radius_km - surface_r, np.zeros_like(surface_r))
    floor_edge = _arc_curve_points(frame, frame.depth_km)[::-1]
    if len(top_edge) + len(floor_edge) >= 3:
        mdraw.polygon(top_edge + floor_edge, fill=255)
    return mask


def _draw_flat_hatch(layer: Image.Image, polygon: list[tuple[float, float]], line: int) -> None:
    xs = [p[0] for p in polygon]
    ys = [p[1] for p in polygon]
    x0 = max(0, int(math.floor(min(xs))))
    x1 = min(layer.width - 1, int(math.ceil(max(xs))))
    y0 = max(0, int(math.floor(min(ys))))
    y1 = min(layer.height - 1, int(math.ceil(max(ys))))
    if x1 <= x0 or y1 <= y0:
        return
    poly_mask = Image.new("L", (x1 - x0 + 1, y1 - y0 + 1), 0)
    shifted = [(px - x0, py - y0) for px, py in polygon]
    ImageDraw.Draw(poly_mask).polygon(shifted, fill=255)
    hatch_img = Image.new("RGB", poly_mask.size, SLAB_FLAT_FILL)
    hdraw = ImageDraw.Draw(hatch_img)
    stride = 7 * line
    span = (x1 - x0) + (y1 - y0)
    for offset in range(-span, span + stride, stride):
        hdraw.line((offset, 0, offset - (y1 - y0), y1 - y0), fill=SLAB_FLAT_HATCH, width=line)
    layer.paste(hatch_img, (x0, y0), poly_mask)


def _draw_attached_slabs(
    layer: Image.Image,
    draw: ImageDraw.ImageDraw,
    segments: list[_RibbonSectionSegment],
    frame: _SectionFrame,
) -> None:
    polys: list[tuple[_RibbonSectionSegment, list[tuple[float, float]]]] = []
    for seg in segments:
        poly = _subdivided_slab_polygon(seg, frame)
        if len(poly) < 3:
            continue
        polys.append((seg, poly))
        if seg.is_flat:
            draw.polygon(poly, fill=SLAB_FLAT_FILL)
            _draw_flat_hatch(layer, poly, frame.line)
        else:
            slab_fill = _plate_shade_tint(SLAB_ATTACHED_FILL, seg.source_plate_id)
            draw.polygon(poly, fill=slab_fill)
            # Draw a thin oceanic-crust veneer along the slab's upper face so it reads as the
            # same plate crust+lithosphere bending downward (#1318, forces.jpg style).
            half = len(poly) // 2
            top_edge = poly[:half]
            bot_edge = poly[half:][::-1]
            if len(top_edge) >= 2 and len(top_edge) == len(bot_edge):
                crust_frac = 0.22
                veneer_bot = [
                    (tx + (bx - tx) * crust_frac, ty + (by - ty) * crust_frac)
                    for (tx, ty), (bx, by) in zip(top_edge, bot_edge)
                ]
                crust_fill = _plate_shade_tint(CRUST_OCEANIC, seg.source_plate_id)
                draw.polygon(top_edge + veneer_bot[::-1], fill=crust_fill)
    # Draw only outer upper/lower edges (plus end caps on the first/last segment) so adjacent
    # 1 Myr rows read as one continuous dipping slab instead of brick seams.
    for idx, (_seg, poly) in enumerate(polys):
        half = len(poly) // 2
        top_edge = poly[:half]
        bot_edge = poly[half:]
        if len(top_edge) >= 2:
            draw.line(top_edge, fill=SLAB_ATTACHED_OUTLINE, width=frame.line)
        if len(bot_edge) >= 2:
            draw.line(bot_edge, fill=SLAB_ATTACHED_OUTLINE, width=frame.line)
        prev_same = (
            idx > 0
            and polys[idx - 1][0].front_id == _seg.front_id
            and abs(polys[idx - 1][0].z_bot_km - _seg.z_top_km) < 1.0
        )
        next_same = (
            idx + 1 < len(polys)
            and polys[idx + 1][0].front_id == _seg.front_id
            and abs(polys[idx + 1][0].z_top_km - _seg.z_bot_km) < 1.0
        )
        # Skip the trench-side cap where a dipping slab begins at the surface so it blends
        # seamlessly into its originating plate's lithosphere (#1318). Strike-parallel bands keep both caps.
        if not prev_same and len(bot_edge) >= 1 and (_seg.z_top_km >= 5.0 or _seg.is_strike_parallel):
            draw.line((top_edge[0], bot_edge[-1]), fill=SLAB_ATTACHED_OUTLINE, width=frame.line)
        if not next_same and len(bot_edge) >= 1:
            draw.line((top_edge[-1], bot_edge[0]), fill=SLAB_ATTACHED_OUTLINE, width=frame.line)


def _project_inventory_parcels(world, frame: _SectionFrame) -> list[_ProjectedParcel]:
    """Filter and project ``world.slab_inventory`` parcels within the 250 km true-distance corridor at depth."""
    inventory = getattr(world, "slab_inventory", None)
    if inventory is None or len(inventory) == 0:
        return []
    pos = np.asarray(inventory.position, dtype=float)
    depth_km = np.asarray(inventory.depth_m, dtype=float) / 1000.0
    volume_m3 = np.asarray(inventory.volume_m3, dtype=float)
    arc_dist_km, perp_surface_km, _ = _project_world_to_section(frame, pos)
    # Scale surface-arc off-plane distance by local shell radius so the 250 km corridor is
    # a true perpendicular distance at depth instead of shrinking to ~137 km at the CMB (#1275 review).
    radius_km = frame.planet_radius_km
    radial_scale = np.maximum(radius_km - depth_km, 0.0) / radius_km
    perp_km = perp_surface_km * radial_scale
    half_arc_km = frame.half_arc_angle * frame.planet_radius_km
    valid = (
        np.isfinite(arc_dist_km)
        & np.isfinite(perp_km)
        & np.isfinite(depth_km)
        & np.isfinite(volume_m3)
        & (np.abs(perp_km) <= SLAB_INVENTORY_CORRIDOR_KM)
        & (np.abs(arc_dist_km) <= half_arc_km)
        & (depth_km >= 0.0)
        & (depth_km <= frame.depth_km)
        & (volume_m3 > 0.0)
    )
    indices = np.flatnonzero(valid)
    if len(indices) == 0:
        return []
    # Sort furthest from plane first so near-plane parcels render on top.
    order = indices[np.argsort(-np.abs(perp_km[indices]), kind="stable")]
    depth_span = max(frame.max_depth_km - frame.transition_depth_km, 1.0)
    max_rx = 0.08 * frame.width
    max_ry = 0.12 * frame.height
    out: list[_ProjectedParcel] = []
    for idx in order:
        vol = float(volume_m3[idx])
        dkm = float(depth_km[idx])
        r_eq_km = (3.0 * vol / (4.0 * math.pi)) ** (1.0 / 3.0) / 1000.0
        rx_px = min(max_rx, max(2.5 * frame.line, 1.35 * r_eq_km * frame.horizontal_scale))
        ry_px = min(max_ry, max(2.0 * frame.line, 0.75 * r_eq_km * frame.vertical_scale))
        t = float(np.clip((dkm - frame.transition_depth_km) / depth_span, 0.0, 1.0))
        color = _mix(SLAB_DETACHED_SHALLOW, SLAB_DETACHED_DEEP, t)
        out.append(_ProjectedParcel(
            arc_dist_km=float(arc_dist_km[idx]),
            depth_km=dkm,
            perp_km=float(perp_km[idx]),
            volume_m3=vol,
            rx_px=rx_px,
            ry_px=ry_px,
            color=color,
        ))
    return out


def _draw_inventory_parcels(
    draw: ImageDraw.ImageDraw,
    parcels: list[_ProjectedParcel],
    frame: _SectionFrame,
) -> None:
    for parcel in parcels:
        cx, cy = _project_arc_depth(frame, parcel.arc_dist_km / frame.planet_radius_km, parcel.depth_km)
        bbox = (cx - parcel.rx_px, cy - parcel.ry_px, cx + parcel.rx_px, cy + parcel.ry_px)
        draw.ellipse(bbox, fill=parcel.color, outline=SLAB_DETACHED_OUTLINE, width=frame.line)


def _draw_slab_layer(
    image: Image.Image,
    world,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    elev_km: np.ndarray,
) -> None:
    parcels = _project_inventory_parcels(world, frame)
    attached = _ribbon_section_segments(world, frame, arc_angles=arc_angles, elev_km=elev_km)
    if not parcels and not attached:
        return
    mask = _wedge_mask(frame, elev_km, arc_angles)
    layer = image.copy()
    ldraw = ImageDraw.Draw(layer)
    # Z-order: detached inventory volume symbols behind attached dipping ribbons.
    if parcels:
        _draw_inventory_parcels(ldraw, parcels, frame)
    if attached:
        _draw_attached_slabs(layer, ldraw, attached, frame)
    image.paste(layer, (0, 0), mask)


def volcano_masks(fields: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Use the same visible and active vents for the cut and its explorer (#1316, #1318)."""
    return plates.volcano_display_masks(
        fields["is_volcano"], fields.get("volcano_marker", False), fields["volcano_active_years_remaining"],
    )


def _world_surface(world) -> tuple[np.ndarray, dict[str, np.ndarray], np.ndarray]:
    """Return one plate-major snapshot of active node centers and fields."""
    live_plates = [plate for plate in world.plates if plate.node_count()]
    if not live_plates:
        return np.zeros((0, 3)), {}, np.zeros(0, dtype=bool)
    xyz = np.concatenate([plate.all_points_and_elevation()[0] for plate in live_plates])
    fields = {
        name: np.concatenate([plate.collect(name) for plate in live_plates])
        for name in (
            "elevation",
            "crustal_thickness_m",
            "mantle_lithosphere_thickness_m",
            "crust_type_code",
            "glacier_depth",
            "is_volcano",
            "volcano_active_years_remaining",
            "volcano_marker",
            "moho_thermal_lag_c",
        )
    }
    plate_continental = np.concatenate(
        [np.full(plate.node_count(), plate.crust_type == "continental", dtype=bool) for plate in live_plates]
    )
    fields["plate_id"] = np.concatenate(
        [np.full(plate.node_count(), int(getattr(plate, "plate_id", 0)), dtype=np.int64) for plate in live_plates]
    )
    codes = fields["crust_type_code"]
    continental = np.where(codes == CRUST_TYPE_INHERIT, plate_continental, codes == CRUST_TYPE_CONTINENTAL)
    return xyz, fields, continental


def _great_circle_samples(
    plane_angle_deg: float, position_index: int, spacing_km: float,
    *, arc_length_km: float = ARC_LENGTH_KM, planet_radius_km: float = PLANET_RADIUS_KM,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    plane = np.radians(plane_angle_deg)
    center_angle = 2.0 * np.pi * position_index / ARC_POSITION_COUNT
    half_angle = arc_length_km / (2.0 * float(planet_radius_km))
    count = max(3, int(np.ceil(arc_length_km / max(spacing_km * 0.5, 1.0))) + 1)
    angles = np.linspace(center_angle - half_angle, center_angle + half_angle, count)
    plane_axis = np.array([np.cos(plane), 0.0, np.sin(plane)])
    along_axis = np.array([0.0, 1.0, 0.0])
    points = np.cos(angles)[:, None] * plane_axis + np.sin(angles)[:, None] * along_axis
    tangent = -np.sin(angles)[:, None] * plane_axis + np.cos(angles)[:, None] * along_axis
    distance_km = (angles - center_angle) * float(planet_radius_km)
    return points, tangent, distance_km


def _sample_fields(world, points: np.ndarray) -> tuple[dict[str, np.ndarray], np.ndarray, np.ndarray]:
    """Sample columns at `points`: categorical fields from the nearest node, continuous
    ones blended, with `nearest_node` naming each sample's node.

    The Wendland C2 kernel has compact support, so a node fades out of the blend before
    it leaves the neighbourhood and the result stays continuous along the arc (#702).
    """
    node_xyz, fields, continental = _world_surface(world)
    if not len(node_xyz):
        raise ValueError("world has no active surface nodes")
    tree = plates.cached_node_position_tree(world, node_xyz)
    neighbour_ranks = list(range(1, min(KERNEL_NEIGHBOURS, len(node_xyz)) + 1))
    distances, neighbours = tree.query(points, k=neighbour_ranks)
    nearest = neighbours[:, 0]
    sampled = {name: values[nearest] for name, values in fields.items()}
    sampled["nearest_node"] = nearest
    radius = KERNEL_RADIUS_SPACINGS * line_spacing_rad(world.node_density)
    q = np.clip(distances / radius, 0.0, 1.0)
    weights = (1.0 - q) ** 4 * (4.0 * q + 1.0)
    total = weights.sum(axis=1)
    covered = total > 1e-9  # no node in reach: keep the nearest column
    for name in CONTINUOUS_FIELDS:
        blended = (weights * fields[name][neighbours].astype(float)).sum(axis=1) / np.maximum(total, 1e-9)
        sampled[name] = np.where(covered, blended, sampled[name].astype(float))
    return sampled, continental[nearest], node_xyz


def _biome_colors(world, points: np.ndarray, elevations: np.ndarray) -> np.ndarray:
    """Sample the current climate map's natural palette, falling back to latitude/elevation."""
    try:
        climate_fields = climate.require_climate(world)
        lat_rad, lon_rad = geometry.xyz_to_latlon(points)
        grid_height, grid_width = climate_fields.biome_ids.shape
        # Bilinear in display colour: biome ids are categorical, their colours are not (#702).
        v = np.clip((90.0 - np.degrees(lat_rad)) * grid_height / 180.0 - 0.5, 0.0, grid_height - 1.0)
        u = (np.degrees(lon_rad) + 180.0) * grid_width / 360.0 - 0.5
        rows, cols = v.astype(int), np.floor(u).astype(int)
        next_rows = np.minimum(rows + 1, grid_height - 1)
        row_t, col_t = (v - rows)[:, None], (u - cols)[:, None]
        grid = biomes.BIOME_COLORS[climate_fields.biome_ids].astype(float)
        west, east = cols % grid_width, (cols + 1) % grid_width
        upper = grid[rows, west] * (1.0 - col_t) + grid[rows, east] * col_t
        lower = grid[next_rows, west] * (1.0 - col_t) + grid[next_rows, east] * col_t
        return upper * (1.0 - row_t) + lower * row_t
    except (AttributeError, ValueError, climate.ClimateUnavailable):
        lat, _ = geometry.xyz_to_latlon(points)
        cold = np.clip((np.abs(np.degrees(lat)) - 35.0) / 50.0, 0.0, 1.0)
        green = np.clip(1.0 - np.maximum(elevations, 0.0) / 5000.0, 0.35, 1.0)
        return np.stack((75 + 130 * cold, 112 + 70 * cold, 58 + 75 * cold), axis=1) * green[:, None]


def _geotherm_temperature(hc_m: np.ndarray, hm_m: np.ndarray, lag_c: np.ndarray, depth_m: np.ndarray) -> np.ndarray:
    """Illustrative conductive crust geotherm from the model's Moho thermal proxy."""
    hc = np.maximum(hc_m, 0.0)
    hm = np.maximum(hm_m, 0.0)
    k = orogeny.CRUST_CONDUCTIVITY_W_M_K
    heat = orogeny.CRUST_HEAT_PRODUCTION_W_M3
    total = np.maximum(hc + hm, 1.0)
    q0 = (k * (orogeny.LITHOSPHERE_BASE_TEMPERATURE_C - orogeny.SURFACE_TEMPERATURE_C)
          + heat * hc * (0.5 * hc + hm)) / total
    depth = np.minimum(np.maximum(depth_m, 0.0), hc)
    temp = orogeny.SURFACE_TEMPERATURE_C + q0 * depth / k - heat * depth**2 / (2.0 * k)
    moho = orogeny.moho_temperature_c(hc, hm, lag_c)
    return np.where(depth_m <= hc, temp, moho)


def _mix(color: tuple[int, int, int] | np.ndarray, other: tuple[int, int, int], amount: float) -> tuple[int, int, int]:
    return tuple(np.clip(np.asarray(color) * (1.0 - amount) + np.asarray(other) * amount, 0, 255).astype(int))


def _plume_markers(world, sample_xyz: np.ndarray, spacing_km: float) -> list[tuple[int, str]]:
    """Live plume markers per section sample: (sample index, role).

    Roles are `"head"` (nearest sample to a head-stage plume), `"head_footprint"`
    (further samples inside the head's emplacement radius), and `"tail"` (nearest
    sample to a tail-stage plume). The head ellipse and tail glyphs require the
    plume centre within the same corridor rule as `_parcel_markers`, but the
    footprint band is drawn wherever the section cuts it -- a head just outside
    the corridor still paints its band, only without the ellipse. The deep tail
    conduit below the 350 km section is why the renderer leaves its body open
    at the section floor (RFC 0007, #702). Head and tail stages are disjoint by construction
    (`tail_start_years == head_end_years`), so a head-stage plume never shows
    a conduit.
    """
    live = [p for p in (getattr(world, "mantle_plumes", ()) or ()) if p is not None]
    if len(sample_xyz) == 0 or not live:
        return []
    elapsed = float(getattr(world, "elapsed_years", 0.0) or 0.0)
    positions = np.asarray([tuple(float(v) for v in p.position) for p in live], dtype=float)
    norms = np.linalg.norm(positions, axis=1)
    norms[norms <= 0.0] = 1.0
    dots = np.clip((positions / norms[:, None]) @ sample_xyz.T, -1.0, 1.0)
    nearest = np.argmax(dots, axis=1)
    radius_km = float(getattr(world, "planet_radius_km", PLANET_RADIUS_KM))
    distance_km = np.arccos(dots[np.arange(len(live)), nearest]) * radius_km
    corridor_km = max(spacing_km * 1.5, 1.0)
    markers: list[tuple[int, str]] = []
    unit = positions / norms[:, None]
    for rank, (plume, index, dist) in enumerate(zip(live, nearest, distance_km)):
        if not np.isfinite(dist):
            continue
        head_live = (
            not plume.is_tail_only
            and plume.born_years <= elapsed < plume.head_end_years
        )
        tail_live = (
            plume.tail_flux_m3_per_yr > 0.0
            and plume.tail_start_years <= elapsed < plume.tail_end_years
        )
        if head_live:
            radius_m = plumes.head_kernel_radius_m(
                plumes.head_footprint_area_m2(plume.head_volume_m3)
            )
            # along-arc distance in km (radius_m is meters -- see the /1000).
            along_km = np.arccos(np.clip(sample_xyz @ unit[rank], -1.0, 1.0)) * radius_km
            inside = np.flatnonzero(along_km <= radius_m / 1000.0)
            if dist > corridor_km:
                # Centre off-section: show where the plane cuts the footprint,
                # but no head ellipse.
                markers.extend((int(other), "head_footprint") for other in inside)
            else:
                for other in inside:
                    if int(other) != int(index):
                        markers.append((int(other), "head_footprint"))
                markers.append((int(index), "head"))
        elif tail_live and dist <= corridor_km:
            markers.append((int(index), "tail"))
    return markers


# Marker priority when plumes share a sample: heads read first, then tails,
# then footprint extent.
_PLUME_ROLE_PRIORITY = {"head": 0, "tail": 1, "head_footprint": 2}


def _merge_plume_markers(world, sample_xyz: np.ndarray, spacing_km: float) -> dict[int, str]:
    """Merge plume markers with head > tail > footprint priority, so a later
    plume's footprint never overwrites an earlier plume's head/tail marker
    at a shared sample."""
    merged: dict[int, str] = {}
    for sample_index, role in _plume_markers(world, sample_xyz, spacing_km):
        incumbent = merged.get(sample_index)
        if incumbent is None or _PLUME_ROLE_PRIORITY[role] < _PLUME_ROLE_PRIORITY[incumbent]:
            merged[sample_index] = role
    return merged


def _parcel_markers(world, sample_xyz: np.ndarray, spacing_km: float) -> list[tuple[int, float]]:
    parcels = getattr(world, "pending_magma_parcels", ()) or ()
    if not parcels:
        return []
    origins = np.asarray([parcel.origin_xyz for parcel in parcels], dtype=float)
    # A bounded tree query, not a parcels-by-samples dot matrix: a mature world holds hundreds
    # of thousands of parcels, which cost seconds per frame once the arc was sampled per drawn
    # column (#702).
    corridor_km = max(spacing_km * 1.5, 1.0)
    radius_km = float(getattr(world, "planet_radius_km", PLANET_RADIUS_KM))
    reach = 2.0 * np.sin(corridor_km / (2.0 * radius_km))
    chords, nearest = cKDTree(sample_xyz).query(origins, k=1, distance_upper_bound=reach)
    volumes = np.maximum(np.fromiter((parcel.volume_m3 for parcel in parcels), dtype=float, count=len(parcels)), 0.0)
    strengths = np.clip(volumes / max(float(volumes.max(initial=0.0)), 1.0), 0.0, 1.0)
    return [(int(nearest[k]), float(strengths[k])) for k in np.flatnonzero(np.isfinite(chords))]


def _fault_sample_set(world, sample_xyz: np.ndarray, spacing_km: float) -> set[int]:
    by_id = {plate.plate_id: plate for plate in getattr(world, "plates", ())}
    sample_tree = cKDTree(sample_xyz)
    samples: set[int] = set()
    for fault in (*getattr(world, "faults", ()), *getattr(world, "boundary_faults", ())):
        plate = by_id.get(fault.plate_id)
        if plate is None:
            continue
        trace = getattr(fault, "world_polyline", None)
        if trace is None or len(trace) == 0:
            trace = faults.fault_world_points(fault, plate)
        if len(trace) == 0:
            continue
        distances_to_arc, indices = sample_tree.query(trace, k=1)
        radius_km = float(getattr(world, "planet_radius_km", PLANET_RADIUS_KM))
        close = np.flatnonzero(distances_to_arc <= max(spacing_km * 1.5 / radius_km, 1e-6))
        samples.update(int(indices[index]) for index in close)
    return samples


def _vent_samples(volcano: np.ndarray, node_ids: np.ndarray) -> np.ndarray:
    """The middle sample of each run owned by a volcano node: one glyph per vent, even
    though the fine arc gives a node many samples (#702)."""
    run_edges = np.r_[0, np.flatnonzero(np.diff(node_ids)) + 1, len(node_ids)]
    middles = (run_edges[:-1] + run_edges[1:] - 1) // 2
    return middles[volcano[middles]]


def _draw_volcano_cutaway(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angle: float,
    elev_off_km: float,
    hc_km: float,
    is_active: bool,
) -> None:
    """Draw a schematic stratified volcano cutaway with chamber and pipe at one vent (#1318).

    Cone height is tied to the section's physical vertical relief scale (~4 km, matching
    real stratovolcanoes like Fuji/Rainier) so volcanoes sit on the same scale as mountains
    instead of towering over them.
    """
    line = frame.line
    sx, sy = _project_arc_depth(frame, arc_angle, 0.0, elev_off_km)
    # Place the magma chamber base at the bottom of the crust column (clamped in-frame).
    chamber_depth_km = min(max(hc_km, 8.0), max(frame.depth_km + elev_off_km, 8.0))
    _, base_y = _project_arc_depth(frame, arc_angle, chamber_depth_km, elev_off_km)
    crust_px = max(float(base_y - sy), 5.0 * line)

    # Match real ~4 km volcanic edifice height on the same vertical scale as surface mountains.
    _, peak_y_phys = _project_arc_depth(frame, arc_angle, 0.0, elev_off_km + 4.0)
    cone_h = max(3.5 * line, float(sy - peak_y_phys))
    half_base = cone_h * 1.25
    crater_half = max(0.8 * line, cone_h * 0.22)
    peak_y = sy - cone_h

    # Alternating solidified eruption rock strata cone (dark/light layers).
    outer_poly = (
        (sx - half_base, sy),
        (sx - half_base * 0.42, sy - cone_h * 0.56),
        (sx - crater_half, peak_y),
        (sx + crater_half, peak_y),
        (sx + half_base * 0.42, sy - cone_h * 0.56),
        (sx + half_base, sy),
    )
    draw.polygon(outer_poly, fill=(84, 90, 98), outline=(34, 38, 44), width=line)
    for frac, fill in ((0.76, (124, 130, 138)), (0.54, (74, 80, 88)), (0.34, (118, 124, 132))):
        hb = half_base * frac
        ch = cone_h * frac
        ch_half = crater_half * max(frac, 0.55)
        draw.polygon(
            (
                (sx - hb, sy),
                (sx - ch_half, sy - ch),
                (sx + ch_half, sy - ch),
                (sx + hb, sy),
            ),
            fill=fill,
        )

    # Clamp magma chamber relative to crust thickness so CMB zoom never pushes it deep into the mantle.
    chamber_hh = min(max(crust_px * 0.34, 1.0 * line), 6.0 * line)
    chamber_hw = min(chamber_hh * 1.15, max(half_base * 0.72, 2.0 * line))
    chamber_cy = sy + crust_px - chamber_hh * 0.45
    pipe_hw_bot = max(0.75 * line, crater_half * 0.68)
    pipe_hw_top = max(0.65 * line, crater_half * 0.62)

    if is_active:
        chamber_fill = (255, 206, 74)
        chamber_rim = (224, 88, 38)
        pipe_fill = (248, 136, 46)
        core_fill = (255, 232, 118)
        # Flowing lava lips near the crater rim.
        lip_w = max(1, round(line * 0.9))
        draw.line((sx - crater_half, peak_y, sx - crater_half - cone_h * 0.38, peak_y + cone_h * 0.34), fill=(242, 108, 32), width=lip_w)
        draw.line((sx + crater_half, peak_y, sx + crater_half + cone_h * 0.38, peak_y + cone_h * 0.34), fill=(242, 108, 32), width=lip_w)
    else:
        chamber_fill = (68, 56, 58)
        chamber_rim = (40, 34, 36)
        pipe_fill = (76, 68, 70)
        core_fill = (98, 88, 90)

    draw.ellipse(
        (sx - chamber_hw, chamber_cy - chamber_hh, sx + chamber_hw, chamber_cy + chamber_hh),
        fill=chamber_fill, outline=chamber_rim, width=max(1, line),
    )
    draw.polygon(
        (
            (sx - pipe_hw_bot, chamber_cy),
            (sx - pipe_hw_top, peak_y),
            (sx + pipe_hw_top, peak_y),
            (sx + pipe_hw_bot, chamber_cy),
        ),
        fill=pipe_fill,
    )
    draw.line((sx, chamber_cy, sx, peak_y + 0.3 * line), fill=core_fill, width=max(1, round(0.55 * line)))


def _draw_sample_glyphs(draw, x, top, parcel_strength, plume_role, line) -> None:
    """One sample's surface glyphs, sized in output pixels times `line`.

    These run after every column is filled, so a later column can't clip a glyph's right
    half, and once per sample, so one glyph can't smear across the sample's width.
    """
    if parcel_strength is not None:
        color = MAGMA_PALETTE[min(2, int(parcel_strength * 3))]
        draw.ellipse((x - 3 * line, top - 5 * line, x + 3 * line, top + line), fill=color, outline=GLYPH_OUTLINE, width=line)
    if plume_role == "head":
        draw.ellipse(
            (x - 4 * line, top - 9 * line, x + 4 * line, top - line),
            fill=PLUME_HEAD_FILL, outline=GLYPH_OUTLINE, width=line,
        )
    elif plume_role == "tail":
        draw.ellipse(
            (x - 3 * line, top - 7 * line, x + 3 * line, top - line),
            fill=PLUME_TAIL_COLOR, outline=GLYPH_OUTLINE, width=line,
        )


def _arc_curve_points(
    frame: _SectionFrame,
    depth_km: float,
    angle_start: float | None = None,
    angle_end: float | None = None,
    elev_offset_km: float = 0.0,
) -> list[tuple[float, float]]:
    a0 = -frame.half_arc_angle if angle_start is None else angle_start
    a1 = frame.half_arc_angle if angle_end is None else angle_end
    steps = max(2, int(math.ceil(abs(a1 - a0) / ARC_SUBDIV_STEP_RAD)) + 1)
    angles = np.linspace(a0, a1, steps)
    xs, ys = _project_arc_depth(frame, angles, depth_km, elev_offset_km)
    return list(zip(xs.tolist(), ys.tolist()))


def _radial_band_polygon(
    frame: _SectionFrame,
    a0: float,
    a1: float,
    z_top: float,
    z_bot: float,
    elev_top_km: float = 0.0,
    elev_bot_km: float = 0.0,
) -> list[tuple[float, float]]:
    span = abs(a1 - a0)
    steps = 2 if span <= ARC_SUBDIV_STEP_RAD else int(math.ceil(span / ARC_SUBDIV_STEP_RAD)) + 1
    angles = np.linspace(a0, a1, steps)
    tx, ty = _project_arc_depth(frame, angles, z_top, elev_top_km)
    bx, by = _project_arc_depth(frame, angles[::-1], z_bot, elev_bot_km)
    return list(zip(tx.tolist(), ty.tolist())) + list(zip(bx.tolist(), by.tolist()))


def _subdivided_edge(
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    depth_km: np.ndarray,
    elev_km: np.ndarray,
) -> list[tuple[float, float]]:
    if len(arc_angles) == 0:
        return []
    # Fast path when all sample intervals already satisfy ARC_SUBDIV_STEP_RAD (normal renders; #1275 review).
    if len(arc_angles) == 1 or float(np.max(np.abs(np.diff(arc_angles)))) <= ARC_SUBDIV_STEP_RAD:
        xs, ys = _project_arc_depth(frame, arc_angles, depth_km, elev_km)
        return list(zip(xs.tolist(), ys.tolist()))
    pts: list[tuple[float, float]] = []
    for i in range(len(arc_angles) - 1):
        a0, a1 = float(arc_angles[i]), float(arc_angles[i + 1])
        steps = 1 if abs(a1 - a0) <= ARC_SUBDIV_STEP_RAD else int(math.ceil(abs(a1 - a0) / ARC_SUBDIV_STEP_RAD))
        t = np.linspace(0.0, 1.0, steps, endpoint=False)
        aa = a0 + (a1 - a0) * t
        dd = float(depth_km[i]) + (float(depth_km[i + 1]) - float(depth_km[i])) * t
        ee = float(elev_km[i]) + (float(elev_km[i + 1]) - float(elev_km[i])) * t
        xs, ys = _project_arc_depth(frame, aa, dd, ee)
        pts.extend(zip(xs.tolist(), ys.tolist()))
    xl, yl = _project_arc_depth(frame, float(arc_angles[-1]), float(depth_km[-1]), float(elev_km[-1]))
    pts.append((float(xl), float(yl)))
    return pts


def _sample_angle_edges(arc_angles: np.ndarray, frame: _SectionFrame) -> np.ndarray:
    if len(arc_angles) < 2:
        return np.array([-frame.half_arc_angle, frame.half_arc_angle], dtype=float)
    mids = 0.5 * (arc_angles[:-1] + arc_angles[1:])
    edges = np.empty(len(arc_angles) + 1, dtype=float)
    edges[0] = max(-frame.half_arc_angle, float(arc_angles[0]))
    edges[1:-1] = mids
    edges[-1] = min(frame.half_arc_angle, float(arc_angles[-1]))
    return edges


def _draw_mantle_shells(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    elev_km: np.ndarray,
) -> None:
    radius_km = frame.planet_radius_km
    upper_bottom = min(frame.depth_km, frame.transition_depth_km)
    # Start the asthenosphere shell at the surface and let surface columns paint over it so
    # sharp lithosphere-thickness jumps never expose background slivers (#1275 review).
    surface_r = np.maximum(radius_km + elev_km, radius_km - upper_bottom)
    surface_depth = radius_km - surface_r
    top_edge = _subdivided_edge(frame, arc_angles, surface_depth, np.zeros_like(surface_depth))
    upper_floor = _arc_curve_points(frame, upper_bottom)[::-1]
    if len(top_edge) + len(upper_floor) >= 3:
        draw.polygon(top_edge + upper_floor, fill=ASTHENOSPHERE)
    if frame.depth_km > frame.transition_depth_km:
        lm_top = _arc_curve_points(frame, frame.transition_depth_km)
        lm_bot = _arc_curve_points(frame, frame.depth_km)[::-1]
        draw.polygon(lm_top + lm_bot, fill=LOWER_MANTLE_FILL)


def _fast_radial_quad(
    frame: _SectionFrame,
    s0: float, c0: float, s1: float, c1: float,
    r_top: float, r_bot: float,
) -> tuple[float, float, float, float, float, float, float, float]:
    cx = frame.width * 0.5
    cy = frame.surface_center_y
    hs = frame.horizontal_scale
    vhs = frame.ve * hs
    r_km = frame.planet_radius_km
    return (
        cx + r_top * s0 * hs, cy + (r_km - r_top * c0) * vhs,
        cx + r_top * s1 * hs, cy + (r_km - r_top * c1) * vhs,
        cx + r_bot * s1 * hs, cy + (r_km - r_bot * c1) * vhs,
        cx + r_bot * s0 * hs, cy + (r_km - r_bot * c0) * vhs,
    )


def _draw_column_layers(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    a0: float,
    a1: float,
    s0: float, c0: float, s1: float, c1: float,
    use_fast: bool,
    elev_off: float,
    seabed: float,
    sea_level: float,
    glacier_km: float,
    hcm: float,
    hml: float,
    base_color: tuple[int, int, int],
    mid_t: float,
    moho_t: float,
    is_melt_eligible: bool,
    draw_hatch: bool,
    plume_role: str | None,
    plate_id: int = 0,
) -> None:
    line = frame.line
    r_km = frame.planet_radius_km

    def _band(z_top: float, z_bot: float, et: float = elev_off, eb: float = elev_off):
        if use_fast:
            return _fast_radial_quad(frame, s0, c0, s1, c1, r_km - z_top + et, r_km - z_bot + eb)
        return _radial_band_polygon(frame, a0, a1, z_top, z_bot, et, eb)

    if seabed < sea_level:
        deep = float(np.clip((sea_level - seabed) / 6000.0, 0.0, 1.0))
        water_color = _mix(SEA_LEVEL_COLOR, (8, 24, 54), deep * 0.82)
        draw.polygon(_band(0.0, 0.0, 0.0, elev_off), fill=water_color)
    elif glacier_km > 0.0:
        draw.polygon(_band(0.0, 0.0, elev_off + glacier_km, elev_off), fill=(224, 237, 242))
    # Cap crust/lithosphere depth against the section floor so extreme thickness stays in-wedge.
    max_z = max(frame.depth_km + elev_off, 0.0)
    hcm_c = min(hcm, max_z)
    hml_c = min(hml, max_z)
    if hcm_c > 0.0:
        draw.polygon(_band(0.0, hcm_c), fill=base_color)
        lower_start = hcm_c * 0.5
        if hcm_c > lower_start:
            tint = float(np.clip((mid_t - 250.0) / 700.0, 0.0, 1.0) * 0.16)
            draw.polygon(_band(lower_start, hcm_c), fill=_mix(base_color, (224, 93, 51), tint))
        moho_tint = float(np.clip((moho_t - 250.0) / 700.0, 0.0, 1.0) * 0.2)
        moho_km = min(hcm_c, max(line / max(frame.vertical_scale, 1e-6), 0.5))
        draw.polygon(_band(max(0.0, hcm_c - 2.0 * moho_km), max(0.0, hcm_c - moho_km)), fill=_mix(base_color, (245, 152, 77), moho_tint))
    if hml_c > hcm_c:
        mantle_color = _plate_shade_tint(MANTLE_LITHOSPHERE, plate_id)
        draw.polygon(_band(hcm_c, hml_c), fill=mantle_color)
    if is_melt_eligible and draw_hatch and hcm_c > 0.0:
        hatch_top = max(hcm_c - 8.0, 0.0)
        a_mid = 0.5 * (a0 + a1)
        x0, y0 = _project_arc_depth(frame, a_mid, hatch_top, elev_off)
        x1, y1 = _project_arc_depth(frame, a_mid, hcm_c, elev_off)
        draw.line((x0, y0, x1, y1), fill=(255, 210, 120), width=line)
    if plume_role in ("head", "head_footprint"):
        head_km = 4.0 * line / max(frame.vertical_scale, 1e-6)
        draw.polygon(_band(0.0, 0.0, elev_off + head_km, elev_off), fill=PLUME_HEAD_FILL)


def _draw_surface_columns(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    distances: np.ndarray,
    elev: np.ndarray,
    sea_level: float,
    hc_km: np.ndarray,
    hm_km: np.ndarray,
    glacier_km: np.ndarray,
    land_colors: np.ndarray,
    continental: np.ndarray,
    mid_crust_temp: np.ndarray,
    moho_temp: np.ndarray,
    melt_eligible: np.ndarray,
    plume_by_sample: dict[int, str],
    plate_ids: np.ndarray | None = None,
) -> None:
    edges = _sample_angle_edges(arc_angles, frame)
    sin_e = np.sin(edges)
    cos_e = np.cos(edges)
    elev_offs = (elev - sea_level) / 1000.0
    hml_km = hc_km + hm_km
    hatch_stride = 7 * frame.line
    last_hatch_x = -hatch_stride
    cx = frame.width * 0.5
    hs = frame.horizontal_scale
    for i in range(len(arc_angles)):
        a0, a1 = float(edges[i]), float(edges[i + 1])
        if a1 <= a0:
            continue
        seabed = float(elev[i])
        elev_off = float(elev_offs[i])
        s0, c0, s1, c1 = float(sin_e[i]), float(cos_e[i]), float(sin_e[i + 1]), float(cos_e[i + 1])
        use_fast = (a1 - a0) <= ARC_SUBDIV_STEP_RAD
        pid = int(plate_ids[i]) if plate_ids is not None else 0
        raw_base = tuple(np.clip(land_colors[i], 0, 255).astype(int)) if continental[i] else CRUST_OCEANIC
        base_color = _plate_shade_tint(raw_base, pid)
        if seabed >= sea_level:
            before, after = max(i - 1, 0), min(i + 1, len(elev) - 1)
            slope = abs(float(elev[after] - elev[before])) / max(abs(float(distances[after] - distances[before])) * 1000.0, 1.0)
            base_color = _mix(base_color, (212, 216, 200) if slope > 0.08 else (22, 30, 28), 0.14)
        draw_hatch = False
        if melt_eligible[i]:
            mid_x = cx + (frame.planet_radius_km + elev_off) * (0.5 * (s0 + s1)) * hs
            if (mid_x - last_hatch_x) >= hatch_stride:
                draw_hatch = True
                last_hatch_x = mid_x
        _draw_column_layers(
            draw, frame, a0, a1, s0, c0, s1, c1, use_fast, elev_off, seabed, sea_level,
            float(glacier_km[i]), float(hc_km[i]), float(hml_km[i]),
            base_color, float(mid_crust_temp[i]), float(moho_temp[i]),
            bool(melt_eligible[i]), draw_hatch, plume_by_sample.get(i), plate_id=pid,
        )


def _draw_plume_conduits(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    tail_samples: list[int],
    hml_km: np.ndarray,
    elev_km: np.ndarray,
) -> None:
    """Paint tail conduits radially toward the planet center, domed under the lithosphere
    and extending flush to ``frame.depth_km`` (RFC 0007, #702, RFC 0023 Stage 1b)."""
    if not tail_samples:
        return
    radius_km = frame.planet_radius_km
    half_angle = PLUME_TAIL_CONDUIT_RADIUS_KM / radius_km
    rim_angle = frame.line / max(radius_km * frame.horizontal_scale, 1e-6)
    steps = max(8, int(math.ceil(2.0 * half_angle * radius_km * frame.horizontal_scale / max(frame.line, 1))))
    edges = _sample_angle_edges(arc_angles, frame)
    for i in tail_samples:
        center = float(arc_angles[i])
        a_lo = max(-frame.half_arc_angle, center - half_angle)
        a_hi = min(frame.half_arc_angle, center + half_angle)
        if a_hi <= a_lo:
            continue
        dome_radius_km = PLUME_TAIL_CONDUIT_RADIUS_KM
        alphas = np.linspace(a_lo, a_hi, steps + 1)
        for j in range(steps):
            s0, s1 = float(alphas[j]), float(alphas[j + 1])
            s_mid = 0.5 * (s0 + s1)
            offset_km = abs(s_mid - center) * radius_km
            if offset_km > dome_radius_km:
                continue
            # Bound every slice against the local column's own lithosphere base so a sloping
            # lithosphere never gets painted over by the conduit (#1275 review).
            local_i = int(np.clip(np.searchsorted(edges, s_mid, side="right") - 1, 0, len(arc_angles) - 1))
            local_base_depth_km = float(hml_km[local_i]) - float(elev_km[local_i])
            if local_base_depth_km >= frame.depth_km:
                continue
            dome_km = (dome_radius_km - math.sqrt(max(dome_radius_km**2 - offset_km**2, 0.0))) / frame.ve
            start_depth_km = min(local_base_depth_km + dome_km, frame.depth_km)
            if start_depth_km >= frame.depth_km:
                continue
            is_rim = abs(s_mid - center) > max(half_angle - rim_angle, 0.0)
            fill = PLUME_TAIL_RIM if is_rim else PLUME_TAIL_FILL
            draw.polygon(_radial_band_polygon(frame, s0, s1, start_depth_km, frame.depth_km), fill=fill)
            cap_km = max(frame.line / max(frame.vertical_scale, 1e-6), 0.5)
            draw.polygon(
                _radial_band_polygon(frame, s0, s1, start_depth_km, min(start_depth_km + cap_km, frame.depth_km)),
                fill=PLUME_TAIL_RIM,
            )


def _draw_isometric_backing(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    elev: np.ndarray,
    sea_level: float,
    glacier_km: np.ndarray,
    hc_km: np.ndarray,
    hml_km: np.ndarray,
    land_colors: np.ndarray,
    continental: np.ndarray,
    plate_ids: np.ndarray,
    *,
    back_elev: np.ndarray | None = None,
    back_glacier_km: np.ndarray | None = None,
) -> None:
    """Draw a shallow 2.5D oblique top deck with real terrain relief and left cutaway face (#1318)."""
    if len(arc_angles) < 2:
        return
    line = frame.line
    # Keep |iso_dx| > |iso_dy| (attenuating iso_dy as u -> 1) so the left cutaway face never folds
    # inward past the ~40 deg radial edge at CMB zoom, and stay below header text on short thumbnails.
    iso_dx = -max(8 * line, round(22 * line * frame.output_width / 900.0))
    raw_dy = round(20 * line * frame.output_height / 500.0 * (1.0 - 0.38 * frame.u))
    max_dy = max(4 * line, int(frame.surface_center_y - 34 * line))
    iso_dy = -min(max(6 * line, raw_dy), max_dy, abs(iso_dx) - 2 * line)
    rim_color = (22, 26, 32)
    edges = _sample_angle_edges(arc_angles, frame)
    elev_offs = (elev - sea_level) / 1000.0
    front_surface_offs = np.where(elev < sea_level, 0.0, elev_offs + glacier_km)

    b_elev = elev if (back_elev is None or len(back_elev) != len(elev)) else back_elev
    b_glacier = glacier_km if (back_glacier_km is None or len(back_glacier_km) != len(glacier_km)) else back_glacier_km
    # Slight visual relief boost on land peaks so mountain ranges read clearly across the 2.5D deck,
    # while keeping the front edge flush with the slice's surface profile line (zero gap).
    deck_relief_scale = 3.2 * (1.0 - 0.55 * frame.u)
    back_land_offs = np.maximum((b_elev - sea_level) / 1000.0, 0.0) * deck_relief_scale + b_glacier
    # Keep ocean-front strips flat at sea level so coastal mountains behind never paint blue water walls.
    back_surface_offs = np.where((elev < sea_level) | (b_elev < sea_level), 0.0, back_land_offs)
    front_deck_offs = front_surface_offs

    # Top deck strips: water/land colored with subtle elevation hillshade and rock-toned plate shades.
    for i in range(len(arc_angles)):
        a0, a1 = float(edges[i]), float(edges[i + 1])
        if a1 <= a0:
            continue
        x0, y0 = _project_arc_depth(frame, a0, 0.0, float(front_deck_offs[i]))
        x1, y1 = _project_arc_depth(frame, a1, 0.0, float(front_deck_offs[i]))
        bx0, by0 = _project_arc_depth(frame, a0, 0.0, float(back_surface_offs[i]))
        bx1, by1 = _project_arc_depth(frame, a1, 0.0, float(back_surface_offs[i]))
        pid = int(plate_ids[i])
        if elev[i] < sea_level:
            deep = float(np.clip((sea_level - elev[i]) / 6000.0, 0.0, 1.0))
            top_col = _mix(SEA_LEVEL_COLOR, (18, 44, 78), deep * 0.65)
        elif glacier_km[i] > 0.0:
            top_col = (212, 226, 234)
        else:
            raw_land = tuple(np.clip(land_colors[i], 0, 255).astype(int))
            peak = float(np.clip((elev[i] - sea_level) / 3500.0, 0.0, 1.0))
            prev_e = float(elev[max(0, i - 1)])
            next_e = float(elev[min(len(elev) - 1, i + 1)])
            slope_light = float(np.clip((prev_e - next_e) / 900.0, -0.18, 0.18))
            lit = _mix(raw_land, (236, 232, 224), max(0.0, slope_light + 0.16 * peak))
            if slope_light < 0.0:
                lit = _mix(lit, (36, 38, 34), -slope_light * 0.9)
            top_col = _plate_shade_tint(lit, pid)
        draw.polygon(
            ((x0, y0), (x1, y1), (bx1 + iso_dx, by1 + iso_dy), (bx0 + iso_dx, by0 + iso_dy)),
            fill=top_col,
        )

    back_top = [
        (float(px) + iso_dx, float(py) + iso_dy)
        for px, py in zip(*_project_arc_depth(frame, arc_angles, 0.0, back_surface_offs))
    ]
    if len(back_top) >= 2:
        draw.line(back_top, fill=rim_color, width=line)

    # Left side cutaway face connecting front-left edge to back-left edge.
    a_left = float(edges[0])
    left_elev = float(elev_offs[0])
    left_back_off = float(back_surface_offs[0])
    max_z = max(frame.depth_km + left_elev, 0.0)
    upper_bot = min(frame.depth_km, frame.transition_depth_km)
    hcm_l = min(float(hc_km[0]), max_z)
    hml_l = min(float(hml_km[0]), max_z)
    pid_l = int(plate_ids[0])

    def _side_quad(z_top: float, z_bot: float, et: float, eb: float, fill: tuple[int, int, int], *, back_et: float | None = None) -> None:
        bt = et if back_et is None else back_et
        if z_bot < z_top:
            return
        x0, y0 = _project_arc_depth(frame, a_left, z_top, et)
        bx0, by0 = _project_arc_depth(frame, a_left, z_top, bt)
        x1, y1 = _project_arc_depth(frame, a_left, z_bot, eb)
        draw.polygon(
            ((x0, y0), (bx0 + iso_dx, by0 + iso_dy), (x1 + iso_dx, y1 + iso_dy), (x1, y1)),
            fill=fill,
        )

    if hml_l - left_elev < upper_bot:
        _side_quad(hml_l, upper_bot, left_elev, 0.0, _mix(ASTHENOSPHERE, (24, 8, 8), 0.28))
    if frame.depth_km > frame.transition_depth_km:
        _side_quad(frame.transition_depth_km, frame.depth_km, 0.0, 0.0, _mix(LOWER_MANTLE_FILL, (18, 6, 6), 0.30))
    if hml_l > hcm_l:
        _side_quad(hcm_l, hml_l, left_elev, left_elev, _mix(_plate_shade_tint(MANTLE_LITHOSPHERE, pid_l), (18, 20, 18), 0.28))
    if hcm_l > 0.0:
        c_col = tuple(np.clip(land_colors[0], 0, 255).astype(int)) if continental[0] else CRUST_OCEANIC
        _side_quad(
            0.0, hcm_l, left_elev, left_elev,
            _mix(_plate_shade_tint(c_col, pid_l), (18, 20, 18), 0.24),
            back_et=left_back_off if elev[0] >= sea_level and glacier_km[0] <= 0.0 else left_elev,
        )
    if elev[0] < sea_level:
        deep_l = float(np.clip((sea_level - elev[0]) / 6000.0, 0.0, 1.0))
        _side_quad(0.0, 0.0, 0.0, left_elev, _mix(SEA_LEVEL_COLOR, (8, 24, 54), deep_l * 0.82))
    elif glacier_km[0] > 0.0:
        _side_quad(0.0, 0.0, left_elev + float(glacier_km[0]), left_elev, (206, 222, 230), back_et=left_back_off)

    lx0, ly0 = _project_arc_depth(frame, a_left, 0.0, float(front_deck_offs[0]))
    lbx0, lby0 = _project_arc_depth(frame, a_left, 0.0, left_back_off)
    lx1, ly1 = _project_arc_depth(frame, a_left, frame.depth_km, 0.0)
    draw.line(((lbx0 + iso_dx, lby0 + iso_dy), (lx1 + iso_dx, ly1 + iso_dy)), fill=rim_color, width=line)
    draw.line(((lx0, ly0), (lbx0 + iso_dx, lby0 + iso_dy)), fill=rim_color, width=line)
    draw.line(((lx1, ly1), (lx1 + iso_dx, ly1 + iso_dy)), fill=rim_color, width=line)
    rx0, ry0 = _project_arc_depth(frame, float(edges[-1]), 0.0, float(front_deck_offs[-1]))
    rbx0, rby0 = _project_arc_depth(frame, float(edges[-1]), 0.0, float(back_surface_offs[-1]))
    draw.line(((rx0, ry0), (rbx0 + iso_dx, rby0 + iso_dy)), fill=rim_color, width=line)


def _draw_surface_overlays(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    elev_km: np.ndarray,
    fault_samples: set[int],
) -> None:
    line = frame.line
    for i in sorted(fault_samples):
        if 0 <= i < len(arc_angles):
            a = float(arc_angles[i])
            elev_off = float(elev_km[i])
            max_z = max(frame.depth_km + elev_off, 0.0)
            x0, y0 = _project_arc_depth(frame, a, 0.0, elev_off)
            x1, y1 = _project_arc_depth(frame, a, min(16.0, max_z), elev_off)
            draw.line((x0, y0, x1, y1), fill=(255, 125, 87), width=2 * line)
    profile = _subdivided_edge(frame, arc_angles, np.zeros_like(elev_km), elev_km)
    draw.line(profile, fill=(229, 231, 202), width=line * max(1, round(frame.output_width / 900)))


def _draw_dashed_arc(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    depth_km: float,
    color: tuple[int, int, int],
    width_px: int,
    dash_count: int = 28,
) -> None:
    total = max(2, dash_count * 2)
    edges = np.linspace(-frame.half_arc_angle, frame.half_arc_angle, total + 1)
    for i in range(0, total, 2):
        pts = _arc_curve_points(frame, depth_km, float(edges[i]), float(edges[i + 1]))
        if len(pts) >= 2:
            draw.line(pts, fill=color, width=width_px)


def _depth_tick_candidates(depth_km: float, depth_scale: float = 1.0) -> list[int]:
    scale = float(depth_scale)
    if depth_km <= 400.0 * scale:
        return [int(round(v * scale)) for v in (100, 200, 300, 350)]
    if depth_km <= 900.0 * scale:
        step = 200
    elif depth_km <= 1800.0 * scale:
        step = 400
    else:
        step = 500
    scaled_step = max(1, int(round(step * scale)))
    return list(range(scaled_step, int(math.floor(depth_km)) + 1, scaled_step))


def _draw_horizons_and_ticks(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    *,
    draw_horizons: bool = True,
    draw_ticks: bool = True,
) -> list[tuple[str, int, int, tuple[int, int, int]]]:
    """Draw 660 km / 2,890 km CMB horizons and dynamic ticks, returning collision-free labels."""
    line = frame.line
    center_x = frame.width // 2
    z660 = frame.transition_depth_km
    zcmb = frame.max_depth_km
    show_660 = frame.depth_km >= z660
    show_cmb = frame.u == 1.0
    horizon_depths: list[float] = []
    labels: list[tuple[str, int, int, tuple[int, int, int]]] = []
    placed_y: list[int] = []

    if show_660:
        if draw_horizons:
            _draw_dashed_arc(draw, frame, z660, HORIZON_660_COLOR, line)
        horizon_depths.append(z660)
        _, y660 = _project_arc_depth(frame, 0.0, z660)
        y_out = int(round(y660 / line))
        labels.append((f"{z660:,.0f} km transition zone", frame.output_width // 2 + 8, y_out - 6, HORIZON_660_COLOR))
        placed_y.append(y_out)
    if show_cmb:
        if draw_horizons:
            cmb_pts = _arc_curve_points(frame, zcmb)
            draw.line(cmb_pts, fill=HORIZON_CMB_COLOR, width=2 * line)
        horizon_depths.append(zcmb)
        _, y_cmb = _project_arc_depth(frame, 0.0, zcmb)
        y_out = int(round(y_cmb / line))
        labels.append((f"{zcmb:,.0f} km CMB", frame.output_width // 2 + 8, y_out - 6, HORIZON_CMB_COLOR))
        placed_y.append(y_out)

    for tick in _depth_tick_candidates(frame.depth_km, frame.depth_scale):
        if any(abs(tick - hz) < HORIZON_OMIT_BAND_KM for hz in horizon_depths):
            continue
        _, y = _project_arc_depth(frame, 0.0, float(tick))
        y_out = int(round(y / line))
        if any(abs(y_out - py) < MIN_LABEL_GAP_PX for py in placed_y):
            continue
        if draw_ticks:
            draw.line((center_x - 5 * line, y, center_x + 5 * line, y), fill=(230, 231, 239), width=line)
        labels.append((f"{tick:,} km", frame.output_width // 2 + 8, y_out - 6, (222, 225, 235)))
        placed_y.append(y_out)
    return labels


def _inverse_project_arc_depth(frame: _SectionFrame, x: float, y: float) -> tuple[float, float]:
    """Invert ``_project_arc_depth`` to ``(arc_angle_rad, depth_km)`` relative to sea level."""
    hs = max(frame.horizontal_scale, 1e-12)
    rs = (x - frame.width / 2.0) / hs
    r_km = frame.planet_radius_km
    rc = r_km - (y - frame.surface_center_y) / max(frame.ve * hs, 1e-12)
    return math.atan2(rs, rc), r_km - math.hypot(rs, rc)


def _draw_flow_arrows(
    image: Image.Image,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    line_samples: np.ndarray,
    flow_along: np.ndarray,
    depth_km: np.ndarray,
    col_lith_base_km: np.ndarray,
    asthenosphere_km: np.ndarray,
) -> None:
    """Draw upper-mantle flow arrows clipped through the sampled asthenosphere mask so no
    shaft or arrowhead pixel can cross a narrow lithospheric root or leave the wedge (#1275 review)."""
    line = frame.line
    upper_bottom = min(frame.depth_km, frame.transition_depth_km)
    flow_max = max(float(np.max(np.abs(flow_along), initial=0.0)), 1e-15)
    glyphs = []
    for j, value, depth, asthenosphere in zip(
        line_samples, flow_along, depth_km, asthenosphere_km,
    ):
        if abs(value) < flow_max * 0.03 or asthenosphere <= 0.0:
            continue
        alpha = float(arc_angles[j])
        x, y = _project_arc_depth(frame, alpha, float(depth))
        direction = 1.0 if value >= 0 else -1.0
        tx, ty = math.cos(alpha), frame.ve * math.sin(alpha)
        tnorm = max(math.hypot(tx, ty), 1e-9)
        ux, uy = (tx / tnorm) * direction, (ty / tnorm) * direction
        nx, ny = -uy, ux
        length = line * (9.0 + 13.0 * abs(float(value)) / flow_max)
        end_x, end_y = x + ux * length, y + uy * length
        head_x, head_y = end_x - ux * 5 * line, end_y - uy * 5 * line
        p1 = (head_x + nx * 3 * line, head_y + ny * 3 * line)
        p2 = (head_x - nx * 3 * line, head_y - ny * 3 * line)
        glyphs.append((x, y, end_x, end_y, p1, p2))
    if not glyphs:
        return
    # Exact sampled asthenosphere silhouette mask (same formula as _draw_mantle_shells/columns).
    mask = Image.new("L", (frame.width, frame.height), 0)
    mdraw = ImageDraw.Draw(mask)
    clamped_base = np.minimum(col_lith_base_km, upper_bottom)
    top_edge = _subdivided_edge(frame, arc_angles, clamped_base, np.zeros_like(clamped_base))
    floor_edge = _arc_curve_points(frame, upper_bottom)[::-1]
    if len(top_edge) + len(floor_edge) >= 3:
        mdraw.polygon(top_edge + floor_edge, fill=255)
    layer = image.copy()
    ldraw = ImageDraw.Draw(layer)
    for x, y, end_x, end_y, p1, p2 in glyphs:
        ldraw.line((x, y, end_x, end_y), fill=(71, 236, 210), width=2 * line)
        ldraw.polygon(((end_x, end_y), p1, p2), fill=(71, 236, 210))
    image.paste(layer, (0, 0), mask)


@compute_threads.bounded
def render_png_base64(
    world, plane_angle_deg: float, position_index: int, width: int, height: int,
    *, show_boundaries: bool = False, show_faults: bool = False,
    show_plumes: bool = False, depth_km: float = SECTION_DEPTH_KM,
    show_slabs: bool = True,
) -> tuple[str, dict]:
    """Render the selected spherical-polar section and return PNG plus metadata.

    Geometry is drawn at SUPERSAMPLE times the output size, so `line` is one output pixel
    in drawing units.
    """
    output_width, output_height = width, height
    line = SUPERSAMPLE
    radius_km = float(getattr(world, "planet_radius_km", PLANET_RADIUS_KM))
    frame = _build_section_frame(
        plane_angle_deg, position_index, output_width, output_height, depth_km, line,
        planet_radius_km=radius_km,
    )
    spacing_km = line_spacing_rad(world.node_density) * radius_km
    sample_xyz, tangent, distances = _great_circle_samples(
        plane_angle_deg,
        position_index,
        2.0 * frame.arc_length_km / (frame.width * SAMPLES_PER_COLUMN),
        arc_length_km=frame.arc_length_km,
        planet_radius_km=radius_km,
    )
    # Batch front + behind-plane points in one _sample_fields call to avoid doubling _world_surface work (#1318).
    step_rad = min(0.03, max(0.012, frame.half_arc_angle * 0.14))
    back_pts = sample_xyz + step_rad * frame.plane_normal[None, :]
    back_pts = back_pts / np.maximum(np.linalg.norm(back_pts, axis=1, keepdims=True), 1e-12)
    n_arc = len(sample_xyz)
    all_sampled, all_continental, _node_xyz = _sample_fields(world, np.concatenate((sample_xyz, back_pts), axis=0))
    sampled = {k: v[:n_arc] for k, v in all_sampled.items()}
    continental = all_continental[:n_arc]
    back_elev = all_sampled["elevation"][n_arc:].astype(float)
    back_glacier_km = np.maximum(all_sampled["glacier_depth"][n_arc:].astype(float), 0.0) / 1000.0
    elev = sampled["elevation"].astype(float)
    hc = np.maximum(sampled["crustal_thickness_m"].astype(float), 0.0)
    hm = np.maximum(sampled["mantle_lithosphere_thickness_m"].astype(float), 0.0)
    glacier = np.maximum(sampled["glacier_depth"].astype(float), 0.0)
    lag = sampled["moho_thermal_lag_c"].astype(float)
    volcano, active_vent = volcano_masks(sampled)
    sea_level = float(world.sea_level_m)
    elev_km = (elev - sea_level) / 1000.0
    hc_km = hc / 1000.0
    hm_km = hm / 1000.0
    hml_km = hc_km + hm_km
    glacier_km = glacier / 1000.0
    land_colors = _biome_colors(world, sample_xyz, elev)
    moho_temp = orogeny.moho_temperature_c(hc, hm, lag)
    mid_crust_temp = _geotherm_temperature(hc, hm, lag, hc * 0.5)

    arc_angles = distances / radius_km
    x_samples, surface_y = _project_arc_depth(frame, arc_angles, 0.0, elev_km)

    image = Image.new("RGB", (frame.width, frame.height), BACKGROUND_COLOR)
    draw = ImageDraw.Draw(image)
    marker_by_sample = dict(_parcel_markers(world, sample_xyz, spacing_km))
    plume_by_sample = _merge_plume_markers(world, sample_xyz, spacing_km) if show_plumes else {}
    fault_samples = _fault_sample_set(world, sample_xyz, spacing_km) if show_faults else set()
    melt_eligible = continental & (moho_temp >= orogeny.MELT_ONSET_MOHO_C)

    # Z-order: 1) background, 2) isometric backing deck/side, 3) mantle shells + horizon arcs,
    # 4) surface columns, 5) plume conduits, 6) detached inventory parcels, 7) attached slabs +
    # flat hatch, 8) overlays/glyphs/ticks/flow, 9) downsample + text.
    # Per-plate shade tinting distinguishes adjacent plates when show_boundaries is on (#1318).
    plate_ids = (
        sampled.get("plate_id", np.zeros(len(arc_angles), dtype=np.int64))
        if show_boundaries
        else np.zeros(len(arc_angles), dtype=np.int64)
    )
    _draw_isometric_backing(
        draw, frame, arc_angles, elev, sea_level, glacier_km, hc_km, hml_km, land_colors, continental, plate_ids,
        back_elev=back_elev, back_glacier_km=back_glacier_km,
    )
    _draw_mantle_shells(draw, frame, arc_angles, elev_km)
    text_labels = _draw_horizons_and_ticks(draw, frame, draw_ticks=False)
    _draw_surface_columns(
        draw, frame, arc_angles, distances, elev, sea_level,
        hc_km, hm_km, glacier_km, land_colors, continental,
        mid_crust_temp, moho_temp, melt_eligible, plume_by_sample, plate_ids=plate_ids,
    )
    tail_samples = [i for i, role in plume_by_sample.items() if role == "tail"]
    _draw_plume_conduits(draw, frame, arc_angles, tail_samples, hml_km, elev_km)
    if show_slabs:
        _draw_slab_layer(image, world, frame, arc_angles, elev_km)
    _draw_surface_overlays(draw, frame, arc_angles, elev_km, fault_samples)

    nearest_nodes = sampled.get("nearest_node", np.arange(len(volcano)))
    vent_samples = set(_vent_samples(volcano, nearest_nodes).tolist())
    vent_nodes = {int(nearest_nodes[i]) for i in vent_samples}
    first_x = frame.margin_x
    end_x = frame.width - frame.margin_x
    for i in sorted(vent_samples):
        sx = int(round(x_samples[i]))
        if first_x <= sx < end_x:
            _draw_volcano_cutaway(
                draw, frame, float(arc_angles[i]), float(elev_km[i]), float(hc_km[i]), bool(active_vent[i]),
            )
    for i in sorted({*marker_by_sample, *plume_by_sample}):
        sx = int(round(x_samples[i]))
        if first_x <= sx < end_x:
            plume_role = plume_by_sample.get(i)
            # Suppress the redundant surface tail ellipse across a displayed vent's
            # contiguous node run; keep the conduit, parcels, and head-glyph priority (#1316).
            if plume_role == "tail" and int(nearest_nodes[i]) in vent_nodes:
                plume_role = None
            _draw_sample_glyphs(
                draw, sx, float(surface_y[i]), marker_by_sample.get(i), plume_role, line,
            )

    _draw_horizons_and_ticks(draw, frame, draw_horizons=False)
    line_samples = np.linspace(0, len(sample_xyz) - 1, min(24, len(sample_xyz)), dtype=int)
    flow = mantle.world_flow_at(world, sample_xyz[line_samples])
    flow_along = np.sum(flow * tangent[line_samples], axis=1)
    upper_bottom = min(frame.depth_km, frame.transition_depth_km)
    # Use the same sea-level-relative base as _draw_mantle_shells / _draw_surface_columns.
    col_lith_base_km = hml_km - elev_km
    lithosphere_base_km = col_lith_base_km[line_samples]
    asthenosphere_thickness_km = np.maximum(upper_bottom - lithosphere_base_km, 0.0)
    flow_depth_km = lithosphere_base_km + asthenosphere_thickness_km * 0.5
    _draw_flow_arrows(
        image, frame, arc_angles, line_samples, flow_along, flow_depth_km, col_lith_base_km, asthenosphere_thickness_km,
    )

    image = image.resize((output_width, output_height), Image.Resampling.BOX)
    draw = ImageDraw.Draw(image)
    for label_text, lx, ly, color in text_labels:
        # Subtle backdrop keeps the two horizon labels legible over slabs and arc strokes.
        if "transition zone" in label_text or "CMB" in label_text:
            bbox = draw.textbbox((lx, ly), label_text)
            draw.rectangle((bbox[0] - 2, bbox[1] - 1, bbox[2] + 2, bbox[3] + 1), fill=BACKGROUND_COLOR)
        draw.text((lx, ly), label_text, fill=color)
    text_x = frame.margin_x // line
    draw.text((text_x, 8), f"Mantle cross-section · {round(frame.arc_length_km):,} km arc", fill=(235, 239, 246))
    # Use ASCII 'x' instead of '×': PIL's default bitmap font renders '×' as a missing-glyph box.
    draw.text(
        (text_x, 22),
        f"{round(frame.depth_km):,} km below sea level · vertical relief {frame.ve:.2g}x · geotherm illustrative",
        fill=(168, 180, 197),
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    # Climate colours depend on the moon-adjusted cycle, even at a fixed step (#1289).
    amplitude, period = planet.effective_wobble(world)
    mode_tag = str(getattr(world, "atmosphere_mode", "manual"))
    forcing_key = f"mode={mode_tag}:" + ":".join(
        float(getattr(world, name, default)).hex()
        for name, default in (
            ("solar_multiplier", 1.0),
            ("greenhouse_optical_depth", 0.62),
            ("star_temperature_k", 5772.0),
            ("atmosphere_pressure_bar", 1.01325),
            ("co2_ppm", 400.0),
            ("background_pressure_bar", 1.0128447),
            ("ground_albedo_short", 0.20),
            ("ground_albedo_long", 0.30),
            ("vegetation_albedo_short", 0.10),
            ("vegetation_albedo_long", 0.45),
            ("ocean_albedo_short", 0.07),
            ("ocean_albedo_long", 0.05),
            ("snow_albedo_short", 0.85),
            ("snow_albedo_long", 0.55),
            ("ice_albedo_short", 0.55),
            ("ice_albedo_long", 0.30),
            ("day_length_hours", 23.9345),
            ("year_length_earth_years", 1.0),
            ("eccentricity", 0.0),
            ("perihelion_longitude_deg", 282.9),
            ("axial_tilt_deg", 23.5),
        )
    )
    forcing_key += f":{amplitude.hex()}:{period.hex()}"
    tide = planet.tidal_diffusivity_m2_s(world)
    if tide > 0.0:  # appended only when active, so Earth revisions are unchanged (#1288)
        forcing_key += f":tide={tide.hex()}"
    revision = (
        f"{id(world):x}:{world.steps_taken}:{float(world.elapsed_years).hex()}:"
        f"{float(getattr(world, 'last_step_years', 0.0)).hex()}:{sea_level.hex()}:{forcing_key}"
    )
    metadata = {
        "world_revision": revision,
        "elapsed_years": float(world.elapsed_years),
        "plane_angle_deg": float(plane_angle_deg),
        "position_index": int(position_index),
        "arc_length_km": float(frame.arc_length_km),
        "section_depth_km": float(frame.depth_km),
        "vertical_exaggeration": float(frame.ve),
        "show_slabs": bool(show_slabs),
        "image_base64": base64.b64encode(buffer.getvalue()).decode("ascii"),
    }
    return metadata["image_base64"], metadata
