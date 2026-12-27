"""Reversible live radius and gravity transitions for a World (RFC 0025 follow-up, #1291).

Keeping the transition logic in one dedicated module ensures direct API edits, queued
animation-time edits, and offline probes share the exact same validation, scaling and
rollback contract.
"""

from __future__ import annotations

from copy import deepcopy
from typing import TYPE_CHECKING, Any

import numpy as np

from . import lithosphere, planet

if TYPE_CHECKING:
    from .world import World

_WATER_VOLUME_FIELDS = (
    "ocean_water_volume_m3",
    "reference_water_volume_m3",
    "glacier_water_account_m3",
)
_AREA_CREDIT_FIELDS = ("craton_formation_credit_m2",)
_LEDGER_ATTR_NAMES = (
    "continental_ledger",
    "craton_ledger",
    "buoyant_ledger",
    "mobile_cover_ledger",
    "slab_ledger",
    "sediment_ledger",
)


def column_cap_violations(world: "World", new_gravity_m_s2: float) -> dict[str, Any]:
    """Count plate columns that exceed the crust or mantle cap at `new_gravity_m_s2` (#1291)."""
    hc_cap = lithosphere.max_crustal_thickness_m(new_gravity_m_s2)
    hm_cap = lithosphere.max_mantle_lithosphere_thickness_m(new_gravity_m_s2)
    hc_count = 0
    hm_count = 0
    max_hc = 0.0
    max_hm = 0.0
    for plate in getattr(world, "plates", ()) or ():
        for field, cap, is_hc in (("crustal_thickness", hc_cap, True), ("mantle_lithosphere_thickness", hm_cap, False)):
            try:
                vals = np.asarray(plate.collect(field), dtype=float)
            except Exception:
                continue
            if vals.size == 0:
                continue
            peak = float(np.nanmax(vals))
            if is_hc:
                max_hc = max(max_hc, peak)
                hc_count += int(np.count_nonzero(vals > hc_cap))
            else:
                max_hm = max(max_hm, peak)
                hm_count += int(np.count_nonzero(vals > hm_cap))
    return {
        "hc_count": hc_count,
        "hm_count": hm_count,
        "max_hc_m": max_hc,
        "max_hm_m": max_hm,
        "hc_cap_m": hc_cap,
        "hm_cap_m": hm_cap,
    }


def validate_geometry_transition(
    world: "World",
    *,
    planet_radius_km: float | None = None,
    surface_gravity_m_s2: float | None = None,
) -> tuple[float, float]:
    """Validate target radius/gravity and reject over-cap gravity increases (#1291)."""
    old_r = float(getattr(world, "planet_radius_km", planet.EARTH_RADIUS_KM))
    old_g = float(getattr(world, "surface_gravity_m_s2", planet.EARTH_GRAVITY_M_S2))
    new_r = old_r if planet_radius_km is None else float(planet_radius_km)
    new_g = old_g if surface_gravity_m_s2 is None else float(surface_gravity_m_s2)
    planet.validate_field("planet_radius_km", new_r)
    planet.validate_field("surface_gravity_m_s2", new_g)
    if new_g != old_g:
        violations = column_cap_violations(world, new_g)
        if violations["hc_count"] > 0 or violations["hm_count"] > 0:
            raise ValueError(
                f"Cannot set surface_gravity_m_s2={new_g:g}: "
                f"{violations['hc_count']} crust column(s) exceed cap {violations['hc_cap_m']:.0f} m "
                f"(max {violations['max_hc_m']:.0f} m) and "
                f"{violations['hm_count']} mantle column(s) exceed cap {violations['hm_cap_m']:.0f} m "
                f"(max {violations['max_hm_m']:.0f} m)."
            )
    return new_r, new_g


def _scale_ledger_in_place(obj: Any, factor: float) -> None:
    if not isinstance(obj, dict):
        return
    for key, val in obj.items():
        if isinstance(val, dict):
            _scale_ledger_in_place(val, factor)
        elif isinstance(val, (int, float)) and not isinstance(val, bool):
            if str(key).endswith(("_m3", "_m2")):
                obj[key] = float(val) * factor


