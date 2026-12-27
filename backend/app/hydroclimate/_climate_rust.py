"""Native diagnostic climate kernels (#1046)."""

import numpy as np

from .._native import require_rust

_rust = require_rust("offset_indices_rs", "smooth_along_coast_rs", "solve_seasonal_winds_rs")


def smooth_along_coast(u, v, ocean, lat, ambient_u, ambient_v, *constants):
    """Run the coastal Jacobi iterations on contiguous arrays."""
    return _rust.smooth_along_coast_rs(
        np.ascontiguousarray(u, dtype=np.float64), np.ascontiguousarray(v, dtype=np.float64),
        np.ascontiguousarray(ocean, dtype=bool),
        *(np.ascontiguousarray(a, dtype=np.float64) for a in (lat, ambient_u, ambient_v)),
        *constants,
    )


def supports_grid(ocean, *fields):
    """Keep NumPy semantics for nonstandard dtypes and shapes."""
    return (
        ocean.ndim == 2 and ocean.dtype == np.bool_ and ocean.size > 0
        and all(a.shape == ocean.shape and a.dtype == np.float64 for a in fields)
    )


def supports_lat(lat, height):
    """Keep NumPy behavior for nonstandard latitude grids."""
    return lat.shape == (height,) and lat.dtype == np.float64


def can_sample_offset(field, dir_u, dir_v, distance, lat):
    """Keep NumPy's casting behavior for unusual or non-finite inputs."""
    return (
        field.ndim == 2 and field.size > 0
        and dir_u.shape == dir_v.shape == field.shape
        and dir_u.dtype == dir_v.dtype == lat.dtype == np.float64
        and lat.shape == (field.shape[0],) and np.isfinite(distance) and abs(distance) <= 3600
        and np.max(np.abs(lat)) <= 3600
    )


def sample_at_offset(field, dir_u, dir_v, distance, lat):
    """Gather nearest cells after computing offset indices in Rust."""
    height, width = field.shape
    lon = -180.0 + (np.arange(width) + 0.5) * (360.0 / width)
    cos_lat = np.clip(np.cos(np.radians(lat)), 0.15, 1.0)
    indices = _rust.offset_indices_rs(
        np.ascontiguousarray(dir_u), np.ascontiguousarray(dir_v),
        np.ascontiguousarray(lat), np.ascontiguousarray(cos_lat), lon, float(distance),
    )
    if indices is None:
        return None
    rows, cols = indices
    return field[rows, cols]


def solve_seasonal_winds(
    model,
    seasonal_pressure_pa,
    z,
    cd,
    rot_c,
    rot_s,
    eddy,
    terrain,
    ridge_height,
    neighbours,
    valid,
    dx,
    dy,
    inv,
    omega_rad_s,
    air_density_kg_m3,
    extend_drag,
):
    """Resolve the HEALPix wind from the pressure field at each solstice."""
    return _rust.solve_seasonal_winds_rs(
        int(model),
        np.ascontiguousarray(seasonal_pressure_pa, dtype=np.float64),
        *(
            np.ascontiguousarray(arr, dtype=np.float64)
            for arr in (z, cd, rot_c, rot_s, eddy, terrain, ridge_height)
        ),
        np.ascontiguousarray(neighbours, dtype=np.int64),
        np.ascontiguousarray(valid, dtype=bool),
        *(np.ascontiguousarray(arr, dtype=np.float32) for arr in (dx, dy, inv)),
        float(omega_rad_s),
        float(air_density_kg_m3),
        bool(extend_drag),
    )
