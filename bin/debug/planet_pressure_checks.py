"""Surface-pressure and gravity checks for the hydrostatic atmosphere (#1287).

Run through `planet_parameters_probe.py --pressure-only`: an equation matrix over the
supported ranges, coupled climate solves at the hot and cold corners, interleaved-world
repeatability, two stepped wet 10 bar worlds, and a climate timing comparison with Earth.
"""

from __future__ import annotations

import statistics
import time

import numpy as np

from app import planet, world as world_mod
from app.hydroclimate import climate, climate_moisture, lfpm
from app.hydroclimate.climate_grid import grid_dimensions

PRESSURES_BAR = (0.05, 0.5, 1.01325, 2.0, 10.0)
GRAVITIES = (0.2, 1.0, 3.0)  # multiples of Earth's
TEMPERATURES_C = (-260.0, -200.0, -80.0, 0.0, 15.0, 40.0, 80.0, 100.0, 128.4, 150.0, 500.0)
EARTH_FORCING = {
    "solar_multiplier": 1.0,
    "greenhouse_optical_depth": planet.GREENHOUSE_OPTICAL_DEPTH_EARTH,
    "star_temperature_k": planet.EARTH_SOLAR_TEMP_K,
    "atmosphere_pressure_bar": planet.EARTH_ATMOSPHERE_PRESSURE_BAR,
    "surface_gravity_m_s2": planet.EARTH_GRAVITY_M_S2,
}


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
                    and column.max() <= mass * 0.622 * 0.9 / (1.0 - 0.378 * 0.9) * (1.0 + 1e-12)
                ),
            })
    return {"pass": all(row["ok"] for row in rows), "rows": rows}


def _apply(world: world_mod.World, settings: dict) -> None:
    for name, value in {**EARTH_FORCING, **settings}.items():
        setattr(world, name, value)
    world.climate_cache = None


def _solve(world: world_mod.World, climate_density: float) -> tuple[dict, object]:
    captured: dict = {}

    def observer(surface, result):
        water = [season.water for season in result.seasons]
        captured.update(
            wind_force_residual=max(s.max_force_residual for s in surface.wind.seasons),
            wind_speed_p99_m_s=float(max(np.percentile(np.hypot(s.u, s.v), 99) for s in surface.wind.seasons)),
            ledger_residual=max(w.relative_ledger_residual for w in water),
            interface_residual=result.interface_residual,
            parent_residual=result.max_parent_transfer_residual,
            closure_iterations=max(s.closure_iterations for s in result.seasons),
            strict_retries=sum(s.strict_retry for s in result.seasons),
            seed_failures=sum(s.seed_failures for s in result.seasons),
            vapour_max_kg_m2=float(max(w.vapor_kg_m2.max() for w in water)),
            evaporation_max_kg_m2_s=float(max(w.evaporation_kg_m2_s.max() for w in water)),
            nonnegative=all(
                np.isfinite(field).all() and field.min() >= 0.0
                for w in water
                for field in (w.vapor_kg_m2, w.cloud_kg_m2, w.evaporation_kg_m2_s, w.precipitation_kg_m2_s)
            ),
        )

    started = time.perf_counter()
    fields = climate.compute_climate(world, *grid_dimensions(climate_density), on_moisture_solved=observer)
    captured["seconds"] = time.perf_counter() - started
    temperatures = np.concatenate((fields.air_temperature_c.ravel(), fields.ocean_temperature_c.ravel()))
    captured.update(
        temperature_min_c=float(temperatures.min()),
        temperature_max_c=float(temperatures.max()),
        humidity_max_g_kg=float(fields.humidity_g_kg.max()),
        precipitation_mean_mm=float(fields.precipitation_mm.mean()),
        current_max_m_s=float(np.hypot(fields.current_u, fields.current_v).max()),
        boiling_warning=any("boiling" in text for text in planet.validity_warnings(world)),
    )
    captured["ok"] = bool(
        captured["nonnegative"]
        and -273.15 < captured["temperature_min_c"] and captured["temperature_max_c"] <= 526.85
        and captured["wind_force_residual"] < 1e-12
        and captured["ledger_residual"] < 1e-8
        and captured["interface_residual"] < 1e-12 and captured["parent_residual"] < 1e-12
        and np.isfinite(fields.humidity_g_kg).all() and np.isfinite(fields.precipitation_mm).all()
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


def _coupled(base: world_mod.World, climate_density: float) -> dict:
    rows = []
    for name, settings in _corner_cases():
        _apply(base, settings)
        try:
            row, _fields = _solve(base, climate_density)
        except (RuntimeError, ValueError) as error:
            row = {"ok": False, "error": f"{type(error).__name__}: {error}"}
        rows.append({"case": name, **row})
    _apply(base, {})
    return {"pass": all(row["ok"] for row in rows), "cases": rows}


def _interleaved(base: world_mod.World, climate_density: float) -> dict:
    solved = []
    for pressure in (1.01325, 0.05, 10.0, 1.01325):
        _apply(base, {"atmosphere_pressure_bar": pressure})
        solved.append(_solve(base, climate_density)[1])
    _apply(base, {})
    identical = all(
        np.array_equal(getattr(solved[0], name), getattr(solved[-1], name))
        for name in ("humidity_g_kg", "precipitation_mm", "wind_u", "wind_v")
    )
    return {"pass": identical, "earth_repeats_exactly_after_thin_and_thick": identical}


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
        for _ in range(2):
            world_mod.step_world(world, 1_000_000.0)
        cache = world.climate_cache
        rows.append({
            "case": name,
            "seconds_for_two_1myr_steps": time.perf_counter() - started,
            "ok": bool(cache is not None and all(
                np.isfinite(getattr(cache, field)).all()
                for field in ("air_temperature_c", "ocean_temperature_c", "humidity_g_kg",
                              "precipitation_mm", "current_u", "current_v")
            )),
        })
    return {"pass": all(row["ok"] for row in rows), "cases": rows}


def _timing(base: world_mod.World, climate_density: float, repetitions: int = 5) -> dict:
    measured = {}
    heavy = {"atmosphere_pressure_bar": 10.0, "surface_gravity_m_s2": 0.2 * planet.EARTH_GRAVITY_M_S2}
    for name, settings in (("earth", {}), ("10bar_0.2g", heavy)):
        seconds = []
        for _ in range(repetitions):
            _apply(base, settings)
            seconds.append(_solve(base, climate_density)[0]["seconds"])
        quartiles = statistics.quantiles(seconds, n=4)
        measured[name] = {"median_s": statistics.median(seconds), "iqr_s": quartiles[2] - quartiles[0]}
    _apply(base, {})
    ratio = measured["10bar_0.2g"]["median_s"] / measured["earth"]["median_s"]
    # A screen, not the parent RFC's runtime gate: reported, never failed on.
    return {"pass": True, **measured, "ratio": ratio, "over_1_15": ratio > 1.15}


def pressure_physics(base: world_mod.World, seed: int, climate_density: float) -> dict:
    sections = {
        "equations": _equation_matrix(),
        "coupled": _coupled(base, climate_density),
        "interleaved": _interleaved(base, climate_density),
        "stepped": _stepped(seed, climate_density),
        "timing": _timing(base, climate_density),
    }
    return {"pass": all(section["pass"] for section in sections.values()), **sections}
