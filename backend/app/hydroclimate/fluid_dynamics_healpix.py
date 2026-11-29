"""HEALPix-native twins of `fluid_dynamics.py`'s six stencil kernels (spec section 4.2) --
same signatures/semantics wherever possible, operating on flat `(npix,)` arrays over a
`healpix_grid.HealpixGrid`'s precomputed neighbour table instead of `(H, W)` row/col
indexing. `cfl_substeps`/`coriolis_parameter` are reused directly from `fluid_dynamics.py`
(confirmed grid-agnostic, see that module). The polar zonal filter/sponge-drag pair is simply
not ported here -- there is no polar singularity on an equal-area grid to compensate for.

**Gradient/Laplacian/divergence** use a per-pixel weighted least-squares fit against each
pixel's own (up to 8) neighbours' tangent-plane offsets (precomputed once at grid build time,
`HealpixGrid.gradient_inv`/`neighbour_dx_m`/`neighbour_dy_m`) rather than a fixed 5-point
stencil -- HEALPix neighbours aren't perfectly axis-aligned or equidistant the way a regular
lat/lon grid's row/col neighbours are, so a least-squares plane fit (the standard meshless-
gradient technique) is the appropriate generalization, not an approximation of convenience.

**Rust-native when supported, with Numba fallbacks.** The HEALPix CFD operations and
atmospheric step use Rust for the production float32 grid; the f64 standalone stencils use
the matching Rust entry points. Remaining geometry and flow fallbacks stay Numba-backed.
This module's own prior docstring
reasoned that HEALPix grids here (a few thousand to ~50k pixels, `NSIDE_CHOICES`) stay
"comfortably within NumPy's own vectorized performance envelope" -- true of any *one* call,
but profiling `step_world` at production density (12 plates, node/climate/fluid density
1.0) found `gradient` alone consuming ~66% of total step time, because it's called thousands
of times per tectonic step (several times per fluid substep, `MAX_SUBSTEPS_PER_STEP` up to
2000 substeps per solver per step). Exactly the call-count-not-array-size mismatch
`fluid_dynamics.py`'s own equirectangular stencils hit before *their* JIT pass (see that
module's `_NUMBA_JIT_KWARGS` docstring) -- each plain-NumPy call here paid the same
allocate-a-temporary-per-op cost (`neighbour_field`, `b`, two `np.sum(..., axis=1)` reductions)
every single substep. The native Rust wrappers operate on the precomputed neighbour table and
avoid per-call copies of that geometry; the atmospheric step owns one reusable context for a
whole step. Numba kernels remain as a compatible fallback for environments without the
extension.
"""

from __future__ import annotations

import os

import numpy as np
from numba import njit, prange

from ..healpix_grid import PLANET_RADIUS_M, HealpixGrid, ang2pix_nest_scalar

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError
    import mantle_bloom_rust as _rust_cfd
except ImportError:
    _rust_cfd = None

# Same convention as fluid_dynamics.py's own _NUMBA_JIT_KWARGS (see that module's docstring
# for cache=True/parallel=True/fastmath=True's own rationale) -- kept as a separate constant
# here (not imported from there) since these kernels' signatures are HEALPix-specific.
_NUMBA_JIT_KWARGS = {"cache": True, "parallel": True, "fastmath": True}

# fluid_dynamics.cfl_substeps' own 0.4 safety factor was tuned against v1's fixed 5-point
# row/col stencil; this module's least-squares gradient (and the Laplacian composed from it)
# has a larger effective amplification factor on HEALPix's irregular neighbour spacing --
# confirmed directly: the shallow-water gravity-wave mode was still exponentially unstable at
# a CFL-computed dt with an extra safety factor of 2 (u/eta both diverging within ~50
# substeps), stable at an extra factor of 4, used here with headroom. Every `cfl_substeps`
# call in this module's callers (atmosphere_cfd.py/ocean_cfd.py) divides its own
# min-spacing input by this before passing it in, rather than each re-deriving/re-confirming
# the same factor independently.
CFL_STENCIL_SAFETY_DIVISOR = 6.0


