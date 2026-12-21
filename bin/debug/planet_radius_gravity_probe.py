#!/usr/bin/env python3
"""RFC 0025 G6: radius/gravity geometry, cache, parity, cap and warning anchors.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_radius_gravity_probe.py \
        --out <scratch>/planet-g6.json [--seed 11]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from planet_gate_lib import commit, write_report  # noqa: E402
from app import lithosphere, planet, world as world_mod  # noqa: E402
from app.hydroclimate import climate, climate_wind, eustasy  # noqa: E402
from app.hydroclimate.climate_grid import grid_dimensions  # noqa: E402
from app import healpix_grid  # noqa: E402
from app import slabs, torque  # noqa: E402


def _world(seed: int, radius_scale: float = 1.0, gravity_scale: float = 1.0, **extra) -> world_mod.World:
    options = dict(
        seed=seed, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        cratons_first=False,
        planet_radius_km=planet.EARTH_RADIUS_KM * radius_scale,
        surface_gravity_m_s2=planet.EARTH_GRAVITY_M_S2 * gravity_scale,
    )
    options.update(extra)
    return world_mod.generate_world(**options)


def probe_geometry(seed: int) -> dict:
    earth = _world(seed)
    double = _world(seed, radius_scale=2.0)
    earth_area = float(earth.plates[0].node_areas_m2().sum())
    double_area = float(double.plates[0].node_areas_m2().sum())
    earth_volume = eustasy.water_volume_for_sea_level(earth, earth.sea_level_m)
    double_volume = eustasy.water_volume_for_sea_level(double, double.sea_level_m)
    same_nodes = earth.plates[0].node_count() == double.plates[0].node_count()
    angular = math.radians(10.0)
    rows = {
        "area_ratio": double_area / earth_area,
        "volume_ratio": double_volume / earth_volume if earth_volume else None,
        "node_count_earth": earth.plates[0].node_count(),
        "node_count_double": double.plates[0].node_count(),
        "angular_km_ratio": planet.radians_to_km(double, angular) / planet.radians_to_km(earth, angular),
        "relief_ring_rad_earth": planet.relief_ring_rad(earth),
        "relief_ring_rad_double": planet.relief_ring_rad(double),
        "cmb_earth_m": planet.interior_depth_m(earth, slabs.Z_CMB_M),
        "cmb_double_m": planet.interior_depth_m(double, slabs.Z_CMB_M),
        "radius_double_m": planet.radius_m(double),
    }
    checks = {
        "area_scales_r_squared": abs(rows["area_ratio"] - 4.0) < 1e-9,
        "volume_scales_r_squared": rows["volume_ratio"] is not None and abs(rows["volume_ratio"] - 4.0) < 1e-6,
        "node_count_constant": same_nodes,
        "angular_distance_linear_r": abs(rows["angular_km_ratio"] - 2.0) < 1e-12,
        "relief_ring_same_angular": rows["relief_ring_rad_earth"] == rows["relief_ring_rad_double"],
        "interior_depths_scale": abs(rows["cmb_double_m"] / rows["cmb_earth_m"] - 2.0) < 1e-12
        and rows["cmb_double_m"] < rows["radius_double_m"],
    }
    return {"checks": checks, "pass": all(checks.values()), "values": rows}


def probe_caches(seed: int) -> dict:
    nside = 16
    r1 = planet.EARTH_RADIUS_M
    r2 = 2.0 * r1
    g1 = healpix_grid.build(nside, planet_radius_m=r1)
    g2 = healpix_grid.build(nside, planet_radius_m=r2)
    g1_again = healpix_grid.build(nside, planet_radius_m=r1)
    w1 = climate_wind.cached_wind_grid(nside, r1)
    w2 = climate_wind.cached_wind_grid(nside, r2)
    w1_again = climate_wind.cached_wind_grid(nside, r1)
    geo1 = climate_wind.build_wind_geometry(nside, (18, 36), planet_radius_m=r1)
    geo2 = climate_wind.build_wind_geometry(nside, (18, 36), planet_radius_m=r2)
    geo1_again = climate_wind.build_wind_geometry(nside, (18, 36), planet_radius_m=r1)
    checks = {
        "healpix_radius_in_area": abs(g2.pixel_area_m2 / g1.pixel_area_m2 - 4.0) < 1e-12,
        "healpix_interleaved_repeatable": bool(
            np.array_equal(g1.world_xyz, g1_again.world_xyz)
            and g1.pixel_area_m2 == g1_again.pixel_area_m2
        ),
        "wind_cache_keyed_by_radius": w1.pixel_area_m2 != w2.pixel_area_m2
        and np.array_equal(w1.world_xyz, w1_again.world_xyz),
        "wind_geometry_keyed_by_radius": geo1.grid.planet_radius_m != geo2.grid.planet_radius_m
        and np.array_equal(geo1.relief_ring, geo1_again.relief_ring),
        "relief_ring_same_angular_footprint": bool(np.array_equal(geo1.relief_ring, geo2.relief_ring)),
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "values": {
            "pixel_area_ratio": g2.pixel_area_m2 / g1.pixel_area_m2,
            "neighbour_distance_ratio": float(g2.neighbour_distance_m[g2.neighbour_valid].mean() / g1.neighbour_distance_m[g1.neighbour_valid].mean()),
            "relief_ring_equal": bool(np.array_equal(geo1.relief_ring, geo2.relief_ring)),
        },
    }


def probe_gravity(seed: int) -> dict:
    earth = _world(seed)
    high = _world(seed, gravity_scale=2.0)
    low = _world(seed, gravity_scale=0.4)
    load = np.array([1.0e5, 2.0e5])
    hc = np.array([40_000.0, 50_000.0])
    hm = np.array([100_000.0, 120_000.0])
    craton = np.array([0.0, 0.5])
    earth_load = lithosphere.ice_load_pa(load, planet.gravity_m_s2(earth))
    high_load = lithosphere.ice_load_pa(load, planet.gravity_m_s2(high))
    earth_buoy = torque.column_buoyancy_pa(hc, hm, craton, planet.gravity_m_s2(earth))
    high_buoy = torque.column_buoyancy_pa(hc, hm, craton, planet.gravity_m_s2(high))
    earth_cap = lithosphere.max_crustal_thickness_m(planet.gravity_m_s2(earth))
    high_cap = lithosphere.max_crustal_thickness_m(planet.gravity_m_s2(high))
    low_cap = lithosphere.max_crustal_thickness_m(planet.gravity_m_s2(low))
    earth_ceiling = lithosphere.max_elevation_m(planet.gravity_m_s2(earth))
    low_ceiling = lithosphere.max_elevation_m(planet.gravity_m_s2(low))
    warning_world = type("W", (), {})()
    warning_world.planet_radius_km = 2.5 * planet.EARTH_RADIUS_KM
    warning_world.surface_gravity_m_s2 = 0.2 * planet.EARTH_GRAVITY_M_S2
    warning_world.day_length_hours = 4.0
    warning_world.atmosphere_pressure_bar = planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    warning_world.greenhouse_optical_depth = planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    warning_world.solar_multiplier = 1.0
    warning_world.star_temperature_k = planet.EARTH_SOLAR_TEMP_K
    warning_world.axial_tilt_deg = 23.5
    warning_world.obliquity_wobble_deg = 0.0
    warning_world.obliquity_wobble_period_years = planet.OBLIQUITY_WOBBLE_PERIOD_DEFAULT_YEARS
    warning_world.moon_count = 1
    warning_world.moon_size_earth_moons = 1.0
    warning_world.year_length_earth_years = 1.0
    warnings = planet.validity_warnings(warning_world)
    checks = {
        "ice_load_linear_in_g": np.allclose(high_load, 2.0 * earth_load, rtol=1e-12),
        "buoyancy_linear_in_g": np.allclose(high_buoy, 2.0 * earth_buoy, rtol=1e-12),
        "crust_cap_scales_clipped": (
            earth_cap == lithosphere.MAX_CRUSTAL_THICKNESS_M
            and abs(high_cap / earth_cap - 0.5) < 1e-12
            and abs(low_cap / earth_cap - 2.0) < 1e-12
        ),
        "airy_ceiling_follows_cap": low_ceiling > earth_ceiling,
        "min_elevation_fixed": lithosphere.MIN_ELEVATION_M == -11000.0,
        "warnings_density_and_breakup": any("density" in w for w in warnings)
        and any("breakup" in w for w in warnings),
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "warnings": warnings,
        "values": {
            "earth_cap_m": earth_cap,
            "high_cap_m": high_cap,
            "low_cap_m": low_cap,
            "earth_ceiling_m": earth_ceiling,
            "low_ceiling_m": low_ceiling,
            "high_gravity_m_s2": planet.gravity_m_s2(high),
            "bulk_density_earth_warning_world": planet.bulk_density_earth(warning_world),
        },
    }


def probe_parity(seed: int) -> dict:
    world = _world(seed, radius_scale=2.0, gravity_scale=0.5)
    fields = climate.compute_climate(world, *grid_dimensions(world.climate_density), skip_moisture=True)
    fields2 = climate.compute_climate(world, *grid_dimensions(world.climate_density), skip_moisture=True)
    checks = {
        "non_earth_climate_finite": bool(
            np.isfinite(fields.air_temperature_c).all() and np.isfinite(fields.wind_u).all()
        ),
        "non_earth_deterministic": bool(
            np.array_equal(fields.air_temperature_c, fields2.air_temperature_c)
            and np.array_equal(fields.wind_u, fields2.wind_u)
        ),
    }
    return {"checks": checks, "pass": all(checks.values())}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "rfc": "0025",
        "gate": "G6",
        "script": "bin/debug/planet_radius_gravity_probe.py",
        "commit": commit(),
        "seed": args.seed,
    }
    report["geometry"] = probe_geometry(args.seed)
    report["caches"] = probe_caches(args.seed)
    report["gravity"] = probe_gravity(args.seed)
    report["parity"] = probe_parity(args.seed)
    report["sections"] = {
        key: bool(report[key]["pass"]) for key in ("geometry", "caches", "gravity", "parity")
    }
    report["pass"] = all(report["sections"].values())
    write_report(args.out, report)
    print(json.dumps({"pass": report["pass"], "sections": report["sections"]}, indent=2))
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
