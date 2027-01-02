import numpy as np
from app import planet
from app.hydroclimate import geology, volcanism
from app.hydroclimate.erosion import ErosionResult
from app.hydroclimate.geology import ResourceFormationInputs
from app.hydroclimate.hydrology import HydrologyFields
from app.world import World

from .quad_fixtures import block_keys, node_points, quad_plate


def _plate(theta, elevation):
    """One continental row of cells, one per entry of `theta` (only its length matters)."""
    return quad_plate(0, "continental", columns=range(len(theta)), elevation=np.asarray(elevation, dtype=float))


def _world_and_routing(plate, is_ocean, water_deposited):
    n = plate.node_count()
    points = node_points(plate)
    hydro = HydrologyFields(
        points=points,
        elevation=plate.collect("elevation").copy(),
        is_ocean=np.asarray(is_ocean, dtype=bool),
        neighbor_idx=np.zeros((n, 1), dtype=int),
        flow_target=np.full(n, -1),
        flow_accum=np.zeros(n),
        water_deposited=np.asarray(water_deposited, dtype=float),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1),
        is_river=np.zeros(n, dtype=bool),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[plate],
    )
    world = World(seed=0, plates=[plate])
    return world, hydro


def _erosion_result(
    points, elevation, slope=None, rain=None, river=None, weathering=None, sediment_deposited=None,
    is_river_depositing=None, temperature_c=None, precipitation_mm=None,
):
    n = len(points)
    zeros = np.zeros(n)
    return ErosionResult(
        points=points,
        elevation=np.asarray(elevation, dtype=float),
        slope=zeros if slope is None else np.asarray(slope, dtype=float),
        rain=zeros if rain is None else np.asarray(rain, dtype=float),
        river=zeros if river is None else np.asarray(river, dtype=float),
        weathering=zeros if weathering is None else np.asarray(weathering, dtype=float),
        sediment_deposited=zeros if sediment_deposited is None else np.asarray(sediment_deposited, dtype=float),
        is_river_depositing=np.zeros(n, dtype=bool) if is_river_depositing is None else np.asarray(is_river_depositing, dtype=bool),
        net_elevation_change_m=zeros,
        temperature_c=zeros if temperature_c is None else np.asarray(temperature_c, dtype=float),
        precipitation_mm=zeros if precipitation_mm is None else np.asarray(precipitation_mm, dtype=float),
    )


def _apply(world: World, years: float, inputs: ResourceFormationInputs | None) -> None:
    geology.apply_resource_formation(
        years,
        inputs,
        distance_to_land=world.distance_from_land_approx,
        planet_radius_km=planet.radius_km(world),
        vegetation_productivity_multiplier=planet.vegetation_productivity_factor(world).multiplier,
    )


def test_apply_resource_formation_noop_when_hydrology_cache_missing():
    plate = _plate([0.0], [200.0])
    world = World(seed=0, plates=[plate])  # hydrology_cache defaults to None
    result = _erosion_result(node_points(plate), [200.0], weathering=[5.0])
    inputs = ResourceFormationInputs.from_step(result, world.hydrology_cache)
    assert inputs is None
    _apply(world, years=1_000_000, inputs=inputs)
    assert plate.collect("soil_depth")[0] == 0.0
    assert world.plates[0].collect("coal_deposit_m")[0] == 0.0


def test_coal_accumulates_fastest_in_carboniferous_forest_conditions():
    # node0: warm/very wet/flat/low -- Carboniferous Forest. node1: cooler/flat/low -- plain
    # Wetland. node2: warm/very wet but steep -- neither.
    theta = [-0.001, 0.0, 0.001]
    plate = _plate(theta, elevation=[5.0, 5.0, 5.0])
    world, hydro = _world_and_routing(plate, is_ocean=[False, False, False], water_deposited=[0.0, 0.0, 0.0])
    points = node_points(plate)
    result = _erosion_result(
        points, elevation=[5.0, 5.0, 5.0],
        slope=[0.0001, 0.0001, 0.05],
        temperature_c=[25.0, 10.0, 25.0],
        precipitation_mm=[2500.0, 1500.0, 2500.0],
    )

    _apply(world, years=10_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    coal = world.plates[0].collect("coal_deposit_m")
    assert coal[0] > coal[1] > 0.0
    assert coal[2] == 0.0


def test_coal_deposit_is_monotonic_across_repeated_steps():
    plate = _plate([0.0], elevation=[5.0])
    world, hydro = _world_and_routing(plate, is_ocean=[False], water_deposited=[0.0])
    points = node_points(plate)
    result = _erosion_result(points, elevation=[5.0], slope=[0.0001], temperature_c=[25.0], precipitation_mm=[2500.0])

    prior = 0.0
    for _ in range(5):
        _apply(world, years=5_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))
        current = float(world.plates[0].collect("coal_deposit_m")[0])
        assert current >= prior
        prior = current
    assert prior > 0.0
    assert prior <= geology.MAX_COAL_DEPOSIT_M


