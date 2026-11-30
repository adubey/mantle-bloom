#!/usr/bin/env python3
"""Evaluate RFC 0022 G3 on generated, held-out worlds.

Usage:
  backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase tuning --seeds 910211954,507012855 --out analysis/issue1093/tuning.json
  backend/.venv/bin/python bin/debug/rfc0022_g3_worlds.py --phase heldout --seeds 123,456,789,101112,131415 --out analysis/issue1093/heldout.json

The tuning phase and held-out phase are separate invocations. Freeze the candidate before
creating or passing held-out seeds. This is a static climate diagnostic: generated worlds
are not stepped. Density 1 solves at HEALPix nside 32; density 4 solves at nside 64 and
conservatively prolongs precipitation to nside 128, matching the accepted G2 MVP.
"""
from __future__ import annotations

import argparse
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
from rfc0022_runtime import (CARDINAL_SEASONS, SOLSTICES, area_remap, geographic_basis,
                             prolong, saturation_column, water_budget)  # noqa: E402
from app.hydroclimate.lfpm import solve_lfpm_rates  # noqa: E402

SECONDS_PER_YEAR = 365.25 * 86400.0
RUNTIME_LIMIT_S = 0.29765
GAMMA_CONV = 0.5
GAMMA_SST = 0.25
CHI_REF_S = 1e-5
SST_REF_C = 5.0
M_CONV = 3.0
M_SST = 2.0


def _zonal_mean(values: np.ndarray, lat_deg: np.ndarray, ocean: np.ndarray | None = None) -> np.ndarray:
    """Area-aware 5-degree latitude-band mean, interpolated back to cell centers."""
    bins = np.clip(np.floor((lat_deg + 90.0) / 5.0).astype(int), 0, 35)
    weights = np.cos(np.radians(lat_deg))
    select = np.ones(len(values), dtype=bool) if ocean is None else ocean
    sums = np.bincount(bins[select], weights=values[select] * weights[select], minlength=36)
    counts = np.bincount(bins[select], weights=weights[select], minlength=36)
    valid = counts > 0
    centers = -87.5 + 5.0 * np.arange(36)
    means = np.interp(centers, centers[valid], sums[valid] / counts[valid])
    return means[bins]


def _surface_fields(world, hp):
    cloud = plates.collect_all_points(world.plates)
    if cloud is None:
        raise ValueError(f"generated seed {world.seed} has no plate nodes")
    points, elevation, _ = cloud
    nearest = SpatialIndex(points)
    _, idx = nearest.query(hp.world_xyz, workers=1)
    terrain = np.asarray(elevation[idx], dtype=float)
    land = terrain > world.sea_level_m
    return terrain, land, nearest


def _wind_fields(hp, terrain, land, declinations, axial_tilt_deg):
    """Use the accepted HEALPix drag kernel with world-derived thermal and relief fields."""
    z = hp.world_xyz[:, 2]
    lat = np.degrees(hp.lat_rad)
    east, north = geographic_basis(hp.world_xyz, hp.lon_rad)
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
        kernel_inputs = [px, py, z, cd, rotation_c, rotation_s, eddy, terrain, relief_x, relief_y]
        kernel_inputs = [np.ascontiguousarray(a, dtype=np.float64) for a in kernel_inputs]
        u, v, eff, residual = rust.healpix_probe_balance(*kernel_inputs)
        snapshots.append((np.asarray(u), np.asarray(v), np.asarray(eff), float(residual)))
    return snapshots, surface_temp


def _equirect_fields(world, nearest, shape):
    lat, lon, xyz = climate._build_grid(*shape)
    _, idx = nearest.query(xyz.reshape(-1, 3), workers=1)
    elevation = plates.collect_all_points(world.plates)[1][idx].reshape(shape)
    land = elevation > world.sea_level_m
    ocean = ~land
    return lat, lon, xyz, elevation, ocean


