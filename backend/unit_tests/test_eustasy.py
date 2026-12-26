"""Eustatic sea level (`app.hydroclimate.eustasy`): `World.sea_level_m` re-solved each step from a
conserved ocean water volume against the world's hypsometry."""

import numpy as np
import pytest
from scipy.spatial import cKDTree

from app.elevation_lines import line_spacing_rad
from app.hydroclimate import eustasy, hydrology, ice_sheet
from app.plates import collect_all_accounting_areas_m2
from app.world import World, generate_world, step_world

from .quad_fixtures import quad_plate


def test_total_water_volume_is_monotonic_and_area_weighted():
    z = np.array([-4000.0, -1000.0, -200.0, 50.0, 800.0])
    area = np.array([1.0, 2.0, 3.0, 4.0, 5.0])
    # Only the nodes below the datum contribute, each its own depth times its own area.
    assert eustasy.total_water_volume_m3(z, area, 0.0) == 4000.0 + 2 * 1000.0 + 3 * 200.0
    assert eustasy.total_water_volume_m3(z, area, -300.0) == 3700.0 + 2 * 700.0
    assert eustasy.total_water_volume_m3(z, area, -5000.0) == 0.0
    # Strictly increasing in sea level.
    levels = np.linspace(-4000.0, 1000.0, 50)
    w = [eustasy.total_water_volume_m3(z, area, h) for h in levels]
    assert np.all(np.diff(w) >= 0.0)


def test_solve_sea_level_inverts_total_water_volume():
    rng = np.random.default_rng(0)
    z = np.sort(rng.uniform(-6000.0, 3000.0, 500))
    area = rng.uniform(0.8e9, 1.2e9, 500)
    for target_level in (-3000.0, -500.0, 0.0, 250.0):
        w = eustasy.total_water_volume_m3(z, area, target_level)
        solved = eustasy.solve_sea_level(z, area, w)
        assert abs(solved - target_level) < 1.0


def test_moving_water_onto_smaller_cells_keeps_its_volume():
    """Issue #257: the budget is a volume, so the same water over cells of a different size
    stands at the level that volume actually reaches -- the node count alone doesn't decide it."""
    z = np.full(4, -100.0)
    big = np.full(4, 2.0e9)
    budget = eustasy.total_water_volume_m3(z, big, 0.0)
    # The same basin retiled into cells half the area: the same water now stands twice as deep.
    assert eustasy.solve_sea_level(z, big / 2.0, budget) == pytest.approx(100.0, abs=1.0)


def test_deepening_the_ocean_basins_drops_sea_level():
    """The whole point: move crust down (a spreading basin) and the same water volume no
    longer reaches as high -- sea level falls, handing dry land back as freeboard."""
    world = generate_world(seed=555, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    eustasy.update_sea_level(world)
    sea_before = world.sea_level_m

    for plate in world.plates:
        if plate.crust_type != "oceanic":
            continue
        plate.set_fields_on_plate(elevation=plate.collect("elevation") - 800.0)
    eustasy.update_sea_level(world)

    assert world.sea_level_m < sea_before - 50.0
    # Water volume itself is unchanged -- only where it sits.
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) == \
        pytest.approx(world.ocean_water_volume_m3, rel=1e-6)


