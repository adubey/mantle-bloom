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

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

from . import faults, geometry, mantle, orogeny, plates, plumes, slabs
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
MIN_DEPTH_KM = 350.0
MAX_DEPTH_KM = slabs.Z_CMB_M / 1000.0
TRANSITION_ZONE_DEPTH_KM = slabs.Z_660_M / 1000.0
MIN_ARC_LENGTH_KM = 3000.0
MAX_ARC_LENGTH_KM = 9000.0
CRUST_OCEANIC = (82, 103, 121)
MANTLE_LITHOSPHERE = (66, 90, 90)
ASTHENOSPHERE = (117, 108, 148)
LOWER_MANTLE_FILL = (92, 85, 124)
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


def section_geometry_params(depth_km: float) -> tuple[float, float, float, float]:
    """Return ``(clamped_depth_km, u, arc_length_km, ve)`` for a section depth.

    Raises ``ValueError`` for non-finite inputs so ``NaN``/``inf`` never slip past clamping.
    """
    value = float(depth_km)
    if not math.isfinite(value):
        raise ValueError("depth_km must be finite")
    clamped = min(max(value, MIN_DEPTH_KM), MAX_DEPTH_KM)
    if clamped == MIN_DEPTH_KM:
        u = 0.0
    elif clamped == MAX_DEPTH_KM:
        u = 1.0
    else:
        u = math.log(clamped / MIN_DEPTH_KM) / math.log(MAX_DEPTH_KM / MIN_DEPTH_KM)
    ve = 2.0 ** (1.0 - u)
    arc_length_km = MIN_ARC_LENGTH_KM + (MAX_ARC_LENGTH_KM - MIN_ARC_LENGTH_KM) * u
    return clamped, u, arc_length_km, ve


def _build_section_frame(
    plane_angle_deg: float,
    position_index: int,
    output_width: int,
    output_height: int,
    depth_km: float,
    line: int = SUPERSAMPLE,
) -> _SectionFrame:
    clamped_depth, u, arc_length_km, ve = section_geometry_params(depth_km)
    width, height = output_width * line, output_height * line
    plane = math.radians(plane_angle_deg)
    plane_axis = np.array([math.cos(plane), 0.0, math.sin(plane)], dtype=float)
    along_axis = np.array([0.0, 1.0, 0.0], dtype=float)
    plane_normal = np.cross(plane_axis, along_axis)
    center_angle = 2.0 * math.pi * position_index / ARC_POSITION_COUNT
    half_arc_angle = arc_length_km / (2.0 * PLANET_RADIUS_KM)

    margin_x = line * max(16, round(output_width * 0.025))
    margin_top = line * max(30, round(output_height * 0.075))
    margin_bottom = line * max(45, round(output_height * 0.11))
    surface_center_y = float(margin_top + line * round(output_height * 0.08))
    arc_width = max((width - 2 * margin_x) * (690.0 / 820.0), 1.0)
    # Two-axis viewport fit keeps both the arc chord and the curved deep floor inside the
    # plotting window (height binds on compact 320x180 thumbnails at 2,890 km).
    width_fit = arc_width / (2.0 * PLANET_RADIUS_KM * math.sin(half_arc_angle))
    available_height = max(float(height - margin_bottom) - surface_center_y, 1.0)
    depth_drop_km = ve * (PLANET_RADIUS_KM - (PLANET_RADIUS_KM - clamped_depth) * math.cos(half_arc_angle))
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
    )


def _project_arc_depth(
    frame: _SectionFrame,
    arc_angle: float | np.ndarray,
    depth_km: float | np.ndarray,
    elev_offset_km: float | np.ndarray = 0.0,
) -> tuple[float | np.ndarray, float | np.ndarray]:
    """Project spherical-polar ``(arc_angle, depth_km)`` along radii toward the planet center."""
    radius = PLANET_RADIUS_KM - depth_km + elev_offset_km
    x = frame.width / 2.0 + radius * np.sin(arc_angle) * frame.horizontal_scale
    y = (
        frame.surface_center_y
        + frame.ve * (PLANET_RADIUS_KM - radius * np.cos(arc_angle)) * frame.horizontal_scale
    )
    return x, y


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
            "moho_thermal_lag_c",
        )
    }
    plate_continental = np.concatenate(
        [np.full(plate.node_count(), plate.crust_type == "continental", dtype=bool) for plate in live_plates]
    )
    codes = fields["crust_type_code"]
    continental = np.where(codes == CRUST_TYPE_INHERIT, plate_continental, codes == CRUST_TYPE_CONTINENTAL)
    return xyz, fields, continental


