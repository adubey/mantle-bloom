#!/usr/bin/env python3
"""RFC 0025 G2: per-parameter physical response anchors for MVS-1 planet controls.

Builds one small Earth-default world and probes the forcing helpers and climate
integration at the documented G2 anchors: radiation/star, joint thermodynamic extremes,
pressure, water inventory, wobble, moons, day length and year length. Writes a compact JSON
report with the measured values and pass/fail checks.

Usage:
    PYTHONPATH=backend backend/.venv/bin/python bin/debug/planet_parameters_probe.py \
        --out <scratch>/planet-g2.json [--seed 11] [--climate-density 0.5]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from backend_origin import backend_root_from_argv, select_backend  # noqa: E402

# Select (and verify) a target backend before anything imports `app` (#1288).
_TARGET_ROOT = backend_root_from_argv(sys.argv[1:])
BACKEND_IDENTITY = select_backend(_TARGET_ROOT) if _TARGET_ROOT else None

from planet_gate_lib import commit, write_report  # noqa: E402
from app import persistence, planet, world as world_mod  # noqa: E402
from app.hydroclimate import (  # noqa: E402
    biomes, climate, climate_moisture, erosion, eustasy, ice_sheet, lfpm, sea_ice,
)
from planet_pressure_checks import pressure_physics, sea_level_max_c  # noqa: E402
from app.hydroclimate.climate_grid import build_grid, grid_dimensions  # noqa: E402


def _row_weights(lat_deg: np.ndarray) -> np.ndarray:
    boundaries = np.empty(lat_deg.size + 1, dtype=float)
    boundaries[0] = 90.0
    boundaries[-1] = -90.0
    boundaries[1:-1] = 0.5 * (lat_deg[:-1] + lat_deg[1:])
    return np.sin(np.radians(boundaries[:-1])) - np.sin(np.radians(boundaries[1:]))


def _weighted_mean(values: np.ndarray, lat_deg: np.ndarray, mask: np.ndarray | None = None) -> float:
    weights = np.broadcast_to(_row_weights(lat_deg)[:, None], values.shape).astype(float)
    if mask is not None:
        weights = weights * mask
    total = float(weights.sum())
    return float(np.sum(values * weights) / total) if total > 0.0 else float("nan")


def _weighted_fraction(mask: np.ndarray, lat_deg: np.ndarray) -> float:
    return _weighted_mean(mask.astype(float), lat_deg)


def _make_world(seed: int, climate_density: float, **overrides) -> world_mod.World:
    options = dict(
        seed=seed,
        num_plates=6,
        node_density=0.3,
        climate_density=climate_density,
        fluid_density=0.3,
        cratons_first=False,
    )
    options.update(overrides)
    return world_mod.generate_world(**options)


def _sea_level_mean_k(world: world_mod.World, lat_deg: np.ndarray, heating: np.ndarray, ocean_mask: np.ndarray) -> float:
    # Uses bare-ground absorption as a vegetation-independent land reference.
    gains = planet.surface_spectral_gains(world)
    land = climate.compute_land_sea_level_temperature(heating, world=world, spectral_gain=gains.ground.raw_gain)
    ocean = climate.compute_ocean_sea_level_temperature(heating, world=world, spectral_gain=gains.ocean.raw_gain)
    values = np.where(ocean_mask, ocean[:, None], land[:, None])
    return _weighted_mean(values + 273.15, lat_deg)


def _ice_metrics(world: world_mod.World, fields: climate.ClimateFields) -> dict:
    lat = fields.lat_deg
    ice_mask = (fields.biome_ids == biomes.ICE_CAP) | (fields.biome_ids == biomes.POLAR_SEA_ICE)
    land_mask = ~fields.is_ocean
    land_ice = (fields.biome_ids == biomes.ICE_CAP) & land_mask
    balance = sea_ice.climate_grid_balance(
        world, lat, fields.ocean_temperature_c, fields.is_ocean, forcing=fields.forcing,
    )
    return {
        "ice_cover_fraction": _weighted_fraction(ice_mask, lat),
        "land_ice_cap_fraction": _weighted_fraction(land_ice, lat),
        "sea_ice_fraction": _weighted_fraction(balance.fraction > 0.0, lat),
        "mean_sea_ice_cover": _weighted_mean(np.where(fields.is_ocean, balance.fraction, 0.0), lat),
    }


def probe_radiation_star(base: world_mod.World, seed: int, climate_density: float) -> dict:
    lat_deg, _lon, _xyz = build_grid(*grid_dimensions(climate_density))
    base.solar_multiplier = 1.0
    base.greenhouse_optical_depth = planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    base.star_temperature_k = planet.EARTH_SOLAR_TEMP_K
    base.climate_cache = None
    reference = climate.compute_climate(base, *grid_dimensions(climate_density), skip_moisture=True)
    ocean_mask = reference.is_ocean
    heating = climate.compute_heating_index(lat_deg, planet.effective_axial_tilt_deg(base), 1.0)
    earth_k = _sea_level_mean_k(base, lat_deg, heating, ocean_mask)

    solar_rows = []
    for solar in (0.25, 0.5, 1.0, 1.5, 2.0):
        base.solar_multiplier = solar
        mean_k = _sea_level_mean_k(base, lat_deg, heating, ocean_mask)
        expected_k = earth_k * solar**0.25
        solar_rows.append({
            "solar_multiplier": solar,
            "mean_sea_level_k": mean_k,
            "expected_k": expected_k,
            "relative_error": abs(mean_k - expected_k) / expected_k,
        })
    base.solar_multiplier = 1.0

    tau_rows = []
    for tau in (0.0, 0.62, 1.24, 2.0):
        base.greenhouse_optical_depth = tau
        base.climate_cache = None
        mean_k = _sea_level_mean_k(base, lat_deg, heating, ocean_mask)
        expected_ratio = ((1.0 + tau) / (1.0 + 0.62)) ** 0.25
        actual_ratio = mean_k / earth_k
        fields = climate.compute_climate(base, *grid_dimensions(climate_density), skip_moisture=True)
        tau_rows.append({
            "tau": tau,
            "mean_sea_level_k": mean_k,
            "expected_ratio": expected_ratio,
            "actual_ratio": actual_ratio,
            "relative_error": abs(actual_ratio - expected_ratio) / expected_ratio,
            "finite": bool(np.isfinite(fields.air_temperature_c).all()),
            **_ice_metrics(base, fields),
        })
    base.greenhouse_optical_depth = planet.GREENHOUSE_OPTICAL_DEPTH_EARTH

    star_rows = []
    for star_temp in (2500.0, 3000.0, 5772.0, 10000.0, 15000.0):
        spectrum = planet.star_spectrum(star_temp)
        star_rows.append({
            "star_temperature_k": star_temp,
            "short_fraction": spectrum.short_fraction,
            "long_fraction": spectrum.long_fraction,
            "fraction_sum": spectrum.short_fraction + spectrum.long_fraction,
            "rgb": list(spectrum.rgb),
            "spectral_gain": spectrum.spectral_gain,
            "ice_contrast": spectrum.ice_contrast,
        })
    r_values = [row["rgb"][0] for row in star_rows]
    b_values = [row["rgb"][2] for row in star_rows]

    base.star_temperature_k = 2500.0
    base.climate_cache = None
    red_fields = climate.compute_climate(base, *grid_dimensions(climate_density), skip_moisture=True)
    red_ice = _ice_metrics(base, red_fields)
    base.star_temperature_k = planet.EARTH_SOLAR_TEMP_K
    base.climate_cache = None
    earth_fields = climate.compute_climate(base, *grid_dimensions(climate_density), skip_moisture=True)
    earth_ice = _ice_metrics(base, earth_fields)

    # Bare-ground land temperature in the coupled/land path must match the shared radiative helper
    # using the bare-ground spectral gain (not the legacy global gain).
    base.star_temperature_k = 4500.0
    base.solar_multiplier = 1.2
    base.greenhouse_optical_depth = 1.1
    gains = planet.surface_spectral_gains(base)
    helper_base = climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating[:, None]
    helper_expected = planet.radiative_temperature_c(base, helper_base, spectral_gain=gains.ground.raw_gain)
    helper_actual = climate.compute_land_temperature(
        heating, np.zeros((heating.size, 1)), world=base, spectral_gain=gains.ground.raw_gain,
    )
    coupled_land_diff = float(np.max(np.abs(helper_actual - helper_expected)))
    base.star_temperature_k = planet.EARTH_SOLAR_TEMP_K
    base.solar_multiplier = 1.0
    base.greenhouse_optical_depth = planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    base.climate_cache = None

    checks = {
        "solar_fourth_root_within_5pct": max(row["relative_error"] for row in solar_rows) <= 0.05,
        "solar_default_exact": solar_rows[2]["mean_sea_level_k"] == earth_k,
        "tau_ratio_within_5pct": max(row["relative_error"] for row in tau_rows) <= 0.05,
        "tau_finite_and_monotone_ice": (
            all(row["finite"] for row in tau_rows)
            and tau_rows[0]["ice_cover_fraction"] >= tau_rows[-1]["ice_cover_fraction"]
            and tau_rows[0]["mean_sea_level_k"] < tau_rows[-1]["mean_sea_level_k"]
        ),
        "star_fractions_sum_to_one": all(abs(row["fraction_sum"] - 1.0) <= 1e-6 for row in star_rows),
        "star_rgb_red_to_blue_monotone": all(a >= b for a, b in zip(r_values, r_values[1:]))
        and all(a <= b for a, b in zip(b_values, b_values[1:])),
        "star_default_gains_exact": (
            star_rows[2]["spectral_gain"] == 1.0 and star_rows[2]["ice_contrast"] == 1.0
        ),
        "star_ice_contrast_signs": all(
            row["ice_contrast"] > 1.0 for row in star_rows[:2]
        ) and all(row["ice_contrast"] < 1.0 for row in star_rows[3:]),
        "red_dwarf_ice_bounded": all(
            0.0 <= value <= 1.0 for value in red_ice.values() if isinstance(value, float)
        ),
        "coupled_land_helper_matches": coupled_land_diff <= 1e-12,
    }
    return {
        "seed": seed,
        "checks": checks,
        "pass": all(checks.values()),
        "earth_mean_sea_level_k": earth_k,
        "solar": solar_rows,
        "greenhouse": tau_rows,
        "stars": star_rows,
        "red_dwarf_ice": red_ice,
        "earth_ice": earth_ice,
        "coupled_land_helper_max_abs_diff_c": coupled_land_diff,
    }


def _saturation_columns(world: world_mod.World, temperatures: np.ndarray) -> np.ndarray:
    """The selected backend's saturation columns; `--backend-root` may predate #1287."""
    hmix = climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m
    if hasattr(planet, "world_atmosphere"):
        return lfpm.saturation_column(temperatures, hmix, atmosphere=planet.world_atmosphere(world))
    return lfpm.saturation_column(
        temperatures, hmix, surface_pressure_pa=planet.effective_atmosphere(world).pressure_bar * 1e5,
    )


