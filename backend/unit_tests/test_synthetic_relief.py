import numpy as np
import pytest

from app import cratons, lithosphere, orogeny, synthetic_relief
from app.plates import PLANET_RADIUS_KM


def _arc(lon_deg: np.ndarray) -> np.ndarray:
    """Points along the equator at the given longitudes."""
    lon = np.radians(lon_deg)
    return np.stack([np.cos(lon), np.sin(lon), np.zeros_like(lon)], axis=1)


def _two_cratons(continent_of_core: dict[int, int]):
    # Craton 0 at -15..-5 deg, craton 1 at +5..+15 deg, open ground between them. Their
    # distances sum to ~1,110 km at the bisector, short of the far-pair fade.
    lon = np.linspace(-15.0, 15.0, 301)
    core = np.where(lon <= -5.0, 0, np.where(lon >= 5.0, 1, -1))
    return lon, _arc(lon), core, continent_of_core


@pytest.fixture
def one_middle_class(monkeypatch):
    # Every pair survives and draws the middle class, so the geometry is what's under test.
    monkeypatch.setattr(synthetic_relief, "SUTURE_DROP_PROBABILITY", 0.0)
    monkeypatch.setattr(
        synthetic_relief, "SUTURE_CLASSES", ((0.0, 4_500.0, 180.0, 3_500.0), (1.0, 2_500.0, 120.0, 0.0), (0.0, 900.0, 150.0, 0.0))
    )


@pytest.mark.usefixtures("one_middle_class")
def test_suture_belt_peaks_on_the_bisector_between_neighbouring_cratons():
    lon, points, core, continent_of_core = _two_cratons({0: 0, 1: 0})

    relief, young = synthetic_relief.suture_relief(points, core, continent_of_core, np.zeros(len(lon)), seed=5)

    assert lon[np.argmax(relief)] == pytest.approx(0.0, abs=0.2)
    assert relief.max() == pytest.approx(2_500.0, rel=1e-6)
    # A craton's edge is ~560 km from the bisector, far outside a 120 km sigma.
    assert relief[np.abs(lon) >= 5.0].max() < 1.0
    assert not young.any()  # The middle class is not young.


@pytest.mark.usefixtures("one_middle_class")
def test_suture_warp_moves_the_belt_off_the_bisector_without_splitting_it():
    lon, points, core, continent_of_core = _two_cratons({0: 0, 1: 0})

    for warp, direction in ((0.5, 1.0), (-0.5, -1.0)):
        relief, _ = synthetic_relief.suture_relief(points, core, continent_of_core, np.full(len(lon), warp), seed=5)

        # A positive warp moves the belt 150 km toward the higher-id craton, a negative one
        # away from it; either way one belt at full height, not two lowered ones.
        shift_km = lon[np.argmax(relief)] * np.pi / 180.0 * PLANET_RADIUS_KM
        assert shift_km == pytest.approx(direction * 0.5 * synthetic_relief.SUTURE_WARP_KM, abs=15.0)
        assert relief.max() == pytest.approx(2_500.0, rel=5e-3)  # peak between 11 km samples
        peaks = np.flatnonzero((relief[1:-1] > relief[:-2]) & (relief[1:-1] > relief[2:]))
        assert len(peaks) == 1


@pytest.mark.usefixtures("one_middle_class")
def test_cratons_on_different_continents_draw_no_suture():
    lon, points, core, continent_of_core = _two_cratons({0: 0, 1: 1})

    relief, young = synthetic_relief.suture_relief(points, core, continent_of_core, np.zeros(len(lon)), seed=5)

    assert not relief.any() and not young.any()


def test_suture_draws_are_keyed_by_seed_and_pair_not_node_order():
    lon, points, core, continent_of_core = _two_cratons({0: 0, 1: 0})
    order = np.random.default_rng(0).permutation(len(lon))

    relief, _ = synthetic_relief.suture_relief(points, core, continent_of_core, np.zeros(len(lon)), seed=11)
    shuffled, _ = synthetic_relief.suture_relief(points[order], core[order], continent_of_core, np.zeros(len(lon)), seed=11)

    assert np.allclose(shuffled, relief[order])


