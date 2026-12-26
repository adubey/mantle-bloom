"""Conservative HEALPix finite-volume ocean circulation solver (#234).

Uses the Rust `mantle_bloom_rust.OceanSolver` extension as the default (and primary)
implementation. Scalar state (`eta_m`, `sst_c`, `depth_m`) sits at wet HEALPix cell
centers; normal velocity `u_n` sits on unique wet-wet faces from
`app.healpix_faces.build_transport_faces`. Land-facing edges are excluded identically,
enforcing zero normal flow across coastlines.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os

import numpy as np
from scipy import sparse
from scipy.sparse import linalg as spla

from .. import healpix_faces, healpix_grid, planet

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError("MANTLE_BLOOM_DISABLE_RUST=1")
    from mantle_bloom_rust import OceanSolver as _RustOceanSolver
    from mantle_bloom_rust import ocean_backend_name as _ocean_backend_name
except ImportError as exc:  # pragma: no cover - build/env guard
    _RustOceanSolver = None
    _ocean_backend_name = None
    _RUST_IMPORT_ERROR = exc
else:
    _RUST_IMPORT_ERROR = None

DEFAULT_OCEAN_OMEGA_RAD_S = planet.LEGACY_OMEGA_RAD_S["wind"]
SECONDS_PER_DAY = 86_400.0


def backend_name() -> str:
    """Return the active ocean solver backend name (`'rust'` by default)."""
    if _ocean_backend_name is None:
        raise RuntimeError(
            "mantle_bloom_rust.OceanSolver is required (Rust is the default ocean backend). "
            "Build it with `python bin/build_rust.py`."
        ) from _RUST_IMPORT_ERROR
    return _ocean_backend_name()


@dataclass(frozen=True)
class OceanParams:
    """Physical parameters for the HEALPix C-grid ocean solver (RFC 0025 compatible)."""

    gravity_m_s2: float = 9.81
    rho_water_kg_m3: float = 1025.0
    rho_air_kg_m3: float = 1.225
    drag_coeff_air: float = 1.3e-3
    bottom_drag_linear_s: float = 2.0e-6
    bottom_drag_quad: float = 2.5e-3
    viscosity_m2_s: float = 2.0e4
    diffusivity_sst_m2_s: float = 2.0e3
    mixed_layer_depth_m: float = 60.0
    min_depth_m: float = 20.0
    sst_relax_timescale_s: float = 90.0 * SECONDS_PER_DAY
    upwelling_coeff: float = 0.25
    deep_temp_c: float = 4.0
    ekman_surface_coeff: float = 0.0
    advect_sst: bool = True


DEFAULT_OCEAN_PARAMS = OceanParams()

# Production climate coupling settings validated on the ETOPO 2022 Earth snapshot
# (see analysis/issue234/README.md): a fast 1.5-layer upper ocean with a 300 m
# active depth cap, 120-day SST relaxation, Ekman surface drift and the nside-16
# spin-up (1 s; comparable SST skill to nside 32 at a quarter of the cost).
CLIMATE_OCEAN_PARAMS = OceanParams(
    gravity_m_s2=0.04,
    bottom_drag_linear_s=2.0e-6,
    sst_relax_timescale_s=120.0 * SECONDS_PER_DAY,
    upwelling_coeff=0.10,
    deep_temp_c=4.0,
    ekman_surface_coeff=0.015,
    viscosity_m2_s=2.0e4,
    diffusivity_sst_m2_s=2.0e3,
)
CLIMATE_OCEAN_MAX_DEPTH_M = 300.0
CLIMATE_OCEAN_SPINUP_DAYS = 180.0
CLIMATE_OCEAN_CFL_SAFETY = 0.35
CLIMATE_OCEAN_NSIDE = 16


@dataclass(frozen=True)
class OceanMesh:
    """Compact wet-cell and wet-wet-face mesh extracted from nested HEALPix."""

    nside: int
    n_global: int
    planet_radius_m: float
    wet_indices: np.ndarray        # (n_wet,) global HEALPix indices
    area_m2: np.ndarray            # (n_wet,)
    depth_m: np.ndarray            # (n_wet,)
    lat_rad: np.ndarray            # (n_wet,)
    lon_rad: np.ndarray            # (n_wet,)
    f_cell: np.ndarray             # (n_wet,)
    east_xyz: np.ndarray           # (n_wet, 3)
    north_xyz: np.ndarray          # (n_wet, 3)
    cell_i: np.ndarray             # (n_faces,) wet-cell index
    cell_j: np.ndarray             # (n_faces,) wet-cell index
    length_m: np.ndarray           # (n_faces,)
    distance_m: np.ndarray         # (n_faces,)
    normal_xyz: np.ndarray         # (n_faces, 3)
    midpoint_xyz: np.ndarray       # (n_faces, 3)
    n_land_edges_dropped: int

    @property
    def n_wet(self) -> int:
        return int(self.wet_indices.shape[0])

    @property
    def n_faces(self) -> int:
        return int(self.cell_i.shape[0])


@dataclass(frozen=True)
class OceanState:
    """Snapshot of prognostic and diagnostic fields on wet ocean cells/faces."""

    eta_m: np.ndarray
    u_n: np.ndarray
    u_east: np.ndarray
    u_north: np.ndarray
    sst_c: np.ndarray
    upwelling_m_s: np.ndarray
    divergence_s: np.ndarray
    total_time_s: float
    u_surf_east: np.ndarray | None = None
    u_surf_north: np.ndarray | None = None

    def expand_global(self, mesh: OceanMesh, values: np.ndarray, fill: float = 0.0) -> np.ndarray:
        """Expand a `(n_wet,)` array back to full `(n_global,)` HEALPix ordering."""
        out = np.full(mesh.n_global, fill, dtype=np.float64)
        out[mesh.wet_indices] = values
        return out


@lru_cache(maxsize=6)
def _cached_faces(nside: int, planet_radius_m: float) -> healpix_faces.HealpixFaces:
    return healpix_faces.build_transport_faces(nside, planet_radius_m=planet_radius_m)


@lru_cache(maxsize=6)
def _cached_grid(nside: int) -> healpix_grid.HealpixGrid:
    return healpix_grid.build(nside)


def build_ocean_mesh(
    nside: int,
    is_ocean: np.ndarray,
    depth_m: np.ndarray | None = None,
    *,
    omega_rad_s: float = DEFAULT_OCEAN_OMEGA_RAD_S,
    planet_radius_m: float = healpix_grid.PLANET_RADIUS_M,
    default_depth_m: float = 4000.0,
) -> OceanMesh:
    """Build the compact wet-wet HEALPix finite-volume mesh for the Rust ocean solver."""
    grid = _cached_grid(nside)
    faces = _cached_faces(nside, float(planet_radius_m))
    ocean_mask = np.asarray(is_ocean, dtype=bool)
    if ocean_mask.shape != (grid.npix,):
        raise ValueError(f"is_ocean must have shape ({grid.npix},), got {ocean_mask.shape}")

    wet_indices = np.flatnonzero(ocean_mask).astype(np.int64)
    if wet_indices.size == 0:
        raise ValueError("build_ocean_mesh requires at least one wet ocean cell")

    wet_of_global = np.full(grid.npix, -1, dtype=np.int64)
    wet_of_global[wet_indices] = np.arange(wet_indices.size, dtype=np.int64)

    cell_area_m2 = (4.0 * np.pi * float(planet_radius_m) ** 2) / float(grid.npix)
    area = np.full(wet_indices.size, cell_area_m2, dtype=np.float64)

    if depth_m is None:
        depth = np.full(wet_indices.size, float(default_depth_m), dtype=np.float64)
    else:
        depth_arr = np.asarray(depth_m, dtype=np.float64)
        if depth_arr.shape != (grid.npix,):
            raise ValueError(f"depth_m must have shape ({grid.npix},), got {depth_arr.shape}")
        depth = depth_arr[wet_indices].copy()

    lat = np.asarray(grid.lat_rad[wet_indices], dtype=np.float64)
    lon = np.asarray(grid.lon_rad[wet_indices], dtype=np.float64)
    f_cell = 2.0 * float(omega_rad_s) * np.sin(lat)

    # Local orthonormal tangent basis (east, north) at each wet cell center.
    sin_lon = np.sin(lon)
    cos_lon = np.cos(lon)
    sin_lat = np.sin(lat)
    cos_lat = np.cos(lat)
    east = np.stack((-sin_lon, cos_lon, np.zeros_like(lon)), axis=-1)
    north = np.stack((-sin_lat * cos_lon, -sin_lat * sin_lon, cos_lat), axis=-1)

    wet_i_mask = ocean_mask[faces.cell_i]
    wet_j_mask = ocean_mask[faces.cell_j]
    keep = wet_i_mask & wet_j_mask
    n_land_dropped = int(np.count_nonzero(wet_i_mask ^ wet_j_mask))

    ci = wet_of_global[faces.cell_i[keep]]
    cj = wet_of_global[faces.cell_j[keep]]

    return OceanMesh(
        nside=nside,
        n_global=grid.npix,
        planet_radius_m=float(planet_radius_m),
        wet_indices=wet_indices,
        area_m2=area,
        depth_m=depth,
        lat_rad=lat,
        lon_rad=lon,
        f_cell=f_cell,
        east_xyz=np.ascontiguousarray(east, dtype=np.float64),
        north_xyz=np.ascontiguousarray(north, dtype=np.float64),
        cell_i=np.ascontiguousarray(ci, dtype=np.int64),
        cell_j=np.ascontiguousarray(cj, dtype=np.int64),
        length_m=np.ascontiguousarray(faces.length_m[keep], dtype=np.float64),
        distance_m=np.ascontiguousarray(faces.distance_m[keep], dtype=np.float64),
        normal_xyz=np.ascontiguousarray(faces.normal_xyz[keep], dtype=np.float64),
        midpoint_xyz=np.ascontiguousarray(faces.midpoint_xyz[keep], dtype=np.float64),
        n_land_edges_dropped=n_land_dropped,
    )


def create_ocean_solver(mesh: OceanMesh, params: OceanParams = DEFAULT_OCEAN_PARAMS):
    """Instantiate the default Rust `OceanSolver` on `mesh`."""
    if _RustOceanSolver is None:
        raise RuntimeError(
            "mantle_bloom_rust.OceanSolver is required (Rust is the default ocean backend). "
            "Build it with `python bin/build_rust.py`."
        ) from _RUST_IMPORT_ERROR
    return _RustOceanSolver(
        mesh.area_m2,
        mesh.depth_m,
        mesh.f_cell,
        mesh.east_xyz,
        mesh.north_xyz,
        mesh.cell_i,
        mesh.cell_j,
        mesh.length_m,
        mesh.distance_m,
        mesh.normal_xyz,
        mesh.midpoint_xyz,
        gravity_m_s2=params.gravity_m_s2,
        rho_water_kg_m3=params.rho_water_kg_m3,
        rho_air_kg_m3=params.rho_air_kg_m3,
        drag_coeff_air=params.drag_coeff_air,
        bottom_drag_linear_s=params.bottom_drag_linear_s,
        bottom_drag_quad=params.bottom_drag_quad,
        viscosity_m2_s=params.viscosity_m2_s,
        diffusivity_sst_m2_s=params.diffusivity_sst_m2_s,
        mixed_layer_depth_m=params.mixed_layer_depth_m,
        min_depth_m=params.min_depth_m,
        sst_relax_timescale_s=params.sst_relax_timescale_s,
        upwelling_coeff=params.upwelling_coeff,
        deep_temp_c=params.deep_temp_c,
        ekman_surface_coeff=params.ekman_surface_coeff,
        advect_sst=params.advect_sst,
    )


def read_state(solver, *, include_surface_velocity: bool = False) -> OceanState:
    """Snapshot the Rust solver's current state into an `OceanState`."""
    eta, u_n, u_e, u_north, sst, upwelling, div = solver.get_state()
    us_e = us_n = None
    if include_surface_velocity:
        raw_se, raw_sn = solver.get_surface_velocity()
        us_e = np.asarray(raw_se, dtype=np.float64)
        us_n = np.asarray(raw_sn, dtype=np.float64)
    return OceanState(
        eta_m=np.asarray(eta, dtype=np.float64),
        u_n=np.asarray(u_n, dtype=np.float64),
        u_east=np.asarray(u_e, dtype=np.float64),
        u_north=np.asarray(u_north, dtype=np.float64),
        sst_c=np.asarray(sst, dtype=np.float64),
        upwelling_m_s=np.asarray(upwelling, dtype=np.float64),
        divergence_s=np.asarray(div, dtype=np.float64),
        total_time_s=float(solver.total_time_s),
        u_surf_east=us_e,
        u_surf_north=us_n,
    )