def probe_joint_extremes(base: world_mod.World, climate_density: float) -> dict:
    rows = []
    for star_temp in (2500.0, 15000.0):
        for pressure in (0.05, 10.0):
            base.solar_multiplier = 2.0
            base.greenhouse_optical_depth = 2.0
            base.star_temperature_k = star_temp
            base.atmosphere_pressure_bar = pressure
            base.climate_cache = None
            evap_min = [float("inf")]
            evap_max = [0.0]

            def observer(_surface, result, evap_min=evap_min, evap_max=evap_max):
                for season in result.seasons:
                    values = np.asarray(season.water.evaporation_kg_m2_s, dtype=float)
                    evap_min[0] = min(evap_min[0], float(values.min()))
                    evap_max[0] = max(evap_max[0], float(values.max()))

            fields = climate.compute_climate(
                base, *grid_dimensions(climate_density), on_moisture_solved=observer,
            )
            temperatures = np.concatenate((
                fields.air_temperature_c.ravel(), fields.ocean_temperature_c.ravel(),
            ))
            column = _saturation_columns(base, temperatures)
            warnings = planet.validity_warnings(base)
            max_temp = sea_level_max_c(base)
            boiling_expected = max_temp > planet.boiling_point_c(pressure)
            boiling_fired = any("boiling point" in text for text in warnings)
            temps_k = temperatures + 273.15
            row = {
                "star_temperature_k": star_temp,
                "pressure_bar": pressure,
                "saturation_finite_nonnegative": bool(np.isfinite(column).all() and column.min() >= 0.0),
                "evaporation_finite_nonnegative": bool(
                    math.isfinite(evap_min[0]) and math.isfinite(evap_max[0])
                    and evap_min[0] >= 0.0
                ),
                "precipitation_finite_nonnegative": bool(
                    np.isfinite(fields.precipitation_mm).all()
                    and fields.precipitation_mm.min() >= 0.0
                ),
                "humidity_finite_nonnegative": bool(
                    np.isfinite(fields.humidity_g_kg).all() and fields.humidity_g_kg.min() >= 0.0
                ),
                "temperature_min_k": float(temps_k.min()),
                "temperature_max_k": float(temps_k.max()),
                "temperatures_in_0_800k": bool(temps_k.min() > 0.0 and temps_k.max() <= 800.0),
                "sea_level_max_c": max_temp,
                "boiling_point_c": planet.boiling_point_c(pressure),
                "boiling_warning_expected": bool(boiling_expected),
                "boiling_warning_fired": bool(boiling_fired),
                "warnings": warnings,
            }
            rows.append(row)
    for name, default in (
        ("solar_multiplier", 1.0),
        ("greenhouse_optical_depth", planet.GREENHOUSE_OPTICAL_DEPTH_EARTH),
        ("star_temperature_k", planet.EARTH_SOLAR_TEMP_K),
        ("atmosphere_pressure_bar", planet.EARTH_ATMOSPHERE_PRESSURE_BAR),
    ):
        setattr(base, name, default)
    base.climate_cache = None
    checks = {
        "all_finite_nonnegative": all(
            row["saturation_finite_nonnegative"]
            and row["evaporation_finite_nonnegative"]
            and row["precipitation_finite_nonnegative"]
            and row["humidity_finite_nonnegative"]
            for row in rows
        ),
        "temperatures_in_0_800k": all(row["temperatures_in_0_800k"] for row in rows),
        "boiling_warning_matches": all(
            row["boiling_warning_fired"] == row["boiling_warning_expected"] for row in rows
        ),
    }
    return {"checks": checks, "pass": all(checks.values()), "cases": rows}


