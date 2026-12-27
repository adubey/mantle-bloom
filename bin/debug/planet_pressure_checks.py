"""Surface-pressure and gravity checks for the hydrostatic atmosphere (#1287).

Run through `planet_parameters_probe.py --pressure-only`: an equation matrix over the
supported ranges, coupled climate solves at the hot and cold corners, interleaved-world
repeatability, stepped Earth and 10 bar worlds, and a climate timing comparison with Earth.

The stepped section also runs on its own, against any checkout's `app` package, for a
before/after comparison:

    PYTHONPATH=<tree>/backend <tree>/backend/.venv/bin/python bin/debug/planet_pressure_checks.py \\
        --seed 11 --climate-density 2 --out stepped.json
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
import time
from pathlib import Path

import numpy as np

from app import planet, world as world_mod
from app.hydroclimate import _climate_rust, climate, climate_moisture, climate_wind, lfpm
from app.hydroclimate.climate_grid import grid_dimensions

PRESSURES_BAR = (0.05, 0.5, 1.01325, 2.0, 10.0)
GRAVITIES = (0.2, 1.0, 3.0)  # multiples of Earth's
TEMPERATURES_C = (-260.0, -200.0, -80.0, 0.0, 15.0, 40.0, 80.0, 100.0, 128.4, 150.0, 500.0)
EARTH_FORCING = {
    "solar_multiplier": 1.0,
    "greenhouse_optical_depth": planet.GREENHOUSE_OPTICAL_DEPTH_EARTH,
    "star_temperature_k": planet.EARTH_SOLAR_TEMP_K,
    "atmosphere_pressure_bar": planet.EARTH_ATMOSPHERE_PRESSURE_BAR,
    "surface_gravity_m_s2": getattr(planet, "EARTH_GRAVITY_M_S2", 9.81),
    "atmosphere_mode": "manual",
}
# Saturated specific humidity over its own vapour pressure cap of 0.9 p.
SATURATION_CEILING = 0.622 * 0.9 / (1.0 - 0.378 * 0.9)
# 15 °C at 1 g: saturation specific humidity (g/kg) and column (kg/m²), RFC 0025 §2.
ANCHORS = {0.05: (242.992, 58.417), 1.01325: (10.515, 51.226), 2.0: (5.310, 51.065), 10.0: (1.059, 50.934)}


def sea_level_max_c(world: world_mod.World) -> float:
    """The warmest sea-level temperature the forcing can produce, for the boiling warning."""
    tilt = planet.effective_axial_tilt_deg(world)
    heating = float(climate.compute_heating_index(np.array([0.0]), tilt, 1.0)[0])
    land = climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating
    ocean = climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * heating
    gains = planet.surface_spectral_gains(world)
    return float(max(
        planet.radiative_temperature_c(world, land, gains.ground.raw_gain),
        planet.radiative_temperature_c(world, land, gains.vegetation.raw_gain),
        planet.radiative_temperature_c(world, ocean, gains.ocean.raw_gain),
    ))


def _area_mean(values: np.ndarray, lat_deg: np.ndarray) -> float:
    weights = np.cos(np.radians(lat_deg))
    return float((values.mean(axis=1) * weights).sum() / weights.sum())


def _equation_matrix() -> dict:
    hmix = climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m
    temps = np.array(TEMPERATURES_C)
    rows = []
    for pressure in PRESSURES_BAR:
        for scale in GRAVITIES:
            atmosphere = planet.hydrostatic_atmosphere(pressure, scale * planet.EARTH_GRAVITY_M_S2)
            mass = atmosphere.active_mass_kg_m2(hmix)
            column = lfpm.saturation_column(temps, hmix, atmosphere=atmosphere)
            rows.append({
                "pressure_bar": pressure,
                "gravity_earths": scale,
                "density_kg_m3": atmosphere.density_kg_m3,
                "active_mass_kg_m2": mass,
                "total_mass_kg_m2": atmosphere.pressure_pa / atmosphere.gravity_m_s2,
                "saturated_column_max_kg_m2": float(column.max()),
                "ok": bool(
                    0.0 < mass <= atmosphere.pressure_pa / atmosphere.gravity_m_s2
                    and np.isfinite(column).all() and column.min() >= 0.0
                    and np.all(np.diff(column) >= 0.0)
                    and column.max() <= mass * SATURATION_CEILING * (1.0 + 1e-12)
                ),
            })
    references = _reference_checks(hmix)
    return {
        "pass": all(row["ok"] for row in rows) and all(references.values()),
        "references": references,
        "rows": rows,
    }


def _reference_checks(hmix: float) -> dict:
    """Fixed values and ratios that a solver ignoring pressure or gravity would miss."""
    g = planet.EARTH_GRAVITY_M_S2
    earth = planet.hydrostatic_atmosphere(1.01325, g)
    anchors = []
    for pressure, (humidity, column) in ANCHORS.items():
        atmosphere = planet.hydrostatic_atmosphere(pressure, g)
        solved = lfpm.saturation_column(15.0, hmix, atmosphere=atmosphere)
        anchors.append(
            abs(solved - column) < 5e-4
            and abs(1000.0 * solved / atmosphere.active_mass_kg_m2(hmix) - humidity) < 5e-4
        )
    z = np.linspace(-1.0, 1.0, 101)
    anomaly = np.cos(3.0 * z)

    def field(atmosphere, gradient):
        return climate_wind._zonal_surface_pressure(z, 0.3, gradient, 70.0, atmosphere=atmosphere)

    base, flat = field(earth, anomaly), field(earth, np.zeros_like(z))
    thick = field(planet.hydrostatic_atmosphere(10.0, g), anomaly)
    heavy = field(planet.hydrostatic_atmosphere(1.01325, 2.0 * g), anomaly)
    ten = planet.hydrostatic_atmosphere(10.0, g)
    return {
        "cap_starts_at_its_crossing": all(_cap_crossing(pressure, hmix) for pressure in PRESSURES_BAR),
        "native_wind_follows_gradient_over_density": _native_wind_response(),
        "saturation_anchors": all(anchors),
        "earth_density_and_column": bool(
            earth.density_kg_m3 == 1.2 and abs(earth.active_mass_kg_m2(hmix) - 1.2 * hmix) < 1e-9
        ),
        "density_follows_pressure": bool(abs(ten.density_kg_m3 - 1.2 * 1e6 / 101325.0) < 1e-9),
        "barometric_scale_height": bool(
            abs(ten.pressure_at_pa(ten.scale_height_m) - ten.pressure_pa / np.e) < 1e-6
        ),
        "earth_neighbours_continuous": all(
            abs(lfpm.saturation_column(150.0, hmix, atmosphere=planet.HydrostaticAtmosphere(p, g))
                / lfpm.saturation_column(150.0, hmix) - 1.0) < 3e-5
            for p in (101324.0, 101326.0)
        ),
        "cap_is_90_percent_of_pressure": bool(abs(
            lfpm.saturation_column(500.0, hmix, atmosphere=ten) / ten.active_mass_kg_m2(hmix)
            - 0.622 * 0.9 / (1.0 - 0.378 * 0.9)
        ) < 1e-12),
        "pressure_scales_the_wind_field": bool(np.allclose(thick, base * (1e6 / 101325.0), rtol=1e-12)),
        "gravity_scales_the_thermal_term": bool(np.allclose(heavy - flat, 2.0 * (base - flat), rtol=1e-9)),
    }


def _cap_crossing(pressure_bar: float, hmix: float) -> bool:
    """Magnus below the temperature where `e_s = 0.9 p`, the plateau above it."""
    atmosphere = planet.hydrostatic_atmosphere(pressure_bar, planet.EARTH_GRAVITY_M_S2)
    p = atmosphere.pressure_pa
    log_ratio = np.log(0.9 * p / 610.94)
    crossing = 243.04 * log_ratio / (17.625 - log_ratio)
    mass = atmosphere.active_mass_kg_m2(hmix)

    def column(temp_c):
        return lfpm.saturation_column(temp_c, hmix, atmosphere=atmosphere)

    vapour = 610.94 * np.exp(17.625 * (crossing - 0.1) / (crossing - 0.1 + 243.04))
    below = mass * 0.622 * vapour / (p - 0.378 * vapour)
    plateau = mass * SATURATION_CEILING
    return bool(
        abs(column(crossing - 0.1) / below - 1.0) < 1e-12 and below < plateau * (1.0 - 1e-4)
        and abs(column(crossing + 0.1) / plateau - 1.0) < 1e-12
    )


def _native_wind_response() -> bool:
    """Solve through the native binding with flat terrain and no quadratic drag."""
    geom = climate_wind.build_wind_geometry(8, (18, 36))
    n = geom.grid.npix
    flat, zero, one = np.zeros(n), np.zeros(n), np.ones(n)
    pressure = 101300.0 + 500.0 * geom.grid.world_xyz[:, 2][None, :]

    def solve(gradient_scale, density):
        u, v, _, _ = _climate_rust.solve_seasonal_winds(
            0, pressure * gradient_scale, geom.grid.world_xyz[:, 2], zero, one, zero, zero,
            flat, flat, geom.grid.neighbours, geom.grid.neighbour_valid,
            geom.grid.neighbour_dx_m, geom.grid.neighbour_dy_m, geom.grid.gradient_inv,
            7.2921e-5, density, True,
        )
        return np.stack((u, v))

    base = solve(1.0, 1.2)
    return bool(
        np.abs(base).max() > 0.0
        and np.allclose(solve(1.0, 2.4), 0.5 * base, rtol=1e-6, atol=1e-9)
        and np.allclose(solve(2.0, 2.4), base, rtol=1e-6, atol=1e-9)
    )


def _apply(world: world_mod.World, settings: dict) -> None:
    for name, value in {**EARTH_FORCING, **settings}.items():
        setattr(world, name, value)
    world.climate_cache = None


def solve_passes(row: dict) -> bool:
    """Whether one coupled solve's recorded measurements are within the RFC's limits."""
    dry = row["solved_vapour_mean_kg_m2"] < 1e-6
    return bool(
        row["nonnegative"] and row["wind_finite"]
        and -273.15 < row["temperature_min_c"] and row["temperature_max_c"] <= 526.85
        and row["wind_force_residual"] < 1e-12
        and row["linear_residual"] <= 1e-8 and row["closure_iterations"] <= 200
        and row["ledger_residual"] < 1e-8
        and row["interface_residual"] < 1e-12 and row["parent_residual"] < 1e-12
        and row["strict_retries"] == 0 and row["seed_failures"] == 0
        and row["boiling_warning"] == row["boiling_expected"]
        and row["saturation_used_world_atmosphere"] and row["saturation_depth_is_production"]
        and row["saturation_within_ceiling"]
        and (dry or abs(row["humidity_column_ratio"] - 1.0) < 0.02)
    )


def _solve(world: world_mod.World, climate_density: float) -> tuple[dict, object]:
    captured: dict = {}
    hmix = climate_moisture.DEFAULT_MOISTURE_PARAMS.hmix_m
    atmosphere = planet.world_atmosphere(world)
    saturation_atmospheres: list = []
    depths: set = set()
    column_maxima: list = []
    real_saturation = lfpm.saturation_column

    def recording_saturation(temp_c, mixing_depth_m=2000.0, *, atmosphere=None):
        column = real_saturation(temp_c, mixing_depth_m, atmosphere=atmosphere)
        saturation_atmospheres.append(atmosphere)
        depths.add(mixing_depth_m)
        column_maxima.append(float(np.max(column)))
        return column

    def observer(surface, result):
        water = [season.water for season in result.seasons]
        captured.update(
            solved_vapour_mean_kg_m2=float(np.mean([w.vapor_kg_m2.mean() for w in water])),
            linear_residual=max(s.relative_linear_residual for s in result.seasons),
            wind_finite=all(np.isfinite(s.u).all() and np.isfinite(s.v).all() for s in surface.wind.seasons),
            wind_force_residual=max(s.max_force_residual for s in surface.wind.seasons),
            wind_speed_p99_m_s=float(max(np.percentile(np.hypot(s.u, s.v), 99) for s in surface.wind.seasons)),
            ledger_residual=max(w.relative_ledger_residual for w in water),
            interface_residual=result.interface_residual,
            parent_residual=result.max_parent_transfer_residual,
            closure_iterations=max(s.closure_iterations for s in result.seasons),
            strict_retries=sum(s.strict_retry for s in result.seasons),
            seed_failures=sum(s.seed_failures for s in result.seasons),
            vapour_max_kg_m2=float(max(w.vapor_kg_m2.max() for w in water)),
            cloud_max_kg_m2=float(max(w.cloud_kg_m2.max() for w in water)),
            evaporation_max_kg_m2_s=float(max(w.evaporation_kg_m2_s.max() for w in water)),
            nonnegative=all(
                np.isfinite(field).all() and field.min() >= 0.0
                for w in water
                for field in (w.vapor_kg_m2, w.cloud_kg_m2, w.evaporation_kg_m2_s, w.precipitation_kg_m2_s)
            ),
        )

    started = time.perf_counter()
    lfpm.saturation_column = recording_saturation
    try:
        fields = climate.compute_climate(
            world, *grid_dimensions(climate_density), on_moisture_solved=observer,
        )
    finally:
        lfpm.saturation_column = real_saturation
    captured["seconds"] = time.perf_counter() - started
    temperatures = np.concatenate((fields.air_temperature_c.ravel(), fields.ocean_temperature_c.ravel()))
    captured.update(
        temperature_min_c=float(temperatures.min()),
        temperature_max_c=float(temperatures.max()),
        # Sea-surface extrema over wet cells only; `None` on a world with no ocean.
        sst_min_c=float(fields.ocean_temperature_c[fields.is_ocean].min()) if fields.is_ocean.any() else None,
        sst_max_c=float(fields.ocean_temperature_c[fields.is_ocean].max()) if fields.is_ocean.any() else None,
        humidity_max_g_kg=float(fields.humidity_g_kg.max()),
        precipitation_mean_mm=_area_mean(fields.precipitation_mm, fields.lat_deg),
        current_max_m_s=float(np.hypot(fields.current_u, fields.current_v).max()),
        boiling_warning=any("boiling point" in text for text in planet.validity_warnings(world)),
        boiling_expected=bool(
            sea_level_max_c(world)
            > planet.boiling_point_c(planet.effective_atmosphere(world).pressure_bar)
        ),
        # The mapped humidity, read back as a column over this atmosphere's air mass.
        humidity_column_ratio=_area_mean(fields.humidity_g_kg, fields.lat_deg)
        * atmosphere.active_mass_kg_m2(hmix) / 1000.0
        / max(captured["solved_vapour_mean_kg_m2"], 1e-30),
        saturation_used_world_atmosphere=bool(saturation_atmospheres) and all(
            atmosphere.is_earth if used is None else used == atmosphere
            for used in saturation_atmospheres
        ),
    )
    mass = atmosphere.active_mass_kg_m2(hmix)
    captured.update(
        saturation_column_max_kg_m2=max(column_maxima, default=0.0),
        saturation_depth_is_production=depths == {hmix},
        saturation_within_ceiling=max(column_maxima, default=0.0) <= mass * SATURATION_CEILING * (1.0 + 1e-12),
    )
    captured["ok"] = bool(
        solve_passes(captured)
        and np.isfinite(fields.humidity_g_kg).all() and np.isfinite(fields.precipitation_mm).all()
        and np.isfinite(fields.wind_u).all() and np.isfinite(fields.wind_v).all()
        and fields.humidity_g_kg.min() >= 0.0 and fields.precipitation_mm.min() >= 0.0
        and np.isfinite(fields.current_u).all() and np.isfinite(fields.current_v).all()
    )
    return captured, fields


def _corner_cases() -> list[tuple[str, dict]]:
    g = planet.EARTH_GRAVITY_M_S2
    cases: list[tuple[str, dict]] = [("earth", {})]
    for pressure in (0.05, 10.0):
        for scale in (0.2, 3.0):
            air = {"atmosphere_pressure_bar": pressure, "surface_gravity_m_s2": scale * g}
            label = f"{pressure:g}bar_{scale:g}g"
            cases.append((f"air_{label}", air))
            for star in (2500.0, 15000.0):
                cases.append((f"hot_{label}_{star:g}K", {
                    **air, "solar_multiplier": 2.0, "greenhouse_optical_depth": 2.0,
                    "star_temperature_k": star,
                }))
            cases.append((f"cold_{label}", {**air, "solar_multiplier": 0.25, "greenhouse_optical_depth": 0.0}))
    return cases


def _coupled_corners(base: world_mod.World, climate_density: float) -> list[dict]:
    rows = []
    for name, settings in _corner_cases():
        _apply(base, settings)
        rows.append(_guarded(name, base, climate_density))
    _apply(base, {})
    return rows


def _dry_cold(seed: int, climate_density: float) -> list[dict]:
    dry = world_mod.generate_world(
        seed=seed, num_plates=6, node_density=0.3, climate_density=climate_density,
        fluid_density=0.3, cratons_first=False, water_inventory_multiplier=0.0,
    )
    rows = []
    for pressure, scale in ((0.05, 0.2), (1.01325, 1.0), (10.0, 3.0)):
        _apply(dry, {
            "atmosphere_pressure_bar": pressure, "surface_gravity_m_s2": scale * planet.EARTH_GRAVITY_M_S2,
            "solar_multiplier": 0.25, "greenhouse_optical_depth": 0.0,
        })
        rows.append(_guarded(f"dry_cold_{pressure:g}bar_{scale:g}g", dry, climate_density))
    return rows


def _composition(base: world_mod.World, climate_density: float) -> list[dict]:
    """A composition world must solve like a manual one at its effective pressure and depth."""
    _apply(base, {
        "atmosphere_mode": "composition", "co2_ppm": 5000.0, "background_pressure_bar": 1.99,
        "atmosphere_pressure_bar": 0.2,
    })
    effective = planet.effective_atmosphere(base)
    composed, composed_fields = _guarded_with_fields("composition_5000ppm", base, climate_density)
    _apply(base, {
        "atmosphere_pressure_bar": effective.pressure_bar,
        "greenhouse_optical_depth": effective.greenhouse_optical_depth,
    })
    manual, manual_fields = _guarded_with_fields("manual_equivalent", base, climate_density)
    matches = composed["ok"] and manual["ok"] and all(
        np.allclose(getattr(composed_fields, name), getattr(manual_fields, name), rtol=1e-9, atol=1e-9)
        for name in ("humidity_g_kg", "precipitation_mm", "wind_u", "wind_v")
    )
    composed.update(matches_manual_effective_values=bool(matches), ok=bool(matches))
    _apply(base, {"co2_ppm": planet.EARTH_CO2_PPM,
                  "background_pressure_bar": planet.EARTH_BACKGROUND_PRESSURE_BAR})
    return [composed]


def _guarded_with_fields(
    name: str, world: world_mod.World, climate_density: float,
) -> tuple[dict, object]:
    try:
        row, fields = _solve(world, climate_density)
    except (RuntimeError, ValueError, KeyError) as error:
        return {"case": name, "ok": False, "error": f"{type(error).__name__}: {error}"}, None
    return {"case": name, **row}, fields


def _guarded(name: str, world: world_mod.World, climate_density: float) -> dict:
    return _guarded_with_fields(name, world, climate_density)[0]


def _coupled(base: world_mod.World, seed: int, climate_density: float) -> dict:
    rows = (
        _coupled_corners(base, climate_density)
        + _composition(base, climate_density)
        + _dry_cold(seed, climate_density)
    )
    return {"pass": all(row["ok"] for row in rows), "cases": rows}


def _interleaved(base: world_mod.World, climate_density: float) -> dict:
    solves, solved = [], []
    for pressure in (1.01325, 0.05, 10.0, 1.01325):
        _apply(base, {"atmosphere_pressure_bar": pressure})
        row, fields = _guarded_with_fields(f"{pressure:g}bar", base, climate_density)
        solves.append(_outcome(row))
        solved.append(fields)
    _apply(base, {})
    identical = solved[0] is not None and solved[-1] is not None and all(
        np.array_equal(getattr(solved[0], name), getattr(solved[-1], name))
        for name in ("humidity_g_kg", "precipitation_mm", "wind_u", "wind_v")
    )
    return {
        "pass": bool(identical and all(solve["ok"] for solve in solves)),
        "earth_repeats_exactly_after_thin_and_thick": bool(identical),
        "solves": solves,
    }


def _outcome(row: dict) -> dict:
    return {key: row[key] for key in ("case", "ok", "strict_retries", "seed_failures", "error") if key in row}


def published_fields_pass(cache) -> bool:
    """Whether a published climate is finite, nonnegative and within 0 to 800 K."""
    if cache is None or not all(
        np.isfinite(getattr(cache, field)).all()
        for field in ("air_temperature_c", "ocean_temperature_c", "humidity_g_kg",
                      "precipitation_mm", "wind_u", "wind_v", "current_u", "current_v")
    ):
        return False
    return bool(
        cache.humidity_g_kg.min() >= 0.0 and cache.precipitation_mm.min() >= 0.0
        and all(
            -273.15 < field.min() and field.max() <= 526.85
            for field in (cache.air_temperature_c, cache.ocean_temperature_c)
        )
    )


def _recorded_step(world: world_mod.World, dt_years: float) -> list[dict]:
    """Step once, recording every moisture solve the step makes (warm start and lagged rain intact)."""
    solves: list[dict] = []
    real = climate_moisture.compute_seasonal_moisture

    def recording(*args, **kwargs):
        result = real(*args, **kwargs)
        seasons = result.seasons
        water = [s.water for s in seasons]
        solves.append({
            "nonnegative": all(
                np.isfinite(field).all() and field.min() >= 0.0
                for w in water
                for field in (w.vapor_kg_m2, w.cloud_kg_m2, w.evaporation_kg_m2_s, w.precipitation_kg_m2_s)
            ),
            "wind_finite": all(np.isfinite(wind.u).all() and np.isfinite(wind.v).all() for wind in args[0]),
            "ledger_residual": max(s.water.relative_ledger_residual for s in seasons),
            "linear_residual": max(s.relative_linear_residual for s in seasons),
            "closure_iterations": max(s.closure_iterations for s in seasons),
            "interface_residual": result.interface_residual,
            "parent_residual": result.max_parent_transfer_residual,
            "wind_force_residual": max(wind.max_force_residual for wind in args[0]),
            "strict_retries": sum(s.strict_retry for s in seasons),
            "seed_failures": sum(s.seed_failures for s in seasons),
        })
        return result

    climate_moisture.compute_seasonal_moisture = recording
    try:
        world_mod.step_world(world, dt_years)
    finally:
        climate_moisture.compute_seasonal_moisture = real
    # Checked now, before the next step overwrites the cache.
    published = published_fields_pass(world.climate_cache)
    for row in solves:
        row["published_fields_ok"] = published
    return solves


def step_passes(solves: list[dict]) -> bool:
    """Whether a step solved its climate and every solve is within the RFC's limits."""
    return bool(solves) and all(
        row["nonnegative"] and row["wind_finite"] and row["published_fields_ok"]
        and row["ledger_residual"] < 1e-8 and row["linear_residual"] <= 1e-8
        and row["closure_iterations"] <= 200 and row["interface_residual"] < 1e-12
        and row["parent_residual"] < 1e-12 and row["wind_force_residual"] < 1e-12
        and row["strict_retries"] == 0 and row["seed_failures"] == 0
        for row in solves
    )


