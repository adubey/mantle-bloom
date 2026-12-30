#!/usr/bin/env python3
"""Rebuild every lesson's pre-generated world, and what is built from it, in one run (#1220).

From a clean checkout, after setup and a compute budget check:

  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only ice-sea
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only earth --candidate ID --out-dir NEW

See docs/lessons.md for version registration and rollback. Published builds use only
reviewed Earth bytes, never a fresh settlement. No command uploads saves.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import lesson_earth_inputs as earth  # noqa: E402
from app import lesson_ice_sea, lesson_melting, lesson_params, lesson_water  # noqa: E402

DEBUG = ROOT / "bin" / "debug"
DEFAULT_SAVES = Path.home() / "Documents" / "Mantle-Bloom Saves"
DEFAULT_CACHE = DEFAULT_SAVES / "lesson-cache"

# The made-up planet: generated at the Earth save's node density, with no groundwater bypass (Earth has none), from a
# seed whose world meets the lesson's rules (25 to 45% land; every stop's build converges; #1220).
MADE_UP = {"seed": 2095303944, "node_density": 4.0, "land_fraction": 0.3, "groundwater_share": 0.0}

SETTLED_SAVES = {"earth": earth.SETTLED, "made_up": f"made-up-seed{MADE_UP['seed']}-d4-settled.bloom"}


# The melting lesson's planet (#1219): its own target, because it is stepped, not settled, and has no water data.
MELTING = "melting"
MELTING_WORLD = {"seed": 20261225, "steps_myr": 60}
MELTING_SAVE = "melting-lesson.bloom"
MELTING_APPROVED = ROOT / "analysis" / "issue1219" / "approved_sites.json"
ICE_SEA = "ice-sea"
SEA_LEVEL = "sea-level"
TARGETS = (MELTING, *lesson_params.WATER_PLANETS, ICE_SEA, SEA_LEVEL)


def selection(targets, candidate=None):
    consumers = [name for name in targets if name in earth.TARGETS]
    if not consumers and candidate is None:
        return {}
    pins, versions = earth.registry()
    if candidate is not None and (not consumers or len(targets) != 1 or candidate not in versions):
        raise ValueError("expected one Earth lesson and a registered candidate")
    return {name: candidate or pins[name] for name in consumers}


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


def plan(targets, selected, work):
    """Commands consume private staged inputs. Shared pins use the same directory."""
    commands = _melting_plan(work) if MELTING in targets else []
    if ICE_SEA in targets:
        folder = work / selected[ICE_SEA]
        commands.append([sys.executable, str(DEBUG / "build_ice_sea_lesson.py"),
                         "--earth-version", selected[ICE_SEA], "--raw", str(folder / earth.RAW),
                         "--save", str(folder / earth.SETTLED), "--history", str(folder / earth.HISTORY),
                         "--out", str(work / lesson_ice_sea.DATA_PATH.name)])
    for planet in _water(targets):
        if planet == "earth":
            settled = work / selected[planet] / earth.SETTLED
            version = ["--earth-version", selected[planet]]
        else:
            version = []
            source = work / "made-up-start.bloom"
            settled = work / SETTLED_SAVES[planet]
            commands += [
                [sys.executable, str(Path(__file__).resolve()), "--generate-made-up", str(source)],
                [sys.executable, str(DEBUG / "settle_water_world.py"), "--save", str(source),
                 "--out", str(settled), "--history", str(settled.with_suffix(".settle.json"))],
            ]
        commands.append([sys.executable, str(DEBUG / "build_water_lesson.py"), "--save", str(settled),
                         "--build", "--planet", planet, *version, "--out", str(work / lesson_water.PLANET_FILES[planet])])
        commands.append(["node", "--import", "tsx", str(DEBUG / "render_water_planets.ts"), "--planet", planet,
                         "--data-dir", str(work), "--out-dir", str(work / "water-lesson")])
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


def _outputs(targets, selected, work, saves, data_dir, public_dir):
    files = []
    for target, version in selected.items():
        names = (earth.RAW,) if target == SEA_LEVEL else (earth.RAW, earth.SETTLED, earth.HISTORY)
        files.extend((work / version / name, saves / target / version / name) for name in names)
    if MELTING in targets:
        built = list((work / "pictures").glob("planet-*.jpg"))
        if len(built) != 1:
            raise RuntimeError(f"expected one built picture, found {len(built)}")
        files.extend([(work / MELTING_SAVE, saves / MELTING_SAVE),
                      (built[0], public_dir / "melting-lesson" / built[0].name),
                      (work / lesson_melting.DATA_PATH.name, data_dir / lesson_melting.DATA_PATH.name)])
    if ICE_SEA in targets:
        name = lesson_ice_sea.DATA_PATH.name
        files.append((work / name, data_dir / name))
    if "made_up" in targets:
        save = Path(SETTLED_SAVES["made_up"])
        files.extend((work / name, saves / name) for name in (save, save.with_suffix(".settle.json")))
    for planet in _water(targets):
        name = lesson_water.PLANET_FILES[planet]
        picture = Path("water-lesson") / f"planet-{planet.replace('_', '-')}.png"
        files.extend([(work / name, data_dir / name), (work / picture, public_dir / picture)])
    return files


def _check_outputs(targets, selected, work):
    for planet in _water(targets):
        dataset = lesson_water.load(work / lesson_water.PLANET_FILES[planet], planet)
        if planet == "earth":
            earth.check_source(dataset["source"], planet, selected[planet])
    if ICE_SEA in targets:
        data = lesson_ice_sea.load(work / lesson_ice_sea.DATA_PATH.name)
        earth.check_source(data["source"], ICE_SEA, selected[ICE_SEA])


def regenerate(planets, saves, cache, work, data_dir, run, *, public_dir=None, candidate=None, fetch_only=False):
    """Build all requested outputs before replacing any of them, including pictures (#1448)."""
    if not fetch_only and (MELTING in planets or _water(planets)) and public_dir is None:
        raise ValueError("building pictures needs public_dir")
    selected = selection(planets, candidate)
    if selected:
        earth.resolve(selected, cache, work)
    if fetch_only:
        return
    if SEA_LEVEL in selected:
        # This target has no scenario builder. Exercise the worker loader before installing (#1448).
        from app import persistence

        persistence.load_world_bytes((work / selected[SEA_LEVEL] / earth.RAW).read_bytes())
    for command in plan(planets, selected, work):
        run(command, ROOT / "frontend" if command[0] == "node" else ROOT)
    _check_outputs(planets, selected, work)
    files = _outputs(planets, selected, work, saves, data_dir, public_dir)
    for _, destination in files:
        destination.parent.mkdir(parents=True, exist_ok=True)
    _replace_together(files)
    if MELTING in planets:
        for old in (public_dir / "melting-lesson").glob("planet-*.jpg"):
            if all(old != destination for _, destination in files):
                old.unlink()


def generate_made_up(out: Path) -> None:
    from app import persistence
    from app.world import generate_world

    options = {key: value for key, value in MADE_UP.items() if key != "seed"}
    out.write_bytes(persistence.save_world_bytes(generate_world(MADE_UP["seed"], **options)))


def follow_up(planets: list[str], saves: Path) -> str:
    """What is left to do by hand."""
    lines = ["Done. Left to do:"]
    for target, version in selection(planets).items():
        lines.append(f"  {target} inputs: {saves / target / version}")
    for target, name in ((MELTING, MELTING_SAVE), ("made_up", SETTLED_SAVES["made_up"])):
        if target in planets:
            lines.append(f'  after approval, archive with bin/b2_saves.py push "{saves / name}" --note "lesson worlds rebuilt"')
    if SEA_LEVEL in planets:
        lines.append(f"  verify and deploy {earth.RAW} (docs/hosting.md)")
    tests = ["unit_tests/test_lesson_melting.py"] if MELTING in planets else []
    if ICE_SEA in planets:
        tests.append("unit_tests/test_lesson_ice_sea*.py")
    if _water(planets):
        tests += ["unit_tests/test_lesson_water.py", "unit_tests/test_lesson_water_map.py"]
    if tests:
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
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE, help="verified lesson save cache")
    modes = ap.add_mutually_exclusive_group()
    modes.add_argument("--fetch-only", action="store_true", help="warm the verified Earth cache only")
    modes.add_argument("--candidate", help="test a registered Earth ID in an isolated directory")
    modes.add_argument("--new-etopo", action="store_true", help="prepare a new unpublished Earth in --out-dir")
    ap.add_argument("--out-dir", type=Path, help="new directory for an isolated candidate")
    ap.add_argument("--dry-run", action="store_true", help="print the steps and run nothing")
    ap.add_argument("--generate-made-up", type=Path, help=argparse.SUPPRESS)  # one step of the plan
    args = ap.parse_args()
    if args.generate_made_up:
        generate_made_up(args.generate_made_up)
        return 0
    planets = [planet for planet in TARGETS if not args.only or planet in args.only]
    if args.candidate is not None and (len(planets) != 1 or planets[0] not in earth.TARGETS):
        ap.error("--candidate requires one --only Earth target")
    if (args.candidate is not None or args.new_etopo) != (args.out_dir is not None):
        ap.error("--out-dir is required and exclusive to --candidate or --new-etopo")
    if args.new_etopo and args.only:
        ap.error("--new-etopo prepares inputs only")
    if args.dry_run:
        if args.new_etopo:
            print("Prepare fresh NOAA grids and settle Earth in", args.out_dir)
            return 0
        selected = selection(planets, args.candidate)
        for item in selected.items():
            print("Resolve", *item)
        if not args.fetch_only:
            for command in plan(planets, selected, Path("<work>")):
                print(" ".join(command))
        return 0
    if _dirty():
        print("FAIL: commit the changes in backend/ and bin/ first. The datasets record their revision.")
        return 1
    saves, data, public = args.saves_dir, lesson_water.DATA_DIR, ROOT / "frontend" / "public"
    if args.out_dir:
        out = args.out_dir.resolve()
        out.mkdir(parents=True, exist_ok=False)
        if args.new_etopo:
            earth.prepare(out)
            return 0
        saves, data, public = out / "saves", out / "data", out / "public"
    with tempfile.TemporaryDirectory(prefix="lesson-worlds-") as work:
        regenerate(planets, saves, args.cache_dir, Path(work), data, _run, public_dir=public,
                   candidate=args.candidate, fetch_only=args.fetch_only)
    if args.out_dir:
        print("Candidate only:", args.out_dir)
    elif not args.fetch_only:
        print(follow_up(planets, saves))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