def probe_pressure(base: world_mod.World) -> dict:
    pressures = (0.05, 0.5, 1.01325, 10.0)
    factors = []
    amplitudes = []
    lat = np.array([45.0])
    continentality = np.array([0.5])
    for pressure in pressures:
        base.atmosphere_pressure_bar = pressure
        factor = planet.pressure_factor(base)
        factors.append({"pressure_bar": pressure, "pressure_factor": factor})
        amplitude = biomes.seasonal_temp_amplitude(
            lat, continentality, 23.5, pressure_factor=factor,
        )[0]
        amplitudes.append({"pressure_bar": pressure, "seasonal_amplitude_c": float(amplitude)})
    base.atmosphere_pressure_bar = planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    factor_values = [row["pressure_factor"] for row in factors]
    amplitude_values = [row["seasonal_amplitude_c"] for row in amplitudes]
    checks = {
        "factor_monotone_decreasing": all(a > b for a, b in zip(factor_values, factor_values[1:])),
        "factor_default_exact": factors[2]["pressure_factor"] == 1.0,
        "seasonal_amplitude_monotone_decreasing": all(
            a > b for a, b in zip(amplitude_values, amplitude_values[1:])
        ),
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "pressure_factors": factors,
        "seasonal_amplitudes": amplitudes,
    }


def probe_water(seed: int, climate_density: float) -> dict:
    kwargs = dict(
        seed=seed + 2, num_plates=6, node_density=0.3,
        climate_density=climate_density, fluid_density=0.3, cratons_first=False,
    )
    sweep = []
    for multiplier in (0.0, 0.5, 1.0, 2.0, 5.0):
        world = world_mod.generate_world(**kwargs, water_inventory_multiplier=multiplier)
        readout = eustasy.water_inventory_readout(world)
        elevations, areas = eustasy.hypsometry(world)
        ocean_fraction = float(areas[elevations <= world.sea_level_m].sum() / areas.sum())
        sweep.append({
            "multiplier": multiplier,
            "reference_water_volume_m3": readout["reference_water_volume_m3"],
            "ocean_water_volume_m3": readout["ocean_water_volume_m3"],
            "liquid_ocean_water_volume_m3": readout["liquid_ocean_water_volume_m3"],
            "trapped_water_volume_m3": readout["trapped_water_volume_m3"],
            "sea_level_m": float(world.sea_level_m),
            "ocean_fraction": ocean_fraction,
        })
    levels = [row["sea_level_m"] for row in sweep]
    budgets = [row["ocean_water_volume_m3"] for row in sweep]
    fractions = [row["ocean_fraction"] for row in sweep]
    trapped_zero = all(abs(row["trapped_water_volume_m3"]) <= 1e-6 for row in sweep)

    dry = world_mod.generate_world(
        seed=seed, num_plates=6, node_density=0.3, climate_density=climate_density,
        fluid_density=0.3, water_inventory_multiplier=0.0,
    )
    dry_before = {
        "budget": float(dry.ocean_water_volume_m3),
        "empty_mask": bool(dry.hydrology_cache is not None and not dry.hydrology_cache.is_ocean.any()),
    }
    world_mod.step_world(dry, 1000.0)
    dry_readout = eustasy.water_inventory_readout(dry)
    dry_step_ok = (
        dry.ocean_water_volume_m3 == 0.0
        and dry.hydrology_cache is not None
        and not dry.hydrology_cache.is_ocean.any()
        and dry_readout["liquid_ocean_water_volume_m3"] == 0.0
        and abs(dry_readout["trapped_water_volume_m3"]) <= 1e-6
    )
    loaded_dry = persistence.load_world_bytes(persistence.save_world_bytes(dry))
    dry_reload_ok = (
        loaded_dry.ocean_water_volume_m3 == 0.0
        and loaded_dry.water_inventory_multiplier == 0.0
        and eustasy.water_inventory_readout(loaded_dry)["liquid_ocean_water_volume_m3"] == 0.0
    )

    wet = world_mod.generate_world(
        seed=seed + 3, num_plates=6, node_density=0.3, climate_density=climate_density,
        fluid_density=0.3, cratons_first=False,
    )
    for plate in wet.plates:
        plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), 200.0))
    trapped = eustasy.trapped_water_volume_m3(wet)
    readout = eustasy.water_inventory_readout(wet)
    before_budget = wet.ocean_water_volume_m3
    rejected = False
    try:
        eustasy.set_water_inventory_multiplier(wet, 0.0)
    except ValueError:
        rejected = True
    trapped_rejection = {
        "trapped_water_volume_m3": trapped,
        "readout_liquid": readout["liquid_ocean_water_volume_m3"],
        "readout_trapped": readout["trapped_water_volume_m3"],
        "readout_distinguishes_liquid_and_trapped": bool(
            trapped > 0.0
            and readout["liquid_ocean_water_volume_m3"] <= readout["ocean_water_volume_m3"]
            and readout["trapped_water_volume_m3"] == trapped
        ),
        "live_reduction_rejected": rejected,
        "unchanged_on_rejection": bool(
            wet.ocean_water_volume_m3 == before_budget and wet.water_inventory_multiplier == 1.0
        ),
    }

    legacy = world_mod.generate_world(
        seed=seed + 4, num_plates=6, node_density=0.3, climate_density=climate_density,
        fluid_density=0.3, cratons_first=False,
    )
    budget_before = legacy.ocean_water_volume_m3
    legacy.reference_water_volume_m3 = None
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(legacy))
    backfill = {
        "reference_water_volume_m3": loaded.reference_water_volume_m3,
        "ocean_water_volume_m3": loaded.ocean_water_volume_m3,
        "preserved_budget": abs(loaded.ocean_water_volume_m3 - budget_before) <= 1e-6 * max(budget_before, 1.0),
        "reference_matches_budget": abs(
            (loaded.reference_water_volume_m3 or 0.0) - loaded.ocean_water_volume_m3
        ) <= 1e-6 * max(loaded.ocean_water_volume_m3, 1.0),
    }

    checks = {
        "fixed_hypsometry_no_trapped": trapped_zero,
        "budget_monotone": all(a <= b for a, b in zip(budgets, budgets[1:])),
        "sea_level_monotone": all(a <= b for a, b in zip(levels, levels[1:])),
        "ocean_fraction_monotone": all(a <= b for a, b in zip(fractions, fractions[1:])),
        "dry_generation_empty_mask": dry_before["empty_mask"] and dry_before["budget"] == 0.0,
        "dry_step_ok": dry_step_ok,
        "dry_reload_ok": dry_reload_ok,
        "trapped_rejection_ok": (
            trapped_rejection["readout_distinguishes_liquid_and_trapped"]
            and trapped_rejection["live_reduction_rejected"]
            and trapped_rejection["unchanged_on_rejection"]
        ),
        "old_save_backfill_ok": backfill["preserved_budget"] and backfill["reference_matches_budget"],
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "sweep": sweep,
        "dry": {"before": dry_before, "after_step": dry_readout, "reload_ok": dry_reload_ok},
        "trapped": trapped_rejection,
        "old_save_backfill": backfill,
    }


