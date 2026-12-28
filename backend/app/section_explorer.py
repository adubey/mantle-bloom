"""Read-only local cuts and matching locator maps for the mantle explorer (#1318).

A cut starts at a feature or a chosen point. Positive x runs towards B,
z is km below sea level.
"""
from __future__ import annotations

import base64
import copy
from dataclasses import dataclass, replace
import io
import math
from typing import Literal

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree

from . import cross_section as cs, faults, geometry, planet, plates, plumes, render_image, slabs
from .lesson_melting_sections import bearing_deg, lower_face, unit_tangent

Category = Literal["auto", "slab", "volcano", "plume", "boundary", "fault"]
# These are display neighbourhoods, never a classification of a vent's origin.
VENT_CELL_KM = 150
CONTEXT_KM = 150
MAP_HALF_WIDTH = 420
MAP_HALF_HEIGHT = 280
STEP_KM = 5
DISTANCE = np.arange(-300., 301., STEP_KM)


@dataclass(frozen=True)
class Site:
    kind: str
    number: int
    center: np.ndarray
    right: np.ndarray
    trace: np.ndarray | None = None
    lower: int | None = None
    pair: tuple[int, int] | None = None
    slip: float = 0.
    footprint: float | None = None
    active: bool = False
    context: str | None = None
    dip: float | None = None
    length: float = 0.
    context_id: int | None = None
    strike_extent: tuple[np.ndarray, np.ndarray, float, float] | None = None


def _east(center):
    x, y, _ = center
    return np.array([-y, x, 0.]) / math.hypot(x, y) if x or y else np.array([0., 1., 0.])


