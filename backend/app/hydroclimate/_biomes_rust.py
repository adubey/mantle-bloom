"""Optional Rust kernels for biome classification and relief shading (#1039, #1184).

Depends only on the extension and NumPy, so `biomes` can dispatch to it without importing
the rendering bridge (`app._render_rust`). The Python reference algorithms, and the choice
between them and these kernels, stay in `biomes`."""

import logging
import os

import numpy as np

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError
    import mantle_bloom_rust as _imported_rust
except ImportError:
    _imported_rust = None

_REQUIRED_RUST_EXPORTS = ("grid_edt", "smooth_biome_field_blend_rs", "biome_relative_shade_factor_rs")


def _resolve_rust_module(mod):
    """`mod` when it has every export this adapter calls, else None after a stale-build warning."""
    if mod is None:
        return None
    missing = [name for name in _REQUIRED_RUST_EXPORTS if not hasattr(mod, name)]
    if missing:
        logging.getLogger(__name__).warning(
            "mantle_bloom_rust is missing biome exports %s (stale build?); falling back to "
            "Python. Rebuild with `backend/.venv/bin/python bin/build_rust.py` or `./bin/setup.sh`.",
            missing,
        )
        return None
    return mod


_rust = _resolve_rust_module(_imported_rust)
RUST_AVAILABLE: bool = _rust is not None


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