def _currents_and_sst(world, hp, nearest, snapshots, shape):
    lat, lon, xyz, elevation, ocean = _equirect_fields(world, nearest, shape)
    basis = geographic_basis(hp.world_xyz, hp.lon_rad)
    lam, phi = np.meshgrid(np.radians(lon), np.radians(lat))
    indices = hp.ang2pix(lam.ravel(), phi.ravel())
    mean_vector = np.mean(np.asarray([u[:, None] * basis[0] + v[:, None] * basis[1]
                                      for u, v, _, _ in snapshots]), axis=0)
    target_basis = geographic_basis(xyz.reshape(-1, 3), np.tile(np.radians(lon), len(lat)))
    wind_u = np.einsum("ij,ij->i", mean_vector[indices], target_basis[0]).reshape(shape)
    wind_v = np.einsum("ij,ij->i", mean_vector[indices], target_basis[1]).reshape(shape)
    insolation = climate.compute_heating_index(lat, world.axial_tilt_deg)
    baseline = climate.compute_ocean_temperature_baseline(insolation, len(lat), len(lon))
    currents = climate.compute_ocean_currents(
        wind_u, wind_v, ocean, lat, xyz,
        np.full(shape, 0.5, dtype=float),
    )
    sst = climate.advect_ocean_temperature(baseline, *currents, ocean, lat)
    return lat, lon, xyz, ocean, elevation, sst, indices


