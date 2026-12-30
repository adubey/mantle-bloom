"""Python bindings for HEALPix CFD stencils and advection."""

from __future__ import annotations

import numpy as np

from .._native import require_rust
from ..healpix_grid import HealpixGrid

_rust_cfd = require_rust(
    "AtmosphereContext", "cfd_advect_f64_rs", "cfd_advect_rs", "cfd_gradient_rs", "cfd_stencil_f64_rs",
    "cfd_stencil_rs",
)

# The irregular neighbour stencil needs extra headroom over the regular-grid CFL limit.
CFL_STENCIL_SAFETY_DIVISOR = 6.0


def min_spacing_m(grid: HealpixGrid) -> float:
    return float(grid.neighbour_distance_m[grid.neighbour_valid].min()) / CFL_STENCIL_SAFETY_DIVISOR


def _stencil(op, field, second, grid, weight=0.0):
    # Promote mixed inputs together. Both Rust variants use the grid's float32 geometry.
    single = field.dtype == second.dtype == np.float32
    dtype = np.float32 if single else np.float64
    first = np.ascontiguousarray(field, dtype=dtype)
    geometry = (
        np.ascontiguousarray(grid.neighbours, dtype=np.int64),
        np.ascontiguousarray(grid.neighbour_valid, dtype=bool),
        np.ascontiguousarray(grid.neighbour_dx_m, dtype=np.float32),
        np.ascontiguousarray(grid.neighbour_dy_m, dtype=np.float32),
        np.ascontiguousarray(grid.gradient_inv, dtype=np.float32),
    )
    if single and op == "gradient":
        return _rust_cfd.cfd_gradient_rs(first, *geometry)
    second = np.ascontiguousarray(second, dtype=dtype)
    if single:
        result = _rust_cfd.cfd_stencil_rs(op, first, second, *geometry, weight)
        return result.astype(np.float32) if op == "noise" else result
    result = _rust_cfd.cfd_stencil_f64_rs(op, first, second, *geometry, weight)
    return result if op == "gradient" else result[0]


def gradient(field: np.ndarray, grid: HealpixGrid) -> tuple[np.ndarray, np.ndarray]:
    return _stencil("gradient", field, field, grid)


def laplacian(field: np.ndarray, grid: HealpixGrid) -> np.ndarray:
    return _stencil("laplacian", field, field, grid)


def divergence(u: np.ndarray, v: np.ndarray, grid: HealpixGrid) -> np.ndarray:
    return _stencil("divergence", u, v, grid)


def grid_noise_filter(field: np.ndarray, grid: HealpixGrid, weight: float = 0.05) -> np.ndarray:
    return _stencil("noise", field, field, grid, weight)


def semi_lagrangian_advect(field: np.ndarray, u: np.ndarray, v: np.ndarray, dt_s: float, grid: HealpixGrid) -> np.ndarray:
    single = all(a.dtype == np.float32 for a in (field, u, v))
    kernel = _rust_cfd.cfd_advect_rs if single else _rust_cfd.cfd_advect_f64_rs
    dtype = np.float32 if single else np.float64
    geometry = np.ascontiguousarray(np.stack((grid.world_xyz, grid.east, grid.north)), dtype=np.float64)
    return kernel(
        *(np.ascontiguousarray(a, dtype=dtype) for a in (field, u, v)),
        dt_s, geometry, grid.planet_radius_m, grid.nside, grid.order,
    )
