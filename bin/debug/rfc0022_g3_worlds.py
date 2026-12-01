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

from astropy import units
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
from app.hydroclimate import biomes, climate, fluid_dynamics_healpix as fluid  # noqa: E402
from app.spatial_index import SpatialIndex  # noqa: E402
import mantle_bloom_rust as rust  # noqa: E402
from rfc0022_dual_transport import outward, prepare as prepare_dual  # noqa: E402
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
TRANSECT_STEPS_KM = (225, 450, 675)
WAKE_STEPS_KM = (900, 1350, 1800, 2250)
KNOWN_TUNING_SEEDS = frozenset((910211954, 507012855, 762517225))


def _latitude_rings(lat_rad):
    """HEALPix pixels on each ring have equal area and identical latitude."""
    return np.unique(lat_rad, return_inverse=True)


def _zonal_mean(values, rings, *, mask=None):
    """Subtract the true ring mean without pressure jumps at band boundaries."""
    latitudes, groups = rings
    if mask is not None:
        groups_used, values_used = groups[mask], values[mask]
    else:
        groups_used, values_used = groups, values
    sums = np.bincount(groups_used, weights=values_used, minlength=len(latitudes))
    counts = np.bincount(groups_used, minlength=len(latitudes))
    valid = counts > 0
    if not valid.any():
        return np.zeros_like(values)
    means = sums[valid] / counts[valid]
    if not valid.all():
        means = np.interp(latitudes, latitudes[valid], means)
    return means[groups]


def _wind_basis_rotation(grid, geo_east):
    # Rust's first output is local_u * c + local_v * s. Its sine therefore
    # projects local north onto geographic east, as in the G1 native probe.
    return (np.sum(geo_east * grid.east, axis=1), np.sum(geo_east * grid.north, axis=1))


def _pixels_at_xyz(grid, xyz):
    lat, lon = xyz_to_latlon(xyz)
    return grid.ang2pix(lon, lat)


def _ring_indices(grid, basis, distance_km):
    angle = distance_km * 1000 / PLANET_RADIUS_M
    center = grid.world_xyz * np.cos(angle)
    return np.stack([
        _pixels_at_xyz(grid, center + np.sin(angle) *
                       (np.cos(azimuth) * basis[0] + np.sin(azimuth) * basis[1]))
        for azimuth in np.arange(8) * (np.pi / 4)
    ])


def _ring_smooth(field, ring):
    return 0.5 * (field + field[ring].mean(axis=0))


