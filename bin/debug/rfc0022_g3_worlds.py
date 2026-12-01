#!/usr/bin/env python3
"""Evaluate RFC 0022 G3 on generated, held-out worlds.

Usage:
  backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase tuning --seeds 910211954,507012855 --out analysis/issue1093/tuning.json
  backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase heldout --seeds <five-fresh-seeds> --params frozen.json --maps-dir maps --out heldout.json

The tuning phase and held-out phase are separate invocations. Freeze the candidate before
creating or passing held-out seeds. This is a static climate diagnostic: generated worlds
are not stepped. Density 1 solves at HEALPix nside 32; density 4 solves at nside 64 and
conservatively prolongs precipitation to nside 128, matching the accepted G2 MVP.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.spatial import cKDTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).parent))

from app import plates, world as world_module  # noqa: E402
from app.geometry import xyz_to_latlon  # noqa: E402
from app.healpix_faces import build_transport_faces  # noqa: E402
from app.healpix_grid import PLANET_RADIUS_M, build  # noqa: E402
from app.hydroclimate import climate, fluid_dynamics_healpix as fluid  # noqa: E402
from app.spatial_index import SpatialIndex  # noqa: E402
import mantle_bloom_rust as rust  # noqa: E402
from rfc0022_dual_transport import prepare as prepare_dual  # noqa: E402
from rfc0022_mvp import area_statistics  # noqa: E402
from rfc0022_runtime import (area_remap, geographic_basis, parent_transfer_residual,
                             prolong, remap_winds, saturation_column, water_budget)  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm_rates  # noqa: E402

SECONDS_PER_YEAR = 365.25 * 86400.0
RUNTIME_LIMIT_S = 0.29765
GAMMA_CONV = 0.5
GAMMA_SST = 0.25
CHI_REF_S = 1e-5
SST_REF_C = 5.0
M_CONV = 3.0
M_SST = 2.0
KNOWN_TUNING_SEEDS = frozenset((910211954, 507012855, 762517225))


def _zonal_mean(values, lat_deg, *, mask=None, weights=None):
    """Area-aware 5-degree latitude-band mean, interpolated back to cell centers."""
    bins = np.clip(np.floor((lat_deg + 90.0) / 5.0).astype(int), 0, 35)
    weights = np.ones(len(values)) if weights is None else weights
    select = np.ones(len(values), dtype=bool) if mask is None else mask
    sums = np.bincount(bins[select], weights=values[select] * weights[select], minlength=36)
    counts = np.bincount(bins[select], weights=weights[select], minlength=36)
    valid = counts > 0
    if not valid.any():
        return np.zeros_like(values)
    centers = -87.5 + 5.0 * np.arange(36)
    means = np.interp(centers, centers[valid], sums[valid] / counts[valid])
    return means[bins]


def _pixels_at_xyz(grid, xyz):
    lat, lon = xyz_to_latlon(xyz)
    return grid.ang2pix(lon, lat)


def _regional_relief(grid, terrain, basis):
    """Approximate the reference terrain with a 500 km ring and its center."""
    angle = 500_000 / PLANET_RADIUS_M
    offsets = np.arange(8) * (np.pi / 4)
    center = grid.world_xyz * np.cos(angle)
    ring = np.zeros_like(terrain)
    for azimuth in offsets:
        tangent = np.cos(azimuth) * basis[0] + np.sin(azimuth) * basis[1]
        ring += terrain[_pixels_at_xyz(grid, center + np.sin(angle) * tangent)]
    return np.maximum(0.5 * (terrain - ring / len(offsets)), 0.0)


def _wind_fields(hp, terrain, land, basis, ridge_height, declinations, axial_tilt_deg):
    """Use the accepted HEALPix drag kernel with world-derived thermal and relief fields."""
    z = hp.world_xyz[:, 2]
    lat = np.degrees(hp.lat_rad)
    east, north = basis
    rotation_c = np.sum(east * hp.east, axis=1)
    rotation_s = np.sum(north * hp.east, axis=1)
    insolation = climate.compute_heating_index(lat, axial_tilt_deg)
    land_temp = (climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insolation
                 - climate.LAPSE_RATE_C_PER_KM * np.clip(terrain, 0.0, None) / 1000.0)
    water_temp = climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * insolation
    surface_temp = np.where(land, land_temp, water_temp)
    relief = surface_temp - _zonal_mean(surface_temp, lat)
    cd = (0.4 / np.log(10.0 / np.where(land, 0.03, 0.0002))) ** 2
    eddy = (1.5 + 3.5 * np.exp(-0.5 * ((abs(lat) - 52.0) / 14.0) ** 2)
            + 4.0 * np.exp(-0.5 * ((abs(lat) - 85.0) / 13.0) ** 2))
    relief_x, relief_y = (np.ascontiguousarray(a) for a in fluid.gradient(terrain, hp))
    snapshots = []
    for dec in declinations:
        pressure = (101300.0
                    - 468.75 * np.exp(-0.5 * ((z - np.sin(0.25 * dec)) / 0.24) ** 2)
                    + 975.0 * (np.exp(-0.5 * ((z - np.sin(np.radians(30))) / 0.18) ** 2)
                               + np.exp(-0.5 * ((z + np.sin(np.radians(30))) / 0.18) ** 2))
                    - 656.25 * (np.exp(-0.5 * ((z - np.sin(np.radians(60))) / 0.12) ** 2)
                                + np.exp(-0.5 * ((z + np.sin(np.radians(60))) / 0.12) ** 2))
                    + 187.5 * (np.exp(-0.5 * ((z - np.sin(np.radians(88))) / 0.04) ** 2)
                               + np.exp(-0.5 * ((z + np.sin(np.radians(88))) / 0.04) ** 2))
                    - 70.0 * relief)
        px, py = (np.ascontiguousarray(a) for a in fluid.gradient(pressure, hp))
        kernel_inputs = [px, py, z, cd, rotation_c, rotation_s, eddy, ridge_height, relief_x, relief_y]
        kernel_inputs = [np.ascontiguousarray(a, dtype=np.float64) for a in kernel_inputs]
        u, v, eff, residual = rust.healpix_probe_balance(*kernel_inputs)
        snapshots.append((np.asarray(u), np.asarray(v), np.asarray(eff), float(residual)))
    return snapshots


class WorldExperiment:
    def __init__(self, world, density: int, *, params: dict):
        self.world = world
        self.params = params
        self.fine = build(32 if density == 1 else 128)
        self.coarse = self.fine if density == 1 else build(64)
        self.shape = climate.grid_dimensions(float(density))
        self.lat, self.lon, self.xyz = climate._build_grid(*self.shape)
        points, elevations, _ = plates.collect_all_points(world.plates)
        nearest = SpatialIndex(points)
        _, fine_idx = nearest.query(self.fine.world_xyz, workers=1)
        _, target_idx = nearest.query(self.xyz.reshape(-1, 3), workers=1)
        self.terrain = np.asarray(elevations[fine_idx], dtype=float)
        self.land = self.terrain > world.sea_level_m
        self.ocean = elevations[target_idx].reshape(self.shape) <= world.sea_level_m
        self.fine_basis = geographic_basis(self.fine.world_xyz, self.fine.lon_rad)
        self.coarse_basis = geographic_basis(self.coarse.world_xyz, self.coarse.lon_rad)
        self.ridge_height = _regional_relief(self.fine, self.terrain, self.fine_basis)
        self.target_basis = geographic_basis(self.xyz.reshape(-1, 3), np.tile(np.radians(self.lon), len(self.lat)))
        self.target_indices = _pixels_at_xyz(self.fine, self.xyz.reshape(-1, 3))
        self.mass_map, self.target_areas = area_remap(self.fine, self.shape, 16)
        self.sst_overlap = self.mass_map.T.tocsr()
        self.sst_weights = self.sst_overlap @ self.ocean.ravel().astype(float)
        self.sst_fallback = self._sst_fallback_indices()
        faces = build_transport_faces(self.coarse.nside)
        self.transport = prepare_dual(self.coarse, faces, *self.coarse_basis)
        self.coarse_terrain = self._restrict(self.terrain)
        self.coarse_ocean = self.coarse_terrain <= world.sea_level_m
        self.child_beta = self._terrain_beta(self.terrain)
        self.coarse_beta = self._terrain_beta(self.coarse_terrain)

    def _sst_fallback_indices(self):
        wet_indices = np.flatnonzero(self.ocean)
        empty = self.sst_weights == 0
        if wet_indices.size:
            wet_xyz = self.xyz.reshape(-1, 3)[wet_indices]
            _, nearest = cKDTree(wet_xyz).query(self.fine.world_xyz[empty], workers=1)
            return empty, wet_indices[nearest]
        return empty, self.target_indices[:0]

    def _project_sst(self, sst):
        # Normalize sampled wet overlaps by their coverage. A wet target with
        # no wet overlap borrows the closest ocean SST instead of an artificial 0 C.
        empty, fallback = self.sst_fallback
        projected = self.sst_overlap @ np.where(self.ocean, sst, 0.0).ravel()
        np.divide(projected, self.sst_weights, out=projected, where=~empty)
        if fallback.size:
            projected[empty] = sst.ravel()[fallback]
        return self._restrict(projected)

    def _restrict(self, values):
        if self.fine is self.coarse:
            return values
        return values.reshape(-1, 4, *values.shape[1:]).mean(axis=1)

    def _terrain_beta(self, terrain):
        p = self.params
        return np.maximum(p["beta_min"], p["beta0"] * np.exp(-np.maximum(terrain, 0.0) / p["h0_m"]))

    def _currents_and_sst(self, winds):
        wind_u, wind_v = remap_winds(winds, self.fine_basis, self.target_indices, self.target_basis, self.shape)
        insolation = climate.compute_heating_index(self.lat, self.world.axial_tilt_deg)
        baseline = climate.compute_ocean_temperature_baseline(insolation, *self.shape)
        currents = climate.compute_ocean_currents(
            wind_u, wind_v, self.ocean, self.lat, self.xyz, np.full(self.shape, 0.5),
        )
        sst = climate.advect_ocean_temperature(baseline, *currents, self.ocean, self.lat)
        return sst, sst - baseline

    def _solve_season(self, wind, dec, *, sst, marine_beta):
        hp, p = self.coarse, self.params
        u, v, speed, _ = wind
        if hp is not self.fine:
            fine_east, fine_north = self.fine_basis
            vectors = self._restrict(u[:, None] * fine_east + v[:, None] * fine_north)
            u, v = (np.einsum("ij,ij->i", vectors, axis) for axis in self.coarse_basis)
            speed = self._restrict(speed)
        u, v = u * p["c_adv"], v * p["c_adv"]
        divergence = fluid.divergence(u, v, hp)
        beta_conv = np.exp(np.clip(p["gamma_conv"] * divergence / CHI_REF_S, -np.log(M_CONV), np.log(M_CONV)))
        beta = self.coarse_beta * beta_conv * marine_beta
        if p["p2_gain"]:
            # Shift the tropical rain belt with the same declination as W1.
            lat = np.degrees(hp.lat_rad)
            beta *= np.exp(p["p2_gain"] * (
                np.exp(-0.5 * ((abs(lat) - 27.0) / 9.0) ** 2)
                - 0.8 * np.exp(-0.5 * ((lat - 0.25 * np.degrees(dec)) / 9.0) ** 2)
                - 0.5 * np.exp(-0.5 * ((abs(lat) - 50.0) / 12.0) ** 2)))
        beta = np.maximum(p["beta_min"], beta)
        saturation = saturation_column(sst + 8.0 * np.sin(dec) * hp.world_xyz[:, 2], p["hmix_m"])
        evap = np.where(self.coarse_ocean, p["ce"] * np.maximum(speed, 1.0) / p["hmix_m"], 0.0)
        diffusivity = p["d_bg"] + np.hypot(u, v) * p["ld_m"]
        return solve_lfpm_rates(
            hp.npix, self.transport.pairs, self.transport.rates(u, v, diffusivity), beta,
            p["tau_c_s"], p["tau_f_s"], coarse_start=False, evap_rate_s=evap, saturation_kg_m2=saturation,
        )

    def _map_rain(self, rain):
        return ((self.mass_map @ rain) / self.target_areas).reshape(self.shape) * SECONDS_PER_YEAR

    def run(self, declinations, pool, *, capture=False):
        t0 = time.perf_counter()
        winds = _wind_fields(self.fine, self.terrain, self.land, self.fine_basis, self.ridge_height,
                             declinations, self.world.axial_tilt_deg)
        sst, sst_departure = self._currents_and_sst(winds)
        coarse_sst = self._project_sst(sst)
        anomaly = coarse_sst - _zonal_mean(coarse_sst, np.degrees(self.coarse.lat_rad), mask=self.coarse_ocean)
        marine_beta = np.where(self.coarse_ocean, np.clip(
            np.exp(-self.params["gamma_sst"] * anomaly / SST_REF_C), 1.0 / M_SST, M_SST), 1.0)
        solve = partial(self._solve_season, sst=coarse_sst, marine_beta=marine_beta)
        answers = list(pool.map(solve, winds, declinations))
        native_rains = [a.water.effective_precipitation_kg_m2_s for a in answers]
        # The selected G2 path uses terrain-only child weights. Dynamic forcing
        # affects the parent solve and is not reconstructed at child resolution.
        fine_rains = ([prolong(rain, self.child_beta) for rain in native_rains]
                      if self.coarse is not self.fine else native_rains)
        mean_rain = np.mean(fine_rains, axis=0)
        rain_map = self._map_rain(mean_rain)
        elapsed = time.perf_counter() - t0
        if not capture:
            return elapsed

        budget = [_season_water_budget(dec, answer, self.coarse_ocean)
                  for dec, answer in zip(declinations, answers, strict=True)]
        parent_error = (max(map(parent_transfer_residual, native_rains, fine_rains))
                        if self.coarse is not self.fine else None)
        fine_mean = mean_rain.mean()
        remap_error = abs(rain_map.ravel() @ self.target_areas / SECONDS_PER_YEAR - fine_mean)
        result = {"seasonal": budget, "max_parent_transfer_residual": parent_error,
                  "annual_interface_residual": float(remap_error / max(fine_mean, 1e-30))}
        maps = np.asarray([rain_map, *(self._map_rain(fine_rains[i]) for i in (0, len(fine_rains) // 2))])
        comparison_maps = np.concatenate((maps, (maps[2] - maps[1])[None]))
        return result, comparison_maps, mean_rain, winds, sst_departure


def _season_water_budget(dec, answer, ocean):
    water = answer.water
    rain = water.effective_precipitation_kg_m2_s.sum()
    evap = water.evaporation_kg_m2_s.sum()
    return {"declination_rad": dec, **water_budget(answer),
            "residence_time_days": float((water.vapor_kg_m2.sum() + water.cloud_kg_m2.sum()) / rain / 86400) if rain else None,
            "ocean_evaporation_share": float(water.evaporation_kg_m2_s[ocean].sum() / evap) if evap else None,
            "ocean_precipitation_share": float(water.effective_precipitation_kg_m2_s[ocean].sum() / rain) if rain else None}


def _distance_to_mask(xyz, mask):
    if not mask.any():
        return np.full(mask.shape, np.inf)
    chord = cKDTree(xyz[mask]).query(xyz.reshape(-1, 3), workers=1)[0].reshape(mask.shape)
    return (2.0 * PLANET_RADIUS_M / 1000.0) * np.arcsin(np.clip(chord / 2.0, 0, 1))


def _ratio(a, b):
    return a / b if a is not None and b else None


def _region_metrics(exp, rainfall, sst_departure):
    ocean = exp.ocean
    land = ~ocean
    area = exp.target_areas.reshape(exp.shape)
    lat = abs(exp.lat[:, None])
    land_distance = _distance_to_mask(exp.xyz, land)
    ocean_distance = _distance_to_mask(exp.xyz, ocean)
    open_ocean = ocean & (land_distance > 500.0)
    coastal_ocean = ocean & (land_distance <= 500.0) & (lat >= 20.0) & (lat <= 60.0)
    masks = {
        "equatorial_ocean": open_ocean & (lat < 15.0),
        "subtropical_ocean": open_ocean & (lat >= 20.0) & (lat <= 35.0),
        "warm_coastal_sst_proxy": coastal_ocean & (sst_departure > 0.5),
        "cold_coastal_sst_proxy": coastal_ocean & (sst_departure < -0.5),
        "near_coast_land": land & (ocean_distance < 500.0),
        "deep_interior": land & (ocean_distance > 1500.0),
        "polar_land": land & (lat >= 60.0),
    }
    means = {name: float(np.average(rainfall[mask], weights=area[mask])) if mask.any() else None
             for name, mask in masks.items()}
    coast_bands = (0, 500, 1000, 1500, 2000, np.inf)
    coast_profile = []
    for low, high in zip(coast_bands[:-1], coast_bands[1:], strict=True):
        mask = land & (ocean_distance >= low) & (ocean_distance < high)
        coast_profile.append(float(np.average(rainfall[mask], weights=area[mask])) if mask.any() else None)
    return {
        "region_mean_mm_yr": means,
        "region_area_fraction": {name: float(area[mask].sum()) for name, mask in masks.items()},
        "equatorial_subtropical_ratio": _ratio(means["equatorial_ocean"], means["subtropical_ocean"]),
        "warm_cold_coastal_sst_proxy_ratio": _ratio(means["warm_coastal_sst_proxy"], means["cold_coastal_sst_proxy"]),
        "interior_coast_ratio": _ratio(means["deep_interior"], means["near_coast_land"]),
        "land_rain_by_coast_distance_mm_yr": coast_profile,
        "global_mean_mm_yr": float(np.sum(rainfall * area)),
        "global_min_mm_yr": float(rainfall.min()),
        "global_max_mm_yr": float(rainfall.max()),
        "area_fraction_over_6000_mm_yr": float(area[rainfall > 6000.0].sum()),
    }


def _transect_metrics(grid, terrain, land, tangent, rain):
    """Sample native annual rain along great circles through eligible ridge cells."""
    norms = np.linalg.norm(tangent, axis=1)
    direction = tangent / np.maximum(norms[:, None], 1e-9)

    def at_distance(distance_km):
        angle = distance_km * 1000.0 / PLANET_RADIUS_M
        return _pixels_at_xyz(grid, grid.world_xyz * np.cos(angle) + direction * np.sin(angle))

    eligible = (land & (terrain - terrain[at_distance(-350)] > 1000.0)
                & (terrain - terrain[at_distance(350)] > 200.0) & (norms > 1.0))
    count = int(eligible.sum())
    steps_km = (87.5, 175.0, 262.5)
    if not count:
        return {"eligible_transects": 0, "windward_wetter_fraction": None,
                "median_windward_minus_lee_mm_yr": None, "downwind_profile_mm_yr": []}
    upstream = np.asarray([rain[at_distance(-km)[eligible]] for km in steps_km])
    downstream = np.asarray([rain[at_distance(km)[eligible]] for km in steps_km])
    contrast = (upstream - downstream).mean(axis=0)
    return {
        "eligible_transects": count,
        "windward_wetter_fraction": float(np.mean(contrast > 0)),
        "median_windward_minus_lee_mm_yr": float(np.median(contrast)),
        "downwind_profile_mm_yr": downstream.mean(axis=1).tolist(),
    }


def _save_map(path: Path, title: str, rainfall: np.ndarray, land: np.ndarray):
    width, height = rainfall.shape[1], rainfall.shape[0]
    canvas = Image.new("RGB", (width, height + 28), "#fbfaf6")
    draw = ImageDraw.Draw(canvas)
    draw.text((4, 4), title, fill="#17253b", font=ImageFont.load_default())
    clipped = np.clip(rainfall / 6000.0, 0, 1)
    ramp = np.stack((245 - 200 * clipped, 247 - 150 * clipped, 238 - 80 * clipped), axis=-1).astype(np.uint8)
    ramp[~land] = np.clip(ramp[~land] * np.array([0.78, 0.91, 1.0]), 0, 255).astype(np.uint8)
    canvas.paste(Image.fromarray(ramp), (0, 28))
    canvas.resize((width * 2, (height + 28) * 2), Image.Resampling.NEAREST).save(path)


def _base_params():
    return {"tau_c_s": 1500.0, "tau_f_s": 1500.0, "beta0": 30.0, "h0_m": 2200.0,
            "beta_min": 1.0, "ld_m": 15000.0, "d_bg": 1e5, "hmix_m": 2000.0,
            "c_adv": 1.0, "gamma_conv": GAMMA_CONV, "gamma_sst": GAMMA_SST,
            "ce": 1.3e-3, "p2_gain": 0.0}


def _run_case(world, density, params, args, pool):
    experiment = WorldExperiment(world, density, params=params)
    tilt = np.radians(world.axial_tilt_deg)
    solstices = (-tilt, tilt)
    experiment.run(solstices, pool)
    times = [experiment.run(solstices, pool) for _ in range(args.timing_samples)]
    mvp, maps, native_rain, winds, departure = experiment.run(solstices, pool, capture=True)
    control, control_maps, *_ = experiment.run((-tilt, 0.0, tilt, 0.0), pool, capture=True)
    u, v = np.mean([snapshot[:2] for snapshot in winds], axis=0)
    east, north = experiment.fine_basis
    metrics = _region_metrics(experiment, maps[0], departure)
    metrics.update(_transect_metrics(experiment.fine, experiment.terrain, experiment.land,
                                    u[:, None] * east + v[:, None] * north, native_rain * SECONDS_PER_YEAR))
    if args.maps_dir:
        path = args.maps_dir / f"seed-{world.seed}-density-{density}.png"
        _save_map(path, f"Seed {world.seed} · density {density} · 0–6000+ mm/yr",
                  maps[0], ~experiment.ocean)
        mvp["map_file"] = path.name
    return {"seed": world.seed, "density": density, "generated_elapsed_years": world.elapsed_years,
            "plates": len(world.plates), "node_density": world.node_density, "metrics": metrics,
            "mvp": {**mvp, "runtime_samples_s": times, "runtime_median_s": statistics.median(times),
                    "runtime_max_s": max(times)},
            "four_seasons": control,
            "seasonal_control": area_statistics(maps, control_maps, experiment.target_areas)}


def _checks(cases):
    runs = [case[mode] for case in cases for mode in ("mvp", "four_seasons")]
    seasons = [season for run in runs for season in run["seasonal"]]
    return {
        "density4_diagnostic_runtime": all(
            case["mvp"]["runtime_max_s"] < RUNTIME_LIMIT_S for case in cases if case["density"] == 4),
        "water_ledger": all(
            max(s["ledger"], s["independent_ledger"]) < (1e-8 if s["tier"] == "S3" else 1e-10) for s in seasons),
        "positivity": all(min(s["min_vapor_kg_m2"], s["min_cloud_kg_m2"]) >= 0 for s in seasons),
        "rain_transfers": all(max(run["max_parent_transfer_residual"] or 0,
                                  run["annual_interface_residual"]) < 1e-12 for run in runs),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("tuning", "heldout"), required=True)
    parser.add_argument("--seeds", required=True, help="comma-separated world seeds")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--params", type=Path, help="candidate parameter JSON")
    parser.add_argument("--maps-dir", type=Path)
    parser.add_argument("--timing-samples", type=int, default=3)
    args = parser.parse_args()
    seeds = [int(value) for value in args.seeds.split(",") if value]
    if len(seeds) < (1 if args.phase == "tuning" else 5) or len(set(seeds)) != len(seeds):
        parser.error("tuning needs at least one unique seed; heldout needs at least five unique seeds")
    if args.timing_samples < 3:
        parser.error("use at least three timing samples")
    if args.phase == "heldout":
        if not args.params or not args.maps_dir:
            parser.error("heldout requires a frozen parameter file and a maps directory")
        if KNOWN_TUNING_SEEDS.intersection(seeds):
            parser.error("heldout cannot reuse known tuning seeds")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.maps_dir:
        args.maps_dir.mkdir(parents=True, exist_ok=True)
    load_before = os.getloadavg()
    params = _base_params()
    if args.params:
        overrides = json.loads(args.params.read_text())
        if set(overrides) - set(params):
            parser.error("parameter file contains unknown keys")
        if args.phase == "heldout" and set(overrides) != set(params):
            parser.error("heldout parameter file must explicitly set every candidate parameter")
        params.update(overrides)
    cases = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for seed in seeds:
            world = world_module.generate_world(
                seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in (1, 4):
                cases.append(_run_case(world, density, params, args, pool))
    output = {
        "phase": args.phase, "worlds": cases, "parameters": params, "runtime_limit_s": RUNTIME_LIMIT_S,
        "timing_warmups": 1, "timing_samples": args.timing_samples, "checks": _checks(cases),
        "host": {"platform": platform.platform(), "processor": platform.processor(),
                 "logical_cpus": os.cpu_count(), "load_before": load_before, "load_after": os.getloadavg(),
                 "blas_threads": os.getenv("OPENBLAS_NUM_THREADS"), "omp_threads": os.getenv("OMP_NUM_THREADS")},
    }
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    print(json.dumps(output["checks"], indent=2))


if __name__ == "__main__":
    main()