def zonal_equilibrium_sst(lat_rad: np.ndarray) -> np.ndarray:
    """Generalized planetary equilibrium SST [deg C] with a tropical plateau and freezing cap.

    Approximates annual-mean radiative-convective sea-surface temperature from latitude
    alone (3-parameter zonal-mean fit to NOAA WOA23; no longitude tuning), clamped at
    seawater freezing (-1.8 C).
    """
    sin2 = np.sin(np.asarray(lat_rad, dtype=np.float64)) ** 2
    return np.clip(28.2 - 36.9 * (sin2 ** 1.16), -1.8, 30.0)


def zonal_thermocline_temp(lat_rad: np.ndarray, sst_eq_c: np.ndarray | None = None) -> np.ndarray:
    """Generalized subsurface (~150 m) upwelling source temperature [deg C].

    Models a warmer tropical/subtropical thermocline (~8-10 C below surface) that
    shoals to near-isothermal cold water at polar latitudes.
    """
    eq = zonal_equilibrium_sst(lat_rad) if sst_eq_c is None else np.asarray(sst_eq_c, dtype=np.float64)
    cos2 = np.cos(np.asarray(lat_rad, dtype=np.float64)) ** 2
    delta_t = 9.0 * cos2
    return np.maximum(-1.8, eq - delta_t)


