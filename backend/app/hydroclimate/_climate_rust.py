"""Bindings to the Rust surface wind solver."""

import numpy as np

from .._native import require_rust

_rust = require_rust("solve_seasonal_winds_rs")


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
