"""Rust kernels for biome classification and relief shading (#1039, #1184)."""

import numpy as np

from .._native import require_rust

_rust = require_rust("biome_relative_shade_factor_rs", "grid_edt", "smooth_biome_field_blend_rs")


def _f64(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.float64)


def _bool(arr) -> np.ndarray:
    return np.ascontiguousarray(arr, dtype=np.bool_)


def grid_edt(mask: np.ndarray) -> np.ndarray:
    """2D Euclidean distance transform of a boolean grid, matching
    `scipy.ndimage.distance_transform_edt`."""
    return _rust.grid_edt(_bool(mask))


def smooth_biome_field_blend(
    temperature_c: np.ndarray,
    precipitation_mm: np.ndarray,
    is_ocean: np.ndarray,
    lat_deg: np.ndarray,
    axial_tilt_deg: float,
    has_sea_ice: np.ndarray | None = None,
    sea_ice_weight: np.ndarray | None = None,
    pressure_factor: float = 1.0,
    year_factor: float = 1.0,
    planet_radius_km: float = 6371.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Smoothed biome classification plus the top-two soft blend over (H, W) grids:
    `(winner_ids, winner_share, runner_up_ids)`, as `biomes.smooth_biome_field_blend` returns.
    `lat_deg` is a row vector or a grid whose rows are constant. Raises ValueError on a sea-ice
    array whose shape differs from the grid's."""
    lat = np.asarray(lat_deg, dtype=np.float64)
    if lat.ndim == 2:
        lat = lat[:, 0]
    return _rust.smooth_biome_field_blend_rs(
        _f64(temperature_c),
        _f64(precipitation_mm),
        _bool(is_ocean),
        _f64(lat),
        float(axial_tilt_deg),
        None if has_sea_ice is None else _bool(has_sea_ice),
        None if sea_ice_weight is None else _f64(sea_ice_weight),
        float(pressure_factor),
        float(year_factor),
        float(planet_radius_km),
    )


def biome_relative_shade_factor(biome_ids: np.ndarray, elevation_m: np.ndarray) -> np.ndarray:
    """Per-class, rank-based relief shade factor with tied elevations sharing a rank; same
    shape as `biome_ids`. Same contract as `biomes.biome_relative_shade_factor`."""
    ids = np.asarray(biome_ids)
    elev = np.asarray(elevation_m)
    out = _rust.biome_relative_shade_factor_rs(
        np.ascontiguousarray(ids.reshape(-1), dtype=np.int64),
        _f64(elev.reshape(-1)),
    )
    return out.reshape(ids.shape)
