#!/usr/bin/env python3
"""Coupled evidence for the tidal-mixing operator in real climate solves (#1288).

- Production climate at several tidal indices: SST change over ocean, currents unchanged.
- The same captured ocean inputs spun for 180/360/720 days: the response persists and grows
  with mixing; weak tides leave it identical; a different shelf threshold barely moves it.
- The whole climate solve patched to the same durations.
- Cold-star (solar 0.5, 0.7) and glacial-maximum worlds: tides never warm the ocean by more than
  0.05 K over all ocean.
- Moon-only timing of the whole climate solve: T=32 and T=256 within 1.15x of T=1.

Exit status is 1 if any check fails.
"""
from __future__ import annotations

import argparse
import dataclasses
import statistics
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planet_gate_lib import commit, write_report  # noqa: E402
from app import planet  # noqa: E402
from app.hydroclimate import climate, ocean  # noqa: E402
from app.hydroclimate.climate_grid import grid_dimensions  # noqa: E402
from planet_parameters_probe import _make_world  # noqa: E402

MOONS = {  # tidal index -> (moon_count, size, distance_km)
    0.0: (0, 1.0, 384_400.0), 0.125: (1, 1.0, 768_800.0), 1.0: (1, 1.0, 384_400.0),
    2.0: (2, 1.0, 384_400.0),
    8.0: (1, 1.0, 192_200.0), 32.0: (4, 2.0, 384_400.0), 256.0: (4, 2.0, 192_200.0),
}


def _solve(world, climate_density: float, index: float, moisture: bool = True):
    world.moon_count, world.moon_size_earth_moons, world.moon_distance_km = MOONS[index]
    assert abs(planet.tidal_index(world) - index) <= 1e-9 * max(index, 1.0)
    world.climate_cache = None
    return climate.compute_climate(world, *grid_dimensions(climate_density), skip_moisture=not moisture)


def _ocean_mean(fields, values) -> float:
    weights = np.cos(np.radians(fields.lat_deg))[:, None] * fields.is_ocean
    return float((values * weights).sum() / weights.sum())


GLACIAL = {"ice_age_period_years": 100_000.0}  # half a period elapsed is the glacial maximum


def production_arms(seed: int, climate_density: float, name: str, solar: float, glacial: bool) -> dict:
    world = _make_world(seed, climate_density, solar_multiplier=solar)
    if glacial:
        world.ice_age_period_years = GLACIAL["ice_age_period_years"]
        world.elapsed_years = world.ice_age_period_years / 2
        assert climate.ice_age_cooling_c(world) > 0.0
    base = _solve(world, climate_density, 1.0)
    rows, checks = {}, {}
    for index in MOONS:
        fields = _solve(world, climate_density, index)
        change = _ocean_mean(fields, fields.ocean_temperature_c - base.ocean_temperature_c)
        label = f"T={index:g}"
        rows[label] = {
            "ocean_sst_change_k": change,
            "precipitation_mean_mm": float(np.mean(fields.precipitation_mm)),
            "biome_cells_changed": int(np.count_nonzero(fields.biome_ids != base.biome_ids)),
        }
        same = np.array_equal(fields.current_u, base.current_u) and np.array_equal(fields.current_v, base.current_v)
        checks[f"{label}_currents_unchanged"] = bool(same)
        checks[f"{label}_finite"] = all(bool(np.all(np.isfinite(values))) for values in (
            fields.ocean_temperature_c, fields.humidity_g_kg, fields.precipitation_mm))
        checks[f"{label}_nonnegative_moisture"] = bool(
            np.min(fields.humidity_g_kg) >= 0.0 and np.min(fields.precipitation_mm) >= 0.0)
        checks[f"{label}_no_warming"] = change <= 0.05
        checks[f"{label}_temperatures_above_absolute_zero"] = above_absolute_zero(fields)
        if name == "earth_sun" and index >= 8.0:
            checks[f"{label}_cools_through_climate"] = change < -0.5
        if index <= 1.0:
            checks[f"{label}_identical_sst"] = bool(np.array_equal(
                fields.ocean_temperature_c, base.ocean_temperature_c))
    return {"seed": seed, "arm": name, "rows": rows, "checks": checks}


