"""Equivalence tests verifying `mantle_bloom_rust` matches Python/Numba glacier and sea-level solves."""

from __future__ import annotations

import copy

import numpy as np
import pytest
from scipy.sparse import csr_matrix
from scipy.spatial import cKDTree

from app import lithosphere, world as world_mod
from app.elevation_lines import PLANET_RADIUS_KM
from app.hydroclimate import _glacier_rust, eustasy, hydrology, ice_sheet


def _make_sphere_patch(spacing_km: float = 120.0, half_km: float = 1200.0):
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


def _assert_close(actual: np.ndarray, expected: np.ndarray, rtol: float = 1e-12, atol: float = 1e-12):
    np.testing.assert_allclose(actual, expected, rtol=rtol, atol=atol, equal_nan=True)


def test_rust_extension_is_built_and_available():
    assert _glacier_rust.RUST_AVAILABLE is True


def test_step_ice_rust_matches_python_across_bodies_and_edge_cases(monkeypatch):
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=140.0, half_km=1100.0)
    n = len(pts)
    r1 = np.hypot(x + 420e3, y)
    r2 = np.hypot(x - 520e3, y - 300e3)

    bed = np.where(r1 < 350e3, 1200.0, 200.0) - np.where(x > 750e3, 2500.0, 0.0)
    defl = np.linspace(-20.0, 50.0, n)
    elev = bed + defl
    is_ocean = bed < -500.0
    prev_depth = np.where(r1 < 220e3, 900.0, 0.0)
    # Include a 1-node isolated body (< ICE_BODY_MIN_NODES) and a floating stray node.
    prev_depth[0] = 50.0
    is_ocean[0] = False
    ocean_nodes = np.flatnonzero(is_ocean)
    if len(ocean_nodes) > 0:
        prev_depth[ocean_nodes[0]] = 50.0

    temp = np.where((r1 < 420e3) | (r2 < 260e3), -18.0, 6.0)
    temp[0] = -12.0
    amp = np.where(np.arange(n) % 7 == 0, 0.0, 12.0)
    precip = np.where(r1 < 500e3, 600.0, 200.0)
    fric = np.linspace(0.0, 0.04, n)
    dry_snow = np.where(temp < 0.0, precip * 0.8, 0.0)
    bed_frozen = np.where(np.arange(n) % 11 == 0, 25.0, 0.0)
    mobile = np.linspace(0.0, 30.0, n)
    hints = np.where(r1 < 250e3, 150_000.0, np.nan)

    climate = ice_sheet.SurfaceClimate(
        precip, temp, amp, temp < 0.0,
        frictional_heat_w_m2=fric, dry_snow_mm=dry_snow, bed_frozen_snow_mm=bed_frozen,
    )
    cost = ice_sheet.march_cost("cheap-substep-limited")

    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )

    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )

    _assert_close(d_rust, d_py)
    _assert_close(m_rust, m_py)
    _assert_close(ice_rust.thickness, ice_py.thickness)
    _assert_close(ice_rust.covered, ice_py.covered)
    np.testing.assert_array_equal(ice_rust.warm_based, ice_py.warm_based)
    _assert_close(ice_rust.balance_flux_m3_per_yr, ice_py.balance_flux_m3_per_yr)
    _assert_close(ice_rust.sliding_speed_m_per_yr, ice_py.sliding_speed_m_per_yr)
    _assert_close(ice_rust.calved_m3, ice_py.calved_m3)
    for field in ("ice_release_depth_m", "surface_melt_depth_m", "bare_snowmelt_depth_m"):
        _assert_close(getattr(ice_rust, field), getattr(ice_py, field))
    _assert_close(m_rust, ice_rust.ice_release_depth_m + ice_rust.bare_snowmelt_depth_m)
    assert len(ice_rust.bodies) == len(ice_py.bodies)
    for br, bp in zip(ice_rust.bodies, ice_py.bodies):
        np.testing.assert_array_equal(br.nodes, bp.nodes)
        np.testing.assert_array_equal(br.domain_nodes, bp.domain_nodes)
        assert br.margin_m == pytest.approx(bp.margin_m, rel=1e-12, abs=1e-12)
        assert br.closing_m3 == pytest.approx(bp.closing_m3, rel=1e-12, abs=1e-6)
    assert ice_rust.ledger.residual_m3 == pytest.approx(0.0, abs=1e-12 * max(ice_rust.ledger.closing_m3, 1.0))
    assert ice_rust.ledger.closing_m3 == pytest.approx(ice_py.ledger.closing_m3, rel=1e-12, abs=1e-6)
    assert ice_rust.frozen_precipitation.retained_m3 == pytest.approx(
        ice_py.frozen_precipitation.retained_m3, rel=1e-12, abs=1e-6
    )


