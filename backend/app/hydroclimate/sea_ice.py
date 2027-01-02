"""RFC 0015 D6's floating sea ice, derived for display from the annual climate."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


class SeaIceHost(Protocol):
    """Host passed through sea-ice helpers to climate/hydrology."""

    plates: Any
    node_density: float
    sea_level_m: float

import numpy as np

from .. import planet
from ..lithosphere import RHO_ICE, RHO_WATER
from . import biomes, climate, hydrology, ice_sheet, ocean


from .._generated_constants import (
    OCEAN_HEAT_FLUX_W_M2 as OCEAN_HEAT_FLUX_W_M2,
    PERENNIAL_COVER_HIGH as PERENNIAL_COVER_HIGH,
    PERENNIAL_COVER_LOW as PERENNIAL_COVER_LOW,
    POLAR_SEA_ICE_FRACTION as POLAR_SEA_ICE_FRACTION,
    SEAWATER_FREEZING_C as SEAWATER_FREEZING_C,
)

COOLING_DAYS = ocean.CLIMATE_OCEAN_PARAMS.sst_relax_timescale_s / 86_400.0


@dataclass(frozen=True)
class SeaIce:
    temperature_c: np.ndarray
    perennial: np.ndarray
    seasonal: np.ndarray
    fraction: np.ndarray
    perennial_cover: np.ndarray

    @classmethod
    def absent(cls, shape: tuple[int, ...]) -> "SeaIce":
        """No sea ice anywhere on a `shape` grid: what a map shows when the world has no climate
        to say where it freezes (GitHub #1295)."""
        zeros = np.zeros(shape)
        none = np.zeros(shape, dtype=bool)
        return cls(zeros, none, none.copy(), zeros.copy(), zeros.copy())


def _forcing_year_length(forcing: "climate.ClimateForcing") -> float:
    period = forcing.year_length_earth_years
    if period is None:
        raise ValueError("ClimateForcing.year_length_earth_years was not backfilled on load (#1290)")
    return float(period)


def growth_degree_days(cold_days, sst_c, warm_days=COOLING_DAYS):
    """Cool the mixed layer once per freeze-up, before Stefan growth (#1485)."""
    return np.maximum(cold_days - np.minimum(warm_days, COOLING_DAYS) * np.maximum(sst_c - SEAWATER_FREEZING_C, 0.0), 0.0)


def summer_offset(amplitude_c, equilibrium_gap_c, period):
    """Half the warm-peak correction, so mean + swing moves but winter stays fixed."""
    # First-order response to periodic heating, averaged over its positive
    # half-wave (#1485). Limit the peak increment to one seasonal amplitude.
    response = 1.0 / np.hypot(1.0, 2 * np.pi * COOLING_DAYS / (365.25 * period))
    peak = 2 / np.pi * response * np.maximum(equilibrium_gap_c, 0.0)
    return 0.5 * np.minimum(amplitude_c, peak)


def annual_balance(
    temperature_c: np.ndarray, amplitude_c: np.ndarray, is_ocean: np.ndarray,
    *, sst_c: np.ndarray | float = SEAWATER_FREEZING_C,
    equilibrium_gap_c: np.ndarray | float = 0.0,
    ice_contrast: float = 1.0, year_length_earth_years: float = 1.0,
) -> SeaIce:
    """Stefan growth from one orbit's winter degree-days versus one orbit's surface and basal loss (G5, #548, #1290)."""
    period = float(year_length_earth_years)
    cold_days = hydrology.degree_days_per_orbit(
        hydrology.seasonal_freezing_degrees(temperature_c, amplitude_c, SEAWATER_FREEZING_C),
        period,
    )
    offset = summer_offset(amplitude_c, equilibrium_gap_c, period)
    # Short orbits and continuously cold seas cannot recharge a full
    # relaxation time's worth of heat between winters (#1485).
    warm_days = 365.25 * period * hydrology.seasonal_fraction_above(
        temperature_c + offset, amplitude_c + offset, SEAWATER_FREEZING_C,
    )
    freezing_days = growth_degree_days(cold_days, sst_c, warm_days)
    thawing_days = hydrology.degree_days_per_orbit(
        hydrology.seasonal_positive_degrees(temperature_c + offset, amplitude_c + offset, 0.0),
        period,
    )
    growth_m = np.sqrt(
        2.0 * ice_sheet.ICE_THERMAL_CONDUCTIVITY_W_M_K * freezing_days * 86_400.0
        / (RHO_ICE * ice_sheet.ICE_LATENT_HEAT_J_KG)
    )
    surface_loss_m = (
        ice_sheet.DDF_ICE_MM_WATER_PER_DAY_K * 1e-3 * thawing_days * RHO_WATER / RHO_ICE * ice_contrast
    )
    bottom_loss_m = OCEAN_HEAT_FLUX_W_M2 * ice_sheet.W_M2_TO_M_ICE_PER_YR
    if period != 1.0:
        bottom_loss_m = bottom_loss_m * period
    total_loss_m = surface_loss_m + bottom_loss_m
    freezes = is_ocean & (freezing_days > 0.0)
    perennial = freezes & (growth_m > total_loss_m)
    seasonal = freezes & ~perennial
    winter_fraction = hydrology.seasonal_fraction_above(-temperature_c, amplitude_c, -SEAWATER_FREEZING_C)
    # A moderated summer can thaw even where the cold-cycle estimate
    # never crosses freezing. Reserve that time for ablation (#1485).
    thaw_fraction = hydrology.seasonal_fraction_above(temperature_c + offset, amplitude_c + offset, 0.0)
    winter_fraction = np.minimum(winter_fraction, 1.0 - thaw_fraction)
    # Mean winter cooling rate gives the time left after freeze-up. During
    # the rest of the orbit use a uniform loss rate to estimate melt-out.
    ratio = growth_m / total_loss_m
    remaining = np.divide(freezing_days, cold_days, out=np.zeros_like(freezing_days), where=cold_days > 0)
    # Pay basal heat only during ice cover. Spread the surface loss over
    # the rest of the orbit, alongside the continuing basal flux (#1485).
    frozen = np.minimum(winter_fraction * remaining, growth_m / bottom_loss_m)
    warm = 1.0 - winter_fraction
    residual = np.maximum(growth_m - frozen * bottom_loss_m, 0.)
    warm_loss = surface_loss_m + warm * bottom_loss_m
    share = np.divide(residual, warm_loss, out=np.zeros_like(residual), where=warm_loss > 0)
    duration = frozen + warm * np.minimum(share, 1.)
    fraction = np.where(perennial, 1.0, np.where(seasonal, duration, 0.0))
    ramp = np.clip((ratio - PERENNIAL_COVER_LOW) / (PERENNIAL_COVER_HIGH - PERENNIAL_COVER_LOW), 0.0, 1.0)
    perennial_cover = np.where(freezes, ramp * ramp * (3.0 - 2.0 * ramp), 0.0)
    return SeaIce(temperature_c, perennial, seasonal, fraction, perennial_cover)


def climate_grid_balance(
    world: SeaIceHost, latitude: np.ndarray, ocean_temperature_c: np.ndarray, is_ocean: np.ndarray,
    *, forcing: "climate.ClimateForcing | None" = None,
) -> SeaIce:
    """Diagnose D6 sea ice from the finished climate fields, for display and reporting."""
    return balance_at(world, latitude[:, None], ocean_temperature_c, is_ocean, forcing=forcing)


def _bilinear_sample_points(field: np.ndarray, lat_deg: np.ndarray, lon_deg: np.ndarray) -> np.ndarray:
    """Bilinearly sample an equirectangular (H, W) climate grid at arbitrary (lat_deg, lon_deg).

    Keep the cell-center (-0.5), pole-clamp, and periodic longitude-wrap index convention
    in sync with `render_image._bilinear_resample`."""
    src_h, src_w = field.shape
    row_step = 180.0 / src_h
    row_f = np.clip((90.0 - lat_deg) / row_step - 0.5, 0.0, src_h - 1)
    row0 = np.floor(row_f).astype(int)
    row1 = np.clip(row0 + 1, 0, src_h - 1)
    row_t = row_f - row0

    col_step = 360.0 / src_w
    lon_norm = ((lon_deg + 180.0) % 360.0) - 180.0
    col_f = (lon_norm + 180.0) / col_step - 0.5
    col0 = np.floor(col_f).astype(int) % src_w
    col1 = (col0 + 1) % src_w
    col_t = col_f - np.floor(col_f)

    f00 = field[row0, col0]
    f01 = field[row0, col1]
    f10 = field[row1, col0]
    f11 = field[row1, col1]
    top = f00 * (1.0 - col_t) + f01 * col_t
    bot = f10 * (1.0 - col_t) + f11 * col_t
    return top * (1.0 - row_t) + bot * row_t


def balance_at(
    world: SeaIceHost, lat_deg: np.ndarray, ocean_temperature_c: np.ndarray, is_ocean: np.ndarray,
    *, forcing: "climate.ClimateForcing | None" = None,
) -> SeaIce:
    """Evaluate D6 sea ice at arbitrary points matching `ocean_temperature_c`'s shape."""
    forcing = forcing if forcing is not None else climate.ClimateForcing.from_world(world)
    lat = np.asarray(lat_deg, dtype=float)
    flat_lat = lat.reshape(-1)
    effective_tilt = forcing.effective_axial_tilt_deg
    heating = climate.compute_heating_index(flat_lat, effective_tilt, 1.0)
    ocean_rf = forcing.resolved_ocean_radiative_factor
    ocean_baseline_c = planet.scale_radiative_temperature_c(
        climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * heating, ocean_rf,
    ).reshape(lat.shape)
    sea_level_air_c = planet.scale_radiative_temperature_c(
        climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating, ocean_rf,
    ).reshape(lat.shape)
    air = sea_level_air_c - forcing.cooling_c(world)
    amplitude_c = biomes.seasonal_temp_amplitude(
        lat, np.zeros_like(lat), effective_tilt,
        **forcing.seasonal_kwargs("ocean"),
    )
    state = annual_balance(
        air, amplitude_c, is_ocean, sst_c=ocean_temperature_c, ice_contrast=forcing.resolved_ice_melt_gain,
        equilibrium_gap_c=ocean_baseline_c - sea_level_air_c,
        year_length_earth_years=_forcing_year_length(forcing),
    )
    # Display the transported surface proxy on maps and in the inspector. The
    # growth and melt budget above sees transport solely through SST.
    diagnostic = ocean_temperature_c + (sea_level_air_c - ocean_baseline_c)
    return SeaIce(diagnostic, state.perennial, state.seasonal, state.fraction, state.perennial_cover)


def sample_smooth(
    world: SeaIceHost, fields: climate.ClimateFields,
    lat_deg: np.ndarray, lon_deg: np.ndarray, is_ocean: np.ndarray,
) -> SeaIce:
    """Evaluate D6 sea ice at display resolution using bilinearly interpolated SST."""
    sst = _bilinear_sample_points(fields.ocean_temperature_c, lat_deg, lon_deg)
    return balance_at(world, lat_deg, sst, is_ocean, forcing=climate.forcing_for_fields(world, fields))


def sample(
    world: SeaIceHost, fields: climate.ClimateFields, row: np.ndarray, col: np.ndarray, is_ocean: np.ndarray,
) -> SeaIce:
    """Read the proxy at the corresponding climate cells and gate it by the display ocean mask.

    Where a finer map resolves ocean within a coarse land cell, the climate grid has zero
    current anomaly there. The sea-level temperature and maritime seasonality still apply.
    """
    balance = climate_grid_balance(
        world, fields.lat_deg, fields.ocean_temperature_c, np.ones_like(fields.is_ocean),
        forcing=climate.forcing_for_fields(world, fields),
    )
    return SeaIce(
        balance.temperature_c[row, col],
        is_ocean & balance.perennial[row, col],
        is_ocean & balance.seasonal[row, col],
        np.where(is_ocean, balance.fraction[row, col], 0.0),
        np.where(is_ocean, balance.perennial_cover[row, col], 0.0),
    )