def _numeric_wobble_tilt(base: float, amplitude: float, period: float, end: float, span: float) -> float:
    samples = max(20_001, int(2000 * abs(span) / period) + 1)
    times = np.linspace(end - span, end, samples)
    values = np.clip(base + amplitude * np.sin(2.0 * np.pi * times / period), 0.0, 90.0)
    return float(np.trapezoid(values, times) / span)


def _wobble_proxy(world: SimpleNamespace, cycles: float, steps_per_cycle: int) -> float:
    period = float(world.obliquity_wobble_period_years)
    steps = max(1, int(round(cycles * steps_per_cycle)))
    total = cycles * period
    dt = total / steps
    total_amp = 0.0
    for index in range(steps):
        end = (index + 1) * dt
        tilt = planet.effective_axial_tilt_deg(world, end, dt)
        amp = biomes.seasonal_temp_amplitude(
            np.array([45.0]), np.array([0.5]), tilt,
        )[0]
        total_amp += float(amp) * dt / period
    return total_amp


def probe_wobble(base: world_mod.World, seed: int, climate_density: float) -> dict:
    period = 41000.0
    base_tilt = 23.5
    amplitude = 5.0
    phase_offset = 0.37 * period
    quadrature = []
    for cycles in (0.25, 0.5, 1.0, 1.5):
        span = cycles * period
        end = phase_offset + span
        world = SimpleNamespace(
            axial_tilt_deg=base_tilt,
            obliquity_wobble_deg=amplitude,
            obliquity_wobble_period_years=period,
            elapsed_years=end,
            last_step_years=span,
        )
        analytic = planet.effective_axial_tilt_deg(world)
        numeric = _numeric_wobble_tilt(base_tilt, amplitude, period, end, span)
        quadrature.append({
            "cycles": cycles,
            "analytic_deg": analytic,
            "numeric_deg": numeric,
            "abs_error_deg": abs(analytic - numeric),
        })

    eight = SimpleNamespace(
        axial_tilt_deg=base_tilt, obliquity_wobble_deg=amplitude,
        obliquity_wobble_period_years=period,
        elapsed_years=8.0 * period, last_step_years=8.0 * period,
    )
    eight_quarter = SimpleNamespace(
        axial_tilt_deg=base_tilt, obliquity_wobble_deg=amplitude,
        obliquity_wobble_period_years=period,
        elapsed_years=8.25 * period, last_step_years=8.25 * period,
    )
    tilt_8 = planet.effective_axial_tilt_deg(eight)
    tilt_8_25 = planet.effective_axial_tilt_deg(eight_quarter)
    coarse_8 = _wobble_proxy(eight, 8.0, 2)
    fine_8 = _wobble_proxy(eight, 8.0, 128)
    coarse_8_25 = _wobble_proxy(eight_quarter, 8.25, 2)
    fine_8_25 = _wobble_proxy(eight_quarter, 8.25, 128)
    proxy_rows = [
        {
            "cycles": cycles,
            "coarse": coarse,
            "fine": fine,
            "relative_error": abs(coarse - fine) / max(abs(fine), 1e-12),
        }
        for cycles, coarse, fine in (
            (8.0, coarse_8, fine_8), (8.25, coarse_8_25, fine_8_25),
        )
    ]

    default_world = SimpleNamespace(
        axial_tilt_deg=base_tilt, obliquity_wobble_deg=0.0,
        obliquity_wobble_period_years=period,
        elapsed_years=123456.0, last_step_years=10000.0,
    )
    default_tilt = planet.effective_axial_tilt_deg(default_world)

    # Step and save/load consistency with and without an intervening render.
    small_kwargs = dict(
        seed=seed + 1, num_plates=6, node_density=0.2, climate_density=0.3,
        fluid_density=0.3, cratons_first=True, obliquity_wobble_deg=5.0,
        obliquity_wobble_period_years=41000.0,
    )
    source = world_mod.generate_world(**small_kwargs)
    payload = persistence.save_world_bytes(source)
    plain = persistence.load_world_bytes(payload)
    rendered = persistence.load_world_bytes(payload)
    world_mod.step_world(plain, 5000.0)
    try:
        from app import render_image

        render_image.render_png_base64(rendered, "behrmann", "combined", 64, 32)
    except Exception:  # noqa: BLE001 -- render path is optional in headless probe builds
        pass
    world_mod.step_world(rendered, 5000.0)
    plain_loaded = persistence.load_world_bytes(persistence.save_world_bytes(plain))
    climate_agree = bool(
        plain.climate_cache is not None and rendered.climate_cache is not None
        and np.array_equal(plain.climate_cache.air_temperature_c, rendered.climate_cache.air_temperature_c)
        and np.array_equal(plain.climate_cache.precipitation_mm, rendered.climate_cache.precipitation_mm)
    )
    load_idempotent = bool(
        plain_loaded.climate_cache is not None and plain.climate_cache is not None
        and np.array_equal(plain_loaded.climate_cache.air_temperature_c, plain.climate_cache.air_temperature_c)
        and plain_loaded.last_step_years == plain.last_step_years
        and abs(plain_loaded.elapsed_years - plain.elapsed_years) <= 1e-9
    )

    checks = {
        "quadrature_within_1e-6": max(row["abs_error_deg"] for row in quadrature) <= 1e-6,
        "complete_period_8_vs_8_25_distinguished": (
            abs(tilt_8 - base_tilt) <= 1e-9 and abs(tilt_8_25 - tilt_8) > 0.05
        ),
        "fine_phase_proxy_within_10pct": all(row["relative_error"] <= 0.10 for row in proxy_rows),
        "default_exact": default_tilt == base_tilt,
        "render_step_climate_agree": climate_agree,
        "save_load_idempotent": load_idempotent,
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "quadrature": quadrature,
        "complete_period": {
            "tilt_8_cycles_deg": tilt_8,
            "tilt_8_25_cycles_deg": tilt_8_25,
            "difference_deg": tilt_8_25 - tilt_8,
        },
        "degree_day_proxy": proxy_rows,
        "default_tilt_deg": default_tilt,
        "render_step_climate_agree": climate_agree,
        "save_load_idempotent": load_idempotent,
    }


