"""Carrying the ocean solution between full solves (#1421)."""

from __future__ import annotations

import numpy as np

from app import healpix_grid, persistence
from app.hydroclimate import climate, ocean, ocean_reuse
from app.world import World

from .quad_fixtures import globe_plate

NSIDE = 4
OMEGA = ocean.DEFAULT_OCEAN_OMEGA_RAD_S


def _inputs(mask):
    mesh = ocean.build_ocean_mesh(NSIDE, mask, depth_m=np.where(mask, 300.0, 0.0), omega_rad_s=OMEGA)
    wind_e = -5.0 * np.cos(3.0 * mesh.lat_rad)
    wind_n = np.zeros(mesh.n_wet)
    sst_eq = 28.0 * np.cos(mesh.lat_rad) ** 2
    return mesh, wind_e, wind_n, sst_eq


def _solve(mask, previous, step, years=None, wind_scale=1.0):
    mesh, wind_e, wind_n, sst_eq = _inputs(mask)
    reuse = ocean_reuse.OceanReuse(previous, step, 10_000.0 * step if years is None else years)
    state = ocean_reuse.solve(
        mesh, wind_scale * wind_e, wind_n, sst_eq, reuse, omega_rad_s=OMEGA,
        params=ocean.CLIMATE_OCEAN_PARAMS, deep_temp_c=sst_eq - 5.0,
    )
    return state, reuse


def _open_ocean():
    grid = healpix_grid.build(NSIDE)
    return ~((np.abs(np.degrees(grid.lat_rad)) < 50) & (np.abs(np.degrees(grid.lon_rad) - 90) < 30))


def test_every_fifth_step_and_long_gaps_solve_in_full():
    mask = _open_ocean()
    memory, reasons = None, []
    for step in range(7):
        _, reuse = _solve(mask, memory, step, years=1_000.0 * step)
        memory = reuse.memory
        reasons.append(reuse.refresh)
    assert reasons == ["no previous solution", None, None, None, None, "schedule", None]
    _, late = _solve(mask, memory, 7, years=memory.full_elapsed_years + ocean_reuse.REFRESH_YEARS)
    assert late.refresh == "schedule"


def test_changed_inputs_force_a_full_solve():
    mask = _open_ocean()
    _, first = _solve(mask, None, 0)
    _, windy = _solve(mask, first.memory, 1, wind_scale=1.5)
    assert windy.refresh == "wind changed"
    flooded = mask.copy()
    flooded[np.flatnonzero(~mask)] = True
    _, wet = _solve(flooded, first.memory, 1)
    assert wet.refresh == "coastline changed"


def test_a_basin_split_is_noticed():
    grid = healpix_grid.build(NSIDE)
    lon = np.degrees(grid.lon_rad) % 360.0
    everything = np.abs(np.degrees(grid.lat_rad)) < 60  # polar land, so meridional walls close
    walls = everything & ~(((lon > 80) & (lon < 110)) | ((lon > 260) & (lon < 290)))
    mesh = ocean.build_ocean_mesh(NSIDE, walls, omega_rad_s=OMEGA)
    assert ocean_reuse._connectivity_changed(mesh, np.flatnonzero(everything))
    assert not ocean_reuse._connectivity_changed(mesh, mesh.wet_indices)


def test_a_new_coast_carries_the_rest_unchanged_and_fills_new_water():
    mask = _open_ocean()
    state, first = _solve(mask, None, 0)
    changed = mask.copy()
    changed[np.flatnonzero(~mask)[0]] = True  # one cell floods
    changed[np.flatnonzero(mask)[0]] = False  # one dries
    mesh, _, _, sst_eq = _inputs(changed)
    start = ocean_reuse.carry(first.memory, mesh, sst_eq)

    full = state.expand_global(_inputs(mask)[0], state.sst_c, fill=np.nan)
    kept = np.isin(mesh.wet_indices, np.flatnonzero(mask))
    np.testing.assert_allclose(start["initial_sst_c"][kept], full[mesh.wet_indices[kept]])
    assert np.isfinite(start["initial_sst_c"]).all()
    old_faces = _inputs(mask)[0]
    old = dict(zip(zip(old_faces.wet_indices[old_faces.cell_i], old_faces.wet_indices[old_faces.cell_j]), state.u_n))
    for face, key in enumerate(zip(mesh.wet_indices[mesh.cell_i], mesh.wet_indices[mesh.cell_j])):
        if key in old:
            assert start["initial_u_n"][face] == old[key]


def test_a_saved_world_keeps_the_refresh_schedule_and_solution(climate_on):
    world = World(seed=1, plates=[globe_plate("continental", elevation=-500.0)], climate_density=0.5)
    climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)))
    memory = world.climate_cache.ocean_memory

    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world)).climate_cache.ocean_memory
    assert (loaded.full_step, loaded.full_elapsed_years) == (memory.full_step, memory.full_elapsed_years)
    for name in ("wet_indices", "eta_m", "u_n", "sst_c", "full_wind_east"):
        np.testing.assert_array_equal(getattr(loaded, name), getattr(memory, name))
