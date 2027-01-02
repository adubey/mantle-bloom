"""Surface adapters for the RFC 0022 seasonal climate pipeline."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache
from typing import Any, Protocol


class CoupledClimateHost(Protocol):
    """Minimum host surface read by coupled climate caching."""

    climate_cache: Any
    elapsed_years: float
    sea_level_m: float
    star_temperature_k: float
    steps_taken: int

import numpy as np
from scipy.spatial import cKDTree

from .. import planet, plates
from . import biomes, climate, climate_moisture, climate_wind


_TROPICAL_FORESTS = {"Af", "Am"}
_MOIST_FORESTS = {"Cfa", "Cfb", "Cfc", "Cwa", "Cwb", "Dfa", "Dfb", "Dfc", "Dwa", "Dwb", "Dwc"}
_GRASSLANDS = {"Aw", "As", "BSh", "BSk", "Csa", "Csb", "Csc"}
_RECYCLING_BY_KOPPEN = np.array([
    0.30 if code in _TROPICAL_FORESTS else 0.18 if code in _MOIST_FORESTS
    else 0.07 if code in _GRASSLANDS else 0.0
    for code in biomes.KOPPEN_CODES
])


@lru_cache(maxsize=8)
def _surface_overlap(wind_nside: int, target_shape: tuple[int, int]):
    geometry = climate_moisture.build_moisture_geometry(wind_nside, target_shape)
    overlap = geometry.mass_map.T.tocsr()
    # Preserve the G4 accumulation order for the wet-coverage decision at 50%.
    return overlap, overlap @ np.ones(overlap.shape[1])


def _sample_wind_surface(world, grid, node_cloud):
    points, plate_list = node_cloud
    if not plate_list:
        empty = np.zeros(grid.npix)
        return empty, empty, empty, None, []
    tree = plates.cached_node_position_tree(world, points)
    _, index = tree.query(grid.world_xyz, workers=plates.query_workers(grid.npix))
    terrain = plates.collect_all_elevation(plate_list)[index]
    lake = plates.collect_all_lake_depth(plate_list)[index]
    channel = plates.collect_all_channel_depth(plate_list)[index]
    water = np.clip(
        lake / climate.LAKE_EVAPORATION_REFERENCE_DEPTH_M
        + channel / climate.RIVER_EVAPORATION_REFERENCE_DEPTH_M,
        0.0, 1.0,
    )
    return terrain, water, lake, index, plate_list


def project_sst(geometry, world_xyz, is_ocean, sst, wet_overlap, coarse_ocean):
    """Project wet temperatures by overlap; nearest-fill uncovered pixels only under ocean parents."""
    if not is_ocean.any():
        return np.zeros(geometry.coarse.npix)
    overlap, _ = _surface_overlap(geometry.fine.nside, geometry.target_shape)
    projected = overlap @ np.where(is_ocean, sst, 0.0).ravel()
    empty = wet_overlap == 0
    np.divide(projected, wet_overlap, out=projected, where=~empty)
    children_per_parent = geometry.fine.npix // geometry.coarse.npix
    fine_parent_ocean = (
        coarse_ocean if geometry.coarse is geometry.fine
        else np.repeat(coarse_ocean, children_per_parent)
    )
    fill = empty & fine_parent_ocean
    if fill.any():
        _, nearest = cKDTree(world_xyz[is_ocean]).query(geometry.fine.world_xyz[fill])
        projected[fill] = sst[is_ocean][nearest]
    return geometry.restrict(projected)


def _solver_cache(world: CoupledClimateHost):
    """`world.climate_cache` when a solve may start from its moisture history: it was solved at
    this step (a controls refresh) or the one before. A cache left behind by steps that skipped the
    solve (or interrupted before it) describes a rainfall and humidity too far back to seed this
    one, so the solve starts cold instead (GitHub #1295). A cache with no recorded step is taken
    as current."""
    cached = world.climate_cache
    step = getattr(world, "climate_cache_step", None)
    if cached is None or (step is not None and step not in (world.steps_taken, world.steps_taken - 1)):
        return None
    return cached


def _previous_rain(
    world: CoupledClimateHost, shape: tuple[int, ...], override: np.ndarray | None = None,
) -> np.ndarray | None:
    if override is not None and override.shape == shape:
        return override
    cached = _solver_cache(world)
    history = cached.moisture_history if cached is not None else None
    if history is None:
        return None
    # A controls refresh at the same elapsed time must reuse the earlier input
    # that made the cached rain. A tectonics step advances time before climate.
    source = history.lagged_rain_mm if history.elapsed_years == world.elapsed_years else history.rain_mm
    return source if source is not None and source.shape == shape else None


def _recycling(world, geometry, land_temperature, is_ocean, lagged_rain):
    if lagged_rain is None:
        return np.zeros_like(land_temperature)
    forcing = climate.ClimateForcing.from_world(world)
    classes = biomes.classify_koppen(
        land_temperature, lagged_rain, np.degrees(geometry.coarse.lat_rad),
        axial_tilt_deg=forcing.effective_axial_tilt_deg,
        **forcing.seasonal_kwargs("land"),
    )
    return np.where(is_ocean, 0.0, _RECYCLING_BY_KOPPEN[classes])


class SeasonalSurface:
    """Sample the wind grid and supply currents' SST to the moisture solve."""

    def __init__(self, world, target_ocean, node_cloud):
        density = target_ocean.shape[1] / climate.GRID_WIDTH
        radius_m = planet.radius_m(world)
        self.wind_geometry = climate_wind.wind_geometry_for_density(
            density, target_shape=target_ocean.shape, planet_radius_m=radius_m,
        )
        self.geometry = climate_moisture.build_moisture_geometry(
            self.wind_geometry.wind_nside, target_ocean.shape, radius_m,
        )
        overlap, cover = _surface_overlap(self.wind_geometry.wind_nside, target_ocean.shape)
        self.wet_overlap = overlap @ target_ocean.ravel().astype(float)
        fine_ocean = self.wet_overlap / cover >= 0.5
        self.terrain, water, lake, node_idx, plate_list = _sample_wind_surface(world, self.geometry.fine, node_cloud)
        self.coarse_ocean = self.geometry.restrict(fine_ocean.astype(float)) >= 0.5
        self.land_water_fraction = self.geometry.restrict(np.where(fine_ocean, 0.0, water))
        self.effective_tilt_deg = planet.effective_axial_tilt_deg(world)
        atmo = planet.effective_atmosphere(world)
        gains = planet.surface_spectral_gains(world)
        if gains.ground.raw_gain == gains.vegetation.raw_gain or node_idx is None or not plate_list:
            land_gain_fine = gains.ground.raw_gain
            self.coarse_veg_cover = None
        else:
            fine_veg = climate.sample_vegetation_cover(
                plate_list, node_idx, fine_ocean, lake, self.terrain.shape,
            )
            land_gain_fine = planet.land_spectral_gain(gains, fine_veg)
            fine_land = (~fine_ocean).astype(float)
            land_denom = self.geometry.restrict(fine_land)
            veg_num = self.geometry.restrict(fine_land * fine_veg)
            self.coarse_veg_cover = np.divide(
                veg_num, land_denom, out=np.zeros_like(veg_num), where=land_denom > 0.0,
            )
        self.wind = climate_wind.compute_seasonal_winds(
            self.terrain, ~fine_ocean, self.effective_tilt_deg, geometry=self.wind_geometry,
            solar_multiplier=planet.annual_mean_solar_multiplier(world), sea_level_m=world.sea_level_m,
            omega_rad_s=planet.angular_velocity_rad_s(world, "wind"),
            belt_latitudes=planet.belt_latitudes(world),
            # Legacy fallback argument; land_spectral_gain and ocean_spectral_gain override it.
            spectral_gain=planet.star_spectrum(world.star_temperature_k).spectral_gain,
            land_spectral_gain=land_gain_fine,
            ocean_spectral_gain=gains.ocean.raw_gain,
            greenhouse_optical_depth=atmo.greenhouse_optical_depth,
            pressure_factor=planet.pressure_factor(world),
            year_factor_land=planet.year_factor_land(world),
            year_factor_ocean=planet.year_factor_ocean(world),
            planet_radius_m=radius_m,
            atmosphere=planet.world_atmosphere(world),
        )

    def solve_moisture(
        self, world, world_xyz, target_ocean, sst, cooling, *, observer: MoistureObserver | None = None,
        moisture_layers: climate_moisture.MoistureLayerStructure | None = None,
        warm_start: bool = True,
        paired_preconditioner: bool = False,
        coarse_start: bool = False,
        lagged_rain_override: np.ndarray | None = None,
    ):
        geometry = self.geometry
        # Heating depends only on latitude. Evaluate once per HEALPix ring, then
        # expand in the same pixel order; this is bit-identical to evaluating all
        # 49,152 moisture cells individually.
        ring_insol = climate.compute_heating_index(
            np.degrees(geometry.ring_latitudes), self.effective_tilt_deg, 1.0,
        )
        insol = ring_insol[geometry.ring_groups]
        gains = planet.surface_spectral_gains(world)
        land_gain_coarse = (
            gains.ground.raw_gain
            if self.coarse_veg_cover is None
            else planet.land_spectral_gain(gains, self.coarse_veg_cover)
        )
        land_temperature = (
            planet.radiative_temperature_array_c(
                world,
                climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * insol,
                land_gain_coarse,
            )
            - climate.LAPSE_RATE_C_PER_KM * geometry.restrict(self.terrain).clip(min=0) / 1000 - cooling
        )
        lagged_rain = _previous_rain(world, land_temperature.shape, lagged_rain_override)
        surface = climate_moisture.MoistureSurface(
            self.terrain, self.coarse_ocean,
            project_sst(geometry, world_xyz, target_ocean, sst, self.wet_overlap, self.coarse_ocean),
            land_temperature, self.land_water_fraction,
            _recycling(world, geometry, land_temperature, self.coarse_ocean, lagged_rain),
        )
        initial_states = (
            self._compatible_humidity_history(
                world, geometry, moisture_layers, len(self.wind.seasons),
            ) if warm_start else None
        )
        solver_options = {} if initial_states is None and not paired_preconditioner and not coarse_start else {
            "initial_states": initial_states,
            "paired_preconditioner": paired_preconditioner,
            "coarse_start": coarse_start,
        }
        moisture_kwargs = {}
        atmosphere = planet.world_atmosphere(world)
        if not atmosphere.is_earth:
            moisture_kwargs["atmosphere"] = atmosphere
        year_factor_ocean = planet.year_factor_ocean(world)
        if year_factor_ocean != 1.0:
            moisture_kwargs["year_factor_ocean"] = year_factor_ocean
        result = climate_moisture.compute_seasonal_moisture(
            self.wind.seasons, self.wind_geometry, surface,
            **({} if moisture_layers is None else {"layers": moisture_layers}),
            **moisture_kwargs,
            **solver_options,
        )
        layers = moisture_layers or climate_moisture.DEFAULT_MOISTURE_LAYERS
        humidity_states = tuple(
            np.column_stack((
                np.concatenate((season.layer_states[0][0], season.layer_states[1][0]))
                if season.layer_states is not None else season.water.vapor_kg_m2,
                np.concatenate((season.layer_states[0][1], season.layer_states[1][1]))
                if season.layer_states is not None else season.water.cloud_kg_m2,
            ))
            for season in result.seasons
        )
        history = climate.ClimateMoistureHistory(
            world.elapsed_years,
            geometry.restrict(result.fine_rain_kg_m2_s) * climate_moisture.SECONDS_PER_YEAR,
            lagged_rain,
            max(s.water.relative_ledger_residual for s in result.seasons),
            result.interface_residual,
            humidity_states,
            geometry.coarse.nside,
            2 if layers.enabled else 1,
        )
        vapor = np.mean([s.water.vapor_kg_m2 for s in result.seasons], axis=0)
        if geometry.coarse is not geometry.fine:
            vapor = np.repeat(vapor, geometry.fine.npix // geometry.coarse.npix)
        # Specific humidity over the column's own air mass; Earth's is 1.2 × hmix.
        conversion = 1000.0 / atmosphere.active_mass_kg_m2(climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m)
        humidity = (geometry.mass_map @ vapor) * conversion / geometry.target_area_fractions
        if observer is not None:
            # The interface rain is shared with the caller. Guard against accidental writes
            # after deriving the history and humidity from the remaining solve arrays.
            interface_rain = result.precipitation_mm.view()
            interface_rain.flags.writeable = False
            observer(self, replace(result, precipitation_mm=interface_rain))
        return humidity.reshape(geometry.target_shape), result.precipitation_mm, history

    @staticmethod
    def _compatible_humidity_history(world, geometry, moisture_layers, season_count):
        cached = _solver_cache(world)
        history = cached.moisture_history if cached is not None else None
        if history is None or history.seasonal_humidity is None:
            return None
        if not _same_atmosphere(cached.forcing, world):
            return None
        layers = moisture_layers or climate_moisture.DEFAULT_MOISTURE_LAYERS
        layer_count = 2 if layers.enabled else 1
        if history.moisture_nside != geometry.coarse.nside or history.moisture_layer_count != layer_count:
            return None
        cells = geometry.coarse.npix * layer_count
        states = history.seasonal_humidity
        if len(states) != season_count:
            return None
        if any(
            not isinstance(state, np.ndarray)
            or state.shape != (cells, 2)
            or not np.isfinite(state).all()
            or np.any(state < 0)
            for state in states
        ):
            return None
        return states


def _same_atmosphere(forcing: "climate.ClimateForcing | None", world: CoupledClimateHost) -> bool:
    """Whether a cached humidity state was solved in this world's atmosphere (#1287).

    A column mass change rescales the state, so a mismatched one must not seed the closure.
    Snapshots from before the pressure and gravity were recorded can seed only an Earth solve.
    """
    if forcing is None or (
        forcing.effective_pressure_bar is None and forcing.surface_gravity_m_s2 is None
    ):
        return planet.world_atmosphere(world).is_earth
    return (
        forcing.effective_pressure_bar == planet.effective_atmosphere(world).pressure_bar
        and forcing.surface_gravity_m_s2 == planet.gravity_m_s2(world)
    )


MoistureObserver = Callable[[SeasonalSurface, climate_moisture.SeasonalMoistureResult], None]
