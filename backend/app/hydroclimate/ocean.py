"""Conservative HEALPix finite-volume ocean circulation solver (#234).

Uses `mantle_bloom_rust.OceanSolver`. Scalar state (`eta_m`, `sst_c`, `depth_m`) sits at wet HEALPix cell
centers; normal velocity `u_n` sits on unique wet-wet faces from
`app.healpix_faces.build_transport_faces`. Land-facing edges are excluded identically,
enforcing zero normal flow across coastlines.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .. import healpix_faces, healpix_grid, planet

from .._native import require_rust

_rust = require_rust("OceanSolver", "ocean_backend_name")

DEFAULT_OCEAN_OMEGA_RAD_S = planet.LEGACY_OMEGA_RAD_S["wind"]
SECONDS_PER_DAY = 86_400.0


def backend_name() -> str:
    """Return the ocean solver backend name (`'rust'`)."""
    return _rust.ocean_backend_name()


from .._generated_constants import (
    EARTH_GRAVITY_M_S2 as _EARTH_GRAVITY_M_S2,
    OCEAN_AIR_DENSITY_KG_M3 as _OCEAN_AIR_DENSITY_KG_M3,
)

@dataclass(frozen=True)
class OceanParams:
    """Physical parameters for the HEALPix C-grid ocean solver (RFC 0025 compatible)."""

    gravity_m_s2: float = _EARTH_GRAVITY_M_S2
    rho_water_kg_m3: float = 1025.0
    rho_air_kg_m3: float = _OCEAN_AIR_DENSITY_KG_M3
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
    tidal_diffusivity_m2_s: float = 0.0  # extra deep exchange from tides (#1288); 0 = off
    tidal_min_depth_m: float = 0.0  # 0 = two mixed layers; other depths are for sensitivity probes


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
# UI choices for the solver mesh: 16 is the calibrated production default, 32 matches the
# moisture solve grid and gives real added detail at four times the spin-up cost (#1383).
CLIMATE_OCEAN_NSIDE_CHOICES = (CLIMATE_OCEAN_NSIDE, 32)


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
    wet_face_indices: np.ndarray | None = None  # (n_faces,) global HEALPix face indices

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
def _cached_grid(nside: int, planet_radius_m: float = healpix_grid.PLANET_RADIUS_M) -> healpix_grid.HealpixGrid:
    return healpix_grid.build(nside, planet_radius_m=planet_radius_m)


@lru_cache(maxsize=6)
def _cached_curved_wind(nside: int, planet_radius_m: float):
    """Curved-arc quadratic face-wind projector on the full HEALPix grid (#1097).

    Eliminates the polar-cap meridian seam dipole caused by midpoint-averaging cell vectors
    across skewed HEALPix face boundaries.
    """
    from .lfpm_transport import curved_wind

    grid = _cached_grid(nside, planet_radius_m)
    faces = _cached_faces(nside, planet_radius_m)
    lon = np.asarray(grid.lon_rad, dtype=np.float64)
    lat = np.asarray(grid.lat_rad, dtype=np.float64)
    east = np.stack((-np.sin(lon), np.cos(lon), np.zeros_like(lon)), axis=-1)
    north = np.stack((-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)), axis=-1)
    return curved_wind(grid, faces, east, north)


def project_curved_face_wind(
    mesh: OceanMesh,
    global_wind_east: np.ndarray,
    global_wind_north: np.ndarray,
    *,
    omega_rad_s: float = DEFAULT_OCEAN_OMEGA_RAD_S,
    params: OceanParams = DEFAULT_OCEAN_PARAMS,
) -> tuple[np.ndarray, np.ndarray]:
    """Project global 10 m winds onto wet-wet ocean faces via curved-arc quadrature (#1097).

    Returns `(tau_n, u_n_ekman)` in `(Pa, m/s)` matching `OceanSolver.set_wind_cells`'s bulk
    drag and Ekman rotation laws while preserving exact spherical divergence closure across
    polar-cap HEALPix face boundaries.
    """
    grid = _cached_grid(mesh.nside, float(mesh.planet_radius_m))
    faces = _cached_faces(mesh.nside, float(mesh.planet_radius_m))
    projector = _cached_curved_wind(mesh.nside, float(mesh.planet_radius_m))
    we = np.asarray(global_wind_east, dtype=np.float64)
    wn = np.asarray(global_wind_north, dtype=np.float64)
    if we.shape != (grid.npix,) or wn.shape != (grid.npix,):
        raise ValueError(f"global wind must have shape ({grid.npix},), got {we.shape}")

    coeff = params.rho_air_kg_m3 * params.drag_coeff_air
    speed = np.hypot(we, wn)
    tx = coeff * speed * we
    ty = coeff * speed * wn
    # `curved_wind.apply` returns `integral(v . n ds) / pixel_area_m2` [units: 1/s * v];
    # multiplying by `pixel_area_m2 / length_m` recovers the exact arc-averaged normal value.
    scale = grid.pixel_area_m2 / faces.length_m
    idx = mesh.wet_face_indices
    if idx is None:
        raise ValueError("OceanMesh.wet_face_indices is required for curved face wind projection")
    tau_n = (projector.apply(tx, ty) * scale)[idx]

    ek_c = params.ekman_surface_coeff
    if ek_c != 0.0:
        f_global = 2.0 * float(omega_rad_s) * np.sin(np.asarray(grid.lat_rad, dtype=np.float64))
        angle = np.tanh(f_global / 2.0e-5) * (np.pi / 4.0)
        sin_a, cos_a = np.sin(angle), np.cos(angle)
        re = we * cos_a + wn * sin_a
        rn = -we * sin_a + wn * cos_a
        u_n_ekman = ek_c * (projector.apply(re, rn) * scale)[idx]
    else:
        u_n_ekman = np.zeros(idx.shape[0], dtype=np.float64)
    return np.ascontiguousarray(tau_n, dtype=np.float64), np.ascontiguousarray(u_n_ekman, dtype=np.float64)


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
    grid = _cached_grid(nside, float(planet_radius_m))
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
    wet_face_indices = np.flatnonzero(keep).astype(np.int64)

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
        wet_face_indices=wet_face_indices,
    )


def create_ocean_solver(mesh: OceanMesh, params: OceanParams = DEFAULT_OCEAN_PARAMS):
    """Instantiate the Rust `OceanSolver` on `mesh`."""
    return _rust.OceanSolver(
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
        tidal_diffusivity_m2_s=params.tidal_diffusivity_m2_s,
        tidal_min_depth_m=params.tidal_min_depth_m,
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
    initial_eta_m: np.ndarray | None = None,
    initial_u_n: np.ndarray | None = None,
    deep_temp_c: np.ndarray | None = None,
    include_surface_velocity: bool = True,
    global_wind_east: np.ndarray | None = None,
    global_wind_north: np.ndarray | None = None,
    omega_rad_s: float = DEFAULT_OCEAN_OMEGA_RAD_S,
) -> OceanState:
    """Integrate the Rust ocean solver under steady wind and equilibrium SST, from rest unless an
    initial state is given."""
    solver = create_ocean_solver(mesh, params)
    if global_wind_east is not None and global_wind_north is not None and mesh.wet_face_indices is not None:
        tau_n, u_n_ekman = project_curved_face_wind(
            mesh, global_wind_east, global_wind_north, omega_rad_s=omega_rad_s, params=params,
        )
        solver.set_wind_faces(tau_n, u_n_ekman)
    else:
        solver.set_wind_cells(
            np.ascontiguousarray(wind_east, dtype=np.float64),
            np.ascontiguousarray(wind_north, dtype=np.float64),
        )
    eq = np.ascontiguousarray(sst_eq_c, dtype=np.float64)
    solver.set_sst_eq(eq)
    if deep_temp_c is not None:
        solver.set_deep_temp(np.ascontiguousarray(deep_temp_c, dtype=np.float64))
    solver.set_sst(eq if initial_sst_c is None else np.ascontiguousarray(initial_sst_c, dtype=np.float64))

    if initial_eta_m is not None:
        solver.set_eta(np.ascontiguousarray(initial_eta_m, dtype=np.float64))
    if initial_u_n is not None:
        solver.set_u_n(np.ascontiguousarray(initial_u_n, dtype=np.float64))

    total_s = float(days) * SECONDS_PER_DAY
    dt_s = float(solver.max_stable_dt(cfl_safety))
    n_steps = max(1, int(np.ceil(total_s / dt_s)))
    solver.step(n_steps, total_s / n_steps)
    return read_state(solver, include_surface_velocity=include_surface_velocity)
