import numpy as np
import pytest
from app.hydroclimate import biomes, climate, coupled_climate, sea_ice

from app.world import World, generate_world, step_world

from .quad_fixtures import globe_plate


def test_project_sst_fills_only_uncovered_ocean_parent_pixels(monkeypatch):
    fine_xyz = np.arange(96.0).reshape(32, 3)
    geometry = type("Geometry", (), {
        "fine": type("Grid", (), {"nside": 2, "npix": 32, "world_xyz": fine_xyz})(),
        "coarse": type("Grid", (), {"npix": 2})(),
        "target_shape": (1, 2),
        "restrict": lambda self, field: field.reshape(-1, 16).mean(axis=1),
    })()
    monkeypatch.setattr(coupled_climate, "_surface_overlap", lambda *args: (np.zeros((32, 2)), np.ones(32)))
    queried = []

    class Tree:
        def __init__(self, points):
            self.count = len(points)

        def query(self, points):
            queried.append(len(points))
            return np.zeros(len(points)), np.zeros(len(points), dtype=int)

    monkeypatch.setattr(coupled_climate, "cKDTree", Tree)
    result = coupled_climate.project_sst(
        geometry, np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0]]),
        np.array([True, True]), np.array([10.0, 20.0]), np.zeros(32), np.array([True, False]),
    )

    np.testing.assert_array_equal(result, [10.0, 0.0])
    assert queried == [16]


def _world(seed=1, num_plates=12, continental_fraction=0.7, land_fraction=0.29, steps=0, years=5_000_000, climate_density=1.0):
    world = generate_world(
        seed, num_plates=num_plates, continental_fraction=continental_fraction,
        land_fraction=land_fraction, cratons_first=False, climate_density=climate_density,
    )
    for _ in range(steps):
        step_world(world, years)
    return world


def test_compute_climate_handles_extreme_land_ocean_fractions():
    # All-ocean and mostly-land worlds shouldn't crash or produce NaNs -- these exercise the
    # "no land"/"almost no ocean" guard branches in swirl, coastal deflection, and humidity.
    all_ocean = climate.compute_climate(_world(seed=2, continental_fraction=0.0, land_fraction=0.0))
    assert np.all(all_ocean.is_ocean)
    assert np.all(np.isfinite(all_ocean.current_u))

    mostly_land = climate.compute_climate(_world(seed=3, continental_fraction=1.0, land_fraction=0.9))
    assert np.all(np.isfinite(mostly_land.humidity_g_kg))


def test_submerged_continental_crust_is_treated_as_ocean():
    # A continental plate whose elevation is everywhere below sea level (a fully-submerged
    # continent, not just a shelf) should read as ocean everywhere -- is_ocean is derived
    # from elevation, not crust_type, so evaporation/currents/coastal effects apply to it
    # exactly like any other ocean cell.
    world = World(seed=1, plates=[globe_plate("continental", elevation=-500.0)], node_density=0.5)

    fields = climate.compute_climate(world, height=30, width=60)
    assert np.all(fields.is_ocean)
    # Evaporation should actually happen there -- an all-land reading would leave humidity at
    # 0 everywhere, with no ocean source anywhere on the grid to draw from.
    assert np.any(fields.humidity_g_kg > 0.0)


def test_climate_fields_carry_insolation_without_it_driving_temperature():
    # Issue #522: W/m² is a diagnostic; temperature still reads the heating index, so a world
    # at a non-Earth tilt keeps today's temperatures.
    world = World(seed=1, plates=[globe_plate("continental", elevation=100.0)], node_density=0.5, axial_tilt_deg=40.0)
    fields = climate.compute_climate(world, height=30, width=60)
    np.testing.assert_allclose(fields.insolation_w_m2, climate.compute_insolation_w_m2(fields.lat_deg, 40.0))
    index = climate.compute_heating_index(fields.lat_deg, 40.0)
    np.testing.assert_allclose(
        fields.land_temperature_c, climate.compute_land_temperature(index, fields.elevation_m)
    )
    # Eccentricity scales diagnostic annual-mean W/m² by Kepler's 1 / sqrt(1 - e²).
    ecc_world = World(
        seed=1, plates=[globe_plate("continental", elevation=100.0)], node_density=0.5,
        axial_tilt_deg=40.0, eccentricity=0.2,
    )
    ecc_fields = climate.compute_climate(ecc_world, height=30, width=60)
    np.testing.assert_allclose(
        ecc_fields.insolation_w_m2,
        fields.insolation_w_m2 * (1.0 / np.sqrt(1.0 - 0.2 * 0.2)),
        rtol=1e-12,
    )


def test_land_temperature_warmer_at_equator_than_poles_and_cooler_with_elevation():
    lat_deg = np.array([-90.0, 0.0, 90.0])
    insolation = climate.compute_heating_index(lat_deg, axial_tilt_deg=0.0)
    flat_elevation = np.zeros((3, 1))
    temp_flat = climate.compute_land_temperature(insolation, flat_elevation)
    assert temp_flat[1, 0] > temp_flat[0, 0]
    assert temp_flat[1, 0] > temp_flat[2, 0]

    high_elevation = np.full((3, 1), 4000.0)
    temp_high = climate.compute_land_temperature(insolation, high_elevation)
    assert temp_high[1, 0] < temp_flat[1, 0]  # lapse-rate cooling