class WorldExperiment:
    def __init__(self, world, density: int, *, params: dict):
        self.world = world
        self.density = density
        self.params = params
        self.fine = build(32 if density == 1 else 128)
        self.coarse = self.fine if density == 1 else build(64)
        self.terrain, self.land, self.nearest = _surface_fields(world, self.fine)
        self.shape = climate.grid_dimensions(float(density))
        self.lat, self.lon, self.xyz = climate._build_grid(*self.shape)
        self.mass_map, self.target_area_fraction = area_remap(self.fine, self.shape, 16)
        self.target_areas = self.target_area_fraction * (4.0 * np.pi * PLANET_RADIUS_M**2)
        self.faces = build_transport_faces(self.coarse.nside)
        self.transport = prepare_dual(self.coarse, self.faces, *geographic_basis(
            self.coarse.world_xyz, self.coarse.lon_rad))

    def _prepare(self, declinations):
        winds, _ = _wind_fields(self.fine, self.terrain, self.land, declinations, self.world.axial_tilt_deg)
        lat, lon, xyz, ocean, elevation, sst, indices = _currents_and_sst(
            self.world, self.fine, self.nearest, winds, self.shape)
        return winds, lat, lon, xyz, ocean, elevation, sst, indices

    def run(self, declinations, *, capture=False):
        t0 = time.perf_counter()
        winds, lat, lon, xyz, ocean, elevation, sst, grid_indices = self._prepare(declinations)
        hp = self.coarse
        if hp is not self.fine:
            east, north = geographic_basis(hp.world_xyz, hp.lon_rad)
            fine_east, fine_north = geographic_basis(self.fine.world_xyz, self.fine.lon_rad)
        else:
            east, north = geographic_basis(hp.world_xyz, hp.lon_rad)
            fine_east, fine_north = east, north
        terrain = self.terrain if hp is self.fine else self.terrain.reshape(-1, 4).mean(axis=1)
        land = terrain > self.world.sea_level_m
        beta_h = np.maximum(self.params["beta_min"], self.params["beta0"] * np.exp(
            -np.maximum(terrain, 0.0) / self.params["h0_m"]))
        effective = []
        for index, dec in enumerate(declinations):
            u, v, speed, _ = winds[index]
            if hp is not self.fine:
                vectors = (u[:, None] * fine_east + v[:, None] * fine_north).reshape(-1, 4, 3).mean(axis=1)
                u = np.sum(vectors * east, axis=1)
                v = np.sum(vectors * north, axis=1)
                speed = speed.reshape(-1, 4).mean(axis=1)
            u = u * self.params["c_adv"]
            v = v * self.params["c_adv"]
            divergence = fluid.divergence(u, v, hp)
            chi = -divergence
            beta_conv = np.clip(np.exp(-self.params["gamma_conv"] * chi / CHI_REF_S),
                                1.0 / M_CONV, M_CONV)
            sst_sum = np.bincount(grid_indices, weights=sst.ravel(), minlength=self.fine.npix)
            sst_count = np.bincount(grid_indices, minlength=self.fine.npix)
            sst_hp = np.divide(sst_sum, sst_count, out=np.zeros_like(sst_sum), where=sst_count > 0)
            if hp is not self.fine:
                sst_hp = sst_hp.reshape(-1, 4).mean(axis=1)
            lat_hp = np.degrees(hp.lat_rad)
            ocean_hp = ~land
            sst_anomaly = sst_hp - _zonal_mean(sst_hp, lat_hp, ocean_hp)
            beta_sst = np.clip(np.exp(-self.params["gamma_sst"] * sst_anomaly / SST_REF_C),
                               1.0 / M_SST, M_SST)
            beta = beta_h * beta_conv * np.where(ocean_hp, beta_sst, 1.0)
            if self.params.get("p2_gain", 0.0):
                beta *= np.exp(self.params["p2_gain"] * (
                    np.exp(-0.5 * ((abs(lat_hp) - 27.0) / 9.0) ** 2)
                    - 0.8 * np.exp(-0.5 * ((abs(lat_hp) - 7.0) / 9.0) ** 2)
                    - 0.5 * np.exp(-0.5 * ((abs(lat_hp) - 50.0) / 12.0) ** 2)))
            beta = np.maximum(self.params["beta_min"], beta)
            sst_for_sat = sst_hp + 8.0 * np.sin(dec) * hp.world_xyz[:, 2]
            sat = saturation_column(sst_for_sat)
            evap = np.where(ocean_hp, self.params["ce"] * np.maximum(speed, 1.0) / self.params["hmix_m"], 0.0)
            diffusivity = self.params["d_bg"] + np.hypot(u, v) * self.params["ld_m"]
            rates = self.transport.rates(u, v, diffusivity)
            effective.append((beta, sat, evap, rates, speed))

        # Re-run the actual solver on this phase's seasonal winds. The timer includes
        # seasonal input preparation, wind, ocean advection, face rates, solves and remaps.
        answers = []
        for beta, sat, evap, rates, speed in effective:
            answers.append(solve_lfpm_rates(
                hp.npix, self.transport.pairs, rates, beta,
                self.params["tau_c_s"], self.params["tau_f_s"],
                coarse_start=False, evap_rate_s=evap, saturation_kg_m2=sat,
            ))
        seasonal_rain = [a.water.effective_precipitation_kg_m2_s for a in answers]
        if hp is not self.fine:
            child_beta = np.maximum(self.params["beta_min"], self.params["beta0"] * np.exp(
                -np.maximum(self.terrain, 0.0) / self.params["h0_m"]))
            fine_rains = [prolong(rain, child_beta) for rain in seasonal_rain]
        else:
            fine_rains = seasonal_rain
        mean_rain = np.mean(np.asarray(fine_rains), axis=0)
        mapped_mass = self.mass_map @ mean_rain
        rainfall = (mapped_mass / self.target_area_fraction).reshape(self.shape) * SECONDS_PER_YEAR
        elapsed = time.perf_counter() - t0
        result = {
            "runtime_s": elapsed,
            "solver_tiers": [a.solver_tier for a in answers],
            "max_ledger_residual": max(a.water.relative_ledger_residual for a in answers),
            "max_independent_ledger_residual": max(water_budget(a)["independent_ledger"] for a in answers),
            "min_vapor_kg_m2": min(float(a.water.vapor_kg_m2.min()) for a in answers),
            "min_cloud_kg_m2": min(float(a.water.cloud_kg_m2.min()) for a in answers),
            "max_parent_transfer_residual": (0.0 if hp is self.fine else max(
                float(np.max(np.abs(f.reshape(-1, 4).mean(axis=1) - p)) / max(float(p.max()), 1e-30))
                for p, f in zip(seasonal_rain, fine_rains, strict=True))),
            "seasonal": [{"declination_rad": dec, **water_budget(a)}
                         for dec, a in zip(declinations, answers, strict=True)],
            "rainfall_mm_yr": rainfall,
            "ocean_evp_rate_mean": float(np.mean([e[2].mean() for e in effective])),
        }
        return result