def test_generate_world_snapshots_the_budget_and_keeps_sea_level_at_zero():
    world = generate_world(seed=7, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    assert world.ocean_water_volume_m3 is not None
    assert world.sea_level_m == 0.0  # the flat starting datum
    # Re-solving an unchanged world reproduces the same level (the solve is the exact inverse).
    eustasy.update_sea_level(world)
    assert abs(world.sea_level_m) < 1.0


def test_initialize_water_budget_snapshots_reference_once():
    world = generate_world(seed=5, num_plates=6, node_density=0.3, cratons_first=False)
    assert world.reference_water_volume_m3 == pytest.approx(world.ocean_water_volume_m3)
    original = world.reference_water_volume_m3
    world.reference_water_volume_m3 = 2.0 * original
    eustasy.initialize_water_budget(world)
    assert world.reference_water_volume_m3 == pytest.approx(2.0 * original)


def test_set_sea_level_via_water_budget_is_conserved_across_a_step():
    world = generate_world(seed=9, num_plates=8, continental_fraction=0.5, node_density=0.3)
    world.simulate_plate_movement = False
    world.simulate_climate_biomes = False

    eustasy.set_sea_level_via_water_budget(world, 120.0)
    assert world.sea_level_m == 120.0
    budget = world.ocean_water_volume_m3

    step_world(world, years=1_000_000)
    # Nothing moved (both sims off), so the level and the budget both hold.
    assert abs(world.sea_level_m - 120.0) < 1.0
    assert world.ocean_water_volume_m3 == budget


class _FakeHydrologyCache:
    """Just enough of `HydrologyFields` for `eustasy._ocean_connected_mask` to work with:
    `points` (only its length is consulted), `neighbor_idx` (the actual connectivity graph),
    and `is_ocean` (the seed `_seeded_connected_mask` anchors to -- see that function's own
    docstring for why a fixed seed, not a fresh "largest wins" pass, is what the eustasy solve
    needs). Lets the connectivity-aware path be exercised without spinning up a real `World`/
    plate tectonics run."""

    def __init__(self, n: int, neighbor_idx: np.ndarray, is_ocean: np.ndarray):
        self.points = np.zeros((n, 3))
        self.neighbor_idx = neighbor_idx
        self.is_ocean = is_ocean


def _ring_neighbors(indices: list[int]) -> list[tuple[int, int]]:
    """Every consecutive (wraparound) pair in `indices` -- builds one connected ring
    component, isolated from any other index range that gets its own separate ring."""
    return [(indices[i], indices[(i + 1) % len(indices)]) for i in range(len(indices))]


def _make_fake_world_with_two_below_sea_level_rings():
    """20 nodes, three disjoint rings, no edges crossing between them: a 10-node "ocean" ring
    at -100 m, a 5-node "closed pit" ring at -500 m (below sea level, but never connected to
    the ocean ring), and a 5-node "land" ring at +50 m -- a minimal fixture for
    `connected_ocean_mask` to draw exactly the distinction this module's whole fix is about:
    the pit is below sea level but isn't the ocean, so its own volume shouldn't count as free
    ocean depth (see eustasy.py's own module docstring). Every node has unit area."""
    n = 20
    elevations = np.concatenate([np.full(10, -100.0), np.full(5, -500.0), np.full(5, 50.0)])
    edges = _ring_neighbors(list(range(0, 10))) + _ring_neighbors(list(range(10, 15))) + _ring_neighbors(list(range(15, 20)))
    neighbor_idx = np.full((n, 2), -1, dtype=np.int64)
    fill = np.zeros(n, dtype=np.int64)
    for a, b in edges:
        neighbor_idx[a, fill[a]] = b
        neighbor_idx[b, fill[b]] = a
        fill[a] += 1
        fill[b] += 1
    # The seed is last step's own real `is_ocean` -- the 10-node ring is the only component
    # ever actually classified ocean; the pit is deliberately left out of it, exactly like a
    # real save's `hydrology_cache.is_ocean` would leave out a genuine closed basin.
    is_ocean = np.zeros(n, dtype=bool)
    is_ocean[:10] = True
    world = type("FakeWorld", (), {})()
    world.hydrology_cache = _FakeHydrologyCache(n, neighbor_idx, is_ocean)
    return world, elevations, np.ones(n)


def test_ocean_water_volume_excludes_a_disconnected_below_sea_level_pit():
    world, elevations, areas = _make_fake_world_with_two_below_sea_level_rings()
    sea_level_m = 0.0

    # The bare formula (what the old code used) double-books the closed pit's own volume.
    assert eustasy.total_water_volume_m3(elevations, areas, sea_level_m) == 10 * 100.0 + 5 * 500.0
    # The connectivity-aware one counts only the actual (connected) ocean ring.
    assert eustasy.ocean_water_volume_m3(world, elevations, areas, sea_level_m) == 10 * 100.0


def test_solve_sea_level_connected_ignores_the_pits_volume():
    world, elevations, areas = _make_fake_world_with_two_below_sea_level_rings()
    # A water budget that would exactly float the ocean ring at -20 m, ignoring the pit.
    target_level = -20.0
    ocean_only_budget = 10 * (target_level - (-100.0))
    solved = eustasy._solve_sea_level_connected(world, elevations, areas, ocean_only_budget)
    assert abs(solved - target_level) < 1.0
    # The same budget fed to the bare (connectivity-oblivious) solver reads as a much lower
    # level, since it also expects to have filled the pit "for free" along the way.
    naive = eustasy.solve_sea_level(elevations, areas, ocean_only_budget)
    assert naive < solved - 1.0


def test_warm_bracket_matches_the_cold_solve():
    # The march's warm-started bisection converges to the same level (and mask) as the
    # full-range solve, and a stale bracket falls back instead of solving wrong (#806).
    world, elevations, areas = _make_fake_world_with_two_below_sea_level_rings()
    target_level = -20.0
    ocean_only_budget = 10 * (target_level - (-100.0))
    cold = eustasy._solve_sea_level_connected(world, elevations, areas, ocean_only_budget)
    warm = eustasy._solve_sea_level_connected(
        world, elevations, areas, ocean_only_budget, bracket=(target_level - 25.0, target_level + 25.0)
    )
    assert warm == pytest.approx(cold, abs=2.0)
    assert np.array_equal(
        eustasy._ocean_connected_mask(world, elevations, warm, areas),
        eustasy._ocean_connected_mask(world, elevations, cold, areas),
    )
    stale = eustasy._solve_sea_level_connected(
        world, elevations, areas, ocean_only_budget, bracket=(1000.0, 2000.0)
    )
    assert stale == pytest.approx(cold, abs=2.0)


def test_flood_levels_reproduce_the_seeded_mask_at_every_level():
    # #147: one flood from the seed must give the union-find's mask at any candidate level,
    # on an asymmetric k-NN table with padding, tied elevations and a seedless component.
    rng = np.random.default_rng(147)
    for n, k, seed_share in ((1, 1, 1.0), (60, 3, 0.05), (300, 6, 0.3), (300, 4, 0.0)):
        neighbor_idx = rng.integers(-1, n, size=(n, k))
        elevations = rng.normal(0.0, 1000.0, n).round(-2)
        seed = rng.random(n) < seed_share
        levels = eustasy._seeded_flood_levels(elevations, neighbor_idx, seed)
        for h in (-1e9, *np.unique(elevations)[::7], 12.5, 1e9):
            expected = eustasy._seeded_connected_mask(elevations, h, neighbor_idx, seed)
            assert np.array_equal(levels <= h, expected)
        # A caller's prebuilt edge lists (the glacier march's) give the same flood.
        prebuilt = eustasy.flood_adjacency(neighbor_idx)
        assert np.array_equal(eustasy._seeded_flood_levels(elevations, neighbor_idx, seed, prebuilt), levels)


def test_rust_seeded_connected_mask_matches_python_fallback(monkeypatch):
    rng = np.random.default_rng(1043)
    neighbor_idx = rng.integers(-1, 200, size=(200, 6))
    elevations = rng.normal(0.0, 1000.0, 200)
    seed = rng.random(200) < 0.25
    rust_mask = eustasy._seeded_connected_mask(elevations, 0.0, neighbor_idx, seed)
    rust_adj = eustasy.flood_adjacency(neighbor_idx)
    monkeypatch.setattr(eustasy._glacier_rust, "RUST_AVAILABLE", False)
    py_mask = eustasy._seeded_connected_mask(elevations, 0.0, neighbor_idx, seed)
    py_adj = eustasy.flood_adjacency(neighbor_idx)
    assert np.array_equal(rust_mask, py_mask)
    assert np.array_equal(rust_adj[0], py_adj[0])
    assert np.array_equal(rust_adj[1], py_adj[1])

    # An older compiled Rust extension without the new symbols falls back cleanly.
    monkeypatch.setattr(eustasy._glacier_rust, "RUST_AVAILABLE", True)
    monkeypatch.setattr(eustasy._glacier_rust, "_rust", object())
    assert np.array_equal(eustasy._seeded_connected_mask(elevations, 0.0, neighbor_idx, seed), py_mask)
    stale_adj = eustasy.flood_adjacency(neighbor_idx)
    assert np.array_equal(stale_adj[0], py_adj[0])
    assert np.array_equal(stale_adj[1], py_adj[1])


def _pile_ice_everywhere(world, depth_m):
    for plate in world.plates:
        plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), depth_m))


def test_trapped_ice_lowers_sea_level_and_total_budget_is_conserved():
    """Water frozen into ice caps/glaciers is debited from the ocean's share of the conserved
    total budget -- so the shoreline falls as the ice grows (glacio-eustasy), while the total
    surface-water budget itself doesn't change."""
    world = generate_world(seed=321, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    eustasy.update_sea_level(world)
    sea_before = world.sea_level_m
    total_before = world.ocean_water_volume_m3
    assert eustasy.trapped_water_volume_m3(world) == 0.0

    _pile_ice_everywhere(world, 400.0)
    eustasy.update_sea_level(world)

    assert eustasy.trapped_water_volume_m3(world) > 0.0
    assert world.sea_level_m < sea_before - 50.0  # ice locked up ocean water -> lower stand
    assert world.ocean_water_volume_m3 == total_before  # the *total* budget is untouched
    # The ocean's own volume plus what's trapped still sums back to the conserved total.
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world) == \
        pytest.approx(world.ocean_water_volume_m3, rel=1e-6)

    # Melt it all back off -> sea level returns to where it started.
    _pile_ice_everywhere(world, 0.0)
    eustasy.update_sea_level(world)
    assert abs(world.sea_level_m - sea_before) < 1.0