# Shared with the Rust StencilOp enum: a dtype change must not change the operation.
_STENCIL_GRADIENT = "gradient"
_STENCIL_LAPLACIAN = "laplacian"
_STENCIL_DIVERGENCE = "divergence"
_STENCIL_NOISE = "noise"


def _native_stencil_grid(grid):
    return (
        grid.neighbours.dtype == np.int64 and grid.neighbour_valid.dtype == np.bool_
        and all(a.dtype == np.float32 for a in (grid.neighbour_dx_m, grid.neighbour_dy_m, grid.gradient_inv))
    )


def _can_use_rust_stencil(grid, *fields):
    return _rust_cfd is not None and hasattr(_rust_cfd, "cfd_stencil_rs") and _native_stencil_grid(grid) and all(a.dtype == np.float32 for a in fields)


def _rust_stencil(op, field, second, grid, weight=0.0):
    kernel = _rust_cfd.cfd_stencil_f64_rs if field.dtype == np.float64 else _rust_cfd.cfd_stencil_rs
    return kernel(
        op, np.ascontiguousarray(field), np.ascontiguousarray(second),
        np.ascontiguousarray(grid.neighbours, dtype=np.int64), np.ascontiguousarray(grid.neighbour_valid),
        np.ascontiguousarray(grid.neighbour_dx_m), np.ascontiguousarray(grid.neighbour_dy_m),
        np.ascontiguousarray(grid.gradient_inv), weight,
    )


def _can_use_rust_f64(grid, *fields):
    return _rust_cfd is not None and hasattr(_rust_cfd, "cfd_stencil_f64_rs") and _native_stencil_grid(grid) and all(a.dtype == np.float64 for a in fields)


def min_spacing_m(grid: HealpixGrid) -> float:
    return float(grid.neighbour_distance_m[grid.neighbour_valid].min()) / CFL_STENCIL_SAFETY_DIVISOR


