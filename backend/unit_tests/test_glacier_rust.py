"""Native glacier body ownership at the plastic solver threshold."""

import numpy as np
from scipy.sparse import csr_matrix

from app.hydroclimate import _glacier_rust, ice_sheet


def test_step_ice_preserves_equal_distance_ownership_at_three_node_cutoff():
    # Edges 0-2, 1-2, 0-3 with equal lengths and seeds 0, 1: cell 2 sits at equal graph distance
    # from both seeds, right at the ICE_BODY_MIN_NODES (= 3) domain-size cutoff.
    n = 4
    rows = [0, 2, 1, 2, 0, 3]
    cols = [2, 0, 2, 1, 3, 0]
    w_m = np.full(len(rows), 100_000.0)
    graph = csr_matrix((w_m, (rows, cols)), shape=(n, n))
    step_m = 100_000.0
    rg = _glacier_rust.build_march_graph(graph, step_m)

    pts = np.eye(3)[np.arange(n) % 3]
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1e9)
    elev = np.zeros(n)
    defl = np.zeros(n)
    prev_depth = np.array([1500.0, 1500.0, 0.0, 0.0])
    temp = np.array([-15.0, -15.0, 15.0, 15.0])
    amp = np.full(n, 5.0)
    precip = np.full(n, 500.0)
    is_ocean = np.zeros(n, dtype=bool)
    mobile = np.zeros(n)
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0)

    _, _, ice = ice_sheet.step_ice(
        pts, nb, area, elev, defl, -500.0, prev_depth, climate, mobile, is_ocean, 250.0,
        graph=graph, graph_step_m=step_m, rust_graph=rg,
    )

    assert [b.domain_nodes.tolist() for b in ice.bodies] == [[0, 3], [1, 2]]


def _make_sphere_patch(spacing_km: float = 120.0, half_km: float = 1200.0):
    from scipy.spatial import cKDTree
    from app.elevation_lines import PLANET_RADIUS_KM
    from app.hydroclimate import hydrology

    r_m = PLANET_RADIUS_KM * 1000.0
    m = int(half_km / spacing_km) + 1
    g = np.arange(-m, m + 1, dtype=float)
    gx, gy = (a.ravel() for a in np.meshgrid(g, g))
    x = (gx + 0.5 * (gy % 2)) * spacing_km * 1e3
    y = gy * (np.sqrt(3.0) / 2.0) * spacing_km * 1e3
    pts = np.stack([np.ones_like(x), x / r_m, y / r_m], axis=1)
    pts /= np.linalg.norm(pts, axis=1)[:, None]
    nb = cKDTree(pts).query(pts, hydrology.FLOW_NEIGHBOR_COUNT + 1)[1][:, 1:]
    area = np.full(len(pts), spacing_km**2 * (np.sqrt(3.0) / 2.0) * 1e6)
    return pts, nb, x, y, area


def test_step_ice_split_snow_and_ice_gains_and_predictor_tail():
    from app.hydroclimate import _glacier_rust

    assert hasattr(_glacier_rust._rust, "SUPPORTS_SPLIT_ICE_CONTRAST")
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=900.0)
    n = len(pts)
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, 800.0, 0.0)
    prev_depth = np.where(r < 160e3, 300.0, 0.0)
    temp = np.where(r < 400e3, -2.0, 4.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 500.0)
    kwargs = dict(margin_hint_m=None, cost=ice_sheet.march_cost("approx-pred"))

    def _run_two(snow_c: float, ice_c: float):
        climate = ice_sheet.SurfaceClimate(
            precip, temp, amp, temp < 0.0, ice_contrast=ice_c, snow_contrast=snow_c,
        )
        pred: dict = {}
        d1, _, _ = ice_sheet.step_ice(
            pts, nb, area, elev, np.zeros(n), 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
            20.0, predictor_state=pred, **kwargs,
        )
        d2, m2, ice2 = ice_sheet.step_ice(
            pts, nb, area, elev, np.zeros(n), 0.0, d1, climate, np.zeros(n), np.zeros(n, dtype=bool),
            20.0, predictor_state=pred, **kwargs,
        )
        assert pred.get("rust_prev") is not None
        assert np.all(np.isfinite(d2)) and np.all(np.isfinite(m2))
        return d2, ice2

    _, ice_a = _run_two(0.81, 1.19)
    _, ice_b = _run_two(1.19, 0.81)
    _, ice_zero = _run_two(0.0, 1.19)
    assert not np.allclose(ice_a.surface_melt_depth_m, ice_b.surface_melt_depth_m)
    assert np.all(np.isfinite(ice_zero.surface_melt_depth_m))