def test_set_sea_level_via_water_budget_folds_in_trapped_water():
    world = generate_world(seed=654, num_plates=8, continental_fraction=0.5, node_density=0.3)
    _pile_ice_everywhere(world, 300.0)

    eustasy.set_sea_level_via_water_budget(world, 0.0)
    trapped = eustasy.trapped_water_volume_m3(world)
    assert trapped > 0.0
    # The stored budget is ocean-at-0 *plus* the currently-trapped water.
    assert world.ocean_water_volume_m3 == pytest.approx(
        eustasy.water_volume_for_sea_level(world, 0.0) + trapped, rel=1e-9
    )
    # Re-solving against that budget reproduces the requested level (ice unchanged).
    eustasy.update_sea_level(world)
    assert abs(world.sea_level_m) < 1.0


# RFC 0015 D6 (#917): sea level debits ice only above flotation. A row of 40 cells: 20 of
# ocean floor 1,000 m deep, then 20 of land 300 m up. Without a hydrology cache the mask is
# the blind `z <= h` one, which on this row is the connected ocean.
_OCEAN_CELLS = slice(0, 20)
_OCEAN_FLOOR_M = -1_000.0
_ICE_CELLS = slice(2, 7)  # five ocean cells away from the coast
_LAND_ICE_CELLS = slice(30, 35)


def _ocean_and_land_row_world(**fields):
    elevation = np.full(40, 300.0)
    elevation[_OCEAN_CELLS] = _OCEAN_FLOOR_M
    plate = quad_plate(0, "continental", columns=np.arange(40) - 20, elevation=elevation, **fields)
    world = World(seed=0, plates=[plate])
    eustasy.initialize_water_budget(world)  # sea level 0, no ice yet
    return world, plate


def _set_ice(plate, cells, ice_m):
    depth = np.zeros(plate.node_count())
    depth[cells] = ice_m
    plate.set_fields_on_plate(glacier_depth=depth)


def _row_areas(world):
    return collect_all_accounting_areas_m2(world.plates, line_spacing_rad(world.node_density))


def _old_full_debit_level(world):
    """What sea level was before D6: every metre of ice debited at 0.917 m of water."""
    elevations, areas = eustasy.hypsometry(world)
    budget = world.ocean_water_volume_m3 - eustasy.trapped_water_volume_m3(world)
    return eustasy._solve_sea_level_connected(world, elevations, areas, budget)


@pytest.mark.parametrize("ice_m", [500.0, 1_000.0 / 0.917])
def test_floating_ice_and_ice_at_flotation_leave_sea_level_unchanged(ice_m):
    # 500 m of ice floats in 1,000 m of water; 1,090 m is grounded exactly at flotation
    # (0.917 H = D). Either way the ice displaces its own mass and sea level doesn't move.
    world, plate = _ocean_and_land_row_world()
    _set_ice(plate, _ICE_CELLS, ice_m)
    assert eustasy.trapped_water_volume_m3(world) > 0.0
    eustasy.update_sea_level(world)
    assert world.sea_level_m == pytest.approx(0.0, abs=0.1)
    # The old full debit would have dropped it by a quarter of the ice's water equivalent.
    assert _old_full_debit_level(world) < -100.0


def test_grounded_marine_ice_counts_only_its_volume_above_flotation():
    # 1,500 m of water-equivalent ice on a 1,000 m deep floor: grounded, and the liquid it
    # leaves for the open cells is the budget less all of the ice. The debit, taken at the
    # solved level, is the ice above flotation, `0.917 H - D(h)`.
    world, plate = _ocean_and_land_row_world()
    _set_ice(plate, _ICE_CELLS, 1_500.0 / 0.917)
    areas = _row_areas(world)
    open_ocean = np.zeros(40, dtype=bool)
    open_ocean[_OCEAN_CELLS] = True
    open_ocean[_ICE_CELLS] = False
    ice_water_m3 = 1_500.0 * areas[_ICE_CELLS].sum()
    expected = (world.ocean_water_volume_m3 - ice_water_m3) / areas[open_ocean].sum() + _OCEAN_FLOOR_M

    eustasy.update_sea_level(world)
    h = world.sea_level_m
    assert h == pytest.approx(expected, abs=0.1)
    depth_under_ice = h - _OCEAN_FLOOR_M
    above_flotation_m3 = float(np.dot(areas[_ICE_CELLS], 1_500.0 - np.full(5, depth_under_ice)))
    ocean_cells = slice(0, 20)
    capacity_m3 = float(np.dot(areas[ocean_cells], np.full(20, depth_under_ice)))
    assert capacity_m3 == pytest.approx(world.ocean_water_volume_m3 - above_flotation_m3, rel=1e-4)
    # Higher than the full debit, by the water depth the ice sits in.
    assert h > _old_full_debit_level(world) + 10.0


def test_land_ice_keeps_its_full_water_equivalent():
    world, plate = _ocean_and_land_row_world()
    _set_ice(plate, _LAND_ICE_CELLS, 1_000.0)
    areas = _row_areas(world)
    expected = (world.ocean_water_volume_m3 - 917.0 * areas[_LAND_ICE_CELLS].sum()) / areas[_OCEAN_CELLS].sum() + _OCEAN_FLOOR_M
    eustasy.update_sea_level(world)
    assert world.sea_level_m == pytest.approx(expected, abs=0.1)
    assert world.sea_level_m == pytest.approx(_old_full_debit_level(world), abs=0.1)


def test_slider_level_is_reproduced_with_marine_ice():
    # The slider's budget uses the same rule as the solve, so solving at its level gives it back.
    world, plate = _ocean_and_land_row_world()
    depth = np.zeros(40)
    depth[_ICE_CELLS] = 1_500.0
    depth[8:11] = 400.0  # floating
    depth[_LAND_ICE_CELLS] = 800.0
    plate.set_fields_on_plate(glacier_depth=depth)
    eustasy.set_sea_level_via_water_budget(world, -40.0)
    eustasy.update_sea_level(world)
    assert world.sea_level_m == pytest.approx(-40.0, abs=0.1)


