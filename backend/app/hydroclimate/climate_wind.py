"""Production HEALPix seasonal surface wind engine for RFC 0022 Phase 1 (#1112).

Computes two-solstice (or single zero-tilt) surface winds on the equal-area HEALPix grid
using the G3b pressure-drag balance with broad thermal anomalies and Froude-number
orographic blocking, plus the annual-mean wind remapped to the latitude-longitude grid
for ocean currents and SST advection.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum
from functools import lru_cache
import math

import numpy as np

from .. import planet
from ..geometry import xyz_to_latlon
from ..healpix_grid import PLANET_RADIUS_M, HealpixGrid, build
from . import _climate_rust, climate_grid, fluid_dynamics_healpix, insolation

_CORIOLIS_OMEGA_RAD_S = planet.LEGACY_OMEGA_RAD_S["wind"]
_AIR_DENSITY_KG_M3 = 1.2
_BASE_DRAG_PER_S = 2e-5
_BOUNDARY_LAYER_DEPTH_M = 1000.0
_NEWTON_DRAG_ITERS = 7
_MIN_RELIEF_M = 50.0
_BLOCKING_FROUDE_SCALE = 0.01
_MAX_BLOCKING_FACTOR = 0.85
_VON_KARMAN = 0.4
_ANEMOMETER_HEIGHT_M = 10.0


class WindModel(IntEnum):
    """Wind solver tiers defined by RFC 0022 (W2/W3 reserved as post-MVP seams)."""

    HYBRID_BELT_THERMAL = 0
    KINEMATIC_BELT_THERMAL = 1
    DIAGNOSTIC_WRAPPED = 2


@dataclass(frozen=True)
class SeasonalWindParams:
    """Frozen parameters matching the accepted G3b HEALPix wind specification.

    Note: `_MIN_RELIEF_M = 50.0` sets a minimum Froude speed floor (`0.5 m/s`) even when
    `blocking_scale == 0.0`, preserving exact G3b kernel parity.
    """

    model: WindModel = WindModel.HYBRID_BELT_THERMAL
    blocking_scale: float = 1.0
    thermal_pressure_pa_per_k: float = 70.0
    land_seasonal_amp_c: float = 18.0
    ocean_seasonal_amp_c: float = 8.0
    z0_land_m: float = 0.03
    z0_ocean_m: float = 2e-4
    broad_thermal_nside: int = 8
    relief_ring_km: float = 500.0


DEFAULT_WIND_PARAMS = SeasonalWindParams()


@dataclass(frozen=True, eq=False)
class WindGridGeometry:
    """Precomputed static HEALPix and lat-lon remap geometry for a wind resolution."""

    wind_nside: int
    target_shape: tuple[int, int]
    broad_thermal_nside: int
    relief_ring_km: float
    grid: HealpixGrid
    geo_east: np.ndarray
    geo_north: np.ndarray
    rot_c: np.ndarray
    rot_s: np.ndarray
    eddy_speed_m_s: np.ndarray
    ring_lat_rad: np.ndarray
    ring_groups: np.ndarray
    ring_counts: np.ndarray
    relief_ring: np.ndarray
    broad_indices: np.ndarray
    broad_weights: np.ndarray
    broad_children: int
    target_indices: np.ndarray
    target_east: np.ndarray
    target_north: np.ndarray


@dataclass(frozen=True)
class SeasonalWindSnapshot:
    """Single-season HEALPix wind solution in local geographic (east, north) basis."""

    declination_rad: float
    u: np.ndarray
    v: np.ndarray
    u_eff: np.ndarray
    max_force_residual: float


@dataclass(frozen=True)
class SeasonalWindResult:
    """Seasonal HEALPix wind snapshots plus annual-mean winds on the lat-lon grid."""

    model: WindModel
    wind_nside: int
    target_shape: tuple[int, int]
    seasons: tuple[SeasonalWindSnapshot, ...]
    annual_wind_u: np.ndarray
    annual_wind_v: np.ndarray


def wind_nside_for_density(climate_density: float) -> int:
    """Map climate_density to HEALPix wind nside (<=1.0 -> 32; >1.0 -> 128)."""
    if not math.isfinite(climate_density) or climate_density <= 0.0:
        raise ValueError(f"climate_density must be positive and finite, got {climate_density}")
    return 32 if climate_density <= 1.0 else 128


@lru_cache(maxsize=8)
def cached_wind_grid(nside: int, planet_radius_m: float = PLANET_RADIUS_M) -> HealpixGrid:
    """Return the static HEALPix grid shared by rendering and the wind solver (#1109)."""
    return build(nside, planet_radius_m=planet_radius_m)


def solstice_declinations(axial_tilt_deg: float) -> tuple[float, ...]:
    """Return solstice declinations (-tilt, +tilt), or (0.0,) for zero axial tilt."""
    if not math.isfinite(axial_tilt_deg):
        raise ValueError(f"axial_tilt_deg must be finite, got {axial_tilt_deg}")
    if abs(axial_tilt_deg) <= 1e-6:
        return (0.0,)
    tilt_rad = math.radians(axial_tilt_deg)
    return (-tilt_rad, tilt_rad)


def geographic_frame(xyz: np.ndarray, lon_rad: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Orthonormal geographic (east, north) 3D unit vectors at each point."""
    east = np.stack((-np.sin(lon_rad), np.cos(lon_rad), np.zeros_like(lon_rad)), axis=-1)
    north = np.cross(xyz, east)
    return east, north


def _eddy_speed_floor(lat_deg: np.ndarray) -> np.ndarray:
    """Storm-track and polar eddy velocity floor for effective evaporation wind speed."""
    abs_lat = np.abs(lat_deg)
    midlat = 3.5 * np.exp(-0.5 * ((abs_lat - 52.0) / 14.0) ** 2)
    polar = 4.0 * np.exp(-0.5 * ((abs_lat - 85.0) / 13.0) ** 2)
    return 1.5 + midlat + polar


def sample_ring_neighbors(
    grid: HealpixGrid,
    geo_east: np.ndarray,
    geo_north: np.ndarray,
    distance_km: float,
    *,
    angular_radius: float | None = None,
) -> np.ndarray:
    """Eight-azimuth great-circle ring indices around each HEALPix pixel."""
    if angular_radius is None:
        angular_radius = distance_km * 1000.0 / grid.planet_radius_m
    base_xyz = grid.world_xyz * np.cos(angular_radius)
    sin_angle = np.sin(angular_radius)
    azimuths = np.arange(8) * (math.pi / 4.0)
    rings = []
    for azimuth in azimuths:
        offset_dir = np.cos(azimuth) * geo_east + np.sin(azimuth) * geo_north
        sample_lat, sample_lon = xyz_to_latlon(base_xyz + sin_angle * offset_dir)
        rings.append(grid.ang2pix(sample_lon, sample_lat))
    return np.stack(rings)


def _lock_arrays(*arrays: np.ndarray) -> None:
    """Mark cached NumPy buffers read-only so callers cannot mutate shared state."""
    for arr in arrays:
        arr.flags.writeable = False


@lru_cache(maxsize=16)
def build_wind_geometry(
    wind_nside: int,
    target_shape: tuple[int, int],
    *,
    broad_nside: int = 8,
    relief_ring_km: float = 500.0,
    planet_radius_m: float = PLANET_RADIUS_M,
) -> WindGridGeometry:
    """Precompute static HEALPix wind geometry and lat-lon target remap indices."""
    if wind_nside < broad_nside or wind_nside % broad_nside != 0:
        raise ValueError(
            f"wind_nside ({wind_nside}) must be a positive multiple of broad_nside ({broad_nside})"
        )
    grid = cached_wind_grid(wind_nside, planet_radius_m)
    geo_east, geo_north = geographic_frame(grid.world_xyz, grid.lon_rad)
    rot_c = np.sum(geo_east * grid.east, axis=1)
    rot_s = np.sum(geo_east * grid.north, axis=1)
    eddy = _eddy_speed_floor(np.degrees(grid.lat_rad))

    ring_lat_rad, ring_groups = np.unique(grid.lat_rad, return_inverse=True)
    ring_counts = np.bincount(ring_groups)
    ring_angular_radius = (
        planet.RELIEF_RING_RAD
        if math.isclose(relief_ring_km, planet.RELIEF_RING_REFERENCE_KM, rel_tol=0.0, abs_tol=1e-9)
        else relief_ring_km * 1000.0 / planet_radius_m
    )
    relief_ring = sample_ring_neighbors(
        grid, geo_east, geo_north, relief_ring_km, angular_radius=ring_angular_radius,
    )

    broad_grid = cached_wind_grid(broad_nside, planet_radius_m)
    broad_indices, broad_weights = broad_grid.bilinear_interpolation_weights(
        grid.lon_rad,
        grid.lat_rad,
    )
    broad_children = (wind_nside // broad_nside) ** 2

    target_lat, target_lon, target_xyz = climate_grid.build_grid(*target_shape)
    flat_xyz = target_xyz.reshape(-1, 3)
    flat_lon = np.tile(np.radians(target_lon), len(target_lat))
    target_east, target_north = geographic_frame(flat_xyz, flat_lon)
    sample_lat, sample_lon = xyz_to_latlon(flat_xyz)
    target_indices = grid.ang2pix(sample_lon, sample_lat)

    _lock_arrays(
        geo_east,
        geo_north,
        rot_c,
        rot_s,
        eddy,
        ring_lat_rad,
        ring_groups,
        ring_counts,
        relief_ring,
        broad_indices,
        broad_weights,
        target_indices,
        target_east,
        target_north,
    )
    return WindGridGeometry(
        wind_nside=wind_nside,
        target_shape=target_shape,
        broad_thermal_nside=broad_nside,
        relief_ring_km=relief_ring_km,
        grid=grid,
        geo_east=geo_east,
        geo_north=geo_north,
        rot_c=rot_c,
        rot_s=rot_s,
        eddy_speed_m_s=eddy,
        ring_lat_rad=ring_lat_rad,
        ring_groups=ring_groups,
        ring_counts=ring_counts,
        relief_ring=relief_ring,
        broad_indices=broad_indices,
        broad_weights=broad_weights,
        broad_children=broad_children,
        target_indices=target_indices,
        target_east=target_east,
        target_north=target_north,
    )


def wind_geometry_for_density(
    climate_density: float,
    *,
    target_shape: tuple[int, int] | None = None,
    params: SeasonalWindParams = DEFAULT_WIND_PARAMS,
    planet_radius_m: float = PLANET_RADIUS_M,
) -> WindGridGeometry:
    """Return cached WindGridGeometry for the given climate_density."""
    nside = wind_nside_for_density(climate_density)
    shape = climate_grid.grid_dimensions(float(climate_density)) if target_shape is None else target_shape
    return build_wind_geometry(
        nside,
        shape,
        broad_nside=params.broad_thermal_nside,
        relief_ring_km=params.relief_ring_km,
        planet_radius_m=planet_radius_m,
    )


def compute_ridge_height(
    terrain_m: np.ndarray,
    geom: WindGridGeometry,
    blocking_scale: float = 1.0,
) -> np.ndarray:
    """Compute non-negative sub-grid ridge excess relative to the 500 km smoothed terrain.

    Use the air-facing surface height, with ocean pixels set to sea level.
    """
    ring_mean = terrain_m[geom.relief_ring].mean(axis=0)
    smoothed = 0.5 * (terrain_m + ring_mean)
    return np.maximum(terrain_m - smoothed, 0.0) * blocking_scale


def _compute_thermal_anomalies(
    is_land: np.ndarray,
    axial_tilt_deg: float,
    declinations: tuple[float, ...],
    geom: WindGridGeometry,
    params: SeasonalWindParams,
    solar_multiplier: float,
    *,
    spectral_gain: float | None = None,
    land_spectral_gain: float | None = None,
    ocean_spectral_gain: float | None = None,
    greenhouse_optical_depth: float | None = None,
    pressure_factor: float = 1.0,
    year_factor_land: float = 1.0,
    year_factor_ocean: float = 1.0,
) -> np.ndarray:
    """Build broad-smoothed seasonal sea-level temperature anomalies minus zonal ring mean."""
    ring_insol = insolation.compute_heating_index(
        np.degrees(geom.ring_lat_rad),
        axial_tilt_deg,
        1.0,
    )
    heating = ring_insol[geom.ring_groups]
    sea_level_land = planet.radiative_temperature_array_c(
        None,
        insolation.LAND_TEMP_MIN_C + insolation.LAND_TEMP_RANGE_C * heating,
        spectral_gain if land_spectral_gain is None else land_spectral_gain,
        solar_multiplier=solar_multiplier,
        greenhouse_optical_depth=greenhouse_optical_depth,
    )
    water_baseline = planet.radiative_temperature_c(
        None,
        insolation.WATER_TEMP_MIN_C + insolation.WATER_TEMP_RANGE_C * heating,
        spectral_gain if ocean_spectral_gain is None else ocean_spectral_gain,
        solar_multiplier=solar_multiplier,
        greenhouse_optical_depth=greenhouse_optical_depth,
    )
    sea_level_temp = np.where(is_land, sea_level_land, water_baseline)
    seasonal_amp = np.where(
        is_land,
        params.land_seasonal_amp_c * pressure_factor * year_factor_land,
        params.ocean_seasonal_amp_c * pressure_factor * year_factor_ocean,
    )
    z = geom.grid.world_xyz[:, 2]

    n_rings = len(geom.ring_counts)
    anomalies = np.empty((len(declinations), geom.grid.npix), dtype=np.float64)
    for idx, dec in enumerate(declinations):
        raw = sea_level_temp + seasonal_amp * np.sin(dec) * z
        parent_means = raw.reshape(-1, geom.broad_children).mean(axis=1)
        broad = np.einsum("ij,ij->j", parent_means[geom.broad_indices], geom.broad_weights)
        ring_means = (
            np.bincount(geom.ring_groups, weights=broad, minlength=n_rings) / geom.ring_counts
        )
        anomalies[idx] = broad - ring_means[geom.ring_groups]
    return anomalies


def _zonal_surface_pressure(
    z: np.ndarray,
    declination_rad: float,
    thermal_anomaly: np.ndarray,
    thermal_pa_per_k: float,
    subtropical_lat_deg: float = 30.0,
    subpolar_lat_deg: float = 60.0,
) -> np.ndarray:
    """W1 solstice pressure using the accepted G4 arithmetic."""
    itcz = 468.75 * np.exp(-0.5 * ((z - np.sin(0.25 * declination_rad)) / 0.24) ** 2)
    s30 = np.sin(np.radians(subtropical_lat_deg))
    subtrop = 975.0 * (
        np.exp(-0.5 * ((z - s30) / 0.18) ** 2) + np.exp(-0.5 * ((z + s30) / 0.18) ** 2)
    )
    s60 = np.sin(np.radians(subpolar_lat_deg))
    subpolar = 656.25 * (
        np.exp(-0.5 * ((z - s60) / 0.12) ** 2) + np.exp(-0.5 * ((z + s60) / 0.12) ** 2)
    )
    s88 = np.sin(np.radians(88.0))
    polar = 187.5 * (
        np.exp(-0.5 * ((z - s88) / 0.04) ** 2) + np.exp(-0.5 * ((z + s88) / 0.04) ** 2)
    )
    return 101300.0 - itcz + subtrop - subpolar + polar - thermal_pa_per_k * thermal_anomaly


def _solve_seasonal_winds_numpy(
    seasonal_pressure_pa: np.ndarray,
    geom: WindGridGeometry,
    cd: np.ndarray,
    terrain: np.ndarray,
    ridge_height: np.ndarray,
    omega_rad_s: float = _CORIOLIS_OMEGA_RAD_S,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Pure-NumPy fallback matching solve_seasonal_winds_rs when Rust is disabled."""
    grid = geom.grid
    z = grid.world_xyz[:, 2]
    f = 2.0 * omega_rad_s * z
    relief_x, relief_y = fluid_dynamics_healpix.gradient(terrain, grid)
    slope = np.hypot(relief_x, relief_y)
    has_slope = slope > 1e-12
    nx = np.divide(relief_x, slope, out=np.zeros_like(slope), where=has_slope)
    ny = np.divide(relief_y, slope, out=np.zeros_like(slope), where=has_slope)
    blocking_scale = _BLOCKING_FROUDE_SCALE * np.maximum(ridge_height, _MIN_RELIEF_M)

    k = len(seasonal_pressure_pa)
    u_all = np.empty((k, grid.npix), dtype=np.float64)
    v_all = np.empty((k, grid.npix), dtype=np.float64)
    eff_all = np.empty((k, grid.npix), dtype=np.float64)
    res_all = np.empty(k, dtype=np.float64)

    for idx, pressure in enumerate(seasonal_pressure_pa):
        px, py = fluid_dynamics_healpix.gradient(pressure, grid)
        force = np.hypot(px, py) / _AIR_DENSITY_KG_M3
        speed = force / np.hypot(f, _BASE_DRAG_PER_S)
        for _ in range(_NEWTON_DRAG_ITERS):
            drag = _BASE_DRAG_PER_S + cd * speed / _BOUNDARY_LAYER_DEPTH_M
            norm = np.hypot(f, drag)
            denom = norm + speed * drag * cd / _BOUNDARY_LAYER_DEPTH_M / norm
            speed = np.maximum(speed - (speed * norm - force) / denom, 0.0)
        drag = _BASE_DRAG_PER_S + cd * speed / _BOUNDARY_LAYER_DEPTH_M
        norm = np.hypot(f, drag)
        res_all[idx] = float(np.max(np.abs(speed * norm - force) / np.maximum(force, 1e-12)))

        denom_vec = _AIR_DENSITY_KG_M3 * (f * f + drag * drag)
        u_local = -(drag * px + f * py) / denom_vec
        v_local = -(drag * py - f * px) / denom_vec

        into = u_local * nx + v_local * ny
        blocked = np.clip(1.0 - speed / blocking_scale, 0.0, 1.0)
        reduction = np.where(has_slope & (into > 0.0), _MAX_BLOCKING_FACTOR * blocked * into, 0.0)
        u_local = u_local - reduction * nx
        v_local = v_local - reduction * ny

        u_all[idx] = u_local * geom.rot_c + v_local * geom.rot_s
        v_all[idx] = -u_local * geom.rot_s + v_local * geom.rot_c
        eff_all[idx] = np.hypot(np.hypot(u_local, v_local), geom.eddy_speed_m_s)

    return u_all, v_all, eff_all, res_all


def remap_annual_winds(
    seasons: tuple[SeasonalWindSnapshot, ...],
    geom: WindGridGeometry,
) -> tuple[np.ndarray, np.ndarray]:
    """Average seasonal HEALPix wind vectors and project to the lat-lon target grid."""
    mean_u = np.mean([s.u for s in seasons], axis=0)
    mean_v = np.mean([s.v for s in seasons], axis=0)
    vector_3d = mean_u[:, None] * geom.geo_east + mean_v[:, None] * geom.geo_north
    sampled = vector_3d[geom.target_indices]
    target_u = np.einsum("ij,ij->i", sampled, geom.target_east).reshape(geom.target_shape)
    target_v = np.einsum("ij,ij->i", sampled, geom.target_north).reshape(geom.target_shape)
    return target_u, target_v


def restrict_wind_to_parent(
    snapshot: SeasonalWindSnapshot,
    fine_geom: WindGridGeometry,
    coarse_grid: HealpixGrid,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Restrict HEALPix wind vectors and effective speed to a parent coarse HEALPix grid.

    Requires nested HEALPix ordering on both grids so each parent pixel owns four
    contiguous child indices (`[4*p .. 4*p+3]` per hierarchy level).
    """
    if fine_geom.grid.order_scheme != "nested" or coarse_grid.order_scheme != "nested":
        raise ValueError(
            "restrict_wind_to_parent requires nested HEALPix grids, got "
            f"{fine_geom.grid.order_scheme!r} and {coarse_grid.order_scheme!r}"
        )
    if coarse_grid.nside == fine_geom.wind_nside:
        return snapshot.u, snapshot.v, snapshot.u_eff
    ratio = fine_geom.wind_nside // coarse_grid.nside
    if fine_geom.wind_nside % coarse_grid.nside != 0 or ratio & (ratio - 1) != 0:
        raise ValueError(
            f"fine nside ({fine_geom.wind_nside}) must be a power-of-two multiple of coarse ({coarse_grid.nside})"
        )
    group_size = ratio * ratio
    fine_vec = snapshot.u[:, None] * fine_geom.geo_east + snapshot.v[:, None] * fine_geom.geo_north
    coarse_vec = fine_vec.reshape(-1, group_size, 3).mean(axis=1)
    coarse_east, coarse_north = geographic_frame(coarse_grid.world_xyz, coarse_grid.lon_rad)
    coarse_u = np.einsum("ij,ij->i", coarse_vec, coarse_east)
    coarse_v = np.einsum("ij,ij->i", coarse_vec, coarse_north)
    coarse_eff = snapshot.u_eff.reshape(-1, group_size).mean(axis=1)
    return coarse_u, coarse_v, coarse_eff


def compute_seasonal_winds(
    terrain_m: np.ndarray,
    is_land: np.ndarray,
    axial_tilt_deg: float,
    *,
    climate_density: float = climate_grid.DEFAULT_CLIMATE_DENSITY,
    geometry: WindGridGeometry | None = None,
    params: SeasonalWindParams = DEFAULT_WIND_PARAMS,
    solar_multiplier: float = 1.0,
    sea_level_m: float = 0.0,
    declinations_rad: tuple[float, ...] | None = None,
    omega_rad_s: float | None = None,
    belt_latitudes: tuple[float, float] | None = None,
    spectral_gain: float | None = None,
    land_spectral_gain: float | None = None,
    ocean_spectral_gain: float | None = None,
    greenhouse_optical_depth: float | None = None,
    pressure_factor: float = 1.0,
    year_factor_land: float = 1.0,
    year_factor_ocean: float = 1.0,
    planet_radius_m: float = PLANET_RADIUS_M,
) -> SeasonalWindResult:
    """Solve seasonal HEALPix surface winds and remap the annual mean to lat-lon.

    `terrain_m` contains elevations in the same vertical datum as `sea_level_m`.
    Ocean pixels in `is_land` use the sea surface for the gradient and ridge height.
    """
    try:
        model = WindModel(params.model)
    except ValueError as exc:
        raise ValueError(f"unknown WindModel: {params.model}") from exc
    if model != WindModel.HYBRID_BELT_THERMAL:
        raise NotImplementedError(f"WindModel {model.name} is not implemented for the MVP")

    if geometry is None:
        geom = wind_geometry_for_density(
            climate_density, params=params, planet_radius_m=planet_radius_m,
        )
    else:
        geom = geometry
        if geom.broad_thermal_nside != params.broad_thermal_nside or not math.isclose(
            geom.relief_ring_km, params.relief_ring_km, rel_tol=0.0, abs_tol=1e-9
        ):
            raise ValueError(
                "geometry settings "
                f"(broad_thermal_nside={geom.broad_thermal_nside}, relief_ring_km={geom.relief_ring_km}) "
                "do not match params "
                f"(broad_thermal_nside={params.broad_thermal_nside}, relief_ring_km={params.relief_ring_km})"
            )
    terrain = np.ascontiguousarray(terrain_m, dtype=np.float64)
    land = np.ascontiguousarray(is_land, dtype=bool)
    expected_shape = (geom.grid.npix,)
    if terrain.shape != expected_shape or land.shape != expected_shape:
        raise ValueError(
            f"terrain_m and is_land must have shape {expected_shape}, got {terrain.shape} and {land.shape}"
        )
    if not np.isfinite(terrain).all():
        raise ValueError("terrain_m must contain only finite values")
    if not math.isfinite(sea_level_m):
        raise ValueError("sea_level_m must be finite")

    # Seafloor slopes cannot obstruct atmospheric flow (#1119).
    terrain = np.where(land, terrain, sea_level_m)

    decs = (
        solstice_declinations(axial_tilt_deg)
        if declinations_rad is None
        else tuple(float(d) for d in declinations_rad)
    )
    if not decs or not all(math.isfinite(d) for d in decs):
        raise ValueError("declinations_rad must be non-empty and finite")

    z0 = np.where(land, params.z0_land_m, params.z0_ocean_m)
    cd = (_VON_KARMAN / np.log(_ANEMOMETER_HEIGHT_M / z0)) ** 2
    ridge_height = compute_ridge_height(terrain, geom, params.blocking_scale)
    omega = _CORIOLIS_OMEGA_RAD_S if omega_rad_s is None else float(omega_rad_s)
    if belt_latitudes is None:
        belts = (30.0, 60.0) if omega_rad_s is None else planet.belt_latitudes(None, omega_rad_s=omega_rad_s)
    else:
        belts = belt_latitudes
    thermal_anomalies = _compute_thermal_anomalies(
        land, axial_tilt_deg, decs, geom, params, solar_multiplier,
        spectral_gain=spectral_gain,
        land_spectral_gain=land_spectral_gain,
        ocean_spectral_gain=ocean_spectral_gain,
        greenhouse_optical_depth=greenhouse_optical_depth,
        pressure_factor=pressure_factor,
        year_factor_land=year_factor_land,
        year_factor_ocean=year_factor_ocean,
    )

    grid = geom.grid
    z = grid.world_xyz[:, 2]
    # Evaluate the pressure belts with the G4 vector arithmetic before the native
    # gradient/drag solve. Round-off in rainfall can amplify in the glacier march (#1110).
    pressure = np.stack([
        _zonal_surface_pressure(
            z, dec, thermal, params.thermal_pressure_pa_per_k, belts[0], belts[1],
        )
        for dec, thermal in zip(decs, thermal_anomalies, strict=True)
    ])
    if _climate_rust.has_kernel("solve_seasonal_winds_rs"):
        u_all, v_all, eff_all, res_all = _climate_rust.solve_seasonal_winds(
            model,
            pressure,
            z,
            cd,
            geom.rot_c,
            geom.rot_s,
            geom.eddy_speed_m_s,
            terrain,
            ridge_height,
            grid.neighbours,
            grid.neighbour_valid,
            grid.neighbour_dx_m,
            grid.neighbour_dy_m,
            grid.gradient_inv,
            omega,
        )
    else:
        u_all, v_all, eff_all, res_all = _solve_seasonal_winds_numpy(
            pressure,
            geom,
            cd,
            terrain,
            ridge_height,
            omega,
        )

    seasons = tuple(
        SeasonalWindSnapshot(
            declination_rad=dec,
            u=u_all[idx],
            v=v_all[idx],
            u_eff=eff_all[idx],
            max_force_residual=float(res_all[idx]),
        )
        for idx, dec in enumerate(decs)
    )
    annual_u, annual_v = remap_annual_winds(seasons, geom)
    return SeasonalWindResult(
        model=model,
        wind_nside=geom.wind_nside,
        target_shape=geom.target_shape,
        seasons=seasons,
        annual_wind_u=annual_u,
        annual_wind_v=annual_v,
    )