def test_eustasy_and_ocean_mask_rust_match_python(monkeypatch):
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=140.0, half_km=900.0)
    r = np.hypot(x, y)
    elev = np.where(r < 400e3, -200.0, np.where(r < 650e3, 300.0, -500.0))
    elev_nan = elev.copy()
    elev_nan[3] = np.nan
    seed = r > 700e3
    ice_water = np.where((r > 500e3) & (r < 620e3), 150.0, 0.0)
    prior_ocean = r > 680e3

    w = world_mod.World(seed=1, node_density=1.0)
    budget = float(np.dot(area, np.clip(-50.0 - elev, 0.0, None))) * 0.8

    levels_rust = eustasy._seeded_flood_levels(elev_nan, nb, seed)
    sl_rust = eustasy._solve_sea_level_connected(
        w, elev, area, budget, seed_is_ocean=seed, seed_neighbor_idx=nb,
        bracket=(-400.0, 100.0), ice_water_m=ice_water,
    )
    comp_rust = hydrology._below_sea_components(elev <= -100.0, nb)
    mask_rust = hydrology.connected_ocean_mask(
        pts, elev, -100.0, nb, areas_m2=area, prior_ocean=prior_ocean,
    )

    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    levels_py = eustasy._seeded_flood_levels(elev_nan, nb, seed)
    sl_py = eustasy._solve_sea_level_connected(
        w, elev, area, budget, seed_is_ocean=seed, seed_neighbor_idx=nb,
        bracket=(-400.0, 100.0), ice_water_m=ice_water,
    )
    comp_py = hydrology._below_sea_components(elev <= -100.0, nb)
    mask_py = hydrology.connected_ocean_mask(
        pts, elev, -100.0, nb, areas_m2=area, prior_ocean=prior_ocean,
    )

    np.testing.assert_array_equal(levels_rust, levels_py)
    assert sl_rust == pytest.approx(sl_py, rel=1e-12, abs=1e-12)
    np.testing.assert_array_equal(comp_rust, comp_py)
    np.testing.assert_array_equal(mask_rust, mask_py)


def test_march_graph_ocean_mask_memo_matches_python_across_re_solves(monkeypatch):
    # #1100: the march graph reuses its last ocean mask (or its below-sea-level bodies) while
    # the inputs are unchanged. Along a march-like sequence -- sea level creeping across a
    # shelf, each mask the next call's prior, then a prior edited as Earth's strait forcing
    # does -- every mask must equal the Python classification of the same call.
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=140.0, half_km=900.0)
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, -300.0, np.where(r < 600e3, 200.0, -1_000.0))
    elev = np.where((r > 400e3) & (r < 480e3), -40.0, elev)  # an enclosed basin
    elev = np.where((r >= 600e3) & (r < 700e3), -5.0 + (np.arange(len(r)) % 11), elev)  # shelf
    graph = ice_sheet.symmetric_graph(pts, nb)
    rust_graph = _glacier_rust.build_march_graph(graph, ice_sheet.median_edge_m(graph), nb)

    def masks(use_rust: bool):
        monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", use_rust)
        prior, out = None, []
        for step, sea_level in enumerate((0.0, 0.0, 0.2, 2.5, 2.5, 2.5, -3.0, -3.0, -3.0)):
            if step == 5:
                prior = prior.copy()
                prior[np.flatnonzero(elev == -40.0)[:3]] = True
            mask = hydrology.connected_ocean_mask(
                pts, elev, sea_level, nb, areas_m2=area, prior_ocean=prior,
                rust_graph=rust_graph if use_rust else None,
            )
            out.append(mask)
            prior = mask
        return out

    rust, python = masks(True), masks(False)
    assert len({m.tobytes() for m in python}) > 1, "sea level should move the mask"
    for step, (mr, mp) in enumerate(zip(rust, python)):
        np.testing.assert_array_equal(mr, mp, err_msg=f"re-solve {step}")


