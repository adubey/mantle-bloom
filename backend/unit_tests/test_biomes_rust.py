"""Contract tests for the native biome classification and shading adapter and the biome
module's dispatch to it (#1039, #1184)."""

from __future__ import annotations

import numpy as np
import pytest
from app.hydroclimate import _biomes_rust, biomes


def test_uniform_land_biome_and_ocean_distance_limits():
    shape = (4, 8)
    biome_ids = biomes.smooth_biome_field(
        np.full(shape, 10.0), np.full(shape, 600.0), np.full(shape, 200.0),
        np.zeros(shape), np.zeros(shape, dtype=bool), lat_deg=np.full(4, 45.0),
    )
    assert np.all(biome_ids == biomes.koppen_index("Dfa"))
    ocean = np.ones(shape, dtype=bool)
    assert np.all(biomes.grid_continentality(ocean) == 0.0)
    assert np.all(biomes.grid_dist_to_land_rad(ocean) == 0.0)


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


def test_out_of_range_biome_ids_shade_factor():
    ids = np.array([-5, -5, 0, 0, 40, 42, 42, 99, 99, 99], dtype=np.int64)
    elev = np.array([10.0, 50.0, 100.0, 100.0, 20.0, 5.0, 15.0, 10.0, 10.0, 40.0], dtype=np.float64)
    rs_shade = biomes.biome_relative_shade_factor(ids, elev)
    lo, hi = biomes.BIOME_SHADE_MIN, biomes.BIOME_SHADE_MAX
    np.testing.assert_allclose(rs_shade, [lo, hi, 1, 1, 1, lo, hi, (lo + 1) / 2, (lo + 1) / 2, hi])


def test_shade_factor_keeps_grid_shape():
    ids = np.array([[1, 1, 2], [2, 1, 2]], dtype=np.int16)
    elev = np.array([[10.0, 30.0, 5.0], [5.0, 20.0, 9.0]], dtype=np.float32)
    rs_shade = _biomes_rust.biome_relative_shade_factor(ids, elev)
    assert rs_shade.shape == ids.shape


def test_biome_relative_shade_factor_propagates_nan():
    # Bucket 5 has a single NaN (len == 1 -> 1.0); bucket 1 has a NaN in len == 3 -> all NaN;
    # bucket 2 is finite (len == 2 -> 0.75, 1.25).
    ids = np.array([1, 1, 1, 2, 2, 5], dtype=np.int64)
    elev = np.array([10.0, np.nan, 20.0, 5.0, 15.0, np.nan], dtype=np.float64)
    rs_out = biomes.biome_relative_shade_factor(ids, elev)
    np.testing.assert_allclose(rs_out, [np.nan] * 3 + [biomes.BIOME_SHADE_MIN, biomes.BIOME_SHADE_MAX, 1])


def test_can_use_rust_biomes_monkeypatch_guards(monkeypatch):
    elev = np.zeros((4, 8), dtype=np.float64)
    lat = np.linspace(60.0, -60.0, 4)
    assert biomes._can_use_rust_biomes(elev, lat)[0] is True

    for attr in ("classify_koppen", "classify_koppen_soft", "classify_pelagic", "classify_pelagic_soft", "grid_continentality", "grid_dist_to_land_rad"):
        orig = getattr(biomes, attr)
        monkeypatch.setattr(biomes, attr, lambda *a, _o=orig, **kw: _o(*a, **kw))
        assert biomes._can_use_rust_biomes(elev, lat) == (False, None)
        monkeypatch.undo()