def _thermal_smoother(grid, nside):
    """Average over equal-area parents and interpolate the broad field back."""
    broad = build(nside)
    indices, weights = broad._healpix.bilinear_interpolation_weights(
        grid.lon_rad * units.rad, grid.lat_rad * units.rad)
    children = (grid.nside // nside) ** 2

    def smooth(field):
        means = field.reshape(-1, children).mean(axis=1)
        return np.einsum("ij,ij->j", means[indices], weights)

    return smooth


def _wind_fields(hp, terrain, land, geo_east, rings, ridge_height, declinations, axial_tilt_deg, *, smooth_thermal=None):
    """Use the accepted HEALPix drag kernel with world-derived thermal and relief fields."""
    z = hp.world_xyz[:, 2]
    lat = np.degrees(hp.lat_rad)
    rotation_c, rotation_s = _wind_basis_rotation(hp, geo_east)
    insolation = climate.compute_heating_index(lat, axial_tilt_deg)
    land_temp = (climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insolation
                 - climate.LAPSE_RATE_C_PER_KM * np.clip(terrain, 0.0, None) / 1000.0)
    water_temp = climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * insolation
    surface_temp = np.where(land, land_temp, water_temp)
    thermal_anomalies = []
    for dec in declinations:
        if smooth_thermal is None:
            temperature = surface_temp
        else:
            sea_level_land = climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insolation
            sea_level_temperature = np.where(land, sea_level_land, water_temp)
            anomaly = np.where(land, 18.0, 8.0) * np.sin(dec) * z
            temperature = smooth_thermal(sea_level_temperature + anomaly)
        thermal_anomalies.append(temperature - _zonal_mean(temperature, rings))
    cd = (0.4 / np.log(10.0 / np.where(land, 0.03, 0.0002))) ** 2
    eddy = (1.5 + 3.5 * np.exp(-0.5 * ((abs(lat) - 52.0) / 14.0) ** 2)
            + 4.0 * np.exp(-0.5 * ((abs(lat) - 85.0) / 13.0) ** 2))
    relief_x, relief_y = (np.ascontiguousarray(a) for a in fluid.gradient(terrain, hp))
    snapshots = []
    for dec, thermal in zip(declinations, thermal_anomalies, strict=True):
        pressure = (101300.0
                    - 468.75 * np.exp(-0.5 * ((z - np.sin(0.25 * dec)) / 0.24) ** 2)
                    + 975.0 * (np.exp(-0.5 * ((z - np.sin(np.radians(30))) / 0.18) ** 2)
                               + np.exp(-0.5 * ((z + np.sin(np.radians(30))) / 0.18) ** 2))
                    - 656.25 * (np.exp(-0.5 * ((z - np.sin(np.radians(60))) / 0.12) ** 2)
                                + np.exp(-0.5 * ((z + np.sin(np.radians(60))) / 0.12) ** 2))
                    + 187.5 * (np.exp(-0.5 * ((z - np.sin(np.radians(88))) / 0.04) ** 2)
                               + np.exp(-0.5 * ((z + np.sin(np.radians(88))) / 0.04) ** 2))
                    - 70.0 * thermal)
        px, py = (np.ascontiguousarray(a) for a in fluid.gradient(pressure, hp))
        kernel_inputs = [px, py, z, cd, rotation_c, rotation_s, eddy, ridge_height, relief_x, relief_y]
        kernel_inputs = [np.ascontiguousarray(a, dtype=np.float64) for a in kernel_inputs]
        u, v, eff, residual = rust.healpix_probe_balance(*kernel_inputs)
        snapshots.append((np.asarray(u), np.asarray(v), np.asarray(eff), float(residual)))
    return snapshots


class WorldExperiment:
    def __init__(self, world, density: int, *, params: dict, full_moisture_grid: bool = False):
        self.world = world
        self.fine = build(32 if density == 1 else 128)
        self.coarse = self.fine if density == 1 or full_moisture_grid else build(64)
        self.shape = climate.grid_dimensions(float(density))
        self.lat, self.lon, self.xyz = climate._build_grid(*self.shape)
        self.fine_basis = geographic_basis(self.fine.world_xyz, self.fine.lon_rad)
        self.coarse_basis = geographic_basis(self.coarse.world_xyz, self.coarse.lon_rad)
        self.fine_rings = _latitude_rings(self.fine.lat_rad)
        self.coarse_rings = self.fine_rings if self.fine is self.coarse else _latitude_rings(self.coarse.lat_rad)
        self.relief_ring = _ring_indices(self.fine, self.fine_basis, 500)
        thermal_ring = _ring_indices(self.fine, self.fine_basis, 1000)
        self.ring_thermal_smoothing = partial(_ring_smooth, ring=thermal_ring)
        self.broad_thermal_smoothing = _thermal_smoother(self.fine, 8)
        self.convergence_ring = _ring_indices(self.coarse, self.coarse_basis, 500)
        self.target_basis = geographic_basis(self.xyz.reshape(-1, 3), np.tile(np.radians(self.lon), len(self.lat)))
        self.target_indices = _pixels_at_xyz(self.fine, self.xyz.reshape(-1, 3))
        self.mass_map, self.target_areas = area_remap(self.fine, self.shape, 16)
        self.sst_overlap = self.mass_map.T.tocsr()
        self.fine_cover = self.sst_overlap @ np.ones(self.sst_overlap.shape[1])
        self.ocean = None
        faces = build_transport_faces(self.coarse.nside)
        self.transport = prepare_dual(self.coarse, faces, *self.coarse_basis)
        self.anchors = build(32)
        self.refresh_surface()
        self.configure(params)

    def refresh_surface(self, cooling_c=0.0, ocean_mask=None):
        # G4 (#1098) couples this into stepping, where ice ages lower both baselines and
        # `ocean_mask` is compute_climate's connectivity-aware mask, so sub-sea-level land the
        # consumers treat as land is not an open-ocean moisture source here.
        world = self.world
        self.cooling_c = cooling_c
        points, plates_in_order = plates.gather_node_positions(self.world.plates)
        elevations = plates.collect_all_elevation(plates_in_order)
        nearest = SpatialIndex(points)
        _, fine_idx = nearest.query(self.fine.world_xyz, workers=1)
        _, target_idx = nearest.query(self.xyz.reshape(-1, 3), workers=1)
        self.terrain = np.asarray(elevations[fine_idx], dtype=float)
        self.target_elevation = elevations[target_idx].reshape(self.shape)
        if ocean_mask is None:
            ocean = self.target_elevation <= world.sea_level_m
            self.land = self.terrain > world.sea_level_m
        else:
            ocean = np.asarray(ocean_mask, dtype=bool)
            fine_ocean = (self.sst_overlap @ ocean.ravel().astype(float)) / self.fine_cover
            self.land = fine_ocean < 0.5
        if self.ocean is None or not np.array_equal(ocean, self.ocean):
            self.ocean = ocean
            self.sst_weights = self.sst_overlap @ ocean.ravel().astype(float)
            self.sst_fallback = self._sst_fallback_indices()
        self.ridge_height = np.maximum(self.terrain - _ring_smooth(self.terrain, self.relief_ring), 0)
        self.coarse_terrain = self._restrict(self.terrain)
        self.coarse_ocean = (self.coarse_terrain <= world.sea_level_m if ocean_mask is None
                             else self._restrict((~self.land).astype(float)) >= 0.5)
        lake_depth = plates.collect_all_lake_depth(plates_in_order)
        self.target_lake = lake_depth[target_idx].reshape(self.shape)
        river_depth = plates.collect_all_channel_depth(plates_in_order)
        water_fraction = np.clip(lake_depth[fine_idx] / climate.LAKE_EVAPORATION_REFERENCE_DEPTH_M
                                 + river_depth[fine_idx] / climate.RIVER_EVAPORATION_REFERENCE_DEPTH_M, 0, 1)
        self.land_water_fraction = self._restrict(np.where(self.land, water_fraction, 0.0))
        insol = climate.compute_heating_index(np.degrees(self.coarse.lat_rad), world.axial_tilt_deg,
                                              world.solar_multiplier)
        self.land_temperature = (climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insol
                                 - climate.LAPSE_RATE_C_PER_KM * self.coarse_terrain.clip(min=0) / 1000
                                 - cooling_c)

    def configure(self, params):
        self.params = params
        self.thermal_smoothing = {
            "none": None, "ring": self.ring_thermal_smoothing, "broad": self.broad_thermal_smoothing,
        }[params["thermal_mode"]]
        self.blocking_height = self.ridge_height * params["blocking_scale"]
        self.recycling = np.zeros(self.coarse.npix)
        self.child_beta = self._terrain_beta(self.terrain)
        self.coarse_beta = self._terrain_beta(self.coarse_terrain)
        flattened = np.minimum(self.terrain, 700.0)
        self.flat_beta = self._terrain_beta(self._restrict(flattened))
        self.flat_child_beta = self._terrain_beta(flattened)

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
        baseline = climate.compute_ocean_temperature_baseline(insolation, *self.shape) - self.cooling_c
        currents = climate.compute_ocean_currents(
            wind_u, wind_v, self.ocean, self.lat, self.xyz, np.full(self.shape, 0.5),
        )
        sst = climate.advect_ocean_temperature(baseline, *currents, self.ocean, self.lat)
        return sst, sst - baseline, currents, (wind_u, wind_v)

    def _moisture_inputs(self, wind, dec, *, sst, marine_beta, terrain_beta):
        hp, p = self.coarse, self.params
        u, v, speed, _ = wind
        if hp is not self.fine:
            fine_east, fine_north = self.fine_basis
            vectors = self._restrict(u[:, None] * fine_east + v[:, None] * fine_north)
            u, v = (np.einsum("ij,ij->i", vectors, axis) for axis in self.coarse_basis)
            speed = self._restrict(speed)
        u, v = u * p["c_adv"], v * p["c_adv"]
        diffusivity = p["d_bg"] + np.hypot(u, v) * p["ld_m"]
        rates = self.transport.rates(u, v, diffusivity)
        divergence = (outward(hp.npix, self.transport.pairs, rates[:, 0] - rates[:, 1])
                      if p["face_convergence"] else fluid.divergence(u, v, hp))
        if p["thermal_mode"] != "none":
            divergence = _ring_smooth(divergence, self.convergence_ring)
        beta_conv = np.exp(np.clip(p["gamma_conv"] * divergence / CHI_REF_S, -np.log(M_CONV), np.log(M_CONV)))
        beta = terrain_beta * beta_conv * marine_beta
        if p["p2_gain"]:
            # Shift the tropical rain belt with the same declination as W1.
            lat = np.degrees(hp.lat_rad)
            beta *= np.exp(p["p2_gain"] * (
                np.exp(-0.5 * ((abs(lat) - 27.0) / 9.0) ** 2)
                - 0.8 * np.exp(-0.5 * ((lat - 0.25 * np.degrees(dec)) / 9.0) ** 2)
                - 0.5 * np.exp(-0.5 * ((abs(lat) - 50.0) / 12.0) ** 2)))
        seasonal_offset = 8.0 * np.sin(dec) * hp.world_xyz[:, 2]
        land_temperature = self.land_temperature + seasonal_offset
        polar = (~self.coarse_ocean) & (abs(hp.lat_rad) >= np.pi / 3)
        beta *= np.exp(-p["cold_beta_per_c"] * np.where(polar, np.maximum(-land_temperature, 0), 0))
        beta = np.maximum(p["beta_min"], beta)
        water_temp = np.where(self.coarse_ocean, sst + seasonal_offset, land_temperature)
        saturation = saturation_column(water_temp, p["hmix_m"])
        water_fraction = np.where(self.coarse_ocean, 1.0, np.where(
            land_temperature > 0, p["inland_water"] * self.land_water_fraction, 0.0))
        evap = water_fraction * p["ce"] * np.maximum(speed, 1.0) / p["hmix_m"]
        return rates, beta, evap, saturation

    def _solve_season(self, wind, dec, **forcing):
        rates, beta, evap, saturation = self._moisture_inputs(wind, dec, **forcing)
        return solve_lfpm_rates(
            self.coarse.npix, self.transport.pairs, rates, beta, self.params["tau_c_s"], self.params["tau_f_s"],
            coarse_start=False, evap_rate_s=evap, saturation_kg_m2=saturation, recycling=self.recycling,
        )

    def set_lagged_recycling(self, rain):
        """Freeze an explicit preceding rainfall snapshot for H2 sensitivity."""
        latitude = np.degrees(self.coarse.lat_rad)
        classes = biomes.classify_koppen(self.land_temperature, self._restrict(rain) * SECONDS_PER_YEAR,
                                         latitude, axial_tilt_deg=self.world.axial_tilt_deg)
        self.recycling = np.where(self.coarse_ocean, 0.0,
                                  _recycling_fractions(classes) * self.params["vegetation"])

    def _map_rain(self, rain):
        return ((self.mass_map @ rain) / self.target_areas).reshape(self.shape) * SECONDS_PER_YEAR

    def run(self, declinations, pool, *, capture=False, flat=False, full_fields=False):
        t0 = time.perf_counter()
        winds = _wind_fields(self.fine, self.terrain, self.land, self.fine_basis[0], self.fine_rings,
                             self.blocking_height, declinations, self.world.axial_tilt_deg,
                             smooth_thermal=self.thermal_smoothing)
        sst, sst_departure, currents, target_wind = self._currents_and_sst(winds)
        coarse_sst = self._project_sst(sst)
        anomaly = coarse_sst - _zonal_mean(coarse_sst, self.coarse_rings, mask=self.coarse_ocean)
        marine_beta = np.where(self.coarse_ocean, np.clip(
            np.exp(-self.params["gamma_sst"] * anomaly / SST_REF_C), 1.0 / M_SST, M_SST), 1.0)
        terrain_beta = self.flat_beta if flat else self.coarse_beta
        solve = partial(self._solve_season, sst=coarse_sst, marine_beta=marine_beta, terrain_beta=terrain_beta)
        answers = list(pool.map(solve, winds, declinations))
        native_rains = [a.water.effective_precipitation_kg_m2_s for a in answers]
        # The selected G2 path uses terrain-only child weights. Dynamic forcing
        # affects the parent solve and is not reconstructed at child resolution.
        child_beta = self.flat_child_beta if flat else self.child_beta
        fine_rains = ([prolong(rain, child_beta) for rain in native_rains]
                      if self.coarse is not self.fine else native_rains)
        mean_rain = np.mean(fine_rains, axis=0)
        rain_map = self._map_rain(mean_rain)
        elapsed = time.perf_counter() - t0
        # The G4 driver reads these for the ledger check and the lagged recycling source.
        self.last_answers, self.last_mean_rain = answers, mean_rain
        if full_fields:
            return self._climate_fields(rain_map, answers, sst, currents, target_wind)
        if not capture:
            return elapsed

        budget = [_season_water_budget(dec, answer, self.coarse_ocean)
                  for dec, answer in zip(declinations, answers, strict=True)]
        parent_error = (max(map(parent_transfer_residual, native_rains, fine_rains))
                        if self.coarse is not self.fine else None)
        fine_mean = mean_rain.mean()
        remap_error = abs(rain_map.ravel() @ self.target_areas / SECONDS_PER_YEAR - fine_mean)
        result = {"seasonal": budget, "max_parent_transfer_residual": parent_error,
                  "max_wind_m_s": float(max(np.hypot(w[0], w[1]).max() for w in winds)),
                  "annual_interface_residual": float(remap_error / max(fine_mean, 1e-30))}
        maps = np.asarray([rain_map, *(self._map_rain(fine_rains[i]) for i in (0, len(fine_rains) // 2))])
        comparison_maps = np.concatenate((maps, (maps[2] - maps[1])[None]))
        return result, comparison_maps, mean_rain, winds, (sst, sst_departure, currents[1])

    def _climate_fields(self, rain, answers, sst, currents, wind):
        """Build the current consumer-facing fields for the static timing probe."""
        world = self.world
        heating = climate.compute_heating_index(self.lat, world.axial_tilt_deg, world.solar_multiplier)
        land_temperature = climate.compute_land_temperature(heating, self.target_elevation)
        air_temperature = climate.compute_air_temperature_diagnostic(land_temperature, sst, self.ocean)
        vapor = np.mean([answer.water.vapor_kg_m2 for answer in answers], axis=0)
        if self.coarse is not self.fine:
            vapor = np.repeat(vapor, 4)
        specific = (self.mass_map @ vapor) * (1000.0 / (1.2 * self.params["hmix_m"]))
        humidity = (specific / self.target_areas).reshape(self.shape)
        rng = np.random.default_rng((world.seed, round(world.elapsed_years)))
        swells = climate.compute_ocean_swells(*currents, self.ocean, rng)
        biome_ids = climate.classify_surface_biomes(
            world, self.lat, self.target_elevation, self.ocean, air_temperature, sst, rain)
        return climate.ClimateFields(
            lat_deg=self.lat, lon_deg=self.lon, world_xyz=self.xyz, elevation_m=self.target_elevation,
            is_ocean=self.ocean, lake_depth_m=self.target_lake, land_temperature_c=land_temperature,
            ocean_temperature_c=sst, air_temperature_c=air_temperature,
            wind_u=wind[0], wind_v=wind[1], current_u=currents[0], current_v=currents[1],
            humidity_g_kg=humidity, precipitation_mm=rain, biome_ids=biome_ids,
            swell_rows=swells[0], swell_cols=swells[1],
            insolation_w_m2=climate.compute_insolation_w_m2(self.lat, world.axial_tilt_deg, world.solar_multiplier),
        )


def _recycling_fractions(classes):
    moist_forest = {"Cfa", "Cfb", "Cfc", "Cwa", "Cwb", "Dfa", "Dfb", "Dfc", "Dwa", "Dwb", "Dwc"}
    grassland = {"Aw", "As", "BSh", "BSk", "Csa", "Csb", "Csc"}
    fractions = [0.30 if code in {"Af", "Am"} else 0.18 if code in moist_forest
                 else 0.07 if code in grassland else 0.0 for code in biomes.KOPPEN_CODES]
    return np.asarray(fractions)[classes]


def _season_water_budget(dec, answer, ocean):
    water = answer.water
    rain = water.effective_precipitation_kg_m2_s.sum()
    evap = water.evaporation_kg_m2_s.sum()
    return {"declination_rad": dec, **water_budget(answer),
            "residence_time_days": float((water.vapor_kg_m2.sum() + water.cloud_kg_m2.sum()) / rain / 86400) if rain else None,
            "inland_water_evap_kg_m2_s": float(water.evaporation_kg_m2_s[~ocean].mean()) if (~ocean).any() else None,
            "recycled_kg_m2_s": float((water.precipitation_kg_m2_s - water.effective_precipitation_kg_m2_s).mean()),
            "ocean_evaporation_share": float(water.evaporation_kg_m2_s[ocean].sum() / evap) if evap else None,
            "ocean_precipitation_share": float(water.effective_precipitation_kg_m2_s[ocean].sum() / rain) if rain else None}


def _distance_to_mask(xyz, mask):
    if not mask.any():
        return np.full(mask.shape, np.inf)
    chord = cKDTree(xyz[mask]).query(xyz.reshape(-1, 3), workers=1)[0].reshape(mask.shape)
    return (2.0 * PLANET_RADIUS_M / 1000.0) * np.arcsin(np.clip(chord / 2.0, 0, 1))


def _ratio(a, b):
    return a / b if a is not None and b else None


def _boundary_currents(exp, rainfall, sst_departure, current_v, coast_distance):
    """Match temperature and rain across directional coasts in 5-degree bands."""
    if exp.ocean.all() or not exp.ocean.any():
        return []
    xyz = exp.xyz.reshape(-1, 3)
    _, nearest = cKDTree(exp.xyz[~exp.ocean]).query(xyz, workers=1)
    landward_east = np.einsum("ij,ij->i", exp.xyz[~exp.ocean][nearest] - xyz, exp.target_basis[0])
    landward_east = landward_east.reshape(exp.shape)
    lat = exp.lat[:, None]
    poleward = np.sign(lat) * current_v
    coast = exp.ocean & (coast_distance <= 500) & (abs(landward_east) > 0.25 * coast_distance * 1000 / PLANET_RADIUS_M)
    west = coast & (landward_east < 0) & (poleward > 0.05) & (sst_departure > 0.5)
    east = coast & (landward_east > 0) & (poleward < -0.05) & (sst_departure < -0.5)
    area = exp.target_areas.reshape(exp.shape)
    matches = []
    for hemisphere in (-1, 1):
        for lower in range(20, 60, 5):
            band = (lat * hemisphere >= lower) & (lat * hemisphere < lower + 5)
            warm, cold = west & band, east & band
            if not (warm.any() and cold.any()):
                continue
            matches.append({
                "hemisphere": "N" if hemisphere > 0 else "S", "lower_latitude_deg": lower,
                "area_fraction": [float(area[m].sum()) for m in (warm, cold)],
                "rain_mm_yr": [float(np.average(rainfall[m], weights=area[m])) for m in (warm, cold)],
            })
    return matches


def _striping_fraction(exp, rainfall, open_ocean):
    """Relative RMS of adjacent-row second differences in open-ocean zonal rain."""
    wet = open_ocean & (abs(exp.lat[:, None]) < 65)
    count = wet.sum(axis=1)
    means = np.divide((rainfall * wet).sum(axis=1), count, out=np.zeros(len(count)), where=count > 0)
    return _latitude_roughness(means, count)


def _latitude_roughness(means, coverage):
    wet = coverage > 0
    valid = wet[:-2] & wet[1:-1] & wet[2:]
    if not valid.any():
        return None
    level = float(means[1:-1][valid].mean())
    return _ratio(float(np.sqrt(np.mean(np.diff(means, n=2)[valid]**2))), level)


def _common_band_roughness(rain, lat, weights):
    """Use identical two-degree bands for native and compatibility grid comparisons."""
    bins = np.clip(((lat + 90) // 2).astype(int), 0, 89)
    area = np.bincount(bins, weights=weights * (abs(lat) < 65), minlength=90)
    mass = np.bincount(bins, weights=rain * weights * (abs(lat) < 65), minlength=90)
    mean = np.divide(mass, area, out=np.zeros_like(mass), where=area > 0)
    return _latitude_roughness(mean, area)


def _region_metrics(exp, rainfall, native_rain, sst_departure, current_v):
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
    currents = _boundary_currents(exp, rainfall, sst_departure, current_v, land_distance)
    native_open = (exp.sst_overlap @ open_ocean.ravel().astype(float)) * exp.fine.npix
    target_lat = np.repeat(exp.lat, exp.shape[1])
    ocean_areas = (area * open_ocean).ravel()
    unit_remap = (exp.mass_map @ np.ones(exp.fine.npix)) / exp.target_areas
    striping = {"native": _common_band_roughness(native_rain, np.degrees(exp.fine.lat_rad), native_open),
                "compatibility": _common_band_roughness(rainfall.ravel(), target_lat, ocean_areas),
                "uniform_remap_control": _common_band_roughness(unit_remap, target_lat, ocean_areas)}

    return {
        "region_mean_mm_yr": means,
        "matched_boundary_currents": currents,
        "open_ocean_row_striping_fraction": _striping_fraction(exp, rainfall, open_ocean),
        "common_band_striping": striping,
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


def _wind_transects(grid, terrain, land, tangent, anchors):
    """Return eligible anchor mask and a sampler along the wind tangent."""
    centers = (anchors or grid).world_xyz
    centers_px = _pixels_at_xyz(grid, centers)
    winds = tangent[centers_px]
    winds = winds - np.sum(winds * centers, axis=1)[:, None] * centers
    norms = np.linalg.norm(winds, axis=1)
    direction = winds / np.maximum(norms[:, None], 1e-9)

    def at_distance(distance_km):
        angle = distance_km * 1000.0 / PLANET_RADIUS_M
        return _pixels_at_xyz(grid, centers * np.cos(angle) + direction * np.sin(angle))

    crest = terrain[centers_px]
    eligible = (land[centers_px] & (crest - terrain[at_distance(-900)] > 1000)
                & (crest - terrain[at_distance(900)] > 200) & (norms > 1))
    return eligible, at_distance


def _transect_metrics(grid, terrain, land, tangent, rain, *, anchors=None, flat_rain=None):
    """Use fixed 200 km anchor spacing at both densities and sample native rain."""
    eligible, at_distance = _wind_transects(grid, terrain, land, tangent, anchors)
    count = int(eligible.sum())
    if not count:
        return {"eligible_transects": 0, "windward_wetter_fraction": None,
                "median_windward_minus_lee_mm_yr": None, "downwind_profile_mm_yr": [], "wake": []}
    upstream = np.asarray([rain[at_distance(-km)[eligible]] for km in TRANSECT_STEPS_KM])
    downstream = np.asarray([rain[at_distance(km)[eligible]] for km in TRANSECT_STEPS_KM])
    contrast = (upstream - downstream).mean(axis=0)
    wake = []
    if flat_rain is not None:
        for km in WAKE_STEPS_KM:
            pixels = at_distance(km)[eligible]
            actual, reference = float(rain[pixels].mean()), float(flat_rain[pixels].mean())
            wake.append({"distance_km": km, "rain_mm_yr": actual, "flat_mm_yr": reference,
                         "fractional_deficit": 1 - actual / reference if reference >= 1 else None})
    return {"eligible_transects": count, "windward_wetter_fraction": float(np.mean(contrast > 0)),
            "median_windward_minus_lee_mm_yr": float(np.median(contrast)),
            "downwind_profile_mm_yr": downstream.mean(axis=1).tolist(), "wake": wake}


def _rain_shadow_categories(experiment, tangent, rain, flat_rain):
    """Score land/wetness/elevation groups and their matched terrain response."""
    eligible, sample = _wind_transects(
        experiment.fine, experiment.terrain, experiment.land, tangent, experiment.anchors)
    if not eligible.any():
        return {}
    up = np.stack([sample(-d)[eligible] for d in TRANSECT_STEPS_KM])
    down = np.stack([sample(d)[eligible] for d in TRANSECT_STEPS_KM])
    pixels = np.concatenate((up, down, sample(0)[eligible][None, :]))
    on_land = experiment.land[pixels]
    land_both = on_land[:6].all(axis=0)
    mean_height = np.divide(
        np.where(on_land, experiment.terrain[pixels], 0.0).sum(axis=0),
        on_land.sum(axis=0), out=np.zeros(len(eligible[eligible])),
        where=on_land.sum(axis=0) > 0)
    windward = rain[up].mean(axis=0)
    lee = rain[down].mean(axis=0)
    flat_contrast = flat_rain[up].mean(axis=0) - flat_rain[down].mean(axis=0)
    ridge_contrast = windward - lee
    wet = windward >= 1000.0
    high = mean_height > 2000.0
    memberships = {
        "land_wet_windward": land_both & wet,
        "land_dry_windward": land_both & ~wet,
        "other_ocean_sampled": ~land_both,
    }
    categories = {}
    for name, member in memberships.items():
        categories[name] = {}
        for band, elevation in (("above_2000_m", high), ("at_or_below_2000_m", ~high)):
            selected = member & elevation
            contrast = ridge_contrast[selected]
            added = (ridge_contrast - flat_contrast)[selected]
            categories[name][band] = {
                "transects": int(selected.sum()),
                "windward_median_mm_yr": float(np.median(windward[selected])) if selected.any() else None,
                "lee_median_mm_yr": float(np.median(lee[selected])) if selected.any() else None,
                "raw_contrast_median_mm_yr": float(np.median(contrast)) if selected.any() else None,
                "windward_wetter_fraction": float(np.mean(contrast > 0)) if selected.any() else None,
                "terrain_added_contrast_median_mm_yr": float(np.median(added)) if selected.any() else None,
            }
    if sum(row["transects"] for groups in categories.values() for row in groups.values()) != int(eligible.sum()):
        raise RuntimeError("rain-shadow categories did not partition eligible transects")
    return categories


def _biome_shares(exp, rain):
    latitude = np.broadcast_to(exp.lat[:, None], exp.shape)
    heating = climate.compute_heating_index(exp.lat, exp.world.axial_tilt_deg, exp.world.solar_multiplier)
    temp = climate.compute_land_temperature(heating, exp.target_elevation)
    ids = biomes.classify_koppen(temp, rain, latitude, biomes.grid_continentality(exp.ocean),
                                  axial_tilt_deg=exp.world.axial_tilt_deg)
    land = (~exp.ocean).ravel()
    if not land.any():
        return {}
    weights = exp.target_areas[land]
    shares = np.bincount(ids.ravel()[land], weights=weights, minlength=len(biomes.KOPPEN_CODES)) / weights.sum()
    return {code: float(share) for code, share in zip(biomes.KOPPEN_CODES, shares, strict=True) if share > 0}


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
            "ce": 1.3e-3, "p2_gain": 0.0, "face_convergence": False, "inland_water": 0.0,
            "vegetation": 0.0, "cold_beta_per_c": 0.0, "thermal_mode": "none", "blocking_scale": 1.0}


def _run_case(experiment, args, pool):
    world, params = experiment.world, experiment.params
    density = 1 if experiment.fine.nside == 32 else 4
    tilt = np.radians(world.axial_tilt_deg)
    solstices = (-tilt, tilt)
    experiment.run(solstices, pool)
    if params["vegetation"]:
        experiment.set_lagged_recycling(experiment.run(solstices, pool, capture=True)[2])
        experiment.run(solstices, pool)
    times = [experiment.run(solstices, pool) for _ in range(args.timing_samples)]
    mvp, maps, native_rain, winds, (_, departure, current_v) = experiment.run(solstices, pool, capture=True)
    control, control_maps, *_ = experiment.run((-tilt, 0.0, tilt, 0.0), pool, capture=True)
    u, v = np.mean([snapshot[:2] for snapshot in winds], axis=0)
    east, north = experiment.fine_basis
    flat, _, flat_rain, *_ = experiment.run(solstices, pool, capture=True, flat=True)
    metrics = _region_metrics(experiment, maps[0], native_rain * SECONDS_PER_YEAR, departure, current_v)
    metrics["koppen_land_shares"] = _biome_shares(experiment, maps[0])
    metrics.update(_transect_metrics(experiment.fine, experiment.terrain, experiment.land,
                                    u[:, None] * east + v[:, None] * north, native_rain * SECONDS_PER_YEAR,
                                    anchors=experiment.anchors, flat_rain=flat_rain * SECONDS_PER_YEAR))
    metrics["rain_shadow_categories"] = _rain_shadow_categories(
        experiment, u[:, None] * east + v[:, None] * north,
        native_rain * SECONDS_PER_YEAR, flat_rain * SECONDS_PER_YEAR)
    if args.maps_dir:
        path = args.maps_dir / f"seed-{world.seed}-density-{density}.png"
        _save_map(path, f"Seed {world.seed} · density {density} · 0–6000+ mm/yr",
                  maps[0], ~experiment.ocean)
        mvp["map_file"] = path.name
    return {"seed": world.seed, "density": density, "generated_elapsed_years": world.elapsed_years,
            "plates": len(world.plates), "node_density": world.node_density, "metrics": metrics,
            "fidelity_checks": _fidelity_checks(metrics),
            "mvp": {**mvp, "runtime_samples_s": times, "runtime_median_s": statistics.median(times),
                    "runtime_max_s": max(times)},
            "four_seasons": control, "flattened_condensation_control": flat,
            "seasonal_control": area_statistics(maps, control_maps, experiment.target_areas)}


def _fidelity_checks(metrics):
    fraction = metrics["windward_wetter_fraction"]
    contrast = metrics["median_windward_minus_lee_mm_yr"]
    band = metrics["equatorial_subtropical_ratio"]
    interior = metrics["interior_coast_ratio"]
    polar = metrics["region_mean_mm_yr"]["polar_land"]
    matches = metrics["matched_boundary_currents"]
    # The smaller of the two areas gives both boundaries identical weight per band.
    weights = [min(match["area_fraction"]) for match in matches]
    differences = [match["rain_mm_yr"][0] - match["rain_mm_yr"][1] for match in matches]
    coastal_contrast = float(np.average(differences, weights=weights)) if matches else None
    return {
        "rain_shadow_primary": fraction >= 0.75 and contrast > 150 if fraction is not None else None,
        "rain_shadow_fallback": fraction >= 0.65 and contrast > 100 if fraction is not None else None,
        "equatorial_subtropical": band >= 1.8 if band is not None else None,
        "western_eastern_boundary": coastal_contrast > 0 if coastal_contrast is not None else None,
        "western_minus_eastern_mm_yr": coastal_contrast,
        "interior_primary": interior <= 0.45 if interior is not None else None,
        "interior_fallback": interior <= 0.55 if interior is not None else None,
        "polar_land": 20 <= polar <= 250 if polar is not None else None,
        "dynamic_range": metrics["global_min_mm_yr"] < 100 and metrics["global_max_mm_yr"] >= 2500,
    }


def _coverage(cases):
    """Preserve unscored geography separately from observed failures."""
    coverage = {}
    for density in (1, 4):
        by_case = [case["fidelity_checks"] for case in cases if case["density"] == density]
        if not by_case:
            continue
        coverage[str(density)] = {}
        for key in by_case[0]:
            if key.endswith("_mm_yr"):
                continue
            values = [case[key] for case in by_case]
            coverage[str(density)][key] = {
                "pass": values.count(True), "fail": values.count(False), "unscored": values.count(None),
            }
    return coverage


def _checks(cases):
    runs = [case[mode] for case in cases for mode in ("mvp", "four_seasons", "flattened_condensation_control")]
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
    parser.add_argument("--phase", choices=("tuning", "heldout", "heldout_extension"), required=True)
    parser.add_argument("--seeds", required=True, help="comma-separated world seeds")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--params", type=Path, help="candidate parameter JSON")
    parser.add_argument("--maps-dir", type=Path)
    parser.add_argument("--timing-samples", type=int, default=3)
    args = parser.parse_args()
    seeds = [int(value) for value in args.seeds.split(",") if value]
    minimum_seeds = 1 if args.phase in ("tuning", "heldout_extension") else 5
    if len(seeds) < minimum_seeds or len(set(seeds)) != len(seeds):
        parser.error("tuning needs at least one unique seed; heldout needs at least five unique seeds")
    if args.timing_samples < 3:
        parser.error("use at least three timing samples")
    if args.phase in ("heldout", "heldout_extension"):
        if not args.params or not args.maps_dir:
            parser.error("heldout evaluation requires a frozen parameter file and a maps directory")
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
        if args.phase in ("heldout", "heldout_extension") and set(overrides) != set(params):
            parser.error("heldout parameter file must explicitly set every candidate parameter")
        params.update(overrides)
    cases = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for seed in seeds:
            world = world_module.generate_world(
                seed, node_density=1.0, climate_density=1.0, fluid_density=0.5)
            for density in (1, 4):
                experiment = WorldExperiment(world, density, params=params)
                cases.append(_run_case(experiment, args, pool))
    output = {
        "phase": args.phase, "worlds": cases, "parameters": params, "runtime_limit_s": RUNTIME_LIMIT_S,
        "timing_warmups": 1, "timing_samples": args.timing_samples, "checks": _checks(cases),
        "fidelity_coverage": _coverage(cases),
        "host": {"platform": platform.platform(), "processor": platform.processor(),
                 "logical_cpus": os.cpu_count(), "load_before": load_before, "load_after": os.getloadavg(),
                 "blas_threads": os.getenv("OPENBLAS_NUM_THREADS"), "omp_threads": os.getenv("OMP_NUM_THREADS")},
    }
    args.out.write_text(json.dumps(output, indent=2, allow_nan=False) + "\n")
    print(json.dumps(output["checks"], indent=2))


if __name__ == "__main__":
    main()