def test_march_helpers_rust_match_python():
    n = 64
    rng = np.random.default_rng(42)
    elev = rng.uniform(-1000.0, 3000.0, n)
    defl = rng.uniform(-200.0, 0.0, n)
    depth = rng.uniform(0.0, 1500.0, n)
    ocean = elev < 0.0
    hc = rng.choice([0.0, 11_000.0, 35_000.0], size=n)
    hm = np.full(n, 80_000.0)
    rho = np.full(n, lithosphere.RHO_CONTINENTAL_CRUST)
    temp0 = rng.uniform(-25.0, 15.0, n)

    t_rust, f_rust = _glacier_rust.march_substep_prep(elev, defl, depth, 0.0, ocean, hc, hm, rho, temp0)
    unloaded = elev - defl
    load = lithosphere.grounded_ice_load_kg_m2(depth, unloaded, 0.0, ocean)
    target = lithosphere.ice_load_deflection(hc, hm, rho, load)
    t_py = ice_sheet.air_temperature_at_elevation(temp0, defl, target)
    f_py = (t_py < hydrology.FREEZE_POINT_C) | (depth >= hydrology.GLACIER_VISIBLE_DEPTH_M)
    _assert_close(t_rust, t_py)
    np.testing.assert_array_equal(f_rust, f_py)

    sliding = rng.uniform(0.0, 40.0, n)
    cover_r, cover_p = rng.uniform(0.0, 20.0, n), None
    cover_p = cover_r.copy()
    head_r = rng.uniform(0.0, 100.0, n)
    head_p = head_r.copy()
    craton = rng.uniform(0.2, 1.0, n)
    raw_r, raw_p = np.zeros(n), np.zeros(n)
    abr_r, abr_p = np.zeros(n), np.zeros(n)
    we_r, we_p = elev.copy(), elev.copy()

    cut_r = _glacier_rust.apply_march_abrasion(sliding, 250.0, 1.5, ocean, cover_r, head_r, craton, raw_r, abr_r, we_r)
    monkeypatch_guard = _glacier_rust.RUST_AVAILABLE
    _glacier_rust.RUST_AVAILABLE = False
    try:
        cut_p = hydrology._apply_march_abrasion(sliding, 250.0, 1.5, ocean, cover_p, head_p, craton, raw_p, abr_p, we_p)
    finally:
        _glacier_rust.RUST_AVAILABLE = monkeypatch_guard

    assert cut_r == pytest.approx(cut_p, rel=1e-12, abs=1e-12)
    _assert_close(cover_r, cover_p)
    _assert_close(head_r, head_p)
    _assert_close(raw_r, raw_p)
    _assert_close(abr_r, abr_p)
    _assert_close(we_r, we_p)


_COARSE_OPENING = None


def _step_coarse_world(monkeypatch, *, use_rust: bool):
    global _COARSE_OPENING
    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", use_rust)
    # One generation for both solver arms, and a 10 kyr step: parity from the same opening
    # state is the claim, not the integration span.
    if _COARSE_OPENING is None:
        _COARSE_OPENING = world_mod.generate_world(seed=0, node_density=0.5, climate_density=0.5, fluid_density=0.5)
        _COARSE_OPENING.wind_model = "diagnostic"
    w = copy.deepcopy(_COARSE_OPENING)
    melt_total = 0.0
    last_closing = 0.0
    orig_step_ice = ice_sheet.step_ice

    def _record(*args, **kwargs):
        nonlocal melt_total, last_closing
        depth, melt_m, ice = orig_step_ice(*args, **kwargs)
        melt_total += float(np.dot(melt_m, args[2]))
        last_closing = float(ice.ledger.closing_m3)
        return depth, melt_m, ice

    monkeypatch.setattr(ice_sheet, "step_ice", _record)
    for _ in range(2):
        world_mod.step_world(w, 10_000.0)
    return w, last_closing, melt_total


def test_step_world_rust_matches_python_at_coarse_density(monkeypatch):
    w_rust, close_rust, melt_rust = _step_coarse_world(monkeypatch, use_rust=True)
    w_py, close_py, melt_py = _step_coarse_world(monkeypatch, use_rust=False)

    assert w_rust.sea_level_m == pytest.approx(w_py.sea_level_m, rel=1e-9, abs=1e-6)
    assert close_rust == pytest.approx(close_py, rel=1e-8, abs=1e-6)
    assert melt_rust == pytest.approx(melt_py, rel=1e-8, abs=1e-6)
    for pr, pp in zip(w_rust.plates, w_py.plates):
        _assert_close(pr.collect("elevation"), pp.collect("elevation"), rtol=1e-8, atol=1e-5)
        _assert_close(pr.collect("glacier_depth"), pp.collect("glacier_depth"), rtol=1e-8, atol=1e-5)


