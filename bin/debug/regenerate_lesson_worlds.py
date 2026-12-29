#!/usr/bin/env python3
"""Rebuild every lesson's pre-generated world, and what is built from it, in one run (#1220).

Run it when the Earth ETOPO map changes, or when an engine change asks for the water lesson's datasets to be rebuilt:

  python3 bin/compute_budget.py check --run sim --gb 3
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py              # everything
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --new-etopo  # download ETOPO again first
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only ice-sea
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only made_up
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only melting
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --dry-run    # print the steps, run nothing

For a new ETOPO release, change `ETOPO_BED_URL` and `ETOPO_SURFACE_URL` in `build_earth_save.py` first and pass
`--new-etopo`: the downloaded files are cached by name, so without it the old map would be read again.

What it rebuilds:

- `ice-sea` builds both CO₂ experiments, keeping its Earth saves separately under ice-sea/.
- `earth`: the Earth save the sea-level lesson serves, the settled save, and `water_lesson.json`.
- `made_up`: the made-up planet's settled save (generated from `MADE_UP` below) and `water_lesson_made_up.json`.
- both planets' still pictures on the water lesson's opening screen.
- `melting`: the melting lesson's stepped planet, `melting_lesson.json` and its map picture (#1219). It builds
  first, and installs only if it still has the sites the owner approved.

The river, glacier and rain-shadow lessons build their worlds in memory from fixed seeds and store nothing, so there
is nothing of theirs to rebuild. A new lesson that stores a world or numbers adds it here
(`.agents/skills/lesson-creation/SKILL.md`), and `test_regenerate_lesson_worlds.py` checks that the list is complete.

The datasets record the engine revision, so `backend/` and `bin/` must be committed first. Saves and datasets are
written to a work directory and moved into the saves directory and the repository only after every build has passed,
so a failure leaves both unchanged. A successful run replaces saves of the same name: the committed datasets record
their saves' checksums, so commit the rebuilt datasets, or fetch the old saves back from B2.
Nothing is uploaded: the script ends by listing what is left to do by hand.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import lesson_ice_sea, lesson_melting, lesson_params, lesson_water  # noqa: E402

DEBUG = ROOT / "bin" / "debug"
DEFAULT_SAVES = Path.home() / "Documents" / "Mantle-Bloom Saves"
DEFAULT_CACHE = Path.home() / "mantle-bloom-captures" / "issue1154"  # build_earth_save.py's own default
ETOPO_FILES = ("ETOPO_2022_v1_60s_N90W180_bed.tif", "ETOPO_2022_v1_60s_N90W180_surface.tif")

# The made-up planet: generated at the Earth save's node density, with no groundwater bypass (Earth has none), from a
# seed whose world meets the lesson's rules (25 to 45% land; every stop's build converges; #1220).
MADE_UP = {"seed": 2095303944, "node_density": 4.0, "land_fraction": 0.3, "groundwater_share": 0.0}

SETTLED_SAVES = {"earth": "earth-etopo2022-settled.bloom", "made_up": f"made-up-seed{MADE_UP['seed']}-d4-settled.bloom"}


# The melting lesson's planet (#1219): its own target, because it is stepped, not settled, and has no water data.
MELTING = "melting"
MELTING_WORLD = {"seed": 1789257378, "steps_myr": 120}
MELTING_SAVE = "melting-lesson.bloom"
MELTING_APPROVED = ROOT / "analysis" / "issue1219" / "approved_sites.json"
ICE_SEA = "ice-sea"
ICE_INPUTS = "ice-sea-inputs.json"
TARGETS = (MELTING, *lesson_params.WATER_PLANETS, ICE_SEA)
EARTH_HISTORY = f"{Path(SETTLED_SAVES['earth']).stem}.settle.json"


def source_save(planet: str) -> str:
    """The name of the save a planet is settled from. Earth's is also the sea-level lesson's, so it is kept."""
    return lesson_params.LESSON_SAVE_FILES["sea-level"] if planet == "earth" else "made-up-start.bloom"


def kept_saves(planets: list[str]) -> list[str]:
    """The saves a run leaves in the saves directory."""
    sea_level = [source_save("earth")] if "earth" in planets else []
    melting = [MELTING_SAVE] if MELTING in planets else []
    return melting + sea_level + [SETTLED_SAVES[planet] for planet in _water(planets)]


def _water(targets: list[str]) -> list[str]:
    return [target for target in targets if target in lesson_params.WATER_PLANETS]


def _melting_plan(work: Path) -> list[list[str]]:
    build = [sys.executable, str(DEBUG / "build_melting_lesson.py")]
    save = str(work / MELTING_SAVE)
    outputs = ["--save", save, "--dataset", str(work / lesson_melting.DATA_PATH.name), "--picture-dir", str(work / "pictures")]
    return [
        build + ["--make-world", save, "--seed", str(MELTING_WORLD["seed"]), "--steps", str(MELTING_WORLD["steps_myr"])],
        build + ["--build", *outputs],
        build + ["--verify", *outputs, "--approved", str(MELTING_APPROVED)],
    ]


def plan(planets: list[str], cache: Path, work: Path) -> list[list[str]]:
    """The commands that build each planet's saves and dataset into `work`, in order."""
    python = sys.executable
    commands = _melting_plan(work) if MELTING in planets else []
    worlds = _water(planets)
    if ICE_SEA in planets and "earth" not in worlds:
        worlds.append("earth")
    for planet in worlds:
        source = work / source_save(planet)
        settled = work / SETTLED_SAVES[planet]
        history = work / f"{settled.stem}.settle.json"
        if planet == "earth":
            commands.append([python, str(DEBUG / "build_earth_save.py"), "--out", str(source), "--cache-dir", str(cache)])
        else:
            commands.append([python, str(Path(__file__).resolve()), "--generate-made-up", str(source)])
        commands.append([python, str(DEBUG / "settle_water_world.py"), "--save", str(source), "--out", str(settled),
                         "--history", str(history)])
        if planet == "earth" and ICE_SEA in planets:
            commands.append([python, str(DEBUG / "build_ice_sea_lesson.py"), "--raw", str(source), "--save", str(settled),
                             "--history", str(history), "--out", str(work / lesson_ice_sea.DATA_PATH.name)])
        if planet in planets:
            commands.append([python, str(DEBUG / "build_water_lesson.py"), "--save", str(settled), "--build",
                             "--planet", planet, "--out", str(work / lesson_water.PLANET_FILES[planet])])
    return commands


