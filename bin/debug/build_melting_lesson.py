#!/usr/bin/env python3
"""Build and check the data for the "Three ways to melt rock" lesson (#1219).

  backend/.venv/bin/python bin/debug/build_melting_lesson.py --make-world <save.bloom> --seed N --steps 60
  backend/.venv/bin/python bin/debug/build_melting_lesson.py --preview <out.png> --save <save.bloom>
  backend/.venv/bin/python bin/debug/build_melting_lesson.py --build --save <save.bloom>
  backend/.venv/bin/python bin/debug/build_melting_lesson.py --verify --save <save.bloom>

The world is stepped with plates only (no climate, water or erosion): the lesson draws nothing that depends on
them. `--build` writes `melting_lesson.json` and the map picture; `--approved` on `--verify` also holds the
build to the sites the owner approved. `regenerate_lesson_worlds.py` runs all of this for a release rebuild.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import math
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from app import lesson_dataset, lesson_melting, persistence, render_image  # noqa: E402
from app import lesson_melting_sections as sections  # noqa: E402
from app.world import generate_world, step_world  # noqa: E402

DEFAULT_PICTURE_DIR = ROOT / "frontend" / "public" / "melting-lesson"
# How every candidate world is generated. The lesson's own seed and step count are in regenerate_lesson_worlds.py.
WORLD_OPTIONS = {"node_density": 4.0, "land_fraction": 0.3, "climate_density": 0.5, "fluid_density": 0.5}
JPEG_QUALITY = 82
TOLERANCE = 1e-9


def make_world(seed: int, steps_myr: int):
    world = generate_world(seed, **WORLD_OPTIONS)
    world.simulate_climate_biomes = False
    started = time.time()
    for step in range(steps_myr):
        step_world(world, 1_000_000.0)
        if (step + 1) % 5 == 0:
            print(f"  {step + 1}/{steps_myr} Myr, {time.time() - started:.0f} s, peak RSS {_peak_rss_gb():.2f} GB", flush=True)
    return world


def _peak_rss_gb() -> float:
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (1e9 if sys.platform == "darwin" else 1e6)


def picture_bytes(world) -> bytes:
    """The planet as a JPEG with no words in it."""
    png = render_image.render_png(world, sections.PICTURE_PROJECTION, "elevation", *sections.PICTURE_SIZE)
    out = io.BytesIO()
    Image.open(io.BytesIO(png)).convert("RGB").save(out, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def extract(world) -> list[dict]:
    return sections.select_sites(sections.candidates(world))


def provenance(world) -> dict:
    """The seed and step count a save was made with. Refuses a save off the lesson's schedule: plates only, 1 Myr
    steps. Elapsed time alone would take 30 steps of 2 Myr for 60 of 1 Myr."""
    if world.simulate_climate_biomes:
        raise ValueError("the save was not stepped with plates only")
    # Each step leaves a row in the history, so this sees unequal steps that happen to add up.
    times = [row["elapsed_years"] for row in world.stats_history]
    if (len(times) != world.steps_taken + 1 or not math.isclose(times[-1], world.elapsed_years)
            or not all(math.isclose(b - a, 1e6) for a, b in zip(times, times[1:]))):
        raise ValueError(f"the save's {world.steps_taken} steps over {world.elapsed_years:g} years were not 1 Myr each")
    return {"seed": int(world.seed), "steps_myr": int(world.steps_taken)}


def build_dataset(world, save_name: str, save_sha: str, picture: bytes, revision: str) -> dict:
    digest = hashlib.sha256(picture).hexdigest()
    width, height = sections.PICTURE_SIZE
    dataset = {
        "schema_version": lesson_melting.SCHEMA_VERSION,
        "id": "melting-lesson",
        "engine_revision": revision,
        "prepared": {"date": datetime.date.today().isoformat()},
        "source": {
            "source": "model", "save_name": save_name, "sha256": save_sha, **provenance(world),
            "node_density": float(world.node_density),
            "plates_only": True,
        },
        "guide": sections.guide_block(),
        "sites": extract(world),
        "picture": {"file": lesson_melting.picture_name(digest), "sha256": digest, "width": width, "height": height},
    }
    dataset["fingerprints"] = {
        "engine_input": lesson_melting.engine_input_fingerprint(ROOT),
        "content": lesson_melting.content_fingerprint(dataset),
    }
    lesson_melting.validate(dataset)
    return dataset


def write(dataset: dict, picture: bytes, out: Path, picture_dir: Path) -> None:
    text = json.dumps(dataset, separators=(",", ":"), sort_keys=True, allow_nan=False) + "\n"
    if len(text) > lesson_melting.MAX_BYTES:
        raise ValueError(f"dataset is {len(text)} bytes; the budget is {lesson_melting.MAX_BYTES}")
    picture_dir.mkdir(parents=True, exist_ok=True)
    (picture_dir / dataset["picture"]["file"]).write_bytes(picture)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)


def differences(a, b, path: str = "") -> list[str]:
    """Where two datasets differ: numbers to 1e-9, everything else exactly."""
    number = (int, float)
    if isinstance(a, number) and isinstance(b, number) and not isinstance(a, bool) and not isinstance(b, bool):
        return [] if math.isclose(a, b, rel_tol=TOLERANCE, abs_tol=TOLERANCE) else [f"{path}: {a} != {b}"]
    if isinstance(a, dict) and isinstance(b, dict) and a.keys() == b.keys():
        return [d for key in a for d in differences(a[key], b[key], f"{path}.{key}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f"{path}[{i}]")]
    return [] if type(a) is type(b) and a == b else [f"{path}: differs"]


def verify(world, save_sha: str, dataset_path: Path, picture_dir: Path, approved: Path | None,
           picture_file: Path | None = None) -> list[str]:
    committed = lesson_melting.load(dataset_path)
    found: list[str] = []
    if committed["source"]["sha256"] != save_sha:
        found.append("the save is not the one the dataset was built from")
    made = provenance(world)
    rebuilt = {"sites": extract(world), "guide": sections.guide_block(), **made}
    found += differences({"sites": committed["sites"], "guide": committed["guide"],
                          **{key: committed["source"][key] for key in made}}, rebuilt)
    picture = picture_file or picture_dir / committed["picture"]["file"]
    if not picture.is_file() or hashlib.sha256(picture.read_bytes()).hexdigest() != committed["picture"]["sha256"]:
        found.append(f"picture {picture.name} is missing or does not match its checksum")
    if not lesson_dataset.is_current(committed, lesson_melting.engine_input_fingerprint(ROOT)):
        found.append("engine files changed. Verify with bin/debug/verify_lesson_data.py or rebuild from the pinned save")
    if approved is not None:
        # The seed and step count come from the save itself, not from what the dataset says about it.
        record = sections.approval_record(made["seed"], made["steps_myr"], committed["sites"])
        found += sections.approval_differences(json.loads(approved.read_text()), record, sections.radius_m(world) / 1000.0)
    return found


# --- the owner's preview --------------------------------------------------------------------------

PX_PER_KM = 2
DEPTH_KM = 200
MARGIN = 40


def _panel(site: dict) -> Image.Image:
    """One section at true scale: the same kilometres across and down."""
    profile = site["profile"]
    x = profile["distance_km"]
    width = int((x[-1] - x[0]) * PX_PER_KM) + 2 * MARGIN
    image = Image.new("RGB", (width, DEPTH_KM * PX_PER_KM + 2 * MARGIN), (248, 246, 240))
    draw = ImageDraw.Draw(image)

    def at(distance: float, depth: float) -> tuple[float, float]:
        return MARGIN + (distance - x[0]) * PX_PER_KM, MARGIN + depth * PX_PER_KM

    def band(top: list, bottom: list, colour: tuple) -> None:
        draw.polygon([at(a, d) for a, d in zip(x, top)] + [at(a, d) for a, d in zip(x[::-1], bottom[::-1])], fill=colour)

    band([0.0] * len(x), profile["surface_depth_km"], (150, 196, 224))
    band(profile["surface_depth_km"], profile["crust_base_depth_km"], (96, 112, 128))
    band(profile["crust_base_depth_km"], profile["plate_base_depth_km"], (130, 160, 150))
    if "slab" in site:
        _draw_slab(image, site["slab"], at, x)
        draw = ImageDraw.Draw(image)
        hot_x, hot_y = at(site["target_x_km"], sections.HOT_ROCK_DEPTH_KM)
        draw.ellipse((hot_x - 6, hot_y - 6, hot_x + 6, hot_y + 6), fill=(230, 80, 40))
    else:
        draw.line((at(0.0, sections.RISE_START_DEPTH_KM), at(0.0, float(profile["plate_base_depth_km"][len(x) // 2]))),
                  fill=(230, 80, 40), width=3)
    for depth in range(0, DEPTH_KM + 1, 50):
        draw.line((MARGIN - 6, at(x[0], depth)[1], MARGIN, at(x[0], depth)[1]), fill=(0, 0, 0))
        draw.text((4, at(x[0], depth)[1] - 5), str(depth), fill=(0, 0, 0))
    for distance in range(int(x[0]), int(x[-1]) + 1, 100):
        draw.text((at(distance, DEPTH_KM)[0] - 8, at(distance, DEPTH_KM)[1] + 8), str(distance), fill=(0, 0, 0))
    draw.text((MARGIN, 8), f"{site['id']} (guided)   depth and distance in km, same scale", fill=(0, 0, 0))
    return image


def _draw_slab(image: Image.Image, slab: dict, at, x: list) -> None:
    """The sinking plate at its true thickness, clipped to the plot."""
    top_x, top_depth = np.array(slab["distance_km"]), np.array(slab["top_depth_km"])
    under_x, under_depth = sections.lower_face(top_x, top_depth, slab["thickness_km"])
    outline = [at(a, d) for a, d in zip(top_x, top_depth)] + [at(a, d) for a, d in zip(under_x[::-1], under_depth[::-1])]
    layer = image.copy()
    ImageDraw.Draw(layer).polygon(outline, fill=(46, 134, 193))
    left, top = (int(v) for v in at(x[0], 0.0))
    right, bottom = (int(v) for v in at(x[-1], DEPTH_KM))
    box = (left, top, right + 1, bottom + 1)
    image.paste(layer.crop(box), box)


def preview(sites: list[dict]) -> Image.Image:
    panels = [_panel(site) for site in sites if site["guided"]]
    image = Image.new("RGB", (max(p.width for p in panels), sum(p.height for p in panels)), (248, 246, 240))
    top = 0
    for panel in panels:
        image.paste(panel, (0, top))
        top += panel.height
    return image


# --- command line ---------------------------------------------------------------------------------


def _git_revision() -> str:
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def _engine_dirty() -> bool:
    status = subprocess.run(["git", "status", "--porcelain", "--", "backend", "bin"], cwd=ROOT, capture_output=True, text=True, check=True)
    # The dataset being written is not one of its own inputs.
    return any(not line.endswith("data/melting_lesson.json") for line in status.stdout.splitlines())


def _args() -> argparse.Namespace:
    # No abbreviations: `--picture` must never be read as `--picture-dir`.
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                 allow_abbrev=False)
    action = ap.add_mutually_exclusive_group(required=True)
    action.add_argument("--make-world", type=Path, help="generate and step a world, and save it here")
    action.add_argument("--preview", type=Path, help="draw the three guided sections of --save here")
    action.add_argument("--build", action="store_true", help="write the dataset and picture from --save")
    action.add_argument("--verify", action="store_true", help="check the dataset and picture against --save")
    ap.add_argument("--save", type=Path)
    ap.add_argument("--seed", type=int, help="with --make-world: the planet's seed")
    ap.add_argument("--steps", type=int, help="with --make-world: how many 1 Myr steps")
    ap.add_argument("--dataset", type=Path, default=lesson_melting.DATA_PATH)
    ap.add_argument("--picture-dir", type=Path, default=DEFAULT_PICTURE_DIR)
    ap.add_argument("--picture", type=Path, help="with --verify: this picture file, not the one in --picture-dir")
    ap.add_argument("--approved", type=Path, help="with --verify: the approved sites; with --preview: write them here")
    args = ap.parse_args()
    if args.make_world is None and args.save is None:
        ap.error("--save is required")
    if args.make_world is not None and (args.seed is None or args.steps is None):
        ap.error("--make-world needs --seed and --steps")
    return args


def main() -> int:
    args = _args()
    if args.make_world:
        world = make_world(args.seed, args.steps)
        args.make_world.parent.mkdir(parents=True, exist_ok=True)
        args.make_world.write_bytes(persistence.save_world_bytes(world))
        print(f"wrote {args.make_world} ({args.make_world.stat().st_size / 1e6:.1f} MB)")
        return 0
    if args.build and _engine_dirty():
        print("FAIL: commit the changes in backend/ and bin/ first; the dataset records the revision it came from")
        return 1
    save_bytes = args.save.read_bytes()
    sha = hashlib.sha256(save_bytes).hexdigest()
    world = persistence.load_world_bytes(save_bytes)
    print(f"save {args.save.name} sha256 {sha}")
    if args.preview:
        sites = extract(world)
        args.preview.parent.mkdir(parents=True, exist_ok=True)
        preview(sites).save(args.preview)
        print(json.dumps([{k: site[k] for k in ("id", "guided", "gates")} for site in sites], indent=1))
        if args.approved:
            record = sections.approval_record(**provenance(world), sites=sites)
            args.approved.parent.mkdir(parents=True, exist_ok=True)
            args.approved.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
        return 0
    if args.build:
        picture = picture_bytes(world)
        dataset = build_dataset(world, args.save.name, sha, picture, _git_revision())
        write(dataset, picture, args.dataset, args.picture_dir)
        print(f"wrote {args.dataset} and {dataset['picture']['file']}, peak RSS {_peak_rss_gb():.2f} GB")
        return 0
    found = verify(world, sha, args.dataset, args.picture_dir, args.approved, args.picture)
    for line in found[:40]:
        print("DIFF", line)
    print("reproduced" if not found else f"FAIL: {len(found)} differences")
    return 0 if not found else 1


if __name__ == "__main__":
    raise SystemExit(main())
