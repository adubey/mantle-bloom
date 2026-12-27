"""Seasonal HEALPix moisture and conservative rainfall transfers for RFC 0022 Phase 2."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import lru_cache, partial

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix, diags
from scipy.sparse.linalg import cg

from .. import planet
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
from .lfpm_remap import area_remap, parent_transfer_residual, prolong
from .lfpm_transport import DualTransport, outward, prepare_dual_transport

SECONDS_PER_YEAR = 365.25 * 86400.0
AIR_DENSITY_KG_M3 = planet.EARTH_AIR_DENSITY_KG_M3
# The native closure divides by cloud saturation, which underflows to zero in the coldest
# thin columns off Earth (#1287). Far below any Earth polar value.
_CLOUD_SATURATION_FLOOR_KG_M2 = 1e-12
# Linear lapse, season and cloud cooling can pass absolute zero in the coldest supported
# worlds. Any floor below the -200 °C dry mask leaves every column unchanged (#1287).
_COLDEST_COLUMN_C = -250.0


@dataclass(frozen=True)
class MoistureParams:
    """Moisture coefficients set to the Earth calibration after the ocean-solver activation (#1324)."""

    beta0: float = 3.5
    beta_min: float = 0.35
    h0_m: float = 23_822.1
    c_adv: float = 0.8
    d_bg: float = 6_679_581.0  # m²/s
    ld_m: float = 5_109.1
    gamma_conv: float = 2.4565
    gamma_sst: float = 1.9642
    ce: float = 0.00017605
    hmix_m: float = 4_059.9
    tau_c_s: float = 649.5
    tau_f_s: float = 885.8
    wind_speed_multiplier: float = 2.4

    def __post_init__(self) -> None:
        if not np.isfinite(self.wind_speed_multiplier) or self.wind_speed_multiplier <= 0.0:
            raise ValueError("wind speed multiplier must be finite and positive")


DEFAULT_MOISTURE_PARAMS = MoistureParams()


@dataclass(frozen=True)
class HumidityClosureParams:
    """Humidity-PDF condensation settings selected in the Earth study (#1107)."""

    humidity_spread_fraction: float = 0.10
    background_exchange_fraction: float = 0.01
    cloud_temperature_drop_c: float = 3.25
    max_iterations: int = 200
    convergence_tolerance: float = 1e-8
    state_relaxation: float = 0.2

    def __post_init__(self) -> None:
        if not 0.0 <= self.humidity_spread_fraction < 0.5:
            raise ValueError("humidity spread fraction must be in [0, 0.5)")
        if not 0.0 < self.background_exchange_fraction <= 1.0:
            raise ValueError("background exchange fraction must be in (0, 1]")
        if not np.isfinite(self.cloud_temperature_drop_c) or self.cloud_temperature_drop_c < 0.0:
            raise ValueError("cloud temperature drop must be finite and nonnegative")
        if (self.max_iterations < 1 or not 0.0 < self.convergence_tolerance < 1.0
                or not 0.0 < self.state_relaxation <= 1.0):
            raise ValueError("invalid humidity closure iteration settings")


DEFAULT_HUMIDITY_CLOSURE = HumidityClosureParams()


@dataclass(frozen=True)
class MoistureLayerStructure:
    """Two-region moisture column settings introduced from the Earth probe (#1206)."""

    lower_wind_scale: float = 0.7
    upper_wind_scale: float = 1.6
    lower_air_mass_fraction: float = 0.425
    shallow_mixing_time_s: float = 100_000.0
    enabled: bool = True

    def __post_init__(self) -> None:
        values = (self.lower_wind_scale, self.upper_wind_scale, self.lower_air_mass_fraction,
                  self.shallow_mixing_time_s)
        if not np.isfinite(values).all():
            raise ValueError("layer settings must be finite")
        if min(self.lower_wind_scale, self.upper_wind_scale, self.shallow_mixing_time_s) <= 0.0:
            raise ValueError("layer wind scales and mixing time must be positive")
        if not 0.0 < self.lower_air_mass_fraction < 1.0:
            raise ValueError("lower air mass fraction must be within (0, 1)")


DEFAULT_MOISTURE_LAYERS = MoistureLayerStructure()
SINGLE_LAYER_MOISTURE = MoistureLayerStructure(enabled=False)


@dataclass(frozen=True, eq=False)
class MoistureGridGeometry:
    """Cached transport and rainfall remap for a wind grid and climate interface."""

    fine: HealpixGrid
    coarse: HealpixGrid
    target_shape: tuple[int, int]
    transport: DualTransport
    continuity_incidence: csr_matrix
    continuity_laplacian: csr_matrix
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
        children = self.fine.npix // self.coarse.npix
        if children < 1 or self.fine.npix != children * self.coarse.npix:
            raise ValueError("moisture grids must have a whole number of nested children per parent")
        return field.reshape(self.coarse.npix, children).mean(axis=1)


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


@lru_cache(maxsize=16)
def build_moisture_geometry(
    wind_nside: int, target_shape: tuple[int, int], planet_radius_m: float = 6371000.0,
) -> MoistureGridGeometry:
    """Build static geometry once per resolution, including 16×16 overlap samples."""
    # Keep the moisture solve at nside 32 for every wind resolution. At nside
    # 128, its 16 children are conservatively remapped to each moisture parent.
    fine = build(wind_nside, planet_radius_m=planet_radius_m)
    coarse = build(32, planet_radius_m=planet_radius_m) if wind_nside == 128 else fine
    east, north = geographic_frame(coarse.world_xyz, coarse.lon_rad)
    transport = prepare_dual_transport(
        coarse, build_transport_faces(coarse.nside, planet_radius_m=planet_radius_m), east, north,
    )
    pairs = transport.pairs[transport.adv_indices]
    edge_ids = np.arange(len(pairs))
    incidence = coo_matrix(
        (np.r_[np.ones(len(pairs)), -np.ones(len(pairs))],
         (np.r_[pairs[:, 0], pairs[:, 1]], np.tile(edge_ids, 2))),
        shape=(coarse.npix, len(pairs)),
    ).tocsr()
    reduced_incidence = incidence[:-1]
    laplacian = (reduced_incidence @ reduced_incidence.T).tocsc()
    ring = sample_ring_neighbors(coarse, east, north, 500.0, angular_radius=planet.RELIEF_RING_RAD)
    latitudes, groups = np.unique(coarse.lat_rad, return_inverse=True)
    mass_map, target_areas = area_remap(fine, target_shape)
    for array in (ring, latitudes, groups, target_areas, mass_map.data, mass_map.indices, mass_map.indptr):
        array.flags.writeable = False
    return MoistureGridGeometry(
        fine, coarse, target_shape, transport, incidence, laplacian, ring, latitudes, groups, mass_map, target_areas,
    )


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


def _solve_humidity_closure(
    n: int,
    pairs: np.ndarray,
    rates: np.ndarray,
    beta: np.ndarray,
    tau_c_s: float,
    tau_f_s: float,
    forcing: dict[str, np.ndarray],
    cloud_saturation: np.ndarray,
    closure: HumidityClosureParams,
    *,
    initial: np.ndarray | None = None,
    paired_layer_size: int | None = None,
    coarse_layer_size: int | None = None,
    coarse_start: bool = False,
) -> lfpm.LFPMSolution:
    """Solve the nonlinear humidity-PDF closure by positive Newton linearizations."""
    return lfpm.solve_lfpm_humidity_rates(
        n, pairs, rates, beta, tau_c_s, tau_f_s,
        recycling=forcing["recycling"], evap_rate_s=forcing["evap_rate_s"],
        saturation_kg_m2=forcing["saturation_kg_m2"],
        evaporation_kg_m2_s=forcing.get("evaporation_kg_m2_s", 0.0),
        cloud_saturation_kg_m2=cloud_saturation,
        humidity_spread_fraction=closure.humidity_spread_fraction,
        background_exchange_fraction=closure.background_exchange_fraction,
        max_nonlinear=closure.max_iterations,
        humidity_tolerance=closure.convergence_tolerance,
        initial=initial,
        paired_layer_size=paired_layer_size,
        coarse_layer_size=coarse_layer_size,
        coarse_start=coarse_start,
    )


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
    layers: MoistureLayerStructure,
    closure: HumidityClosureParams,
    initial_state: np.ndarray | None = None,
    paired_preconditioner: bool = False,
    coarse_start: bool = False,
    atmosphere: planet.HydrostaticAtmosphere | None = None,
    year_factor_ocean: float = 1.0,
) -> lfpm.LFPMSolution:
    u, v, speed = restrict_wind_to_parent(snapshot, wind_geometry, geometry.coarse)
    u, v = u * params.c_adv, v * params.c_adv
    n, pairs = geometry.coarse.npix, geometry.transport.pairs
    diffusivity = params.d_bg + np.hypot(u, v) * params.ld_m
    rates = geometry.transport.rates(u, v, diffusivity)
    divergence = outward(n, pairs, rates[:, 0] - rates[:, 1])
    divergence = 0.5 * (divergence + divergence[geometry.convergence_ring].mean(axis=0))
    convergence_beta = np.exp(np.clip(params.gamma_conv * divergence / 1e-5, -np.log(3), np.log(3)))
    # Match the G4 operation order before the coupled glacier march (#1110).
    beta = np.maximum(params.beta_min, terrain_beta * convergence_beta * marine_beta)

    # RFC 0025 §8: the moisture seasonal offset carries the ocean year factor only;
    # pressure damping enters the seasonal amplitudes elsewhere and the saturation cap.
    offset = 8.0 * np.sin(snapshot.declination_rad) * geometry.coarse.world_xyz[:, 2] * year_factor_ocean
    land_temp = surface.land_temperature_c + offset
    water_temp = np.where(surface.is_ocean, surface.sst_c + offset, land_temp)
    water_fraction = np.where(surface.is_ocean, 1.0, np.where(land_temp > 0.0, surface.land_water_fraction, 0.0))
    evaporation = water_fraction * params.ce * np.maximum(speed, 1.0) / params.hmix_m
    if atmosphere is not None:
        # Bulk law per column: CE rho U / M. Earth's rho / M is the 1 / hmix above (#1287).
        evaporation *= (atmosphere.density_kg_m3 * params.hmix_m
                        / atmosphere.active_mass_kg_m2(params.hmix_m))
    forcing = {
        "recycling": surface.recycling,
        "evap_rate_s": evaporation,
        "saturation_kg_m2": _column_saturation(water_temp, params.hmix_m, atmosphere),
    }
    cloud_saturation = _column_saturation(
        water_temp - closure.cloud_temperature_drop_c, params.hmix_m, atmosphere,
    )
    if layers.enabled:
        return _solve_layered_season(
            u, v, geometry, beta, diffusivity, forcing, cloud_saturation, params, layers, closure,
            initial_state=initial_state,
            paired_preconditioner=paired_preconditioner,
            coarse_start=coarse_start,
            atmosphere=atmosphere,
        )
    cloud_saturation = _positive_cloud_saturation(cloud_saturation, atmosphere)
    return _solve_humidity_closure(
        n, pairs, rates, beta, params.tau_c_s, params.tau_f_s,
        forcing, cloud_saturation, closure, initial=initial_state, coarse_start=coarse_start,
    )


