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

from app import contact_fronts, cross_section, geometry, lesson_melting, persistence, plumes, render_image, slabs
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


def test_verify_checks_the_picture_file_it_is_given(builder, built, small_save, monkeypatch, tmp_path):
    dataset, out = built
    _pass_every_site(monkeypatch)
    sha = hashlib.sha256(small_save).hexdigest()
    args = (persistence.load_world_bytes(small_save), sha, out / "melting_lesson.json", tmp_path, None)
    copy_of = tmp_path / "elsewhere.jpg"
    copy_of.write_bytes((out / "pictures" / dataset["picture"]["file"]).read_bytes())
    assert builder.verify(*args, copy_of) == []
    copy_of.write_bytes(b"other")
    assert any("picture" in line for line in builder.verify(*args, copy_of))


def test_a_save_off_the_schedule_is_refused(builder, built, small_save):
    world = persistence.load_world_bytes(small_save)
    assert builder.provenance(world) == {"seed": 3, "steps_myr": 1}
    world.steps_taken = 2  # the same elapsed time in two steps
    with pytest.raises(ValueError, match="not 1 Myr each"):
        builder.provenance(world)
    world.steps_taken, world.simulate_climate_biomes = 1, True
    with pytest.raises(ValueError, match="plates only"):
        builder.provenance(world)


def test_verify_takes_the_step_count_from_the_save(builder, built, small_save, monkeypatch, tmp_path):
    dataset, out = built
    _pass_every_site(monkeypatch)
    edited = copy.deepcopy(dataset)
    edited["source"]["steps_myr"] = 60
    edited["fingerprints"]["content"] = lesson_melting.content_fingerprint(edited)
    path = tmp_path / "edited.json"
    path.write_text(json.dumps(edited))
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps(sections.approval_record(3, 60, dataset["sites"])))
    found = builder.verify(persistence.load_world_bytes(small_save), hashlib.sha256(small_save).hexdigest(), path,
                           out / "pictures", approved)
    assert any("steps_myr" in line and "approved" in line for line in found)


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


def _trench_of(dataset):
    return next(site for site in dataset["sites"] if site["kind"] == "trench")


