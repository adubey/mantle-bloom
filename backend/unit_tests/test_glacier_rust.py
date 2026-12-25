"""Equivalence tests verifying `mantle_bloom_rust` matches Python/Numba glacier and sea-level solves."""

from __future__ import annotations

import copy
import re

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


def _assert_bit_identical(actual, expected):
    actual_array = np.ascontiguousarray(np.asarray(actual))
    expected_array = np.ascontiguousarray(np.asarray(expected))
    assert actual_array.dtype == expected_array.dtype
    assert actual_array.shape == expected_array.shape
    assert actual_array.tobytes() == expected_array.tobytes()


def _issue1303_flotation_case(case: str):
    points, neighbors, x, y, area = _make_sphere_patch(spacing_km=160.0, half_km=1280.0)
    radius = np.hypot(x, y)
    n = len(points)
    depth = np.zeros(n)
    ocean = np.zeros(n, dtype=bool)
    years = 1_000.0
    if case == "marine_shelf":
        elevation = np.where(radius < 500e3, 500.0, np.where(radius < 800e3, -150.0, -3000.0))
        depth[radius < 500e3] = 2500.0
        ocean = elevation < 0.0
        years = 2_000.0
    elif case == "legacy_floating":
        elevation = np.where(radius < 300e3, 500.0, -6000.0)
        ocean = elevation < 0.0
        depth[ocean] = 20.0
    elif case == "saturated_marine":
        elevation = np.where(radius < 200e3, 500.0, -5000.0)
        ocean = elevation < 0.0
        depth[radius < 200e3] = 4000.0
        years = 1_000_000.0
    elif case == "enclosed_basin":
        pit = radius < 250e3
        land_ring = (radius >= 250e3) & (radius < 900e3)
        elevation = np.where(pit, -60.0, np.where(land_ring, 500.0, -5000.0))
        ocean = (elevation < 0.0) & ~pit
        depth[pit] = 500.0
    else:
        raise AssertionError(f"unknown issue-1303 fixture: {case}")

    climate = ice_sheet.SurfaceClimate(
        np.full(n, 500.0), np.full(n, -30.0), np.zeros(n), np.ones(n, dtype=bool)
    )
    args = (
        points,
        neighbors,
        area,
        elevation,
        np.zeros(n),
        0.0,
        depth,
        climate,
        np.zeros(n),
        ocean,
        years,
    )
    return args, radius, ocean


def _assert_issue1303_ice_exact(actual, expected):
    for field in (
        "thickness",
        "covered",
        "warm_based",
        "balance_flux_m3_per_yr",
        "sliding_speed_m_per_yr",
        "calved_m3",
        "ice_release_depth_m",
        "surface_melt_depth_m",
        "bare_snowmelt_depth_m",
    ):
        _assert_bit_identical(getattr(actual, field), getattr(expected, field))
    for lhs, rhs in ((actual.ledger, expected.ledger),
                     (actual.frozen_precipitation, expected.frozen_precipitation)):
        assert vars(lhs).keys() == vars(rhs).keys()
        for field in vars(lhs):
            left, right = getattr(lhs, field), getattr(rhs, field)
            if isinstance(left, (float, np.floating)):
                _assert_bit_identical(left, right)
            else:
                assert left == right, field
    assert len(actual.bodies) == len(expected.bodies)
    for lhs, rhs in zip(actual.bodies, expected.bodies):
        assert vars(lhs).keys() == vars(rhs).keys()
        for field in vars(lhs):
            left, right = getattr(lhs, field), getattr(rhs, field)
            if isinstance(left, np.ndarray):
                _assert_bit_identical(left, right)
            elif isinstance(left, (float, np.floating)):
                _assert_bit_identical(left, right)
            else:
                assert left == right, field


def test_rust_extension_is_built_and_available():
    assert _glacier_rust.RUST_AVAILABLE is True


