import copy

import numpy as np
import pytest

from app import healpix_grid
from app.hydroclimate import atmosphere_cfd, climate
from app.world import generate_world

# Reads the cached climate, which only a world that simulates it has (GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")

# Coarse settings throughout -- same rationale as test_world_smoke.py's own
# _COARSE_KWARGS: these are regression/boundedness checks, not physics-precision tests, so
# a small fast-to-run grid is preferable.
_COARSE_KWARGS = dict(node_density=0.5, climate_density=0.5, fluid_density=0.5, num_plates=6)


def _world(seed=1):
    return generate_world(seed=seed, **_COARSE_KWARGS)


def _legacy_state(world):
    return atmosphere_cfd.init_atmosphere_cfd(world, climate.compute_climate_cached(world))


def test_init_atmosphere_cfd_produces_correctly_shaped_finite_state():
    world = _world()
    state = _legacy_state(world)
    npix = state.grid.npix
    assert state.u.shape == (npix,)
    assert state.v.shape == (npix,)
    for field in (state.u, state.v, state.eta, state.temperature_c, state.equilibrium_temperature_c):
        assert np.all(np.isfinite(field))
    assert np.all(state.eta == 0.0)  # geopotential anomaly starts flat


def test_step_atmosphere_cfd_produces_no_nan_or_inf():
    world = _world()
    state = _legacy_state(world)
    for _ in range(3):
        atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=3600.0 * 6)
        for field in (state.u, state.v, state.eta, state.temperature_c):
            assert np.all(np.isfinite(field))


def test_resample_scalar_to_equirect_matches_resample_uv_to_equirect_for_a_component():
    # resample_uv_to_equirect is defined in terms of resample_scalar_to_equirect (see its own
    # docstring) -- calling the scalar seam directly on `state.u` should give exactly the same
    # result as the first element of the (u, v) pair. Stepped first so u isn't trivially all
    # zero.
    world = _world()
    state = _legacy_state(world)
    atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=3600.0 * 6)
    height, width = 30, 60
    u_only = state.resample_scalar_to_equirect(state.u, height, width)
    u_from_pair, _ = state.resample_uv_to_equirect(height, width)
    assert np.array_equal(u_only, u_from_pair)


def test_step_atmosphere_cfd_advances_elapsed_seconds_by_exactly_the_requested_amount():
    world = _world()
    state = _legacy_state(world)
    atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=3600.0)
    assert state.elapsed_seconds == 3600.0
    atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=1800.0)
    assert state.elapsed_seconds == 5400.0


def test_prevailing_wind_is_sustained_over_many_steps():
    # The latitude-banded wind-forcing relaxation (WIND_FORCING_RELAXATION_PER_S) exists
    # precisely so the bootstrap circulation doesn't spin down to a near-still thermal-
    # gradient balance within a few tectonic steps (which is what happened, and took the
    # Ekman-forced ocean currents down with it). After many one-day tectonic steps the
    # planetary wind should still be a real, multi-m/s flow, not a whisper.
    world = generate_world(seed=1, node_density=1.0, climate_density=1.0, fluid_density=1.0, num_plates=6)
    state = _legacy_state(world)
    for _ in range(12):
        atmosphere_cfd.step_atmosphere_cfd(world, state, atmosphere_cfd.SECONDS_PER_TECTONIC_STEP)
    speed = np.hypot(state.u, state.v)
    assert speed.max() > 3.0
    # ...and the mid-latitude band specifically should be moving, not just an isolated jet.
    lat_deg = np.degrees(state.grid.lat_rad)
    midlat = (np.abs(lat_deg) > 15.0) & (np.abs(lat_deg) < 55.0)
    assert speed[midlat].mean() > 1.0


def test_target_wind_is_the_diagnostic_planetary_wind():
    # The solver is relaxed toward the same 10 m wind compute_wind starts from (#526); a drift
    # guard so a later change to either target can't silently decouple the two wind models.
    grid = healpix_grid.build(healpix_grid.nside_for_density(0.5))
    u_target, v_target = atmosphere_cfd._target_wind(grid)
    u, v = atmosphere_cfd._planetary_wind(np.degrees(grid.lat_rad))
    assert np.allclose(u_target, u, atol=1e-5)
    assert np.allclose(v_target, v, atol=1e-5)