def _scratch_path(beside: Path) -> Path:
    """A new, empty file in `beside`'s directory that no one else owns."""
    handle, name = tempfile.mkstemp(prefix=f"{beside.name}.", suffix=".install", dir=beside.parent)
    os.close(handle)
    return Path(name)


def _replace_together(files: list[tuple[Path, Path]]) -> None:
    """Copy each `(source, destination)`, all or none: every old file is kept aside until the last copy has landed,
    and put back if one fails. Only files this call created are ever removed."""
    done: list[tuple[Path, Path | None]] = []
    scratch: list[Path] = []
    try:
        for source, destination in files:
            staged = _scratch_path(destination)
            scratch.append(staged)
            shutil.copyfile(source, staged)
            staged.chmod(0o644)  # mkstemp makes it private
            kept = None
            if destination.exists():
                kept = _scratch_path(destination)
                scratch.append(kept)
                destination.replace(kept)
            done.append((destination, kept))
            staged.replace(destination)
    except BaseException:
        for destination, kept in reversed(done):
            destination.unlink(missing_ok=True)
            if kept is not None:
                kept.replace(destination)
        for path in scratch:
            path.unlink(missing_ok=True)
        raise
    for path in scratch:
        path.unlink(missing_ok=True)


def _install_melting(work: Path, saves: Path, data_dir: Path, public_dir: Path) -> None:
    """The save, the picture and the dataset that names both land together; then pictures no dataset names go."""
    pictures = public_dir / "melting-lesson"
    pictures.mkdir(parents=True, exist_ok=True)
    built = list((work / "pictures").glob("planet-*.jpg"))
    if len(built) != 1:
        raise RuntimeError(f"expected one built picture, found {len(built)}")
    _replace_together([
        (work / MELTING_SAVE, saves / MELTING_SAVE),
        (built[0], pictures / built[0].name),
        (work / lesson_melting.DATA_PATH.name, data_dir / lesson_melting.DATA_PATH.name),
    ])
    for old in pictures.glob("planet-*.jpg"):
        if old.name != built[0].name:
            old.unlink()


def _build_steps(planets, cache, work, run):
    # Only this workflow witnesses the fresh Earth build and settlement. The standalone
    # scenario builder must not stamp an earlier input bundle with today's engine (#1436).
    stamp = lesson_ice_sea.engine_input_fingerprint(ROOT) if ICE_SEA in planets else None
    for command in plan(planets, cache, work):
        if Path(command[1]).name == "build_ice_sea_lesson.py":
            inputs = (source_save("earth"), SETTLED_SAVES["earth"], EARTH_HISTORY)
            hashes = {name: hashlib.sha256((work / name).read_bytes()).hexdigest() for name in inputs}
            (work / ICE_INPUTS).write_text(json.dumps({"engine_input": stamp, "sha256": hashes}) + "\n")
        run(command, ROOT)