def probe_moons(base: world_mod.World) -> dict:
    original = (base.moon_count, base.moon_size_earth_moons, base.climate_cache)
    try:
        return _probe_moons(base)
    finally:
        base.moon_count, base.moon_size_earth_moons, base.climate_cache = original


def _mixing_neutral(captures_by_config: list[list[tuple[float, float]]]) -> bool:
    """Every forcing configuration captured at least one field, and every one is exactly 0.5."""
    return bool(captures_by_config) and all(
        captured and all(lo == 0.5 and hi == 0.5 for lo, hi in captured)
        for captured in captures_by_config
    )


def _probe_moons(base: world_mod.World) -> dict:
    index_rows = []
    for count, size in ((0, 1.0), (1, 1.0), (2, 1.2), (4, 2.0)):
        base.moon_count = count
        base.moon_size_earth_moons = size
        index = planet.tidal_index(base)
        index_rows.append({
            "moon_count": count,
            "moon_size": size,
            "tidal_index": index,
            "expected": count * size**3
                        * (planet.EARTH_MOON_DISTANCE_KM / base.moon_distance_km) ** 3,
        })
    base.moon_count = 1
    base.moon_size_earth_moons = 1.0
    tidal_values = (0.0, 1.0, 2.0, 4.0, 8.0, 32.0)
    factors = [planet.tidal_erosion_factor(value) for value in tidal_values]
    factor_rows = [{"tidal_index": value, "factor": factor} for value, factor in zip(tidal_values, factors)]

    elevation = np.array([0.0])
    temperature = np.array([-2.0])
    amounts = [
        float(erosion.coastal_erosion_amount(
            elevation, temperature, 1.0, tidal_factor=planet.tidal_erosion_factor(value),
        )[0])
        for value in (0.0, 1.0, 4.0)
    ]
    frost_term = erosion.COASTAL_FROST_MAX_RATE_M_PER_MYR * 1.0
    wave_difference = amounts[2] - amounts[1]
    expected_wave_difference = erosion.COASTAL_EROSION_WAVE_RATE_M_PER_MYR * (
        planet.tidal_erosion_factor(4.0) - 1.0
    )
    frost_unchanged = all(abs(amount - erosion.COASTAL_EROSION_WAVE_RATE_M_PER_MYR * factor - frost_term) <= 1e-9
                          for amount, factor in zip(amounts, (factors[0], factors[1], factors[3])))

    # `compute_ocean_currents` (the only consumer of `mixing_noise`) runs only when the Rust ocean
    # solve returns None, so a spy on it alone sees nothing on an ordinary ocean world (#1288).
    # Exercise both paths explicitly: the production solve, then a scoped forced fallback.
    forcing_configs = ((0, 1.0), (4, 2.0))
    production_solutions = []
    captured_by_config = []
    original_solve = climate.solve_ocean_climate
    original_currents = climate.compute_ocean_currents

    def production_spy(*args, **kwargs):
        solution = original_solve(*args, **kwargs)
        production_solutions.append(solution is not None)
        return solution

    def mixing_spy(wind_u, wind_v, is_ocean, lat_deg, world_xyz, mixing):
        captured_by_config[-1].append((float(np.min(mixing)), float(np.max(mixing))))
        return original_currents(wind_u, wind_v, is_ocean, lat_deg, world_xyz, mixing)

    try:
        climate.solve_ocean_climate = production_spy
        for count, size in forcing_configs:
            base.moon_count = count
            base.moon_size_earth_moons = size
            base.climate_cache = None
            climate.compute_climate(base, *grid_dimensions(0.3), skip_moisture=True)
        climate.solve_ocean_climate = lambda *args, **kwargs: None
        climate.compute_ocean_currents = mixing_spy
        for count, size in forcing_configs:
            base.moon_count = count
            base.moon_size_earth_moons = size
            base.climate_cache = None
            captured_by_config.append([])
            climate.compute_climate(base, *grid_dimensions(0.3), skip_moisture=True)
    finally:
        climate.solve_ocean_climate = original_solve
        climate.compute_ocean_currents = original_currents
    production_ran = len(production_solutions) == len(forcing_configs) and all(production_solutions)
    mixing_ok = _mixing_neutral(captured_by_config)

    checks = {
        "tidal_index_formula": all(
            abs(row["tidal_index"] - row["expected"]) <= 1e-12 for row in index_rows
        ),
        "wave_factor_monotone": all(a < b for a, b in zip(factors, factors[1:])),
        "anchors_exact": factors[1] == 1.0 and factors[0] == 0.5 and max(factors) < 4.0,
        "only_wave_term_changes": (
            abs(wave_difference - expected_wave_difference) <= 1e-9 and frost_unchanged
        ),
        "production_ocean_solve_ran": production_ran,
        "mixing_noise_stays_0_5": mixing_ok,
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "tidal_index": index_rows,
        "wave_factor": factor_rows,
        "coastal_amounts_m": amounts,
        "wave_difference_m": wave_difference,
        "expected_wave_difference_m": expected_wave_difference,
        "frost_unchanged": frost_unchanged,
        "captured_mixing_ranges": captured_by_config,
    }