@njit(**_NUMBA_JIT_KWARGS)
def _gradient_kernel(
    field: np.ndarray,
    neighbours: np.ndarray,
    neighbour_valid: np.ndarray,
    neighbour_dx_m: np.ndarray,
    neighbour_dy_m: np.ndarray,
    gradient_inv: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    npix = field.shape[0]
    n_neighbours = neighbours.shape[1]
    gx = np.empty(npix, dtype=np.float64)
    gy = np.empty(npix, dtype=np.float64)
    for i in prange(npix):
        fi = field[i]
        atb_x = 0.0
        atb_y = 0.0
        for k in range(n_neighbours):
            if neighbour_valid[i, k]:
                d = field[neighbours[i, k]] - fi
                atb_x += neighbour_dx_m[i, k] * d
                atb_y += neighbour_dy_m[i, k] * d
        gx[i] = gradient_inv[i, 0, 0] * atb_x + gradient_inv[i, 0, 1] * atb_y
        gy[i] = gradient_inv[i, 1, 0] * atb_x + gradient_inv[i, 1, 1] * atb_y
    return gx, gy


def gradient(field: np.ndarray, grid: HealpixGrid) -> tuple[np.ndarray, np.ndarray]:
    """(d/d-east, d/d-north) in real per-meter units -- the HEALPix analogue of
    `fluid_dynamics.gradient_m`. Solves, per pixel, the weighted least-squares system
    `A [gx, gy]^T = b` where `A`'s rows are each valid neighbour's own (dx, dy) offset and
    `b`'s entries are that neighbour's `field` value minus this pixel's own -- i.e. the best-
    fit local linear ramp explaining the observed differences to every neighbour at once,
    rather than a hand-picked pair of opposite neighbours the way a regular grid's 5-point
    stencil picks. See `_NUMBA_JIT_KWARGS`'s own comment for why the actual math lives in a
    jitted `_gradient_kernel` instead of here. `gx`/`gy` come back float64 regardless of
    `field`'s own dtype (Numba follows the same NumPy promotion rule the prior plain-NumPy
    form did: `gradient_inv`/`neighbour_dx_m`/`neighbour_dy_m` are float32, but the `atb_x`/
    `atb_y` accumulators are genuine Python floats -- float64 -- so every product involving
    them promotes back up) -- unchanged from this function's pre-JIT behavior, not a
    regression introduced by this pass."""
    if _can_use_rust_f64(grid, field):
        return _rust_stencil(_STENCIL_GRADIENT, field, field, grid)
    if _rust_cfd is not None and hasattr(_rust_cfd, "cfd_gradient_rs") and field.dtype == np.float32 and _native_stencil_grid(grid):
        return _rust_cfd.cfd_gradient_rs(field, grid.neighbours, grid.neighbour_valid, grid.neighbour_dx_m, grid.neighbour_dy_m, grid.gradient_inv)
    return _gradient_kernel(field, grid.neighbours, grid.neighbour_valid, grid.neighbour_dx_m, grid.neighbour_dy_m, grid.gradient_inv)


@njit(**_NUMBA_JIT_KWARGS)
def _laplacian_kernel(
    field: np.ndarray,
    neighbours: np.ndarray,
    neighbour_valid: np.ndarray,
    neighbour_dx_m: np.ndarray,
    neighbour_dy_m: np.ndarray,
    gradient_inv: np.ndarray,
) -> np.ndarray:
    npix = field.shape[0]
    n_neighbours = neighbours.shape[1]
    # The Laplacian is the divergence of the least-squares gradient, so take that gradient first.
    gx, gy = _gradient_kernel(field, neighbours, neighbour_valid, neighbour_dx_m, neighbour_dy_m, gradient_inv)

    out = np.empty(npix, dtype=np.float64)
    for i in prange(npix):
        gxi = gx[i]
        gyi = gy[i]
        atbx_gx = 0.0
        atby_gx = 0.0
        atbx_gy = 0.0
        atby_gy = 0.0
        for k in range(n_neighbours):
            if neighbour_valid[i, k]:
                dx = neighbour_dx_m[i, k]
                dy = neighbour_dy_m[i, k]
                nb = neighbours[i, k]
                dgx = gx[nb] - gxi
                dgy = gy[nb] - gyi
                atbx_gx += dx * dgx
                atby_gx += dy * dgx
                atbx_gy += dx * dgy
                atby_gy += dy * dgy
        d2x = gradient_inv[i, 0, 0] * atbx_gx + gradient_inv[i, 0, 1] * atby_gx
        d2y = gradient_inv[i, 1, 0] * atbx_gy + gradient_inv[i, 1, 1] * atby_gy
        out[i] = d2x + d2y
    return out


def laplacian(field: np.ndarray, grid: HealpixGrid) -> np.ndarray:
    """div(grad(field)) -- applying the already-validated least-squares `gradient` operator
    twice, rather than a hand-derived single-pass mesh-Laplacian formula. An earlier version
    used the standard graph/mesh ("umbrella") formula `(2/n) * sum_k (field_k - field_center)
    / dist_k^2` directly; confirmed directly that its scaling doesn't match the stability
    assumptions `VISCOSITY_M2_S`/`cfl_substeps` were tuned against (ported unchanged from
    the equirectangular solver's own 5-point-stencil-calibrated values) -- ocean_cfd's own
    diffusion term blew up to >1e6 m/s within one step's substep loop. `_laplacian_kernel`
    keeps the same two-pass structure (`gx`/`gy` fully materialized before the second pass
    reads their neighbours) as three separate `gradient` calls would, just fused into one
    jitted function/one parallel-region dispatch instead of three."""
    if _can_use_rust_f64(grid, field):
        return _rust_stencil(_STENCIL_LAPLACIAN, field, field, grid)[0]
    if _can_use_rust_stencil(grid, field):
        return _rust_stencil(_STENCIL_LAPLACIAN, field, field, grid)
    return _laplacian_kernel(field, grid.neighbours, grid.neighbour_valid, grid.neighbour_dx_m, grid.neighbour_dy_m, grid.gradient_inv)


@njit(**_NUMBA_JIT_KWARGS)
def _divergence_kernel(
    u: np.ndarray,
    v: np.ndarray,
    neighbours: np.ndarray,
    neighbour_valid: np.ndarray,
    neighbour_dx_m: np.ndarray,
    neighbour_dy_m: np.ndarray,
    gradient_inv: np.ndarray,
) -> np.ndarray:
    npix = u.shape[0]
    n_neighbours = neighbours.shape[1]
    out = np.empty(npix, dtype=np.float64)
    for i in prange(npix):
        ui = u[i]
        vi = v[i]
        atbx_u = 0.0
        atby_u = 0.0
        atbx_v = 0.0
        atby_v = 0.0
        for k in range(n_neighbours):
            if neighbour_valid[i, k]:
                dx = neighbour_dx_m[i, k]
                dy = neighbour_dy_m[i, k]
                nb = neighbours[i, k]
                du = u[nb] - ui
                dv = v[nb] - vi
                atbx_u += dx * du
                atby_u += dy * du
                atbx_v += dx * dv
                atby_v += dy * dv
        du_dx = gradient_inv[i, 0, 0] * atbx_u + gradient_inv[i, 0, 1] * atby_u
        dv_dy = gradient_inv[i, 1, 0] * atbx_v + gradient_inv[i, 1, 1] * atby_v
        out[i] = du_dx + dv_dy
    return out


def divergence(u: np.ndarray, v: np.ndarray, grid: HealpixGrid) -> np.ndarray:
    """du/d-east + dv/d-north -- reuses `gradient`'s own least-squares fit for each
    component, same convention `fluid_dynamics.divergence_m` follows. Fused into one
    `_divergence_kernel` pass over both `u` and `v` together (rather than two separate
    `gradient` calls, one per field, each computing and discarding its own unused component)."""
    if _can_use_rust_f64(grid, u, v):
        return _rust_stencil(_STENCIL_DIVERGENCE, u, v, grid)[0]
    if _can_use_rust_stencil(grid, u, v):
        return _rust_stencil(_STENCIL_DIVERGENCE, u, v, grid)
    return _divergence_kernel(u, v, grid.neighbours, grid.neighbour_valid, grid.neighbour_dx_m, grid.neighbour_dy_m, grid.gradient_inv)


@njit(**_NUMBA_JIT_KWARGS)
def _grid_noise_filter_kernel(field: np.ndarray, neighbours: np.ndarray, neighbour_valid: np.ndarray, weight: float) -> np.ndarray:
    npix = field.shape[0]
    n_neighbours = neighbours.shape[1]
    out = np.empty_like(field)
    for i in prange(npix):
        total = 0.0
        count = 0
        for k in range(n_neighbours):
            if neighbour_valid[i, k]:
                total += field[neighbours[i, k]]
                count += 1
        if count == 0:
            count = 1
        neighbour_avg = total / count
        out[i] = field[i] + weight * (neighbour_avg - field[i])
    return out


def grid_noise_filter(field: np.ndarray, grid: HealpixGrid, weight: float = 0.05) -> np.ndarray:
    """`fluid_dynamics.grid_noise_filter`'s own light neighbour-average blend, over this
    pixel's real HEALPix neighbours instead of a 4-neighbour row/col stencil. See
    `_NUMBA_JIT_KWARGS`'s own comment for why the actual math lives in a jitted
    `_grid_noise_filter_kernel` instead of here."""
    if _can_use_rust_f64(grid, field):
        return _rust_stencil(_STENCIL_NOISE, field, field, grid, weight)[0]
    if _can_use_rust_stencil(grid, field):
        return _rust_stencil(_STENCIL_NOISE, field, field, grid, weight).astype(np.float32)
    return _grid_noise_filter_kernel(field, grid.neighbours, grid.neighbour_valid, weight)


def coastal_ocean_mask(is_ocean: np.ndarray, grid: HealpixGrid) -> np.ndarray:
    is_land = ~is_ocean
    neighbour_is_land = is_land[grid.neighbours.clip(min=0)] & grid.neighbour_valid
    return is_ocean & neighbour_is_land.any(axis=1)


@njit(**_NUMBA_JIT_KWARGS)
def _semi_lagrangian_advect_kernel(
    field: np.ndarray,
    u: np.ndarray,
    v: np.ndarray,
    dt_s: float,
    world_xyz: np.ndarray,
    east: np.ndarray,
    north: np.ndarray,
    radius_m: float,
    nside: int,
    order: int,
) -> np.ndarray:
    npix = field.shape[0]
    out = np.empty_like(field)
    for i in prange(npix):
        ox = -u[i] * dt_s
        oy = -v[i] * dt_s
        sx = world_xyz[i, 0] + (ox * east[i, 0] + oy * north[i, 0]) / radius_m
        sy = world_xyz[i, 1] + (ox * east[i, 1] + oy * north[i, 1]) / radius_m
        sz = world_xyz[i, 2] + (ox * east[i, 2] + oy * north[i, 2]) / radius_m
        norm = np.sqrt(sx * sx + sy * sy + sz * sz)
        sx /= norm
        sy /= norm
        sz /= norm
        if sz > 1.0:
            sz = 1.0
        elif sz < -1.0:
            sz = -1.0
        src_lon = np.arctan2(sy, sx)
        src_lat = np.arcsin(sz)
        src_pix = ang2pix_nest_scalar(nside, order, src_lon, src_lat)
        out[i] = field[src_pix]
    return out


def semi_lagrangian_advect(field: np.ndarray, u: np.ndarray, v: np.ndarray, dt_s: float, grid: HealpixGrid) -> np.ndarray:
    """Backward-trace each pixel along (u, v) by `dt_s` (real velocity in m/s along this
    pixel's own east/north tangent directions) and sample `field` there, nearest-pixel --
    same unconditionally-stable technique `fluid_dynamics.semi_lagrangian_advect` uses, with
    the row/col closed-form index lookup replaced by a real `ang2pix` query. Fused end to end
    (offset -> normalize -> lon/lat -> pixel lookup -> gather) into one jitted
    `_semi_lagrangian_advect_kernel` pass -- profiling found this the single costliest call in
    either solver even after `gradient`/`laplacian`/`divergence`'s own JIT pass, almost
    entirely plain-NumPy overhead from several full-grid (npix,)/(npix, 3) temporaries
    (`offset_m`, `src_xyz`, its norm, `src_lon`, `src_lat`) plus a separate call into
    `grid.ang2pix` -- no different in kind from `gradient`'s own pre-JIT allocate-a-temporary-
    per-op cost, just spread across more, smaller arrays."""
    if _rust_cfd is not None and hasattr(_rust_cfd, "cfd_advect_f64_rs") and all(a.dtype == np.float64 for a in (field, u, v)):
        geometry = np.ascontiguousarray(np.stack((grid.world_xyz, grid.east, grid.north)), dtype=np.float64)
        return _rust_cfd.cfd_advect_f64_rs(
            np.ascontiguousarray(field), np.ascontiguousarray(u), np.ascontiguousarray(v),
            dt_s, geometry, PLANET_RADIUS_M, grid.nside, grid.order,
        )
    if (
        _rust_cfd is not None and hasattr(_rust_cfd, "cfd_advect_rs")
        and all(a.dtype == np.float32 for a in (field, u, v))
    ):
        geometry = np.ascontiguousarray(np.stack((grid.world_xyz, grid.east, grid.north)), dtype=np.float64)
        return _rust_cfd.cfd_advect_rs(
            np.ascontiguousarray(field), np.ascontiguousarray(u), np.ascontiguousarray(v),
            dt_s, geometry, PLANET_RADIUS_M, grid.nside, grid.order,
        )
    return _semi_lagrangian_advect_kernel(
        field, u, v, dt_s, grid.world_xyz, grid.east, grid.north, PLANET_RADIUS_M, grid.nside, grid.order
    )