def _positive_cloud_saturation(
    cloud_saturation: np.ndarray, atmosphere: planet.HydrostaticAtmosphere | None,
) -> np.ndarray:
    """Keep the closure's divisor positive where the cloud column is dry (#1287).

    Earth (`None`) replaces only zeros, so its positive values are unchanged.
    """
    if atmosphere is None:
        return np.where(cloud_saturation > 0.0, cloud_saturation, _CLOUD_SATURATION_FLOOR_KG_M2)
    return np.maximum(cloud_saturation, _CLOUD_SATURATION_FLOOR_KG_M2)


def _column_saturation(
    temp_c: np.ndarray, hmix_m: float, atmosphere: planet.HydrostaticAtmosphere | None,
) -> np.ndarray:
    floored = np.where(np.isfinite(temp_c), np.maximum(temp_c, _COLDEST_COLUMN_C), temp_c)
    return lfpm.saturation_column(floored, hmix_m, atmosphere=atmosphere)


def _project_column_winds(
    low_rates: np.ndarray,
    high_rates: np.ndarray,
    geometry: MoistureGridGeometry,
    lower_mass: float,
    upper_mass: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Balance the two horizontal air fluxes and return the lower-to-upper flux."""
    indices = geometry.transport.adv_indices
    incidence = geometry.continuity_incidence
    low_flux = low_rates[indices, 0] - low_rates[indices, 1]
    high_flux = high_rates[indices, 0] - high_rates[indices, 1]
    low_diffusion = np.minimum(low_rates[indices, 0], low_rates[indices, 1])
    high_diffusion = np.minimum(high_rates[indices, 0], high_rates[indices, 1])
    total_divergence = incidence @ (lower_mass * low_flux + upper_mass * high_flux)
    rhs = total_divergence[:-1]
    diagonal = geometry.continuity_laplacian.diagonal()
    potential, info = cg(
        geometry.continuity_laplacian, rhs, M=diags(1.0 / diagonal), rtol=1e-10, atol=0.0, maxiter=6000,
    )
    if info != 0:
        raise RuntimeError(f"moisture column wind balance did not converge: {info}")
    correction = geometry.continuity_incidence[:-1].T @ potential
    total_mass = lower_mass + upper_mass
    low_flux -= correction / total_mass
    high_flux -= correction / total_mass
    lower_divergence = incidence @ (lower_mass * low_flux)
    residual = incidence @ (lower_mass * low_flux + upper_mass * high_flux)
    scale = max(float(np.max(np.abs(total_divergence))), 1e-30)
    if float(np.max(np.abs(residual))) / scale >= 1e-8:
        raise RuntimeError("moisture column wind balance residual exceeds tolerance")
    low_rates[indices, 0] = low_diffusion + np.maximum(low_flux, 0.0)
    low_rates[indices, 1] = low_diffusion + np.maximum(-low_flux, 0.0)
    high_rates[indices, 0] = high_diffusion + np.maximum(high_flux, 0.0)
    high_rates[indices, 1] = high_diffusion + np.maximum(-high_flux, 0.0)
    return low_rates, high_rates, -lower_divergence


def _solve_layered_season(
    u: np.ndarray,
    v: np.ndarray,
    geometry: MoistureGridGeometry,
    beta: np.ndarray,
    diffusivity: np.ndarray,
    forcing: dict[str, np.ndarray],
    cloud_saturation: np.ndarray,
    params: MoistureParams,
    layers: MoistureLayerStructure,
    closure: HumidityClosureParams,
    *,
    initial_state: np.ndarray | None = None,
    paired_preconditioner: bool = False,
    coarse_start: bool = False,
    atmosphere: planet.HydrostaticAtmosphere | None = None,
) -> lfpm.LFPMSolution:
    """Solve lower-boundary and free-troposphere moisture on one conservative graph."""
    n = len(beta)
    low_u, low_v = u * layers.lower_wind_scale, v * layers.lower_wind_scale
    high_u, high_v = u * layers.upper_wind_scale, v * layers.upper_wind_scale
    low_diff = params.d_bg + np.hypot(low_u, low_v) * params.ld_m
    high_diff = params.d_bg + np.hypot(high_u, high_v) * params.ld_m
    low_rates = geometry.transport.rates(low_u, low_v, low_diff)
    high_rates = geometry.transport.rates(high_u, high_v, high_diff)
    column_air_mass = (AIR_DENSITY_KG_M3 * params.hmix_m if atmosphere is None
                       else atmosphere.active_mass_kg_m2(params.hmix_m))
    lower_mass = layers.lower_air_mass_fraction * column_air_mass
    upper_mass = (1.0 - layers.lower_air_mass_fraction) * column_air_mass
    low_rates, high_rates, upward_air = _project_column_winds(
        low_rates, high_rates, geometry, lower_mass, upper_mass,
    )

    pairs = np.concatenate((geometry.transport.pairs, geometry.transport.pairs + n,
                            np.column_stack((np.arange(n), np.arange(n) + n))))
    horizontal = np.concatenate((low_rates, high_rates))
    horizontal_four = np.column_stack((horizontal[:, 0], horizontal[:, 1], horizontal[:, 0], horizontal[:, 1]))
    vertical = _vertical_exchange_rates(
        upward_air, lower_mass, upper_mass, layers.shallow_mixing_time_s,
    )
    rates = np.concatenate((horizontal_four, vertical))
    lower_fraction = layers.lower_air_mass_fraction
    saturation = forcing["saturation_kg_m2"]
    recycling = np.concatenate((forcing["recycling"], forcing["recycling"]))
    fields = {
        "recycling": recycling,
        "evap_rate_s": np.concatenate((forcing["evap_rate_s"] / lower_fraction, np.zeros(n))),
        "saturation_kg_m2": np.concatenate((saturation * lower_fraction,
                                              saturation * (1.0 - lower_fraction))),
    }
    coefficients = {
        "beta": np.concatenate((beta, beta)),
        "recycling": fields["recycling"],
        "evap_rate_s": fields["evap_rate_s"],
        "saturation_kg_m2": fields["saturation_kg_m2"],
    }
    layer_cloud_saturation = np.concatenate((
        cloud_saturation * lower_fraction,
        cloud_saturation * (1.0 - lower_fraction),
    ))
    layer_cloud_saturation = _positive_cloud_saturation(layer_cloud_saturation, atmosphere)
    solution = _solve_humidity_closure(
        2 * n, pairs, rates, coefficients["beta"], params.tau_c_s, params.tau_f_s,
        {**coefficients, "evaporation_kg_m2_s": np.zeros(2 * n)},
        layer_cloud_saturation, closure, initial=initial_state,
        paired_layer_size=n if paired_preconditioner else None,
        coarse_layer_size=n,
        coarse_start=coarse_start,
    )
    raw = solution.water
    combined = lfpm.LFPMReferenceResult(
        raw.vapor_kg_m2[:n] + raw.vapor_kg_m2[n:2*n],
        raw.cloud_kg_m2[:n] + raw.cloud_kg_m2[n:2*n],
        raw.evaporation_kg_m2_s[:n] + raw.evaporation_kg_m2_s[n:2*n],
        raw.precipitation_kg_m2_s[:n] + raw.precipitation_kg_m2_s[n:2*n],
        raw.effective_precipitation_kg_m2_s[:n] + raw.effective_precipitation_kg_m2_s[n:2*n],
        raw.relative_ledger_residual,
        raw.iterations,
    )
    return lfpm.LFPMSolution(
        combined, solution.solver_tier, solution.krylov_steps, solution.relaxation_sweeps,
        solution.relative_linear_residual,
        (
            (raw.vapor_kg_m2[:n], raw.cloud_kg_m2[:n]),
            (raw.vapor_kg_m2[n:2*n], raw.cloud_kg_m2[n:2*n]),
        ),
        solution.closure_iterations,
        solution.seed_failures,
        solution.strict_retry,
        solution.warm_start_accepted,
        solution.warm_start_rejected,
        solution.coarse_start_used,
        solution.preconditioner_seconds,
    )


def _vertical_exchange_rates(
    upward_air_kg_m2_s: np.ndarray,
    lower_air_mass_kg_m2: float,
    upper_air_mass_kg_m2: float,
    mixing_time_s: float,
) -> np.ndarray:
    """Return directed vapor/cloud rates for conservative inter-layer air exchange."""
    mixing_mass_flux = min(lower_air_mass_kg_m2, upper_air_mass_kg_m2) / mixing_time_s
    upward = np.maximum(upward_air_kg_m2_s, 0.0)
    downward = np.maximum(-upward_air_kg_m2_s, 0.0)
    return np.column_stack((
        (upward + mixing_mass_flux) / lower_air_mass_kg_m2,
        (downward + mixing_mass_flux) / upper_air_mass_kg_m2,
        upward / lower_air_mass_kg_m2,
        downward / upper_air_mass_kg_m2,
    ))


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
    layers: MoistureLayerStructure = DEFAULT_MOISTURE_LAYERS,
    closure: HumidityClosureParams = DEFAULT_HUMIDITY_CLOSURE,
    initial_states: tuple[np.ndarray, ...] | None = None,
    paired_preconditioner: bool = False,
    coarse_start: bool = False,
    atmosphere: planet.HydrostaticAtmosphere | None = None,
    year_factor_ocean: float = 1.0,
) -> SeasonalMoistureResult:
    """Solve one zero-tilt season or two solstices and return effective annual rainfall.

    `atmosphere` sets the column air mass, saturation and evaporation; `None` is Earth's.
    """
    if atmosphere is not None and atmosphere.is_earth:
        atmosphere = None
    if len(winds) not in (1, 2):
        raise ValueError("expected one zero-tilt wind or two solstice winds")
    if params.wind_speed_multiplier != 1.0:
        scale = params.wind_speed_multiplier
        winds = tuple(
            replace(snapshot, u=snapshot.u * scale, v=snapshot.v * scale, u_eff=snapshot.u_eff * scale)
            for snapshot in winds
        )
    geometry = build_moisture_geometry(
        wind_geometry.wind_nside, wind_geometry.target_shape, wind_geometry.grid.planet_radius_m,
    )
    _validate_surface(surface, geometry)
    terrain_beta = _terrain_beta(geometry.restrict(surface.terrain_m), params)
    marine_beta = _marine_beta(surface, geometry, params.gamma_sst)
    if initial_states is None or len(initial_states) != len(winds):
        initial_states = (None,) * len(winds)
    solve = partial(_solve_season, wind_geometry=wind_geometry, geometry=geometry,
                    surface=surface, terrain_beta=terrain_beta, marine_beta=marine_beta,
                    params=params, layers=layers, closure=closure,
                    paired_preconditioner=paired_preconditioner, coarse_start=coarse_start,
                    atmosphere=atmosphere, year_factor_ocean=year_factor_ocean)
    if len(winds) == 1:
        seasons = (solve(winds[0], initial_state=initial_states[0]),)
    else:
        with ThreadPoolExecutor(max_workers=2) as pool:
            seasons = tuple(pool.map(lambda item: solve(item[0], initial_state=item[1]),
                                     zip(winds, initial_states)))
    child_beta = _terrain_beta(surface.terrain_m, params) if geometry.fine is not geometry.coarse else None
    rain, parent_residual = _mean_fine_rain(seasons, child_beta)
    mass = geometry.mass_map @ rain
    precipitation = (mass / geometry.target_area_fractions).reshape(geometry.target_shape) * SECONDS_PER_YEAR
    fine_mean = float(rain.mean())
    interface_residual = abs(float(mass.sum()) - fine_mean) / max(fine_mean, np.finfo(float).tiny)
    return SeasonalMoistureResult(seasons, rain, precipitation, parent_residual, interface_residual)
