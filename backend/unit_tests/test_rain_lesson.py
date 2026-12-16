"""The rain-shadow lesson (#1221): the crest transect, the rain map and the route."""

import base64
import io
import math

import numpy as np
import pytest
from PIL import Image
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_params, lesson_rain, lesson_rain_render, lesson_routes, lesson_store, range_model


def _ridge(n=250, dx=4000.0, crest_row=125, slope=0.0):
    """A straight east-west ridge 3 km high with the given crest line tilt (rows per column)."""
    rows = np.arange(n)[:, None] + 0.0 * np.arange(n)[None, :]
    wiggle = (slope * (np.arange(n)[None, :] - n / 2)).astype(float)
    return 200.0 + 2800.0 * np.exp(-(((rows - crest_row - wiggle) * dx / 40_000.0) ** 2))


def test_winds_snap_to_the_nearer_cross_range_wind_and_reject_nonsense():
    assert [lesson_params.snap_rain_wind(w) for w in (0, 359, 80, 100, 180, 270, -10)] == [0, 0, 0, 180, 180, 180, 0]
    assert lesson_params.snap_rain_wind(90) == 180, "a tie goes to the south wind"
    with pytest.raises(ValueError):
        lesson_params.snap_rain_wind(math.inf)


def test_the_transect_lines_a_tilted_crest_up_where_a_plain_row_average_smears_it():
    height = _ridge(slope=0.25)  # the crest drifts 62 rows across the map
    rain = np.where(np.arange(250)[:, None] < 0, 0.0, 1.0) * np.ones_like(height)
    transect = lesson_rain.crest_transect(height, rain, 4000.0, lesson_rain.WIND_FROM_SOUTH)
    middle = transect.distance_km.index(0.0)
    assert transect.height_m[middle] > 2900, "the crest is at distance 0 in every column"
    assert max(transect.height_m) == transect.height_m[middle]
    assert np.allclose(transect.distance_km, np.arange(-200, 201, 4))
    assert max(height.mean(axis=1)) < 2200, "a plain row average would have blurred the crest"


def test_a_wind_from_the_north_reads_the_map_turned_over_so_upwind_is_still_on_the_left():
    height = _ridge()
    rain = np.zeros_like(height)
    rain[:125] = 0.5  # rain only south of the crest
    south = lesson_rain.crest_transect(height, rain, 4000.0, lesson_rain.WIND_FROM_SOUTH)
    north = lesson_rain.crest_transect(height, rain, 4000.0, lesson_rain.WIND_FROM_NORTH)
    assert south.upwind_mm_per_yr == 500 and south.lee_mm_per_yr == 0
    assert north.upwind_mm_per_yr == 0 and north.lee_mm_per_yr == 500


def test_the_shadow_ratio_is_one_when_there_is_no_upwind_rain_to_compare_with():
    dry = lesson_rain.Transect([0.0], [0], [0], 0, 5)
    assert dry.shadow_ratio == 1.0


def test_the_transect_refuses_a_wind_along_the_range():
    height = _ridge()
    with pytest.raises(ValueError):
        lesson_rain.crest_transect(height, np.zeros_like(height), 4000.0, 90)


def test_the_rain_ramp_is_one_increasing_ramp_of_distinct_colours():
    mm = [stop for stop, _ in lesson_rain_render.RAIN_RAMP]
    assert mm == sorted(mm) and mm[0] == 0
    assert len({rgb for _, rgb in lesson_rain_render.RAIN_RAMP}) == len(mm)
    colors = lesson_rain_render.rain_colors(np.array([0.0, 750.0, 9999.0]))
    assert np.allclose(colors[0], np.array(lesson_rain_render.RAIN_RAMP[0][1]) / 255.0)
    assert np.allclose(colors[2], np.array(lesson_rain_render.RAIN_RAMP[-1][1]) / 255.0), "beyond the ramp keeps its end colour"


def test_turning_the_map_puts_the_upwind_edge_on_the_left_without_mirroring_it():
    grid = np.arange(12).reshape(3, 4)  # row 0 south, column 0 west
    south = lesson_rain_render.turn_for_wind(grid, 180)
    north = lesson_rain_render.turn_for_wind(grid, 0)
    assert list(south[:, 0]) == [0, 1, 2, 3], "from the south: the south row is the left column, west at the top"
    assert list(north[:, 0]) == [11, 10, 9, 8], "from the north: the north row is the left column, east at the top"
    assert south.shape == north.shape == (4, 3)


