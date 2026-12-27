#!/usr/bin/env python3
"""Earth parity harness and legacy v5 fixture tool for Issues #1286 and #1287.

Usage (baseline capture using the issue script with a detached baseline backend):
    PYTHONPATH="$BASELINE/backend" "$BASELINE/backend/.venv/bin/python" \
        "$ISSUE_ROOT/bin/debug/planet_earth_parity.py" \
        --backend-root "$BASELINE/backend" \
        --cohort smoke \
        --out "$CAPTURE/earth-baseline.json" \
        --write-legacy-fixtures "$CAPTURE/legacy-v5"

Usage (candidate comparison against baseline):
    PYTHONPATH="$PWD/backend" backend/.venv/bin/python \
        bin/debug/planet_earth_parity.py \
        --backend-root "$PWD/backend" \
        --cohort smoke \
        --baseline "$CAPTURE/earth-baseline.json" \
        --out "analysis/issue1286/earth-parity-m1.json"

Usage (legacy v5 fixture migration check):
    PYTHONPATH="$PWD/backend" backend/.venv/bin/python \
        bin/debug/planet_earth_parity.py \
        --backend-root "$PWD/backend" \
        --check-legacy-fixtures "$CAPTURE/legacy-v5" \
        --out "analysis/issue1286/save-migration-m2.json"
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np

# Required authoritative fields per stage (plan v2 §4 M1.1).
CLIMATE_FIELDS: tuple[str, ...] = (
    "air_temperature_c",
    "land_temperature_c",
    "ocean_temperature_c",
    "humidity_g_kg",
    "precipitation_mm",
    "wind_u",
    "wind_v",
    "current_u",
    "current_v",
    "biome_ids",
)
SOIL_FIELDS: tuple[str, ...] = (
    "soil_depth",
    "soil_organic_content",
    "soil_mineral_content",
)
FROZEN_FIELDS: tuple[str, ...] = (
    "glacier_depth",
    "lake_ice_m",
)
STEP_DIAGNOSTIC_FIELDS: tuple[str, ...] = (
    "meltwater_m3",
    "lake_external_meltwater_m3_per_yr",
    "glacier_meltwater_m3",
    "bare_snowmelt_m3",
    "lake_storage_m3",
    "ice_ledger_residual_m3",
)
# The humidity warm start and the moisture ledger residuals (#1287): a change to the column
# mass or saturation shows up here before it moves any published field.
MOISTURE_STATE_FIELDS: tuple[str, ...] = (
    "seasonal_humidity",
    "atmospheric_residual",
    "interface_residual",
)
BASE_STAGE_FIELDS: tuple[str, ...] = (
    *CLIMATE_FIELDS, *MOISTURE_STATE_FIELDS,
    "elevation", "sea_level_m", "water", *SOIL_FIELDS, *FROZEN_FIELDS,
)
REQUIRED_STAGE_FIELDS: dict[str, tuple[str, ...]] = {
    "generation": (*BASE_STAGE_FIELDS, "meltwater_lifecycle"),
    "step_1myr": (*BASE_STAGE_FIELDS, *STEP_DIAGNOSTIC_FIELDS),
    "step_2myr": (*BASE_STAGE_FIELDS, *STEP_DIAGNOSTIC_FIELDS),
    "reload_step_2myr": (*BASE_STAGE_FIELDS, *STEP_DIAGNOSTIC_FIELDS),
    "display_step_2myr": (*BASE_STAGE_FIELDS, *STEP_DIAGNOSTIC_FIELDS),
}

SMOKE_CONFIG: dict[str, Any] = {
    "seed": 11,
    "num_plates": 6,
    "node_density": 0.5,
    "climate_density": 0.5,
    "fluid_density": 0.5,
    "cratons_first": False,
    "step_1_years": 1_000_000.0,
    "step_2_years": 1_000_000.0,
}


def _configure_backend_path(backend_root: Path) -> Path:
    resolved = backend_root.resolve()
    if not (resolved / "app" / "world.py").is_file():
        raise RuntimeError(f"backend root does not contain app/world.py: {resolved}")
    sys.path[:] = [str(resolved), *[p for p in sys.path if Path(p or ".").resolve() != resolved]]
    return resolved


def assert_import_origin(expected_backend: Path, modules: dict[str, Any]) -> list[str]:
    """Assert imported app modules originate from `expected_backend`; return names only.

    Absolute filesystem paths stay in memory so checked-in reports never leak local paths.
    """
    expected = expected_backend.resolve()
    verified: list[str] = []
    for name, mod in modules.items():
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            raise RuntimeError(f"module {name} has no __file__ attribute")
        actual = Path(mod_file).resolve()
        try:
            rel = actual.relative_to(expected)
        except ValueError as exc:
            raise RuntimeError(
                f"import origin mismatch for {name}: got {actual}, expected under {expected}"
            ) from exc
        verified.append(f"{name}:{rel.as_posix()}")
    return sorted(verified)


def _git_identity(repo_root: Path) -> dict[str, str]:
    commit = ""
    diff_sha = ""
    try:
        commit = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        diff = subprocess.run(
            ["git", "-C", str(repo_root), "diff", "--binary", "HEAD"],
            check=True, capture_output=True,
        ).stdout
        untracked = subprocess.run(
            ["git", "-C", str(repo_root), "ls-files", "--others", "--exclude-standard"],
            check=True, capture_output=True, text=True,
        ).stdout.splitlines()
        h = hashlib.sha256()
        h.update(diff)
        for rel in sorted(untracked):
            h.update(rel.encode("utf-8"))
            p = repo_root / rel
            if p.is_file():
                h.update(p.read_bytes())
        diff_sha = h.hexdigest()
    except Exception:  # noqa: BLE001
        pass
    return {"commit": commit, "dirty_diff_sha256": diff_sha}


def _native_extension_sha256() -> str | None:
    try:
        mod = importlib.import_module("mantle_bloom_rust")
        mod_file = getattr(mod, "__file__", None)
        if mod_file and Path(mod_file).is_file():
            return hashlib.sha256(Path(mod_file).read_bytes()).hexdigest()
    except Exception:  # noqa: BLE001
        return None
    return None


def hash_array(arr: np.ndarray | None, *, allow_none: bool = False) -> dict[str, Any] | None:
    if arr is None:
        if allow_none:
            return None
        raise ValueError("required array field is None")
    contiguous = np.ascontiguousarray(arr)
    return {
        "shape": list(contiguous.shape),
        "dtype": str(contiguous.dtype),
        "sha256": hashlib.sha256(contiguous.tobytes()).hexdigest(),
    }


def _ledger_total(ledger: Any, field: str) -> float | None:
    if ledger is None:
        return None
    val = getattr(ledger, field, None)
    return None if val is None else float(val)


def _snapshot_stage(
    world: Any,
    plates_mod: Any,
    climate_mod: Any,
    *,
    step_completed: bool,
    hydro_capture: dict[str, Any] | None = None,
) -> dict[str, Any]:
    # Non-mutating read for generation worlds whose cache has not been published yet.
    cache = world.climate_cache if world.climate_cache is not None else climate_mod.compute_climate_cached(world)
    data: dict[str, Any] = {}
    for field in CLIMATE_FIELDS:
        val = getattr(cache, field, None)
        data[field] = hash_array(None if val is None else np.asarray(val))
    data.update(_snapshot_moisture_state(cache))
    elev = np.asarray(plates_mod.collect_all_elevation(world.plates))
    n_nodes = int(elev.shape[0])
    data["elevation"] = hash_array(elev)
    data["sea_level_m"] = float(world.sea_level_m).hex()
    data["water"] = float(world.ocean_water_volume_m3).hex()
    data["soil_depth"] = hash_array(np.asarray(plates_mod.collect_all_soil_depth(world.plates)))
    data["soil_organic_content"] = hash_array(np.asarray(plates_mod.collect_all_soil_organic_content(world.plates)))
    data["soil_mineral_content"] = hash_array(np.asarray(plates_mod.collect_all_soil_mineral_content(world.plates)))
    data["glacier_depth"] = hash_array(np.asarray(plates_mod.collect_all_glacier_depth(world.plates)))
    data["lake_ice_m"] = hash_array(np.asarray(plates_mod.collect_all_lake_ice(world.plates)))
    if step_completed:
        if hydro_capture is None:
            raise RuntimeError("completed hydrology step missing hydro_capture")
        for scalar_key in ("meltwater_m3", "glacier_meltwater_m3", "bare_snowmelt_m3", "lake_storage_m3", "ice_ledger_residual_m3"):
            val = hydro_capture.get(scalar_key)
            if val is None or not np.isfinite(val):
                raise RuntimeError(f"completed hydrology step missing/invalid {scalar_key}")
            data[scalar_key] = float(val).hex()
        ext = hydro_capture.get("lake_external_meltwater_m3_per_yr")
        if ext is None:
            raise RuntimeError("completed hydrology step missing lake_external_meltwater_m3_per_yr")
        ext_arr = np.asarray(ext)
        if ext_arr.shape != (n_nodes,):
            raise RuntimeError(
                f"lake_external_meltwater_m3_per_yr shape {ext_arr.shape} != expected ({n_nodes},)"
            )
        data["lake_external_meltwater_m3_per_yr"] = hash_array(ext_arr)
    else:
        data["meltwater_lifecycle"] = "not_yet_stepped"
    return data


def _snapshot_moisture_state(cache: Any) -> dict[str, Any]:
    """Hash the solved moisture history; absent state stays None so the manifest rejects it."""
    history = getattr(cache, "moisture_history", None)
    states = None if history is None else history.seasonal_humidity
    if states is None:
        return dict.fromkeys(MOISTURE_STATE_FIELDS)
    return {
        "seasonal_humidity": hash_array(np.stack(states)),
        "atmospheric_residual": float(history.atmospheric_residual).hex(),
        "interface_residual": float(history.interface_residual).hex(),
    }


def _validate_stage_manifest(stage: str, payload: dict[str, Any]) -> None:
    required = REQUIRED_STAGE_FIELDS[stage]
    missing = [key for key in required if key not in payload or payload[key] is None]
    if missing:
        raise ValueError(f"stage {stage!r} missing or null required fields: {missing}")


def compare_reports(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    """Compare two parity reports strictly across config and every stage field."""
    if baseline.get("config") != candidate.get("config"):
        return {
            "pass": False,
            "reason": "config_mismatch",
            "baseline_config": baseline.get("config"),
            "candidate_config": candidate.get("config"),
        }
    mismatches: list[dict[str, Any]] = []
    for stage in REQUIRED_STAGE_FIELDS:
        if stage not in baseline.get("stages", {}) or stage not in candidate.get("stages", {}):
            mismatches.append({"stage": stage, "field": "<stage>", "reason": "missing_stage"})
            continue
        base_stage = baseline["stages"][stage]
        cand_stage = candidate["stages"][stage]
        _validate_stage_manifest(stage, base_stage)
        _validate_stage_manifest(stage, cand_stage)
        for key in REQUIRED_STAGE_FIELDS[stage]:
            if base_stage[key] != cand_stage[key]:
                mismatches.append({
                    "stage": stage,
                    "field": key,
                    "baseline": base_stage[key],
                    "candidate": cand_stage[key],
                })
    return {
        "pass": not mismatches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
    }


def _solve_sized_climate(world: Any, climate_mod: Any) -> Any:
    from app.hydroclimate.climate_grid import grid_dimensions

    height, width = grid_dimensions(world.climate_density)
    return climate_mod.compute_climate(world, height=height, width=width)


ATMOSPHERE_FIXTURES: dict[str, dict[str, Any]] = {
    "pressure_2bar": {"atmosphere_pressure_bar": 2.0},
    "composition_pressure": {
        "atmosphere_mode": "composition", "co2_ppm": 5000.0, "background_pressure_bar": 1.5,
    },
    "gravity_only": {"surface_gravity_m_s2": 6.0},
}
ATMOSPHERE_AWARE_CONVENTION = 4


def expected_rebuilds(info: dict[str, Any], supported: set[int]) -> int:
    """How many climate rebuilds loading this fixture on this backend should cost.

    Fixtures written before the manifest recorded a source convention came from a
    pre-#1286 backend, so they are treated as convention 1.
    """
    source = int(info.get("source_forcing_convention", 1))
    spectral = info.get("star_temperature_k") is not None and source < 3
    atmosphere = (
        bool(info.get("non_earth_atmosphere"))
        and ATMOSPHERE_AWARE_CONVENTION in supported
        and source < ATMOSPHERE_AWARE_CONVENTION
    )
    return int(spectral or atmosphere)


def _load_counting_rebuilds(data: bytes, persistence: Any, climate_mod: Any) -> tuple[Any, list[bool]]:
    """Load a save, returning the world and each rebuild's `prefer_current_rain`."""
    calls: list[bool] = []
    original = climate_mod.rebuild_climate_cache

    def _counting(world: Any, cache: Any, **kwargs: Any) -> Any:
        calls.append(bool(kwargs.get("prefer_current_rain", False)))
        return original(world, cache, **kwargs)

    climate_mod.rebuild_climate_cache = _counting
    try:
        return persistence.load_world_bytes(data), calls
    finally:
        climate_mod.rebuild_climate_cache = original