def _front_site(front, by_id, spacing, radius):
    a, b = front.plate_ids
    if not math.isnan(front.inactive_since_years) or a not in by_id or b not in by_id:
        return None
    attached = front.attached_side
    lower = attached if attached in (a, b) else getattr(front.polarity, "lower_plate_id", None)
    # Closure rate can change class while a slab is still attached (#1318).
    if lower not in (a, b) or (attached not in (a, b) and front.boundary_class != "convergent"):
        lower = None
    # The trace builder needs a side to orient its bins. For unresolved, sliding
    # and spreading contacts orient A to B on a copy, without claiming polarity.
    first = lower if lower is not None else a
    info = cs._front_trace_world(replace(front, attached_side=first), by_id[a], by_id[b], spacing, radius)
    if info is None:
        return None
    trace, origin, normal, strike, low, high = info
    center = trace[len(trace) // 2]
    right = unit_tangent(center, normal)
    return Site(front.boundary_class, int(front.front_id), center, right, trace,
                None if lower is None else int(lower), (int(a), int(b)), length=front.length_m,
                strike_extent=(origin, strike, low, high))


def _plume_sites(world):
    # Same disjoint windows as cross_section._plume_markers. Keep the ID and
    # footprint for both maps instead of inferring a head from leftover volume.
    now = world.elapsed_years
    for plume in getattr(world, "mantle_plumes", ()) or ():
        if plume is None:
            continue
        radius = None
        if not plume.is_tail_only and plume.born_years <= now < plume.head_end_years:
            stage = "head"
            # The continental Gaussian has a different length scale from
            # the oceanic head. Never infer a legacy host from today's plate.
            host = getattr(plume, "oceanic_host", None)
            if host is not None:
                radius = plumes._stage_kernel(plume, stage, host)[0] / 1000
        elif plume.tail_flux_m3_per_yr > 0 and plume.tail_start_years <= now < plume.tail_end_years:
            stage = "tail"
        else:
            continue
        pos = np.asarray(plume.position, dtype=float)
        norm = np.linalg.norm(pos)
        if norm > 0:
            center = pos / norm
            yield Site(stage, int(plume.plume_id), center, _east(center), footprint=radius)


def _fault_sites(world, by_id):
    for fault in getattr(world, "faults", ()) or ():
        if not fault.active or fault.plate_id not in by_id or getattr(fault, "boundary", False):
            continue
        trace = getattr(fault, "world_polyline", None)
        if trace is None or not len(trace):
            trace = faults.fault_world_points(fault, by_id[fault.plate_id])
        if len(trace) < 2:
            continue
        center = trace[len(trace) // 2]
        normal = np.cross(trace[-1] - trace[0], center)
        norm = np.linalg.norm(normal)
        if norm > 1e-9:
            yield Site("fault", int(fault.fault_id), center, normal / norm, np.asarray(trace),
                       context=fault.kind, dip=float(fault.dip_deg),
                       length=float(np.arccos(np.clip(np.sum(trace[1:] * trace[:-1], axis=1), -1, 1)).sum())
                       * planet.radius_km(world) * 1000)


def _round_robin(groups):
    return [group[i] for i in range(max(map(len, groups), default=0)) for group in groups if i < len(group)]


def _setting_points(settings):
    # Long fronts have vents along their whole length, far from the middle
    # vertex that represents them in the boundary tour (#1318).
    traces = [s.trace if s.trace is not None else s.center[None, :] for s in settings]
    return np.concatenate(traces), np.repeat(np.arange(len(settings)), list(map(len, traces)))


def _vent_indices(xyz, visible, active, radius, settings):
    """One real flag per Cartesian cell, active first. Lead with one example
    near each setting so thousands of neighbouring vents don't bury rare ones."""
    candidates = np.flatnonzero(visible)
    if not len(candidates):
        return candidates
    candidates = candidates[np.argsort(~active[candidates], kind="stable")]
    cells = np.floor(xyz[candidates] * (radius / VENT_CELL_KM)).astype(int)
    _, indices = np.unique(cells, axis=0, return_index=True)
    selected = candidates[indices]
    if not settings:
        return selected
    tree = cKDTree(xyz[selected])
    points, owners = _setting_points(settings)
    dist, near = tree.query(points)
    lead = {}
    for i in np.argsort(dist, kind="stable"):
        if dist[i] * radius <= CONTEXT_KM:
            lead.setdefault(settings[owners[i]].kind, near[i])
    first = list(dict.fromkeys(lead[k] for k in ("convergent", "tail", "divergent") if k in lead))
    return selected[np.r_[np.array(first, dtype=int), np.delete(np.arange(len(selected)), first)]]


@dataclass
class Catalog:
    fronts: list[Site]
    sinking: list[Site]
    plumes: list[Site]
    faults: list[Site]
    vents: np.ndarray
    settings: list[Site]

    def choose(self, category, index, xyz, active, radius):
        groups = {"slab": self.sinking, "volcano": self.vents, "plume": self.plumes,
                  "boundary": self.fronts, "fault": self.faults}
        counts = {name: len(group) for name, group in groups.items()}
        if category == "auto":
            category = next((k for k, n in counts.items() if n), "slab")
        options = groups[category]
        if not len(options):
            return counts, category, 0, Site("free", 0, np.array([1., 0., 0.]), np.array([0., 1., 0.]))
        index %= len(options)
        if category != "volcano":
            return counts, category, index, options[index]
        node = int(options[index])
        center = xyz[node]
        right, context, context_id = _east(center), None, None
        if self.settings:
            points, owners = _setting_points(self.settings)
            distances = np.linalg.norm(points - center, axis=1)
            nearest = int(np.argmin(distances))
            if distances[nearest] * radius <= CONTEXT_KM:
                site = self.settings[owners[nearest]]
                context, context_id = site.kind, site.number
                right = unit_tangent(center, site.right)
        return counts, category, index, Site("volcano", node, center, right, active=bool(active[node]),
                                            context=context, context_id=context_id)


def _catalog(world, xyz, fields):
    radius = planet.radius_km(world)
    by_id = faults.plate_by_id(world)
    spacing = cs.line_spacing_rad(world.node_density)
    contacts = getattr(world, "contact_fronts", ()) or ()
    sites = [_front_site(f, by_id, spacing, radius) for f in contacts]
    sites = sorted((s for s in sites if s), key=lambda s: (-s.length, s.number))
    fronts = _round_robin([[s for s in sites if s.kind == kind]
                           for kind in ("divergent", "convergent", "transform")])
    ribbons = getattr(world, "slab_ribbons", None)
    ids = set()
    if ribbons is not None:
        valid = (ribbons.area_m2 > 0) & (ribbons.volume_m3 > 0) & (ribbons.down_dip_length_m > 0)
        ids = set(ribbons.front_id[valid])
    attached = {f.front_id for f in contacts if f.attached_side in f.plate_ids}
    sinking = [s for s in fronts if s.lower is not None and s.number in ids and s.number in attached]
    # Start with the clearest ocean–ocean examples for the melting lesson.
    sinking.sort(key=lambda s: (s.kind != "convergent", any(by_id[i].crust_type != "oceanic" for i in s.pair)))
    live = sorted(_plume_sites(world), key=lambda s: (s.kind != "tail", s.number))
    breaks = sorted(_fault_sites(world, by_id), key=lambda s: (-s.length, s.number))
    visible, active = plates.volcano_display_masks(
        fields["is_volcano"], fields.get("volcano_marker", False), fields["volcano_active_years_remaining"])
    settings = ([s for s in sinking if s.kind == "convergent"] +
                [s for s in live if s.kind == "tail"] + [s for s in fronts if s.kind == "divergent"])
    vents = _vent_indices(xyz, visible, active, radius, settings)
    return Catalog(fronts, sinking, live, breaks, vents, settings), active


def _cut(site, radius):
    # The legacy frame supplies the projection helpers with radius and units.
    # Its pixel fit, fixed plane and three-degree arc quantisation do not apply.
    frame = cs._build_section_frame(0, 0, 600, 300, 350, planet_radius_km=radius)
    return replace(frame, plane_axis=site.center, along_axis=site.right,
                   plane_normal=np.cross(site.center, site.right), half_arc_angle=300 / radius,
                   arc_length_km=600., depth_km=300., ve=1.)


def _trench_depths(world, frame, offsets, surface):
    """Sample off-screen trenches together, without clamping to A/B."""
    positions = np.asarray(offsets)
    heights = np.interp(positions, DISTANCE, surface)
    outside = np.abs(positions) > DISTANCE[-1]
    if outside.any():
        angle = positions[outside, None] / frame.planet_radius_km
        points = np.cos(angle) * frame.plane_axis + np.sin(angle) * frame.along_axis
        sample, _, _ = cs._sample_fields(world, points)
        heights[outside] = (world.sea_level_m - sample["elevation"]) / 1000
    return heights


def _incoming_crust(tree, fields, source, hit, radius):
    """Use only nearby lower-plate nodes, never a blend with upper crust (#1318)."""
    neighbours = np.asarray(tree.query_ball_point(hit, 150 / radius), dtype=int)
    local = neighbours[fields["plate_id"][neighbours] == source]
    if not len(local):
        return None
    return max(0., float(np.median(fields["crustal_thickness_m"][local])) / 1000)


def _strike_window(frame, front, hit, start, tangent):
    # A near-parallel cut can project the underside hundreds of kilometres
    # back past the trench. Limit the entire body at both ends of strike.
    # Bin centres omit the final half-bin. Use the bounds of the original
    # points and the front's physical length, in Overview's strike frame.
    origin, strike, low, high = front.strike_extent
    along = float(tangent @ strike)
    radius = frame.planet_radius_km
    at = float((hit - origin) @ strike)
    left = cs._exit_run_km(at, low, high, -along, radius)
    right = cs._exit_run_km(at, low, high, along, radius)
    return max(float(start - left), -300.), min(float(start + right), 300.)


def _slab_profile(world, frame, site, rows, start, direction, anchor, veneer, window):
    """Project a ribbon along the cut. The mantle inventory excludes arriving crust."""
    upper = next(p for p in world.plates if p.plate_id in site.pair and p.plate_id != site.lower)
    fallback = slabs.compute_dips_rad(upper.crust_type == "continental")[1]
    walk = slabs.walk_ribbon_geometry(rows, fallback_deep_rad=fallback,
                                      planet_radius_m=frame.planet_radius_km * 1000)
    walk = [s for s in walk if s.l_m > 0]
    if not walk:
        return None
    x = np.array([0., *(s.x_bot_m / 1000 for s in walk)]) / direction + start
    z = np.array([0., *(s.z_bot_m / 1000 for s in walk)]) + anchor
    # Average across the displayed incoming rows as in the lesson, rather than
    # projecting every change in mantle inventory as a break in the plate.
    thickness = [rows.volume_m3[s.row] / rows.area_m2[s.row] / 1000 for s in walk
                 if rows.area_m2[s.row] > 0 and s.z_top_m / 1000 + anchor < frame.depth_km]
    if not thickness or np.mean(thickness) <= 0:
        return None
    thick = float(np.mean(thickness)) + (veneer or 0.)
    # Mitre in the true dip plane. Stretching both faces into the section
    # preserves vertical thickness even for oblique cuts (#1318).
    bx, bz = lower_face((x - start) * direction, z, thick)
    bx = start + bx / direction
    if not _reaches_window(x, z, bx, bz, frame.depth_km, window):
        return None
    return {"source": site.lower, "front": site.number, "top": _pairs(x, z),
            "base": _pairs(bx, bz), "window": window, "incoming_crust_km": veneer,
            "crust_fraction": round((veneer or 0.) / thick, 4)}


def _reaches_window(x, z, bx, bz, depth, window):
    # Test the part of each face above the section floor, including the two
    # end caps. SVG then clips the retained polygons to the exact viewport.
    xs = np.r_[x, bx[::-1], x[0]]
    zs = np.r_[z, bz[::-1], z[0]]
    visible = list(xs[zs <= depth])
    for i in np.flatnonzero(np.diff(zs <= depth)):
        visible.append(xs[i] + (xs[i + 1] - xs[i]) * (depth - zs[i]) / (zs[i + 1] - zs[i]))
    return bool(visible) and max(visible) >= window[0] and min(visible) <= window[1]


def _pairs(x, y):
    return np.round(np.column_stack([x, y]), 3).tolist()


def _crossings(world, frame, catalog, surface, tree, fields):
    if not catalog.sinking:
        return []
    rows = cs._group_ribbons_by_front(world.slab_ribbons)
    crossings, offsets = [], []
    for front in catalog.sinking:
        hits = cs._intersect_trace_with_plane(front.trace, frame, 1e-9, max_reach_km=None)
        if not hits:
            continue
        # A hooked front may cross more than once. Keep one unambiguous local
        # representation, closest to the selected site's centre.
        hit = max(hits, key=lambda p: p @ frame.plane_axis)
        start, _, tangent = cs._project_world_to_section(frame, hit)
        direction = float(unit_tangent(hit, front.right) @ tangent)
        if abs(direction) <= cs.SLAB_STRIKE_PARALLEL_COS:
            continue
        # A normal cut has no strike displacement, even at a bent end bin.
        window = ((-300., 300.) if math.isclose(abs(direction), 1., abs_tol=1e-9)
                  else _strike_window(frame, front, hit, start, tangent))
        if window[0] >= window[1]:
            continue
        veneer = _incoming_crust(tree, fields, front.lower, hit, frame.planet_radius_km)
        crossings.append((front, start, direction, veneer, window))
        offsets.append(start)
    anchors = _trench_depths(world, frame, offsets, surface)
    result = []
    for (front, start, direction, veneer, window), anchor in zip(crossings, anchors, strict=True):
        profile = _slab_profile(world, frame, front, rows[front.number], start, direction, anchor, veneer, window)
        if profile:
            result.append(profile)
    return result


def _image(rgb):
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="JPEG", quality=87)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _terrain(world, frame):
    """Great-circle x, signed cross-track y. The map's centre row is the actual cut."""
    r = frame.planet_radius_km
    angles = np.arange(-MAP_HALF_WIDTH, MAP_HALF_WIDTH + 1, STEP_KM) / r
    across = np.arange(MAP_HALF_HEIGHT, -MAP_HALF_HEIGHT - 1, -STEP_KM) / r
    arc = np.cos(angles[:, None]) * frame.plane_axis + np.sin(angles[:, None]) * frame.along_axis
    grid = np.cos(across[:, None, None]) * arc + np.sin(across[:, None, None]) * frame.plane_normal
    sample, _, _ = cs._sample_fields(world, grid.reshape(-1, 3))
    elevation = sample["elevation"].reshape(len(across), -1) - world.sea_level_m
    rgb = render_image.elevation_colors(elevation)
    dy, dx = np.gradient(elevation)
    shade = 40 * np.tanh((dy + dx) / 100)
    terrain = np.clip(rgb.astype(float) + shade[:, :, None], 0, 255).astype(np.uint8)
    # Every fifth kilometre from -300 to +300, sharing the map's samples.
    mid = grid.shape[0] * grid.shape[1] // 2
    ix = slice(mid - len(DISTANCE) // 2, mid + len(DISTANCE) // 2 + 1)
    surface = -sample["elevation"][ix].astype(float) / 1000 + world.sea_level_m / 1000
    crust = surface + np.maximum(sample["crustal_thickness_m"][ix], 0.) / 1000
    base = crust + np.maximum(sample["mantle_lithosphere_thickness_m"][ix], 0.) / 1000
    return _image(terrain), surface, crust, base, sample["plate_id"][ix].tolist()


def _global_map(world, xyz, fields, outlines):
    lon, lat = np.meshgrid(np.linspace(-np.pi, np.pi, 400), np.linspace(np.pi/2, -np.pi/2, 200))
    pts = geometry.latlon_to_xyz(lat, lon)
    tree = plates.cached_node_position_tree(world, xyz)
    _, ids = tree.query(pts.reshape(-1, 3), k=1)
    ids = np.asarray(ids).reshape(lat.shape)
    rgb = render_image.elevation_colors(fields["elevation"][ids], world.sea_level_m)
    if outlines:
        owners = fields["plate_id"][ids]
        rgb[:, 1:][np.diff(owners, axis=1) != 0] = 225
        rgb[1:][np.diff(owners, axis=0) != 0] = 225
    return _image(rgb)


def _map_point(p):
    lat, lon = geometry.xyz_to_latlon(p)
    return [round(float(np.degrees(lon)), 8), round(float(np.degrees(lat)), 8)]


def _map_lines(frame, catalog, selected):
    local, global_lines = [], []
    all_lines = catalog.fronts + catalog.faults
    for site in all_lines:
        trace = site.trace
        x, y, _ = cs._project_world_to_section(frame, trace)
        near = (abs(x) < MAP_HALF_WIDTH + 100) & (abs(y) < MAP_HALF_HEIGHT + 100)
        if site is selected or (len(local) < 100 and near.any()):
            # Include adjacent vertices so lines reach the edge of the map.
            indices = np.flatnonzero(near)
            lo, hi = max(0, indices[0] - 1), indices[-1] + 2
            x, y = x[lo:hi], y[lo:hi]
            local.append({"kind": site.kind, "id": site.number, "points": _pairs(x, -y),
                          "selected": site is selected})
        if len(global_lines) < 400 or site is selected:
            lat, lon = geometry.xyz_to_latlon(trace[np.linspace(0, len(trace) - 1, min(20, len(trace)), dtype=int)])
            global_lines.append({"kind": site.kind, "points": _pairs(np.degrees(lon), np.degrees(lat))})
    return local, global_lines


def _supported_cut(site, radius, tree, owners, by_id):
    """Prefer a central vertex that actually separates the named plates (#1318)."""
    if site.pair is None:
        return site
    left, right = site.pair
    if site.lower == right:
        left, right = right, left
    trace = site.trace
    directions = np.array([unit_tangent(point, site.right) for point in trace])
    angles = np.array([-200., -100., 100., 200.]) / radius
    points = (trace[:, None, :] * np.cos(angles)[:, None] +
              directions[:, None, :] * np.sin(angles)[:, None])
    _, indices = tree.query(points.reshape(-1, 3))
    matches = owners[indices].reshape(-1, 4) == [left, left, right, right]
    # Favour both near sides over a good score on only the far samples.
    score = matches @ np.array([1, 3, 3, 1])
    best = min(np.flatnonzero(score == score.max()), key=lambda i: abs(i - len(trace) // 2))
    center, normal = trace[best], directions[best]
    relative = np.cross(by_id[left].omega - by_id[right].omega, center)
    slip = float(relative @ np.cross(center, normal)) * radius * 1e5
    return replace(site, center=center, right=normal, slip=slip)


def _profile(world, catalog, selected, xyz, fields):
    radius = planet.radius_km(world)
    tree = plates.cached_node_position_tree(world, xyz)
    site = _supported_cut(selected, radius, tree, fields["plate_id"], faults.plate_by_id(world))
    frame = _cut(site, radius)
    terrain, surface, crust, base, owners = _terrain(world, frame)
    local, lines = _map_lines(frame, catalog, selected)
    return {
        "position": _map_point(site.center), "radius_km": radius,
        "bearing": round(bearing_deg(site.center, site.right), 6) % 360,
        "kind": site.kind, "id": site.number, "lower": site.lower, "pair": site.pair,
        "slip": site.slip, "active": site.active, "context": site.context, "dip": site.dip,
        "context_id": site.context_id,
        "footprint_km": site.footprint,
        "surface": surface.round(3).tolist(), "crust": crust.round(3).tolist(), "base": base.round(3).tolist(),
        "owners": owners, "slabs": _crossings(world, frame, catalog, surface, tree, fields),
        "terrain": terrain, "local": local, "lines": lines,
        "world_map": _global_map(world, xyz, fields, not catalog.fronts),
        "plumes": [{"position": _map_point(s.center), "kind": s.kind, "id": s.number}
                   for i, s in enumerate(catalog.plumes) if i < 256 or s is site],
        "settings": [{"position": _map_point(s.center), "kind": s.kind}
                     for s in {s.kind: s for s in reversed(catalog.settings)}.values()],
    }


@dataclass
class _ReadOnlyPlate:
    """Avoid materialising unwritten sparse fields in the next save (#1318)."""

    plate: plates.Plate

    def __getattr__(self, name):
        return getattr(self.plate, name)

    def collect(self, name):
        storage = getattr(self.plate, "_fields", None)
        if storage is None or name in storage:
            return self.plate.collect(name)
        spec = self.plate.field_metadata()[name]
        return np.full(self.plate.node_count(), spec.default, dtype=spec.dtype)


def custom_site(lon: float, lat: float, bearing: float) -> Site:
    """A user-placed cut has no implied feature or plate motion (#1424)."""
    center = geometry.latlon_to_xyz(math.radians(lat), math.radians(lon))
    # Match bearing_deg’s reference meridian at a pole.
    east = _east(center) if abs(lat) < 90 else np.array([0., 1., 0.])
    angle = math.radians(bearing)
    right = math.cos(angle) * np.cross(center, east) + math.sin(angle) * east
    return Site("custom", -1, center, right)


def explore(world, category: Category, index: int, cut: Site | None = None):
    """Return one coherent snapshot, even for worlds without any classified features."""
    world = copy.copy(world)
    world.plates = [_ReadOnlyPlate(p) for p in world.plates]
    xyz, fields, _ = cs._world_surface(world)
    if not len(xyz):
        raise ValueError("world has no active surface nodes")
    catalog, active = _catalog(world, xyz, fields)
    counts, category, index, site = catalog.choose(category, index, xyz, active, planet.radius_km(world))
    return {"counts": counts, "category": category, "index": index, "elapsed_years": world.elapsed_years,
            **_profile(world, catalog, cut or site, xyz, fields)}