@pytest.mark.parametrize("damage,message", [
    (lambda d: d.__setitem__("schema_version", 2), "schema version"),
    (lambda d: d.__setitem__("schema_version", True), "schema version"),
    (lambda d: d.__setitem__("engine_revision", ""), "engine_revision"),
    (lambda d: d["fingerprints"].pop("engine_input"), "engine fingerprint"),
    (lambda d: d["source"].pop("steps_myr"), "step count"),
    (lambda d: d["sites"][0]["profile"].__setitem__("temperature_c", [1.0]), "temperature or melting"),
    (lambda d: d["sites"][0]["profile"]["surface_depth_km"].pop(), "different lengths"),
    (lambda d: d["sites"][0].__setitem__("guided", False), "exactly one guided"),
    (lambda d: d["sites"][0]["button"].__setitem__("x_pct", 140.0), "button"),
    (lambda d: d["picture"].__setitem__("file", "planet.jpg"), "checksum"),
    (lambda d: d["guide"].__setitem__("source", "model"), "lesson's own"),
    (lambda d: d["guide"].pop("hot_rock_depth_km"), "all its depths"),
    (lambda d: d["picture"].pop("width"), "no size"),
    (lambda d: d["source"].__setitem__("Melt_fraction", 0.1), "temperature or melting"),
    (lambda d: _trench_of(d).pop("target_x_km"), "marker range"),
    (lambda d: _trench_of(d).__setitem__("marker_max_km", -10.0), "marker range"),
    (lambda d: _trench_of(d).__setitem__("marker_max_km", 5000.0), "marker range"),
    (lambda d: _trench_of(d)["slab"]["distance_km"].__setitem__(1, -1.0), "doubles back"),
    (lambda d: d["sites"][0]["profile"]["distance_km"].__setitem__(1, -999.0), "doubles back"),
    (lambda d: _trench_of(d)["slab"].update(distance_km=[], top_depth_km=[]), "incomplete sinking plate"),
    (lambda d: _trench_of(d)["slab"].__setitem__("thickness_km", 0.0), "no sinking plate"),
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


def test_a_ridge_opens_the_way_the_model_classes_it(small_save, monkeypatch):
    monkeypatch.setattr(sections, "check_ridge", lambda *a, **k: None)
    world = persistence.load_world_bytes(small_save)
    built = [(front, a, b, sections.ridge_candidate(world, front, a, b)[0])
             for front, a, b, _ in sections._active_fronts(world, "divergent")]
    sites = [entry for entry in built if entry[3] is not None]
    assert sites
    for front, plate_a, plate_b, site in sites:
        centre = geometry.latlon_to_xyz(np.radians(site["lat_deg"]), np.radians(site["lon_deg"]))
        direction = sections.unit_tangent(centre, front.normal)
        assert contact_fronts._boundary_class(plate_a, plate_b, centre, direction) == "divergent"
        assert site["opening_cm_per_yr"] > 0


def test_a_ridge_without_its_own_two_plates_on_the_section_is_refused(small_save, monkeypatch):
    # With every other rule off, only the ownership rule can refuse it.
    monkeypatch.setattr(sections, "check_ridge", lambda *a, **k: None)
    world = persistence.load_world_bytes(small_save)
    front, plate_a, plate_b, _ = next(iter(sections._active_fronts(world, "divergent")))
    stranger = next(p for p in world.plates if p.plate_id not in front.plate_ids and p.node_count())
    site, reason = sections.ridge_candidate(world, front, stranger, plate_b)
    assert site is None and "own two plates" in reason


def test_raising_the_sea_and_the_land_together_changes_no_section(small_save, monkeypatch):
    world = persistence.load_world_bytes(small_save)
    centre, direction = np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0])
    before = sections.sample(world, centre, direction, sections.OPEN_WINDOW_KM)
    real = cross_section._sample_fields

    def raised(world, points):
        fields, continental, node_xyz = real(world, points)
        return {**fields, "elevation": fields["elevation"] + 300.0}, continental, node_xyz

    monkeypatch.setattr(cross_section, "_sample_fields", raised)
    world.sea_level_m += 300.0
    after = sections.sample(world, centre, direction, sections.OPEN_WINDOW_KM)
    for name in ("surface_depth_km", "crust_base_depth_km", "plate_base_depth_km"):
        np.testing.assert_allclose(getattr(after, name), getattr(before, name), atol=1e-9)


def test_buttons_fall_within_2_px_of_the_point_on_the_picture():
    """The elevation map fits the points it draws, the buttons the whole sphere (#1219 plan v2.1), checked on the
    lattice the builder's node density draws."""
    world = generate_world(3, num_plates=8, node_density=4.0, climate_density=0.5, fluid_density=0.5)
    width, height = sections.PICTURE_SIZE
    rotation = np.eye(3)
    projection = sections.PICTURE_PROJECTION
    grid = render_image._render_grid_arrays(world, projection, rotation, False, include_surface_ice=True, smooth_sea_ice=True)
    drawn = [grid[0]]
    for plate in world.plates:
        info = render_image._plate_tectonics(projection, plate, rotation)
        drawn += [info["boundary"]] if len(info["boundary"]) else []
        drawn += [info["pole"][None, :]] if info["pole"] is not None else []
    padding = render_image.PADDING_PX * width / render_image.REFERENCE_WIDTH_PX
    fit = render_image._fit_view(np.concatenate(drawn), width, height, padding)
    for lat, lon in ((0.0, 0.0), (80.0, 0.0), (-80.0, 170.0), (45.0, -170.0), (0.0, 179.0)):
        point = geometry.latlon_to_xyz(np.radians(lat), np.radians(lon))
        on_map = render_image._to_pixels(*fit, render_image._project_points(projection, point[None, :]))[0]
        button = sections.button_position(point)
        assert abs(button["x_pct"] * width / 100.0 - on_map[0]) <= 2.0, (lat, lon)
        assert abs(button["y_pct"] * height / 100.0 - on_map[1]) <= 2.0, (lat, lon)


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


