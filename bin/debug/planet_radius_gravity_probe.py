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
from app import _generation_rust, lithosphere, planet, world as world_mod  # noqa: E402
from app.hydroclimate import climate, climate_wind, eustasy, hydrology, ice_sheet  # noqa: E402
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
    # Fixed-hypsometry liquid volume: same elevations/connectivity, areas scaled R².
    fixed_elevations = np.array([-4000.0, -1000.0, -100.0, 500.0, 2000.0])
    fixed_areas = np.full(5, 1.0e10)
    fixed_neighbor = np.array([[1, -1], [0, 2], [1, 3], [2, 4], [3, -1]], dtype=np.int64)
    fixed_seed = np.ones(5, dtype=bool)
    earth_fixed_volume = eustasy.total_water_volume_m3(fixed_elevations, fixed_areas, 0.0)
    double_fixed_volume = eustasy.total_water_volume_m3(fixed_elevations, 4.0 * fixed_areas, 0.0)
    earth_connected = eustasy.ocean_water_volume_m3(
        None, fixed_elevations, fixed_areas, 0.0,
        seed_is_ocean=fixed_seed, seed_neighbor_idx=fixed_neighbor,
    )
    double_connected = eustasy.ocean_water_volume_m3(
        None, fixed_elevations, 4.0 * fixed_areas, 0.0,
        seed_is_ocean=fixed_seed, seed_neighbor_idx=fixed_neighbor,
    )
    same_nodes = earth.plates[0].node_count() == double.plates[0].node_count()
    angular = math.radians(10.0)
    rows = {
        "area_ratio": double_area / earth_area,
        "fixed_volume_ratio": double_fixed_volume / earth_fixed_volume,
        "fixed_connected_volume_ratio": double_connected / earth_connected,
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
        "fixed_volume_scales_r_squared": abs(rows["fixed_volume_ratio"] - 4.0) < 1e-12,
        "fixed_connected_volume_scales_r_squared": abs(rows["fixed_connected_volume_ratio"] - 4.0) < 1e-12,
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


def _ice_parity_fixture() -> tuple[dict, float, float]:
    from scipy.spatial import cKDTree

    radius_scale = 2.0
    gravity_scale = 0.5
    radius_m = planet.EARTH_RADIUS_M * radius_scale
    gravity = planet.EARTH_GRAVITY_M_S2 * gravity_scale
    grid = np.arange(-2, 3, dtype=float) * 80_000.0
    x, y = (a.ravel() for a in np.meshgrid(grid, grid))
    points = np.stack([np.ones_like(x), x / radius_m, y / radius_m], axis=1)
    points /= np.linalg.norm(points, axis=1)[:, None]
    neighbor = cKDTree(points).query(points, hydrology.FLOW_NEIGHBOR_COUNT + 1)[1][:, 1:]
    n = len(points)
    elevation = 500.0 - 0.002 * np.hypot(x, y)
    climate = ice_sheet.SurfaceClimate(
        np.full(n, 500.0), np.full(n, -25.0), np.zeros(n), np.ones(n, dtype=bool),
    )
    return {
        "points": points, "neighbor": neighbor, "area": np.full(n, 6.4e9),
        "elevation": elevation, "sea_level": -10_000.0, "prev_depth": np.zeros(n),
        "climate": climate, "cover": np.zeros(n), "ocean": np.zeros(n, dtype=bool),
        "years": 2000.0,
    }, radius_m, gravity


def probe_parity(seed: int) -> dict:
    world = _world(seed, radius_scale=2.0, gravity_scale=0.5)
    fields = climate.compute_climate(world, *grid_dimensions(world.climate_density), skip_moisture=True)
    fields2 = climate.compute_climate(world, *grid_dimensions(world.climate_density), skip_moisture=True)
    # Rust/Python eustasy solve at non-Earth radius/gravity.
    elevations, areas = eustasy.hypsometry(world)
    hydro = world.hydrology_cache
    seed_ocean = hydro.is_ocean if hydro is not None else np.ones(len(elevations), dtype=bool)
    seed_neighbor = hydro.neighbor_idx if hydro is not None else np.zeros((len(elevations), 1), dtype=np.int64)
    target = eustasy.total_water_volume_m3(elevations, areas, 0.0)
    if target <= 0.0:
        target = float(np.sum(areas) * 100.0)
    old_rust = eustasy._glacier_rust.RUST_AVAILABLE
    try:
        eustasy._glacier_rust.RUST_AVAILABLE = True
        rust_level = eustasy._solve_sea_level_connected(
            world, elevations, areas, target, seed_is_ocean=seed_ocean, seed_neighbor_idx=seed_neighbor,
        )
        eustasy._glacier_rust.RUST_AVAILABLE = False
        py_level = eustasy._solve_sea_level_connected(
            world, elevations, areas, target, seed_is_ocean=seed_ocean, seed_neighbor_idx=seed_neighbor,
        )
    finally:
        eustasy._glacier_rust.RUST_AVAILABLE = old_rust
    eustasy_rel = abs(rust_level - py_level) / max(abs(py_level), 1e-12)
    # Rust/Python ice step at non-Earth radius and gravity.
    fixture, radius_m, gravity = _ice_parity_fixture()
    old_ice_rust = ice_sheet._glacier_rust.RUST_AVAILABLE
    n = len(fixture["points"])

    def _ice_step(use_rust: bool) -> np.ndarray:
        ice_sheet._glacier_rust.RUST_AVAILABLE = use_rust
        depth, _melt, _ = ice_sheet.step_ice(
            fixture["points"], fixture["neighbor"], fixture["area"], fixture["elevation"],
            np.zeros(n), fixture["sea_level"], fixture["prev_depth"],
            fixture["climate"], fixture["cover"], fixture["ocean"], fixture["years"], warn=False,
            planet_radius_m=radius_m, gravity_m_s2=gravity,
        )
        return depth

    try:
        rust_depth = _ice_step(True)
        py_depth = _ice_step(False)
    finally:
        ice_sheet._glacier_rust.RUST_AVAILABLE = old_ice_rust
    ice_rel = float(np.max(np.abs(rust_depth - py_depth)) / max(float(np.max(np.abs(py_depth))), 1e-12))
    # Rust/Python nearest-distance generation kernel at 2R.
    source = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    points = np.array([[1.0, 0.1, 0.0], [0.2, 1.0, 0.0]])
    rust_dist = _generation_rust.nearest_distance(source, points, planet_radius_km=2.0 * planet.EARTH_RADIUS_KM)[0]
    from scipy.spatial import cKDTree

    chord, _ = cKDTree(source).query(points)
    py_dist = 2.0 * np.arcsin(np.clip(chord / 2.0, 0.0, 1.0)) * 2.0 * planet.EARTH_RADIUS_KM
    gen_rel = float(np.max(np.abs(rust_dist - py_dist) / np.maximum(np.abs(py_dist), 1e-12)))
    checks = {
        "non_earth_climate_finite": bool(
            np.isfinite(fields.air_temperature_c).all() and np.isfinite(fields.wind_u).all()
        ),
        "non_earth_deterministic": bool(
            np.array_equal(fields.air_temperature_c, fields2.air_temperature_c)
            and np.array_equal(fields.wind_u, fields2.wind_u)
        ),
        "eustasy_rust_python_parity": eustasy_rel <= 1e-12,
        "ice_step_rust_python_parity": ice_rel <= 1e-12,
        "generation_rust_python_parity": gen_rel <= 1e-12,
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "values": {
            "eustasy_relative_difference": eustasy_rel,
            "ice_step_relative_difference": ice_rel,
            "generation_relative_difference": gen_rel,
        },
    }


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
