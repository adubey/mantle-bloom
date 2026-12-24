#!/usr/bin/env python3
"""Rebuild every lesson's pre-generated world, and what is built from it, in one run (#1220).

Run it when the Earth ETOPO map changes, or when an engine change asks for the water lesson's datasets to be rebuilt:

  python3 bin/compute_budget.py check --run sim --gb 3
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py              # everything
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --new-etopo  # download ETOPO again first
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --only made_up
  backend/.venv/bin/python bin/debug/regenerate_lesson_worlds.py --dry-run    # print the steps, run nothing

For a new ETOPO release, change `ETOPO_BED_URL` and `ETOPO_SURFACE_URL` in `build_earth_save.py` first and pass
`--new-etopo`: the downloaded files are cached by name, so without it the old map would be read again.

What it rebuilds:

- `earth`: the Earth save the sea-level lesson serves, the settled save, and `water_lesson.json`.
- `made_up`: the made-up planet's settled save (generated from `MADE_UP` below) and `water_lesson_made_up.json`.
- both planets' still pictures on the water lesson's opening screen.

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
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import lesson_params, lesson_water  # noqa: E402

DEBUG = ROOT / "bin" / "debug"
DEFAULT_SAVES = Path.home() / "Documents" / "Mantle-Bloom Saves"
DEFAULT_CACHE = Path.home() / "mantle-bloom-captures" / "issue1154"  # build_earth_save.py's own default
ETOPO_FILES = ("ETOPO_2022_v1_60s_N90W180_bed.tif", "ETOPO_2022_v1_60s_N90W180_surface.tif")

# The made-up planet: generated at the Earth save's node density, with no groundwater bypass (Earth has none), from a
# seed whose world meets the lesson's rules (25 to 45% land; every stop's build converges; #1220).
MADE_UP = {"seed": 2095303944, "node_density": 4.0, "land_fraction": 0.3, "groundwater_share": 0.0}

SETTLED_SAVES = {"earth": "earth-etopo2022-settled.bloom", "made_up": f"made-up-seed{MADE_UP['seed']}-d4-settled.bloom"}


def source_save(planet: str) -> str:
    """The name of the save a planet is settled from. Earth's is also the sea-level lesson's, so it is kept."""
    return lesson_params.LESSON_SAVE_FILES["sea-level"] if planet == "earth" else "made-up-start.bloom"


def kept_saves(planets: list[str]) -> list[str]:
    """The saves a run leaves in the saves directory."""
    sea_level = [source_save("earth")] if "earth" in planets else []
    return sea_level + [SETTLED_SAVES[planet] for planet in planets]


def plan(planets: list[str], cache: Path, work: Path) -> list[list[str]]:
    """The commands that build each planet's saves and dataset into `work`, in order."""
    python = sys.executable
    commands = []
    for planet in planets:
        source = work / source_save(planet)
        settled = work / SETTLED_SAVES[planet]
        if planet == "earth":
            commands.append([python, str(DEBUG / "build_earth_save.py"), "--out", str(source), "--cache-dir", str(cache)])
        else:
            commands.append([python, str(Path(__file__).resolve()), "--generate-made-up", str(source)])
        commands.append([python, str(DEBUG / "settle_water_world.py"), "--save", str(source), "--out", str(settled),
                         "--history", str(work / f"{settled.stem}.settle.json")])
        commands.append([python, str(DEBUG / "build_water_lesson.py"), "--save", str(settled), "--build",
                         "--planet", planet, "--out", str(work / lesson_water.PLANET_FILES[planet])])
    return commands


def regenerate(planets: list[str], saves: Path, cache: Path, work: Path, data_dir: Path, run) -> None:
    """Run the plan, then install the saves and datasets and repaint the pictures. `run(command, cwd)` raises on failure."""
    for command in plan(planets, cache, work):
        run(command, ROOT)
    saves.mkdir(parents=True, exist_ok=True)
    for name in kept_saves(planets) + [f"{Path(SETTLED_SAVES[planet]).stem}.settle.json" for planet in planets]:
        shutil.move(work / name, saves / name)
    for planet in planets:
        shutil.copyfile(work / lesson_water.PLANET_FILES[planet], data_dir / lesson_water.PLANET_FILES[planet])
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
    lines.append("  cd backend && .venv/bin/python -m pytest unit_tests/test_lesson_water.py unit_tests/test_lesson_water_map.py")
    lines.append("  cd frontend && npm test   # text or tests that quote the old numbers fail here")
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
    ap.add_argument("--only", choices=lesson_params.WATER_PLANETS, action="append", help="one planet (repeatable); default: all")
    ap.add_argument("--saves-dir", type=Path, default=DEFAULT_SAVES)
    ap.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE, help="where the ETOPO downloads are cached")
    ap.add_argument("--new-etopo", action="store_true", help="delete the cached ETOPO files so they are downloaded again")
    ap.add_argument("--dry-run", action="store_true", help="print the steps and run nothing")
    ap.add_argument("--generate-made-up", type=Path, help=argparse.SUPPRESS)  # one step of the plan
    args = ap.parse_args()
    if args.generate_made_up:
        generate_made_up(args.generate_made_up)
        return 0
    planets = [planet for planet in lesson_params.WATER_PLANETS if not args.only or planet in args.only]
    if args.dry_run:
        for command in plan(planets, args.cache_dir, Path("<work>")):
            print(" ".join(command))
        return 0
    if _dirty():
        print("FAIL: commit the changes in backend/ and bin/ first; the datasets record the revision they came from")
        return 1
    if args.new_etopo and "earth" in planets:
        for name in ETOPO_FILES:
            (args.cache_dir / name).unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(prefix="lesson-worlds-") as work:
        regenerate(planets, args.saves_dir, args.cache_dir, Path(work), lesson_water.DATA_DIR, _run)
    print(follow_up(planets, args.saves_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