def test_step_ice_uniform_body_split_snow_and_ice_sensitivity():
    import pytest

    pts, nb, x, y, area = _make_sphere_patch(spacing_km=200.0, half_km=600.0)
    n = len(pts)
    center = int(np.argmin(np.hypot(x, y)))
    is_ocean = np.ones(n, dtype=bool)
    is_ocean[center] = False
    bed = np.where(is_ocean, -10_000.0, 500.0)
    prev_depth = np.zeros(n)
    prev_depth[center] = 250.0
    temp = np.full(n, -2.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 500.0)
    c_a = ice_sheet.SurfaceClimate(precip, temp, amp, np.ones(n, dtype=bool), ice_contrast=1.19, snow_contrast=0.81)
    c_b = ice_sheet.SurfaceClimate(precip, temp, amp, np.ones(n, dtype=bool), ice_contrast=1.19, snow_contrast=1.19)
    d_a, _, ice_a = ice_sheet.step_ice(
        pts, nb, area, bed, np.zeros(n), 0.0, prev_depth, c_a, np.zeros(n), is_ocean, 10.0,
    )
    d_b, _, _ = ice_sheet.step_ice(
        pts, nb, area, bed, np.zeros(n), 0.0, prev_depth, c_b, np.zeros(n), is_ocean, 10.0,
    )
    assert len(ice_a.bodies) == 1
    assert len(ice_a.bodies[0].nodes) == 1
    assert d_a[center] != pytest.approx(d_b[center])


def test_step_ice_deep_ocean_node_cannot_bridge_separate_bodies():
    # Cold land node (0) separated from a warm ice-free eligible land node (2) only by an ocean
    # bridge node (1). Deep (-4000 m) ocean blocks traversal; shallow (-200 m) ocean allows it.
    n = 3
    rows = [0, 1, 1, 2]
    cols = [1, 0, 2, 1]
    w_m = np.full(len(rows), 100_000.0)
    graph = csr_matrix((w_m, (rows, cols)), shape=(n, n))
    step_m = 100_000.0
    rg = _glacier_rust.build_march_graph(graph, step_m)

    pts = np.eye(3)
    nb = np.zeros((n, 3), dtype=int)
    area = np.full(n, 1.0e10)
    defl = np.zeros(n)
    prev_depth = np.array([500.0, 0.0, 0.0])
    temp = np.array([-20.0, -20.0, 20.0])
    amp = np.full(n, 5.0)
    precip = np.full(n, 500.0)
    is_ocean = np.array([False, True, False])
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0)

    depth_deep, _, ice_deep = ice_sheet.step_ice(
        pts, nb, area, np.array([200.0, -4000.0, 200.0]), defl, 0.0, prev_depth, climate,
        np.zeros(n), is_ocean, 250.0, graph=graph, graph_step_m=step_m, rust_graph=rg,
    )
    assert len(ice_deep.bodies) == 1
    assert ice_deep.bodies[0].domain_nodes.tolist() == [0]
    assert depth_deep[1] == 0.0 and depth_deep[2] == 0.0
    assert ice_deep.covered[1] == 0.0

    _, _, ice_shallow = ice_sheet.step_ice(
        pts, nb, area, np.array([200.0, -200.0, 200.0]), defl, 0.0, prev_depth, climate,
        np.zeros(n), is_ocean, 250.0, graph=graph, graph_step_m=step_m, rust_graph=rg,
    )
    assert len(ice_shallow.bodies) == 1
    assert sorted(ice_shallow.bodies[0].domain_nodes.tolist()) == [0, 1, 2]