def test_land_mask_takes_the_highest_potential_continental_nodes_only():
    potential = np.array([5.0, 9.0, 1.0, 7.0, 8.0])
    continental = np.array([True, False, True, True, True])

    land = synthetic_relief.land_mask(potential, continental, 2)
    all_of_it = synthetic_relief.land_mask(potential, continental, 10)

    assert land.tolist() == [False, False, False, True, True]  # Node 1 is oceanic.
    assert all_of_it.tolist() == continental.tolist()


def test_land_mask_reserves_emergent_share_and_scales_floors_to_land_budget():
    potential = np.array([6.0, 5.0, 4.0, 3.0, 2.0, 1.0])
    continental = np.ones(6, dtype=bool)
    continent_id = np.array([0, 0, 0, 1, 1, 1])

    land = synthetic_relief.land_mask(
        potential, continental, 3, continent_id, 0.5,
        continent_area_km2=np.array([6e6, 6e6]),
    )

    assert land.sum() == 3
    assert np.count_nonzero(land[:3]) >= 1
    assert np.count_nonzero(land[3:]) >= 1


def test_land_mask_applies_emergent_floor_only_to_substantial_blocks():
    potential = np.array([9.0, 8.0, 7.0, 6.0, 5.0, 4.0])
    continental = np.ones(6, dtype=bool)
    continent_id = np.array([0, 0, 0, 1, 1, 1])

    land = synthetic_relief.land_mask(
        potential, continental, 3, continent_id, 0.5,
        min_continent_area_km2=5e6,
        continent_area_km2=np.array([4e6, 6e6]),
    )

    assert np.count_nonzero(land[:3]) == 1
    assert np.count_nonzero(land[3:]) == 2