# --- the committed dataset --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def committed():
    return lesson_melting.load()


def _guided(dataset):
    return {site["kind"]: site for site in dataset["sites"] if site["guided"]}


def test_the_committed_data_was_extracted_by_the_current_code(committed):
    # A failure here means a fingerprinted file changed: re-extract from the pinned save and commit the result.
    assert committed["fingerprints"]["engine_input"] == lesson_melting.engine_input_fingerprint(ROOT)


def test_the_committed_guided_places_pass_the_site_rules(committed):
    guided = _guided(committed)
    ridge, trench, hotspot = guided["ridge"], guided["trench"], guided["hotspot"]
    assert ridge["gates"]["length_km"] >= sections.RIDGE_MIN_LENGTH_KM
    assert ridge["gates"]["axis_base_km"] <= sections.RIDGE_MAX_AXIS_BASE_KM
    low, high = sections.RIDGE_OPENING_CM_PER_YR
    assert low <= ridge["opening_cm_per_yr"] <= high
    hot_rock = committed["guide"]["hot_rock_depth_km"]
    assert hot_rock - trench["gates"]["upper_base_at_target_km"] >= sections.GAP_ABOVE_HOT_ROCK_KM
    slab = trench["slab"]
    below = np.interp(trench["target_x_km"], slab["distance_km"], slab["top_depth_km"]) - hot_rock
    assert below * np.cos(np.radians(45.0)) >= sections.GAP_BELOW_HOT_ROCK_KM
    assert trench["closing_cm_per_yr"] >= sections.TRENCH_MIN_CLOSING_CM_PER_YR
    assert hotspot["gates"]["front_km"] >= sections.HOTSPOT_MIN_FRONT_KM
    assert hotspot["gates"]["peak_depth_km"] > 0.0
    assert hotspot["gates"]["peak_base_km"] <= sections.HOTSPOT_MAX_BASE_KM


def test_the_engine_constants_the_text_relies_on_are_unchanged():
    # The page says the sinking plate is 100 km down about 105 km from this trench: that is the ocean-floor angle.
    assert slabs.DIP_SHALLOW_OCEANIC_DEG == 42.5


def test_the_committed_picture_matches_its_name_and_budget(committed):
    picture = committed["picture"]
    data = (ROOT / "frontend" / "public" / "melting-lesson" / picture["file"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == picture["sha256"]
    assert len(data) <= 200 * 1024


@pytest.mark.parametrize("damage, message", [
    (lambda d: d["guide"].update(hot_rock_depth_km=120.0), "curve with water"),
    (lambda d: next(s for s in d["sites"] if s["kind"] == "trench")["slab"]["top_depth_km"].reverse(), "doubles back"),
])
def test_the_loader_refuses_what_the_page_could_not_compute(committed, damage, message):
    dataset = copy.deepcopy(committed)
    damage(dataset)
    with pytest.raises(lesson_melting.MeltingDataUnavailable, match=message):
        lesson_melting.validate(dataset)


def test_unequal_steps_that_add_up_are_refused(builder, small_save):
    world = persistence.load_world_bytes(small_save)
    first = world.stats_history[0]
    world.steps_taken, world.elapsed_years = 2, 2.0e6
    world.stats_history = [first, {**first, "elapsed_years": 5.0e5}, {**first, "elapsed_years": 2.0e6}]
    with pytest.raises(ValueError, match="1 Myr"):
        builder.provenance(world)
    world.stats_history[1] = {**first, "elapsed_years": 1.0e6}
    assert builder.provenance(world)["steps_myr"] == 2