def test_march_resolve_and_update_sea_level_agree_on_the_same_state():
    # The glacier march re-solves sea level between substeps from its own ice; on the same
    # state it must land where the end-of-step `update_sea_level` does, lakes and all.
    lake = np.zeros(40)
    lake[25] = 50.0
    world, plate = _ocean_and_land_row_world(lake_depth=lake)
    depth = np.zeros(40)
    depth[_ICE_CELLS] = 1_500.0  # grounded marine
    depth[8:11] = 400.0  # floating
    depth[_LAND_ICE_CELLS] = 800.0  # land
    plate.set_fields_on_plate(glacier_depth=depth)
    points = plate.all_points_and_elevation()[0]
    elevation = plate.collect("elevation")
    neighbor_idx = cKDTree(points).query(points, k=3)[1][:, 1:].astype(np.int64)
    is_ocean = elevation <= 0.0
    world.hydrology_cache = _FakeHydrologyCache(40, neighbor_idx, is_ocean)
    assert eustasy.other_trapped_water_volume_m3(world) > 0.0

    eustasy.update_sea_level(world)
    elevations, hyps_areas = eustasy.hypsometry(world)
    march_level, _ = hydrology._march_sea_level(
        world, elevations, hyps_areas, world.ocean_water_volume_m3,
        eustasy.other_trapped_water_volume_m3(world), ice_sheet.RHO_ICE / ice_sheet.RHO_WATER,
        _row_areas(world), depth, 0.0, is_ocean, neighbor_idx, points, elevation, 25.0,
    )
    assert march_level == pytest.approx(world.sea_level_m, abs=0.1)
    assert world.sea_level_m < -1.0  # the land and grounded ice did move it


def test_disconnected_below_sea_level_ice_is_debited_in_full():
    # Ice in a disconnected sub-sea-level pit is outside `_ocean_connected_mask`, so it
    # has no seawater depth D and must be debited in full (`0.917 H`), not treated as floating.
    world, elevations, areas = _make_fake_world_with_two_below_sea_level_rings()
    ocean_ring = slice(0, 10)
    pit_ring = slice(10, 15)
    neighbor_idx = world.hydrology_cache.neighbor_idx
    is_ocean = world.hydrology_cache.is_ocean
    target_level = 0.0
    total_budget = float(np.dot(areas[ocean_ring], target_level - elevations[ocean_ring]))

    ice_m = np.zeros(len(elevations))
    ice_m[pit_ring] = 100.0  # 0.917 * 100 = 91.7 m < 500 m pit depth: would float if in mask
    ice_water_m = eustasy._ICE_WATER_EQUIVALENT * ice_m
    ice_debit = float(np.dot(areas, ice_water_m))
    solved = eustasy._solve_sea_level_connected(
        world, elevations, areas, total_budget - ice_debit,
        seed_is_ocean=is_ocean, seed_neighbor_idx=neighbor_idx,
        ice_water_m=ice_water_m,
    )
    expected = target_level - ice_debit / float(areas[ocean_ring].sum())
    assert solved == pytest.approx(expected, abs=0.5)
    assert solved < -40.0


def test_initialize_water_budget_round_trips_with_marine_ice():
    world, plate = _ocean_and_land_row_world()
    depth = np.zeros(40)
    depth[_ICE_CELLS] = 1_500.0  # grounded marine
    depth[8:11] = 400.0  # floating
    depth[_LAND_ICE_CELLS] = 800.0  # land
    plate.set_fields_on_plate(glacier_depth=depth)
    world.sea_level_m = 0.0
    eustasy.initialize_water_budget(world)
    eustasy.update_sea_level(world)
    assert world.sea_level_m == pytest.approx(0.0, abs=0.1)


def test_generation_water_multiplier_scales_reference_budget_and_dry_state():
    from app import persistence
    from app.hydroclimate import climate

    kwargs = dict(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3, cratons_first=False)
    earth = generate_world(**kwargs)
    half = generate_world(**kwargs, water_inventory_multiplier=0.5)
    double = generate_world(**kwargs, water_inventory_multiplier=2.0)
    assert half.reference_water_volume_m3 == pytest.approx(earth.reference_water_volume_m3)
    assert double.reference_water_volume_m3 == pytest.approx(earth.reference_water_volume_m3)
    assert half.ocean_water_volume_m3 == pytest.approx(0.5 * earth.ocean_water_volume_m3)
    assert double.ocean_water_volume_m3 == pytest.approx(2.0 * earth.ocean_water_volume_m3)
    assert half.sea_level_m < earth.sea_level_m < double.sea_level_m

    dry = generate_world(**kwargs, water_inventory_multiplier=0.0)
    elevations = np.concatenate([p.collect("elevation") for p in dry.plates])
    assert dry.ocean_water_volume_m3 == 0.0
    assert dry.reference_water_volume_m3 > 0.0
    assert dry.sea_level_m == pytest.approx(float(elevations.min()) - 1.0)
    fields = climate.compute_climate(dry, *climate.grid_dimensions(dry.climate_density))
    assert not fields.is_ocean.any()
    assert np.all(np.isfinite(fields.air_temperature_c))
    assert np.all(np.isfinite(fields.precipitation_mm))
    step_world(dry, 1_000.0)
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(dry))
    assert loaded.ocean_water_volume_m3 == 0.0
    assert loaded.water_inventory_multiplier == 0.0
    readout = eustasy.water_inventory_readout(loaded)
    assert readout["ocean_water_volume_m3"] == 0.0
    assert readout["earth_ocean_equivalent"] == 0.0


@pytest.mark.usefixtures("climate_on")
def test_live_water_multiplier_rejects_below_trapped_and_invalidates_caches():
    world = generate_world(seed=654, num_plates=8, continental_fraction=0.5, node_density=0.3)
    _pile_ice_everywhere(world, 300.0)
    trapped = eustasy.trapped_water_volume_m3(world)
    assert trapped > 0.0
    world.climate_cache = object()
    world.hydrology_cache = object()
    world.node_hillshade_cache = np.ones(1)
    before_budget = world.ocean_water_volume_m3
    before_sea = world.sea_level_m
    with pytest.raises(ValueError, match="trapped"):
        eustasy.set_water_inventory_multiplier(world, 0.0)
    assert world.ocean_water_volume_m3 == before_budget
    assert world.sea_level_m == before_sea
    assert world.water_inventory_multiplier == 1.0
    assert world.climate_cache is not None
    before_readout = eustasy.water_inventory_readout(world)
    eustasy.set_water_inventory_multiplier(world, 2.0)
    assert world.ocean_water_volume_m3 == pytest.approx(2.0 * world.reference_water_volume_m3)
    assert world.node_hillshade_cache is None
    assert world.climate_cache is not None
    assert world.hydrology_cache is not None
    readout = eustasy.water_inventory_readout(world)
    assert readout["liquid_ocean_water_volume_m3"] > before_readout["liquid_ocean_water_volume_m3"]
    assert readout["trapped_water_volume_m3"] == pytest.approx(trapped, rel=1e-6)
    assert readout["liquid_ocean_water_volume_m3"] == pytest.approx(
        max(world.ocean_water_volume_m3 - trapped, 0.0), rel=1e-6
    )


def test_sea_level_slider_updates_multiplier_reference_ratio():
    world = generate_world(seed=655, num_plates=8, continental_fraction=0.5, node_density=0.3)
    reference = world.reference_water_volume_m3
    eustasy.set_sea_level_via_water_budget(world, 0.0)
    expected_multiplier = world.ocean_water_volume_m3 / reference
    assert world.water_inventory_multiplier == pytest.approx(expected_multiplier)
    budget = world.ocean_water_volume_m3
    eustasy.set_water_inventory_multiplier(world, world.water_inventory_multiplier)
    assert world.ocean_water_volume_m3 == pytest.approx(budget)
    assert abs(world.sea_level_m) < 10.0