def _great_circle_samples(
    plane_angle_deg: float, position_index: int, spacing_km: float,
    *, arc_length_km: float = ARC_LENGTH_KM,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    plane = np.radians(plane_angle_deg)
    center_angle = 2.0 * np.pi * position_index / ARC_POSITION_COUNT
    half_angle = arc_length_km / (2.0 * PLANET_RADIUS_KM)
    count = max(3, int(np.ceil(arc_length_km / max(spacing_km * 0.5, 1.0))) + 1)
    angles = np.linspace(center_angle - half_angle, center_angle + half_angle, count)
    plane_axis = np.array([np.cos(plane), 0.0, np.sin(plane)])
    along_axis = np.array([0.0, 1.0, 0.0])
    points = np.cos(angles)[:, None] * plane_axis + np.sin(angles)[:, None] * along_axis
    tangent = -np.sin(angles)[:, None] * plane_axis + np.cos(angles)[:, None] * along_axis
    distance_km = (angles - center_angle) * PLANET_RADIUS_KM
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
        climate_fields = climate.compute_climate_cached(world)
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
    except (AttributeError, ValueError):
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
    distance_km = np.arccos(dots[np.arange(len(live)), nearest]) * PLANET_RADIUS_KM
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
            along_km = np.arccos(np.clip(sample_xyz @ unit[rank], -1.0, 1.0)) * PLANET_RADIUS_KM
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
    reach = 2.0 * np.sin(corridor_km / (2.0 * PLANET_RADIUS_KM))
    chords, nearest = cKDTree(sample_xyz).query(origins, k=1, distance_upper_bound=reach)
    volumes = np.maximum(np.fromiter((parcel.volume_m3 for parcel in parcels), dtype=float, count=len(parcels)), 0.0)
    strengths = np.clip(volumes / max(float(volumes.max(initial=0.0)), 1.0), 0.0, 1.0)
    return [(int(nearest[k]), float(strengths[k])) for k in np.flatnonzero(np.isfinite(chords))]


def _boundary_sample_indices(world, sample_xyz: np.ndarray, node_xyz: np.ndarray) -> np.ndarray:
    world_plates = getattr(world, "plates", ())
    active_plates = [plate for plate in world_plates if plate.node_count()]
    if not active_plates:
        return np.zeros(0, dtype=int)
    plate_ids = np.concatenate([
        np.full(plate.node_count(), plate.plate_id, dtype=np.int64)
        for plate in active_plates
    ])
    _, nearest_nodes = plates.cached_node_position_tree(world, node_xyz).query(sample_xyz, k=1)
    sampled_plate_ids = plate_ids[nearest_nodes]
    return np.flatnonzero(sampled_plate_ids[1:] != sampled_plate_ids[:-1]) + 1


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
        close = np.flatnonzero(distances_to_arc <= max(spacing_km * 1.5 / PLANET_RADIUS_KM, 1e-6))
        samples.update(int(indices[index]) for index in close)
    return samples


def _vent_samples(volcano: np.ndarray, node_ids: np.ndarray) -> np.ndarray:
    """The middle sample of each run owned by a volcano node: one glyph per vent, even
    though the fine arc gives a node many samples (#702)."""
    run_edges = np.r_[0, np.flatnonzero(np.diff(node_ids)) + 1, len(node_ids)]
    middles = (run_edges[:-1] + run_edges[1:] - 1) // 2
    return middles[volcano[middles]]


def _draw_sample_glyphs(draw, x, top, parcel_strength, plume_role, vent_color, line) -> None:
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
    if vent_color is not None:
        triangle = ((x, top - 2 * line), (x - 3 * line, top - 8 * line), (x + 3 * line, top - 8 * line))
        draw.polygon(triangle, fill=vent_color, outline=(32, 29, 38))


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
    upper_bottom = min(frame.depth_km, TRANSITION_ZONE_DEPTH_KM)
    # Start the asthenosphere shell at the surface and let surface columns paint over it so
    # sharp lithosphere-thickness jumps never expose background slivers (#1275 review).
    surface_r = np.maximum(PLANET_RADIUS_KM + elev_km, PLANET_RADIUS_KM - upper_bottom)
    surface_depth = PLANET_RADIUS_KM - surface_r
    top_edge = _subdivided_edge(frame, arc_angles, surface_depth, np.zeros_like(surface_depth))
    upper_floor = _arc_curve_points(frame, upper_bottom)[::-1]
    if len(top_edge) + len(upper_floor) >= 3:
        draw.polygon(top_edge + upper_floor, fill=ASTHENOSPHERE)
    if frame.depth_km > TRANSITION_ZONE_DEPTH_KM:
        lm_top = _arc_curve_points(frame, TRANSITION_ZONE_DEPTH_KM)
        lm_bot = _arc_curve_points(frame, frame.depth_km)[::-1]
        draw.polygon(lm_top + lm_bot, fill=LOWER_MANTLE_FILL)


def _draw_column_layers(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    a0: float,
    a1: float,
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
) -> None:
    line = frame.line
    if seabed < sea_level:
        deep = float(np.clip((sea_level - seabed) / 6000.0, 0.0, 1.0))
        water_color = _mix(SEA_LEVEL_COLOR, (8, 24, 54), deep * 0.82)
        draw.polygon(_radial_band_polygon(frame, a0, a1, 0.0, 0.0, 0.0, elev_off), fill=water_color)
    elif glacier_km > 0.0:
        draw.polygon(_radial_band_polygon(frame, a0, a1, 0.0, 0.0, elev_off + glacier_km, elev_off), fill=(224, 237, 242))
    # Cap crust/lithosphere depth against the section floor so extreme thickness stays in-wedge.
    max_z = max(frame.depth_km + elev_off, 0.0)
    hcm_c = min(hcm, max_z)
    hml_c = min(hml, max_z)
    if hcm_c > 0.0:
        draw.polygon(_radial_band_polygon(frame, a0, a1, 0.0, hcm_c, elev_off, elev_off), fill=base_color)
        lower_start = hcm_c * 0.5
        if hcm_c > lower_start:
            tint = float(np.clip((mid_t - 250.0) / 700.0, 0.0, 1.0) * 0.16)
            draw.polygon(
                _radial_band_polygon(frame, a0, a1, lower_start, hcm_c, elev_off, elev_off),
                fill=_mix(base_color, (224, 93, 51), tint),
            )
        moho_tint = float(np.clip((moho_t - 250.0) / 700.0, 0.0, 1.0) * 0.2)
        moho_km = min(hcm_c, max(line / max(frame.vertical_scale, 1e-6), 0.5))
        draw.polygon(
            _radial_band_polygon(frame, a0, a1, max(0.0, hcm_c - 2.0 * moho_km), max(0.0, hcm_c - moho_km), elev_off, elev_off),
            fill=_mix(base_color, (245, 152, 77), moho_tint),
        )
    if hml_c > hcm_c:
        draw.polygon(_radial_band_polygon(frame, a0, a1, hcm_c, hml_c, elev_off, elev_off), fill=MANTLE_LITHOSPHERE)
    if is_melt_eligible and draw_hatch and hcm_c > 0.0:
        hatch_top = max(hcm_c - 8.0, 0.0)
        a_mid = 0.5 * (a0 + a1)
        x0, y0 = _project_arc_depth(frame, a_mid, hatch_top, elev_off)
        x1, y1 = _project_arc_depth(frame, a_mid, hcm_c, elev_off)
        draw.line((x0, y0, x1, y1), fill=(255, 210, 120), width=line)
    if plume_role in ("head", "head_footprint"):
        head_km = 4.0 * line / max(frame.vertical_scale, 1e-6)
        draw.polygon(
            _radial_band_polygon(frame, a0, a1, 0.0, 0.0, elev_off + head_km, elev_off),
            fill=PLUME_HEAD_FILL,
        )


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
) -> None:
    edges = _sample_angle_edges(arc_angles, frame)
    hatch_stride = 7 * frame.line
    last_hatch_x = -hatch_stride
    for i in range(len(arc_angles)):
        a0, a1 = float(edges[i]), float(edges[i + 1])
        if a1 <= a0:
            continue
        seabed = float(elev[i])
        elev_off = (seabed - sea_level) / 1000.0
        base_color = tuple(np.clip(land_colors[i], 0, 255).astype(int)) if continental[i] else CRUST_OCEANIC
        if seabed >= sea_level:
            before, after = max(i - 1, 0), min(i + 1, len(elev) - 1)
            slope = abs(float(elev[after] - elev[before])) / max(abs(float(distances[after] - distances[before])) * 1000.0, 1.0)
            base_color = _mix(base_color, (212, 216, 200) if slope > 0.08 else (22, 30, 28), 0.14)
        mid_x, _ = _project_arc_depth(frame, 0.5 * (a0 + a1), 0.0, elev_off)
        draw_hatch = (mid_x - last_hatch_x) >= hatch_stride
        if draw_hatch and melt_eligible[i]:
            last_hatch_x = mid_x
        _draw_column_layers(
            draw, frame, a0, a1, elev_off, seabed, sea_level,
            float(glacier_km[i]), float(hc_km[i]), float(hc_km[i] + hm_km[i]),
            base_color, float(mid_crust_temp[i]), float(moho_temp[i]),
            bool(melt_eligible[i]), draw_hatch, plume_by_sample.get(i),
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
    half_angle = PLUME_TAIL_CONDUIT_RADIUS_KM / PLANET_RADIUS_KM
    rim_angle = frame.line / max(PLANET_RADIUS_KM * frame.horizontal_scale, 1e-6)
    steps = max(8, int(math.ceil(2.0 * half_angle * PLANET_RADIUS_KM * frame.horizontal_scale / max(frame.line, 1))))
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
            offset_km = abs(s_mid - center) * PLANET_RADIUS_KM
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


def _draw_surface_overlays(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    hml_km: np.ndarray,
    elev_km: np.ndarray,
    boundary_samples: set[int],
    fault_samples: set[int],
) -> None:
    line = frame.line
    for i in sorted(boundary_samples):
        if 0 <= i < len(arc_angles):
            a = float(arc_angles[i])
            elev_off = float(elev_km[i])
            max_z = max(frame.depth_km + elev_off, 0.0)
            x0, y0 = _project_arc_depth(frame, a, 0.0, elev_off)
            x1, y1 = _project_arc_depth(frame, a, min(float(hml_km[i]), max_z), elev_off)
            draw.line((x0, y0, x1, y1), fill=(88, 190, 255), width=2 * line)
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


def _depth_tick_candidates(depth_km: float) -> list[int]:
    if depth_km <= 400.0:
        return [100, 200, 300, 350]
    if depth_km <= 900.0:
        step = 200
    elif depth_km <= 1800.0:
        step = 400
    else:
        step = 500
    return list(range(step, int(math.floor(depth_km)) + 1, step))


def _draw_horizons_and_ticks(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
) -> list[tuple[str, int, int, tuple[int, int, int]]]:
    """Draw 660 km / 2,890 km CMB horizons and dynamic ticks, returning collision-free labels."""
    line = frame.line
    center_x = frame.width // 2
    show_660 = frame.depth_km >= TRANSITION_ZONE_DEPTH_KM
    show_cmb = frame.u == 1.0
    horizon_depths: list[float] = []
    labels: list[tuple[str, int, int, tuple[int, int, int]]] = []
    placed_y: list[int] = []

    if show_660:
        _draw_dashed_arc(draw, frame, TRANSITION_ZONE_DEPTH_KM, HORIZON_660_COLOR, line)
        horizon_depths.append(TRANSITION_ZONE_DEPTH_KM)
        _, y660 = _project_arc_depth(frame, 0.0, TRANSITION_ZONE_DEPTH_KM)
        y_out = int(round(y660 / line))
        labels.append(("660 km transition zone", frame.output_width // 2 + 8, y_out - 6, HORIZON_660_COLOR))
        placed_y.append(y_out)
    if show_cmb:
        cmb_pts = _arc_curve_points(frame, MAX_DEPTH_KM)
        draw.line(cmb_pts, fill=HORIZON_CMB_COLOR, width=2 * line)
        horizon_depths.append(MAX_DEPTH_KM)
        _, y_cmb = _project_arc_depth(frame, 0.0, MAX_DEPTH_KM)
        y_out = int(round(y_cmb / line))
        labels.append(("2,890 km CMB", frame.output_width // 2 + 8, y_out - 6, HORIZON_CMB_COLOR))
        placed_y.append(y_out)

    for tick in _depth_tick_candidates(frame.depth_km):
        if any(abs(tick - hz) < HORIZON_OMIT_BAND_KM for hz in horizon_depths):
            continue
        _, y = _project_arc_depth(frame, 0.0, float(tick))
        y_out = int(round(y / line))
        if any(abs(y_out - py) < MIN_LABEL_GAP_PX for py in placed_y):
            continue
        draw.line((center_x - 5 * line, y, center_x + 5 * line, y), fill=(230, 231, 239), width=line)
        labels.append((f"{tick:,} km", frame.output_width // 2 + 8, y_out - 6, (222, 225, 235)))
        placed_y.append(y_out)
    return labels


def _inverse_project_arc_depth(frame: _SectionFrame, x: float, y: float) -> tuple[float, float]:
    """Invert ``_project_arc_depth`` to ``(arc_angle_rad, depth_km)`` relative to sea level."""
    hs = max(frame.horizontal_scale, 1e-12)
    rs = (x - frame.width / 2.0) / hs
    rc = PLANET_RADIUS_KM - (y - frame.surface_center_y) / max(frame.ve * hs, 1e-12)
    return math.atan2(rs, rc), PLANET_RADIUS_KM - math.hypot(rs, rc)


def _draw_flow_arrows(
    draw: ImageDraw.ImageDraw,
    frame: _SectionFrame,
    arc_angles: np.ndarray,
    line_samples: np.ndarray,
    flow_along: np.ndarray,
    depth_km: np.ndarray,
    lith_base_km: np.ndarray,
    asthenosphere_km: np.ndarray,
) -> None:
    line = frame.line
    upper_bottom = min(frame.depth_km, TRANSITION_ZONE_DEPTH_KM)
    flow_max = max(float(np.max(np.abs(flow_along), initial=0.0)), 1e-15)
    for j, value, depth, lith_base, asthenosphere in zip(
        line_samples, flow_along, depth_km, lith_base_km, asthenosphere_km,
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
        # Skip glyphs whose shaft or head would spill outside the visible upper-mantle wedge
        # (e.g., arc endpoints at 320x180 and 2,890 km depth; #1275 review).
        inside = True
        for vx, vy in ((x, y), (end_x, end_y), p1, p2):
            v_alpha, v_depth = _inverse_project_arc_depth(frame, vx, vy)
            if (
                abs(v_alpha) > frame.half_arc_angle
                or v_depth < lith_base
                or v_depth > upper_bottom
            ):
                inside = False
                break
        if not inside:
            continue
        draw.line((x, y, end_x, end_y), fill=(71, 236, 210), width=2 * line)
        draw.polygon(((end_x, end_y), p1, p2), fill=(71, 236, 210))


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
    frame = _build_section_frame(plane_angle_deg, position_index, output_width, output_height, depth_km, line)
    spacing_km = line_spacing_rad(world.node_density) * PLANET_RADIUS_KM
    sample_xyz, tangent, distances = _great_circle_samples(
        plane_angle_deg,
        position_index,
        2.0 * frame.arc_length_km / (frame.width * SAMPLES_PER_COLUMN),
        arc_length_km=frame.arc_length_km,
    )
    sampled, continental, node_xyz = _sample_fields(world, sample_xyz)
    boundary_samples = (
        set(_boundary_sample_indices(world, sample_xyz, node_xyz).tolist()) if show_boundaries else set()
    )
    elev = sampled["elevation"].astype(float)
    hc = np.maximum(sampled["crustal_thickness_m"].astype(float), 0.0)
    hm = np.maximum(sampled["mantle_lithosphere_thickness_m"].astype(float), 0.0)
    glacier = np.maximum(sampled["glacier_depth"].astype(float), 0.0)
    lag = sampled["moho_thermal_lag_c"].astype(float)
    volcano = sampled["is_volcano"].astype(bool)
    active_vent = volcano & (sampled["volcano_active_years_remaining"] > 0.0)
    sea_level = float(world.sea_level_m)
    elev_km = (elev - sea_level) / 1000.0
    hc_km = hc / 1000.0
    hm_km = hm / 1000.0
    hml_km = hc_km + hm_km
    glacier_km = glacier / 1000.0
    land_colors = _biome_colors(world, sample_xyz, elev)
    moho_temp = orogeny.moho_temperature_c(hc, hm, lag)
    mid_crust_temp = _geotherm_temperature(hc, hm, lag, hc * 0.5)

    arc_angles = distances / PLANET_RADIUS_KM
    x_samples, surface_y = _project_arc_depth(frame, arc_angles, 0.0, elev_km)

    image = Image.new("RGB", (frame.width, frame.height), BACKGROUND_COLOR)
    draw = ImageDraw.Draw(image)
    marker_by_sample = dict(_parcel_markers(world, sample_xyz, spacing_km))
    plume_by_sample = _merge_plume_markers(world, sample_xyz, spacing_km) if show_plumes else {}
    fault_samples = _fault_sample_set(world, sample_xyz, spacing_km) if show_faults else set()
    melt_eligible = continental & (moho_temp >= orogeny.MELT_ONSET_MOHO_C)

    # Z-order: 1) background, 2) mantle shells, 3) surface columns, 4) plume conduits,
    # 5-6) slabs (Milestone 2), 7) overlays/glyphs/horizons/ticks/flow, 8) downsample + text.
    _draw_mantle_shells(draw, frame, arc_angles, elev_km)
    _draw_surface_columns(
        draw, frame, arc_angles, distances, elev, sea_level,
        hc_km, hm_km, glacier_km, land_colors, continental,
        mid_crust_temp, moho_temp, melt_eligible, plume_by_sample,
    )
    tail_samples = [i for i, role in plume_by_sample.items() if role == "tail"]
    _draw_plume_conduits(draw, frame, arc_angles, tail_samples, hml_km, elev_km)
    _draw_surface_overlays(draw, frame, arc_angles, hml_km, elev_km, boundary_samples, fault_samples)

    vent_samples = set(_vent_samples(volcano, sampled.get("nearest_node", np.arange(len(volcano)))).tolist())
    first_x = frame.margin_x
    end_x = frame.width - frame.margin_x
    for i in sorted({*marker_by_sample, *plume_by_sample, *vent_samples}):
        sx = int(round(x_samples[i]))
        if first_x <= sx < end_x:
            vent_color = None
            if i in vent_samples:
                vent_color = (237, 126, 60) if active_vent[i] else (183, 190, 193)
            _draw_sample_glyphs(
                draw, sx, float(surface_y[i]), marker_by_sample.get(i), plume_by_sample.get(i), vent_color, line,
            )

    text_labels = _draw_horizons_and_ticks(draw, frame)
    line_samples = np.linspace(0, len(sample_xyz) - 1, min(24, len(sample_xyz)), dtype=int)
    flow = mantle.world_flow_at(world, sample_xyz[line_samples])
    flow_along = np.sum(flow * tangent[line_samples], axis=1)
    upper_bottom = min(frame.depth_km, TRANSITION_ZONE_DEPTH_KM)
    # Use the same sea-level-relative base as _draw_mantle_shells / _draw_surface_columns.
    lithosphere_base_km = hml_km[line_samples] - elev_km[line_samples]
    asthenosphere_thickness_km = np.maximum(upper_bottom - lithosphere_base_km, 0.0)
    flow_depth_km = lithosphere_base_km + asthenosphere_thickness_km * 0.5
    _draw_flow_arrows(
        draw, frame, arc_angles, line_samples, flow_along, flow_depth_km, lithosphere_base_km, asthenosphere_thickness_km,
    )

    image = image.resize((output_width, output_height), Image.Resampling.BOX)
    draw = ImageDraw.Draw(image)
    for label_text, lx, ly, color in text_labels:
        draw.text((lx, ly), label_text, fill=color)
    text_x = frame.margin_x // line
    draw.text((text_x, 8), f"Mantle cross-section · {round(frame.arc_length_km):,} km arc", fill=(235, 239, 246))
    draw.text(
        (text_x, 22),
        f"{round(frame.depth_km):,} km below sea level · vertical relief {frame.ve:.2g}× · geotherm illustrative",
        fill=(168, 180, 197),
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    revision = f"{id(world):x}:{world.steps_taken}:{float(world.elapsed_years).hex()}:{sea_level.hex()}:{float(world.solar_multiplier).hex()}"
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
