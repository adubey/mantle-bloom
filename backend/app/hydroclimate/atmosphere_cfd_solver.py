"""Bindings for the standalone Rust atmospheric CFD solver (#1109, #1342)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from . import climate, fluid_dynamics
from . import fluid_dynamics_healpix as fdh
from .atmosphere_cfd import AtmosphereCFDState
from .. import healpix_grid, planet, trace

if TYPE_CHECKING:
    from ..world import World

REDUCED_GRAVITY_M_S2 = 0.5
EFFECTIVE_TROPOSPHERE_DEPTH_M = 8000.0
ETA_TEMPERATURE_COUPLING_M_PER_C = 8.0
ETA_THERMAL_RELAXATION_PER_S = 3.0e-5

SURFACE_DRAG_BASE_PER_S = 1.0e-5
SURFACE_DRAG_OROGRAPHIC_PER_S = 8.0e-6
VISCOSITY_M2_S = 6.0e4

# Relax the legacy layer toward the native latitude-banded wind target (#526).
WIND_FORCING_RELAXATION_PER_S = 1.0e-4

MOUNTAIN_OBSTACLE_ELEVATION_M = 2000.0
MOUNTAIN_OBSTACLE_RAMP_M = 800.0
MOUNTAIN_DEFLECTION_RATE_PER_S = 3.0e-4

TEMPERATURE_DIFFUSIVITY_M2_S = 3.0e4
RADIATIVE_RELAXATION_PER_S = 3.0e-6

MAX_SUBSTEPS_PER_STEP = 2000
SECONDS_PER_TECTONIC_STEP = 86400.0  # one simulated day, same as v1


def _equilibrium_temperature(world: "World", grid: healpix_grid.HealpixGrid, is_ocean: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """Use one temperature-grid row per HEALPix pixel to preserve latitude."""
    lat_deg = np.degrees(grid.lat_rad)
    forcing = climate.ClimateForcing.from_world(world)
    insolation = climate.compute_heating_index(lat_deg, forcing.effective_axial_tilt_deg, 1.0)
    land = climate.compute_land_temperature(
        insolation, elevation_m[:, None], world=world, spectral_gain=forcing.resolved_ground_gain,
    )[:, 0]
    ocean = climate.compute_ocean_temperature_baseline(
        insolation, grid.npix, 1, world=world, spectral_gain=forcing.resolved_ocean_gain,
    )[:, 0]
    return np.where(is_ocean, ocean, land)


def init_atmosphere_cfd(world: "World", terrain: climate.ClimateFields) -> AtmosphereCFDState:
    """Seed the standalone Rust solver from the annual climate fields."""
    grid = healpix_grid.build(
        healpix_grid.nside_for_density(world.fluid_density), planet_radius_m=planet.radius_m(world),
    )
    lat_rows = terrain.lat_deg
    is_ocean = healpix_grid.resample_from_equirect(grid, terrain.is_ocean.astype(np.float64), lat_rows) > 0.5
    elevation_m = healpix_grid.resample_from_equirect(grid, terrain.elevation_m, lat_rows)
    u0 = healpix_grid.resample_from_equirect(grid, terrain.wind_u, lat_rows)
    v0 = healpix_grid.resample_from_equirect(grid, terrain.wind_v, lat_rows)
    temperature0 = healpix_grid.resample_from_equirect(grid, np.where(terrain.is_ocean, terrain.ocean_temperature_c, terrain.air_temperature_c), lat_rows)
    equilibrium_temperature_c = _equilibrium_temperature(world, grid, is_ocean, elevation_m)

    return AtmosphereCFDState(
        grid=grid,
        is_ocean=is_ocean,
        elevation_m=elevation_m.astype(np.float32),
        u=u0.astype(np.float32),
        v=v0.astype(np.float32),
        eta=np.zeros(grid.npix, dtype=np.float32),
        temperature_c=temperature0.astype(np.float32),
        equilibrium_temperature_c=equilibrium_temperature_c.astype(np.float32),
    )


def _mountain_deflection_geometry(elevation_m: np.ndarray, grid: healpix_grid.HealpixGrid):
    gx, gy = fdh.gradient(elevation_m, grid)
    magnitude = np.hypot(gx, gy)
    uphill_x = np.divide(gx, magnitude, out=np.zeros_like(gx), where=magnitude > 1e-12)
    uphill_y = np.divide(gy, magnitude, out=np.zeros_like(gy), where=magnitude > 1e-12)
    normal_x, normal_y = -uphill_x, -uphill_y
    tangent_x, tangent_y = -normal_y, normal_x
    ramp = np.clip((elevation_m - (MOUNTAIN_OBSTACLE_ELEVATION_M - MOUNTAIN_OBSTACLE_RAMP_M)) / (2.0 * MOUNTAIN_OBSTACLE_RAMP_M), 0.0, 1.0)
    return normal_x, normal_y, tangent_x, tangent_y, ramp


def _rust_atmosphere_context(grid, equilibrium, drag, normals, coriolis, dt_s, block_size):
    """Snapshot invariant forcing and grid once per step, shared across chunks (#1043)."""
    normal_x, normal_y, tangent_x, tangent_y, ramp = normals
    forcing = np.stack((
        equilibrium, np.degrees(grid.lat_rad), drag, normal_x, normal_y,
        tangent_x, tangent_y, ramp, coriolis,
    ), dtype=np.float64)
    geometry = np.ascontiguousarray(np.stack((grid.world_xyz, grid.east, grid.north)), dtype=np.float64)
    constants = np.asarray((
        grid.planet_radius_m, dt_s, REDUCED_GRAVITY_M_S2, EFFECTIVE_TROPOSPHERE_DEPTH_M,
        ETA_TEMPERATURE_COUPLING_M_PER_C, ETA_THERMAL_RELAXATION_PER_S, VISCOSITY_M2_S,
        MOUNTAIN_DEFLECTION_RATE_PER_S, WIND_FORCING_RELAXATION_PER_S,
        TEMPERATURE_DIFFUSIVITY_M2_S, RADIATIVE_RELAXATION_PER_S,
    ), dtype=np.float64)
    return fdh._rust_cfd.AtmosphereContext(
        forcing, np.ascontiguousarray(grid.neighbours, dtype=np.int64), np.ascontiguousarray(grid.neighbour_valid),
        np.ascontiguousarray(grid.neighbour_dx_m, dtype=np.float32),
        np.ascontiguousarray(grid.neighbour_dy_m, dtype=np.float32),
        np.ascontiguousarray(grid.gradient_inv, dtype=np.float32), geometry, constants, grid.nside, grid.order, block_size,
    )


def step_atmosphere_cfd(world: "World", state: AtmosphereCFDState, seconds: float) -> None:
    grid = state.grid
    wave_speed = float(np.sqrt(REDUCED_GRAVITY_M_S2 * EFFECTIVE_TROPOSPHERE_DEPTH_M))
    current_speed = float(np.hypot(state.u, state.v).max(initial=0.0))
    n_substeps, dt_s = fluid_dynamics.cfl_substeps(seconds, fdh.min_spacing_m(grid), wave_speed, current_speed, MAX_SUBSTEPS_PER_STEP)

    max_diffusivity = max(VISCOSITY_M2_S, TEMPERATURE_DIFFUSIVITY_M2_S)
    dt_outer_limit = fluid_dynamics.diffusion_stable_dt(fdh.min_spacing_m(grid), max_diffusivity)
    fast_substeps_per_block = max(1, int(dt_outer_limit // dt_s))

    orographic_drag = SURFACE_DRAG_BASE_PER_S + SURFACE_DRAG_OROGRAPHIC_PER_S * np.clip(state.elevation_m / MOUNTAIN_OBSTACLE_ELEVATION_M, 0.0, 1.0)
    normals = _mountain_deflection_geometry(state.elevation_m, grid)
    omega = planet.angular_velocity_rad_s(world, "fluid")
    f = fluid_dynamics.coriolis_parameter(np.degrees(grid.lat_rad), omega)

    u, v, eta, temperature_c = (
        np.ascontiguousarray(field, dtype=np.float32)
        for field in (state.u, state.v, state.eta, state.temperature_c)
    )
    orographic_drag_f32 = orographic_drag.astype(np.float32)

    # Chunk at fast_substeps_per_block boundaries so cancellation is checked promptly
    # without altering the fast/slow subcycling sequence.
    blocks_per_chunk = max(1, 64 // fast_substeps_per_block)
    chunk_limit = blocks_per_chunk * fast_substeps_per_block
    rust_context = _rust_atmosphere_context(
        grid, state.equilibrium_temperature_c, orographic_drag_f32,
        normals, f, dt_s, fast_substeps_per_block,
    )
    remaining = n_substeps
    while remaining > 0:
        trace.check_cancelled()
        batch = min(remaining, chunk_limit)
        u, v, eta, temperature_c = rust_context.step(u, v, eta, temperature_c, batch)
        remaining -= batch
    state.u, state.v, state.eta = u, v, eta
    state.temperature_c = temperature_c
    state.elapsed_seconds += dt_s * n_substeps