def test_step_ice_rust_matches_python_across_bodies_and_edge_cases(monkeypatch, capfd):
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

    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "C")
    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CL")
    d_cl, m_cl, ice_cl = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLE")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_AUDIT", "0")
    d_cle, m_cle, ice_cle = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    speculative_profile = capfd.readouterr().err
    assert "speculative_predictions:" in speculative_profile
    assert (
        re.search(r"speculative_predictions: [1-9][0-9]*", speculative_profile)
        or re.search(r"speculative_single_worker_suppressed: [1-9][0-9]*", speculative_profile)
        or re.search(r"speculative_suppressed_batches: [1-9][0-9]*", speculative_profile)
    )
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLEF")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_AUDIT", "0")
    d_clef, m_clef, ice_clef = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    band_profile = capfd.readouterr().err
    assert "band_materialization_requests:" in band_profile
    assert re.search(r"band_initial_deferred_edges: [1-9][0-9]*", band_profile)
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLF")
    d_clf, m_clf, ice_clf = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    monkeypatch.delenv("MANTLE_BLOOM_ICE_PROFILE")
    monkeypatch.delenv("MANTLE_BLOOM_ICE_AUDIT")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLS")
    d_cls, m_cls, ice_cls = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLR")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_PROFILE", "1")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_AUDIT", "0")
    d_clr, m_clr, ice_clr = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )
    repair_profile = capfd.readouterr().err
    body_profiles = [line for line in repair_profile.splitlines() if line.startswith("[ice-profile-body]")]
    assert body_profiles, "CLR integration fixture did not produce a Rust body profile"
    assert any(re.search(r"repair_attempts: [1-9][0-9]*", line) for line in body_profiles), (
        "CLR integration fixture did not exercise a flotation repair"
    )
    monkeypatch.delenv("MANTLE_BLOOM_ICE_PROFILE")
    monkeypatch.delenv("MANTLE_BLOOM_ICE_AUDIT")
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CLSR")
    d_clsr, m_clsr, ice_clsr = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )

    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, mobile, is_ocean, 2_000.0,
        margin_hint_m=hints, cost=cost,
    )

    _assert_bit_identical(d_rust, d_cl)
    _assert_bit_identical(m_rust, m_cl)
    _assert_bit_identical(d_cl, d_cle)
    _assert_bit_identical(m_cl, m_cle)
    _assert_bit_identical(d_cl, d_clf)
    _assert_bit_identical(m_cl, m_clf)
    _assert_bit_identical(d_cl, d_clef)
    _assert_bit_identical(m_cl, m_clef)
    _assert_bit_identical(d_cl, d_cls)
    _assert_bit_identical(m_cl, m_cls)
    _assert_bit_identical(d_cl, d_clr)
    _assert_bit_identical(m_cl, m_clr)
    _assert_bit_identical(d_cl, d_clsr)
    _assert_bit_identical(m_cl, m_clsr)
    for field in (
        "thickness", "covered", "warm_based", "balance_flux_m3_per_yr",
        "sliding_speed_m_per_yr", "calved_m3", "ice_release_depth_m",
        "surface_melt_depth_m", "bare_snowmelt_depth_m",
    ):
        _assert_bit_identical(getattr(ice_rust, field), getattr(ice_cl, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_cle, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_clf, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_clef, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_cls, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_clr, field))
        _assert_bit_identical(getattr(ice_cl, field), getattr(ice_clsr, field))
    for field in ("residual_m3", "closing_m3"):
        _assert_bit_identical(getattr(ice_rust.ledger, field), getattr(ice_cl.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_cle.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_clf.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_clef.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_cls.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_clr.ledger, field))
        _assert_bit_identical(getattr(ice_cl.ledger, field), getattr(ice_clsr.ledger, field))
    _assert_bit_identical(
        ice_rust.frozen_precipitation.retained_m3,
        ice_cl.frozen_precipitation.retained_m3,
    )
    _assert_bit_identical(
        ice_cl.frozen_precipitation.retained_m3,
        ice_cls.frozen_precipitation.retained_m3,
    )
    _assert_bit_identical(
        ice_cl.frozen_precipitation.retained_m3,
        ice_clf.frozen_precipitation.retained_m3,
    )
    _assert_bit_identical(
        ice_cl.frozen_precipitation.retained_m3,
        ice_clef.frozen_precipitation.retained_m3,
    )
    _assert_bit_identical(
        ice_cl.frozen_precipitation.retained_m3,
        ice_clr.frozen_precipitation.retained_m3,
    )
    _assert_bit_identical(
        ice_cl.frozen_precipitation.retained_m3,
        ice_clsr.frozen_precipitation.retained_m3,
    )
    assert len(ice_rust.bodies) == len(ice_cl.bodies)
    assert len(ice_cl.bodies) == len(ice_cls.bodies)
    assert len(ice_cl.bodies) == len(ice_clr.bodies)
    assert len(ice_cl.bodies) == len(ice_clsr.bodies)
    for body_c, body_cl in zip(ice_rust.bodies, ice_cl.bodies):
        np.testing.assert_array_equal(body_c.nodes, body_cl.nodes)
        np.testing.assert_array_equal(body_c.domain_nodes, body_cl.domain_nodes)
        _assert_bit_identical(body_c.margin_m, body_cl.margin_m)
        _assert_bit_identical(body_c.closing_m3, body_cl.closing_m3)
    for body_cl, body_cls in zip(ice_cl.bodies, ice_cls.bodies):
        np.testing.assert_array_equal(body_cl.nodes, body_cls.nodes)
        np.testing.assert_array_equal(body_cl.domain_nodes, body_cls.domain_nodes)
        _assert_bit_identical(body_cl.margin_m, body_cls.margin_m)
        _assert_bit_identical(body_cl.closing_m3, body_cls.closing_m3)
    for body_cl, body_clr in zip(ice_cl.bodies, ice_clr.bodies):
        np.testing.assert_array_equal(body_cl.nodes, body_clr.nodes)
        np.testing.assert_array_equal(body_cl.domain_nodes, body_clr.domain_nodes)
        _assert_bit_identical(body_cl.margin_m, body_clr.margin_m)
        _assert_bit_identical(body_cl.closing_m3, body_clr.closing_m3)
    for body_cl, body_clsr in zip(ice_cl.bodies, ice_clsr.bodies):
        np.testing.assert_array_equal(body_cl.nodes, body_clsr.nodes)
        np.testing.assert_array_equal(body_cl.domain_nodes, body_clsr.domain_nodes)
        _assert_bit_identical(body_cl.margin_m, body_clsr.margin_m)
        _assert_bit_identical(body_cl.closing_m3, body_clsr.closing_m3)

    other_depth, other_melt, other_ice = d_py, m_py, ice_py
    _assert_close(d_rust, other_depth)
    _assert_close(m_rust, other_melt)
    _assert_close(ice_rust.thickness, other_ice.thickness)
    _assert_close(ice_rust.covered, other_ice.covered)
    np.testing.assert_array_equal(ice_rust.warm_based, other_ice.warm_based)
    _assert_close(ice_rust.balance_flux_m3_per_yr, other_ice.balance_flux_m3_per_yr)
    _assert_close(ice_rust.sliding_speed_m_per_yr, other_ice.sliding_speed_m_per_yr)
    _assert_close(ice_rust.calved_m3, other_ice.calved_m3)
    for field in ("ice_release_depth_m", "surface_melt_depth_m", "bare_snowmelt_depth_m"):
        _assert_close(getattr(ice_rust, field), getattr(other_ice, field))
    assert len(ice_rust.bodies) == len(other_ice.bodies)
    for br, bp in zip(ice_rust.bodies, other_ice.bodies):
        np.testing.assert_array_equal(br.nodes, bp.nodes)
        np.testing.assert_array_equal(br.domain_nodes, bp.domain_nodes)
        assert br.margin_m == pytest.approx(bp.margin_m, rel=1e-12, abs=1e-12)
        assert br.closing_m3 == pytest.approx(bp.closing_m3, rel=1e-12, abs=1e-6)
    assert other_ice.ledger.residual_m3 == pytest.approx(
        0.0, abs=1e-12 * max(other_ice.ledger.closing_m3, 1.0)
    )
    assert other_ice.ledger.closing_m3 == pytest.approx(
        ice_rust.ledger.closing_m3, rel=1e-12, abs=1e-6
    )
    assert other_ice.frozen_precipitation.retained_m3 == pytest.approx(
        ice_rust.frozen_precipitation.retained_m3, rel=1e-12, abs=1e-6
    )
    _assert_close(m_rust, ice_rust.ice_release_depth_m + ice_rust.bare_snowmelt_depth_m)