def test_oil_gas_forms_only_on_shelf_water_and_is_boosted_near_a_river_mouth():
    # A land cluster of three cells, a shelf ocean cell one cell (~135 km) east of it (inside
    # SHELF_RANGE_RAD), a second shelf cell one cell north of it with heavy river-mouth inflow,
    # and a deep ocean cell far outside shelf range. In node order: land x3, the east shelf
    # cell, the north shelf cell, the deep cell.
    keys = np.concatenate([block_keys(range(4), [0]), block_keys([0, 20], [1])])
    elevation = [200.0, 200.0, 200.0, -50.0, -50.0, -3000.0]
    plate = quad_plate(0, "continental", keys=keys, elevation=np.array(elevation))
    is_ocean = [False, False, False, True, True, True]
    water_deposited = [0.0, 0.0, 0.0, 0.0, 10.0, 0.0]
    world, hydro = _world_and_routing(plate, is_ocean, water_deposited)
    points = node_points(plate)
    result = _erosion_result(points, elevation=elevation)

    _apply(world, years=10_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    oil_gas = world.plates[0].collect("oil_gas_deposit_m")
    assert oil_gas[0] == 0.0  # land
    assert oil_gas[5] == 0.0  # deep, off-shelf
    assert oil_gas[3] > 0.0  # ordinary shelf water
    assert oil_gas[4] > oil_gas[3]  # boosted by the river-mouth inflow
    assert oil_gas[4] <= geology.MAX_OIL_GAS_DEPOSIT_M


def test_step_keeps_physical_discharge_when_the_routing_cache_is_replaced():
    plate = _plate([0., 0.01], [100., -10.])
    world, hydro = _world_and_routing(plate, [False, True], [0., 0.])
    hydro.discharge_m3_s = np.array([0., geology.OIL_GAS_RIVER_REFERENCE_M3_S])
    result = _erosion_result(hydro.points, hydro.elevation)
    inputs = ResourceFormationInputs.from_step(result, hydro)
    hydro.discharge_m3_s = np.zeros(2)
    world.hydrology_cache = hydro

    _apply(world, 1_000_000, inputs)
    np.testing.assert_allclose(plate.collect("oil_gas_deposit_m"), [
        0., geology.OIL_GAS_BASE_RATE_M_PER_MYR + geology.OIL_GAS_RIVER_BOOST_RATE_M_PER_MYR,
    ])


def test_explicit_routing_controls_river_mouth_and_soil_in_solve_order():
    land = quad_plate(1, "continental", columns=[0], elevation=np.array([200.]))
    shelf = quad_plate(2, "oceanic", columns=[1, 2], elevation=np.array([-50., -50.]))
    world = World(seed=0, plates=[land, shelf])
    # Routing visited the shelf first. No hydrology cache or full hydrology solve is needed.
    points = np.vstack([node_points(shelf), node_points(land)])
    result = _erosion_result(points, [-50., -50., 200.], weathering=[0., 0., 2.])
    inputs = ResourceFormationInputs(
        result, [shelf, land], np.array([True, True, False]), np.empty((3, 0), dtype=int),
        np.array([geology.OIL_GAS_RIVER_REFERENCE_M3_S / 2, 0., 0.]),
    )
    _apply(world, 1_000_000, inputs)

    np.testing.assert_allclose(shelf.collect("oil_gas_deposit_m"), [
        geology.OIL_GAS_BASE_RATE_M_PER_MYR + 0.5 * geology.OIL_GAS_RIVER_BOOST_RATE_M_PER_MYR, 0.,
    ])
    np.testing.assert_allclose(land.collect("soil_depth"), [2 * geology.SOIL_WEATHERING_TO_REGOLITH])
    assert not shelf.collect("soil_depth").any()
    assert not land.collect("oil_gas_deposit_m").any()


def test_oil_gas_shelf_width_scales_with_planet_radius():
    keys = np.concatenate([block_keys(range(4), [0]), block_keys([0, 20], [1])])
    elevation = [200.0, 200.0, 200.0, -50.0, -50.0, -3000.0]
    plate = quad_plate(0, "continental", keys=keys, elevation=np.array(elevation))
    is_ocean = [False, False, False, True, True, True]
    water_deposited = [0.0, 0.0, 0.0, 0.0, 10.0, 0.0]
    world, hydro = _world_and_routing(plate, is_ocean, water_deposited)
    world.planet_radius_km = 2.0 * planet.EARTH_RADIUS_KM
    points = node_points(plate)
    result = _erosion_result(points, elevation=elevation)

    _apply(world, years=10_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    oil_gas = world.plates[0].collect("oil_gas_deposit_m")
    assert oil_gas[3] == 0.0  # 200 km shelf is a smaller angle on 2 R, so this cell is open ocean


def test_soil_depth_rises_from_weathering_and_deposition_and_falls_from_erosion():
    plate = _plate([0.0, 0.01], elevation=[500.0, 500.0])
    world, hydro = _world_and_routing(plate, is_ocean=[False, False], water_deposited=[0.0, 0.0])
    points = node_points(plate)
    # node0: gentle weathering + floodplain deposition, no fast erosion -- soil should build up.
    # node1: heavy rain+river erosion, no weathering/deposition -- soil should stay at 0 (can't
    # go negative) and definitely not exceed node0's.
    result = _erosion_result(
        points, elevation=[500.0, 500.0],
        weathering=[5.0, 0.0], sediment_deposited=[3.0, 0.0], rain=[0.0, 50.0], river=[0.0, 50.0],
        temperature_c=[20.0, 20.0], precipitation_mm=[800.0, 800.0],
    )

    _apply(world, years=1_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    soil = world.plates[0].collect("soil_depth")
    assert soil[0] > 0.0
    assert soil[1] == 0.0
    assert soil[0] <= geology.MAX_SOIL_DEPTH_M


def test_riparian_boost_reaches_depositing_node_and_its_bank_neighbor_but_not_further():
    # 3 nodes, all identical (cool, modest-rain) climate so any difference is purely the
    # riparian boost, not the ordinary precipitation/temperature productivity term. node0 is a
    # slow, big river actively depositing (erosion.is_river_depositing); node1 is node0's own
    # neighbor (a "bank" node) but not itself depositing; node2 neighbors node1, not node0, so
    # the boost shouldn't reach it at all.
    theta = [0.0, 0.001, 0.002]
    plate = _plate(theta, elevation=[100.0, 100.0, 100.0])
    points = node_points(plate)
    n = len(points)
    hydro = HydrologyFields(
        points=points,
        elevation=plate.collect("elevation").copy(),
        is_ocean=np.zeros(n, dtype=bool),
        neighbor_idx=np.array([[1], [0], [1]]),
        flow_target=np.full(n, -1),
        flow_accum=np.zeros(n),
        water_deposited=np.zeros(n),
        filled_elevation=np.zeros(n),
        spill_target=np.full(n, -1),
        is_river=np.zeros(n, dtype=bool),
        lake_depth=np.zeros(n),
        glacier_depth=np.zeros(n),
        plates_in_order=[plate],
    )
    world = World(seed=0, plates=[plate])

    result = _erosion_result(
        points, elevation=[100.0, 100.0, 100.0],
        temperature_c=[9.0, 9.0, 9.0], precipitation_mm=[800.0, 800.0, 800.0],
        is_river_depositing=[True, False, False],
    )
    _apply(world, years=2_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    organic = world.plates[0].collect("soil_organic_content")
    # Same base climate everywhere, so any ordering here is purely the riparian boost: the
    # depositing node itself grows the richest, its bank neighbor a real but smaller boost,
    # and node2 (not adjacent to the depositing node at all) is unaffected by either.
    assert organic[0] > organic[1] > organic[2]


def test_soil_zeroed_over_ocean():
    plate = _plate([0.0], elevation=[-500.0])
    world, hydro = _world_and_routing(plate, is_ocean=[True], water_deposited=[0.0])
    points = node_points(plate)
    result = _erosion_result(points, elevation=[-500.0], weathering=[10.0], sediment_deposited=[10.0])

    _apply(world, years=1_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))

    plate = world.plates[0]
    assert plate.collect("soil_depth")[0] == 0.0
    assert plate.collect("soil_mineral_content")[0] == 0.0
    assert plate.collect("soil_organic_content")[0] == 0.0


def test_soil_organic_content_relaxes_toward_productivity_and_mineral_toward_deposit():
    theta = [0.0]
    plate = _plate(theta, elevation=[100.0])
    # Seed a real mineral_deposit_m and enough soil_depth to hold content, so the relaxation
    # target/gate are both meaningfully nonzero.
    plate.set_fields_on_plate(mineral_deposit_m=np.full(1, volcanism.MAX_MINERAL_DEPOSIT_M), soil_depth=np.ones(1))
    world, hydro = _world_and_routing(plate, is_ocean=[False], water_deposited=[0.0])
    points = node_points(plate)
    # Warm and wet -- productivity (and so the organic-content target) saturates near 1.0.
    result = _erosion_result(points, elevation=[100.0], temperature_c=[25.0], precipitation_mm=[2500.0], weathering=[0.1])

    organic_prev, mineral_prev = 0.0, 0.0
    for _ in range(20):
        _apply(world, years=2_000_000, inputs=ResourceFormationInputs.from_step(result, hydro))
        organic = float(world.plates[0].collect("soil_organic_content")[0])
        mineral = float(world.plates[0].collect("soil_mineral_content")[0])
        assert organic >= organic_prev
        assert mineral >= mineral_prev
        organic_prev, mineral_prev = organic, mineral

    assert 0.0 < organic_prev <= 1.0
    assert 0.0 < mineral_prev <= 1.0


def test_seed_initial_soil_is_noop_at_zero_maturity():
    plate = _plate([0.0, 0.01], elevation=[500.0, -500.0])
    geology.seed_initial_soil([plate], seed=1, initial_soil_maturity=0.0)
    assert np.all(plate.collect("soil_depth") == 0.0)
    assert np.all(plate.collect("soil_organic_content") == 0.0)


def test_seed_initial_soil_seeds_land_only_at_full_maturity():
    plate = _plate([0.0, 0.01], elevation=[500.0, -500.0])
    geology.seed_initial_soil([plate], seed=1, initial_soil_maturity=1.0)
    soil = plate.collect("soil_depth")
    assert soil[0] > 0.0  # land
    assert soil[1] == 0.0  # ocean, untouched
    assert 0.0 < plate.collect("soil_organic_content")[0] <= 1.0
    assert 0.0 < plate.collect("soil_mineral_content")[0] <= 1.0


def test_apply_resource_formation_applies_productivity_modifier_after_clip():
    from app.hydroclimate import biomes

    # Node 0: depositing land with climate productivity 0.90 + riparian boost 0.35 -> clipped to 1.0
    # Node 1: ocean (soil_depth and soil_organic_content stay masked to 0.0)
    plate = _plate([0.0, 0.01], elevation=[500.0, -500.0])
    w, hydro = _world_and_routing(plate, is_ocean=[False, True], water_deposited=[0.0, 0.0])
    w.vegetation_albedo_short = 0.40  # q = (1 - 0.40)/(1 - 0.10) = 2/3 -> L(q) = 0.80
    result = _erosion_result(
        node_points(plate),
        elevation=[500.0, -500.0],
        precipitation_mm=[biomes.HUMID_MM, biomes.HUMID_MM],
        temperature_c=[0.90 * biomes.TROPICAL_TEMP_C, 0.90 * biomes.TROPICAL_TEMP_C],
        is_river_depositing=[True, False],
    )
    _apply(w, 1_000_000.0, ResourceFormationInputs.from_step(result, hydro))
    soil = w.plates[0].collect("soil_depth")
    organic = w.plates[0].collect("soil_organic_content")
    # Post-clip 1.0 * 0.80 = 0.80 (pre-clip multiplication would saturate at 1.0).
    assert np.isclose(soil[0], geology.SOIL_ORGANIC_RATE_M_PER_MYR * 0.80)
    expected_org = 0.80 * (1.0 - np.exp(-geology.SOIL_ORGANIC_RELAX_RATE_PER_MYR))
    assert np.isclose(organic[0], expected_org)
    assert soil[1] == 0.0
    assert organic[1] == 0.0


def test_apply_resource_formation_uses_explicit_distance_callback_without_world():
    # Two ocean cells: node 0 is within shelf range on an 8,000 km planet, node 1 is outside.
    plate = _plate([0.0, 0.01], elevation=[-50.0, -50.0])
    points = node_points(plate)
    result = _erosion_result(points, elevation=[-50.0, -50.0])
    inputs = ResourceFormationInputs(
        result, [plate], np.array([True, True]), np.empty((2, 0), dtype=int), np.zeros(2),
    )
    seen = []

    def stub_distance(pts: np.ndarray) -> np.ndarray:
        seen.append(pts.copy())
        return np.array([geology.SHELF_RANGE_KM / 8000.0 * 0.9, geology.SHELF_RANGE_KM / 8000.0 * 1.1])

    geology.apply_resource_formation(
        1_000_000.0,
        inputs,
        distance_to_land=stub_distance,
        planet_radius_km=8000.0,
        vegetation_productivity_multiplier=1.0,
    )

    assert len(seen) == 1
    np.testing.assert_array_equal(seen[0], points)
    oil_gas = plate.collect("oil_gas_deposit_m")
    assert np.isclose(oil_gas[0], geology.OIL_GAS_BASE_RATE_M_PER_MYR)
    assert oil_gas[1] == 0.0