def test_build_march_graph_from_points_matches_symmetric_graph_and_median():
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=640.0)
    radius_m = 6_371_000.0
    sym = ice_sheet.symmetric_graph(pts, nb, radius_m)
    step_py = ice_sheet.median_edge_m(sym)
    rg_old = _glacier_rust.build_march_graph(sym, step_py, nb)
    rg_new = _glacier_rust.build_march_graph_from_points(pts, nb, radius_m, include_flood=True)

    assert rg_new.step_m == step_py

    # Also check exact rounding-order parity on small-angle great-circle arcs (0.002 rad).
    theta = 0.002 * np.arange(16)
    arc_pts = np.column_stack([np.cos(theta), np.sin(theta), np.zeros_like(theta)])
    arc_nb = np.column_stack([np.clip(np.arange(16) - 1, 0, 15), np.clip(np.arange(16) + 1, 0, 15)]).astype(np.int64)
    arc_sym = ice_sheet.symmetric_graph(arc_pts, arc_nb, radius_m)
    arc_rg = _glacier_rust.build_march_graph_from_points(arc_pts, arc_nb, radius_m, include_flood=False)
    assert arc_rg.step_m == ice_sheet.median_edge_m(arc_sym)

    # Check seeded flood levels and step_ice agree bit-for-bit.
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, 600.0, -200.0)
    seed = elev <= 0.0
    fl_old = _glacier_rust.seeded_flood_levels(elev, nb, seed, rust_graph=rg_old)
    fl_new = _glacier_rust.seeded_flood_levels(elev, nb, seed, rust_graph=rg_new)
    np.testing.assert_array_equal(fl_new, fl_old)

    climate = ice_sheet.SurfaceClimate(
        np.full(len(pts), 500.0), np.where(r < 350e3, -6.0, 5.0), np.full(len(pts), 8.0), r < 350e3,
    )
    d_old, m_old, _ = ice_sheet.step_ice(
        pts, nb, area, elev, np.zeros(len(pts)), 0.0, np.where(r < 200e3, 200.0, 0.0),
        climate, np.zeros(len(pts)), seed, 250.0, rust_graph=rg_old,
    )
    d_new, m_new, _ = ice_sheet.step_ice(
        pts, nb, area, elev, np.zeros(len(pts)), 0.0, np.where(r < 200e3, 200.0, 0.0),
        climate, np.zeros(len(pts)), seed, 250.0, rust_graph=rg_new,
    )
    np.testing.assert_array_equal(d_new, d_old)
    np.testing.assert_array_equal(m_new, m_old)


def test_solve_sea_level_connected_memo_matches_unmemoized_across_march_substeps():
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=640.0)
    r = np.hypot(x, y)
    elev = (400.0 - r / 1000.0).astype(float)
    seed = elev <= 0.0
    rg = _glacier_rust.build_march_graph_from_points(pts, nb, 6_371_000.0, include_flood=True)
    base_vol = float(np.dot(area[seed], np.clip(0.0 - elev[seed], 0.0, None)))

    # Substep 1 (miss -> populates memo with headroom), substep 2 (hit with high-elevation
    # abrasion + slightly higher bracket), substep 3 (miss due to coastal bed change),
    # substep 4 (miss due to changed seed).
    cases = [
        (elev.copy(), seed.copy(), np.zeros(len(pts)), base_vol, (-25.0, 25.0)),
        (np.where(elev > 100.0, elev - 5.0, elev), seed.copy(), np.where(elev > 100.0, 2.0, 0.0), base_vol * 0.99, (-24.0, 26.0)),
        (np.where(np.abs(elev) < 20.0, elev - 10.0, elev), seed.copy(), np.zeros(len(pts)), base_vol * 1.02, (-24.0, 26.0)),
        (elev.copy(), elev <= 15.0, np.zeros(len(pts)), base_vol * 1.05, (-10.0, 40.0)),
    ]
    for z, s, iw, vol, bracket in cases:
        got = _glacier_rust.solve_sea_level_connected(
            z, area, vol, s, nb, bracket=bracket, ice_water_m=iw, rust_graph=rg,
        )
        want = _glacier_rust.solve_sea_level_connected(
            z, area, vol, s, nb, bracket=bracket, ice_water_m=iw, rust_graph=None,
        )
        assert got == want