def _retained_cache_error(
    info: dict[str, Any], world: Any, want_convention: int,
) -> str | None:
    """Check one load kept a climate cache with the expected forcing snapshot."""
    cache = world.climate_cache
    forcing = None if cache is None else cache.forcing
    if forcing is None:
        return "lost climate forcing snapshot"
    if int(forcing.forcing_convention) != want_convention:
        return f"expected forcing_convention {want_convention}, got {forcing.forcing_convention}"
    if want_convention >= ATMOSPHERE_AWARE_CONVENTION:
        # Fixtures without recorded values were generated at Earth pressure and gravity.
        for field, earth in (("effective_pressure_bar", 1.01325), ("surface_gravity_m_s2", 9.81)):
            want = info.get(field, earth)
            got = getattr(forcing, field, None)
            if got != want:
                return f"expected {field} {want!r}, got {got!r}"
    return None


def _rebuild_errors(
    info: dict[str, Any], data: bytes, persistence: Any, climate_mod: Any,
) -> tuple[dict[str, Any], str | None]:
    """Check a retained cache migrates as often as expected, then never again."""
    reloaded, calls = _load_counting_rebuilds(data, persistence, climate_mod)
    second, again = _load_counting_rebuilds(
        persistence.save_world_bytes(reloaded), persistence, climate_mod,
    )
    counts = {
        "first_load_rebuilds": len(calls),
        "resaved_load_rebuilds": len(again),
        "prefer_current_rain": bool(calls) and all(calls),
    }
    supported = set(persistence._SUPPORTED_FORCING_CONVENTIONS)
    want = expected_rebuilds(info, supported)
    want_convention = max(supported) if want else int(info.get("source_forcing_convention", 1))
    if len(calls) != want or again or (want and not all(calls)):
        return counts, f"unexpected rebuild behavior: {counts}, expected {want}"
    for label, loaded in (("first load", reloaded), ("resaved load", second)):
        error = _retained_cache_error(info, loaded, want_convention)
        if error:
            return counts, f"{label}: {error}"
    return counts, None