def _stepped(seed: int, climate_density: float) -> dict:
    rows = []
    for name, overrides in (
        ("earth", {}),
        ("10bar_1g", {"atmosphere_pressure_bar": 10.0}),
        ("10bar_0.2g", {"atmosphere_pressure_bar": 10.0, "surface_gravity_m_s2": 0.2 * planet.EARTH_GRAVITY_M_S2}),
        # The extreme the supported ranges allow: a near-steam atmosphere raining hard.
        ("hot_10bar_1g", {
            "atmosphere_pressure_bar": 10.0, "solar_multiplier": 2.0, "greenhouse_optical_depth": 2.0,
        }),
    ):
        world = world_mod.generate_world(
            seed=seed, num_plates=6, node_density=0.3, climate_density=climate_density,
            fluid_density=0.3, cratons_first=False, **overrides,
        )
        started = time.perf_counter()
        steps = [_recorded_step(world, 1_000_000.0) for _ in range(2)]
        cache = world.climate_cache
        rows.append({
            "case": name,
            "seconds_for_two_1myr_steps": time.perf_counter() - started,
            "precipitation_mean_mm": None if cache is None else _area_mean(cache.precipitation_mm, cache.lat_deg),
            "steps": steps,
            "ok": all(step_passes(step) for step in steps),
        })
    return {"pass": all(row["ok"] for row in rows), "cases": rows}