def regenerate(planets: list[str], saves: Path, cache: Path, work: Path, data_dir: Path, run, *,
               public_dir: Path | None = None) -> None:
    """Run the plan, then install the saves and datasets and repaint the pictures. `run(command, cwd)` raises on
    failure. The melting lesson writes a picture, so it needs `public_dir`: no default, so a test cannot
    write into the checkout by omission."""
    if MELTING in planets and public_dir is None:
        raise ValueError("building the melting lesson needs public_dir")
    _build_steps(planets, cache, work, run)
    saves.mkdir(parents=True, exist_ok=True)
    water = _water(planets)
    if MELTING in planets:
        _install_melting(work, saves, data_dir, public_dir)
    if ICE_SEA in planets:
        # A targeted refresh must leave the water and sea-level lessons' pinned bytes alone.
        destination = saves / ICE_SEA
        destination.mkdir(exist_ok=True)
        name = lesson_ice_sea.DATA_PATH.name
        files = [(work / item, destination / item) for item in (source_save("earth"), SETTLED_SAVES["earth"], EARTH_HISTORY, ICE_INPUTS)]
        _replace_together([*files, (work / name, data_dir / name)])
    water_saves = [name for name in kept_saves(planets) if name != MELTING_SAVE]
    for name in water_saves + [f"{Path(SETTLED_SAVES[planet]).stem}.settle.json" for planet in water]:
        shutil.move(work / name, saves / name)
    for planet in water:
        shutil.copyfile(work / lesson_water.PLANET_FILES[planet], data_dir / lesson_water.PLANET_FILES[planet])
    if water:
        run(["node", "--import", "tsx", str(DEBUG / "render_water_planets.ts")], ROOT / "frontend")


def generate_made_up(out: Path) -> None:
    from app import persistence
    from app.world import generate_world

    options = {key: value for key, value in MADE_UP.items() if key != "seed"}
    out.write_bytes(persistence.save_world_bytes(generate_world(MADE_UP["seed"], **options)))


def follow_up(planets: list[str], saves: Path) -> str:
    """What is left to do by hand."""
    names = kept_saves(planets)
    lines = ["Done. Left to do:"]
    lines += [f'  python3 bin/b2_saves.py push --note "lesson worlds rebuilt" "{saves / name}"' for name in names]
    if "earth" in planets:
        lines.append(f"  copy {lesson_params.LESSON_SAVE_FILES['sea-level']} into the server's lesson directory (docs/hosting.md)")
    tests = ["unit_tests/test_lesson_melting.py"] if MELTING in planets else []
    if ICE_SEA in planets:
        tests.append("unit_tests/test_lesson_ice_sea*.py")
        lines.append(f"  keep the input saves, settlement record and fingerprint file in {saves / ICE_SEA}")
    if _water(planets):
        tests += ["unit_tests/test_lesson_water.py", "unit_tests/test_lesson_water_map.py"]
    lines.append(f"  (cd backend && .venv/bin/python -m pytest {' '.join(tests)})")
    lines.append("  (cd frontend && npm run test:lessons)")
    lines.append("  review `git diff`, then commit the datasets and pictures together")
    return "\n".join(lines)


def _dirty() -> bool:
    status = subprocess.run(["git", "status", "--porcelain", "--", "backend", "bin"], cwd=ROOT, capture_output=True, text=True, check=True)
    return bool(status.stdout.strip())


def _run(command: list[str], cwd: Path) -> None:
    print("$ " + " ".join(command), flush=True)
    subprocess.run(command, cwd=cwd, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", choices=TARGETS, action="append", help="one world (repeatable); default: all")
    ap.add_argument("--saves-dir", type=Path, default=DEFAULT_SAVES)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE, help="where the ETOPO downloads are cached")
    ap.add_argument("--new-etopo", action="store_true", help="delete the cached ETOPO files so they are downloaded again")
    ap.add_argument("--dry-run", action="store_true", help="print the steps and run nothing")
    ap.add_argument("--generate-made-up", type=Path, help=argparse.SUPPRESS)  # one step of the plan
    args = ap.parse_args()
    if args.generate_made_up:
        generate_made_up(args.generate_made_up)
        return 0
    planets = [planet for planet in TARGETS if not args.only or planet in args.only]
    if args.dry_run:
        for command in plan(planets, args.cache_dir, Path("<work>")):
            print(" ".join(command))
        return 0
    if _dirty():
        print("FAIL: commit the changes in backend/ and bin/ first; the datasets record the revision they came from")
        return 1
    if args.new_etopo and ("earth" in planets or ICE_SEA in planets):
        for name in ETOPO_FILES:
            (args.cache_dir / name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="lesson-worlds-") as work:
        regenerate(planets, args.saves_dir, args.cache_dir, Path(work), lesson_water.DATA_DIR, _run,
                   public_dir=ROOT / "frontend" / "public")
    print(follow_up(planets, args.saves_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