def _capture_snapshot(world: "World") -> dict[str, Any]:
    plate_snaps = []
    for plate in getattr(world, "plates", ()) or ():
        fault_snaps = [
            (f, getattr(f, "birth_distance_from_boundary_km", None))
            for f in (getattr(plate, "faults", ()) or ())
            if hasattr(f, "birth_distance_from_boundary_km")
        ]
        plate_snaps.append({
            "plate": plate,
            "has_radius": hasattr(plate, "planet_radius_km"),
            "radius": getattr(plate, "planet_radius_km", None),
            "has_gravity": hasattr(plate, "surface_gravity_m_s2"),
            "gravity": getattr(plate, "surface_gravity_m_s2", None),
            "has_areas": hasattr(plate, "_node_areas_m2"),
            "areas": getattr(plate, "_node_areas_m2", None),
            "faults": fault_snaps,
        })
    return {
        "planet_radius_km": getattr(world, "planet_radius_km", planet.EARTH_RADIUS_KM),
        "surface_gravity_m_s2": getattr(world, "surface_gravity_m_s2", planet.EARTH_GRAVITY_M_S2),
        "scalars": {
            name: getattr(world, name, None)
            for name in (*_WATER_VOLUME_FIELDS, *_AREA_CREDIT_FIELDS)
            if hasattr(world, name)
        },
        "ledgers": {
            name: deepcopy(getattr(world, name))
            for name in _LEDGER_ATTR_NAMES
            if hasattr(world, name) and isinstance(getattr(world, name), dict)
        },
        "climate_cache": getattr(world, "climate_cache", None),
        "hydrology_cache": getattr(world, "hydrology_cache", None),
        "plates": plate_snaps,
    }


def _restore_snapshot(world: "World", snap: dict[str, Any]) -> None:
    world.planet_radius_km = snap["planet_radius_km"]
    world.surface_gravity_m_s2 = snap["surface_gravity_m_s2"]
    for name, val in snap["scalars"].items():
        setattr(world, name, val)
    for name, ledger in snap["ledgers"].items():
        setattr(world, name, ledger)
    world.climate_cache = snap["climate_cache"]
    world.hydrology_cache = snap["hydrology_cache"]
    for ps in snap["plates"]:
        plate = ps["plate"]
        if ps["has_radius"]:
            plate.planet_radius_km = ps["radius"]
        if ps["has_gravity"]:
            plate.surface_gravity_m_s2 = ps["gravity"]
        if ps["has_areas"]:
            plate._node_areas_m2 = ps["areas"]
        for fault, dist in ps["faults"]:
            fault.birth_distance_from_boundary_km = dist


def apply_geometry_transition(
    world: "World",
    *,
    planet_radius_km: float | None = None,
    surface_gravity_m_s2: float | None = None,
) -> dict[str, float]:
    """Rescale a World's radius and/or gravity in place with rollback on failure (#1291)."""
    old_r = float(getattr(world, "planet_radius_km", planet.EARTH_RADIUS_KM))
    old_g = float(getattr(world, "surface_gravity_m_s2", planet.EARTH_GRAVITY_M_S2))
    new_r, new_g = validate_geometry_transition(
        world, planet_radius_km=planet_radius_km, surface_gravity_m_s2=surface_gravity_m_s2,
    )
    if new_r == old_r and new_g == old_g:
        return {
            "radius_ratio": 1.0,
            "area_ratio": 1.0,
            "old_radius_km": old_r,
            "new_radius_km": new_r,
            "old_gravity_m_s2": old_g,
            "new_gravity_m_s2": new_g,
        }
    s = new_r / old_r
    a = s * s
    snap = _capture_snapshot(world)
    try:
        world.planet_radius_km = new_r
        world.surface_gravity_m_s2 = new_g
        if a != 1.0:
            for name in (*_WATER_VOLUME_FIELDS, *_AREA_CREDIT_FIELDS):
                val = getattr(world, name, None)
                if val is not None:
                    setattr(world, name, float(val) * a)
            for name in _LEDGER_ATTR_NAMES:
                ledger = getattr(world, name, None)
                if isinstance(ledger, dict):
                    _scale_ledger_in_place(ledger, a)
        for plate in getattr(world, "plates", ()) or ():
            if hasattr(plate, "planet_radius_km"):
                plate.planet_radius_km = new_r
            if hasattr(plate, "surface_gravity_m_s2"):
                plate.surface_gravity_m_s2 = new_g
            if hasattr(plate, "_node_areas_m2"):
                plate._node_areas_m2 = None
            if s != 1.0:
                for fault in getattr(plate, "faults", ()) or ():
                    dist = getattr(fault, "birth_distance_from_boundary_km", None)
                    if dist is not None:
                        fault.birth_distance_from_boundary_km = float(dist) * s
        # Derived climate/hydrology caches depend on physical radius and gravity.
        if hasattr(world, "climate_cache"):
            world.climate_cache = None
        if hasattr(world, "hydrology_cache"):
            world.hydrology_cache = None
            # Losing the connected ocean mask can change ice grounding even
            # on a gravity-only edit with unchanged positions and radius (#1374).
            world.node_hillshade_cache = None
    except Exception:
        _restore_snapshot(world, snap)
        raise
    return {
        "radius_ratio": s,
        "area_ratio": a,
        "old_radius_km": old_r,
        "new_radius_km": new_r,
        "old_gravity_m_s2": old_g,
        "new_gravity_m_s2": new_g,
    }