def test_atmosphere_cfd_never_mutates_world_plates():
    world = _world()
    elevations_before = [plate.collect("elevation").copy() for plate in world.plates]
    state = _legacy_state(world)
    for _ in range(3):
        atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=3600.0 * 6)
    elevations_after = [plate.collect("elevation") for plate in world.plates]
    assert len(elevations_before) == len(elevations_after)
    for before, after in zip(elevations_before, elevations_after):
        assert np.array_equal(before, after)


def test_step_atmosphere_cfd_stays_bounded_over_many_steps():
    # A "doesn't blow up" regression guard -- guards against the fast/slow subcycled split
    # (atmosphere_cfd's own docstring) or the wind-forcing relaxation diverging, not an
    # exact physical value.
    world = generate_world(seed=1, node_density=1.0, climate_density=1.0, fluid_density=1.0, num_plates=6)
    state = _legacy_state(world)
    for _ in range(10):
        atmosphere_cfd.step_atmosphere_cfd(world, state, seconds=3600.0 * 6)
    speed = np.hypot(state.u, state.v)
    assert np.all(np.isfinite(speed))
    assert speed.max() < 200.0  # a real, if strong, large-scale wind speed ceiling


def test_rust_step_matches_python(monkeypatch):
    world = _world()
    actual = _legacy_state(world)
    reference = copy.deepcopy(actual)
    assert atmosphere_cfd.fdh._rust_cfd is not None
    atmosphere_cfd.step_atmosphere_cfd(world, actual, 86400.0)
    monkeypatch.setattr(atmosphere_cfd.fdh, "_rust_cfd", None)
    atmosphere_cfd.step_atmosphere_cfd(world, reference, 86400.0)
    for name in ("u", "v", "eta", "temperature_c"):
        # Pure-Python IEEE-754 accumulation differs slightly from Rust/fastmath over a 1-day step.
        np.testing.assert_allclose(getattr(actual, name), getattr(reference, name), rtol=2e-5, atol=5e-4)
    assert actual.elapsed_seconds == reference.elapsed_seconds
    fields = (actual.u, actual.v, actual.eta, actual.temperature_c)
    for i, field in enumerate(fields):
        for other in fields[i + 1:]:
            assert not np.shares_memory(field, other)


def test_equilibrium_temperature_uses_separate_ground_and_ocean_gains():
    from types import SimpleNamespace
    from app.hydroclimate import climate
    from app.world import World

    grid = SimpleNamespace(npix=8, lat_rad=np.linspace(-1.0, 1.0, 8))
    world = World(
        seed=5,
        star_temperature_k=3000.0,
        ground_albedo_short=0.45,
        ocean_albedo_short=0.05,
    )
    is_ocean = np.zeros(grid.npix, dtype=bool)
    is_ocean[grid.npix // 2 :] = True
    elevation = np.zeros(grid.npix, dtype=float)
    temp = atmosphere_cfd._equilibrium_temperature(world, grid, is_ocean, elevation)
    assert temp.shape == (grid.npix,)
    forcing = climate.ClimateForcing.from_world(world)
    assert forcing.resolved_ground_gain != forcing.resolved_ocean_gain
    assert forcing.resolved_ground_gain != forcing.spectral_gain
    lat_deg = np.degrees(grid.lat_rad)
    insolation = climate.compute_heating_index(lat_deg, forcing.effective_axial_tilt_deg, 1.0)
    expected_land = climate.compute_land_temperature(
        insolation, elevation[:, None], world=world, spectral_gain=forcing.resolved_ground_gain,
    )[:, 0]
    expected_ocean = climate.compute_ocean_temperature_baseline(
        insolation, grid.npix, 1, world=world, spectral_gain=forcing.resolved_ocean_gain,
    )[:, 0]
    np.testing.assert_allclose(temp[~is_ocean], expected_land[~is_ocean])
    np.testing.assert_allclose(temp[is_ocean], expected_ocean[is_ocean])
