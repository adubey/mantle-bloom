"""The melting lesson's prepared data (#1219): the loader's refusals, the builder end to end on a small world,
and the fingerprint's coverage."""

import ast
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pytest

from app import lesson_melting, persistence, plumes
from app import lesson_melting_sections as sections
from app.world import generate_world, step_world

ROOT = Path(__file__).resolve().parents[2]
BUILDER = ROOT / "bin" / "debug" / "build_melting_lesson.py"


@pytest.fixture(scope="module")
def builder():
    spec = importlib.util.spec_from_file_location("build_melting_lesson", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def small_save():
    """A one-step world with a plume in its tail stage."""
    world = generate_world(3, num_plates=8, climate_density=0.5, fluid_density=0.5)
    world.simulate_climate_biomes = False
    step_world(world, 1e6)
    world.mantle_plumes = [plumes.MantlePlume(
        plume_id=7, position=(0.0, 0.0, 1.0), born_years=0.0, tail_flux_m3_per_yr=1.0e8, tail_end_years=5.0e7)]
    return persistence.save_world_bytes(world)


@pytest.fixture(scope="module")
def built(builder, small_save, tmp_path_factory):
    """The builder's output, with the site rules switched off: a small young world cannot meet them all."""
    with pytest.MonkeyPatch.context() as patch:
        _pass_every_site(patch)
        world = persistence.load_world_bytes(small_save)
        picture = builder.picture_bytes(world)
        dataset = builder.build_dataset(world, "small.bloom", hashlib.sha256(small_save).hexdigest(), picture, "abc123")
    out = tmp_path_factory.mktemp("melting")
    builder.write(dataset, picture, out / "melting_lesson.json", out / "pictures")
    return dataset, out


def _pass_every_site(patch):
    for name in ("check_ridge", "check_hotspot"):
        patch.setattr(sections, name, lambda *a, **k: None)
    # Keep only what the site needs to be drawn: a slab that reaches the deepest marker.
    patch.setattr(sections, "check_trench", lambda profile, slab, *a: (
        None if slab.x_at_depth(sections.MARKER_MAX_DEPTH_KM) is not None else "short"))


def test_the_builder_writes_a_dataset_the_loader_accepts(built):
    dataset, out = built
    loaded = lesson_melting.load(out / "melting_lesson.json")
    assert loaded == json.loads(json.dumps(dataset))
    assert [s["kind"] for s in loaded["sites"] if s["guided"]] == ["ridge", "trench", "hotspot"]
    trench = next(s for s in loaded["sites"] if s["kind"] == "trench")
    assert trench["marker_max_km"] > trench["target_x_km"] > 0
    assert (out / "pictures" / loaded["picture"]["file"]).read_bytes()[:2] == b"\xff\xd8"
    assert loaded["source"]["steps_myr"] == 1 and loaded["source"]["seed"] == 3


def test_verify_reproduces_it_and_reports_a_changed_picture(builder, built, small_save, monkeypatch):
    dataset, out = built
    _pass_every_site(monkeypatch)
    sha = hashlib.sha256(small_save).hexdigest()
    args = (persistence.load_world_bytes(small_save), sha, out / "melting_lesson.json", out / "pictures")
    approved = out / "approved.json"
    approved.write_text(json.dumps(sections.approval_record(3, 1, dataset["sites"])))
    assert builder.verify(*args, approved) == []
    approved.write_text(json.dumps(sections.approval_record(3, 2, dataset["sites"])))
    assert any("steps_myr" in line for line in builder.verify(*args, approved))
    picture = out / "pictures" / dataset["picture"]["file"]
    original = picture.read_bytes()
    picture.write_bytes(original + b"x")
    try:
        assert any("picture" in line for line in builder.verify(*args, None))
    finally:
        picture.write_bytes(original)


@pytest.mark.parametrize("damage,message", [
    (lambda d: d.__setitem__("schema_version", 2), "schema version"),
    (lambda d: d["sites"][0]["profile"].__setitem__("temperature_c", [1.0]), "temperature or melting"),
    (lambda d: d["sites"][0]["profile"]["surface_depth_km"].pop(), "different lengths"),
    (lambda d: d["sites"][0].__setitem__("guided", False), "exactly one guided"),
    (lambda d: d["sites"][0]["button"].__setitem__("x_pct", 140.0), "button"),
    (lambda d: d["picture"].__setitem__("file", "planet.jpg"), "checksum"),
    (lambda d: d["guide"].__setitem__("source", "model"), "lesson's own"),
])
def test_the_loader_refuses_damaged_data(built, damage, message):
    dataset = copy.deepcopy(built[0])
    damage(dataset)
    with pytest.raises(lesson_melting.MeltingDataUnavailable, match=message):
        lesson_melting.validate(dataset)


def test_the_loader_refuses_a_hand_edit_and_a_missing_file(built, tmp_path):
    dataset = copy.deepcopy(built[0])
    dataset["sites"][0]["lat_deg"] += 1.0
    path = tmp_path / "edited.json"
    path.write_text(json.dumps(dataset))
    with pytest.raises(lesson_melting.MeltingDataUnavailable, match="edited by hand"):
        lesson_melting.load(path)
    with pytest.raises(lesson_melting.MeltingDataUnavailable, match="cannot read"):
        lesson_melting.load(tmp_path / "none.json")


def test_the_loader_does_not_import_the_simulation():
    code = ("import sys\nfrom app import lesson_melting\n"
            "bad = [m for m in ('numpy', 'scipy', 'app.plates', 'app.lesson_melting_sections') if m in sys.modules]\n"
            "print(bad)\nsys.exit(1 if bad else 0)\n")
    result = subprocess.run([sys.executable, "-c", code], cwd=ROOT / "backend", capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def _app_imports(path: Path) -> set[str]:
    """The `backend/app` files a file imports, read from its source."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if not isinstance(node, ast.ImportFrom):
            continue
        module = node.module or ""
        if not node.level and module.split(".")[0] != "app":
            continue
        base = module.split(".") if module else []
        base = ["app", *base] if node.level else base
        for parts in [base] + [base + [alias.name] for alias in node.names]:
            candidate = ROOT / "backend" / Path(*parts).with_suffix(".py")
            if candidate.exists():
                found.add(candidate.relative_to(ROOT).as_posix())
    return found


def _watched_or_excused():
    watched = {p.relative_to(ROOT).as_posix() for p in lesson_melting.lesson_dataset.manifest_files(
        ROOT, lesson_melting.FINGERPRINT_MANIFEST)}
    return watched | set(lesson_melting.EXECUTED_BUT_NOT_FINGERPRINTED)


def test_what_the_extractor_and_builder_import_is_fingerprinted_or_excused():
    sources = (ROOT / "backend" / "app" / "lesson_melting_sections.py", BUILDER)
    missing = set().union(*(_app_imports(p) for p in sources)) - _watched_or_excused()
    assert not missing, f"add to lesson_melting.FINGERPRINT_MANIFEST or excuse with a reason: {sorted(missing)}"


def test_what_loading_and_extracting_runs_is_fingerprinted_or_excused(small_save, monkeypatch):
    _pass_every_site(monkeypatch)
    app = str(ROOT / "backend" / "app")
    called: set[str] = set()

    def profile(frame, event, _arg):
        name = frame.f_code.co_filename
        if event == "call" and name.startswith(app):
            called.add(Path(name).relative_to(ROOT).as_posix())

    sys.setprofile(profile)
    try:
        sections.select_sites(sections.candidates(persistence.load_world_bytes(small_save)))
    finally:
        sys.setprofile(None)
    missing = called - _watched_or_excused()
    assert not missing, f"add to lesson_melting.FINGERPRINT_MANIFEST or excuse with a reason: {sorted(missing)}"


def test_the_hotspot_section_runs_across_the_plates_motion(small_save):
    world = persistence.load_world_bytes(small_save)
    position = np.array([0.0, 0.0, 1.0])
    direction = sections.hotspot_direction(world, position)
    host = next(p for p in world.plates if p.plate_id == plumes._center_host(world.plates, position)[1])
    velocity = np.cross(host.omega, position)
    assert abs(float(direction @ velocity)) < 1e-9 * np.linalg.norm(velocity)
    assert abs(float(direction @ position)) < 1e-12
    equator = np.array([1.0, 0.0, 0.0])
    for plate in world.plates:
        plate.set_omega(np.zeros(3))
    assert sections.bearing_deg(equator, sections.hotspot_direction(world, equator)) == pytest.approx(90.0)
