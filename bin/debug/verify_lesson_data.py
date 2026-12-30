#!/usr/bin/env python3
"""Verify one prepared lesson from its pinned save, optionally recording equivalent results (#1335).

  backend/.venv/bin/python bin/debug/verify_lesson_data.py earth --save "$SAVE" [--record]

Choose earth, made_up, melting or ice-sea (read only). Check the simulation budget first. Without --record this
only compares. The original build and all lesson outputs are retained in either case.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import lesson_dataset, lesson_ice_sea, lesson_melting, lesson_params, lesson_water  # noqa: E402


def _load_native(directory: Path) -> None:
    # A previously installed extension can predate the sources we're about to certify.
    subprocess.run([sys.executable, ROOT / "bin/build_rust.py", "--locked", "--out-dir", directory], check=True)
    sys.path.insert(0, str(directory))
    try:
        import mantle_bloom_rust
    finally:
        sys.path.pop(0)

    if Path(mantle_bloom_rust.__file__).resolve().parent != directory.resolve():
        raise RuntimeError("loaded a different Rust extension")


def _compare_melting(dataset: dict, save: bytes) -> bool:
    import build_melting_lesson as builder

    world = builder.persistence.load_world_bytes(save)
    source = dataset["source"]
    rebuilt = builder.build_dataset(world, source["save_name"], source["sha256"], builder.picture_bytes(world),
                                    dataset["engine_revision"])
    # Compare the entire extraction, including the newly rendered JPEG's checksum.
    rebuilt["prepared"] = dataset["prepared"]
    rebuilt["fingerprints"] = dataset["fingerprints"]
    found = builder.differences(dataset, rebuilt)
    approved = json.loads((ROOT / "analysis/issue1219/approved_sites.json").read_bytes())
    record = builder.sections.approval_record(**builder.provenance(world), sites=rebuilt["sites"])
    found += builder.sections.approval_differences(approved, record, builder.sections.radius_m(world) / 1000.0)
    picture = builder.DEFAULT_PICTURE_DIR / dataset["picture"]["file"]
    if hashlib.sha256(picture.read_bytes()).hexdigest() != dataset["picture"]["sha256"]:
        found.append("committed picture checksum mismatch")
    for line in found[:40]:
        print("DIFF", line)
    return not found


def _compare(lesson, path: Path, dataset: dict, save: bytes) -> bool:
    if lesson is lesson_ice_sea:
        import build_ice_sea_lesson
        from build_melting_lesson import differences

        rebuilt = build_ice_sea_lesson.experiment(save, dataset["source"]["total_m3"])
        found = differences(dataset["pairs"], rebuilt)
        for line in found[:40]:
            print("DIFF", line)
        return not found
    if lesson is lesson_melting:
        return _compare_melting(dataset, save)
    import build_water_lesson as builder

    return builder.verify(path, save, dataset["source"]["sha256"]) == 0


def _record(lesson, path: Path, dataset: dict, current: str, original: bytes) -> None:
    dataset["fingerprints"]["verified"] = lesson_dataset.verification_record(dataset, current)
    if lesson is lesson_melting:
        text = json.dumps(dataset, sort_keys=True, separators=(",", ":"), allow_nan=False)
    else:
        text = json.dumps(dataset, sort_keys=True, indent=1, allow_nan=False)
    # Validate the exact bytes to be committed and publish once, on the same filesystem.
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        candidate = Path(directory) / path.name
        candidate.write_text(text + "\n", encoding="utf-8")
        checked = lesson.load(candidate)
        if not lesson_dataset.is_current(checked, current):
            raise ValueError("invalid verification record")
        if lesson.engine_input_fingerprint(ROOT) != current or path.read_bytes() != original:
            raise ValueError("dataset or engine changed during verification")
        candidate.replace(path)


def verify(name: str, save_path: Path, record: bool) -> int:
    lesson = {"melting": lesson_melting, "ice-sea": lesson_ice_sea}.get(name, lesson_water)
    if lesson is lesson_ice_sea and record:
        raise ValueError("ice-sea verification is read-only, rebuild both experiments with regenerate_lesson_worlds.py --only ice-sea")
    path = lesson.DATA_PATH if lesson is not lesson_water else lesson.planet_path(name)
    original = path.read_bytes()
    dataset = lesson.load(path) if lesson is not lesson_water else lesson.load(path, name)
    if name in ("earth", "ice-sea"):
        import lesson_earth_inputs
        lesson_earth_inputs.check_source(dataset["source"], name)
    save = save_path.read_bytes()
    if hashlib.sha256(save).hexdigest() != dataset["source"]["sha256"]:
        raise ValueError(f"wrong save for {name}, expected {dataset['source']['save_name']} and its recorded checksum")
    current = lesson.engine_input_fingerprint(ROOT)
    if lesson is lesson_ice_sea and dataset["fingerprints"]["engine_input"] != current:
        raise ValueError("stale ice-sea data, rebuild from the pinned Earth with regenerate_lesson_worlds.py --only ice-sea")
    with tempfile.TemporaryDirectory() as directory:
        _load_native(Path(directory))
        if not _compare(lesson, path, dataset, save):
            return 1
    if record and not lesson_dataset.is_current(dataset, current):
        _record(lesson, path, dataset, current, original)
        print(f"Recorded verification for {path.name} at {current}")
    else:
        print(f"Verified {path.name} without writing")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=(*lesson_params.WATER_PLANETS, "melting", "ice-sea"))
    parser.add_argument("--save", required=True, type=Path)
    parser.add_argument("--record", action="store_true", help="record matching results in this dataset only")
    args = parser.parse_args()
    try:
        return verify(args.name, args.save, args.record)
    except (OSError, ValueError, RuntimeError, lesson_water.WaterDataUnavailable, subprocess.CalledProcessError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
