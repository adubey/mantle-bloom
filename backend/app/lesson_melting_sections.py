"""Choose the melting lesson's three places on a stepped world and extract their cross-sections (#1219).

Used only by `bin/debug/build_melting_lesson.py`; nothing that serves the lesson imports this. Each kind of
place has written rules, checked on the extracted section (not on raw nodes), so a site cannot pass selection
and then draw wrongly. The `check_*` functions are pure, so tests run them on hand-made sections.

Units and datum: `x` is horizontal distance along the section in km; every depth is km below the model's sea
level, positive downward. A trench section has `x = 0` at the trench with the upper plate at positive `x`.
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np

from . import contact_fronts, cross_section, geometry, lithosphere, plumes, slabs, sphere_projection

# The lesson's own numbers, served in the dataset's `guide` block so the gates and the page cannot disagree.
HOT_ROCK_DEPTH_KM = 80.0
RISE_START_DEPTH_KM = 180.0
TARGET_SLAB_DEPTH_KM = 100.0
MARKER_MAX_DEPTH_KM = 200.0

STEP_KM = 10.0
SEARCH_STEP_KM = 5.0
TRENCH_WINDOW_KM = (-200.0, 400.0)
OPEN_WINDOW_KM = (-300.0, 300.0)

MIN_COLUMN_KM = 15.0
RIDGE_MIN_LENGTH_KM = 500.0
RIDGE_OPENING_CM_PER_YR = (1.0, 20.0)
RIDGE_FLANK_KM = 200.0
RIDGE_MAX_AXIS_BASE_KM = 65.0
TRENCH_MIN_CLOSING_CM_PER_YR = 1.0
# Where only one plate may lie, on each side of the trench.
TRENCH_LOWER_BAND_KM = (-200.0, -60.0)
TRENCH_UPPER_BAND_KM = (60.0, 300.0)
GAP_ABOVE_HOT_ROCK_KM = 5.0
GAP_BELOW_HOT_ROCK_KM = 10.0
HOTSPOT_MIN_FRONT_KM = 700.0
HOTSPOT_PEAK_REACH_KM = 75.0
HOTSPOT_FLANK_KM = 250.0
HOTSPOT_MIN_RELIEF_KM = 0.5
HOTSPOT_MAX_CRUST_KM = 30.0
HOTSPOT_MAX_BASE_KM = 120.0
SLOW_PLATE_CM_PER_YR = 0.1
MAX_SITES_PER_KIND = 3

PICTURE_PROJECTION = "eckert4"
PICTURE_SIZE = (1200, 622)
DECIMALS = 4
MIN_SEGMENT_KM = 0.001


@dataclass(frozen=True)
class Profile:
    """One sampled section. Arrays are aligned with `distance_km`."""

    distance_km: np.ndarray
    surface_depth_km: np.ndarray
    crust_base_depth_km: np.ndarray
    plate_base_depth_km: np.ndarray
    continental: np.ndarray
    plate_id: np.ndarray
    covered: np.ndarray

    def at(self, name: str, x_km: float) -> float:
        return float(np.interp(x_km, self.distance_km, getattr(self, name)))

    def band(self, low_km: float, high_km: float) -> np.ndarray:
        return (self.distance_km >= low_km) & (self.distance_km <= high_km)


@dataclass(frozen=True)
class SlabPath:
    """The sinking plate's top surface, from the trench down."""

    distance_km: np.ndarray
    depth_km: np.ndarray
    thickness_km: float  # crust and mantle lid together
    segments: list  # `slabs.RibbonSegmentGeometry`, youngest first
    bend_km: float = slabs.Z_DIP_TRANSITION_M / 1000.0  # walk depth where the deep angle takes over

    def x_at_depth(self, depth_km: float) -> float | None:
        if not len(self.depth_km) or depth_km > self.depth_km[-1]:
            return None
        return float(np.interp(depth_km, self.depth_km, self.distance_km))

    def down_to(self, depth_km: float) -> tuple[np.ndarray, np.ndarray]:
        """The path's points down to `depth_km`, ending exactly there when the plate reaches it."""
        above = self.depth_km < depth_km
        x, depth = self.distance_km[above], self.depth_km[above]
        crossing = self.x_at_depth(depth_km)
        if crossing is not None:
            x, depth = np.append(x, crossing), np.append(depth, depth_km)
        if not len(x):
            return x, depth
        # Two points that would round to one give a segment with no direction: keep only the later one.
        apart = np.append(np.hypot(np.diff(x), np.diff(depth)) > MIN_SEGMENT_KM, True)
        return x[apart], depth[apart]