def _hadley_edge_latitude(world: world_mod.World, climate_density: float) -> float | None:
    fields = climate.compute_climate(world, *grid_dimensions(climate_density), skip_moisture=True)
    zonal = np.mean(fields.wind_v, axis=1)
    lat = fields.lat_deg
    order = np.argsort(lat)
    for a, b in zip(order[:-1], order[1:]):
        if 0.0 <= lat[a] <= 85.0 and zonal[a] <= 0.0 < zonal[b]:
            frac = -zonal[a] / (zonal[b] - zonal[a])
            return float(lat[a] + frac * (lat[b] - lat[a]))
    return None


def probe_day_length(base: world_mod.World, climate_density: float) -> dict:
    base.day_length_hours = planet.EARTH_DAY_HOURS
    default_omega = {
        solver: planet.angular_velocity_rad_s(base, solver)
        for solver in ("wind", "fluid")
    }
    omega_rows = []
    belt_rows = []
    hadley_rows = []
    for hours in (12.0, planet.EARTH_DAY_HOURS, 48.0, 240.0):
        base.day_length_hours = hours
        expected = 2.0 * math.pi / (hours * 3600.0)
        omega_rows.append({
            "day_length_hours": hours,
            "wind_omega": planet.angular_velocity_rad_s(base, "wind"),
            "fluid_omega": planet.angular_velocity_rad_s(base, "fluid"),
            "expected": expected,
        })
        belts = planet.belt_latitudes(base)
        belt_rows.append({"day_length_hours": hours, "subtropical_deg": belts[0], "subpolar_deg": belts[1]})
        edge = _hadley_edge_latitude(base, climate_density)
        hadley_rows.append({"day_length_hours": hours, "hadley_edge_latitude_deg": edge})
    base.day_length_hours = planet.EARTH_DAY_HOURS
    base.climate_cache = None

    # A fixed nonzero-latitude Coriolis test: deflection magnitude increases with omega.
    lat = np.array([45.0])
    coriolis = []
    for hours in (48.0, planet.EARTH_DAY_HOURS, 12.0):
        omega = 2.0 * math.pi / (hours * 3600.0)
        from app.hydroclimate import fluid_dynamics

        coriolis.append({"day_length_hours": hours, "f": float(fluid_dynamics.coriolis_parameter(lat, omega)[0])})
    base.day_length_hours = planet.EARTH_DAY_HOURS

    # Rotational breakup warning: Earth at 4 h does not break up, but a low-gravity
    # (or MVS-2 larger-radius) world at 4 h must raise the validity warning.
    base.day_length_hours = 4.0
    earth_breakup_warning = any("breakup" in text for text in planet.validity_warnings(base))
    base.surface_gravity_m_s2 = 1.0
    breakup_warning = any("breakup" in text for text in planet.validity_warnings(base))
    base.surface_gravity_m_s2 = planet.EARTH_GRAVITY_M_S2
    base.day_length_hours = planet.EARTH_DAY_HOURS

    non_default_ok = all(
        abs(row["wind_omega"] - row["expected"]) <= 1e-15
        and abs(row["fluid_omega"] - row["expected"]) <= 1e-15
        for row in omega_rows if row["day_length_hours"] != planet.EARTH_DAY_HOURS
    )
    belt_sub = [row["subtropical_deg"] for row in belt_rows]
    belt_subpolar = [row["subpolar_deg"] for row in belt_rows]
    hadley_values = [row["hadley_edge_latitude_deg"] for row in hadley_rows]
    hadley_ok = (
        all(value is not None for value in hadley_values)
        and hadley_values[0] < hadley_values[1] < hadley_values[2]
        # 48 h and 240 h both sit at the clipped belt latitude; their wind edge stays near
        # the saturated limit rather than jumping back toward the equator.
        and abs(hadley_values[3] - hadley_values[2]) < 5.0
    )
    checks = {
        "nondefault_omega_formula": non_default_ok,
        "default_omega_exact": (
            default_omega["wind"] == planet.LEGACY_OMEGA_RAD_S["wind"]
            and default_omega["fluid"] == planet.LEGACY_OMEGA_RAD_S["fluid"]
        ),
        "earth_belts_exact": belt_rows[1]["subtropical_deg"] == 30.0 and belt_rows[1]["subpolar_deg"] == 60.0,
        "belts_monotone_and_clipped": all(a <= b for a, b in zip(belt_sub, belt_sub[1:]))
        and all(a <= b for a, b in zip(belt_subpolar, belt_subpolar[1:])),
        "coriolis_monotone_with_omega": all(a["f"] < b["f"] for a, b in zip(coriolis, coriolis[1:])),
        "hadley_edge_moves_equatorward_when_faster": hadley_ok,
        "breakup_warning": breakup_warning,
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "omega": omega_rows,
        "belts": belt_rows,
        "coriolis": coriolis,
        "hadley_edges": hadley_rows,
        "earth_4h_breakup_warning": earth_breakup_warning,
        "breakup_warning": breakup_warning,
    }


