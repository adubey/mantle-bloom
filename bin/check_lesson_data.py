#!/usr/bin/env python3
"""Validate prepared lesson datasets without running a simulation.

Routine CI skips this check; the release workflow regenerates lesson datasets before testing (#1357).
Use the serving loaders for validation and the builders' fingerprints for freshness (#1333).
"""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

sys.path.insert(0, str(ROOT / "bin/debug"))
import lesson_earth_inputs  # noqa: E402
from app import lesson_dataset, lesson_ice_sea, lesson_melting, lesson_params, lesson_water  # noqa: E402


def _check_lesson(lesson, datasets, builder: str) -> list[str]:
    errors = []
    try:
        current = lesson.engine_input_fingerprint(ROOT)
    except OSError as error:
        errors.append(f"Cannot fingerprint {lesson.__name__} engine inputs — {error}")
        current = None

    for path, args in datasets:
        try:
            dataset = lesson.load(path, *args)
            if lesson is lesson_ice_sea or args == ("earth",):
                lesson_earth_inputs.check_source(dataset["source"], "ice-sea" if lesson is lesson_ice_sea else "earth")
        except Exception as error:
            # Malformed fields can also raise built-in errors inside validation. Report the
            # exception and fail the check, but still diagnose the remaining files (#1333).
            errors.append(f"Invalid {path.name} — {type(error).__name__}: {error}")
            continue
        if current is not None and not lesson_dataset.is_current(dataset, current):
            stored = dataset["fingerprints"]["engine_input"]
            errors.append(f"Found stale {path.name} — stored {stored[:12]}, checkout {current[:12]}")
    if errors:
        # Ice verification is read-only. Rebuild both experiments and their maps together (#1436).
        if lesson is lesson_ice_sea:
            errors.append(f"Rebuild with backend/.venv/bin/python bin/debug/{builder} (see docs/lessons.md).")
        else:
            errors.append(f"Verify with bin/debug/verify_lesson_data.py or rebuild with bin/debug/{builder} (see docs/lessons.md).")
    return errors


def _check(data_dir: Path) -> int:
    water = [(data_dir / lesson_water.PLANET_FILES[p], (p,)) for p in lesson_params.WATER_PLANETS]
    errors = _check_lesson(lesson_water, water, "build_water_lesson.py")
    melting = [(data_dir / lesson_melting.DATA_PATH.name, ())]
    errors.extend(_check_lesson(lesson_melting, melting, "build_melting_lesson.py"))
    ice_sea = [(data_dir / lesson_ice_sea.DATA_PATH.name, ())]
    errors.extend(_check_lesson(lesson_ice_sea, ice_sea, "regenerate_lesson_worlds.py --only ice-sea"))
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Prepared lesson datasets are valid and current.")
    return 0


if __name__ == "__main__":
    sys.exit(_check(lesson_water.DATA_DIR))