def lower_face(distance_km: np.ndarray, depth_km: np.ndarray, thickness_km: float) -> tuple[np.ndarray, np.ndarray]:
    """The sinking plate's underside: `thickness_km` from its top, measured across the plate (not straight down).
    At a bend the two segments' normals are mitred, so both keep that thickness."""
    step_x, step_z = np.diff(distance_km), np.diff(depth_km)
    length = np.hypot(step_x, step_z)
    normals = np.stack([-step_z / length, step_x / length], axis=1)
    before = np.concatenate([normals[:1], normals])
    after = np.concatenate([normals, normals[-1:]])
    mitre = (before + after) / (1.0 + np.sum(before * after, axis=1))[:, None]
    return distance_km + thickness_km * mitre[:, 0], depth_km + thickness_km * mitre[:, 1]


def radius_m(world) -> float:
    return float(getattr(world, "planet_radius_km", lithosphere.PLANET_RADIUS_M / 1000.0)) * 1000.0


def above_sea_m(world, elevation_m: np.ndarray) -> np.ndarray:
    """Height above the model's sea level, which drifts as a world is stepped (`eustasy`)."""
    return np.asarray(elevation_m, dtype=float) - float(getattr(world, "sea_level_m", 0.0))


def unit_tangent(point: np.ndarray, direction: np.ndarray) -> np.ndarray:
    tangent = np.asarray(direction, dtype=float) - float(np.dot(direction, point)) * np.asarray(point, dtype=float)
    norm = float(np.linalg.norm(tangent))
    if norm <= 1e-12:
        raise ValueError("direction has no horizontal part here")
    return tangent / norm


def advance(centre: np.ndarray, direction: np.ndarray, x_km: float, radius: float) -> tuple[np.ndarray, np.ndarray]:
    """The point `x_km` along the great circle from `centre` toward `direction`, and the direction there."""
    theta = x_km * 1000.0 / radius
    point = math.cos(theta) * centre + math.sin(theta) * direction
    return point, unit_tangent(point, -math.sin(theta) * centre + math.cos(theta) * direction)


def bearing_deg(point: np.ndarray, direction: np.ndarray) -> float:
    """Degrees clockwise from north of `direction` at `point`."""
    east, north = _east_north(point)
    return math.degrees(math.atan2(float(np.dot(direction, east)), float(np.dot(direction, north)))) % 360.0


