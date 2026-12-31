import numpy as np
import pytest

from app import initial_terrain
from app.world import World

from .quad_fixtures import quad_plate


def test_lowland_spherical_relief_tapers_at_coasts_and_highlands_without_flooding_land():
    elevation = np.array([0.0, 1.0, 200.0, 400.0, 1_400.0, 3_200.0, 5_000.0, 6_000.0])
    noise_sample = np.array([-1.0, -1.0, -1.0, -10.0, 1.0, 1.0, 1.0, 1.0])
    eligible = np.ones(len(elevation), dtype=bool)
    eligible[0] = eligible[-1] = False

    gain = initial_terrain._lowland_relief_gain(elevation, 0.0, noise_sample, eligible)

    assert gain[0] == 0.0  # Sea-level cells are not eligible.
    assert elevation[1] + gain[1] > 0.0  # Negative noise cannot flood the cell.
    assert gain[2] == pytest.approx(-LOWLAND_COAST_EXPECTED_M)
    assert gain[3] == pytest.approx(-400.0 + 1e-6)  # The hard land-mask bound is enforced.
    assert gain[4] == pytest.approx(initial_terrain.LOWLAND_RELIEF_AMPLITUDE_M)
    assert 0.0 < gain[5] < initial_terrain.LOWLAND_RELIEF_AMPLITUDE_M
    assert gain[6] == 0.0
    assert gain[7] == 0.0
    assert np.all(elevation[eligible] + gain[eligible] > 0.0)


LOWLAND_COAST_EXPECTED_M = initial_terrain.LOWLAND_RELIEF_AMPLITUDE_M * (0.5**2 * (3.0 - 2.0 * 0.5))


def _lowland_world(seed: int) -> World:
    plate = quad_plate(
        0,
        "continental",
        columns=range(8),
        elevation=np.array([100.0, 500.0, 1_000.0, 1_400.0, 2_500.0, 5_000.0, -200.0, 600.0]),
    )
    return World(seed=seed, plates=[plate])


def test_lowland_spherical_relief_is_seed_stable_bounded_and_only_changes_lowland_land():
    first = _lowland_world(31)
    second = _lowland_world(31)
    other_seed = _lowland_world(32)
    before = first.plates[0].collect("elevation").copy()

    initial_terrain.apply_lowland_spherical_relief(first)
    initial_terrain.apply_lowland_spherical_relief(second)
    initial_terrain.apply_lowland_spherical_relief(other_seed)

    changed = first.plates[0].collect("elevation")
    same_seed = second.plates[0].collect("elevation")
    different_seed = other_seed.plates[0].collect("elevation")
    assert np.array_equal(changed, same_seed)
    assert not np.array_equal(changed, different_seed)
    assert changed[6] == before[6]  # Ocean is untouched.
    assert changed[5] == before[5]  # The taper is zero at 5 km.
    assert np.any(changed != before)
    assert np.array_equal(changed > 0.0, before > 0.0)  # The initial coastline is fixed.
    assert np.max(np.abs(changed[:6] - before[:6])) <= initial_terrain.LOWLAND_RELIEF_AMPLITUDE_M


def test_river_bootstrap_cuts_through_a_wet_pit_and_keeps_the_notch(monkeypatch):
    # The zero-duration bootstrap had no time to carve or fill, so every pit ended a river and
    # most generated land drained to closed sinks (#218). With the drainage history it breaches
    # a shallow pit in a wet climate, and the notch persists for the first step.
    from app.hydroclimate import climate, hydrology

    monkeypatch.setattr(hydrology, "BREACH_DEPRESSIONS_ENABLED", True)
    elevation = np.full(40, 100.0)
    elevation[0:15] = -100.0
    elevation[28:31] = 80.0
    plate = quad_plate(0, "continental", columns=np.arange(40) - 20, elevation=elevation)
    world = World(seed=0, plates=[plate])
    real = climate.compute_climate

    def wet(*args, **kwargs):
        fields = real(*args, **kwargs)
        fields.precipitation_mm[:] = 2000.0
        fields.air_temperature_c[:] = 10.0
        fields.ocean_temperature_c[:] = 10.0
        return fields

    monkeypatch.setattr(climate, "compute_climate", wet)
    initial_terrain.initialize_river_channels(world)

    notch = plate.collect("breach_notch_depth_m")
    assert notch.max() == pytest.approx(20.0)
    assert plate.collect("lake_depth")[28:31].max() == 0.0
    flow = world.hydrology_cache.flow_target
    node = 30
    for _ in range(40):
        if flow[node] < 0:
            break
        node = flow[node]
    assert world.hydrology_cache.is_ocean[node]


def test_supplied_inventory_preserves_bare_summit_and_ice_and_rebalances_water(monkeypatch):
    from app.hydroclimate import climate, eustasy
    from app.world import finish_generation

    bed = np.full(40, 3000.)
    bed[:15] = -100.
    plate = quad_plate(0, "continental", columns=np.arange(40) - 20, elevation=bed)
    depth = np.zeros(40)
    depth[20] = 400.
    plate.set_fields_on_plate(glacier_depth=depth)
    world = World(seed=0, plates=[plate], climate_density=.5)
    real = climate.compute_climate

    def cold(*args, **kwargs):
        fields = real(*args, **kwargs)
        fields.air_temperature_c[:] = -15.
        return fields

    monkeypatch.setattr(climate, "compute_climate", cold)
    list(finish_generation(world, "Supplied inventory", initialize_rivers=True, supplied_ice=True))
    np.testing.assert_array_equal(plate.collect("glacier_depth"), depth)
    residual = eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]
    assert abs(residual) <= eustasy.solver_tolerance_m3(world)


def test_generated_mountain_seed_uses_node_air_before_routing(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import patch
    from app.hydroclimate import climate, hydrology

    # The same -2 C climate cell spans both summits. Only the higher
    # summit crosses the -3 C threshold after the bed correction (#1485).
    plate = quad_plate(0, "continental", columns=range(2), elevation=np.array([2500., 3100.]))
    world = World(seed=0, plates=[plate], climate_density=.5)
    shape = (12, 24)
    fields = SimpleNamespace(
        lat_deg=np.linspace(82.5, -82.5, 12), elevation_m=np.full(shape, 2500.),
        precipitation_mm=np.zeros(shape), is_ocean=np.zeros(shape, dtype=bool),
        air_temperature_c=np.full(shape, -2.), land_temperature_c=np.full(shape, -2.),
        ocean_temperature_c=np.zeros(shape),
    )
    monkeypatch.setattr(climate, "compute_climate", lambda *args, **kwargs: fields)
    # Routing redistributes the initial ice, so inspect its input.
    with patch.object(hydrology, "compute_hydrology", side_effect=StopIteration) as route, pytest.raises(StopIteration):
        initial_terrain.initialize_river_channels(world)
    np.testing.assert_allclose(route.call_args.kwargs["glacier_temperature_at_nodes"], [-2., -6.5])
    np.testing.assert_array_equal(plate.collect("glacier_depth"), [0., 150.])