def solve_ocean_spinup(
    mesh: OceanMesh,
    wind_east: np.ndarray,
    wind_north: np.ndarray,
    sst_eq_c: np.ndarray,
    *,
    days: float = 30.0,
    cfl_safety: float = 0.4,
    params: OceanParams = DEFAULT_OCEAN_PARAMS,
    initial_sst_c: np.ndarray | None = None,
    deep_temp_c: np.ndarray | None = None,
    include_surface_velocity: bool = True,
) -> OceanState:
    """Spin up the Rust ocean solver from rest under steady wind and equilibrium SST."""
    solver = create_ocean_solver(mesh, params)
    solver.set_wind_cells(
        np.ascontiguousarray(wind_east, dtype=np.float64),
        np.ascontiguousarray(wind_north, dtype=np.float64),
    )
    eq = np.ascontiguousarray(sst_eq_c, dtype=np.float64)
    solver.set_sst_eq(eq)
    if deep_temp_c is not None:
        solver.set_deep_temp(np.ascontiguousarray(deep_temp_c, dtype=np.float64))
    solver.set_sst(eq if initial_sst_c is None else np.ascontiguousarray(initial_sst_c, dtype=np.float64))

    total_s = float(days) * SECONDS_PER_DAY
    dt_s = float(solver.max_stable_dt(cfl_safety))
    n_steps = max(1, int(np.ceil(total_s / dt_s)))
    solver.step(n_steps, total_s / n_steps)
    return read_state(solver, include_surface_velocity=include_surface_velocity)


