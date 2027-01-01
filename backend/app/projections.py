"""Map projections for rendering the sphere to a 2D canvas.

Behrmann and Eckert IV are equal-area world maps; "globe" is the orthographic view of the
hemisphere facing the viewer (#497). All take/return radians and are vectorized over numpy
arrays of any shape. Output is in planar units for a unit-radius sphere (multiply by the
desired pixels-per-radian scale when rendering).
"""

from __future__ import annotations

import numpy as np

from ._generated_constants import (
    BEHRMANN_STANDARD_PARALLEL_DEG,
    ECKERT4_C as _ECKERT4_C,
    ECKERT4_RHS_SCALE as _ECKERT4_RHS_SCALE,
)

BEHRMANN_STANDARD_PARALLEL = np.radians(BEHRMANN_STANDARD_PARALLEL_DEG)


def behrmann(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Cylindrical equal-area projection, standard parallel 30 degrees."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    cos_phi0 = np.cos(BEHRMANN_STANDARD_PARALLEL)
    x = lon * cos_phi0
    y = np.sin(lat) / cos_phi0
    return x, y


# Newton converges quadratically from the lat/2 guess; double precision is reached in ~5
# iterations. Cap generously and break once the correction stops mattering.
_NEWTON_MAX_ITERS = 12
_NEWTON_TOL = 1e-14


def _eckert4_theta(lat: np.ndarray) -> np.ndarray:
    """Solve theta + sin(theta)cos(theta) + 2 sin(theta) = (2 + pi/2) sin(lat) for theta,
    via Newton's method, vectorized.

    Render grids repeat each latitude across every longitude column (1.28 M points, ~800
    distinct latitudes), so the solve runs on the unique values and is scattered back.
    """
    lat = np.asarray(lat, dtype=float)
    flat = np.ravel(lat)
    uniq, inverse = np.unique(flat, return_inverse=True)

    target = _ECKERT4_RHS_SCALE * np.sin(uniq)
    theta = uniq / 2.0  # standard starting guess
    for _ in range(_NEWTON_MAX_ITERS):
        sin_t, cos_t = np.sin(theta), np.cos(theta)
        f = theta + sin_t * cos_t + 2.0 * sin_t - target
        fprime = 2.0 * cos_t * (cos_t + 1.0)
        safe_fprime = np.where(np.abs(fprime) < 1e-9, 1e-9, fprime)
        step = f / safe_fprime
        theta = theta - step
        if np.max(np.abs(step)) < _NEWTON_TOL:
            break
    # Exact at the poles, where the Newton denominator vanishes.
    theta = np.where(np.isclose(np.abs(uniq), np.pi / 2), np.sign(uniq) * (np.pi / 2), theta)

    return theta[inverse].reshape(lat.shape)


def eckert4(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Pseudocylindrical equal-area projection (Snyder 1987)."""
    lon = np.asarray(lon, dtype=float)
    theta = _eckert4_theta(lat)
    x = _ECKERT4_C * lon * (1.0 + np.cos(theta))
    y = _ECKERT4_C * np.pi * np.sin(theta)
    return x, y


def flat_row(name: str, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and projected half-width at y. Longitude is linear across either map."""
    if name == "behrmann":
        c = np.cos(BEHRMANN_STANDARD_PARALLEL)
        return np.arcsin(np.clip(y * c, -1, 1)), np.full_like(y, np.pi * c, dtype=float)
    if name == "eckert4":
        # Invert the defining equation directly now that the ordinate gives sin(theta).
        radius = _ECKERT4_C * np.pi
        t = np.clip(y / radius, -1, 1)
        cos_theta = np.sqrt(1 - t*t)
        sin_lat = (np.arcsin(t) + t * (cos_theta + 2)) / _ECKERT4_RHS_SCALE
        return np.arcsin(np.clip(sin_lat, -1, 1)), radius * (1 + cos_theta)
    raise ValueError(f"Unknown flat projection {name!r}")


GLOBE = "globe"


def orthographic(lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Orthographic view from far out along +x (lat=0/lon=0 at the disc's centre). Points on
    the far hemisphere (`cos(lat) cos(lon) < 0`) land inside the same unit disc as the near
    ones, so callers must hide them -- see `is_far_side` and render_image's `_render_globe`."""
    lat = np.asarray(lat, dtype=float)
    lon = np.asarray(lon, dtype=float)
    return np.cos(lat) * np.sin(lon), np.sin(lat)


def is_far_side(lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """True where `orthographic` would put a point from the hemisphere facing away."""
    return np.cos(lat) * np.cos(lon) < 0.0


PROJECTIONS = {
    "behrmann": behrmann,
    "eckert4": eckert4,
    GLOBE: orthographic,
}


def project(name: str, lat: np.ndarray, lon: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    try:
        fn = PROJECTIONS[name]
    except KeyError as exc:
        raise ValueError(f"Unknown projection {name!r}; choices are {sorted(PROJECTIONS)}") from exc
    return fn(lat, lon)