def test_step_ice_preserves_equal_distance_ownership_at_three_node_cutoff(monkeypatch):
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
    temp = np.full(n, -15.0)
    amp = np.full(n, 5.0)
    precip = np.full(n, 500.0)
    is_ocean = np.zeros(n, dtype=bool)
    mobile = np.zeros(n)
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0)

    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, -500.0, prev_depth, climate, mobile, is_ocean, 250.0,
        graph=graph, graph_step_m=step_m, rust_graph=rg,
    )

    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, -500.0, prev_depth, climate, mobile, is_ocean, 250.0,
        graph=graph, graph_step_m=step_m,
    )

    _assert_close(d_rust, d_py)
    _assert_close(m_rust, m_py)
    assert [b.domain_nodes.tolist() for b in ice_rust.bodies] == [b.domain_nodes.tolist() for b in ice_py.bodies]
    assert ice_rust.ledger.closing_m3 == pytest.approx(ice_py.ledger.closing_m3, rel=1e-12, abs=1e-6)


def test_step_ice_rust_matches_python_with_non_default_ice_contrast(monkeypatch):
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=900.0)
    n = len(pts)
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, 800.0, 0.0)
    defl = np.zeros(n)
    prev_depth = np.where(r < 160e3, 300.0, 0.0)
    temp = np.where(r < 400e3, -8.0, 2.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 500.0)
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0, ice_contrast=1.2)
    kwargs = dict(margin_hint_m=None, cost=ice_sheet.march_cost("cheap-substep-limited"))
    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, **kwargs,
    )
    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, **kwargs,
    )
    _assert_close(d_rust, d_py)
    _assert_close(m_rust, m_py)
    _assert_close(ice_rust.surface_melt_depth_m, ice_py.surface_melt_depth_m)


@pytest.mark.parametrize("snow_c,ice_c", [(0.81, 1.19), (1.19, 0.81), (0.0, 1.19)])
def test_step_ice_rust_matches_python_with_split_snow_and_ice_gains(monkeypatch, snow_c, ice_c):
    assert _glacier_rust.has_kernel("SUPPORTS_SPLIT_ICE_CONTRAST")
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=900.0)
    n = len(pts)
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, 800.0, 0.0)
    defl = np.zeros(n)
    prev_depth = np.where(r < 160e3, 300.0, 0.0)
    temp = np.where(r < 400e3, -2.0, 4.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 500.0)
    climate = ice_sheet.SurfaceClimate(
        precip, temp, amp, temp < 0.0, ice_contrast=ice_c, snow_contrast=snow_c,
    )
    kwargs = dict(margin_hint_m=None, cost=ice_sheet.march_cost("approx-pred"))
    pred_rust: dict = {}
    pred_py: dict = {}
    # Two consecutive substeps so the predictor tail is populated and checked under split gains.
    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, predictor_state=pred_rust, **kwargs,
    )
    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, d_rust, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, predictor_state=pred_rust, **kwargs,
    )
    assert pred_rust.get("rust_prev") is not None
    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, predictor_state=pred_py, **kwargs,
    )
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, d_py, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, predictor_state=pred_py, **kwargs,
    )
    _assert_close(d_rust, d_py)
    _assert_close(m_rust, m_py)
    _assert_close(ice_rust.surface_melt_depth_m, ice_py.surface_melt_depth_m)


@pytest.mark.parametrize("missing", ["SUPPORTS_SPLIT_ICE_CONTRAST", "step_ice"])
@pytest.mark.parametrize("snow_c,ice_c", [(1.0, 1.0), (0.81, 1.19)])
def test_step_ice_falls_back_to_python_when_native_kernel_missing(monkeypatch, missing, snow_c, ice_c):
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=200.0, half_km=600.0)
    n = len(pts)
    called = []
    orig_has_kernel = _glacier_rust.has_kernel
    monkeypatch.setattr(_glacier_rust, "has_kernel", lambda name: False if name == missing else orig_has_kernel(name))
    monkeypatch.setattr(_glacier_rust, "step_ice", lambda *_a, **_kw: called.append(1))
    climate = ice_sheet.SurfaceClimate(
        np.full(n, 500.0), np.full(n, -2.0), np.full(n, 10.0), np.ones(n, dtype=bool),
        ice_contrast=ice_c, snow_contrast=snow_c,
    )
    d, m, _ = ice_sheet.step_ice(
        pts, nb, area, np.zeros(n), np.zeros(n), 0.0, np.full(n, 100.0),
        climate, np.zeros(n), np.zeros(n, dtype=bool), 1_000.0,
    )
    assert called == []
    assert np.all(np.isfinite(d))
    assert np.all(np.isfinite(m))