def _capture_ocean_inputs(world, climate_density: float):
    captured = {}
    original = ocean.solve_ocean_spinup

    def spy(mesh, wind_e, wind_n, sst_eq, **kwargs):
        captured.update(mesh=mesh, wind=(wind_e, wind_n), sst_eq=sst_eq, kwargs=kwargs)
        return original(mesh, wind_e, wind_n, sst_eq, **kwargs)

    ocean.solve_ocean_spinup = spy
    try:
        _solve(world, climate_density, 1.0, moisture=False)
    finally:
        ocean.solve_ocean_spinup = original
    return captured


def _spin(captured, index: float, days: float, min_depth_m: float = 0.0) -> "ocean.OceanState":
    kappa = planet.TIDAL_MIXING_REFERENCE_DIFFUSIVITY_M2_S * planet.tidal_mixing_factor(index)
    params = dataclasses.replace(ocean.CLIMATE_OCEAN_PARAMS, tidal_diffusivity_m2_s=kappa,
                                 tidal_min_depth_m=min_depth_m)
    kwargs = {**captured["kwargs"], "days": days, "params": params}
    return ocean.solve_ocean_spinup(captured["mesh"], *captured["wind"], captured["sst_eq"], **kwargs)


def same_momentum(state, control) -> bool:
    """Tides move heat only, so under fixed forcing every dynamical field is unchanged."""
    # The surface pair carries the Ekman drift and is what the app displays.
    fields = ("eta_m", "u_n", "u_east", "u_north", "u_surf_east", "u_surf_north", "upwelling_m_s", "divergence_s")
    return all(getattr(control, name) is not None and np.array_equal(getattr(state, name), getattr(control, name))
               for name in fields)


def within_sources(sst: np.ndarray, sources: tuple) -> bool:
    """Every cell finite and inside the range of the temperatures that can reach it (plan v2 roundoff 1e-12 K)."""
    low, high = min(np.min(s) for s in sources), max(np.max(s) for s in sources)
    return bool(np.all(np.isfinite(sst)) and np.min(sst) >= low - 1e-12 and np.max(sst) <= high + 1e-12)


def above_absolute_zero(fields) -> bool:
    """Checked per ocean cell: an average can hide, or even reward, one impossible value."""
    sst = fields.ocean_temperature_c[fields.is_ocean]
    return bool(np.all(np.isfinite(sst)) and np.all(sst > -273.15))


def valid_moisture(fields) -> bool:
    return all(bool(np.all(np.isfinite(v)) and np.min(v) >= 0.0)
               for v in (fields.humidity_g_kg, fields.precipitation_mm))


def eligible_response(states: dict, eligible: np.ndarray, area: np.ndarray) -> dict:
    """Signed cooling C_E and absolute change R_E against T=1 over all eligible water (sweep A)."""
    change = {f"T={t:g}": (states[1.0] - sst)[eligible] for t, sst in states.items()}
    return {name: {key: float(np.average(fn(value), weights=area[eligible])) for key, value in change.items()}
            for name, fn in (("eligible_cooling_k", np.asarray), ("eligible_abs_change_k", np.abs))}


def ordering_checks(cooling: dict) -> dict:
    """Plan v2 sweep A on cooling keyed "T=1", "T=2", ... "T=256", in index order."""
    active = [value for key, value in cooling.items() if key != "T=1"]
    return {
        "every_active_anchor_cools": all(value > 0.0 for value in active),
        "monotonic_in_T": bool(np.all(np.diff(active) >= -1e-4)),
        "T256_separates_from_T2": cooling["T=256"] - cooling["T=2"] >= 0.05,
    }


