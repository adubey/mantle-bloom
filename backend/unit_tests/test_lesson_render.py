"""The lessons' real pictures (#1229, #1219): the sea-level frames and the melting planet, drawn by
`render_image`. The other lesson tests use a stand-in renderer, so a render edit selects only this
file and `test_lesson_hosted.py` among them (#1184)."""

import importlib.util
import io
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from app import geometry, lesson_params, lesson_store, persistence, render_image
from app import lesson_melting_sections as sections
from app.hydroclimate import climate
from app.world import generate_world

from .conftest import climate_enabled

SAVE = lesson_params.LESSON_SAVE_FILES["sea-level"]
BUILDER = Path(__file__).resolve().parents[2] / "bin" / "debug" / "build_melting_lesson.py"


@pytest.fixture(scope="module")
def lesson_dir(tmp_path_factory):
    """A small world with a climate, saved where the store looks for the sea-level lesson."""
    directory = tmp_path_factory.mktemp("lessons")
    with climate_enabled(True):
        world = generate_world(seed=321, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    (directory / SAVE).write_bytes(persistence.save_world_bytes(world, name="lesson test world"))
    return directory


def _lesson(directory):
    return lesson_store.LessonStore(directory, render_png=render_image.render_png).sea_level()


def test_an_answer_depends_only_on_the_level_asked_for(lesson_dir):
    lesson = _lesson(lesson_dir)
    first = {level: lesson.frame(level) for level in (0, 100, -120)}
    fresh = _lesson(lesson_dir)
    # Visit in a different order on a new world: the same level gives the same map and area.
    # (The climate grid used to be built at the first level rendered, so this failed.)
    for level in (-120, 100, 0):
        again = fresh.frame(level)
        assert again.image_base64 == first[level].image_base64, level
        assert again.land_area_km2 == first[level].land_area_km2, level
    assert first[-120].land_area_km2 > first[0].land_area_km2 > first[100].land_area_km2


def test_sea_level_lesson_does_not_recompute_climate_across_frames(lesson_dir, monkeypatch):
    lesson = _lesson(lesson_dir)
    world = lesson._world
    assert climate.climate_availability(world) == "available" and world.climate_cache is not None
    calls = []
    real = climate.compute_climate

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(climate, "compute_climate", counting)
    lesson.frame(0)
    lesson.frame(100)
    assert calls == []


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


def test_the_builder_draws_the_planet_at_the_size_the_buttons_assume(lesson_dir):
    spec = importlib.util.spec_from_file_location("build_melting_lesson", BUILDER)
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    picture = builder.picture_bytes(persistence.load_world_bytes((lesson_dir / SAVE).read_bytes()))
    with Image.open(io.BytesIO(picture)) as image:
        image.load()  # opening reads only the header, so decode the pixels too
        assert image.format == "JPEG" and image.size == sections.PICTURE_SIZE
