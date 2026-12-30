"""Reviewed Earth preparations for #1448. Use regenerate_lesson_worlds.py to resolve or prepare them.

Reading the registry and checking a dataset require only the standard library. The hosted
loaders never import this module or have access to the bucket.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import zipfile

BIN = Path(__file__).resolve().parents[1]
MANIFEST = BIN / "lesson_earth_inputs.json"
HISTORIES = BIN / "lesson_earth_history"
RAW = "earth-etopo2022.bloom"
SETTLED = "earth-etopo2022-settled.bloom"
HISTORY = "earth-etopo2022-settled.settle.json"
TARGETS = ("earth", "ice-sea", "sea-level")
GRID = {"seed": 1, "node_density": 4, "climate_density": 4}


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version_id(entry: dict) -> str:
    # The identity covers the whole preparation, including the evidence, but no consumer's pin.
    encoded = json.dumps(entry, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return "etopo-" + digest(encoded)[:16]


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate Earth manifest key {key}")
        result[key] = value
    return result


def _checksum(value):
    if not re.fullmatch("[0-9a-f]{64}", value):
        raise ValueError("invalid Earth checksum")


def _validate(entry, objects):
    if entry["grid"] != GRID or entry["grid"]["seed"] is True:
        raise ValueError("incompatible Earth grid or seed")
    for kind in ("raw", "settled"):
        save = entry[kind]
        name = save["object"]
        _checksum(save["sha256"])
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.bloom", name):
            raise ValueError(f"invalid B2 name {name}")
        if objects.setdefault(name, save["sha256"]) != save["sha256"]:
            raise ValueError(f"conflicting B2 name {name}")
        if not re.fullmatch("[0-9a-f]{40}", save["revision"]):
            raise ValueError("invalid Earth engine revision")
    for layer in ("bed", "surface"):
        grid = entry["etopo"][layer]
        if not grid["url"].startswith("https://www.ngdc.noaa.gov/") or not grid["url"].endswith(f"_{layer}.tif"):
            raise ValueError("invalid NOAA source")
        _checksum(grid["sha256"])
    _checksum(entry["history_sha256"])
    _checksum(entry["settler_sha256"])
    _checksum(entry["preparation_fingerprint"])


def registry():
    manifest = json.loads(MANIFEST.read_bytes(), object_pairs_hook=_unique)
    pins, versions = manifest["pins"], manifest["versions"]
    if set(pins) != set(TARGETS) or not set(pins.values()) <= versions.keys():
        raise ValueError("missing or unknown Earth pin")
    objects = {}
    for key, entry in versions.items():
        if version_id(entry) != key:
            raise ValueError(f"changed Earth preparation {key}, register a new ID")
        _validate(entry, objects)
    return pins, versions


def history_bytes(entry):
    path = HISTORIES / (entry["settled"]["sha256"][:12] + ".json")
    history = path.read_bytes().replace(b"\r\n", b"\n")
    if digest(history) != entry["history_sha256"]:
        raise ValueError(f"changed settlement history {path.name}")
    report = json.loads(history)
    if (report["source_sha256"], report["settled_sha256"], report["source_save"], report["settled_save"]) != (
            entry["raw"]["sha256"], entry["settled"]["sha256"], RAW, SETTLED):
        raise ValueError("mismatched Earth history")
    return history


def provenance(version, entry):
    report = json.loads(history_bytes(entry))
    return {
        "earth_version": version, "raw_name": RAW, "raw_sha256": entry["raw"]["sha256"],
        "save_name": SETTLED, "sha256": entry["settled"]["sha256"],
        "history_sha256": entry["history_sha256"], "settled_years": int(report["years"]),
        "rule": report["rule"], **entry["grid"],
    }


def check_source(source, target, version=None):
    pins, versions = registry()
    selected = version or pins[target]
    expected = provenance(selected, versions[selected])
    if any(source.get(key) != value for key, value in expected.items()):
        raise ValueError(f"{target} data does not match Earth pin {selected}")


def _download(name, directory):
    sys.path.insert(0, str(BIN))
    import b2_saves

    client = b2_saves.client_for(b2_saves.load_config())
    # Exact current object only. The general pull command also accepts legacy names and hashes.
    if not any(remote.name == name for remote in client.list_files()):
        raise ValueError(f"missing B2 object {name}")
    client.download(name, directory / name)


def _check_save(path, save):
    if digest(path.read_bytes()) != save["sha256"]:
        raise ValueError(f"SHA-256 mismatch for {save['object']}")
    with zipfile.ZipFile(path) as archive:
        metadata = json.loads(archive.read("manifest.json"))
    world = metadata["world"]
    expected = {**GRID, "premade_world_id": "earth", "steps_taken": 0}
    if metadata["version"] != 5 or metadata["format"] != "mantle-bloom-world" or any(
            world.get(key) != value for key, value in expected.items()):
        raise ValueError("incompatible Earth save")


def cached(save, cache):
    path = cache / save["object"]
    if not path.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            temp = Path(directory)
            _download(path.name, temp)
            _check_save(temp / path.name, save)
            (temp / path.name).replace(path)
    else:
        _check_save(path, save)
    return path


def resolve(selected, cache, work):
    """Stage each version once. Distinct settlements can share the raw download."""
    from build_ice_sea_lesson import check_history

    _, versions = registry()
    copies = {}
    for version in dict.fromkeys(selected.values()):
        entry = versions[version]
        folder = work / version
        folder.mkdir(exist_ok=True)
        paired = any(key != "sea-level" and value == version for key, value in selected.items())
        for kind, filename in (("raw", RAW), ("settled", SETTLED)):
            if kind == "settled" and not paired:
                continue
            save = entry[kind]
            # Offline cache lookups use names. Two aliases of the same bytes each need a file (#1448).
            key = save["object"]
            if key not in copies:
                copies[key] = cached(save, cache)
            shutil.copyfile(copies[key], folder / filename)
            if digest((folder / filename).read_bytes()) != save["sha256"]:
                raise ValueError("Earth changed during staging")
        if paired:
            history = history_bytes(entry)
            check_history(json.loads(history), (folder / RAW).read_bytes(), (folder / SETTLED).read_bytes())
            (folder / HISTORY).write_bytes(history)


def prepare(out):
    """Capture a proposed input and registration record, without changing any pins."""
    import subprocess

    from build_earth_save import ETOPO_BED_URL, ETOPO_SURFACE_URL
    from build_ice_sea_lesson import check_history
    from app import lesson_dataset, lesson_water

    root = BIN.parent
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    fingerprint = lesson_dataset.engine_input_fingerprint(root, (
        *lesson_water.FINGERPRINT_MANIFEST, "bin/debug/build_earth_save.py", "bin/debug/settle_water_world.py",
        "backend/app/real_plates.py", "backend/app/initial_terrain.py", "backend/app/initial_rock_ages.py",
        "backend/app/worldsketch.py", "backend/app/torque.py", "backend/app/hydroclimate/geology.py",
        "backend/app/data/real_land_mask.npz", "backend/app/data/major_plates.json",
        "backend/app/data/ridge_trench_centers.json", "backend/app/data/plate_owner_grid.npz",
    ))
    debug = BIN / "debug"
    raw, settled, history = (out / name for name in (RAW, SETTLED, HISTORY))
    subprocess.run([sys.executable, debug / "build_earth_save.py", "--out", raw, "--cache-dir", out], check=True)
    subprocess.run([sys.executable, debug / "settle_water_world.py", "--save", raw, "--out", settled,
                    "--history", history], check=True)
    check_history(json.loads(history.read_bytes()), raw.read_bytes(), settled.read_bytes())
    entry = {
        "grid": GRID,
        "etopo": {name: {"url": url, "sha256": digest((out / Path(url).name).read_bytes())}
                  for name, url in (("bed", ETOPO_BED_URL), ("surface", ETOPO_SURFACE_URL))},
        "history_sha256": digest(history.read_bytes().replace(b"\r\n", b"\n")),
        "settler_sha256": digest((root / "backend/app/hydroclimate/settle.py").read_bytes()),
        "preparation_fingerprint": fingerprint,
    }
    for kind, path in (("raw", raw), ("settled", settled)):
        sha = digest(path.read_bytes())
        entry[kind] = {"object": f"lesson-etopo-{kind}-{sha[:12]}.bloom", "revision": revision, "sha256": sha}
        _check_save(path, entry[kind])
        path.rename(out / entry[kind]["object"])
    _validate(entry, {})
    (out / "registration.json").write_text(json.dumps({version_id(entry): entry}, indent=2) + "\n")