pytestmark_range = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture(scope="module")
def lesson():
    return lesson_rain.RainLesson()


@pytestmark_range
def test_the_lesson_range_has_a_clear_rain_shadow_under_either_wind(lesson):
    for wind in lesson_rain.WIND_CHOICES:
        run = lesson.run(wind)
        assert run.transect.shadow_ratio < 0.4, f"wind from {wind}: the lee side must be clearly drier"
        assert run.transect.upwind_mm_per_yr > 2 * lesson_rain.RAINFALL_M_PER_YR * 1000 * 0.9 * 0.5


@pytestmark_range
def test_turning_the_wind_moves_the_rain_to_the_other_side_of_the_same_range(lesson):
    south, north = lesson.run(180).transect, lesson.run(0).transect
    middle = south.distance_km.index(0.0)
    assert south.height_m[middle] == north.height_m[middle], "the ground is the same range: one crest"
    wettest_south = south.distance_km[int(np.argmax(south.rain_mm_per_yr))]
    wettest_north = north.distance_km[int(np.argmax(north.rain_mm_per_yr))]
    assert wettest_south < 0 and wettest_north < 0, "the wettest ground is upwind under either wind"


@pytestmark_range
def test_each_wind_is_computed_once_and_the_range_is_not_stepped_again(lesson):
    years = lesson._model.years
    first = lesson.run(180)
    assert lesson.run(180) is first and lesson._model.years == years


@pytestmark_range
def test_the_map_is_a_picture_of_the_range_with_its_crest_marked(lesson):
    run = lesson.run(180)
    image = Image.open(io.BytesIO(base64.b64decode(run.image_base64))).convert("RGB")
    assert image.size == (lesson_rain.GRID_CELLS, lesson_rain.GRID_CELLS)
    pixels = np.asarray(image).astype(int)
    assert (pixels.min(axis=2) > 235).mean() > 0.002, "the white crest line is drawn"
    left, right = pixels[:, :150].mean(axis=(0, 1)), pixels[:, -150:].mean(axis=(0, 1))
    assert left[2] != pytest.approx(right[2], abs=5), "the two sides of the range differ in colour"
    relief = np.asarray(Image.open(io.BytesIO(base64.b64decode(run.relief_base64))).convert("RGB")).astype(int)
    assert relief.shape == pixels.shape
    assert np.abs(relief[..., 0] - relief[..., 2]).max() < 12, "the no-rain map is grey: rain colours are only for rain"


@pytestmark_range
def test_route_returns_the_snapped_answer_and_rejects_nonsense(lesson):
    store = lesson_store.LessonStore(None)
    store._rain = lesson
    app = FastAPI()
    app.include_router(lesson_routes.create_router(store))
    client = TestClient(app)
    reply = client.get("/public/lessons/rain-shadow", params={"wind_from": 10})
    assert reply.status_code == 200
    body = reply.json()
    assert body["wind_from_deg"] == 0 and len(body["distance_km"]) == len(body["rain_mm_per_yr"]) == len(body["height_m"])
    assert body["rain_ramp"][0] == {"mm_per_yr": 0, "rgb": list(lesson_rain_render.RAIN_RAMP[0][1])}
    assert body["relief_base64"] and body["lee_mm_per_yr"] < body["upwind_mm_per_yr"]
    assert "max-age" in reply.headers["cache-control"]
    assert client.get("/public/lessons/rain-shadow", params={"wind_from": "nan"}).status_code == 400
    assert client.get("/public/lessons/rain-shadow", params={"wind_from": "north"}).status_code == 422


def test_hosted_process_validates_and_limits_the_rain_route_before_the_worker(tmp_path, monkeypatch):
    from fastapi import Response

    from app import hosted
    from app.hosted_worker import HostedWorker
    from unit_tests.hosted_test_helpers import checkpoint_fixture

    checkpoint_fixture(tmp_path, monkeypatch)
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.query)
        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    with TestClient(hosted.create_app()) as client:
        assert client.get("/public/lessons/rain-shadow", params={"wind_from": "nan"}).status_code == 400
        assert forwarded == []
        codes = [client.get("/public/lessons/rain-shadow", params={"wind_from": v}).status_code for v in (0, 180, 0)]
        assert codes == [200, 200, 429] and len(forwarded) == 2