@pytest.mark.usefixtures("climate_on")
def test_default_cratons_first_dry_world_has_no_phantom_ice_and_stays_dry():
    from app.hydroclimate import climate

    dry = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        water_inventory_multiplier=0.0,
    )
    assert dry.ocean_water_volume_m3 == 0.0
    assert eustasy.trapped_water_volume_m3(dry) == pytest.approx(0.0, abs=1e-6)
    assert dry.hydrology_cache is not None and not dry.hydrology_cache.is_ocean.any()
    eustasy.set_water_inventory_multiplier(dry, 0.0)
    # Lower a node below the stale sentinel before stepping: the dry mask still wins.
    plate = dry.plates[0]
    elevation = plate.collect("elevation").copy()
    lowest = int(np.argmin(elevation))
    elevation[lowest] -= 10.0
    plate.set_fields_on_plate(elevation=elevation)
    step_world(dry, 100_000.0)
    assert not dry.hydrology_cache.is_ocean.any()
    assert eustasy.trapped_water_volume_m3(dry) == pytest.approx(0.0, abs=1e-6)
    fields = climate.compute_climate_cached(dry)
    assert not fields.is_ocean.any()
    assert float(fields.precipitation_mm.max()) == 0.0


def test_closed_basin_noop_multiplier_edit_preserves_sea_level():
    world = generate_world(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    elevations = np.concatenate([p.collect("elevation") for p in world.plates])
    land = np.flatnonzero(elevations > world.sea_level_m)[:200]
    offset = 0
    for plate in world.plates:
        count = plate.node_count()
        local = land[(land >= offset) & (land < offset + count)] - offset
        if len(local):
            values = plate.collect("elevation").copy()
            values[local] = -4000.0
            plate.set_fields_on_plate(elevation=values)
        offset += count
    eustasy.set_sea_level_via_water_budget(world, 0.0)
    budget = world.ocean_water_volume_m3
    sea_before = world.sea_level_m
    eustasy.set_water_inventory_multiplier(world, world.water_inventory_multiplier)
    assert world.ocean_water_volume_m3 == pytest.approx(budget)
    assert world.sea_level_m == pytest.approx(sea_before, abs=1.0)
    first_sea = world.sea_level_m
    eustasy.set_water_inventory_multiplier(world, world.water_inventory_multiplier)
    assert world.sea_level_m == pytest.approx(first_sea, abs=1.0)
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world) == pytest.approx(
        budget, rel=1e-4, abs=1e6
    )


@pytest.mark.usefixtures("climate_on")
def test_water_edit_step_is_independent_of_intervening_render():
    from app import persistence
    from app.hydroclimate import climate

    base = generate_world(seed=21, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3, cratons_first=False)
    climate.publish_climate(base, climate.compute_climate(base, *climate.grid_dimensions(base.climate_density)))
    data = persistence.save_world_bytes(base)
    plain = persistence.load_world_bytes(data)
    rendered = persistence.load_world_bytes(data)
    eustasy.set_water_inventory_multiplier(plain, 1.5)
    eustasy.set_water_inventory_multiplier(rendered, 1.5)
    assert plain.climate_cache is not None and rendered.climate_cache is not None
    climate.compute_climate_cached(rendered)
    step_world(plain, 1_000.0)
    step_world(rendered, 1_000.0)
    np.testing.assert_array_equal(plain.climate_cache.precipitation_mm, rendered.climate_cache.precipitation_mm)
    np.testing.assert_array_equal(plain.climate_cache.air_temperature_c, rendered.climate_cache.air_temperature_c)
    assert plain.ocean_water_volume_m3 == pytest.approx(rendered.ocean_water_volume_m3)
    assert plain.sea_level_m == pytest.approx(rendered.sea_level_m)


def test_water_multiplier_validates_bounds_and_initializes_unset_world():
    plate = quad_plate(0, "continental", columns=np.arange(10) - 5, elevation=np.linspace(-500.0, 500.0, 10))
    world = World(seed=0, plates=[plate])
    eustasy.set_water_inventory_multiplier(world, 1.0)
    assert world.reference_water_volume_m3 > 0.0
    assert world.ocean_water_volume_m3 > 0.0
    with pytest.raises(ValueError):
        eustasy.set_water_inventory_multiplier(world, 6.0)
    with pytest.raises(ValueError):
        eustasy.set_water_inventory_multiplier(world, True)


def test_march_sea_level_dry_budget_matches_empty_ocean_convention():
    world = World(seed=0)
    elevations = np.array([-3000.0, -1000.0, 200.0, 500.0])
    areas = np.ones(4)
    neighbor = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    points = np.zeros((4, 3))
    level, mask = hydrology._march_sea_level(
        world, elevations, areas, 0.0, 0.0, 0.917, areas, np.zeros(4), -10.0,
        np.array([True, False, False, False]), neighbor, points, elevations, 10.0,
    )
    assert level == pytest.approx(-3001.0)
    assert not mask.any()


def test_generation_multiplier_sweep_is_monotonic_and_conserves_budget():
    kwargs = dict(seed=13, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3, cratons_first=False)
    worlds = [generate_world(**kwargs, water_inventory_multiplier=m) for m in (0.0, 0.5, 1.0, 2.0, 5.0)]
    reference = worlds[2].reference_water_volume_m3
    budgets = [w.ocean_water_volume_m3 for w in worlds]
    levels = [w.sea_level_m for w in worlds]
    land_fractions = [float(np.mean(np.concatenate([p.collect("elevation") for p in w.plates]) > w.sea_level_m)) for w in worlds]
    assert all(w.reference_water_volume_m3 == pytest.approx(reference) for w in worlds)
    assert budgets == sorted(budgets)
    assert levels == sorted(levels)
    assert land_fractions == sorted(land_fractions, reverse=True)
    for world, budget in zip(worlds, budgets):
        assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world) == pytest.approx(
            budget, rel=1e-5, abs=1e4
        )