def test_step_ice_split_gain_swapping_changes_surface_melt():
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=900.0)
    n = len(pts)
    r = np.hypot(x, y)
    elev = np.where(r < 300e3, 800.0, 0.0)
    prev_depth = np.where(r < 160e3, 300.0, 0.0)
    temp = np.where(r < 400e3, -2.0, 4.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 500.0)
    c_a = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0, ice_contrast=1.19, snow_contrast=0.81)
    c_b = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0, ice_contrast=0.81, snow_contrast=1.19)
    _, _, ice_a = ice_sheet.step_ice(
        pts, nb, area, elev, np.zeros(n), 0.0, prev_depth, c_a, np.zeros(n), np.zeros(n, dtype=bool), 2_000.0,
    )
    _, _, ice_b = ice_sheet.step_ice(
        pts, nb, area, elev, np.zeros(n), 0.0, prev_depth, c_b, np.zeros(n), np.zeros(n, dtype=bool), 2_000.0,
    )
    assert not np.allclose(ice_a.surface_melt_depth_m, ice_b.surface_melt_depth_m)


def test_step_ice_uniform_body_split_snow_and_ice_parity(monkeypatch):
    # Isolate a single land center node surrounded by deep ocean so Rust takes the uniform-body path.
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

    def _run(snow_c, ice_c, use_rust):
        climate = ice_sheet.SurfaceClimate(
            precip, temp, amp, np.ones(n, dtype=bool), ice_contrast=ice_c, snow_contrast=snow_c,
        )
        with monkeypatch.context() as mp:
            if not use_rust:
                mp.setattr(_glacier_rust, "RUST_AVAILABLE", False)
            return ice_sheet.step_ice(
                pts, nb, area, bed, np.zeros(n), 0.0, prev_depth, climate,
                np.zeros(n), is_ocean, 10.0,
            )

    d_rust_a, m_rust_a, ice_rust_a = _run(0.81, 1.19, True)
    d_py_a, m_py_a, ice_py_a = _run(0.81, 1.19, False)
    d_rust_b, _, _ = _run(1.19, 1.19, True)
    assert len(ice_rust_a.bodies) == 1
    assert len(ice_rust_a.bodies[0].nodes) == 1
    _assert_close(d_rust_a, d_py_a)
    _assert_close(m_rust_a, m_py_a)
    _assert_close(ice_rust_a.surface_melt_depth_m, ice_py_a.surface_melt_depth_m)
    assert d_rust_a[center] != pytest.approx(d_rust_b[center])


@pytest.mark.parametrize("preset", ["approx-root-loose", "approx-pred", "approx-pred-tight", "approx-pred-v2"])
def test_step_ice_approx_presets_match_python_across_substeps(monkeypatch, preset):
    """#1263 Avenue A presets (loose root tol, trial flotation cap, predictor-corrector)
    must match between Rust and Python across consecutive substeps with predictor handoff
    and close the ice ledger to round-off."""
    pts, nb, x, y, area = _make_sphere_patch(spacing_km=140.0, half_km=1100.0)
    n = len(pts)
    r = np.hypot(x, y)
    bed = np.where(r < 420e3, 900.0, -350.0)
    defl = np.zeros(n)
    is_ocean = bed < -200.0
    temp = np.where(r < 500e3, -15.0, 5.0)
    amp = np.full(n, 10.0)
    precip = np.full(n, 550.0)
    mobile = np.full(n, 15.0)
    climate = ice_sheet.SurfaceClimate(precip, temp, amp, temp < 0.0)
    cost = ice_sheet.march_cost(preset)

    def _run(use_rust: bool):
        monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", use_rust)
        depth = np.where(r < 260e3, 750.0, 0.0)
        hints = None
        pred_state: dict = {}
        last = None
        for _ in range(3):
            depth, melt, ice = ice_sheet.step_ice(
                pts, nb, area, bed, defl, 0.0, depth, climate, mobile, is_ocean, 500.0,
                margin_hint_m=hints, cost=cost, predictor_state=pred_state,
            )
            hints = ice_sheet.margin_hints(n, ice.bodies)
            assert abs(ice.ledger.residual_m3) <= 1e-11 * max(ice.ledger.closing_m3, 1.0)
            last = (depth, melt, ice)
        return last

    d_rust, m_rust, ice_rust = _run(True)
    d_py, m_py, ice_py = _run(False)
    _assert_close(d_rust, d_py, rtol=1e-10, atol=1e-10)
    _assert_close(m_rust, m_py, rtol=1e-10, atol=1e-10)
    _assert_close(ice_rust.sliding_speed_m_per_yr, ice_py.sliding_speed_m_per_yr, rtol=1e-10, atol=1e-10)
    assert ice_rust.ledger.closing_m3 == pytest.approx(ice_py.ledger.closing_m3, rel=1e-10, abs=1e-6)