def test_coastal_deflection_cancels_into_land_component():
    height, width = 30, 60
    is_ocean = np.ones((height, width), dtype=bool)
    is_ocean[:, width // 2 :] = False  # land fills the eastern half
    lat_deg = 90.0 - (np.arange(height) + 0.5) * (180.0 / height)

    u = np.full((height, width), 5.0)  # blowing due east, straight into the coastline
    v = np.zeros((height, width))
    u2, v2 = climate._deflect_into_coast(u, v, is_ocean, lat_deg)

    coast_col = width // 2 - 1
    probe_row = height // 2
    assert u2[probe_row, coast_col] < u[probe_row, coast_col]


def test_land_swirl_current_is_zero_with_no_land():
    height, width = 20, 40
    is_ocean = np.ones((height, width), dtype=bool)
    lat_deg = 90.0 - (np.arange(height) + 0.5) * (180.0 / height)
    lon_deg = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    lat_grid = np.repeat(lat_deg[:, None], width, axis=1)
    lon_grid = np.repeat(lon_deg[None, :], height, axis=0)
    from app import geometry

    world_xyz = geometry.latlon_to_xyz(np.radians(lat_grid), np.radians(lon_grid))
    wind_u = np.full((height, width), 5.0)
    wind_v = np.zeros((height, width))

    swirl_u, swirl_v = climate._land_swirl_current(wind_u, wind_v, is_ocean, lat_deg, world_xyz)
    assert np.allclose(swirl_u, 0.0)
    assert np.allclose(swirl_v, 0.0)


def test_circumglobal_boost_applies_only_to_fully_open_rows():
    height, width = 10, 20
    is_ocean = np.ones((height, width), dtype=bool)
    is_ocean[3, 5] = False  # row 3 has one land cell -- not fully open
    boost = climate._circumglobal_row_boost(is_ocean)
    assert np.allclose(boost[3], 1.0)
    assert np.allclose(boost[0], climate.CIRCUMGLOBAL_SPEEDUP_FACTOR)


def test_ocean_swells_detects_convergence_between_opposing_currents():
    height, width = 20, 40
    is_ocean = np.ones((height, width), dtype=bool)
    current_u = np.zeros((height, width))
    # Flow converges on the seam at column width//2: eastward on the left, westward on the
    # right of it.
    current_u[:, : width // 2] = 3.0
    current_u[:, width // 2 :] = -3.0
    current_v = np.zeros((height, width))

    rng = np.random.default_rng(0)
    rows, cols = climate.compute_ocean_swells(current_u, current_v, is_ocean, rng)
    assert len(rows) > 0
    # Every sampled point should be near the convergence seam, not scattered randomly.
    assert np.all(np.abs(cols - width // 2) <= 2)


def test_climates_of_one_world_state_agree():
    world = _world(seed=2, num_plates=8, steps=0)
    world.elapsed_years = 5_000_000.0
    first = climate.compute_climate(world)
    second = climate.compute_climate(world)
    np.testing.assert_array_equal(first.precipitation_mm, second.precipitation_mm)
    np.testing.assert_array_equal(first.humidity_g_kg, second.humidity_g_kg)


def test_seasonal_rain_is_steady_on_an_unchanged_surface():
    world = _world(seed=2, num_plates=8, steps=0)
    fields = climate.compute_climate(world)
    world.elapsed_years += 80_000_000
    advanced = climate.compute_climate(world)
    np.testing.assert_array_equal(fields.precipitation_mm, advanced.precipitation_mm)


@pytest.mark.usefixtures("climate_on")
def test_compute_climate_cached_reuses_the_published_cache():
    world = _world(seed=2, num_plates=8, steps=0)
    assert world.climate_cache is None

    # A never-stepped world with no cache is solved for the call and not kept (#1295).
    unkept = climate.compute_climate_cached(world)
    assert world.climate_cache is None
    assert climate.compute_climate_cached(world) is not unkept

    fields = climate.compute_climate(world)
    climate.publish_climate(world, fields)
    # A call must reuse the published object, not compute a fresh one -- confirmed by identity
    # (`is`), not just equal values, since a fresh computation would also produce equal-looking
    # fields for an unchanged world.
    assert climate.compute_climate_cached(world) is fields
    assert climate.compute_climate_cached(world) is fields


@pytest.mark.usefixtures("climate_on")
def test_compute_climate_cached_trusts_a_current_cache_but_refuses_a_stale_one():
    # A current cache is trusted rather than checked against world state (see climate.py's own
    # docstring on the one-step tolerance); one left behind by a step is refused, not returned (#1295).
    world = _world(seed=3, num_plates=8, steps=0)
    sentinel = climate.compute_climate(world)
    climate.publish_climate(world, sentinel)
    assert climate.compute_climate_cached(world) is sentinel
    world.steps_taken += 1
    with pytest.raises(climate.ClimateUnavailable):
        climate.compute_climate_cached(world)


def test_compute_climate_at_higher_density_produces_correctly_shaped_finite_fields():
    world = _world(seed=4, num_plates=8, steps=0)
    height, width = climate.grid_dimensions(2.0)
    fields = climate.compute_climate(world, height, width)
    assert fields.elevation_m.shape == (height, width)
    assert fields.precipitation_mm.shape == (height, width)
    assert np.all(np.isfinite(fields.air_temperature_c))
    assert np.all(np.isfinite(fields.precipitation_mm))


@pytest.mark.usefixtures("climate_on")
def test_compute_climate_cached_uses_worlds_own_climate_density():
    world = _world(seed=5, num_plates=8, steps=0)
    world.climate_density = 2.0
    fields = climate.compute_climate_cached(world)
    assert fields.elevation_m.shape == climate.grid_dimensions(2.0)


def test_generate_world_stores_climate_density_and_uses_the_default_when_omitted():
    from app.hydroclimate import ocean

    default_world = generate_world(seed=6, num_plates=6)
    assert default_world.climate_density == climate.DEFAULT_CLIMATE_DENSITY
    assert default_world.ocean_nside == ocean.CLIMATE_OCEAN_NSIDE == 16

    doubled = generate_world(seed=6, num_plates=6, climate_density=2.0, ocean_nside=32)
    assert doubled.climate_density == 2.0
    assert doubled.ocean_nside == 32

    with pytest.raises(ValueError, match="ocean_nside"):
        generate_world(seed=6, num_plates=6, ocean_nside=64)


def _ocean_remap_fixture(nside, wet_mask, shape):
    from app import healpix_grid

    radius = float(healpix_grid.PLANET_RADIUS_M)
    overlaps, _ = climate._ocean_remap_ops(nside, shape, radius)
    wet_fraction = np.asarray(overlaps @ wet_mask.astype(float)).ravel()
    indices, weights = climate._ocean_interp_ops(nside, shape, radius)
    wet_weight = np.sum(weights * wet_mask[indices], axis=0)
    smoothable = wet_weight > climate._EPS
    return overlaps, wet_fraction, indices, weights, wet_weight, smoothable


def test_smooth_ocean_remap_does_not_dilute_coastal_values_with_land():
    from app import healpix_grid

    grid = healpix_grid.build(2)
    wet = grid.lon_rad > 0.0
    shape = (8, 16)
    full = np.where(wet, 7.0, 0.0)
    overlaps, wet_fraction, indices, weights, wet_weight, smoothable = _ocean_remap_fixture(2, wet, shape)
    mapped = climate._remap_ocean_wet(
        full, overlaps, wet_fraction, indices, weights, wet_weight, smoothable,
    ).reshape(shape)

    # Some target cells have a land interpolation corner but still overlap ocean, so a
    # naive bilinear average would pull them below 7.0.
    assert np.any(smoothable & (np.sum(wet[indices], axis=0) < 4))
    assert np.allclose(mapped[wet_fraction.reshape(shape) > 0.0], 7.0)


def test_smooth_ocean_remap_has_no_healpix_block_steps():
    from app import healpix_grid

    grid = healpix_grid.build(2)
    wet = np.ones(grid.npix, dtype=bool)
    shape = (24, 48)
    full = np.cos(grid.lat_rad) * np.cos(grid.lon_rad)
    overlaps, wet_fraction, indices, weights, wet_weight, smoothable = _ocean_remap_fixture(2, wet, shape)
    smooth = climate._remap_ocean_wet(
        full, overlaps, wet_fraction, indices, weights, wet_weight, smoothable,
    ).reshape(shape)
    conservative = (np.asarray(overlaps @ full).ravel() / wet_fraction).reshape(shape)

    smooth_step = np.max(np.abs(np.diff(smooth, axis=1)))
    block_step = np.max(np.abs(np.diff(conservative, axis=1)))
    assert smooth_step < 0.5 * block_step


def test_smooth_ocean_remap_falls_back_to_conservative_without_a_wet_corner():
    full = np.array([5.0, 0.0])
    overlaps = np.array([[1.0, 0.0], [0.0, 0.0]])
    wet_fraction = np.array([1.0, 0.0])
    indices = np.zeros((4, 2), dtype=int)
    weights = np.full((4, 2), 0.25)
    mapped = climate._remap_ocean_wet(
        full, overlaps, wet_fraction, indices, weights, np.zeros(2), np.zeros(2, dtype=bool),
    )
    np.testing.assert_array_equal(mapped, [5.0, 0.0])


@pytest.mark.parametrize(("ocean_nside", "expected"), [(16, 16), (32, 32)])
def test_ocean_solver_runs_on_the_worlds_selected_nside(monkeypatch, ocean_nside, expected):
    from app.hydroclimate import ocean

    world = World(
        seed=2, plates=[globe_plate("continental", elevation=-500.0)],
        climate_density=0.5, ocean_nside=ocean_nside,
    )
    seen = []

    class Captured(Exception):
        pass

    def capture(mesh, *args, **kwargs):
        seen.append(mesh.nside)
        raise Captured

    monkeypatch.setattr(ocean, "solve_ocean_spinup", capture)
    with pytest.raises(Captured):
        climate.compute_climate(world, 30, 60, skip_moisture=True)
    assert seen == [expected]


def test_compute_climate_uses_seasonal_wind_and_air_temperature_for_legacy_mode():
    world = _world(seed=7, num_plates=8, steps=1)
    height, width = climate.grid_dimensions(world.climate_density)
    diagnostic = climate.compute_climate(world, height, width)
    world.wind_model = "cfd"
    fields = climate.compute_climate(world, height, width)

    expected_air = climate.compute_air_temperature_diagnostic(
        fields.land_temperature_c, fields.ocean_temperature_c, fields.is_ocean,
    )
    np.testing.assert_array_equal(fields.air_temperature_c, expected_air)
    for name in ("air_temperature_c", "wind_u", "wind_v", "precipitation_mm"):
        np.testing.assert_array_equal(getattr(fields, name), getattr(diagnostic, name))

    assert np.all(np.isfinite(fields.current_u))
    assert np.all(np.isfinite(fields.current_v))
    assert np.any(np.hypot(fields.current_u, fields.current_v)[fields.is_ocean] > 0.0)
    assert not np.any(fields.current_u[~fields.is_ocean])
    assert fields.precipitation_mm[~fields.is_ocean].max() > 50.0
    assert fields.moisture_history.atmospheric_residual < 1e-10
    assert fields.moisture_history.interface_residual < 1e-12


def test_compute_climate_activates_the_rust_ocean_solver(monkeypatch):
    from app.hydroclimate import ocean

    world = _world(seed=9, num_plates=8, steps=0)
    calls = []
    original = ocean.solve_ocean_spinup

    def spy(*args, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(ocean, "solve_ocean_spinup", spy)
    fields = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))

    assert calls, "climate should drive the HEALPix ocean solver"
    speed = np.hypot(fields.current_u, fields.current_v)
    assert np.all(np.isfinite(speed))
    assert np.any(speed[fields.is_ocean] > 0.0)
    assert not np.any(fields.current_u[~fields.is_ocean])
    assert not np.any(fields.current_v[~fields.is_ocean])


@pytest.mark.parametrize(("moon_distance_km", "active"), [(384_400.0, False), (768_800.0, False), (192_200.0, True)])
def test_only_excess_tidal_forcing_changes_the_ocean_parameters(monkeypatch, moon_distance_km, active):
    """Earth and weaker tides hand the solver the unchanged production object (#1288)."""
    from app import planet
    from app.hydroclimate import ocean

    world = _world(seed=9, num_plates=8, steps=0)
    world.moon_distance_km = moon_distance_km
    seen = []

    class Forwarded(Exception):
        pass

    def spy(*args, **kwargs):
        seen.append(kwargs["params"])
        raise Forwarded  # the parameters are all this test needs; skip the spin-up and moisture

    monkeypatch.setattr(ocean, "solve_ocean_spinup", spy)
    forcing = climate.ClimateForcing.from_world(world)
    with pytest.raises(Forwarded):
        climate.compute_climate(world, *climate.grid_dimensions(world.climate_density), skip_moisture=True)

    assert forcing.tidal_diffusivity_m2_s == planet.tidal_diffusivity_m2_s(world)
    if active:
        assert seen[0].tidal_diffusivity_m2_s == planet.tidal_diffusivity_m2_s(world) > 0.0
    else:
        assert seen[0] is ocean.CLIMATE_OCEAN_PARAMS


def test_moisture_uses_connected_ocean_and_solved_sst(monkeypatch):
    from app.hydroclimate import climate_moisture, hydrology

    world = World(seed=2, plates=[globe_plate("continental", elevation=-500.0)], climate_density=0.5)
    monkeypatch.setattr(hydrology, "sample_is_ocean", lambda world, xyz, fallback, **_: xyz[..., 0] > 0)
    captured = []

    def solved(world, seasonal, *, effective_tilt_deg, cooling_c, spectral_gain, height, width,
               tidal_diffusivity_m2_s):
        lat_deg = climate._build_grid(height, width)[0]
        row = climate.compute_heating_index(lat_deg, effective_tilt_deg, 1.0)
        baseline = climate.compute_ocean_temperature_baseline(
            row, height, width, world=world, spectral_gain=spectral_gain,
        ) - cooling_c
        zero = np.zeros((height, width))
        return zero, zero, np.full((height, width), 24.0), baseline

    solve = climate_moisture.compute_seasonal_moisture

    def record_forcing(winds, geometry, forcing):
        captured.append(forcing)
        return solve(winds, geometry, forcing)

    monkeypatch.setattr(climate, "solve_ocean_climate", solved)
    monkeypatch.setattr(climate_moisture, "compute_seasonal_moisture", record_forcing)
    observed = []
    fields = climate.compute_climate(
        world, *climate.grid_dimensions(world.climate_density),
        on_moisture_solved=lambda surface, result: observed.append((surface, result)),
    )

    (forcing,) = captured
    ((surface, result),) = observed
    np.testing.assert_array_equal(fields.is_ocean, fields.world_xyz[..., 0] > 0)
    assert np.all(fields.elevation_m < world.sea_level_m)
    x = surface.geometry.coarse.world_xyz[:, 0]
    assert np.all(forcing.is_ocean[x > 0.5])
    assert not np.any(forcing.is_ocean[x < -0.5])
    np.testing.assert_allclose(forcing.sst_c[forcing.is_ocean], 24.0)
    for season in result.seasons:
        evaporation = season.water.evaporation_kg_m2_s
        assert np.any(evaporation[forcing.is_ocean] > 0)
        np.testing.assert_array_equal(evaporation[~forcing.is_ocean], 0)
    assert fields.moisture_history.interface_residual == result.interface_residual < 1e-12
    np.testing.assert_array_equal(fields.precipitation_mm, result.precipitation_mm)
    assert not result.precipitation_mm.flags.writeable


def test_old_climate_moisture_history_pickle_defaults_new_fields():
    import pickle

    old_history = climate.ClimateMoistureHistory(0.0, np.zeros((1, 1)), None, 0.0, 0.0)
    for field in ("seasonal_humidity", "moisture_nside", "moisture_layer_count"):
        old_history.__dict__.pop(field, None)

    loaded_history = pickle.loads(pickle.dumps(old_history))

    assert loaded_history.seasonal_humidity is None
    assert loaded_history.moisture_nside is None
    assert loaded_history.moisture_layer_count == 1


@pytest.mark.usefixtures("climate_on")
def test_compute_climate_uses_cached_earlier_rain_and_round_trips_the_lag():
    from dataclasses import replace
    from app import persistence

    world = _world(seed=2, climate_density=0.5)
    shape = climate.grid_dimensions(world.climate_density)
    opening = climate.compute_climate(world, *shape)
    assert np.any(opening.is_ocean) and np.any(~opening.is_ocean)
    world.climate_cache = opening
    opening_history = opening.moisture_history
    assert opening_history.lagged_rain_mm is None
    assert opening_history.seasonal_humidity is not None
    assert opening_history.moisture_nside is not None
    assert opening_history.moisture_layer_count == 2

    world.elapsed_years += 500_000
    stepped = climate.compute_climate(world, *shape)
    stepped_history = stepped.moisture_history
    np.testing.assert_array_equal(stepped.moisture_history.lagged_rain_mm, opening_history.rain_mm)
    world.climate_cache = stepped
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    loaded_history = loaded.climate_cache.moisture_history
    assert loaded_history.seasonal_humidity is not None
    for before, after in zip(stepped_history.seasonal_humidity, loaded_history.seasonal_humidity):
        np.testing.assert_array_equal(before, after)
    warm_seasons = []
    same_time = climate.compute_climate(
        loaded, *shape, on_moisture_solved=lambda _surface, result: warm_seasons.extend(result.seasons),
    )
    np.testing.assert_array_equal(same_time.moisture_history.lagged_rain_mm, opening_history.rain_mm)
    assert warm_seasons and all(season.warm_start_accepted for season in warm_seasons)
    assert not any(season.warm_start_rejected for season in warm_seasons)

    loaded.climate_cache.moisture_history = replace(loaded_history, moisture_nside=999)
    cold_seasons = []
    climate.compute_climate(
        loaded, *shape, on_moisture_solved=lambda _surface, result: cold_seasons.extend(result.seasons),
    )
    assert cold_seasons and all(not season.warm_start_accepted for season in cold_seasons)
    np.testing.assert_array_equal(same_time.precipitation_mm, stepped.precipitation_mm)

    malformed_states = []
    bad_shape = [state.copy() for state in loaded_history.seasonal_humidity]
    bad_shape[0] = bad_shape[0][:-1]
    malformed_states.append(tuple(bad_shape))
    nonfinite = [state.copy() for state in loaded_history.seasonal_humidity]
    nonfinite[0][0, 0] = np.nan
    malformed_states.append(tuple(nonfinite))
    missing = [state.copy() for state in loaded_history.seasonal_humidity]
    missing[0] = None
    malformed_states.append(tuple(missing))
    for states in malformed_states:
        loaded.climate_cache = replace(
            loaded.climate_cache,
            moisture_history=replace(loaded_history, seasonal_humidity=states),
        )
        fallback_seasons = []
        climate.compute_climate(
            loaded, *shape,
            on_moisture_solved=lambda _surface, result: fallback_seasons.extend(result.seasons),
        )
        assert fallback_seasons and all(not season.warm_start_accepted for season in fallback_seasons)

    # Warm and cold starts under changed solar forcing must agree within solve tolerance while
    # receiving the same lagged rain, for both a small perturbation and a large forcing jump
    # (#1241).
    base_solar_multiplier = loaded.solar_multiplier
    for multiplier in (1.0001, 0.9):
        loaded.climate_cache = replace(loaded.climate_cache, moisture_history=loaded_history)
        loaded.solar_multiplier = base_solar_multiplier * multiplier
        changed_warm_seasons = []
        changed_warm = climate.compute_climate(
            loaded, *shape,
            on_moisture_solved=lambda _surface, result: changed_warm_seasons.extend(result.seasons),
        )
        assert changed_warm_seasons
        if multiplier == 1.0001:
            assert all(season.warm_start_accepted for season in changed_warm_seasons)

        cold_history = replace(loaded_history, seasonal_humidity=None)
        loaded.climate_cache = replace(loaded.climate_cache, moisture_history=cold_history)
        changed_cold_seasons = []
        changed_cold = climate.compute_climate(
            loaded, *shape,
            on_moisture_solved=lambda _surface, result: changed_cold_seasons.extend(result.seasons),
        )
        assert changed_cold_seasons and all(not season.warm_start_accepted for season in changed_cold_seasons)
        np.testing.assert_allclose(
            changed_warm.precipitation_mm, changed_cold.precipitation_mm, rtol=1e-7, atol=1e-8,
        )
        np.testing.assert_allclose(
            changed_warm.humidity_g_kg, changed_cold.humidity_g_kg, rtol=1e-7, atol=1e-8,
        )

    loaded.climate_cache.moisture_history = None
    without_lag = climate.compute_climate(loaded, *shape)
    land = ~same_time.is_ocean
    assert np.any(np.abs(same_time.precipitation_mm[land] - without_lag.precipitation_mm[land]) > 1e-12)


def test_compute_climate_skip_moisture_keeps_wind_currents_and_temperature():
    world = World(seed=2, plates=[globe_plate("oceanic", elevation=-500.0)], climate_density=0.5)
    shape = climate.grid_dimensions(world.climate_density)
    full = climate.compute_climate(world, *shape)
    forcing = climate.compute_climate(world, *shape, skip_moisture=True)
    assert np.any(full.precipitation_mm > 0.0)
    assert np.all(forcing.humidity_g_kg == 0.0)
    assert np.all(forcing.precipitation_mm == 0.0)
    assert forcing.moisture_history is None
    for name in ("wind_u", "wind_v", "current_u", "current_v",
                 "ocean_temperature_c", "land_temperature_c", "air_temperature_c"):
        np.testing.assert_array_equal(getattr(forcing, name), getattr(full, name))


def test_compute_climate_is_finite_on_a_world_without_cfd_state():
    world = World(seed=1, plates=[globe_plate("continental", elevation=200.0)], node_density=0.5)
    assert world.atmosphere_cfd_state is None

    fields = climate.compute_climate(world, height=30, width=60)
    assert np.all(np.isfinite(fields.ocean_temperature_c))
    assert np.all(np.isfinite(fields.air_temperature_c))
    assert np.all(np.isfinite(fields.humidity_g_kg))
    assert np.all(np.isfinite(fields.precipitation_mm))


def test_compute_climate_biome_ids_matches_a_direct_smooth_biome_field_call():
    world = _world(seed=8, num_plates=8, steps=1)
    height, width = climate.grid_dimensions(world.climate_density)
    fields = climate.compute_climate(world, height, width)

    display_temp = np.where(fields.is_ocean, fields.ocean_temperature_c, fields.air_temperature_c)
    slope = biomes.grid_slope(fields.elevation_m, fields.lat_deg)
    row, col = np.indices(fields.is_ocean.shape)
    ice = sea_ice.sample(world, fields, row, col, fields.is_ocean)
    polar_ice = ice.fraction >= sea_ice.POLAR_SEA_ICE_FRACTION
    assert polar_ice.any()
    expected = biomes.smooth_biome_field(
        display_temp, fields.precipitation_mm, fields.elevation_m, slope, fields.is_ocean, world.sea_level_m,
        lat_deg=fields.lat_deg, axial_tilt_deg=world.axial_tilt_deg, has_sea_ice=polar_ice,
    )
    assert np.array_equal(fields.biome_ids, expected)


def test_ice_age_glacial_intensity_is_a_raised_cosine_in_elapsed_years():
    world = _world(seed=11)
    # Disabled by default -- no cycle.
    world.ice_age_period_years = 0.0
    world.elapsed_years = 123_456.0
    assert climate.ice_age_glacial_intensity(world) == 0.0
    assert climate.ice_age_cooling_c(world) == 0.0

    world.ice_age_period_years = 400_000.0
    world.elapsed_years = 0.0
    assert climate.ice_age_glacial_intensity(world) == 0.0  # a fresh world starts interglacial
    world.elapsed_years = 200_000.0  # half period -> glacial maximum
    assert climate.ice_age_glacial_intensity(world) == pytest.approx(1.0)
    assert climate.ice_age_cooling_c(world) == pytest.approx(climate.ICE_AGE_MAX_COOLING_C)
    world.elapsed_years = 400_000.0  # full period -> back to interglacial
    assert climate.ice_age_glacial_intensity(world) == pytest.approx(0.0, abs=1e-9)


def test_ice_age_cooling_lowers_temperatures_uniformly(monkeypatch):
    from app.hydroclimate import climate_moisture

    plate = globe_plate("continental", elevation=lambda xyz: np.where(xyz[:, 0] > 0, 600.0, -500.0))
    world = World(seed=12, plates=[plate], climate_density=0.5)
    moisture_land_temperatures = []
    solve = climate_moisture.compute_seasonal_moisture

    def record_land_temperature(winds, geometry, forcing):
        moisture_land_temperatures.append(forcing.land_temperature_c)
        return solve(winds, geometry, forcing)

    monkeypatch.setattr(climate_moisture, "compute_seasonal_moisture", record_land_temperature)
    warm = climate.compute_climate(world, height=40, width=80)

    world.ice_age_period_years = 400_000.0
    world.elapsed_years = 200_000.0  # glacial maximum
    cold = climate.compute_climate(world, height=40, width=80)

    assert np.all(cold.land_temperature_c < warm.land_temperature_c)
    assert cold.ocean_temperature_c.mean() < warm.ocean_temperature_c.mean()
    np.testing.assert_allclose(
        warm.land_temperature_c - cold.land_temperature_c, climate.ICE_AGE_MAX_COOLING_C,
    )
    warm_lfpm, cold_lfpm = moisture_land_temperatures
    np.testing.assert_allclose(warm_lfpm - cold_lfpm, climate.ICE_AGE_MAX_COOLING_C)


# -- Issue #133 phase 2: node_cloud_resample_mode in _sample_elevation_and_crust --------------


def test_sample_elevation_and_crust_healpix_mode_builds_and_shares_the_index_cache():
    world = _world(seed=20, steps=1)
    world.node_cloud_resample_mode = "healpix"
    height, width, world_xyz = climate._build_grid(30, 60)

    elevation, is_ocean, lake_depth, channel_depth, is_sea = climate._sample_elevation_and_crust(world, world_xyz)
    assert elevation.shape == (30, 60)
    assert np.all(np.isfinite(elevation))
    assert world.node_healpix_index_cache is not None
    assert world.node_healpix_grid_cache is not None


def test_sample_elevation_and_crust_healpix_mode_agrees_closely_with_kdtree():
    """Small-scale (unit-test speed) version of the accuracy gate --
    stress_tests/test_healpix_resample.py carries the real-scale, coastal-band-specific
    version of this same check."""
    world = _world(seed=21, steps=2)
    height, width, world_xyz = climate._build_grid(41, 81)

    world.node_cloud_resample_mode = "kdtree"
    elev_kd, ocean_kd, _lake_kd, _chan_kd, sea_kd = climate._sample_elevation_and_crust(world, world_xyz)

    world.node_cloud_resample_mode = "healpix"
    world.node_kdtree_cache = None
    world.node_position_tree_cache = None
    elev_hp, ocean_hp, _lake_hp, _chan_hp, sea_hp = climate._sample_elevation_and_crust(world, world_xyz)

    diff = np.abs(elev_kd - elev_hp)
    assert diff.mean() < 500.0  # generous vs. phase-1's own real-scale ~50-80m mean
    assert (ocean_kd == ocean_hp).mean() > 0.95
    assert (sea_kd == sea_hp).mean() > 0.95


def test_compute_climate_runs_end_to_end_under_healpix_mode():
    world = _world(seed=22, steps=1)
    world.node_cloud_resample_mode = "healpix"
    fields = climate.compute_climate(world, height=30, width=60)
    assert np.all(np.isfinite(fields.humidity_g_kg))
    assert np.all(np.isfinite(fields.precipitation_mm))


@pytest.mark.parametrize("bad", [np.nan, np.inf, 1001.0])
def test_offset_sampler_falls_back_for_nonfinite_and_out_of_range_directions(monkeypatch, bad):
    from app.hydroclimate import _climate_rust

    field = np.arange(8).reshape(2, 4)
    u = np.zeros((2, 4))
    u[0, 0] = bad
    lat = np.array([45., -45.])
    with np.errstate(invalid="ignore"):
        result = climate._sample_at_offset(field, u, np.zeros_like(u), 1.0, lat)
    monkeypatch.setattr(_climate_rust, "can_sample_offset", lambda *args: False)
    with np.errstate(invalid="ignore"):
        expected = climate._sample_at_offset(field, u, np.zeros_like(u), 1.0, lat)
    np.testing.assert_array_equal(result, expected)


def test_climate_native_float32_guards_use_numpy(monkeypatch):
    from app.hydroclimate import _climate_rust

    def unexpected(*_args):
        raise AssertionError("float32 inputs must use NumPy")

    monkeypatch.setattr(_climate_rust, "smooth_along_coast", unexpected)
    monkeypatch.setattr(_climate_rust, "sample_at_offset", unexpected)
    field = np.ones((2, 4), dtype=np.float32)
    ocean = np.ones(field.shape, dtype=bool)
    lat = np.array([45., -45.], dtype=np.float64)
    climate._smooth_along_coast(field, field, ocean, lat, field, field)
    climate._sample_at_offset(field, field, field, 1.0, lat.astype(np.float32))


def test_land_temperature_radiative_scaling_precedes_lapse():
    from app import planet

    world = World(seed=1, solar_multiplier=2.0, greenhouse_optical_depth=1.0, star_temperature_k=4500.0)
    insolation = np.array([0.9, 0.9])
    elevation = np.array([[0.0], [3000.0]])
    ground_gain = planet.surface_spectral_gains(world).ground.raw_gain
    scaled = climate.compute_land_temperature(insolation, elevation, world=world, spectral_gain=ground_gain)
    factor = planet.radiative_factor(world, spectral_gain=ground_gain)
    for i in range(2):
        base = climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insolation[i]
        expected_sea = (base + 273.15) * factor - 273.15
        assert scaled[i, 0] == pytest.approx(expected_sea - climate.LAPSE_RATE_C_PER_KM * elevation[i, 0] / 1000.0)
    # Lapse cooling is not scaled with the radiative factor.
    assert scaled[1, 0] - scaled[0, 0] == pytest.approx(-climate.LAPSE_RATE_C_PER_KM * 3.0)


def test_sample_vegetation_cover_masks_ocean_lake_glacier_and_bare_soil():
    from types import SimpleNamespace

    plate = SimpleNamespace(
        soil_organic_content=np.array([0.8, 0.9, 0.7, 0.6, 0.5]),
        soil_depth=np.array([1.0, 1.0, 1.0, 1.0, 0.0]),
        glacier_depth=np.array([0.0, 0.0, 15.0, 0.0, 0.0]),
    )
    # Monkeypatch-free: supply a tiny fake plate list exposing collect_all_* arrays.
    class _FakePlate:
        def __init__(self, **fields):
            self._fields = fields

        def node_count(self):
            return len(next(iter(self._fields.values())))

        def collect(self, field_name):
            return self._fields[field_name]

    fake = _FakePlate(
        soil_organic_content=plate.soil_organic_content,
        soil_depth=plate.soil_depth,
        glacier_depth=plate.glacier_depth,
    )
    idx = np.array([0, 1, 2, 3, 4])
    is_ocean = np.array([True, False, False, False, False])
    lake_depth = np.array([0.0, 2.0, 0.0, 0.0, 0.0])
    cover = climate.sample_vegetation_cover([fake], idx, is_ocean, lake_depth, (5,))
    # Ocean (0), lake (1), visible glacier >=10m (2), and absent soil (4) are zero; land (3) stays 0.6.
    assert np.array_equal(cover, np.array([0.0, 0.0, 0.0, 0.6, 0.0]))
    # Empty node cloud returns finite zeros without raising.
    assert np.array_equal(climate.sample_vegetation_cover([], None, is_ocean, lake_depth, (5,)), np.zeros(5))


def test_land_temperature_grid_responds_to_vegetation_long_band_and_masks():
    from app import planet

    class _FakePlate:
        def __init__(self, **fields):
            self._fields = fields

        def node_count(self):
            return len(next(iter(self._fields.values())))

        def collect(self, field_name):
            return self._fields[field_name]

    # 5 cells: ocean (0), lake (1), glacier (2), vegetated land (3), bare/zero-soil land (4).
    fake = _FakePlate(
        soil_organic_content=np.array([0.8, 0.9, 0.7, 0.85, 0.0]),
        soil_depth=np.array([1.0, 1.0, 1.0, 1.0, 0.0]),
        glacier_depth=np.array([0.0, 0.0, 15.0, 0.0, 0.0]),
    )
    insolation = np.array([0.9])
    elevation = np.zeros((1, 5))
    is_ocean = np.array([[True, False, False, False, False]])
    lake_depth = np.array([[0.0, 2.0, 0.0, 0.0, 0.0]])
    idx = np.array([[0, 1, 2, 3, 4]])

    w_base = World(seed=3, star_temperature_k=3000.0, ground_albedo_short=0.25, vegetation_albedo_long=0.05)
    w_long = World(seed=3, star_temperature_k=3000.0, ground_albedo_short=0.25, vegetation_albedo_long=0.45)

    # Verify positive cover on cell 3 and zero on masked cells.
    cover = climate.sample_vegetation_cover([fake], idx, is_ocean, lake_depth, elevation.shape)
    assert cover[0, 3] == pytest.approx(0.85)
    assert cover[0, 0] == 0.0 and cover[0, 1] == 0.0 and cover[0, 2] == 0.0 and cover[0, 4] == 0.0

    # Long-band edit must not change usable PAR factor.
    assert planet.vegetation_productivity_factor(w_base) == planet.vegetation_productivity_factor(w_long)

    t_base = climate._compute_land_temperature_grid(w_base, insolation, elevation, is_ocean, lake_depth, idx, [fake])
    t_long = climate._compute_land_temperature_grid(w_long, insolation, elevation, is_ocean, lake_depth, idx, [fake])
    # Vegetated cell (3) cools when vegetation_albedo_long rises; bare/masked cells are identical.
    assert t_long[0, 3] < t_base[0, 3]
    for col in (0, 1, 2, 4):
        assert t_long[0, col] == pytest.approx(t_base[0, col])

    # Immature (zero organic content) world matches bare-ground scalar path exactly.
    immature = _FakePlate(
        soil_organic_content=np.zeros(5),
        soil_depth=np.ones(5),
        glacier_depth=np.zeros(5),
    )
    gains = planet.surface_spectral_gains(w_long)
    t_immature = climate._compute_land_temperature_grid(
        w_long, insolation, elevation, is_ocean, lake_depth, idx, [immature],
    )
    t_scalar = climate.compute_land_temperature(
        insolation, elevation, world=w_long, spectral_gain=gains.ground.raw_gain,
    )
    np.testing.assert_allclose(t_immature, t_scalar)


def test_ocean_temperature_uses_shared_radiative_helper():
    from app import planet

    world = World(seed=1, solar_multiplier=2.0)
    insolation = np.array([0.9, 0.5])
    ocean = climate.compute_ocean_temperature_baseline(insolation, 2, 3, world=world)
    factor = planet.radiative_factor(world)
    base = climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * insolation
    expected = (base + 273.15) * factor - 273.15
    np.testing.assert_allclose(ocean[:, 0], expected)
    np.testing.assert_allclose(ocean[:, 1], expected)


def test_paused_climate_is_not_presented_and_is_not_saved():
    from app import persistence, planet, render_image

    plate = globe_plate("continental", elevation=lambda xyz: np.where(xyz[:, 0] > 0, 600.0, -500.0))
    world = World(
        seed=12, plates=[plate], climate_density=0.5,
        axial_tilt_deg=20.0, obliquity_wobble_deg=10.0, obliquity_wobble_period_years=1000.0,
    )
    fields = climate.compute_climate(world, height=30, width=60)
    climate.publish_climate(world, fields)
    assert fields.forcing is not None
    before_tilt = fields.forcing.effective_axial_tilt_deg
    world.simulate_plate_movement = False
    world.simulate_climate_biomes = False
    step_world(world, 250.0)
    assert world.elapsed_years == 250.0 and world.last_step_years == 250.0
    assert planet.effective_axial_tilt_deg(world) != pytest.approx(before_tilt)
    # What a paused world holds no longer describes it, so no reader shows it (#1295).
    assert climate.climate_availability(world) == "off"
    with pytest.raises(climate.ClimateUnavailable):
        render_image._classify_biome_grid(world)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.climate_cache is None and loaded.climate_cache_step is None
    loaded.simulate_climate_biomes = True
    assert climate.climate_availability(loaded) == "pending"


def test_sample_elevation_with_independent_indices_only_samplers(monkeypatch):
    from types import SimpleNamespace
    from app import node_sampling
    from .quad_fixtures import quad_plate

    class FixtureSampler:
        def __init__(self, order):
            self.order = np.array(order)

        def indices(self, xyz):
            assert xyz.shape == (4, 3)
            return self.order

    plate = quad_plate(1, elevation=np.array([10., 20., 30., 40.]))
    hydro = SimpleNamespace(points=np.eye(3), is_ocean=np.array([True, False, False]), is_sea=np.array([False, False, True]))
    world = World(seed=1, plates=[plate], hydrology_cache=hydro)
    monkeypatch.setattr(node_sampling, "current_sampler", lambda *_: FixtureSampler([3, 1, 1, 0]))
    monkeypatch.setattr(node_sampling, "snapshot_sampler", lambda *_: FixtureSampler([0, 2, 1, 2]))
    xyz = np.tile([1., 0., 0.], (2, 2, 1))
    elevation, ocean, _, _, sea = climate._sample_elevation_and_crust(world, xyz)
    np.testing.assert_array_equal(elevation, [[40., 20.], [20., 10.]])
    np.testing.assert_array_equal(ocean, [[True, False], [False, False]])
    np.testing.assert_array_equal(sea, [[False, True], [False, True]])
    assert world.node_position_tree_cache is None


@pytest.mark.parametrize("mode", ["kdtree", "healpix"])
def test_sample_elevation_resize_discards_inactive_mode_index(mode):
    from .quad_fixtures import node_points, quad_plate

    plate = quad_plate(1, rows=range(3), n=240)
    world = World(seed=0, plates=[plate], node_cloud_resample_mode=mode)
    xyz = node_points(plate).reshape(3, 4, 3)
    climate._sample_elevation_and_crust(world, xyz)
    world.node_cloud_resample_mode = "kdtree" if mode == "healpix" else "healpix"
    world.plates = [quad_plate(2)]
    climate._sample_elevation_and_crust(world, xyz)
    assert (world.node_position_tree_cache if mode == "kdtree" else world.node_healpix_index_cache) is None
    world.plates = [quad_plate(3, rows=range(3), n=240, frame=np.diag([-1., -1., 1.]))]
    world.node_cloud_resample_mode = mode
    actual = climate._sample_elevation_and_crust_with_indices(world, xyz)[5]
    fresh = World(seed=0, plates=world.plates, node_cloud_resample_mode=mode)
    np.testing.assert_array_equal(actual, climate._sample_elevation_and_crust_with_indices(fresh, xyz)[5])