def _spectral_gain_error(world: Any) -> str | None:
    from app import planet as planet_mod

    forcing = world.climate_cache.forcing
    gains = planet_mod.surface_spectral_gains(world)
    if float(forcing.resolved_ocean_radiative_factor) == float(forcing.radiative_factor):
        return "migrated 3000 K ocean radiative factor unexpectedly equals legacy global factor"
    if (
        abs(float(forcing.resolved_snow_melt_gain) - gains.snow.melt_gain) > 1e-12
        or abs(float(forcing.resolved_ice_melt_gain) - gains.ice.melt_gain) > 1e-12
    ):
        return (
            f"migrated 3000 K melt gains mismatch: snow={forcing.resolved_snow_melt_gain} vs "
            f"{gains.snow.melt_gain}, ice={forcing.resolved_ice_melt_gain} vs {gains.ice.melt_gain}"
        )
    return None


def _write_legacy_fixtures(
    out_dir: Path,
    cfg: dict[str, Any],
    world_mod: Any,
    climate_mod: Any,
    npz_save: Any,
    persistence: Any,
    planet_mod: Any,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}

    def _gen(**kwargs: Any) -> Any:
        return world_mod.generate_world(
            seed=cfg["seed"],
            num_plates=cfg["num_plates"],
            node_density=cfg["node_density"],
            climate_density=cfg["climate_density"],
            fluid_density=cfg["fluid_density"],
            cratons_first=cfg["cratons_first"],
            **kwargs,
        )

    # 1. Retained current Earth climate (correctly sized grid matching climate_density)
    w_earth = _gen()
    climate_mod.publish_climate(w_earth, _solve_sized_climate(w_earth, climate_mod))
    p_earth = out_dir / "earth_current.mbworld"
    p_earth.write_bytes(npz_save.save_world_v5(w_earth, profile="exact"))
    results["earth_current"] = {
        "path": p_earth.name,
        "sha256": hashlib.sha256(p_earth.read_bytes()).hexdigest(),
        "availability": str(climate_mod.climate_availability(w_earth)),
        "grid_shape": list(w_earth.climate_cache.air_temperature_c.shape),
        "has_forcing": w_earth.climate_cache.forcing is not None,
        "source_forcing_convention": int(w_earth.climate_cache.forcing.forcing_convention),
    }

    # 2. Retained current star_temperature_k=3000 climate with non-None legacy forcing
    w_3000 = _gen(star_temperature_k=3000.0)
    climate_mod.publish_climate(w_3000, _solve_sized_climate(w_3000, climate_mod))
    if w_3000.climate_cache is None or w_3000.climate_cache.forcing is None:
        raise RuntimeError("3000 K fixture did not produce a solved climate with forcing")
    p_3000 = out_dir / "star_3000_current.mbworld"
    p_3000.write_bytes(npz_save.save_world_v5(w_3000, profile="exact"))
    results["star_3000_current"] = {
        "path": p_3000.name,
        "sha256": hashlib.sha256(p_3000.read_bytes()).hexdigest(),
        "availability": str(climate_mod.climate_availability(w_3000)),
        "grid_shape": list(w_3000.climate_cache.air_temperature_c.shape),
        "star_temperature_k": float(w_3000.star_temperature_k),
        "source_forcing_convention": int(w_3000.climate_cache.forcing.forcing_convention),
        "forcing_spectral_gain": float(w_3000.climate_cache.forcing.spectral_gain),
        "forcing_ice_contrast": float(w_3000.climate_cache.forcing.ice_contrast),
        "forcing_radiative_factor": float(w_3000.climate_cache.forcing.radiative_factor),
    }

    # Retained non-Earth atmosphere caches (#1287): manual pressure, composition pressure
    # and gravity alone.
    for name, overrides in ATMOSPHERE_FIXTURES.items():
        w_atmo = _gen(**overrides)
        climate_mod.publish_climate(w_atmo, _solve_sized_climate(w_atmo, climate_mod))
        path = out_dir / f"{name}.mbworld"
        path.write_bytes(npz_save.save_world_v5(w_atmo, profile="exact"))
        results[name] = {
            "path": path.name,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "availability": str(climate_mod.climate_availability(w_atmo)),
            "non_earth_atmosphere": True,
            "effective_pressure_bar": float(planet_mod.effective_atmosphere(w_atmo).pressure_bar),
            "surface_gravity_m_s2": float(planet_mod.gravity_m_s2(w_atmo)),
            "source_forcing_convention": int(w_atmo.climate_cache.forcing.forcing_convention),
        }

    # 3. Pending climate fixture: stepped world with climate flag enabled and cache discarded
    w_pending = _gen()
    world_mod.step_world(w_pending, cfg["step_1_years"])
    w_pending.simulate_climate_biomes = True
    climate_mod.discard_climate(w_pending)
    avail_pending = str(climate_mod.climate_availability(w_pending))
    if avail_pending != "pending":
        raise RuntimeError(f"expected pending availability before save, got {avail_pending!r}")
    p_pending = out_dir / "earth_pending.mbworld"
    p_pending.write_bytes(npz_save.save_world_v5(w_pending, profile="exact"))
    reloaded_p = persistence.load_world_bytes(p_pending.read_bytes())
    if str(climate_mod.climate_availability(reloaded_p)) != "pending":
        raise RuntimeError("earth_pending fixture did not reload as pending")
    results["earth_pending"] = {
        "path": p_pending.name,
        "sha256": hashlib.sha256(p_pending.read_bytes()).hexdigest(),
        "availability": avail_pending,
        "simulate_climate_biomes": bool(w_pending.simulate_climate_biomes),
    }

    # 4. Disabled climate fixture: simulate_climate_biomes=False and cache discarded
    w_disabled = _gen()
    w_disabled.simulate_climate_biomes = False
    climate_mod.discard_climate(w_disabled)
    avail_disabled = str(climate_mod.climate_availability(w_disabled))
    if avail_disabled != "off":
        raise RuntimeError(f"expected off availability before save, got {avail_disabled!r}")
    p_disabled = out_dir / "earth_disabled.mbworld"
    p_disabled.write_bytes(npz_save.save_world_v5(w_disabled, profile="exact"))
    reloaded_d = persistence.load_world_bytes(p_disabled.read_bytes())
    if str(climate_mod.climate_availability(reloaded_d)) != "off":
        raise RuntimeError("earth_disabled fixture did not reload as off")
    results["earth_disabled"] = {
        "path": p_disabled.name,
        "sha256": hashlib.sha256(p_disabled.read_bytes()).hexdigest(),
        "availability": avail_disabled,
        "simulate_climate_biomes": bool(w_disabled.simulate_climate_biomes),
    }

    manifest = {
        "baseline_star_spectrum_3000": {
            "spectral_gain": float(planet_mod.star_spectrum(3000.0).spectral_gain),
            "ice_contrast": float(planet_mod.star_spectrum(3000.0).ice_contrast),
        },
        "fixtures": results,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _check_fixture(
    name: str, info: dict[str, Any], data: bytes, persistence: Any, climate_mod: Any,
) -> tuple[dict[str, Any], list[str]]:
    w = persistence.load_world_bytes(data)
    avail = str(climate_mod.climate_availability(w))
    errors: list[str] = []
    entry: dict[str, Any] = {
        "loaded": True,
        "simulate_climate_biomes": bool(getattr(w, "simulate_climate_biomes", True)),
        "availability": avail,
        "has_cache": w.climate_cache is not None,
    }
    forcing = None if w.climate_cache is None else w.climate_cache.forcing
    if forcing is not None:
        entry["forcing_convention"] = int(getattr(forcing, "forcing_convention", 1))
        entry["spectral_gain"] = float(forcing.spectral_gain)
        entry["ice_contrast"] = float(forcing.ice_contrast)
        entry["radiative_factor"] = float(forcing.radiative_factor)
        if hasattr(forcing, "resolved_ocean_radiative_factor"):
            entry["resolved_ocean_radiative_factor"] = float(forcing.resolved_ocean_radiative_factor)
        if hasattr(forcing, "resolved_ice_melt_gain"):
            entry["resolved_ice_melt_gain"] = float(forcing.resolved_ice_melt_gain)
    # The pending and disabled fixtures are named for their state; all others must load available.
    want_avail = {"earth_pending": "pending", "earth_disabled": "off"}.get(name, "available")
    if avail != want_avail:
        errors.append(f"expected availability {want_avail!r}, got {avail!r}")
    if want_avail != "available":
        if w.climate_cache is not None:
            errors.append(f"{name} unexpectedly published cache on load")
        return entry, errors
    if w.climate_cache is None:
        errors.append(f"{name} lost cache on load")
        return entry, errors
    counts, error = _rebuild_errors(info, data, persistence, climate_mod)
    entry.update(counts)
    if error:
        errors.append(error)
    if name == "star_3000_current" and forcing is not None:
        error = _spectral_gain_error(w)
        if error:
            errors.append(error)
    return entry, errors


def _check_legacy_fixtures(fixture_dir: Path, persistence: Any, climate_mod: Any) -> dict[str, Any]:
    manifest_path = fixture_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"missing fixture manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checks: dict[str, Any] = {}
    all_ok = True
    for name, info in manifest["fixtures"].items():
        data = (fixture_dir / info["path"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            raise RuntimeError(f"fixture {name} does not match its manifest checksum")
        entry, errors = _check_fixture(name, info, data, persistence, climate_mod)
        if errors:
            all_ok = False
            entry["error"] = "; ".join(errors)
        checks[name] = entry
    return {"pass": all_ok, "fixtures": checks}


def _step_capturing_hydrology(world_mod: Any, hydrology_mod: Any, world: Any, years: float) -> dict[str, Any]:
    captured: dict[str, Any] = {}
    orig = hydrology_mod.compute_hydrology

    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        result = orig(*args, **kwargs)
        land = getattr(result, "land_water_ledger", None)
        glacier = getattr(result, "glacier_water_ledger", None)
        lake = getattr(result, "lake_water_ledger", None)
        captured["meltwater_m3"] = _ledger_total(land, "meltwater_m3")
        gm = getattr(result, "glacier_meltwater_ledger", None)
        bsm = getattr(result, "bare_snowmelt_ledger", None)
        captured["glacier_meltwater_m3"] = _ledger_total(gm, "input_m3")
        captured["bare_snowmelt_m3"] = _ledger_total(bsm, "input_m3")
        captured["lake_storage_m3"] = _ledger_total(lake, "storage_change_m3")
        ice_result = getattr(result, "ice", None)
        ice_ledger = None if ice_result is None else getattr(ice_result, "ledger", None)
        if ice_ledger is not None:
            captured["ice_ledger_residual_m3"] = float(ice_ledger.residual_m3)
        elif glacier is not None:
            captured["ice_ledger_residual_m3"] = _ledger_total(glacier, "residual_m3")
        elif land is not None:
            captured["ice_ledger_residual_m3"] = float(land.residual_m3)
        if glacier is not None:
            captured["glacier_water_ledger_residual_m3"] = _ledger_total(glacier, "residual_m3")
        ext = getattr(result, "lake_external_meltwater_m3_per_yr", None)
        if ext is not None:
            captured["lake_external_meltwater_m3_per_yr"] = np.array(ext, copy=True)
        return result

    hydrology_mod.compute_hydrology = _wrapped
    try:
        world_mod.step_world(world, years)
    finally:
        hydrology_mod.compute_hydrology = orig
    return captured


def _run_smoke(
    cfg: dict[str, Any],
    world_mod: Any,
    climate_mod: Any,
    plates_mod: Any,
    hydrology_mod: Any,
    npz_save: Any,
    persistence: Any,
) -> dict[str, dict[str, Any]]:
    stages: dict[str, dict[str, Any]] = {}
    world = world_mod.generate_world(
        seed=cfg["seed"],
        num_plates=cfg["num_plates"],
        node_density=cfg["node_density"],
        climate_density=cfg["climate_density"],
        fluid_density=cfg["fluid_density"],
        cratons_first=cfg["cratons_first"],
    )
    # Non-mutating generation snapshot: leaves world.climate_cache untouched before step 1.
    stages["generation"] = _snapshot_stage(world, plates_mod, climate_mod, step_completed=False)

    cap1 = _step_capturing_hydrology(world_mod, hydrology_mod, world, cfg["step_1_years"])
    stages["step_1myr"] = _snapshot_stage(world, plates_mod, climate_mod, step_completed=True, hydro_capture=cap1)

    # Branch from the exact same 1 Myr state: save both reload copies before stepping original.
    saved_step1 = npz_save.save_world_v5(world, profile="exact")

    # 1. Uninterrupted in-memory continuation
    cap_mem = _step_capturing_hydrology(world_mod, hydrology_mod, world, cfg["step_2_years"])
    stages["step_2myr"] = _snapshot_stage(world, plates_mod, climate_mod, step_completed=True, hydro_capture=cap_mem)

    # 2. Reloaded continuation without display read
    reloaded = persistence.load_world_bytes(saved_step1)
    cap_rel = _step_capturing_hydrology(world_mod, hydrology_mod, reloaded, cfg["step_2_years"])
    stages["reload_step_2myr"] = _snapshot_stage(reloaded, plates_mod, climate_mod, step_completed=True, hydro_capture=cap_rel)

    # 3. Reloaded continuation with real display reader call
    reloaded_disp = persistence.load_world_bytes(saved_step1)
    _ = climate_mod.compute_climate_cached(reloaded_disp)
    cap_disp = _step_capturing_hydrology(world_mod, hydrology_mod, reloaded_disp, cfg["step_2_years"])
    stages["display_step_2myr"] = _snapshot_stage(reloaded_disp, plates_mod, climate_mod, step_completed=True, hydro_capture=cap_disp)

    return stages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Earth parity & legacy v5 fixture tool (#1286, #1287)")
    parser.add_argument("--backend-root", type=Path, required=True, help="Path to target repo backend/ directory")
    parser.add_argument("--cohort", choices=("smoke",), default="smoke")
    parser.add_argument("--baseline", type=Path, default=None, help="Baseline JSON report to compare against")
    parser.add_argument("--out", type=Path, required=True, help="Output JSON report path")
    parser.add_argument("--write-legacy-fixtures", type=Path, default=None)
    parser.add_argument("--check-legacy-fixtures", type=Path, default=None)
    args = parser.parse_args(argv)

    backend_root = _configure_backend_path(args.backend_root)
    from app import npz_save, persistence, planet, plates as plates_mod, world as world_mod
    from app.hydroclimate import climate as climate_mod, hydrology as hydrology_mod

    verified_modules = assert_import_origin(
        backend_root,
        {
            "app.world": world_mod,
            "app.planet": planet,
            "app.plates": plates_mod,
            "app.npz_save": npz_save,
            "app.persistence": persistence,
            "app.hydroclimate.climate": climate_mod,
            "app.hydroclimate.hydrology": hydrology_mod,
        },
    )

    repo_root = backend_root.parent
    harness_root = Path(__file__).resolve().parents[2]
    report: dict[str, Any] = {
        "issue": 1287,
        "backend_identity": _git_identity(repo_root),
        "harness_identity": _git_identity(harness_root),
        "native_extension_sha256": _native_extension_sha256(),
        "verified_modules": verified_modules,
        "config": dict(SMOKE_CONFIG),
    }

    if args.check_legacy_fixtures is not None:
        migration = _check_legacy_fixtures(args.check_legacy_fixtures, persistence, climate_mod)
        report["migration"] = migration
        report["pass"] = migration["pass"]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return 0 if report["pass"] else 1

    if args.write_legacy_fixtures is not None:
        report["legacy_fixtures"] = _write_legacy_fixtures(
            args.write_legacy_fixtures, SMOKE_CONFIG, world_mod, climate_mod, npz_save, persistence, planet
        )

    stages = _run_smoke(SMOKE_CONFIG, world_mod, climate_mod, plates_mod, hydrology_mod, npz_save, persistence)
    for stage, payload in stages.items():
        _validate_stage_manifest(stage, payload)
    report["stages"] = stages

    # Verify in-run continuation consistency (in-memory vs reload vs display-read)
    internal_cont_ok = (
        stages["step_2myr"] == stages["reload_step_2myr"] == stages["display_step_2myr"]
    )
    report["internal_continuation_identical"] = internal_cont_ok

    if args.baseline is not None:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        comparison = compare_reports(baseline, report)
        report["comparison"] = comparison
        report["pass"] = bool(comparison["pass"]) and internal_cont_ok
    else:
        report["pass"] = internal_cont_ok

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
