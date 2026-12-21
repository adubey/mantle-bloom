"""Shared cohort/commit/report helpers for the RFC 0025 gate probe scripts."""

from __future__ import annotations

import json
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


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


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

    for key, value in overrides.items():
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
) -> tuple[object, dict]:
    """Load the planned corpus save or reconstruct the entry at its planned starting age.

    `generate_fn(overrides)` builds a fresh world with creation-time overrides. A saved corpus
    world is used only when its age matches the planned (optionally capped) target age and
    every override is live-applicable; otherwise the world is regenerated with the overrides
    and stepped to the same planned age. The returned metadata records source and start age.
    """
    overrides = dict(overrides or {})
    planned_myr = float(entry.get("target_myr", 0.0))
    target_myr = min(planned_myr, float(max_age_myr)) if max_age_myr is not None else planned_myr
    source = "reconstructed"
    save_filename = ""
    load_error = None
    override_error = None
    world = None
    if allow_save:
        loaded, save_filename, load_error = load_saved_world(entry)
        if loaded is not None:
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
                override_error = "config_mismatch:" + ",".join(mismatches)
            else:
                ok, reason = apply_live_overrides(loaded, overrides)
                if ok:
                    world = loaded
                    source = "save" if not overrides else "save+live_overrides"
                else:
                    override_error = reason
    if world is None:
        from app import world as world_mod

        def _age_world(candidate):
            if target_myr > 0.0:
                target_years = target_myr * 1_000_000.0
                step_years = float(age_step_years)
                while float(candidate.elapsed_years) + 1.0 < target_years:
                    dt = min(step_years, target_years - float(candidate.elapsed_years))
                    world_mod.step_world(candidate, dt)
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
            world = _age_world(generate_fn(overrides))
        else:
            # Match the corpus-save path: age an Earth-default world first, then apply live
            # forcing edits. Applying forcing over the whole reconstruction history would
            # accumulate a downstream continental-ledger residual that the saved-world gate
            # never sees, and would also step a different climate history from eval20.
            world = _age_world(generate_fn({}))
            ok, reason = apply_live_overrides(world, live_overrides)
            if not ok:
                override_error = reason
                world = _age_world(generate_fn(overrides))
    meta = {
        "planned_age_myr": planned_myr,
        "target_age_myr": target_myr,
        "start_age_myr": float(getattr(world, "elapsed_years", 0.0)) / 1_000_000.0,
        "source": source,
        "save_filename": save_filename or "",
        "load_error": load_error,
        "override_error": override_error,
        "planned_node_density": int(entry.get("node_density", 1)),
        "node_density": float(getattr(world, "node_density", entry.get("node_density", 1.0))),
        "climate_density": float(getattr(world, "climate_density", 1.0)),
        "fluid_density": float(getattr(world, "fluid_density", 1.0)),
    }
    return world, meta