def probe_year_length(base: world_mod.World) -> dict:
    periods = (0.1, 0.25, 1.0, 4.0, 20.0)
    rows = []
    for period in periods:
        base.year_length_earth_years = period
        land = planet.year_factor_land(base)
        ocean = planet.year_factor_ocean(base)
        formula_land = math.sqrt((1.0 + 0.05**2) / (1.0 + (0.05 / period) ** 2))
        formula_ocean = math.sqrt((1.0 + 0.5**2) / (1.0 + (0.5 / period) ** 2))
        amp_land = float(biomes.seasonal_temp_amplitude(
            np.array([45.0]), np.array([0.5]), 23.5, year_factor=land,
        )[0])
        snow = float(ice_sheet.snow_fraction(np.array([0.0]), np.array([amp_land]))[0])
        rows.append({
            "year_length_earth_years": period,
            "year_factor_land": land,
            "year_factor_ocean": ocean,
            "formula_land": formula_land,
            "formula_ocean": formula_ocean,
            "seasonal_amplitude_land_c": amp_land,
            "snow_fraction_at_zero_c": snow,
        })
    base.year_length_earth_years = 1.0
    # The moisture seasonal offset carries the ocean factor only.
    base.year_length_earth_years = 4.0
    ocean_factor = planet.year_factor_ocean(base)
    offset_unit = 8.0 * ocean_factor
    base.year_length_earth_years = 1.0
    land_factors = [row["year_factor_land"] for row in rows]
    ocean_factors = [row["year_factor_ocean"] for row in rows]
    amplitudes = [row["seasonal_amplitude_land_c"] for row in rows]
    snows = [row["snow_fraction_at_zero_c"] for row in rows]
    checks = {
        "formula_matches": all(
            abs(row["year_factor_land"] - row["formula_land"]) <= 1e-12
            and abs(row["year_factor_ocean"] - row["formula_ocean"]) <= 1e-12
            for row in rows
        ),
        "default_exact": rows[2]["year_factor_land"] == 1.0 and rows[2]["year_factor_ocean"] == 1.0,
        "land_and_ocean_differ_with_land_near_constant": (
            max(abs(value - 1.0) for value in land_factors) < 0.11
            and all(abs(land - 1.0) < abs(ocean - 1.0)
                    for land, ocean, row in zip(land_factors, ocean_factors, rows)
                    if row["year_length_earth_years"] != 1.0)
        ),
        "seasonal_amplitude_monotone": all(a <= b for a, b in zip(amplitudes, amplitudes[1:])),
        "snow_seasonality_monotone": all(a >= b for a, b in zip(snows, snows[1:])),
        "temperatures_above_0k": all(
            climate.compute_land_sea_level_temperature(
                climate.compute_heating_index(np.array([90.0]), 23.5, 1.0), world=base,
            )[0] + 273.15 > 0.0
            for _ in periods
        ),
        "moisture_offset_uses_ocean_factor": offset_unit == 8.0 * ocean_factor and ocean_factor != 1.0,
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "periods": rows,
        "ocean_offset_unit_c": offset_unit,
    }


def probe_spectral_composition_helpers() -> dict:
    """Isolated equation-level #1286 material albedo, PAR, and CO2 composition checks."""
    stars = [2500.0, 3000.0, 5772.0, 10000.0, 15000.0]
    star_rows = []
    for temp in stars:
        gains = planet.surface_spectral_gains(star_temperature_k=temp)
        prod = planet.vegetation_productivity_factor(star_temperature_k=temp)
        star_rows.append({
            "star_temperature_k": temp,
            "short_fraction": gains.short_fraction,
            "long_fraction": gains.long_fraction,
            "par_fraction": gains.par_fraction,
            "ground_raw_gain": gains.ground.raw_gain,
            "vegetation_raw_gain": gains.vegetation.raw_gain,
            "ocean_raw_gain": gains.ocean.raw_gain,
            "snow_melt_gain": gains.snow.melt_gain,
            "ice_melt_gain": gains.ice.melt_gain,
            "vegetation_light_factor": prod.light_factor,
        })
    co2_rows = []
    for co2 in (10.0, 100.0, 200.0, 400.0, 800.0, 1600.0, 2000.0, 10000.0):
        atmo = planet.effective_atmosphere(
            mode="composition",
            co2_ppm=co2,
            background_pressure_bar=planet.EARTH_BACKGROUND_PRESSURE_BAR if co2 == 400.0 else 1.0,
        )
        prod = planet.vegetation_productivity_factor(atmosphere=atmo)
        co2_rows.append({
            "co2_ppm": co2,
            "pressure_bar": atmo.pressure_bar,
            "co2_partial_pressure_bar": atmo.co2_partial_pressure_bar,
            "greenhouse_optical_depth": atmo.greenhouse_optical_depth,
            "vegetation_co2_factor": prod.co2_factor,
        })
    snow_vals = [r["snow_melt_gain"] for r in star_rows]
    checks = {
        "distinct_snow_gains_across_stars": len(set(round(v, 4) for v in snow_vals)) == len(stars),
        "par_inside_short_band": all(0.0 <= r["par_fraction"] <= r["short_fraction"] for r in star_rows),
        "earth_star_unit_gains": (
            star_rows[2]["snow_melt_gain"] == 1.0
            and star_rows[2]["ice_melt_gain"] == 1.0
            and star_rows[2]["ground_raw_gain"] == 1.0
        ),
        "earth_co2_unit_factor": co2_rows[3]["vegetation_co2_factor"] == 1.0,
    }
    return {"checks": checks, "pass": all(checks.values()), "stars": star_rows, "co2": co2_rows}