def test_initial_ice_seeding_is_continuous_above_earth_budget():
    kwargs = dict(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    earth = generate_world(**kwargs)
    rich = generate_world(**kwargs, water_inventory_multiplier=1.0001)
    earth_ice = np.concatenate([p.collect("glacier_depth") for p in earth.plates])
    rich_ice = np.concatenate([p.collect("glacier_depth") for p in rich.plates])
    assert float(earth_ice.max()) > 0.0
    assert float(rich_ice.max()) > 0.0
    assert float(rich_ice.max()) == pytest.approx(float(earth_ice.max()), rel=1e-6)


def test_march_sea_level_recovers_from_empty_seed_when_liquid_returns():
    world = World(seed=0)
    elevations = np.array([-3000.0, -1000.0, 200.0, 500.0])
    areas = np.ones(4)
    neighbor = np.array([[1, 1], [0, 2], [1, 3], [2, 2]])
    points = np.zeros((4, 3))
    level, mask = hydrology._march_sea_level(
        world, elevations, areas, 100.0, 0.0, 0.917, areas, np.zeros(4), -3001.0,
        np.zeros(4, dtype=bool), neighbor, points, elevations, 10.0,
    )
    assert level == pytest.approx(-2900.0, abs=1.0)
    assert mask.tolist() == [True, False, False, False]


def test_water_edit_preserves_inland_sea_flags_and_tolerates_legacy_shape():
    world = generate_world(seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    hydro = world.hydrology_cache
    assert hydro is not None
    elevations, _ = eustasy.hypsometry(world)
    land = np.flatnonzero(~np.asarray(hydro.is_ocean, dtype=bool))
    high = int(land[np.argmax(elevations[land])])
    ocean = int(np.flatnonzero(np.asarray(hydro.is_ocean, dtype=bool))[0])
    hydro.is_sea = np.zeros(len(elevations), dtype=bool)
    hydro.is_sea[high] = True
    hydro.is_sea[ocean] = True
    # A no-op multiplier edit must keep the inland sea flag on the non-ocean cell and clear
    # any stale sea flag on an open-ocean cell.
    eustasy.set_water_inventory_multiplier(world, world.water_inventory_multiplier)
    assert hydro.is_sea[high]
    assert not hydro.is_sea[ocean]
    # Legacy shape-0 caches are tolerated rather than raising after the budget changed.
    hydro.is_sea = np.zeros(0, dtype=bool)
    eustasy.set_water_inventory_multiplier(world, world.water_inventory_multiplier)
    assert hydro.is_sea.shape == (0,)


@pytest.mark.usefixtures("climate_on")
def test_cratons_first_nondefault_generation_conserves_water_after_bootstrap_ice():
    world = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        water_inventory_multiplier=1.0001,
    )
    assert eustasy.trapped_water_volume_m3(world) > 0.0
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world) == pytest.approx(
        world.ocean_water_volume_m3, rel=1e-4, abs=1e6
    )
    fields = world.climate_cache
    assert fields is not None and fields.forcing is not None
    assert world.hydrology_cache is not None
    assert fields.is_ocean.any() and not fields.is_ocean.all()


@pytest.mark.usefixtures("climate_on", "march_glaciers")
def test_dry_world_steps_with_climate_and_glacier_march_enabled():
    from app.hydroclimate import climate

    dry = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        water_inventory_multiplier=0.0,
    )
    assert dry.simulate_climate_biomes
    step_world(dry, 100_000.0)
    assert dry.ocean_water_volume_m3 == 0.0
    assert eustasy.trapped_water_volume_m3(dry) == pytest.approx(0.0, abs=1e-6)
    assert dry.hydrology_cache is not None and not dry.hydrology_cache.is_ocean.any()
    fields = climate.compute_climate_cached(dry)
    assert not fields.is_ocean.any()
    assert np.all(np.isfinite(fields.air_temperature_c))
    assert np.all(np.isfinite(fields.precipitation_mm))
    assert float(fields.precipitation_mm.max()) == 0.0


def test_rewetting_empty_ocean_uses_deterministic_deepest_anchor():
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    neighbor_idx = np.array([[1, -1], [0, 2], [1, 3], [2, -1]], dtype=np.int64)
    world = type("EmptyWorld", (), {})()
    world.hydrology_cache = type(
        "EmptyHydro", (),
        {
            "points": np.zeros((4, 3)),
            "neighbor_idx": neighbor_idx,
            "is_ocean": np.zeros(4, dtype=bool),
        },
    )()
    target = 8.9e12
    level = eustasy._solve_sea_level_connected(world, elevations, areas, target)
    assert level == pytest.approx(-110.0, abs=0.5)
    volume = eustasy.ocean_water_volume_m3(world, elevations, areas, level)
    assert volume == pytest.approx(target, rel=1e-3)


@pytest.mark.parametrize("use_rust", [True, False])
@pytest.mark.parametrize("explicit_seed", [False, True])
def test_saddle_gap_water_budget_is_rejected_not_truncated(monkeypatch, use_rust, explicit_seed):
    if use_rust and not eustasy._glacier_rust.RUST_AVAILABLE:
        pytest.skip("Rust eustasy kernel not built")
    monkeypatch.setattr(eustasy._glacier_rust, "RUST_AVAILABLE", use_rust)
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    neighbor_idx = np.array([[1, -1], [0, 2], [1, 3], [2, -1]], dtype=np.int64)
    seed = np.zeros(4, dtype=bool)
    if explicit_seed:
        seed[0] = True
    world = type("SaddleWorld", (), {})()
    world.hydrology_cache = type(
        "SaddleHydro", (),
        {"points": np.zeros((4, 3)), "neighbor_idx": neighbor_idx, "is_ocean": seed},
    )()
    # Just below the saddle at 0 m the connected basin holds 1.0e13 m^3; at 0 m the
    # adjacent basin joins for 1.2e13 m^3, so no single level represents 1.1e13 m^3.
    with pytest.raises(ValueError, match="basin-spill gap"):
        eustasy._solve_sea_level_connected(world, elevations, areas, 1.1e13)
    # Evolution (non-strict) must not abort a step on the same discontinuity; only live
    # edit preflight rejects it.
    fallback = eustasy._solve_sea_level_connected(world, elevations, areas, 1.1e13, strict_gap=False)
    assert np.isfinite(fallback)
    # A representable budget still solves and matches the actual connected volume.
    target = 8.9e12
    level = eustasy._solve_sea_level_connected(world, elevations, areas, target)
    volume = eustasy.ocean_water_volume_m3(world, elevations, areas, level)
    assert volume == pytest.approx(target, rel=1e-3)


def test_generation_snap_closes_saddle_gap_to_single_owner_budget(monkeypatch):
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    neighbor_idx = np.array([[1, -1], [0, 2], [1, 3], [2, -1]], dtype=np.int64)
    seed = np.zeros(4, dtype=bool)
    seed[0] = True
    world = type("GenerationSaddleWorld", (), {})()
    world.plates = [object()]
    world.hydrology_cache = type(
        "GenerationSaddleHydro", (),
        {"points": np.zeros((4, 3)), "neighbor_idx": neighbor_idx, "is_ocean": seed},
    )()
    world.reference_water_volume_m3 = 1.1e13
    world.ocean_water_volume_m3 = 1.1e13
    world.water_inventory_multiplier = 1.0
    world.events = []
    world.log_event = lambda message: world.events.append((0.0, message))
    level = eustasy._solve_sea_level_connected(world, elevations, areas, 1.1e13, strict_gap=False)
    world.sea_level_m = level
    monkeypatch.setattr(eustasy, "trapped_water_volume_m3", lambda w: 0.0)
    monkeypatch.setattr(eustasy, "hypsometry", lambda w: (elevations, areas))
    monkeypatch.setattr(eustasy, "ice_water_column_m", lambda w: np.zeros(len(elevations)))

    snapped = eustasy.snap_generation_water_budget(world)

    assert snapped is not None and abs(snapped["snapped_m3"]) == pytest.approx(1.0e12)
    readout = eustasy.water_inventory_readout(world)
    tol = eustasy.solver_tolerance_m3(world)
    assert readout["liquid_ocean_water_volume_m3"] + readout["trapped_water_volume_m3"] == pytest.approx(
        world.water_inventory_multiplier * world.reference_water_volume_m3, abs=tol,
    )
    assert abs(readout["water_inventory_residual_m3"]) <= tol
    assert world.water_inventory_multiplier == pytest.approx(
        readout["liquid_ocean_water_volume_m3"] / world.reference_water_volume_m3,
    )
    assert any("snapped to nearest representable budget" in message for _, message in world.events)


