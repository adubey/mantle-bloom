"""Contract tests for the native biome classification and shading adapter and the biome
module's dispatch to it (#1039, #1184)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from app.hydroclimate import _biomes_rust, biomes
from scipy.ndimage import distance_transform_edt


def test_biome_kernels_are_available():
    assert _biomes_rust.RUST_AVAILABLE is True


def test_biome_kernels_match_python(monkeypatch):
    rng = np.random.default_rng(7)
    h, w = 48, 96
    is_ocean = rng.random((h, w)) < 0.45
    temp = np.linspace(-25.0, 28.0, h)[:, None] + rng.normal(0.0, 3.0, (h, w))
    precip = np.exp(rng.uniform(3.0, 8.0, (h, w)))
    elev = np.where(is_ocean, -2000.0, rng.uniform(0.0, 4500.0, (h, w)))
    # Introduce exact ties to verify rankdata(method="average") parity.
    elev[10:20, 10:20] = 500.0
    lat = np.linspace(88.0, -88.0, h)
    has_ice = is_ocean & (temp < -2.0)
    sea_w = np.where(has_ice, 0.85, 0.15)

    cont_rs = biomes.grid_continentality(is_ocean)
    dist_rs = biomes.grid_dist_to_land_rad(is_ocean)
    w_id_rs, w_sh_rs, ru_rs = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean,
        lat_deg=lat, axial_tilt_deg=23.5, has_sea_ice=has_ice, sea_ice_weight=sea_w,
    )
    shade_rs = biomes.biome_relative_shade_factor(w_id_rs, elev)

    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    cont_py = biomes.grid_continentality(is_ocean)
    dist_py = biomes.grid_dist_to_land_rad(is_ocean)
    w_id_py, w_sh_py, ru_py = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean,
        lat_deg=lat, axial_tilt_deg=23.5, has_sea_ice=has_ice, sea_ice_weight=sea_w,
    )
    shade_py = biomes.biome_relative_shade_factor(w_id_py, elev)

    np.testing.assert_allclose(cont_rs, cont_py, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(dist_rs, dist_py, rtol=1e-12, atol=1e-12)
    np.testing.assert_array_equal(w_id_rs, w_id_py)
    np.testing.assert_array_equal(ru_rs, ru_py)
    np.testing.assert_allclose(w_sh_rs, w_sh_py, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(shade_rs, shade_py, rtol=1e-12, atol=1e-12)


def test_all_land_and_all_ocean_edt_continentality_biome_parity(monkeypatch):
    land = np.ones((4, 8), dtype=bool)
    np.testing.assert_allclose(_biomes_rust.grid_edt(land), distance_transform_edt(land), rtol=0.0, atol=1e-12)

    all_land_ocean = np.zeros((4, 8), dtype=bool)
    all_ocean = np.ones((4, 8), dtype=bool)
    temp = np.full((4, 8), 10.0, dtype=np.float64)
    precip = np.full((4, 8), 600.0, dtype=np.float64)
    elev = np.full((4, 8), 200.0, dtype=np.float64)
    slope = np.zeros((4, 8), dtype=np.float64)
    lat_1d = np.full(4, 45.0, dtype=np.float64)

    rs_cont = biomes.grid_continentality(all_land_ocean)
    rs_dist = biomes.grid_dist_to_land_rad(all_land_ocean)
    rs_ids = biomes.smooth_biome_field(temp, precip, elev, slope, all_land_ocean, lat_deg=lat_1d)
    rs_blend = _biomes_rust.smooth_biome_field_blend(temp, precip, all_land_ocean, lat_1d, 23.5)

    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py_cont = biomes.grid_continentality(all_land_ocean)
    py_dist = biomes.grid_dist_to_land_rad(all_land_ocean)
    py_ids = biomes.smooth_biome_field(temp, precip, elev, slope, all_land_ocean, lat_deg=lat_1d)

    np.testing.assert_allclose(rs_cont, py_cont, atol=1e-12)
    np.testing.assert_allclose(rs_dist, py_dist, atol=1e-12)
    np.testing.assert_array_equal(rs_ids, py_ids)
    np.testing.assert_array_equal(rs_blend[0], py_ids)
    assert np.all(rs_ids == biomes.koppen_index("Dfa"))

    # All-ocean EDT must stay 0.0 for distance-to-land and continentality.
    monkeypatch.undo()
    assert np.all(biomes.grid_continentality(all_ocean) == 0.0)
    assert np.all(biomes.grid_dist_to_land_rad(all_ocean) == 0.0)


def test_eccentric_orbit_bypasses_rust_biome_dispatch(monkeypatch):
    from app import planet

    called = {"count": 0}

    def _boom(*args, **kwargs):
        called["count"] += 1
        raise RuntimeError("rust biome dispatch reached")

    monkeypatch.setattr(_biomes_rust, "smooth_biome_field_blend", _boom)
    h, w = 8, 12
    temp = np.full((h, w), 10.0)
    precip = np.full((h, w), 600.0)
    elev = np.zeros((h, w))
    slope = np.zeros((h, w))
    is_ocean = np.zeros((h, w), dtype=bool)
    lat = np.linspace(45.0, -45.0, h)
    # Circular orbit still dispatches to Rust.
    with pytest.raises(RuntimeError, match="rust biome dispatch reached"):
        biomes.smooth_biome_field(temp, precip, elev, slope, is_ocean, lat_deg=lat)
    with pytest.raises(RuntimeError, match="rust biome dispatch reached"):
        biomes.smooth_biome_field_blend(temp, precip, elev, slope, is_ocean, lat_deg=lat)
    # Eccentric orbit runs Python for both smooth_biome_field and smooth_biome_field_blend.
    called["count"] = 0
    orb = planet.OrbitSeason(eccentricity=0.1, perihelion_sin_mean=1.0)
    ids = biomes.smooth_biome_field(temp, precip, elev, slope, is_ocean, lat_deg=lat, orbit=orb)
    blend = biomes.smooth_biome_field_blend(temp, precip, elev, slope, is_ocean, lat_deg=lat, orbit=orb)
    assert called["count"] == 0
    assert ids.shape == (h, w)
    assert blend[0].shape == (h, w)


def test_biome_kernels_match_python_at_non_earth_radius(monkeypatch):
    from app import planet

    # A fixed physical shoreline distance (300 km) is open ocean at every radius; without
    # radius scaling the 2-degree angular band would read as shelf on a larger planet.
    h, w = 16, 32
    is_ocean = np.ones((h, w), dtype=bool)
    is_ocean[:4, :] = False
    temp = np.full((h, w), 20.0)
    precip = np.full((h, w), 800.0)
    elev = np.where(is_ocean, -2000.0, 100.0)
    lat = np.linspace(80.0, -80.0, h)
    radius_km = 2.0 * planet.EARTH_RADIUS_KM
    rs = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean, lat_deg=lat,
        axial_tilt_deg=23.5, planet_radius_km=radius_km,
    )
    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean, lat_deg=lat,
        axial_tilt_deg=23.5, planet_radius_km=radius_km,
    )
    np.testing.assert_array_equal(rs[0], py[0])
    np.testing.assert_array_equal(rs[2], py[2])
    np.testing.assert_allclose(rs[1], py[1], rtol=1e-12, atol=1e-12)


def test_smooth_biome_field_blend_accepts_a_latitude_grid():
    temp = np.linspace(-20.0, 25.0, 4)[:, None] + np.zeros((4, 8))
    precip = np.full((4, 8), 700.0)
    is_ocean = np.zeros((4, 8), dtype=bool)
    lat_1d = np.linspace(60.0, -60.0, 4)
    from_vector = _biomes_rust.smooth_biome_field_blend(temp, precip, is_ocean, lat_1d, 23.5)
    from_grid = _biomes_rust.smooth_biome_field_blend(temp, precip, is_ocean, np.repeat(lat_1d[:, None], 8, axis=1), 23.5)
    for a, b in zip(from_vector, from_grid):
        np.testing.assert_array_equal(a, b)


def test_smooth_biome_field_blend_sea_ice_shape_mismatch_raises_value_error():
    temp = np.zeros((4, 8), dtype=np.float64)
    precip = np.full((4, 8), 500.0, dtype=np.float64)
    is_ocean = np.ones((4, 8), dtype=bool)
    lat = np.linspace(60.0, -60.0, 4)

    with pytest.raises(ValueError, match="has_sea_ice"):
        _biomes_rust.smooth_biome_field_blend(
            temp, precip, is_ocean, lat, 23.5, has_sea_ice=np.zeros((3, 8), dtype=bool)
        )
    with pytest.raises(ValueError, match="sea_ice_weight"):
        _biomes_rust.smooth_biome_field_blend(
            temp, precip, is_ocean, lat, 23.5, sea_ice_weight=np.zeros((3, 8), dtype=np.float64)
        )


def test_out_of_range_biome_ids_shade_factor_parity(monkeypatch):
    ids = np.array([-5, -5, 0, 0, 40, 42, 42, 99, 99, 99], dtype=np.int64)
    elev = np.array([10.0, 50.0, 100.0, 100.0, 20.0, 5.0, 15.0, 10.0, 10.0, 40.0], dtype=np.float64)
    rs_shade = biomes.biome_relative_shade_factor(ids, elev)
    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py_shade = biomes.biome_relative_shade_factor(ids, elev)
    np.testing.assert_allclose(rs_shade, py_shade, rtol=0.0, atol=1e-12)


def test_shade_factor_keeps_grid_shape(monkeypatch):
    ids = np.array([[1, 1, 2], [2, 1, 2]], dtype=np.int16)
    elev = np.array([[10.0, 30.0, 5.0], [5.0, 20.0, 9.0]], dtype=np.float32)
    rs_shade = _biomes_rust.biome_relative_shade_factor(ids, elev)
    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py_shade = biomes.biome_relative_shade_factor(ids, elev)
    assert rs_shade.shape == ids.shape
    np.testing.assert_allclose(rs_shade, py_shade, rtol=0.0, atol=1e-12)


def test_biome_relative_shade_factor_propagates_nan_like_python(monkeypatch):
    # Bucket 5 has a single NaN (len == 1 -> 1.0); bucket 1 has a NaN in len == 3 -> all NaN;
    # bucket 2 is finite (len == 2 -> 0.75, 1.25).
    ids = np.array([1, 1, 1, 2, 2, 5], dtype=np.int64)
    elev = np.array([10.0, np.nan, 20.0, 5.0, 15.0, np.nan], dtype=np.float64)
    rs_out = biomes.biome_relative_shade_factor(ids, elev)
    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py_out = biomes.biome_relative_shade_factor(ids, elev)
    np.testing.assert_allclose(rs_out, py_out, rtol=0.0, atol=1e-12, equal_nan=True)


def test_can_use_rust_biomes_monkeypatch_guards(monkeypatch):
    elev = np.zeros((4, 8), dtype=np.float64)
    lat = np.linspace(60.0, -60.0, 4)
    assert biomes._can_use_rust_biomes(elev, lat)[0] is True

    for attr in ("classify_koppen", "classify_koppen_soft", "classify_pelagic", "classify_pelagic_soft", "grid_continentality", "grid_dist_to_land_rad"):
        orig = getattr(biomes, attr)
        monkeypatch.setattr(biomes, attr, lambda *a, _o=orig, **kw: _o(*a, **kw))
        assert biomes._can_use_rust_biomes(elev, lat) == (False, None)
        monkeypatch.undo()

    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    assert biomes._can_use_rust_biomes(elev, lat) == (False, None)


def test_stale_module_missing_biome_exports_falls_back(caplog):
    assert _biomes_rust._resolve_rust_module(_biomes_rust._rust) is _biomes_rust._rust
    with caplog.at_level("WARNING", logger=_biomes_rust.__name__):
        resolved = _biomes_rust._resolve_rust_module(SimpleNamespace(grid_edt=object()))
    assert resolved is None
    assert "smooth_biome_field_blend_rs" in caplog.text
    assert "bin/build_rust.py" in caplog.text


def test_biome_kernels_match_python_with_non_default_forcing_factors(monkeypatch):
    rng = np.random.default_rng(11)
    h, w = 24, 48
    is_ocean = rng.random((h, w)) < 0.35
    temp = np.linspace(-20.0, 25.0, h)[:, None] + rng.normal(0.0, 2.0, (h, w))
    precip = np.exp(rng.uniform(3.0, 8.0, (h, w)))
    elev = np.where(is_ocean, -2000.0, rng.uniform(0.0, 3500.0, (h, w)))
    lat = np.linspace(88.0, -88.0, h)
    kwargs = dict(
        lat_deg=lat, axial_tilt_deg=27.0, pressure_factor=0.8, year_factor=1.1,
    )
    rs_ids, rs_share, rs_ru = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean, **kwargs,
    )
    monkeypatch.setattr(_biomes_rust, "RUST_AVAILABLE", False)
    py_ids, py_share, py_ru = biomes.smooth_biome_field_blend(
        temp, precip, elev, np.zeros_like(elev), is_ocean, **kwargs,
    )
    np.testing.assert_array_equal(rs_ids, py_ids)
    np.testing.assert_array_equal(rs_ru, py_ru)
    np.testing.assert_allclose(rs_share, py_share, rtol=1e-12, atol=1e-12)
