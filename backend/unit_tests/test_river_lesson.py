"""The river-and-base-level lesson (#1217): the base-level control and the lesson's runs."""

import base64
import io
import math

import pytest
from PIL import Image
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_params, lesson_river, lesson_routes, lesson_store, range_model

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture(scope="module")
def lesson():
    return lesson_river.RiverLesson()


def test_outlet_changes_snap_to_the_grid_and_clamp_to_the_range():
    assert lesson_params.snap_river_change(-310) == -300
    assert lesson_params.snap_river_change(1e9) == lesson_params.RIVER_CHANGE_MAX_M
    assert lesson_params.snap_river_change(-1e9) == lesson_params.RIVER_CHANGE_MIN_M
    with pytest.raises(ValueError):
        lesson_params.snap_river_change(math.nan)


def test_base_level_defaults_to_the_old_constant_and_pins_the_edges():
    model = range_model.MountainRange(n=250, seed=2)
    assert model.base_elevation_m == range_model.BASE_ELEVATION_M
    model.set_base_level(-50.0)
    model.step(20_000.0)
    assert float(model.z[0].max()) == -50.0 and float(model.z[-1].min()) == -50.0


def test_base_level_must_be_finite_and_books_its_rock():
    model = range_model.MountainRange(n=250, seed=2)
    with pytest.raises(ValueError):
        model.set_base_level(math.nan)
    before = model.edge_out_m3
    model.set_base_level(300.0)
    assert float(model.z[0].min()) == 300.0
    assert model.edge_out_m3 < before  # rock was added at the edge


def test_a_fall_starts_cutting_inland_in_its_first_step(lesson):
    still, fall = lesson.run(0), lesson.run(-300)
    assert fall.frames[0] == still.frames[0]
    assert any(a < b for a, b in zip(fall.frames[1][1:], still.frames[1][1:]))


def test_the_river_runs_from_its_outlet_upstream(lesson):
    run = lesson.run(0)
    assert run.distance_km[0] == 0.0 and run.distance_km == sorted(run.distance_km)
    assert len(run.distance_km) == len(run.frames[0]) > 20
    assert run.frames[0][0] == lesson_river.OUTLET_ABOVE_SEA_M
    assert len(run.frames) == lesson_river.RESPONSE_STEPS + 1


def test_a_fall_cuts_the_mouth_at_once_and_the_wave_moves_upstream(lesson):
    still, fall = lesson.run(0), lesson.run(-300)
    assert fall.frames[1][0] == lesson_river.OUTLET_ABOVE_SEA_M - 300

    def lowered(k):  # cells whose bed is more than 20 m below the unchanged river
        return sum(1 for a, b in zip(fall.frames[k], still.frames[k]) if b - a > 20)

    assert lowered(2) < lowered(lesson_river.RESPONSE_STEPS)
    assert lowered(lesson_river.RESPONSE_STEPS) > 3
    assert fall.frames[-1][-1] - still.frames[-1][-1] > -20  # the head of the river hasn't felt it


def test_a_rise_drowns_the_river_mouth_then_fills(lesson):
    rise = lesson.run(300)
    assert rise.frames[1][0] == lesson_river.OUTLET_ABOVE_SEA_M + 300
    assert rise.lake_depth_m[1] > 20, "the first step after a rise already sees the new outlet"
    assert max(rise.lake_depth_m) > 20
    assert len(rise.lake_along[1]) == len(rise.distance_km) and max(rise.lake_along[1]) == rise.lake_depth_m[1]
    assert rise.lake_depth_m[-1] < max(rise.lake_depth_m)


def test_each_run_is_computed_once_and_leaves_the_starting_range_alone(lesson):
    first = lesson.run(-200)
    assert lesson.run(-200) is first
    assert lesson.run(0).frames[0] == first.frames[0]


def test_route_returns_the_snapped_run_and_rejects_nonsense(lesson, monkeypatch):
    store = lesson_store.LessonStore(None)
    store._river = lesson
    app = FastAPI()
    app.include_router(lesson_routes.create_router(store))
    client = TestClient(app)
    reply = client.get("/public/lessons/river", params={"change": -290})
    assert reply.status_code == 200
    body = reply.json()
    assert body["change_m"] == -300 and body["step_years"] == 20_000.0
    assert len(body["frames"]) == len(body["lake_depth_m"]) == len(body["lake_along"]) == lesson_river.RESPONSE_STEPS + 1
    assert "max-age" in reply.headers["cache-control"]
    assert client.get("/public/lessons/river", params={"change": "nan"}).status_code == 400
    assert client.get("/public/lessons/river", params={"change": "deep"}).status_code == 422


def test_hosted_process_validates_and_limits_the_river_route_before_the_worker(tmp_path, monkeypatch):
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
        assert client.get("/public/lessons/river", params={"change": "nan"}).status_code == 400
        assert forwarded == []
        codes = [client.get("/public/lessons/river", params={"change": v}).status_code for v in (0, -100, -200)]
        assert codes == [200, 200, 429] and len(forwarded) == 2


def _pixels(encoded: str):
    return Image.open(io.BytesIO(base64.b64decode(encoded))).convert("RGB")


def test_every_step_has_a_north_up_map_and_a_fall_turns_the_cut_river_pink(lesson):
    import numpy as np

    fall, still = lesson.run(-300), lesson.run(0)
    assert len(fall.images) == len(still.images) == lesson_river.RESPONSE_STEPS + 1
    first = np.asarray(_pixels(fall.images[0]))
    assert first.shape[:2] == (lesson_river.GRID_CELLS, lesson_river.GRID_CELLS)

    def pink(image):
        r, g, b = (np.asarray(image)[..., i].astype(int) for i in range(3))
        return int(((r > 220) & (g < 70) & (b > 100) & (b < 190)).sum())

    assert pink(first) == 0, "nothing is cut at the moment of the change"
    assert pink(_pixels(fall.images[-1])) > 100 > pink(_pixels(fall.images[1])) < pink(_pixels(fall.images[6])) < pink(_pixels(fall.images[-1])), "the cut river grows upstream"
    assert pink(_pixels(still.images[-1])) == 0, "the unchanged range has no cut to mark"


def test_the_outlet_is_drawn_at_the_bottom_of_the_map(lesson):
    import numpy as np

    pixels = np.asarray(_pixels(lesson.run(0).images[0])).astype(int)
    white = (pixels > 240).all(axis=2)
    rows = np.nonzero(white)[0]
    assert (white[-14:].sum()) > 30, "the white outlet dot sits in the bottom rows"
    assert rows.size and rows.max() > pixels.shape[0] - 8


def test_the_river_starts_on_the_mountain_and_a_full_fall_ends_at_the_sea(lesson):
    run = lesson.run(-500)
    assert max(run.frames[0]) > 2000, "the head of the river is high on the range"
    assert run.frames[0][0] == 500 and run.frames[1][0] == 0