def timing_checks(samples: dict) -> tuple[dict, dict, dict]:
    """Medians, relative IQRs and checks for interleaved arms keyed by tidal index."""
    medians, spreads = {}, {}
    for index, seconds in samples.items():
        low, _, high = statistics.quantiles(seconds, n=4, method="inclusive")
        medians[f"T={index:g}"] = statistics.median(seconds)
        spreads[f"T={index:g}"] = (high - low) / medians[f"T={index:g}"]
    checks = {f"{key}_within_1_15x": value / medians["T=1"] <= 1.15 for key, value in medians.items()}
    # Plan v2 section 3.4: an arm noisier than this is repeated, not accepted.
    checks.update({f"{key}_quiet": spread <= 0.05 for key, spread in spreads.items()})
    return medians, spreads, checks


def duration_sweep(seed: int, climate_density: float) -> dict:
    captured = _capture_ocean_inputs(_make_world(seed, climate_density), climate_density)
    mesh, sst_eq = captured["mesh"], captured["sst_eq"]
    source = np.minimum(captured["kwargs"]["deep_temp_c"], sst_eq)
    area = mesh.area_m2
    eligible = mesh.depth_m >= 2 * ocean.CLIMATE_OCEAN_PARAMS.mixed_layer_depth_m
    indices = (1.0, 2.0, 4.0, 8.0, 32.0, 127.0, 256.0)  # active anchors, and Earth as control
    table, checks = {}, {}
    initial = captured["kwargs"].get("initial_sst_c")
    sources = (sst_eq, captured["kwargs"]["deep_temp_c"], sst_eq if initial is None else initial)
    for days in (180.0, 360.0, 720.0):
        runs = {index: _spin(captured, index, days) for index in (0.0, 0.125, *indices)}
        states = {index: runs[index].sst_c for index in indices}
        checks[f"{days:g}d_weak_tides_identical_to_earth"] = all(
            np.array_equal(runs[weak].sst_c, states[1.0]) for weak in (0.0, 0.125))
        checks[f"{days:g}d_momentum_identical_at_every_strength"] = all(
            same_momentum(run, runs[1.0]) for run in runs.values())
        checks[f"{days:g}d_every_cell_within_source_bounds"] = all(
            within_sources(run.sst_c, sources) for run in runs.values())
        warm = eligible & (states[1.0] - source >= 2.0)
        cooling = {f"T={t:g}": float(np.average((states[1.0] - sst)[warm], weights=area[warm]))
                   for t, sst in states.items()}
        response = eligible_response(states, eligible, area)
        absolute = response["eligible_abs_change_k"]["T=256"]
        table[f"{days:g}d"] = {"warm_area_fraction": float(area[warm].sum() / area.sum()),
                               "warm_cooling_k": cooling, **response, "eligible_mean_abs_k_T256": absolute}
        checks.update({f"{days:g}d_{name}": ok for name, ok in ordering_checks(cooling).items()})
        checks[f"{days:g}d_eligible_response_in_band"] = 0.05 <= absolute <= 5.0
    checks["response_does_not_fade"] = (
        table["720d"]["eligible_mean_abs_k_T256"] >= 0.8 * table["180d"]["eligible_mean_abs_k_T256"])
    # Shelf sensitivity with the implemented operator: same bathymetry and forcing, only eligibility moves.
    thresholds = (90.0, 120.0, 150.0)
    shelf_sst = {f"{m:g}m": _spin(captured, 256.0, 180.0, m).sst_c for m in thresholds}
    checks["shelf_runs_within_source_bounds"] = all(within_sources(v, sources) for v in shelf_sst.values())
    shelf = {key: float(np.average(value, weights=area)) for key, value in shelf_sst.items()}
    shelf_area = {f"{m:g}m": float(area[mesh.depth_m >= m].sum() / area.sum()) for m in thresholds}
    spread = max(shelf.values()) - min(shelf.values())
    checks["shelf_threshold_changes_the_eligible_area"] = shelf_area["90m"] > shelf_area["150m"]
    checks["shelf_threshold_moves_wet_mean_under_0_1_k"] = 0.0 < spread <= 0.1
    return {"seed": seed, "table": table, "wet_mean_sst_c_T256_by_shelf_threshold": shelf,
            "eligible_wet_area_fraction_by_shelf_threshold": shelf_area, "checks": checks}


