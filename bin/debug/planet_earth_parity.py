#!/usr/bin/env python3
"""Earth parity harness and legacy v5 fixture tool for Issue #1286.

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
REQUIRED_STAGE_FIELDS: dict[str, tuple[str, ...]] = {
    "generation": (*CLIMATE_FIELDS, "elevation", "sea_level_m", "water", *SOIL_FIELDS, *FROZEN_FIELDS, "meltwater_lifecycle"),
    "step_1myr": (*CLIMATE_FIELDS, "elevation", "sea_level_m", "water", *SOIL_FIELDS, *FROZEN_FIELDS, "meltwater_m3", "lake_external_meltwater_m3_per_yr"),
    "reload_step_2myr": (*CLIMATE_FIELDS, "elevation", "sea_level_m", "water", *SOIL_FIELDS, *FROZEN_FIELDS, "meltwater_m3", "lake_external_meltwater_m3_per_yr"),
    "display_step_2myr": (*CLIMATE_FIELDS, "elevation", "sea_level_m", "water", *SOIL_FIELDS, *FROZEN_FIELDS, "meltwater_m3", "lake_external_meltwater_m3_per_yr"),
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
    # Ensure requested backend is strictly first on sys.path before any app import.
    sys.path[:] = [str(resolved), *[p for p in sys.path if Path(p or ".").resolve() != resolved]]
    return resolved


def assert_import_origin(expected_backend: Path, modules: dict[str, Any]) -> dict[str, str]:
    """Assert that every imported app module originates from `expected_backend`."""
    expected = expected_backend.resolve()
    origins: dict[str, str] = {}
    for name, mod in modules.items():
        mod_file = getattr(mod, "__file__", None)
        if not mod_file:
            raise RuntimeError(f"module {name} has no __file__ attribute")
        actual = Path(mod_file).resolve()
        try:
            actual.relative_to(expected)
        except ValueError as exc:
            raise RuntimeError(
                f"import origin mismatch for {name}: got {actual}, expected under {expected}"
            ) from exc
        origins[name] = str(actual)
    return origins


def hash_array(arr: np.ndarray | None) -> dict[str, Any] | None:
    if arr is None:
        return None
    contiguous = np.ascontiguousarray(arr)
    return {
        "shape": list(contiguous.shape),
        "dtype": str(contiguous.dtype),
        "sha256": hashlib.sha256(contiguous.tobytes()).hexdigest(),
    }


def _git_head(repo_root: Path) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def _snapshot_stage(
    world: Any,
    plates_mod: Any,
    *,
    step_completed: bool,
    hydro_capture: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cache = world.climate_cache
    if cache is None:
        raise RuntimeError("world.climate_cache is None during parity snapshot")
    data: dict[str, Any] = {}
    for field in CLIMATE_FIELDS:
        val = getattr(cache, field, None)
        data[field] = hash_array(None if val is None else np.asarray(val))
    data["elevation"] = hash_array(np.asarray(plates_mod.collect_all_elevation(world.plates)))
    data["sea_level_m"] = float(world.sea_level_m).hex()
    data["water"] = float(world.ocean_water_volume_m3).hex()
    data["soil_depth"] = hash_array(np.asarray(plates_mod.collect_all_soil_depth(world.plates)))
    data["soil_organic_content"] = hash_array(np.asarray(plates_mod.collect_all_soil_organic_content(world.plates)))
    data["soil_mineral_content"] = hash_array(np.asarray(plates_mod.collect_all_soil_mineral_content(world.plates)))
    data["glacier_depth"] = hash_array(np.asarray(plates_mod.collect_all_glacier_depth(world.plates)))
    data["lake_ice_m"] = hash_array(np.asarray(plates_mod.collect_all_lake_ice(world.plates)))
    if step_completed:
        if hydro_capture is None or hydro_capture.get("meltwater_m3") is None:
            raise RuntimeError("completed hydrology step missing land_water_ledger.meltwater_m3")
        data["meltwater_m3"] = float(hydro_capture["meltwater_m3"]).hex()
        ext = hydro_capture.get("lake_external_meltwater_m3_per_yr")
        data["lake_external_meltwater_m3_per_yr"] = hash_array(None if ext is None else np.asarray(ext))
    else:
        data["meltwater_lifecycle"] = "not_yet_stepped"
    return data


def _validate_stage_manifest(stage: str, payload: dict[str, Any]) -> None:
    required = REQUIRED_STAGE_FIELDS[stage]
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError(f"stage {stage!r} missing required fields: {missing}")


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


def _save_and_reload(world: Any, npz_save: Any, persistence: Any) -> Any:
    raw = npz_save.save_world_v5(world, profile="exact")
    return persistence.load_world_bytes(raw)


def _write_legacy_fixtures(
    out_dir: Path,
    cfg: dict[str, Any],
    world_mod: Any,
    climate_mod: Any,
    npz_save: Any,
    planet_mod: Any,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {}

    def _gen(**kwargs: Any) -> Any:
        w = world_mod.generate_world(
            seed=cfg["seed"],
            num_plates=cfg["num_plates"],
            node_density=cfg["node_density"],
            climate_density=cfg["climate_density"],
            fluid_density=cfg["fluid_density"],
            cratons_first=cfg["cratons_first"],
            **kwargs,
        )
        if w.climate_cache is None:
            climate_mod.publish_climate(w, climate_mod.compute_climate(w))
        return w

    # 1. Retained current Earth climate
    w_earth = _gen()
    p_earth = out_dir / "earth_current.mbworld"
    p_earth.write_bytes(npz_save.save_world_v5(w_earth, profile="exact"))
    results["earth_current"] = {
        "path": p_earth.name,
        "sha256": hashlib.sha256(p_earth.read_bytes()).hexdigest(),
        "has_forcing": w_earth.climate_cache is not None and w_earth.climate_cache.forcing is not None,
    }

    # 2. Retained current star_temperature_k=3000 climate with non-None legacy forcing
    w_3000 = _gen(star_temperature_k=3000.0)
    if w_3000.climate_cache is None or w_3000.climate_cache.forcing is None:
        raise RuntimeError("3000 K fixture did not produce a solved climate with forcing")
    p_3000 = out_dir / "star_3000_current.mbworld"
    p_3000.write_bytes(npz_save.save_world_v5(w_3000, profile="exact"))
    results["star_3000_current"] = {
        "path": p_3000.name,
        "sha256": hashlib.sha256(p_3000.read_bytes()).hexdigest(),
        "star_temperature_k": float(w_3000.star_temperature_k),
        "forcing_spectral_gain": float(w_3000.climate_cache.forcing.spectral_gain),
        "forcing_ice_contrast": float(w_3000.climate_cache.forcing.ice_contrast),
        "forcing_radiative_factor": float(w_3000.climate_cache.forcing.radiative_factor),
    }

    # 3. Pending climate fixture
    w_pending = _gen()
    w_pending.climate_pending = True
    w_pending.climate_cache = None
    p_pending = out_dir / "earth_pending.mbworld"
    p_pending.write_bytes(npz_save.save_world_v5(w_pending, profile="exact"))
    results["earth_pending"] = {
        "path": p_pending.name,
        "sha256": hashlib.sha256(p_pending.read_bytes()).hexdigest(),
    }

    # 4. Disabled climate fixture
    w_disabled = _gen()
    w_disabled.climate_enabled = False
    w_disabled.climate_cache = None
    p_disabled = out_dir / "earth_disabled.mbworld"
    p_disabled.write_bytes(npz_save.save_world_v5(w_disabled, profile="exact"))
    results["earth_disabled"] = {
        "path": p_disabled.name,
        "sha256": hashlib.sha256(p_disabled.read_bytes()).hexdigest(),
    }

    # Record expected baseline metadata beside fixtures
    manifest = {
        "baseline_star_spectrum_3000": {
            "spectral_gain": float(planet_mod.star_spectrum(3000.0).spectral_gain),
            "ice_contrast": float(planet_mod.star_spectrum(3000.0).ice_contrast),
        },
        "fixtures": results,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def _check_legacy_fixtures(fixture_dir: Path, persistence: Any) -> dict[str, Any]:
    manifest_path = fixture_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError(f"missing fixture manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    checks: dict[str, Any] = {}
    all_ok = True
    for name, info in manifest["fixtures"].items():
        path = fixture_dir / info["path"]
        w = persistence.load_world_bytes(path.read_bytes())
        entry: dict[str, Any] = {
            "loaded": True,
            "climate_enabled": bool(getattr(w, "climate_enabled", True)),
            "climate_pending": bool(getattr(w, "climate_pending", False)),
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
        if name == "earth_disabled" and w.climate_cache is not None:
            all_ok = False
            entry["error"] = "disabled climate published cache on load"
        if name == "earth_pending" and w.climate_cache is not None:
            all_ok = False
            entry["error"] = "pending climate published cache on load"
        if name in ("earth_current", "star_3000_current") and w.climate_cache is None:
            all_ok = False
            entry["error"] = "current climate lost cache on load"
        checks[name] = entry
    return {"pass": all_ok, "fixtures": checks}


def _step_capturing_hydrology(world_mod: Any, hydrology_mod: Any, world: Any, years: float) -> dict[str, Any]:
    captured: dict[str, Any] = {}
    orig = hydrology_mod.compute_hydrology

    def _wrapped(*args: Any, **kwargs: Any) -> Any:
        result = orig(*args, **kwargs)
        ledger = getattr(result, "land_water_ledger", None)
        if ledger is not None:
            captured["meltwater_m3"] = getattr(ledger, "meltwater_m3", None)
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
    if world.climate_cache is None:
        climate_mod.publish_climate(world, climate_mod.compute_climate(world))
    stages["generation"] = _snapshot_stage(world, plates_mod, step_completed=False)

    cap1 = _step_capturing_hydrology(world_mod, hydrology_mod, world, cfg["step_1_years"])
    stages["step_1myr"] = _snapshot_stage(world, plates_mod, step_completed=True, hydro_capture=cap1)

    reloaded = _save_and_reload(world, npz_save, persistence)
    cap2 = _step_capturing_hydrology(world_mod, hydrology_mod, reloaded, cfg["step_2_years"])
    stages["reload_step_2myr"] = _snapshot_stage(reloaded, plates_mod, step_completed=True, hydro_capture=cap2)

    reloaded_disp = _save_and_reload(world, npz_save, persistence)
    _ = reloaded_disp.climate_cache.air_temperature_c
    cap3 = _step_capturing_hydrology(world_mod, hydrology_mod, reloaded_disp, cfg["step_2_years"])
    stages["display_step_2myr"] = _snapshot_stage(reloaded_disp, plates_mod, step_completed=True, hydro_capture=cap3)

    return stages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Issue #1286 Earth parity & legacy v5 fixture tool")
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

    origins = assert_import_origin(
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
    report: dict[str, Any] = {
        "issue": 1286,
        "backend_commit": _git_head(repo_root),
        "harness_commit": _git_head(Path(__file__).resolve().parents[2]),
        "import_origins": origins,
        "config": dict(SMOKE_CONFIG),
    }

    if args.check_legacy_fixtures is not None:
        migration = _check_legacy_fixtures(args.check_legacy_fixtures, persistence)
        report["migration"] = migration
        report["pass"] = migration["pass"]
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        return 0 if report["pass"] else 1

    if args.write_legacy_fixtures is not None:
        report["legacy_fixtures"] = _write_legacy_fixtures(
            args.write_legacy_fixtures, SMOKE_CONFIG, world_mod, climate_mod, npz_save, planet
        )

    stages = _run_smoke(SMOKE_CONFIG, world_mod, climate_mod, plates_mod, hydrology_mod, npz_save, persistence)
    for stage, payload in stages.items():
        _validate_stage_manifest(stage, payload)
    report["stages"] = stages

    if args.baseline is not None:
        baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
        comparison = compare_reports(baseline, report)
        report["comparison"] = comparison
        report["pass"] = comparison["pass"]
    else:
        report["pass"] = True

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0 if report["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
