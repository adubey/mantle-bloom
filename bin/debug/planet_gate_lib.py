"""Shared cohort/commit/report helpers for the RFC 0025 gate probe scripts."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

DEBUG_DIR = Path(__file__).resolve().parent
REPO_ROOT = DEBUG_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def commit() -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


def code_fingerprint() -> dict:
    """Identity of the code that built a cache/checkpoint: HEAD plus tracked diff hash.

    Includes uncommitted changes so a dirty worktree cannot reuse stale worlds/resumed rows.
    """
    try:
        diff = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "diff", "--binary", "HEAD"],
            check=True, capture_output=True,
        ).stdout
    except Exception:  # noqa: BLE001
        diff = b""
    return {
        "commit": commit(),
        "diff_sha256": hashlib.sha256(diff).hexdigest(),
    }


def cohort_entries(cohort: str, max_worlds: int | None = None) -> list[dict]:
    manifest = REPO_ROOT / "analysis" / "eval-corpus" / "v1.json"
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
        entries = [e for e in data.get("worlds", []) if cohort in e.get("cohorts", [])]
        if entries:
            return entries[:max_worlds] if max_worlds else entries
    from build_save_corpus import build_corpus_plan

    # Keep every planned entry: mature snapshots deliberately reuse their young parent's seed
    # and density (build_save_corpus.build_corpus_plan), so deduplicating by seed would drop
    # the mature age stratum.
    entries = [e for e in build_corpus_plan() if cohort in e["cohorts"]]
    return entries[:max_worlds] if max_worlds else entries


CHECKPOINT_EXCLUDED_FIELDS = frozenset({
    "out", "checkpoint", "start_cache", "baseline", "current", "compare",
})


def checkpoint_config(args, *, mode: str, cohort: str, extra: dict | None = None) -> dict:
    """Normalized run configuration used to validate checkpoint identity.

    Excludes paths/IO flags and records every gate parameter (densities, ages, schedule,
    limits) plus the commit, so changing any simulation-setting silently cannot resume a
    stale checkpoint.
    """
    config = code_fingerprint()
    for key, value in sorted(vars(args).items()):
        if key in CHECKPOINT_EXCLUDED_FIELDS or key in {"mode", "cohort"}:
            continue
        if isinstance(value, Path):
            value = str(value)
        elif isinstance(value, tuple):
            value = list(value)
        config[key] = value
    if extra:
        config.update(extra)
    config["mode"] = mode
    config["cohort"] = cohort
    return config


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def load_checkpoint(path: Path | None) -> dict:
    """Load an incremental per-world checkpoint JSON, or return `{}` when absent."""
    if path is None or not Path(path).is_file():
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_checkpoint(path: Path | None, data: dict) -> None:
    """Atomically write an incremental per-world checkpoint JSON."""
    if path is None:
        return
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(partial, path)


def _reconstruction_cache_path(
    cache_dir: Path | None,
    cache_tag: str,
    entry: dict,
    target_myr: float,
    age_step_years: float,
    generation_overrides: dict,
    expected_node_density: float | None,
    expected_climate_density: float | None,
    expected_fluid_density: float | None,
) -> Path | None:
    if cache_dir is None:
        return None
    key = {
        "schema": 2,
        "code": code_fingerprint(),
        "tag": str(cache_tag or ""),
        "seed": int(entry.get("seed", 0)),
        "planned_age_myr": float(entry.get("target_myr", 0.0)),
        "target_age_myr": float(target_myr),
        "age_step_years": float(age_step_years),
        "overrides": generation_overrides,
        "expected_node_density": expected_node_density,
        "expected_climate_density": expected_climate_density,
        "expected_fluid_density": expected_fluid_density,
    }
    digest = hashlib.sha256(
        json.dumps(key, sort_keys=True, default=repr).encode("utf-8"),
    ).hexdigest()
    return Path(cache_dir) / f"start-{digest}.bloom"


CREATION_ONLY_PLANET_FIELDS = frozenset({"planet_radius_km", "surface_gravity_m_s2"})


def corpus_id() -> str:
    """The checked-in eval-corpus manifest's corpus id, else the default `v1`."""
    manifest = REPO_ROOT / "analysis" / "eval-corpus" / "v1.json"
    if manifest.is_file():
        try:
            return str(json.loads(manifest.read_text(encoding="utf-8")).get("corpus_id", "v1"))
        except (OSError, ValueError):
            pass
    return "v1"


def corpus_save_path(entry: dict) -> Path | None:
    """Where `build_save_corpus.py` stores this entry's `.bloom` save, if named."""
    filename = entry.get("filename")
    if not filename:
        return None
    from build_save_corpus import resolve_saves_dir

    return resolve_saves_dir() / "corpus" / corpus_id() / str(filename)