def coupled_durations(seed: int, climate_density: float) -> dict:
    """The whole climate solve, moisture included, at longer spin-ups (only the duration is patched)."""
    world = _make_world(seed, climate_density)
    original = ocean.CLIMATE_OCEAN_SPINUP_DAYS
    rows, checks = {}, {}
    try:
        for days in (180.0, 360.0, 720.0):
            ocean.CLIMATE_OCEAN_SPINUP_DAYS = days
            base = _solve(world, climate_density, 1.0)
            strong = _solve(world, climate_density, 256.0)
            change = _ocean_mean(strong, strong.ocean_temperature_c - base.ocean_temperature_c)
            rows[f"{days:g}d"] = {"ocean_sst_change_k": change}
            checks[f"{days:g}d_cools"] = change < -0.5
            checks[f"{days:g}d_temperatures_above_absolute_zero"] = all(map(above_absolute_zero, (base, strong)))
            checks[f"{days:g}d_finite_nonnegative_moisture"] = all(map(valid_moisture, (base, strong)))
    finally:
        ocean.CLIMATE_OCEAN_SPINUP_DAYS = original
    first, _, again = (_solve(world, climate_density, t) for t in (1.0, 256.0, 1.0))
    checks["earth_after_extreme_is_identical"] = all(
        np.array_equal(getattr(first, name), getattr(again, name))
        for name in ("ocean_temperature_c", "current_u", "humidity_g_kg", "precipitation_mm"))
    return {"seed": seed, "rows": rows, "checks": checks}


def moon_only_timing(seed: int, climate_density: float, repetitions: int = 5) -> dict:
    """Whole climate solve with only the moon controls changed, arms interleaved (RFC 0025 §12)."""
    world = _make_world(seed, climate_density)
    indices = (1.0, 32.0, 256.0)
    samples = {index: [] for index in indices}
    for run in range(repetitions + 1):
        for index in indices:
            start = time.perf_counter()
            _solve(world, climate_density, index)
            if run:  # first round warms caches
                samples[index].append(time.perf_counter() - start)
    medians, spreads, checks = timing_checks(samples)
    ratios = {key: value / medians["T=1"] for key, value in medians.items()}
    return {"seed": seed, "climate_density": climate_density, "samples_s": {f"T={t:g}": samples[t] for t in indices},
            "median_s": medians, "relative_iqr": spreads, "over_T1": ratios, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--climate-density", type=float, default=0.5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    report = {
        "issue": 1288,
        "commit": commit(),
        "production": [
            production_arms(args.seed, args.climate_density, name, solar, glacial)
            for name, solar, glacial in (("earth_sun", 1.0, False), ("solar_0.7", 0.7, False),
                                         ("solar_0.5", 0.5, False), ("glacial_maximum", 1.0, True))
        ],
        "durations": duration_sweep(args.seed, args.climate_density),
        "coupled_durations": coupled_durations(args.seed, args.climate_density),
        "timing": [moon_only_timing(args.seed, density) for density in (1.0, 4.0)],
    }
    sections = [*report["production"], report["durations"], report["coupled_durations"], *report["timing"]]
    report["pass"] = all(all(section["checks"].values()) for section in sections)
    if args.out is not None:
        write_report(args.out, report)
    print({"pass": report["pass"], "failed": [k for s in sections for k, ok in s["checks"].items() if not ok]})
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