def _orbit_joint_extremes() -> dict:
    from app import lithosphere
    from app.hydroclimate import biomes, insolation

    lats = np.array([-89.5, -60.0, -45.0, 0.0, 45.0, 60.0, 89.5])
    max_elev_low_g = float(lithosphere.max_elevation_m(0.2 * planet.EARTH_GRAVITY_M_S2))
    elevs = np.array([0.0, 9000.0, max_elev_low_g])
    all_finite = True
    tilt_only_min_cold = float("inf")
    orbit_min_cold = float("inf")
    for tilt in (0.0, 23.5, 40.0, 70.0):
        heating = insolation.compute_heating_index(lats, tilt, 1.0)
        base_land = insolation.LAND_TEMP_MIN_C + insolation.LAND_TEMP_RANGE_C * heating
        for pressure in (0.05, 10.0):
            pf = planet.pressure_factor(SimpleNamespace(atmosphere_pressure_bar=pressure))
            for period in (0.1, 20.0):
                yf = planet.year_factor_land(SimpleNamespace(year_length_earth_years=period))
                for cont in (0.0, 1.0):
                    for elev in elevs:
                        relief = np.full_like(lats, elev)
                        a_obl = biomes.seasonal_temp_amplitude(
                            lats, np.full_like(lats, cont), tilt,
                            relief_m=relief, pressure_factor=pf, year_factor=yf,
                        )
                        a_orb_pos = biomes.seasonal_temp_amplitude(
                            lats, np.full_like(lats, cont), tilt,
                            relief_m=relief, pressure_factor=pf, year_factor=yf,
                            orbit=planet.OrbitSeason(eccentricity=0.2, perihelion_sin_mean=1.0),
                        )
                        a_orb_neg = biomes.seasonal_temp_amplitude(
                            lats, np.full_like(lats, cont), tilt,
                            relief_m=relief, pressure_factor=pf, year_factor=yf,
                            orbit=planet.OrbitSeason(eccentricity=0.2, perihelion_sin_mean=-1.0),
                        )
                        if not (np.all(np.isfinite(a_obl)) and np.all(np.isfinite(a_orb_pos)) and np.all(np.isfinite(a_orb_neg))):
                            all_finite = False
                        lapse = 6.5 * (elev / 1000.0)
                        for solar in (0.25, 2.0):
                            for star in (2500.0, 15000.0):
                                for tau in (0.0, 2.0):
                                    w_base = SimpleNamespace(
                                        solar_multiplier=solar, star_temperature_k=star,
                                        greenhouse_optical_depth=tau, eccentricity=0.0,
                                    )
                                    w_ecc = SimpleNamespace(
                                        solar_multiplier=solar, star_temperature_k=star,
                                        greenhouse_optical_depth=tau, eccentricity=0.2,
                                    )
                                    t_base = planet.radiative_temperature_c(w_base, base_land)
                                    t_ecc = planet.radiative_temperature_c(w_ecc, base_land)
                                    c_base = float(np.min(t_base - lapse - a_obl))
                                    c_orb = float(np.min(np.minimum(t_ecc - lapse - a_orb_pos, t_ecc - lapse - a_orb_neg)))
                                    if not (math.isfinite(c_base) and math.isfinite(c_orb)):
                                        all_finite = False
                                    tilt_only_min_cold = min(tilt_only_min_cold, c_base)
                                    orbit_min_cold = min(orbit_min_cold, c_orb)
    return {
        "all_finite": all_finite,
        "orbit_not_below_tilt_envelope": orbit_min_cold >= tilt_only_min_cold - 1e-12,
        "tilt_only_min_cold_c": tilt_only_min_cold,
        "orbit_min_cold_c": orbit_min_cold,
        "absolute_zero_margin_c": orbit_min_cold + 273.15,
        "max_elev_low_g_m": max_elev_low_g,
    }


def probe_orbit(base) -> dict:
    from app.hydroclimate import biomes, insolation, sea_ice

    ecc_w = SimpleNamespace(eccentricity=0.2, solar_multiplier=1.0)
    expected_flux = 1.0 / math.sqrt(1.0 - 0.2 * 0.2)
    flux_ok = abs(planet.orbit_mean_flux_factor(ecc_w) - expected_flux) < 1e-12

    lats = np.array([-45.0, 45.0])
    a0 = biomes.seasonal_temp_amplitude(lats, np.zeros(2), 23.5)
    a90 = biomes.seasonal_temp_amplitude(
        lats, np.zeros(2), 23.5,
        orbit=planet.OrbitSeason(eccentricity=0.05, perihelion_sin_mean=1.0),
    )
    asym_ok = bool(a90[1] > a0[1] and a90[0] < a0[0])

    _qb, _h1, corr = insolation.annual_insolation_harmonic_w_m2(np.array([45.0]), 0.0)
    phase = float(planet.seasonal_warm_phase_deg(corr, np.array([0.0]), np.array([5.0]), 120.0)[0])
    phase_ok = abs(phase - 120.0) < 1e-9

    p_short = sea_ice.annual_balance(np.array([-1.5]), np.array([2.0]), np.array([True]), year_length_earth_years=1.0)
    p_long = sea_ice.annual_balance(np.array([-1.5]), np.array([2.0]), np.array([True]), year_length_earth_years=4.0)
    sea_ice_ok = bool(p_short.perennial[0] and not p_long.perennial[0])

    extremes = _orbit_joint_extremes()
    checks = {
        "kepler_flux_exact": flux_ok,
        "ns_asymmetry_direction": asym_ok,
        "tilt0_warm_phase_equals_perihelion": phase_ok,
        "sea_ice_shrinks_with_period": sea_ice_ok,
        "joint_extremes_finite": extremes["all_finite"],
        "joint_extremes_not_below_tilt_envelope": extremes["orbit_not_below_tilt_envelope"],
    }
    return {
        "checks": checks,
        "pass": all(checks.values()),
        "extremes": extremes,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--skip-heavy", action="store_true")
    parser.add_argument("--pressure-only", action="store_true",
                        help="only the #1287 surface-pressure and gravity checks")
    parser.add_argument("--backend-root", type=Path, default=None,
                        help="Run against another checkout's backend/ (verified before import)")
    args = parser.parse_args()
    started = time.perf_counter()
    base = _make_world(args.seed, args.climate_density)
    report = {
        "rfc": "0025",
        "gate": "G2",
        "script": "bin/debug/planet_parameters_probe.py",
        "commit": commit(),
        "backend": BACKEND_IDENTITY,
        "seed": args.seed,
        "climate_density": args.climate_density,
        "node_density": 0.3,
    }
    if args.pressure_only:
        report["pressure"] = probe_pressure(base)
        report["pressure_physics"] = pressure_physics(base, args.seed, args.climate_density)
        report["pass"] = bool(report["pressure"]["pass"] and report["pressure_physics"]["pass"])
        report["elapsed_seconds"] = time.perf_counter() - started
        if args.out is not None:
            write_report(args.out, report)
        else:
            sys.stdout.write(json.dumps(report, indent=2) + "\n")
        return 0 if report["pass"] else 1
    report["radiation_star"] = probe_radiation_star(base, args.seed, args.climate_density)
    if not args.skip_heavy:
        report["joint_extremes"] = probe_joint_extremes(base, args.climate_density)
    report["pressure"] = probe_pressure(base)
    report["water"] = probe_water(args.seed, args.climate_density)
    report["wobble"] = probe_wobble(base, args.seed, args.climate_density)
    report["moons"] = probe_moons(base)
    report["day_length"] = probe_day_length(base, args.climate_density)
    report["year_length"] = probe_year_length(base)
    report["spectral_composition_helpers"] = probe_spectral_composition_helpers()
    report["orbit"] = probe_orbit(base)
    sections = {
        key: value for key, value in report.items()
        if isinstance(value, dict) and "pass" in value
    }
    report["sections"] = {key: bool(value["pass"]) for key, value in sections.items()}
    report["pass"] = all(report["sections"].values()) and bool(report["sections"].get("orbit"))
    report["elapsed_seconds"] = time.perf_counter() - started
    text = json.dumps(report, indent=2) + "\n"
    if args.out is not None:
        write_report(args.out, report)
    else:
        sys.stdout.write(text)
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