def test_water_inventory_readout_exposes_measured_liquid_and_gap_residual(monkeypatch):
    world = type(
        "ReadoutWorld", (),
        {"plates": [object()], "ocean_water_volume_m3": 1.1e13, "sea_level_m": 0.0, "water_inventory_multiplier": 1.0},
    )()
    monkeypatch.setattr(eustasy, "trapped_water_volume_m3", lambda w: 2.0e12)
    monkeypatch.setattr(eustasy, "water_volume_for_sea_level", lambda w, level: 8.0e12)
    readout = eustasy.water_inventory_readout(world)
    assert readout["liquid_ocean_water_volume_m3"] == 8.0e12
    assert readout["water_inventory_residual_m3"] == 1.0e12


def test_radius_gravity_only_generation_rebalances_bootstrap_ice():
    from app import planet

    world = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        planet_radius_km=2.0 * planet.EARTH_RADIUS_KM,
        surface_gravity_m_s2=0.5 * planet.EARTH_GRAVITY_M_S2,
    )
    assert eustasy.trapped_water_volume_m3(world) > 0.0
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) + eustasy.trapped_water_volume_m3(world) == pytest.approx(
        world.ocean_water_volume_m3, rel=1e-4, abs=1e6
    )
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)


def _solver_tolerance_m3(world) -> float:
    _, areas = eustasy.hypsometry(world)
    return eustasy._SOLVE_TOLERANCE_M * float(areas.sum()) / max(len(areas), 1)


def test_nondefault_generation_reconciles_budget_against_hydrology_connectivity():
    world = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        cratons_first=True, water_inventory_multiplier=1.25,
    )
    assert world.hydrology_cache is not None
    readout = eustasy.water_inventory_readout(world)
    assert abs(readout["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)
    assert readout["liquid_ocean_water_volume_m3"] + readout["trapped_water_volume_m3"] == pytest.approx(
        world.ocean_water_volume_m3, abs=_solver_tolerance_m3(world),
    )


def test_dry_world_rewet_conserves_budget_on_actual_volume():
    dry = generate_world(
        seed=11, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3,
        water_inventory_multiplier=0.0,
    )
    eustasy.set_water_inventory_multiplier(dry, 1.0)
    assert dry.ocean_water_volume_m3 > 0.0
    assert dry.hydrology_cache is not None and dry.hydrology_cache.is_ocean.any()
    assert eustasy.water_volume_for_sea_level(dry, dry.sea_level_m) + eustasy.trapped_water_volume_m3(dry) == pytest.approx(
        dry.ocean_water_volume_m3, rel=1e-4, abs=1e6
    )


def _make_saddle_world(
    elevations: np.ndarray,
    areas: np.ndarray,
    total_budget: float,
    *,
    lake_depth: np.ndarray | None = None,
    lake_ice: np.ndarray | None = None,
):
    n = len(elevations)
    neighbor_idx = np.array([[1, -1], [0, 2], [1, 3], [2, -1]], dtype=np.int64)
    seed = np.zeros(n, dtype=bool)
    seed[0] = True
    ld = np.zeros(n) if lake_depth is None else lake_depth
    li = np.zeros(n) if lake_ice is None else lake_ice
    plate = type("SaddlePlate", (), {
        "node_count": lambda self: n,
        "collect": lambda self, name: {
            "elevation": elevations,
            "lake_depth": ld,
            "lake_ice_m": li,
            "river_water_m": np.zeros(n),
            "glacier_depth": np.zeros(n),
        }[name],
    })()
    world = type("EvolutionSaddleWorld", (), {})()
    world.plates = [plate]
    world.node_density = 1.0
    world.sea_level_m = -100.0
    world.ocean_water_volume_m3 = total_budget
    world.reference_water_volume_m3 = total_budget
    world.water_inventory_multiplier = 1.0
    world.partial_ocean_fill = None
    world.hydrology_cache = type(
        "SaddleHydro", (),
        {"points": np.zeros((n, 3)), "neighbor_idx": neighbor_idx, "is_ocean": seed},
    )()
    return world


@pytest.mark.parametrize("use_rust", [True, False])
def test_evolution_saddle_gap_closes_via_partial_ocean_fill(monkeypatch, use_rust):
    if use_rust and not eustasy._glacier_rust.RUST_AVAILABLE:
        pytest.skip("Rust eustasy kernel not built")
    monkeypatch.setattr(eustasy._glacier_rust, "RUST_AVAILABLE", use_rust)
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (elevations, areas))
    monkeypatch.setattr(
        "app.plates.collect_all_accounting_areas_m2", lambda _p, _s: areas,
    )
    world = _make_saddle_world(elevations, areas, total_budget=1.1e13)

    eustasy.update_sea_level(world, partial_fill=True)
    assert world.sea_level_m == float(np.nextafter(0.0, -np.inf))
    fill = world.partial_ocean_fill
    assert fill is not None
    assert fill["spill_level_m"] == pytest.approx(0.0)
    assert fill["fill_level_m"] == pytest.approx(-50.0)
    assert fill["node_indices"] == [2, 3]
    assert fill["use_occupied_floor"] is True

    # Independent geometric measurement closes; hypothetical capacity excludes the fill.
    actual = eustasy.water_volume_for_sea_level(world, world.sea_level_m)
    hypothetical = eustasy.water_volume_for_sea_level(world, world.sea_level_m, include_partial_fill=False)
    assert actual == pytest.approx(1.1e13, rel=1e-9)
    assert hypothetical == pytest.approx(1.0e13, rel=1e-9)
    readout = eustasy.water_inventory_readout(world)
    assert abs(readout["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)

    # Non-circularity: perturbing total budget without re-solving exposes a residual.
    world.ocean_water_volume_m3 = 1.15e13
    world.water_inventory_readout_cache = None
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) == pytest.approx(1.1e13, rel=1e-9)
    assert eustasy.water_inventory_readout(world)["water_inventory_residual_m3"] == pytest.approx(5.0e11, rel=1e-6)

    # Non-circularity: perturbing fill_level_m or node_count exposes a residual.
    world.ocean_water_volume_m3 = 1.1e13
    world.partial_ocean_fill["fill_level_m"] = -80.0
    world.water_inventory_readout_cache = None
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) > _solver_tolerance_m3(world)
    world.partial_ocean_fill["node_count"] = 99
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) == pytest.approx(1.0e13, rel=1e-9)

    # Next solve at a representable budget clears stale partial_ocean_fill.
    world.ocean_water_volume_m3 = 8.9e12
    eustasy.update_sea_level(world, partial_fill=True)
    assert world.partial_ocean_fill is None
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)

    # Default update_sea_level (partial_fill=False, e.g. generation / live edits) never installs a fill.
    world.ocean_water_volume_m3 = 1.1e13
    eustasy.update_sea_level(world)
    assert world.partial_ocean_fill is None

    # Cache-less world (e.g. compact save load) returns zero partial fill so blind mask isn't double-counted.
    eustasy.update_sea_level(world, partial_fill=True)
    assert world.partial_ocean_fill is not None
    world.hydrology_cache = None
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) == pytest.approx(
        eustasy.water_volume_for_sea_level(world, world.sea_level_m, include_partial_fill=False), rel=1e-9,
    )