def _timing(base: world_mod.World, climate_density: float, repetitions: int = 5) -> dict:
    measured = {}
    heavy = {"atmosphere_pressure_bar": 10.0, "surface_gravity_m_s2": 0.2 * planet.EARTH_GRAVITY_M_S2}
    for name, settings in (("earth", {}), ("10bar_0.2g", heavy)):
        seconds, solves = [], []
        for _ in range(repetitions):
            _apply(base, settings)
            row = _guarded(name, base, climate_density)
            solves.append(_outcome(row))
            seconds.append(row.get("seconds", float("nan")))
        quartiles = statistics.quantiles(seconds, n=4)
        measured[name] = {
            "median_s": statistics.median(seconds), "iqr_s": quartiles[2] - quartiles[0], "solves": solves,
        }
    _apply(base, {})
    ratio = measured["10bar_0.2g"]["median_s"] / measured["earth"]["median_s"]
    # The ratio is a screen, not the parent RFC's runtime gate: reported, never failed on.
    solved = all(solve["ok"] for entry in measured.values() for solve in entry["solves"])
    return {"pass": solved, **measured, "ratio": ratio, "over_1_15": ratio > 1.15}


def pressure_physics(base: world_mod.World, seed: int, climate_density: float) -> dict:
    sections = {
        "equations": _equation_matrix(),
        "coupled": _coupled(base, seed, climate_density),
        "interleaved": _interleaved(base, climate_density),
        "stepped": _stepped(seed, climate_density),
        "timing": _timing(base, climate_density),
    }
    return {
        "pass": all(section["pass"] for section in sections.values()),
        "commit": _commit(),
        **sections,
    }


def _commit() -> str:
    """The commit of the checkout whose `app` package is being measured."""
    tree = Path(world_mod.__file__).resolve().parent
    return subprocess.run(
        ["git", "-C", str(tree), "describe", "--always", "--dirty", "--abbrev=10"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="Stepped Earth and 10 bar worlds (#1287).")
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = {
        "commit": _commit(), "seed": args.seed, "climate_density": args.climate_density,
        **_stepped(args.seed, args.climate_density),
    }
    args.out.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