def load_saved_world(entry: dict):
    """Load the corpus save for `entry` if present: `(world, filename, error)`."""
    path = corpus_save_path(entry)
    filename = str(entry.get("filename", ""))
    if path is None or not path.is_file():
        return None, filename or None, None
    from app import persistence

    try:
        return persistence.load_world_bytes(path.read_bytes()), filename, None
    except Exception as exc:  # noqa: BLE001 -- recorded by the gate report, falls back to reconstruction
        return None, filename, f"{type(exc).__name__}: {exc}"


def apply_live_overrides(world, overrides: dict) -> tuple[bool, str]:
    """Apply live-editable planet overrides to a loaded world.

    Creation-only radius/gravity (and any rejected water reduction) cannot be applied to an
    existing save; callers then reconstruct the starting world with those overrides instead.
    """
    if not overrides:
        return True, "none"
    if any(key in CREATION_ONLY_PLANET_FIELDS for key in overrides):
        return False, "creation_only_override"
    from app import planet
    from app.hydroclimate import eustasy

    atmo_in = {k: overrides[k] for k in planet.ALL_ATMOSPHERE_FIELDS if k in overrides}
    if atmo_in:
        current_atmo = {k: getattr(world, k) for k in planet.ALL_ATMOSPHERE_FIELDS if hasattr(world, k)}
        try:
            planet.normalize_atmosphere_update(current_atmo, atmo_in)
        except ValueError as exc:
            return False, f"atmosphere_override_rejected:{exc}"
    for key, value in overrides.items():
        if key == "atmosphere_mode":
            continue
        if key in planet.FIELD_BOUNDS:
            planet.validate_field(key, value)
        elif not hasattr(world, key):
            return False, f"unknown_field:{key}"
    for key, value in overrides.items():
        if key == "water_inventory_multiplier":
            try:
                eustasy.set_water_inventory_multiplier(
                    world, float(value), reject_below_trapped=True,
                    rebuild_climate=False, strict_gap=False,
                )
            except Exception as exc:  # noqa: BLE001 -- rejected live edit -> reconstruct instead
                return False, f"water_override_rejected:{type(exc).__name__}"
        else:
            if key == "moon_count":
                value = int(value)
            setattr(world, key, value)
    world.climate_cache = None
    world.node_hillshade_cache = None
    world.land_kdtree_cache = None
    return True, "applied"


def _age_world(candidate, target_myr: float, age_step_years: float):
    from app import world as world_mod

    if target_myr > 0.0:
        target_years = target_myr * 1_000_000.0
        step_years = float(age_step_years)
        while float(candidate.elapsed_years) + 1.0 < target_years:
            dt = min(step_years, target_years - float(candidate.elapsed_years))
            world_mod.step_world(candidate, dt)
    return candidate


def _cache_matches(
    world,
    entry: dict,
    target_myr: float,
    expected_node_density: float | None,
    expected_climate_density: float | None,
    expected_fluid_density: float | None,
) -> bool:
    seed = getattr(world, "seed", None)
    if seed is not None and "seed" in entry and int(seed) != int(entry["seed"]):
        return False
    actual_myr = float(getattr(world, "elapsed_years", 0.0)) / 1_000_000.0
    if abs(actual_myr - float(target_myr)) > 0.01:
        return False
    for name, expected in (
        ("node_density", expected_node_density),
        ("climate_density", expected_climate_density),
        ("fluid_density", expected_fluid_density),
    ):
        if expected is not None:
            actual = float(getattr(world, name, expected))
            if abs(actual - float(expected)) > 1e-9:
                return False
    return True


def _reconstruct_starting_world(
    entry: dict,
    *,
    generate_fn,
    overrides: dict,
    target_myr: float,
    age_step_years: float,
    cache_dir: Path | None,
    cache_tag: str,
    expected_node_density: float | None,
    expected_climate_density: float | None,
    expected_fluid_density: float | None,
) -> tuple[object, str, str | None]:
    from app import persistence

    cache_status = "disabled"
    override_error = None

    def aged_world(generation_overrides):
        nonlocal cache_status
        path = _reconstruction_cache_path(
            cache_dir, cache_tag, entry, target_myr, age_step_years,
            generation_overrides, expected_node_density,
            expected_climate_density, expected_fluid_density,
        )
        if path is not None and path.is_file():
            try:
                cached = persistence.load_world_bytes(path.read_bytes())
            except Exception:  # noqa: BLE001 -- corrupt/old cache entry -> rebuild
                cached = None
            if cached is not None and _cache_matches(
                cached, entry, target_myr, expected_node_density,
                expected_climate_density, expected_fluid_density,
            ):
                cache_status = "hit"
                return cached
            cached = None
        if path is not None:
            cache_status = "miss"
        candidate = _age_world(generate_fn(generation_overrides), target_myr, age_step_years)
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                partial = path.with_name(f"{path.name}.{os.getpid()}.part")
                partial.write_bytes(persistence.save_world_bytes(candidate))
                os.replace(partial, path)
            except Exception:  # noqa: BLE001 -- cache write is best-effort
                pass
        return candidate

    creation_only = {
        key: value for key, value in overrides.items()
        if key in CREATION_ONLY_PLANET_FIELDS
    }
    live_overrides = {
        key: value for key, value in overrides.items()
        if key not in CREATION_ONLY_PLANET_FIELDS
    }
    if creation_only or not live_overrides:
        return aged_world(overrides), cache_status, override_error
    # Match the corpus-save path: age an Earth-default world first, then apply live forcing
    # edits. Applying forcing over the whole reconstruction history would accumulate a
    # downstream continental-ledger residual that the saved-world gate never sees, and would
    # also step a different climate history from eval20.
    world = aged_world({})
    ok, reason = apply_live_overrides(world, live_overrides)
    if ok:
        return world, cache_status, override_error
    override_error = reason
    return aged_world(overrides), cache_status, override_error