@pytest.mark.parametrize(
    "case", ["marine_shelf", "legacy_floating", "saturated_marine", "enclosed_basin"]
)
def test_issue1303_repair_arms_match_marine_and_basin_scenarios(monkeypatch, case):
    assert _glacier_rust.RUST_AVAILABLE is True
    assert _glacier_rust.has_kernel("glacier_experiment_capabilities")
    args, radius, ocean = _issue1303_flotation_case(case)
    extension = _glacier_rust._rust

    outputs = {}
    for arm in ("CL", "CLE", "CLF", "CLEF", "CLR", "CLSR"):
        monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", arm)
        supported, selected, _version = extension.glacier_experiment_capabilities()
        assert {"CL", "CLE", "CLF", "CLEF", "CLR", "CLSR"}.issubset(supported)
        assert selected == arm
        outputs[arm] = ice_sheet.step_ice(*args)

    depth_cl, melt_cl, ice_cl = outputs["CL"]
    for arm in ("CLE", "CLF", "CLEF", "CLR", "CLSR"):
        depth, melt, ice = outputs[arm]
        _assert_bit_identical(depth, depth_cl)
        _assert_bit_identical(melt, melt_cl)
        _assert_issue1303_ice_exact(ice, ice_cl)

    if case == "marine_shelf":
        shelf = ocean & (radius < 800e3)
        assert np.any(depth_cl[shelf] > 0.0)
        unloaded_bed = args[3] - args[4]
        grounded_load = lithosphere.grounded_ice_load_kg_m2(
            depth_cl, unloaded_bed, 0.0, ocean
        )
        retained = depth_cl > 0.0
        assert np.any(retained)
        assert np.all(grounded_load[retained] > 0.0), (
            "Rust retained ice that is not grounded on the unloaded bed"
        )
    elif case == "legacy_floating":
        assert np.all(depth_cl[ocean] == 0.0)
        assert ice_cl.ledger.calved_m3 > 0.0
    elif case == "saturated_marine":
        assert ice_cl.bodies and any(body.saturated for body in ice_cl.bodies)
        assert ice_cl.ledger.calved_m3 > 0.0
    else:
        pit = radius < 250e3
        assert np.any(depth_cl[pit] > 0.0)
        assert ice_cl.ledger.calved_m3 == 0.0

    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    depth_py, melt_py, ice_py = ice_sheet.step_ice(*args)
    _assert_close(depth_cl, depth_py)
    _assert_close(melt_cl, melt_py)
    for field in (
        "thickness",
        "covered",
        "balance_flux_m3_per_yr",
        "sliding_speed_m_per_yr",
        "calved_m3",
        "ice_release_depth_m",
        "surface_melt_depth_m",
        "bare_snowmelt_depth_m",
    ):
        _assert_close(getattr(ice_cl, field), getattr(ice_py, field))
    np.testing.assert_array_equal(ice_cl.warm_based, ice_py.warm_based)
    assert len(ice_cl.bodies) == len(ice_py.bodies)
    for body_cl, body_py in zip(ice_cl.bodies, ice_py.bodies):
        np.testing.assert_array_equal(body_cl.nodes, body_py.nodes)
        np.testing.assert_array_equal(body_cl.domain_nodes, body_py.domain_nodes)
        assert body_cl.margin_m == pytest.approx(body_py.margin_m, rel=1e-12, abs=1e-12)
        assert body_cl.closing_m3 == pytest.approx(body_py.closing_m3, rel=1e-12, abs=1e-6)
        assert body_cl.overflow_m3 == pytest.approx(body_py.overflow_m3, rel=1e-12, abs=1e-6)
        assert body_cl.saturated == body_py.saturated
    assert ice_cl.ledger.closing_m3 == pytest.approx(ice_py.ledger.closing_m3, rel=1e-12, abs=1e-6)
    assert ice_cl.ledger.calved_m3 == pytest.approx(ice_py.ledger.calved_m3, rel=1e-12, abs=1e-6)
    assert ice_cl.ledger.overflow_m3 == pytest.approx(ice_py.ledger.overflow_m3, rel=1e-12, abs=1e-6)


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
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "C")
    d_rust, m_rust, ice_rust = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, **kwargs,
    )
    monkeypatch.setenv("MANTLE_BLOOM_ICE_ARM", "CL")
    d_cl, m_cl, ice_cl = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, **kwargs,
    )
    monkeypatch.setattr(_glacier_rust, "RUST_AVAILABLE", False)
    d_py, m_py, ice_py = ice_sheet.step_ice(
        pts, nb, area, elev, defl, 0.0, prev_depth, climate, np.zeros(n), np.zeros(n, dtype=bool),
        2_000.0, **kwargs,
    )
    _assert_bit_identical(d_rust, d_cl)
    _assert_bit_identical(m_rust, m_cl)
    _assert_bit_identical(ice_rust.surface_melt_depth_m, ice_cl.surface_melt_depth_m)
    _assert_close(d_rust, d_py)
    _assert_close(m_rust, m_py)
    _assert_close(ice_rust.surface_melt_depth_m, ice_py.surface_melt_depth_m)
