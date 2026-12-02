"""Seasonal HEALPix moisture and conservative rainfall transfers for RFC 0022 Phase 2."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache, partial

import numpy as np
from scipy.sparse import csr_matrix

from ..healpix_faces import build_transport_faces
from ..healpix_grid import HealpixGrid, build
from . import lfpm
from .climate_wind import (
    SeasonalWindSnapshot,
    WindGridGeometry,
    geographic_frame,
    restrict_wind_to_parent,
    sample_ring_neighbors,
)
from .lfpm_reference import solve_lfpm_graph_reference
from .lfpm_remap import area_remap, parent_transfer_residual, prolong
from .lfpm_transport import DualTransport, outward, prepare_dual_transport

SECONDS_PER_YEAR = 365.25 * 86400.0


@dataclass(frozen=True)
class MoistureParams:
    """Physical coefficients frozen at the accepted G3b settings (#1093)."""

    beta0: float = 45.0
    beta_min: float = 0.5
    h0_m: float = 700.0
    c_adv: float = 1.3
    d_bg: float = 100_000.0  # m²/s
    ld_m: float = 10_000.0
    gamma_conv: float = 0.5
    gamma_sst: float = 2.5
    ce: float = 0.001
    hmix_m: float = 2000.0
    tau_c_s: float = 2200.0
    tau_f_s: float = 2500.0


DEFAULT_MOISTURE_PARAMS = MoistureParams()


@dataclass(frozen=True, eq=False)
class MoistureGridGeometry:
    """Cached transport and rainfall remap for a wind grid and climate interface."""

    fine: HealpixGrid
    coarse: HealpixGrid
    target_shape: tuple[int, int]
    transport: DualTransport
    convergence_ring: np.ndarray
    ring_latitudes: np.ndarray
    ring_groups: np.ndarray
    mass_map: csr_matrix
    target_area_fractions: np.ndarray

    def restrict(self, field: np.ndarray) -> np.ndarray:
        """Area-average a fine-grid scalar to the moisture solve grid."""
        if field.shape != (self.fine.npix,):
            raise ValueError("restriction requires one scalar per wind pixel")
        if self.coarse is self.fine:
            return field
        return field.reshape(-1, 4).mean(axis=1)


@dataclass(frozen=True, eq=False)
class MoistureSurface:
    """Signed terrain on the wind grid and the remaining arrays on the solve grid.

    Supply the ocean mask, projected SST and unshifted land temperature from the
    surface pipeline. Land water fraction is the area covered by rivers and lakes.
    The caller supplies lagged recycling independently of the resolved rain.
    """

    terrain_m: np.ndarray
    is_ocean: np.ndarray
    sst_c: np.ndarray
    land_temperature_c: np.ndarray
    land_water_fraction: np.ndarray
    recycling: np.ndarray


@dataclass(frozen=True, eq=False)
class SeasonalMoistureResult:
    """Seasonal solve columns, fine-grid mean rain and the annual interface field."""

    seasons: tuple[lfpm.LFPMSolution, ...]
    fine_rain_kg_m2_s: np.ndarray
    precipitation_mm: np.ndarray
    max_parent_transfer_residual: float
    interface_residual: float


@lru_cache(maxsize=8)
def build_moisture_geometry(wind_nside: int, target_shape: tuple[int, int]) -> MoistureGridGeometry:
    """Build static geometry once per resolution, including 16×16 overlap samples."""
    # Phase 1 uses nside 32 for densities 0.5/1 and nside 128 for densities 2/4/8.
    fine = build(wind_nside)
    coarse = build(64) if wind_nside == 128 else fine
    east, north = geographic_frame(coarse.world_xyz, coarse.lon_rad)
    transport = prepare_dual_transport(coarse, build_transport_faces(coarse.nside), east, north)
    ring = sample_ring_neighbors(coarse, east, north, 500.0)
    latitudes, groups = np.unique(coarse.lat_rad, return_inverse=True)
    mass_map, target_areas = area_remap(fine, target_shape)
    for array in (ring, latitudes, groups, target_areas, mass_map.data, mass_map.indices, mass_map.indptr):
        array.flags.writeable = False
    return MoistureGridGeometry(fine, coarse, target_shape, transport, ring, latitudes, groups, mass_map, target_areas)


def _validate_surface(surface: MoistureSurface, geometry: MoistureGridGeometry) -> None:
    if surface.terrain_m.shape != (geometry.fine.npix,) or not np.isfinite(surface.terrain_m).all():
        raise ValueError("terrain must be finite with one elevation per wind pixel")
    if surface.is_ocean.shape != (geometry.coarse.npix,) or surface.is_ocean.dtype != np.bool_:
        raise ValueError("ocean mask must be boolean with one value per moisture pixel")
    for field in (surface.sst_c, surface.land_temperature_c, surface.land_water_fraction, surface.recycling):
        if field.shape != surface.is_ocean.shape or not np.isfinite(field).all():
            raise ValueError("surface forcing must be finite with one value per moisture pixel")
    if np.any((surface.land_water_fraction < 0) | (surface.land_water_fraction > 1)):
        raise ValueError("land water fraction must be within [0, 1]")


def _terrain_beta(terrain_m: np.ndarray, params: MoistureParams) -> np.ndarray:
    return np.maximum(params.beta_min, params.beta0 * np.exp(-np.maximum(terrain_m, 0) / params.h0_m))


def _marine_beta(surface: MoistureSurface, geometry: MoistureGridGeometry, gain: float) -> np.ndarray:
    groups, latitudes = geometry.ring_groups, geometry.ring_latitudes
    wet_groups = groups[surface.is_ocean]
    counts = np.bincount(wet_groups, minlength=len(latitudes))
    sums = np.bincount(wet_groups, weights=surface.sst_c[surface.is_ocean], minlength=len(latitudes))
    wet_rings = counts > 0
    if not wet_rings.any():
        return np.ones(geometry.coarse.npix)
    means = sums[wet_rings] / counts[wet_rings]
    if not wet_rings.all():
        means = np.interp(latitudes, latitudes[wet_rings], means)
    anomaly = surface.sst_c - means[groups]
    return np.where(surface.is_ocean, np.clip(np.exp(-gain * anomaly / 5.0), 0.5, 2.0), 1.0)


def _solve_season(
    snapshot: SeasonalWindSnapshot,
    wind_geometry: WindGridGeometry,
    geometry: MoistureGridGeometry,
    surface: MoistureSurface,
    terrain_beta: np.ndarray,
    marine_beta: np.ndarray,
    params: MoistureParams,
) -> lfpm.LFPMSolution:
    u, v, speed = restrict_wind_to_parent(snapshot, wind_geometry, geometry.coarse)
    u, v = u * params.c_adv, v * params.c_adv
    diffusivity = params.d_bg + np.hypot(u, v) * params.ld_m
    n, pairs = geometry.coarse.npix, geometry.transport.pairs
    rates = geometry.transport.rates(u, v, diffusivity)
    divergence = outward(n, pairs, rates[:, 0] - rates[:, 1])
    divergence = 0.5 * (divergence + divergence[geometry.convergence_ring].mean(axis=0))
    convergence_beta = np.exp(np.clip(params.gamma_conv * divergence / 1e-5, -np.log(3), np.log(3)))
    # Match the G4 operation order before the coupled glacier march (#1110).
    beta = np.maximum(params.beta_min, terrain_beta * convergence_beta * marine_beta)

    offset = 8.0 * np.sin(snapshot.declination_rad) * geometry.coarse.world_xyz[:, 2]
    land_temp = surface.land_temperature_c + offset
    water_temp = np.where(surface.is_ocean, surface.sst_c + offset, land_temp)
    water_fraction = np.where(surface.is_ocean, 1.0, np.where(land_temp > 0.0, surface.land_water_fraction, 0.0))
    evaporation = water_fraction * params.ce * np.maximum(speed, 1.0) / params.hmix_m
    forcing = {
        "recycling": surface.recycling,
        "evap_rate_s": evaporation,
        "saturation_kg_m2": lfpm.saturation_column(water_temp, params.hmix_m),
    }
    if lfpm.solve_lfpm_rs is None:
        water = solve_lfpm_graph_reference(n, pairs, rates, beta, params.tau_c_s, params.tau_f_s, **forcing)
        return lfpm.LFPMSolution(water, "scipy")
    return lfpm.solve_lfpm_rates(n, pairs, rates, beta, params.tau_c_s, params.tau_f_s, coarse_start=False, **forcing)


def _mean_fine_rain(
    seasons: tuple[lfpm.LFPMSolution, ...], child_beta: np.ndarray | None
) -> tuple[np.ndarray, float]:
    rain = [season.water.effective_precipitation_kg_m2_s for season in seasons]
    if child_beta is None:
        return np.mean(rain, axis=0), 0.0
    fine = [prolong(parent, child_beta) for parent in rain]
    residual = max(map(parent_transfer_residual, rain, fine))
    return np.mean(fine, axis=0), residual


def compute_seasonal_moisture(
    winds: tuple[SeasonalWindSnapshot, ...],
    wind_geometry: WindGridGeometry,
    surface: MoistureSurface,
    *,
    params: MoistureParams = DEFAULT_MOISTURE_PARAMS,
) -> SeasonalMoistureResult:
    """Solve one zero-tilt season or two solstices and return effective annual rainfall."""
    if len(winds) not in (1, 2):
        raise ValueError("expected one zero-tilt wind or two solstice winds")
    geometry = build_moisture_geometry(wind_geometry.wind_nside, wind_geometry.target_shape)
    _validate_surface(surface, geometry)
    terrain_beta = _terrain_beta(geometry.restrict(surface.terrain_m), params)
    marine_beta = _marine_beta(surface, geometry, params.gamma_sst)
    solve = partial(_solve_season, wind_geometry=wind_geometry, geometry=geometry,
                    surface=surface, terrain_beta=terrain_beta, marine_beta=marine_beta, params=params)
    if len(winds) == 1:
        seasons = (solve(winds[0]),)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            seasons = tuple(pool.map(solve, winds))
    child_beta = _terrain_beta(surface.terrain_m, params) if geometry.fine is not geometry.coarse else None
    rain, parent_residual = _mean_fine_rain(seasons, child_beta)
    mass = geometry.mass_map @ rain
    precipitation = (mass / geometry.target_area_fractions).reshape(geometry.target_shape) * SECONDS_PER_YEAR
    fine_mean = float(rain.mean())
    interface_residual = abs(float(mass.sum()) - fine_mean) / max(fine_mean, np.finfo(float).tiny)
    return SeasonalMoistureResult(seasons, rain, precipitation, parent_residual, interface_residual)