def _east_north(point: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    east = np.cross(np.array([0.0, 0.0, 1.0]), point)
    norm = float(np.linalg.norm(east))
    east = east / norm if norm > 1e-12 else np.array([0.0, 1.0, 0.0])
    return east, np.cross(point, east)


def sample(world, centre: np.ndarray, direction: np.ndarray, window_km: tuple[float, float], step_km: float = STEP_KM) -> Profile:
    """Sample the model's columns every `step_km` along the section."""
    radius = radius_m(world)
    low, high = window_km
    x = np.linspace(low, high, int(round((high - low) / step_km)) + 1)
    points = np.stack([advance(centre, direction, float(v), radius)[0] for v in x])
    fields, continental, node_xyz = cross_section._sample_fields(world, points)
    nearest = fields["nearest_node"]
    owners = np.concatenate([np.full(p.node_count(), p.plate_id) for p in world.plates if p.node_count()])
    reach = cross_section.KERNEL_RADIUS_SPACINGS * cross_section.line_spacing_rad(world.node_density)
    apart = np.arccos(np.clip(np.sum(points * node_xyz[nearest], axis=1), -1.0, 1.0))
    height = above_sea_m(world, fields["elevation"]) / 1000.0
    crust = np.asarray(fields["crustal_thickness_m"], dtype=float) / 1000.0
    lid = np.asarray(fields["mantle_lithosphere_thickness_m"], dtype=float) / 1000.0
    return Profile(
        distance_km=x,
        surface_depth_km=-height,
        crust_base_depth_km=crust - height,
        plate_base_depth_km=crust + lid - height,
        continental=np.asarray(continental, dtype=bool),
        plate_id=owners[nearest],
        covered=apart <= reach,
    )


def ownership_change(profile: Profile, lower: int | None = None, upper: int | None = None) -> float | None:
    """Where the owning plate changes (from `lower` to `upper`, when given), nearest `x = 0`."""
    before, after = profile.plate_id[:-1], profile.plate_id[1:]
    changes = before != after
    if lower is not None:
        changes &= (before == lower) & (after == upper)
    middle = 0.5 * (profile.distance_km[:-1] + profile.distance_km[1:])
    found = middle[changes]
    return float(found[np.argmin(np.abs(found))]) if len(found) else None


def slab_path(rows, trench_depth_km: float, planet_radius_m: float = lithosphere.PLANET_RADIUS_M,
              crust_km: float = 0.0) -> SlabPath:
    """The plate's top surface below sea level. The walk measures from the trench floor, so its depth is added.
    A ribbon records only the mantle lid that went down, so the thickness adds the arriving plate's `crust_km`."""
    # Without the fallback a row with no stored deep angle would bend at the continental one.
    walk = [s for s in slabs.walk_ribbon_geometry(
        rows, fallback_deep_rad=slabs.compute_dips_rad(False)[1], planet_radius_m=planet_radius_m) if s.l_m > 0.0]
    if not walk:
        return SlabPath(np.zeros(0), np.zeros(0), 0.0, [])
    x = [0.0] + [s.x_bot_m / 1000.0 for s in walk]
    depth = [trench_depth_km] + [s.z_bot_m / 1000.0 + trench_depth_km for s in walk]
    thick = [
        float(rows.volume_m3[s.row]) / float(rows.area_m2[s.row]) / 1000.0
        for s in walk
        if float(rows.area_m2[s.row]) > 0.0 and s.z_top_m / 1000.0 + trench_depth_km < MARKER_MAX_DEPTH_KM
    ]
    bend = slabs.Z_DIP_TRANSITION_M / 1000.0 * planet_radius_m / lithosphere.PLANET_RADIUS_M
    return SlabPath(np.array(x), np.array(depth), float(np.mean(thick)) + crust_km if thick else 0.0, walk, bend)


# --- the site rules: each returns why a site fails, or None ---------------------------------------


def check_columns(profile: Profile) -> str | None:
    if not profile.covered.all():
        return "the section crosses a gap with no model columns"
    thickness = profile.plate_base_depth_km - profile.surface_depth_km
    if np.any(~profile.continental & (thickness < MIN_COLUMN_KM)):
        return f"an ocean column is thinner than {MIN_COLUMN_KM:g} km"
    return None


def check_ridge(profile: Profile, length_km: float, opening_cm_per_yr: float) -> str | None:
    if length_km < RIDGE_MIN_LENGTH_KM:
        return "ridge too short"
    low, high = RIDGE_OPENING_CM_PER_YR
    if not low <= opening_cm_per_yr <= high:
        return "opening speed out of range"
    if profile.continental.any():
        return "not ocean crust on both sides"
    thickness = profile.plate_base_depth_km - profile.surface_depth_km
    axis = float(np.interp(0.0, profile.distance_km, thickness))
    if any(float(np.interp(x, profile.distance_km, thickness)) <= axis for x in (-RIDGE_FLANK_KM, RIDGE_FLANK_KM)):
        return "the plate is not thicker away from the axis on both sides"
    if profile.at("plate_base_depth_km", 0.0) > RIDGE_MAX_AXIS_BASE_KM:
        return "the plate at the axis is too deep"
    return check_columns(profile)


def check_slab(slab: SlabPath) -> str | None:
    if slab.x_at_depth(MARKER_MAX_DEPTH_KM) is None:
        return f"the sinking plate does not reach {MARKER_MAX_DEPTH_KM:g} km"
    trench_depth = float(slab.depth_km[0])
    for segment in slab.segments:
        if segment.z_top_m / 1000.0 + trench_depth >= MARKER_MAX_DEPTH_KM:
            continue
        if segment.is_flat:
            return "the sinking plate has a flat stretch"
        steep = math.degrees(segment.dip_shallow_eff_rad)
        if segment.z_top_m / 1000.0 < slab.bend_km and abs(steep - slabs.DIP_SHALLOW_OCEANIC_DEG) > 0.01:
            return "the sinking plate is not at the ocean-floor angle"
    return None


def _distance_to_path(slab: SlabPath, x_km: float, depth_km: float) -> float:
    start = np.stack([slab.distance_km[:-1], slab.depth_km[:-1]], axis=1)
    step = np.stack([np.diff(slab.distance_km), np.diff(slab.depth_km)], axis=1)
    point = np.array([x_km, depth_km])
    along = np.clip(np.sum((point - start) * step, axis=1) / np.maximum(np.sum(step * step, axis=1), 1e-12), 0.0, 1.0)
    return float(np.min(np.linalg.norm(start + along[:, None] * step - point, axis=1)))


def check_gap(profile: Profile, slab: SlabPath) -> str | None:
    """The hot rock must lie in mantle: below the upper plate and above the sinking one."""
    x = slab.x_at_depth(TARGET_SLAB_DEPTH_KM)
    if x is None:
        return f"the sinking plate does not reach {TARGET_SLAB_DEPTH_KM:g} km"
    if HOT_ROCK_DEPTH_KM - profile.at("plate_base_depth_km", x) < GAP_ABOVE_HOT_ROCK_KM:
        return "no room for hot rock under the upper plate"
    # Across the plate, not straight down: the nearest point of a dipping plate is off to the side.
    if _distance_to_path(slab, x, HOT_ROCK_DEPTH_KM) < GAP_BELOW_HOT_ROCK_KM:
        return "the hot rock is too close to the sinking plate"
    return None


def check_trench(profile: Profile, slab: SlabPath, closing_cm_per_yr: float, lower: int, upper: int) -> str | None:
    if closing_cm_per_yr < TRENCH_MIN_CLOSING_CM_PER_YR:
        return "closing too slowly"
    if profile.continental.any():
        return "not ocean crust on both sides"
    if np.any(profile.plate_id[profile.band(*TRENCH_LOWER_BAND_KM)] != lower):
        return "another plate lies on the sinking side"
    if np.any(profile.plate_id[profile.band(*TRENCH_UPPER_BAND_KM)] != upper):
        return "another plate lies on the upper side"
    return check_columns(profile) or check_slab(slab) or check_gap(profile, slab)


def hotspot_peak_x(profile: Profile) -> float:
    near = np.flatnonzero(profile.band(-HOTSPOT_PEAK_REACH_KM, HOTSPOT_PEAK_REACH_KM))
    return float(profile.distance_km[near[np.argmin(profile.surface_depth_km[near])]])


def check_hotspot(profile: Profile, front_km: float) -> str | None:
    if front_km < HOTSPOT_MIN_FRONT_KM:
        return "too close to a plate boundary"
    near = profile.band(-HOTSPOT_PEAK_REACH_KM, HOTSPOT_PEAK_REACH_KM)
    if profile.continental[near].any():
        return "not on ocean crust"
    peak_x = hotspot_peak_x(profile)
    peak = profile.at("surface_depth_km", peak_x)
    if peak <= 0.0:
        return "the volcano breaks the sea surface"
    if any(profile.at("surface_depth_km", x) - peak < HOTSPOT_MIN_RELIEF_KM for x in (-HOTSPOT_FLANK_KM, HOTSPOT_FLANK_KM)):
        return "no volcano stands above the sea floor on both sides"
    if profile.at("crust_base_depth_km", peak_x) - peak > HOTSPOT_MAX_CRUST_KM:
        return "crust too thick"
    if profile.plate_base_depth_km[near].max() > HOTSPOT_MAX_BASE_KM:
        return "the plate is too deep for the rising rock to reach its melting depth"
    return check_columns(profile)


# --- finding sites on a world ---------------------------------------------------------------------


def closing_cm_per_yr(plate_a, plate_b, centre: np.ndarray, normal: np.ndarray, radius: float) -> float:
    """How fast side A approaches side B along `normal` (A to B); negative when they part."""
    return float(np.dot(np.cross(plate_a.omega - plate_b.omega, centre), normal)) * radius * 100.0


def _active_fronts(world, boundary_class: str):
    by_id = {plate.plate_id: plate for plate in world.plates}
    for front in getattr(world, "contact_fronts", ()) or ():
        if front.boundary_class == boundary_class and math.isnan(front.inactive_since_years):
            if all(pid in by_id for pid in front.plate_ids):
                yield front, by_id[front.plate_ids[0]], by_id[front.plate_ids[1]], by_id


def _rounded(values) -> list[float]:
    return [round(float(v), DECIMALS) for v in values]


def _site(kind: str, number: int, centre: np.ndarray, direction: np.ndarray, profile: Profile, gates: dict, **extra) -> dict:
    lat, lon = geometry.xyz_to_latlon(centre)
    return {
        "id": f"{kind}-{number}",
        "kind": kind,
        "source": "model",
        "guided": False,
        "lat_deg": round(float(np.degrees(lat)), DECIMALS),
        "lon_deg": round(float(np.degrees(lon)), DECIMALS),
        "bearing_deg": round(bearing_deg(centre, direction), DECIMALS),
        "button": button_position(centre),
        "profile": {
            "distance_km": _rounded(profile.distance_km),
            "surface_depth_km": _rounded(profile.surface_depth_km),
            "crust_base_depth_km": _rounded(profile.crust_base_depth_km),
            "plate_base_depth_km": _rounded(profile.plate_base_depth_km),
        },
        "gates": {key: round(float(value), DECIMALS) for key, value in gates.items()},
        **extra,
    }


def button_position(centre: np.ndarray) -> dict:
    """Where `centre` falls on the lesson's picture, in percent of its width and height."""
    width, height = PICTURE_SIZE
    padding = sphere_projection.PADDING_PX * width / sphere_projection.REFERENCE_WIDTH_PX
    pixels = sphere_projection._fit_and_project_sphere(
        np.asarray(centre, dtype=float)[None, :], PICTURE_PROJECTION, np.eye(3), width, height, padding)[0]
    return {"x_pct": round(float(pixels[0, 0]) * 100.0 / width, DECIMALS),
            "y_pct": round(float(pixels[0, 1]) * 100.0 / height, DECIMALS)}


def ridge_candidate(world, front, plate_a, plate_b) -> tuple[dict | None, str | None]:
    radius = radius_m(world)
    centre, _ = contact_fronts.front_world_midpoint_and_upper_normal(front, {plate_a.plate_id: plate_a, plate_b.plate_id: plate_b})
    # A ridge has no attached side, so no upper normal: cut along the front's own A-to-B normal.
    direction = unit_tangent(centre, front.normal)
    search = sample(world, centre, direction, OPEN_WINDOW_KM, SEARCH_STEP_KM)
    # A third plate near a junction must not stand in for this front, whose speed the page will quote.
    axis = ownership_change(search, plate_a.plate_id, plate_b.plate_id)
    if axis is None:
        return None, "the front's own two plates do not meet on the section"
    centre, direction = advance(centre, direction, axis, radius)
    profile = sample(world, centre, direction, OPEN_WINDOW_KM)
    opening = -closing_cm_per_yr(plate_a, plate_b, centre, direction, radius)
    reason = check_ridge(profile, front.length_m / 1000.0, opening)
    if reason:
        return None, reason
    gates = {"length_km": front.length_m / 1000.0, "axis_base_km": profile.at("plate_base_depth_km", 0.0)}
    return _site("ridge", front.front_id, centre, direction, profile, gates,
                 opening_cm_per_yr=round(opening, DECIMALS)), None


def trench_candidate(world, front, plate_a, plate_b, rows) -> tuple[dict | None, str | None]:
    radius = radius_m(world)
    by_id = {plate_a.plate_id: plate_a, plate_b.plate_id: plate_b}
    lower = front.attached_side
    upper = next(pid for pid in front.plate_ids if pid != lower)
    centre, normal = contact_fronts.front_world_midpoint_and_upper_normal(front, by_id)
    direction = unit_tangent(centre, normal)
    trench = ownership_change(sample(world, centre, direction, TRENCH_WINDOW_KM, SEARCH_STEP_KM), lower, upper)
    if trench is None:
        return None, "no trench on the section"
    centre, direction = advance(centre, direction, trench, radius)
    profile = sample(world, centre, direction, TRENCH_WINDOW_KM)
    arriving = TRENCH_LOWER_BAND_KM[1] - 40.0  # on the sinking plate, clear of the trench
    crust = profile.at("crust_base_depth_km", arriving) - profile.at("surface_depth_km", arriving)
    slab = slab_path(rows, profile.at("surface_depth_km", 0.0), radius, crust)
    closing = closing_cm_per_yr(by_id[lower], by_id[upper], centre, direction, radius)
    reason = check_trench(profile, slab, closing, lower, upper)
    if reason:
        return None, reason
    target = slab.x_at_depth(TARGET_SLAB_DEPTH_KM)
    gates = {
        "length_km": front.length_m / 1000.0,
        "upper_base_at_target_km": profile.at("plate_base_depth_km", target),
        "target_x_km": target,
    }
    drawn_x, drawn_depth = slab.down_to(MARKER_MAX_DEPTH_KM)
    return _site(
        "trench", front.front_id, centre, direction, profile, gates,
        closing_cm_per_yr=round(closing, DECIMALS),
        target_x_km=round(target, DECIMALS),
        marker_max_km=round(slab.x_at_depth(MARKER_MAX_DEPTH_KM), DECIMALS),
        slab={"distance_km": _rounded(drawn_x), "top_depth_km": _rounded(drawn_depth),
              "thickness_km": round(slab.thickness_km, DECIMALS)},
    ), None


def _host_plate(world, position: np.ndarray):
    host_id = plumes._center_host(world.plates, position)[1]
    return next((plate for plate in world.plates if plate.plate_id == host_id), None)


def hotspot_direction(world, position: np.ndarray) -> np.ndarray:
    """Across the host plate's motion, so the volcanic trail it leaves does not lie along the section."""
    host = _host_plate(world, position)
    velocity = np.cross(host.omega, position) * radius_m(world) * 100.0
    east, north = _east_north(position)
    if float(np.linalg.norm(velocity)) < SLOW_PLATE_CM_PER_YR:
        return east
    across = unit_tangent(position, np.cross(position, velocity))
    eastward = float(np.dot(across, east))
    if eastward < -1e-9 or (abs(eastward) <= 1e-9 and float(np.dot(across, north)) < 0.0):
        return -across
    return across


def nearest_front_km(world, position: np.ndarray) -> float:
    by_id = {plate.plate_id: plate for plate in world.plates}
    closest = -1.0
    # Retired fronts count too: the ground beside a recent suture is not quiet sea floor.
    for front in getattr(world, "contact_fronts", ()) or ():
        for pid, points in zip(front.plate_ids, (front.side_a_points, front.side_b_points)):
            if pid in by_id and len(points):
                closest = max(closest, float(np.max(geometry.to_world(by_id[pid].frame, points) @ position)))
    return math.acos(min(1.0, closest)) * radius_m(world) / 1000.0


def tail_is_live(plume, elapsed_years: float) -> bool:
    return plume.tail_flux_m3_per_yr > 0.0 and plume.tail_start_years <= elapsed_years < plume.tail_end_years


def hotspot_candidate(world, plume) -> tuple[dict | None, str | None]:
    position = np.asarray(plume.position, dtype=float)
    position = position / np.linalg.norm(position)
    if _host_plate(world, position) is None:
        return None, "no plate over the plume"
    direction = hotspot_direction(world, position)
    profile = sample(world, position, direction, OPEN_WINDOW_KM)
    front_km = nearest_front_km(world, position)
    reason = check_hotspot(profile, front_km)
    if reason:
        return None, reason
    peak_x = hotspot_peak_x(profile)
    gates = {
        "front_km": front_km,
        "peak_depth_km": profile.at("surface_depth_km", peak_x),
        "peak_base_km": profile.at("plate_base_depth_km", peak_x),
    }
    return _site("hotspot", plume.plume_id, position, direction, profile, gates,
                 lava_km3_per_yr=round(plume.tail_flux_m3_per_yr / 1e9, DECIMALS)), None


def candidates(world) -> dict[str, list[tuple[float, dict | None, str | None]]]:
    """Every place considered, by kind, with its ranking weight and why it failed."""
    out: dict[str, list] = {"ridge": [], "trench": [], "hotspot": []}
    for front, plate_a, plate_b, _ in _active_fronts(world, "divergent"):
        out["ridge"].append((front.length_m, *ridge_candidate(world, front, plate_a, plate_b)))
    ribbons = getattr(world, "slab_ribbons", None)
    by_front = cross_section._group_ribbons_by_front(ribbons) if ribbons is not None and len(ribbons) else {}
    for front, plate_a, plate_b, _ in _active_fronts(world, "convergent"):
        rows = by_front.get(int(front.front_id))
        if front.attached_side >= 0 and rows is not None:
            out["trench"].append((front.length_m, *trench_candidate(world, front, plate_a, plate_b, rows)))
    elapsed = float(getattr(world, "elapsed_years", 0.0))
    for plume in getattr(world, "mantle_plumes", ()) or ():
        if plume is not None and tail_is_live(plume, elapsed):
            out["hotspot"].append((plume.tail_flux_m3_per_yr, *hotspot_candidate(world, plume)))
    return out


def select_sites(found: dict) -> list[dict]:
    """Up to three per kind, strongest first; the first of each kind is the guided one."""
    sites: list[dict] = []
    for kind, considered in found.items():
        passed = sorted((c for c in considered if c[1] is not None), key=lambda c: (-c[0], c[1]["id"]))
        if not passed:
            reasons = sorted(c[2] for c in considered)
            summary = ", ".join(f"{reasons.count(r)} x {r}" for r in sorted(set(reasons))) or "none to consider"
            raise ValueError(f"no {kind} passes the site rules ({summary})")
        for rank, (_, site, _reason) in enumerate(passed[:MAX_SITES_PER_KIND]):
            sites.append({**site, "guided": rank == 0})
    return sites


def guide_block() -> dict:
    return {
        "source": "lesson",
        "hot_rock_depth_km": HOT_ROCK_DEPTH_KM,
        "rise_start_depth_km": RISE_START_DEPTH_KM,
        "target_slab_depth_km": TARGET_SLAB_DEPTH_KM,
        "marker_max_depth_km": MARKER_MAX_DEPTH_KM,
    }


# --- holding a rebuild to the planet the owner approved -------------------------------------------


def _section_moved(old: dict, new: dict) -> bool:
    return old.keys() != new.keys() or any(
        len(new[key]) != len(values) or np.max(np.abs(np.subtract(new[key], values))) > 1.0 for key, values in old.items())


def approval_record(seed: int, steps_myr: int, sites: list[dict]) -> dict:
    keys = ("id", "lat_deg", "lon_deg", "bearing_deg", "gates", "profile", "slab", "marker_max_km")
    return {"seed": seed, "steps_myr": steps_myr, "sites": [{k: site[k] for k in keys if k in site} for site in sites]}


def _slab_moved(old: dict, new: dict) -> bool:
    """Whether a trench's sinking plate or marker range changed by more than 1 km. The plates' depths are compared
    at the same distances, so a path merely cut into different segments does not count."""
    if ("slab" in old) != ("slab" in new):
        return True
    if "slab" not in old:
        return False
    a, b = old["slab"], new["slab"]
    reach = a["distance_km"][-1], b["distance_km"][-1]
    if (abs(reach[0] - reach[1]) > 1.0 or abs(a["thickness_km"] - b["thickness_km"]) > 1.0
            or abs(old["marker_max_km"] - new["marker_max_km"]) > 1.0):
        return True
    x = np.union1d(a["distance_km"], b["distance_km"])
    x = x[x <= min(reach)]
    depths = (np.interp(x, s["distance_km"], s["top_depth_km"]) for s in (a, b))
    return bool(np.max(np.abs(np.subtract(*depths))) > 1.0)


def approval_differences(approved: dict, record: dict, radius_km: float) -> list[str]:
    """How a rebuild differs from the approved sites: ids, seed and steps exactly; positions, gate values and every
    depth of the section the owner saw within 1 km; directions within 1 degree."""
    out = [f"{key}: approved {approved[key]}, built {record[key]}" for key in ("seed", "steps_myr") if approved[key] != record[key]]
    ids = [site["id"] for site in approved["sites"]], [site["id"] for site in record["sites"]]
    if ids[0] != ids[1]:
        return out + [f"sites: approved {ids[0]}, built {ids[1]}"]
    for old, new in zip(approved["sites"], record["sites"]):
        a, b = (geometry.latlon_to_xyz(math.radians(s["lat_deg"]), math.radians(s["lon_deg"])) for s in (old, new))
        if math.acos(float(np.clip(np.dot(a, b), -1.0, 1.0))) * radius_km > 1.0:
            out.append(f"{old['id']}: the section moved more than 1 km")
        if abs((new["bearing_deg"] - old["bearing_deg"] + 180.0) % 360.0 - 180.0) > 1.0:
            out.append(f"{old['id']}: the section turned more than 1 degree")
        if old["gates"].keys() != new["gates"].keys() or any(abs(new["gates"][k] - v) > 1.0 for k, v in old["gates"].items()):
            out.append(f"{old['id']}: a gate value moved by more than 1 km")
        if _section_moved(old["profile"], new["profile"]):
            out.append(f"{old['id']}: the section's shape moved by more than 1 km")
        if _slab_moved(old, new):
            out.append(f"{old['id']}: the sinking plate or its marker range moved by more than 1 km")
    return out