def test_evolution_occupied_and_perched_basin_partial_fill(monkeypatch):
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.array([1.0e10, 1.0e10, 1.0e10, 1.0e10])
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (elevations, areas))
    monkeypatch.setattr(
        "app.plates.collect_all_accounting_areas_m2", lambda _p, _s: areas,
    )
    # Occupied basin: 60 m visible lake + 5 m lake ice on node 2, 0.5 m sub-1 m pond on node 3.
    # Free capacity above booked floor is (35 + 100) * 1e10 = 1.35e12 m^3 >= excess 1.0e12 m^3.
    occ_world = _make_saddle_world(
        elevations, areas, total_budget=1.1e13 + 65.0e10,
        lake_depth=np.array([0.0, 0.0, 60.0, 0.5]),
        lake_ice=np.array([0.0, 0.0, 5.0, 0.0]),
    )
    eustasy.update_sea_level(occ_world, partial_fill=True)
    assert occ_world.partial_ocean_fill is not None
    assert occ_world.partial_ocean_fill["use_occupied_floor"] is True
    assert occ_world.partial_ocean_fill["fill_level_m"] == pytest.approx(-17.5)
    assert abs(eustasy.water_inventory_readout(occ_world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(occ_world)

    # Perched inland lake (surface at +20 m, above 0 m sill): owner decision (#1321) forbids
    # double-counting inside an occupied lake, so no partial fill is installed and the residual
    # stays visibly exposed until lake-over-sill spilling is addressed under #1283.
    perched_world = _make_saddle_world(
        elevations, areas, total_budget=1.1e13 + 240.0e10,
        lake_depth=np.array([0.0, 0.0, 120.0, 120.0]),
    )
    eustasy.update_sea_level(perched_world, partial_fill=True)
    assert perched_world.partial_ocean_fill is None
    assert abs(eustasy.water_inventory_readout(perched_world)["water_inventory_residual_m3"]) > _solver_tolerance_m3(perched_world)

    # Perched upper endpoint (target liquid = 1.199e13, within tolerance of bare c_at = 1.2e13,
    # but basin is already full of 120 m lake water): must NOT snap to s = 0 m (#1321).
    perched_upper = _make_saddle_world(
        elevations, areas, total_budget=1.199e13 + 240.0e10,
        lake_depth=np.array([0.0, 0.0, 120.0, 120.0]),
    )
    eustasy.update_sea_level(perched_upper, partial_fill=True)
    assert perched_upper.partial_ocean_fill is None
    assert perched_upper.sea_level_m < 0.0
    assert abs(eustasy.water_inventory_readout(perched_upper)["water_inventory_residual_m3"]) > _solver_tolerance_m3(perched_upper)


def test_evolution_partial_fill_respects_unequal_areas(monkeypatch):
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.array([1.0e10, 1.0e10, 1.0e10, 3.0e10])
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (elevations, areas))
    monkeypatch.setattr(
        "app.plates.collect_all_accounting_areas_m2", lambda _p, _s: areas,
    )
    world = _make_saddle_world(elevations, areas, total_budget=1.1e13)
    eustasy.update_sea_level(world, partial_fill=True)
    assert world.partial_ocean_fill is not None
    # Excess 1.0e12 m^3 spread over 4.0e10 m^2 raises basin water 25 m from -100 m to -75 m.
    assert world.partial_ocean_fill["fill_level_m"] == pytest.approx(-75.0)
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)


@pytest.mark.parametrize("use_rust", [True, False])
@pytest.mark.parametrize("budget", [1.001e13, 1.199e13])
def test_evolution_saddle_tolerance_boundaries_choose_endpoint(monkeypatch, use_rust, budget):
    if use_rust and not eustasy._glacier_rust.RUST_AVAILABLE:
        pytest.skip("Rust eustasy kernel not built")
    monkeypatch.setattr(eustasy._glacier_rust, "RUST_AVAILABLE", use_rust)
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (elevations, areas))
    monkeypatch.setattr(
        "app.plates.collect_all_accounting_areas_m2", lambda _p, _s: areas,
    )
    world = _make_saddle_world(elevations, areas, total_budget=budget)
    eustasy.update_sea_level(world, partial_fill=True)
    assert world.partial_ocean_fill is None
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)


def test_evolution_partial_fill_respects_glacier_and_elevation_sum_guard(monkeypatch):
    elevations = np.array([-1000.0, 0.0, -100.0, -100.0])
    areas = np.full(4, 1.0e10)
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (elevations, areas))
    monkeypatch.setattr(
        "app.plates.collect_all_accounting_areas_m2", lambda _p, _s: areas,
    )
    world = _make_saddle_world(elevations, areas, total_budget=1.1e13 + 0.917 * 20.0e10 * 2)
    orig_collect = world.plates[0].collect
    world.plates[0].collect = lambda name: (
        np.array([0.0, 0.0, 20.0, 20.0]) if name == "glacier_depth" else orig_collect(name)
    )
    eustasy.update_sea_level(world, partial_fill=True)
    assert world.partial_ocean_fill is not None
    assert abs(eustasy.water_inventory_readout(world)["water_inventory_residual_m3"]) <= _solver_tolerance_m3(world)

    # Reordered/changed elevations invalidate the stored fill descriptor.
    altered = np.array([-1000.0, 0.0, -90.0, -100.0])
    monkeypatch.setattr(eustasy, "hypsometry", lambda _w: (altered, areas))
    assert eustasy.water_volume_for_sea_level(world, world.sea_level_m) == pytest.approx(
        eustasy.water_volume_for_sea_level(world, world.sea_level_m, include_partial_fill=False), rel=1e-9,
    )