def solve_steady_sst_implicit(
    mesh: OceanMesh,
    u_surf_east: np.ndarray,
    u_surf_north: np.ndarray,
    wind_east: np.ndarray,
    wind_north: np.ndarray,
    sst_eq_c: np.ndarray,
    *,
    tau_equator_days: float = 90.0,
    tau_pole_days: float = 240.0,
    diffusivity_m2_s: float = 5.0e3,
    westerly_fetch_coeff: float = 0.04,
    prograde: bool = True,
) -> np.ndarray:
    """Solve steady-state advective-form donor-cell SST advection-diffusion on wet-wet faces (#234).

    Combines the solved surface ocean current with a smooth mid-latitude storm-track
    marine heat fetch (`sin^2(lat)` weighted, aligned with mid-latitude westerlies on
    prograde planets or easterlies on retrograde RFC 0025 planets) while leaving
    trade-wind western boundary currents untouched. Uses an exact M-matrix (discrete
    maximum principle: zero new extrema, exact zero flux across coastlines).
    """
    n = mesh.n_wet
    u_se = np.asarray(u_surf_east, dtype=np.float64)
    u_sn = np.asarray(u_surf_north, dtype=np.float64)
    we = np.asarray(wind_east, dtype=np.float64)
    wn = np.asarray(wind_north, dtype=np.float64)
    eq = np.asarray(sst_eq_c, dtype=np.float64)
    for name, arr in (
        ("u_surf_east", u_se), ("u_surf_north", u_sn),
        ("wind_east", we), ("wind_north", wn), ("sst_eq_c", eq),
    ):
        if arr.shape != (n,):
            raise ValueError(f"{name} must have shape ({n},), got {arr.shape}")
        if not np.all(np.isfinite(arr)):
            raise ValueError(f"{name} contains non-finite values")
    if not np.isfinite(diffusivity_m2_s) or diffusivity_m2_s < 0.0:
        raise ValueError("diffusivity_m2_s must be finite and >= 0")
    if not np.isfinite(westerly_fetch_coeff) or westerly_fetch_coeff < 0.0:
        raise ValueError("westerly_fetch_coeff must be finite and >= 0")
    if not np.isfinite(tau_equator_days) or tau_equator_days <= 0.0:
        raise ValueError("tau_equator_days must be finite and > 0")
    if not np.isfinite(tau_pole_days) or tau_pole_days <= 0.0:
        raise ValueError("tau_pole_days must be finite and > 0")
    if mesh.n_faces == 0:
        return eq.copy()

    ci = mesh.cell_i
    cj = mesh.cell_j
    area = mesh.area_m2

    sin2 = np.sin(mesh.lat_rad) ** 2
    tau_d = float(tau_equator_days) + (float(tau_pole_days) - float(tau_equator_days)) * sin2
    inv_tau = 1.0 / (np.maximum(tau_d, 1.0) * SECONDS_PER_DAY)

    # Smooth gate selecting the mid-latitude storm-track wind direction (westerly on prograde planets).
    dir_sign = 1.0 if prograde else -1.0
    storm_gate = 0.5 * (1.0 + np.tanh(dir_sign * we / 2.0))
    fetch = float(westerly_fetch_coeff) * sin2 * storm_gate
    u_adv = u_se + fetch * we
    v_adv = u_sn + fetch * wn

    vec_i = u_adv[ci, None] * mesh.east_xyz[ci] + v_adv[ci, None] * mesh.north_xyz[ci]
    vec_j = u_adv[cj, None] * mesh.east_xyz[cj] + v_adv[cj, None] * mesh.north_xyz[cj]
    un = 0.5 * (np.sum(vec_i * mesh.normal_xyz, axis=-1) + np.sum(vec_j * mesh.normal_xyz, axis=-1))

    pos = un >= 0.0
    q_pos = mesh.length_m[pos] * un[pos] / area[cj[pos]]
    q_neg = mesh.length_m[~pos] * (-un[~pos]) / area[ci[~pos]]
    df_i = float(diffusivity_m2_s) * mesh.length_m / (mesh.distance_m * area[ci])
    df_j = float(diffusivity_m2_s) * mesh.length_m / (mesh.distance_m * area[cj])

    diag = np.arange(n)
    rows = np.concatenate([diag, cj[pos], cj[pos], ci[~pos], ci[~pos], ci, ci, cj, cj])
    cols = np.concatenate([diag, cj[pos], ci[pos], ci[~pos], cj[~pos], ci, cj, cj, ci])
    vals = np.concatenate([inv_tau, q_pos, -q_pos, q_neg, -q_neg, df_i, -df_i, df_j, -df_j])
    mat = sparse.coo_matrix((vals, (rows, cols)), shape=(n, n)).tocsc()
    rhs = inv_tau * eq
    return np.asarray(spla.spsolve(mat, rhs), dtype=np.float64)
