"""Production plate inspector payloads shared by routes and offline diagnostics."""

from __future__ import annotations

from . import compute_threads

import numpy as np

from . import geometry, mantle, plates
from .inspector_format import round_coords as _round_coords
from .world import World


def plate_overlaps(world: World) -> dict[int, list[dict]]:
    """For every plate, which other plates its territory currently overlaps and by how much
    (`fraction` = share of *this* plate's own nodes that sit on top of that other plate),
    plus `since_years` -- the earliest `world.elapsed_years` at which any of this plate's
    still-overlapping nodes first went over that partner (the `overlap_onset_years` field,
    stamped by merge_split.update_overlap_tracking; None if the save predates the field or the
    overlap only appeared this step). The node-cloud overlap itself is
    `plates.compute_node_overlap`, shared with that tracker so the two can't drift."""
    overlap = plates.compute_node_overlap(world.plates)
    active = [p for p in world.plates if p.node_count() > 0]
    result: dict[int, list[dict]] = {p.plate_id: [] for p in active}
    for src_plate in active:
        info = overlap.get(src_plate.plate_id)
        if info is None or not info["by_partner"]:
            continue
        count = src_plate.node_count()
        mask = info["overlap_mask"]
        onset = src_plate.collect("overlap_onset_years")
        # A per-node partner id isn't tracked, so `since_years` is the earliest non-zero
        # onset over *all* of this plate's overlapping nodes -- close enough for "how long
        # has this plate been stuck on top of something", which is what the number is for.
        overlapping_onsets = onset[mask & (onset > 0.0)]
        since = float(overlapping_onsets.min()) if len(overlapping_onsets) else None
        for partner_id, n in info["by_partner"].items():
            result[src_plate.plate_id].append(
                {
                    "plate_id": partner_id,
                    "fraction": round(n / count, 4),
                    "since_years": since,
                }
            )
    for plate_id in result:
        result[plate_id].sort(key=lambda entry: -entry["fraction"])
    return result


def plate_summary(
    plate: plates.Plate, world: World, overlaps: dict[int, list[dict]]
) -> dict:
    outline = plate.get_bounding_polygon()
    node_points, node_elevation = plate.all_points_and_elevation()
    ellipse = plates.plate_bounding_ellipse(
        node_points, planet_radius_km=float(getattr(world, "planet_radius_km", plates.PLANET_RADIUS_KM)),
    )
    omega = np.asarray(plate.omega, dtype=float)
    rate_rad = float(np.linalg.norm(omega))
    euler_pole = None
    if rate_rad > 0.0:
        pole_lat, pole_lon = geometry.xyz_to_latlon((omega / rate_rad)[None, :])
        euler_pole = {
            "lat_deg": round(float(np.degrees(pole_lat[0])), 2),
            "lon_deg": round(float(np.degrees(pole_lon[0])), 2),
        }
    submerged = (
        float(np.mean(node_elevation <= world.sea_level_m))
        if len(node_elevation)
        else 0.0
    )
    collisions = [
        {"plate_id": other, "years": years}
        for (a, b), years in world.collision_progress.items()
        for other in (
            (b,) if a == plate.plate_id else (a,) if b == plate.plate_id else ()
        )
    ]
    return {
        "plate_id": plate.plate_id,
        "crust_type": plate.crust_type,
        # Plate motion (torque.py's dynamic omega): surface speed at the planet's radius, the
        # Euler-rotation pole, and whether the plate is pinned at mantle.MAX_PLATE_RATE (a
        # long-run pathology when it's true for most plates -- see GitHub issue #119).
        "speed_cm_per_yr": round(
            mantle.rad_per_yr_to_cm_per_yr(rate_rad, float(getattr(world, "planet_radius_km", plates.PLANET_RADIUS_KM))), 3,
        ),
        "at_max_rate": bool(
            rate_rad >= mantle.rate_for_radius(
                mantle.MAX_PLATE_RATE, float(getattr(world, "planet_radius_km", plates.PLANET_RADIUS_KM)),
            ) - 1e-12
        ),
        "euler_pole": euler_pole,
        "age_years": plate.age_years,
        # Median height of the plate's own nodes and the share of them at/below sea level --
        # a continental plate reading mostly-submerged is a red flag for over-stretching.
        "median_elevation_m": round(float(np.median(node_elevation)), 1)
        if len(node_elevation)
        else None,
        "submerged_fraction": round(submerged, 3),
        # Other plates this plate's territory currently sits on top of (see _plate_overlaps),
        # and any sustained-collision timers involving it (merge_split.update_collision_progress).
        "overlaps": overlaps.get(plate.plate_id, []),
        "collisions": collisions,
        "num_points": plate.node_count(),
        "outline": _round_coords(outline),
        # Every node's own position (not just the outline loop) -- lets the client plot each
        # point individually (see docs/simulation-model/maps-and-inspectors.md), highlighted for
        # the selected plate and dimmed for every other one.
        "points": _round_coords(node_points),
        "bounding_ellipse": None
        if ellipse is None
        else {
            "center_xyz": _round_coords(ellipse.center_xyz),
            "diameter_a_km": ellipse.diameter_a_km,
            "diameter_b_km": ellipse.diameter_b_km,
            "outline": _round_coords(ellipse.outline_xyz),
        },
    }


@compute_threads.bounded
def plates_payload(world: World) -> dict:
    overlaps = plate_overlaps(world)
    return {
        "elapsed_years": world.elapsed_years,
        "plates": [plate_summary(p, world, overlaps) for p in world.plates],
    }