def _load_matching_save(
    entry: dict,
    overrides: dict,
    target_myr: float,
    expected_node_density: float | None,
    expected_climate_density: float | None,
    expected_fluid_density: float | None,
):
    loaded, save_filename, load_error = load_saved_world(entry)
    override_error = None
    if loaded is None:
        return None, save_filename, load_error, override_error
    actual_myr = float(getattr(loaded, "elapsed_years", 0.0)) / 1_000_000.0
    mismatches = []
    for name, expected in (
        ("node_density", expected_node_density),
        ("climate_density", expected_climate_density),
        ("fluid_density", expected_fluid_density),
    ):
        if expected is not None:
            actual_value = float(getattr(loaded, name, expected))
            if abs(actual_value - float(expected)) > 1e-9:
                mismatches.append(f"{name}:{actual_value:g}!={float(expected):g}")
    if abs(actual_myr - target_myr) > 0.01:
        mismatches.append(f"age:{actual_myr:.3f}!={target_myr:.3f}")
    if mismatches:
        return None, save_filename, load_error, "config_mismatch:" + ",".join(mismatches)
    ok, reason = apply_live_overrides(loaded, overrides)
    if not ok:
        return None, save_filename, load_error, reason
    source = "save" if not overrides else "save+live_overrides"
    return (loaded, source), save_filename, load_error, override_error


def prepare_starting_world(
    entry: dict,
    *,
    generate_fn,
    overrides: dict | None = None,
    max_age_myr: float | None = None,
    age_step_years: float = 1_000_000.0,
    allow_save: bool = True,
    expected_node_density: float | None = None,
    expected_climate_density: float | None = None,
    expected_fluid_density: float | None = None,
    cache_dir: Path | None = None,
    cache_tag: str = "",
) -> tuple[object, dict]:
    """Load the planned corpus save or reconstruct the entry at its planned starting age.

    `generate_fn(overrides)` builds a fresh world with creation-time overrides. A saved corpus
    world is used only when its age matches the planned (optionally capped) target age and
    every override is live-applicable; otherwise the world is regenerated with the overrides
    and stepped to the same planned age. `cache_dir` optionally caches reconstructed aged
    worlds keyed by commit/entry/config so later gate modes reuse them.
    """
    overrides = dict(overrides or {})
    planned_myr = float(entry.get("target_myr", 0.0))
    target_myr = min(planned_myr, float(max_age_myr)) if max_age_myr is not None else planned_myr
    world = None
    source = "reconstructed"
    save_filename = ""
    load_error = None
    override_error = None
    if allow_save:
        matched, save_filename, load_error, override_error = _load_matching_save(
            entry, overrides, target_myr, expected_node_density,
            expected_climate_density, expected_fluid_density,
        )
        if matched is not None:
            world, source = matched
    cache_status = "disabled"
    if world is None:
        world, cache_status, recon_error = _reconstruct_starting_world(
            entry, generate_fn=generate_fn, overrides=overrides, target_myr=target_myr,
            age_step_years=age_step_years, cache_dir=cache_dir, cache_tag=cache_tag,
            expected_node_density=expected_node_density,
            expected_climate_density=expected_climate_density,
            expected_fluid_density=expected_fluid_density,
        )
        if recon_error is not None:
            override_error = recon_error
    meta = {
        "planned_age_myr": planned_myr,
        "target_age_myr": target_myr,
        "start_age_myr": float(getattr(world, "elapsed_years", 0.0)) / 1_000_000.0,
        "source": source,
        "reconstruction_cache": cache_status,
        "save_filename": save_filename or "",
        "load_error": load_error,
        "override_error": override_error,
        "planned_node_density": int(entry.get("node_density", 1)),
        "node_density": float(getattr(world, "node_density", entry.get("node_density", 1.0))),
        "climate_density": float(getattr(world, "climate_density", 1.0)),
        "fluid_density": float(getattr(world, "fluid_density", 1.0)),
    }
    return world, meta