def _metrics(exp, rainfall):
    lat, lon, xyz = exp.lat, exp.lon, exp.xyz
    elevation = np.empty(exp.shape)
    nearest = exp.nearest
    _, idx = nearest.query(xyz.reshape(-1, 3), workers=1)
    elevation[:] = plates.collect_all_points(exp.world.plates)[1][idx].reshape(exp.shape)
    ocean = elevation <= exp.world.sea_level_m
    land = ~ocean
    area = exp.target_areas.reshape(exp.shape)
    area = area / area.sum()
    lat_grid = np.repeat(lat[:, None], len(lon), axis=1)
    ocean_eq = ocean & (abs(lat_grid) < 15.0)
    ocean_sub = ocean & (lat_grid >= 20.0) & (lat_grid <= 35.0)
    coast_xyz = xyz[ocean]
    if len(coast_xyz):
        distances = cKDTree(coast_xyz).query(xyz.reshape(-1, 3), workers=1)[0].reshape(exp.shape)
        coast_km = 2.0 * PLANET_RADIUS_M * np.arcsin(np.clip(distances / 2.0, 0, 1)) / 1000.0
    else:
        coast_km = np.full(exp.shape, np.inf)
    near = land & (coast_km < 500.0)
    deep = land & (coast_km > 1500.0)
    polar = land & (abs(lat_grid) >= 60.0)
    weighted_mean = lambda mask: float(np.sum(rainfall[mask] * area[mask]) / max(area[mask].sum(), 1e-30))
    eq_rain, sub_rain = weighted_mean(ocean_eq), weighted_mean(ocean_sub)
    # Ocean-current asymmetry is measured in the same 20-60 degree coastal band.
    # The current-advected SST cache is recomputed by the pipeline; use the current
    # diagnostic's signed temperature departure for a warm-vs-cold coastal split.
    winds, *_ = exp._prepare(SOLSTICES)
    lat2, lon2, _, ocean2, _, sst, _ = _currents_and_sst(
        exp.world, exp.fine, exp.nearest, winds, exp.shape)
    sst_anomaly = sst - _zonal_mean(sst.reshape(-1), np.repeat(lat2, len(lon2)), ocean2.reshape(-1)).reshape(exp.shape)
    mid_ocean_coast = ocean & (coast_km <= 500.0) & (abs(lat_grid) >= 20.0) & (abs(lat_grid) <= 60.0)
    warm, cold = mid_ocean_coast & (sst_anomaly > 0.5), mid_ocean_coast & (sst_anomaly < -0.5)
    # A local wind-aligned terrain-relative transect: sample three points on each
    # side of every candidate crest, and retain only paths that rise >1 km upwind.
    terrain_hp, land_hp, _ = _surface_fields(exp.world, exp.fine)
    winds, _ = _wind_fields(exp.fine, terrain_hp, land_hp, SOLSTICES, exp.world.axial_tilt_deg)
    u = np.mean([w[0] for w in winds], axis=0)
    v = np.mean([w[1] for w in winds], axis=0)
    e, n = geographic_basis(exp.fine.world_xyz, exp.fine.lon_rad)
    tangent = u[:, None] * e + v[:, None] * n
    norms = np.linalg.norm(tangent, axis=1)
    tangent = tangent / np.maximum(norms[:, None], 1e-9)
    crest = exp.fine.world_xyz
    step_km = 350.0
    angle = step_km * 1000.0 / PLANET_RADIUS_M
    upstream_xyz = crest * np.cos(angle) - tangent * np.sin(angle)
    downstream_xyz = crest * np.cos(angle) + tangent * np.sin(angle)
    up_lat, up_lon = xyz_to_latlon(upstream_xyz)
    down_lat, down_lon = xyz_to_latlon(downstream_xyz)
    up_pix = exp.fine.ang2pix(up_lon, up_lat)
    down_pix = exp.fine.ang2pix(down_lon, down_lat)
    up_z, down_z = terrain_hp[up_pix], terrain_hp[down_pix]
    eligible = land_hp & (terrain_hp - up_z > 1000.0) & (terrain_hp > down_z + 200.0) & (norms > 1.0)
    # Density-4 native rain is at nside 128; density 1 is at nside 32.
    rain_hp = (exp.mass_map.T @ rainfall.ravel())  # conservative target-to-source diagnostic projection
    rain_hp = np.asarray(rain_hp).ravel() / np.maximum(np.asarray(exp.mass_map.sum(axis=0)).ravel(), 1e-30)
    rain_hp = rain_hp * (1.0 / SECONDS_PER_YEAR)
    segment_up = np.mean([rain_hp[exp.fine.ang2pix(*xyz_to_latlon(
        crest * np.cos(a) - tangent * np.sin(a)))] for a in (0.25 * angle, 0.5 * angle, 0.75 * angle)], axis=0)
    segment_down = np.mean([rain_hp[exp.fine.ang2pix(*xyz_to_latlon(
        crest * np.cos(a) + tangent * np.sin(a)))] for a in (0.25 * angle, 0.5 * angle, 0.75 * angle)], axis=0)
    contrast = (segment_up[eligible] - segment_down[eligible]) * SECONDS_PER_YEAR
    # Fitted crosswind wake decay is reported as distance bins, not treated as a pass gate.
    wake_distances = (0.25 * angle, 0.5 * angle, 0.75 * angle)
    wake_samples = [np.mean(rain_hp[exp.fine.ang2pix(*xyz_to_latlon(
        crest * np.cos(a) + tangent * np.sin(a)))][eligible]) * SECONDS_PER_YEAR
        for a in wake_distances]
    return {
        "equatorial_ocean_mean_mm_yr": eq_rain,
        "subtropical_ocean_mean_mm_yr": sub_rain,
        "equatorial_subtropical_ratio": eq_rain / max(sub_rain, 1e-12),
        "warm_current_coast_mm_yr": weighted_mean(warm),
        "cold_current_coast_mm_yr": weighted_mean(cold),
        "warm_cold_current_ratio": weighted_mean(warm) / max(weighted_mean(cold), 1e-12),
        "warm_cold_cell_count": [int(warm.sum()), int(cold.sum())],
        "near_coast_land_mean_mm_yr": weighted_mean(near),
        "deep_interior_mean_mm_yr": weighted_mean(deep),
        "interior_coast_ratio": weighted_mean(deep) / max(weighted_mean(near), 1e-12),
        "polar_land_mean_mm_yr": weighted_mean(polar),
        "global_mean_mm_yr": float(np.sum(rainfall * area)),
        "global_min_mm_yr": float(np.min(rainfall)),
        "global_max_mm_yr": float(np.max(rainfall)),
        "land_fraction": float(area[land].sum()),
        "eligible_transects": int(eligible.sum()),
        "windward_wetter_fraction": float(np.mean(contrast > 0)) if len(contrast) else None,
        "median_windward_minus_lee_mm_yr": float(np.median(contrast)) if len(contrast) else None,
        "wake_profile_mm_yr": wake_samples if len(contrast) else [],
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("tuning", "heldout"), required=True)
    parser.add_argument("--seeds", required=True, help="comma-separated world seeds")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--params", type=Path, help="frozen candidate JSON; defaults to the G2 MVP settings")
    parser.add_argument("--maps-dir", type=Path)
    parser.add_argument("--timing-samples", type=int, default=3)
    args = parser.parse_args()
    seeds = [int(value) for value in args.seeds.split(",") if value]
    if len(seeds) < (1 if args.phase == "tuning" else 5) or len(set(seeds)) != len(seeds):
        parser.error("tuning needs at least one unique seed; heldout needs at least five unique seeds")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    if args.maps_dir:
        args.maps_dir.mkdir(parents=True, exist_ok=True)
    load_before = os.getloadavg()
    params = _base_params()
    if args.params:
        params.update(json.loads(args.params.read_text()))
    cases = []
    for seed in seeds:
        world = world_module.generate_world(
            seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
        world_fields = {"seed": seed, "generated_elapsed_years": world.elapsed_years,
                        "plates": len(world.plates), "node_density": world.node_density}
        for density in (1, 4):
            experiment = WorldExperiment(world, density, params=params)
            timing_samples = [experiment.run(SOLSTICES) for _ in range(max(1, args.timing_samples))]
            mvp = timing_samples[-1]
            mvp["runtime_samples_s"] = [sample["runtime_s"] for sample in timing_samples]
            mvp["runtime_s"] = statistics.median(mvp["runtime_samples_s"])
            control = experiment.run(CARDINAL_SEASONS)
            metrics = _metrics(experiment, mvp["rainfall_mm_yr"])
            differences = mvp["rainfall_mm_yr"] - control["rainfall_mm_yr"]
            mvp["seasonal_control"] = {
                "annual_bias_mm_yr": float(np.average(differences)),
                "annual_rmse_mm_yr": float(np.sqrt(np.average(differences**2))),
                "area_weighted_rms_mm_yr": float(np.sqrt(np.average(differences**2,
                    weights=experiment.target_areas.reshape(experiment.shape)))),
            }
            mvp["metrics"] = metrics
            if args.maps_dir:
                # Maps are stored separately from tuning metrics; the held-out invocation
                # writes only after the parameter file is frozen.
                map_path = args.maps_dir / f"seed-{seed}-density-{density}.png"
                cached = mvp["rainfall_mm_yr"]
                # Recover the map's land mask on the compatibility grid.
                _, _, xyz = climate._build_grid(*experiment.shape)
                _, node_idx = experiment.nearest.query(xyz.reshape(-1, 3), workers=1)
                elev = plates.collect_all_points(world.plates)[1][node_idx].reshape(experiment.shape)
                _save_map(map_path, f"seed {seed} · density {density}", cached, elev > world.sea_level_m)
                mvp["map_file"] = str(map_path.name)
            mvp.pop("rainfall_mm_yr")
            cases.append({**world_fields, "density": density, "mvp": mvp})
    runtimes = [case["mvp"]["runtime_s"] for case in cases if case["density"] == 4]
    output = {
        "phase": args.phase, "worlds": cases, "frozen_parameters": params,
        "runtime_limit_s": RUNTIME_LIMIT_S,
        "checks": {
            "heldout_seed_count": len(seeds) >= 5 if args.phase == "heldout" else None,
            "density4_runtime": max(runtimes) < RUNTIME_LIMIT_S if runtimes else None,
            "water_ledger": all(case["mvp"]["max_ledger_residual"] < 1e-10 for case in cases),
            "positivity": all(case["mvp"]["min_vapor_kg_m2"] >= 0 and case["mvp"]["min_cloud_kg_m2"] >= 0 for case in cases),
        },
        "host": {"platform": platform.platform(), "processor": platform.processor(),
                 "logical_cpus": os.cpu_count(), "load_before": load_before,
                 "load_after": os.getloadavg(), "blas_threads": os.getenv("OPENBLAS_NUM_THREADS"),
                 "omp_threads": os.getenv("OMP_NUM_THREADS")},
    }
    output["checks"]["all_basic_checks_pass"] = all(v for v in output["checks"].values() if v is not None)
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    print(json.dumps(output["checks"], indent=2))


if __name__ == "__main__":
    main()