def test_back_columns_floats_each_column_at_its_target_within_the_caps():
    target = np.array([-2_000.0, -150.0, 5.0, 400.0, 4_000.0, np.nan])
    hc0 = np.full(6, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hm = np.full(6, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    rho = np.full(6, lithosphere.RHO_CONTINENTAL_CRUST)

    hc, lag = synthetic_relief.back_columns(target, hc0, hm, rho, np.zeros(6, dtype=bool), np.zeros(6))

    floated = lithosphere.isostatic_elevation(hc, hm, rho)
    assert np.allclose(floated[:5], target[:5], atol=1e-6)
    assert hc[5] == hc0[5]  # A NaN target (oceanic crust) keeps its column.
    assert np.all((hc >= lithosphere.MIN_CRUSTAL_THICKNESS_M) & (hc <= lithosphere.MAX_CRUSTAL_THICKNESS_M))
    assert not lag.any()  # Nothing young: every column starts at steady state.


def test_back_columns_respects_scaled_crust_cap_at_high_gravity():
    target = np.array([8_000.0])
    hc0 = np.full(1, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hm = np.full(1, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    rho = np.full(1, lithosphere.RHO_CONTINENTAL_CRUST)
    gravity = 2.0 * lithosphere.GRAVITY_M_S2
    cap = lithosphere.max_crustal_thickness_m(gravity)

    hc, _ = synthetic_relief.back_columns(
        target, hc0, hm, rho, np.zeros(1, dtype=bool), np.zeros(1), gravity_m_s2=gravity,
    )

    assert cap < lithosphere.MAX_CRUSTAL_THICKNESS_M
    assert hc[0] == pytest.approx(cap)


def test_back_columns_keeps_cratonic_cores_at_host_thickness():
    target = np.array([-2_000.0, -2_000.0])
    hc0 = np.full(2, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hm = np.full(2, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    rho = np.full(2, lithosphere.RHO_CONTINENTAL_CRUST)

    hc, _ = synthetic_relief.back_columns(target, hc0, hm, rho, np.array([True, False]), np.zeros(2))

    assert hc[0] == pytest.approx(cratons.CRATON_HOST_MIN_HC_M)
    assert hc[1] < cratons.CRATON_HOST_MIN_HC_M


def test_young_belts_start_with_the_lag_of_freshly_buried_crust():
    target = np.array([4_000.0, 4_000.0, 4_000.0])
    hc0 = np.full(3, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hm = np.full(3, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    rho = np.full(3, lithosphere.RHO_CONTINENTAL_CRUST)

    hc, lag = synthetic_relief.back_columns(target, hc0, hm, rho, np.zeros(3, dtype=bool), np.array([1.0, 0.5, 0.0]))

    steady_ref = orogeny.steady_moho_temperature_c(lithosphere.REFERENCE_HC_CONTINENTAL_M, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    # Fully young: the thickened Moho keeps the reference column's temperature.
    assert orogeny.moho_temperature_c(hc[0], hm[0], lag[0]) == pytest.approx(steady_ref, abs=1e-6)
    assert lag[1] == pytest.approx(0.5 * lag[0])
    assert lag[2] == 0.0


@pytest.fixture
def young_only(monkeypatch):
    # Every pair survives as a young belt with a plateau, the case that can reach a craton.
    monkeypatch.setattr(synthetic_relief, "SUTURE_DROP_PROBABILITY", 0.0)
    monkeypatch.setattr(
        synthetic_relief, "SUTURE_CLASSES", ((1.0, 4_500.0, 180.0, 3_500.0), (0.0, 2_500.0, 120.0, 0.0), (0.0, 900.0, 150.0, 0.0))
    )


def test_a_young_plateau_stops_before_the_craton_it_faces(monkeypatch):
    # Cratons ~450 km apart, as the layout's 400 km belt width allows.
    lon = np.linspace(-15.0, 15.0, 301)
    core = np.where(lon <= -2.0, 0, np.where(lon >= 2.0, 1, -1))
    points = _arc(lon)
    monkeypatch.setattr(synthetic_relief, "SUTURE_DROP_PROBABILITY", 0.0)

    def relief_with(plateau_m: float, points, core) -> np.ndarray:
        classes = ((1.0, 4_500.0, 180.0, plateau_m), (0.0, 2_500.0, 120.0, 0.0), (0.0, 900.0, 150.0, 0.0))
        monkeypatch.setattr(synthetic_relief, "SUTURE_CLASSES", classes)
        return synthetic_relief.suture_relief(points, core, {0: 0, 1: 0}, np.zeros(len(points)), seed=5)[0]

    # #218 review: the plateau used to run 450 km to one side, straight onto a shield that
    # then held the thick crust as craton. It now fades out before the craton it faces, so
    # on craton nodes only the belt's own flank remains.
    with_plateau, belt_only = relief_with(3_500.0, points, core), relief_with(0.0, points, core)
    assert np.allclose(with_plateau[core >= 0], belt_only[core >= 0], atol=1.0)

    # Where the gap is wide enough, the plateau still stands beside the belt.
    _, wide_points, wide_core, _ = _two_cratons({0: 0, 1: 0})
    wide, wide_belt = relief_with(3_500.0, wide_points, wide_core), relief_with(0.0, wide_points, wide_core)
    assert np.any(wide[wide_core < 0] > wide_belt[wide_core < 0] + 500.0)


def _grid(half_deg: float = 12.0, step_deg: float = 0.18):
    lat, lon = np.meshgrid(np.arange(-half_deg, half_deg, step_deg), np.arange(-half_deg, half_deg, step_deg), indexing="ij")
    la, lo = np.radians(lat), np.radians(lon)
    points = np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1)
    return lat, lon, points


@pytest.mark.usefixtures("young_only")
def test_three_cratons_meet_without_cliffs():
    lat, lon, points = _grid()
    centres = ((-6.0, -6.0), (-6.0, 6.0), (6.0, 0.0))
    core = np.full(lat.shape, -1)
    for i, (clat, clon) in enumerate(centres):
        core[np.hypot(lat - clat, lon - clon) < 2.5] = i

    for seed in range(4):
        warp = np.zeros(lat.size)
        relief, _ = synthetic_relief.suture_relief(points.reshape(-1, 3), core.ravel(), {0: 0, 1: 0, 2: 0}, warp, seed)
        relief = relief.reshape(lat.shape)
        # #218 review: a node took only its two nearest cratons' belt, so belts stopped dead
        # (up to 3.6 km between 20 km neighbours) where the second-nearest craton changed.
        # The steepest designed edge, a plateau's 150 km smoothstep, is ~35 m/km.
        jump = max(np.abs(np.diff(relief, axis=0)).max(), np.abs(np.diff(relief, axis=1)).max())
        assert jump < 1_000.0


def test_leading_edge_scores_convergence_relative_to_the_ocean_plate():
    point = _arc(np.array([0.0]))
    ocean = _arc(np.array([2.0]))  # to the east
    eastward = np.array([[0.0, 0.0, 1e-8]])  # rad/yr about +z: ~6.4 cm/yr east at the equator
    still = np.zeros((1, 3))

    toward, passive = synthetic_relief.leading_edge(point, eastward, np.array([0]), ocean, still, np.array([1]))
    away, _ = synthetic_relief.leading_edge(point, still, np.array([0]), ocean, eastward, np.array([1]))
    own_ocean, own_passive = synthetic_relief.leading_edge(point, eastward, np.array([0]), ocean, eastward, np.array([0]))

    assert toward[0] == pytest.approx(1.0, abs=1e-6) and not passive[0]
    assert away[0] == pytest.approx(-1.0, abs=1e-6)
    # Ocean on the continent's own plate: nothing converges, whatever the plate's motion.
    assert own_ocean[0] == 0.0 and own_passive[0]


def test_back_columns_caps_cratonic_cores_at_the_host_maximum():
    target = np.array([4_000.0, 4_000.0])
    hc0 = np.full(2, lithosphere.REFERENCE_HC_CONTINENTAL_M)
    hm = np.full(2, lithosphere.REFERENCE_HM_CONTINENTAL_M)
    rho = np.full(2, lithosphere.RHO_CONTINENTAL_CRUST)

    hc, _ = synthetic_relief.back_columns(target, hc0, hm, rho, np.array([True, False]), np.zeros(2))

    assert hc[0] == pytest.approx(cratons.CRATON_HOST_MAX_HC_M)
    assert hc[1] > cratons.CRATON_HOST_MAX_HC_M


def _sphere(n: int) -> np.ndarray:
    """A Fibonacci lattice: n near-equal-area points on the unit sphere."""
    i = np.arange(n) + 0.5
    z = 1.0 - 2.0 * i / n
    lon = np.pi * (1.0 + 5.0**0.5) * i
    r = np.sqrt(1.0 - z * z)
    return np.stack([r * np.cos(lon), r * np.sin(lon), z], axis=1)


def _bowl(points, lat_deg, lon_deg, radius_deg, depth_m):
    lat, lon = np.radians(lat_deg), np.radians(lon_deg)
    centre = np.array([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)])
    d = np.degrees(np.arccos(np.clip(points @ centre, -1.0, 1.0)))
    return np.where(d < radius_deg, depth_m * (1.0 - d / radius_deg), 0.0), d < radius_deg


def _descent_end(points, elevation):
    """Per node, where steepest descent among its 8 nearest ends."""
    from scipy.spatial import cKDTree

    _, neighbours = cKDTree(points).query(points, k=9)
    neighbours = neighbours[:, 1:]
    lowest = neighbours[np.arange(len(points)), np.argmin(elevation[neighbours], axis=1)]
    nxt = np.where(elevation[lowest] < elevation, lowest, np.arange(len(points)))
    for _ in range(len(points)):
        if np.array_equal(nxt[nxt], nxt):
            break
        nxt = nxt[nxt]
    return nxt


def _land_world(n=20_000):
    """n near-equal-area nodes, land north of the equator rising 20 m per degree."""
    points = _sphere(n)
    lat = np.degrees(np.arcsin(points[:, 2]))
    land = lat > 0.0
    area_km2 = np.full(n, 4.0 * np.pi * PLANET_RADIUS_KM**2 / n)
    return points, lat, land, np.where(land, 10.0 + 20.0 * lat, -3_000.0), area_km2


def test_drain_land_fills_a_large_low_basin_and_keeps_high_and_small_ones(monkeypatch):
    # ~25,500 km^2 nodes. A 6-degree bowl spilling near 300 m covers ~55 nodes (~1.4 million
    # km^2): filled once no large low basin is budgeted to stay closed. The same bowl spilling
    # near 1,200 m is an intermontane basin, and a one-node pit is below
    # DRAIN_FILL_MIN_AREA_KM2: both stay closed (#218).
    monkeypatch.setattr(synthetic_relief, "DRAIN_KEEP_LOW_SHARE", 0.0)
    points, lat, land, base, area_km2 = _land_world()
    low, in_low = _bowl(points, 15.0, 0.0, 6.0, 200.0)
    high, in_high = _bowl(points, 60.0, 120.0, 6.0, 200.0)
    band = np.flatnonzero(land & (np.abs(lat - 15.0) < 1.0) & (points[:, 1] < -0.5))
    pit = int(band[len(band) // 2])
    elevation = base - low - high
    elevation[pit] -= 50.0

    out = synthetic_relief.drain_land(points, elevation, land, area_km2, seed=1)

    np.testing.assert_array_equal(out[~land], elevation[~land])
    assert np.all(out >= elevation)
    end = _descent_end(points, out)
    assert np.all(~land[end[land & in_low]])
    assert end[pit] == pit and out[pit] == elevation[pit]
    floor = int(np.flatnonzero(in_high)[np.argmin(elevation[in_high])])
    assert end[floor] == floor and out[floor] == elevation[floor]
    # All land drains to the sea or into one of the two closed basins, and ordinary slopes
    # move by at most the drainage gradient's few metres.
    assert set(end[land & land[end]].tolist()) <= {pit, floor}
    untouched = land & ~in_low & ~in_high
    assert np.max(out[untouched] - elevation[untouched]) < 5.0


def test_drain_land_keeps_about_earths_share_of_large_low_basins(monkeypatch):
    # Twelve large low bowls (~1.4 million km^2 each, ~0.55% of this land apiece, spilling near
    # 390 m): a seeded random set totalling DRAIN_KEEP_LOW_SHARE of land stays closed, within
    # the band.
    points, lat, land, base, area_km2 = _land_world()
    bowls = [_bowl(points, 25.0, lon, 6.0, 450.0) for lon in np.arange(0.0, 360.0, 30.0)]
    elevation = base - sum(depth for depth, _ in bowls)
    land_km2 = area_km2[land].sum()

    low, high = (f * synthetic_relief.DRAIN_KEEP_LOW_SHARE for f in synthetic_relief.DRAIN_KEEP_LOW_BAND)
    out = synthetic_relief.drain_land(points, elevation, land, area_km2, seed=7)
    # Each bowl's closed depression is what a run keeping none of them fills.
    monkeypatch.setattr(synthetic_relief, "DRAIN_KEEP_LOW_SHARE", 0.0)
    depression = synthetic_relief.drain_land(points, elevation, land, area_km2, seed=7) - elevation > 1.0

    end = _descent_end(points, out)
    floors = [int(np.flatnonzero(inside)[np.argmin(elevation[inside])]) for _, inside in bowls]
    kept = [end[floor] == floor for floor in floors]
    closed_km2 = sum(area_km2[inside & depression].sum() for (_, inside), k in zip(bowls, kept) if k)
    assert low <= closed_km2 / land_km2 <= high
    assert 0 < sum(kept) < len(bowls)
    monkeypatch.undo()
    np.testing.assert_array_equal(out, synthetic_relief.drain_land(points, elevation, land, area_km2, seed=7))


def test_drain_land_keeps_an_enclosed_submerged_hole_as_a_basin(monkeypatch):
    # A submerged hole inside the land is a closed basin to hydrology (connected_ocean_mask),
    # so land around it drains into it, even with no budget for large low basins.
    monkeypatch.setattr(synthetic_relief, "DRAIN_KEEP_LOW_SHARE", 0.0)
    points, lat, land, base, area_km2 = _land_world()
    depth, inside = _bowl(points, 30.0, 90.0, 6.0, 1_000.0)
    elevation = base - depth
    hole = inside & (elevation <= 0.0)
    assert hole.any()
    land = land & ~hole

    out = synthetic_relief.drain_land(points, elevation, land, area_km2, seed=3)

    np.testing.assert_array_equal(out[~land], elevation[~land])
    end = _descent_end(points, out)
    assert np.all(hole[end[land & inside]])


def test_isolated_continental_hole_is_area_and_depth_bounded_without_touching_ocean(monkeypatch):
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree

    n = 12
    points = _arc(np.arange(n, dtype=float) * (360.0 / n))
    neighbours = cKDTree(points).query(points, k=3)[1][:, 1:]
    ocean = np.zeros(n, dtype=bool)
    ocean[6:10] = True
    monkeypatch.setattr(synthetic_relief, "connected_ocean_mask", lambda *_: ocean)
    monkeypatch.setattr(synthetic_relief, "MAX_ISOLATED_HOLE_AREA_KM2", 250_000.0)
    monkeypatch.setattr(synthetic_relief, "MAX_ISOLATED_HOLE_DEPTH_M", 1_050.0)

    elevation = np.array([-700.0, -800.0, -1_400.0, -900.0, 5.0, 5.0, -400.0, -400.0, -400.0, -400.0, 5.0, 5.0])
    continental = np.zeros(n, dtype=bool)
    continental[:6] = True
    continental[10:] = True
    area_km2 = np.full(n, 100_000.0)

    out = synthetic_relief._bound_isolated_continental_holes(points, elevation, continental, area_km2, neighbours)

    np.testing.assert_array_equal(out[ocean], elevation[ocean])
    np.testing.assert_array_equal(out[~(continental & ~ocean)], elevation[~(continental & ~ocean)])
    assert out[2] == -1_050.0
    assert np.count_nonzero((out[:4] <= 0.0)) == 2
    assert np.all(out[:4] >= elevation[:4])

    below = (out <= 0.0) & continental & ~ocean
    src = np.repeat(np.arange(n), neighbours.shape[1])
    dst = neighbours.ravel()
    edge = below[src] & below[dst]
    graph = coo_matrix((np.ones(edge.sum()), (src[edge], dst[edge])), shape=(n, n))
    count, labels = connected_components(graph, directed=False)
    for label in range(count):
        component = below & (labels == label)
        if component.any():
            assert area_km2[component].sum() <= synthetic_relief.MAX_ISOLATED_HOLE_AREA_KM2
    np.testing.assert_array_equal(
        out,
        synthetic_relief._bound_isolated_continental_holes(points, elevation, continental, area_km2, neighbours),
    )


def test_isolated_hole_depth_cap_does_not_raise_a_small_component(monkeypatch):
    from scipy.spatial import cKDTree

    n = 12
    points = _arc(np.arange(n, dtype=float) * (360.0 / n))
    neighbours = cKDTree(points).query(points, k=3)[1][:, 1:]
    ocean = np.zeros(n, dtype=bool)
    ocean[6:10] = True
    monkeypatch.setattr(synthetic_relief, "connected_ocean_mask", lambda *_: ocean)

    elevation = np.array([-700.0, -800.0, -1_400.0, -900.0, 5.0, 5.0, -400.0, -400.0, -400.0, -400.0, 5.0, 5.0])
    continental = np.zeros(n, dtype=bool)
    continental[:6] = True
    area_km2 = np.full(n, 10_000.0)

    out = synthetic_relief._bound_isolated_continental_holes(points, elevation, continental, area_km2, neighbours)

    np.testing.assert_array_equal(out[:4], np.maximum(elevation[:4], -1_050.0))
    np.testing.assert_array_equal(out[4:], elevation[4:])


def test_drain_land_applies_hole_bounds_when_continental_mask_is_supplied(monkeypatch):
    n = 12
    points = _arc(np.arange(n, dtype=float) * (360.0 / n))
    ocean = np.zeros(n, dtype=bool)
    ocean[6:10] = True
    monkeypatch.setattr(synthetic_relief, "connected_ocean_mask", lambda *_, **__: ocean)
    monkeypatch.setattr(synthetic_relief, "FLOW_NEIGHBOR_COUNT", 2)
    monkeypatch.setattr(synthetic_relief, "MAX_ISOLATED_HOLE_AREA_KM2", 250_000.0)

    elevation = np.array([-700.0, -800.0, -1_400.0, -900.0, 5.0, 5.0, -400.0, -400.0, -400.0, -400.0, 5.0, 5.0])
    continental = np.zeros(n, dtype=bool)
    continental[:6] = True
    continental[10:] = True
    land = elevation > 0.0
    area_km2 = np.full(n, 100_000.0)

    out = synthetic_relief.drain_land(points, elevation, land, area_km2, seed=17, continental=continental)

    assert np.count_nonzero(out[:4] <= 0.0) == 2
    assert out[2] == -1_050.0
    np.testing.assert_array_equal(out[6:10], elevation[6:10])


def test_drain_land_leaves_a_world_without_land_or_sea_unchanged():
    points = _sphere(200)
    elevation = np.linspace(-100.0, 100.0, 200)
    for land in (np.zeros(200, dtype=bool), np.ones(200, dtype=bool)):
        np.testing.assert_array_equal(synthetic_relief.drain_land(points, elevation, land, np.ones(200), seed=0), elevation)
