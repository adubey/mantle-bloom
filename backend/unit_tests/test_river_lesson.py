"""The river-and-base-level lesson (#1217): reshaping the ground at the outlet and the lesson's runs."""

import base64
import io
import math

import numpy as np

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


def test_reshaping_the_ground_sinks_a_smooth_bowl_and_moves_the_outlet():
    model = range_model.MountainRange(n=250, seed=2)
    before = model.z.copy()
    delta = model.reshape_ground(500.0, 0.0, 200.0, -300.0)
    assert delta.min() == pytest.approx(-300.0, abs=5.0)
    assert delta[:, -1].max() == 0.0 and delta[-1].max() == 0.0, "far from the centre nothing moves"
    assert np.abs(np.diff(delta[0])).max() < 15.0, "the slope is gentle: no cliff at the rim or the centre"
    assert np.allclose(model.z, before + delta)
    model.step(20_000.0)
    assert float(model.z[0].min()) == pytest.approx(float(range_model.BASE_ELEVATION_M + delta[0].min()))


def test_reshaping_the_ground_keeps_the_rock_ledger_closed():
    model = range_model.MountainRange(n=250, seed=2)
    start = float(model.z.sum()) * model.dx**2
    model.reshape_ground(500.0, 0.0, 200.0, -300.0)
    model.step(20_000.0)
    ledger = model.rock_added_m3 - model.sediment_out_m3 - model.edge_out_m3 - model.flexure_m3 - model.edited_m3
    assert float(model.z.sum()) * model.dx**2 - start == pytest.approx(ledger, rel=1e-6)


def test_the_river_runs_from_its_outlet_upstream(lesson):
    run = lesson.run(0)
    assert run.distance_km[0] == 0.0 and run.distance_km == sorted(run.distance_km)
    assert len(run.distance_km) == len(run.frames[0]) > 20
    assert run.frames[0][0] == lesson_river.OUTLET_ABOVE_SEA_M
    assert len(run.frames) == lesson_river.RESPONSE_STEPS + 1


def _cut(run, still, k):
    """Cells of the river lower than the unchanged river plus the bowl's own sinking, as the lesson draws it."""
    return [
        i for i, (a, b, c) in enumerate(zip(run.frames[k], still.frames[k], run.carve_along)) if b + c - a > 30
    ]


def test_a_fall_sinks_a_bowl_and_the_cut_then_moves_up_the_river(lesson):
    still, fall = lesson.run(0), lesson.run(-500)
    assert fall.frames[0] == still.frames[0], "step 0 is the river before the change"
    assert fall.frames[1][0] == lesson_river.OUTLET_ABOVE_SEA_M - 500
    assert fall.carve_along[0] == -500 and fall.carve_along[-1] == 0, "the bowl is local to the outlet"
    last = lesson_river.RESPONSE_STEPS
    assert len(_cut(fall, still, 1)) < len(_cut(fall, still, 3)) < len(_cut(fall, still, last))
    assert max(_cut(fall, still, last)) > max(_cut(fall, still, 3)) > max(_cut(fall, still, 1)), "the cut moves upstream"
    assert abs(fall.frames[-1][-1] - still.frames[-1][-1]) < 100, "the head of the river hasn't felt it"


def test_a_rise_raises_a_dome_at_the_outlet(lesson):
    rise = lesson.run(300)
    assert rise.frames[1][0] == lesson_river.OUTLET_ABOVE_SEA_M + 300
    assert rise.carve_along[0] == 300
    assert len(rise.lake_along[1]) == len(rise.distance_km) and max(rise.lake_along[1]) == rise.lake_depth_m[1]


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
    reply = client.get("/public/lessons/river", params={"change": -490})
    assert reply.status_code == 200
    body = reply.json()
    assert body["change_m"] == -500 and body["step_years"] == 20_000.0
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


def test_every_step_has_a_map_and_a_fall_turns_the_cut_river_pink(lesson):
    fall, still = lesson.run(-500), lesson.run(0)
    assert len(fall.images) == len(still.images) == lesson_river.RESPONSE_STEPS + 1
    first = np.asarray(_pixels(fall.images[0]))
    assert first.shape[:2] == (lesson_river.GRID_CELLS, lesson_river.GRID_CELLS)

    def pink(image):
        r, g, b = (np.asarray(image)[..., i].astype(int) for i in range(3))
        return int(((r > 220) & (g < 70) & (b > 100) & (b < 190)).sum())

    assert pink(first) == 0, "nothing is cut at the moment of the change"
    assert pink(_pixels(fall.images[-1])) > pink(_pixels(fall.images[6])) > pink(_pixels(fall.images[1])) >= 0
    assert pink(_pixels(fall.images[-1])) > 40
    assert pink(_pixels(still.images[-1])) == 0, "the unchanged range has no cut to mark"


def test_the_sea_comes_in_at_the_centre_of_the_bowl(lesson):
    col = lesson._path[0][1]

    def sea(encoded):
        region = np.asarray(_pixels(encoded))[-70:, max(col - 50, 0) : col + 50].astype(int)
        r, g, b = region[..., 0], region[..., 1], region[..., 2]
        return int(((b > 90) & (r < 90) & (g < 150)).sum())

    assert sea(lesson.run(-500).images[1]) > sea(lesson.run(0).images[1]) + 800


def test_the_outlet_is_drawn_at_the_bottom_of_the_map(lesson):
    pixels = np.asarray(_pixels(lesson.run(0).images[0])).astype(int)
    white = (pixels > 240).all(axis=2)
    assert white[-14:].sum() > 30, "the white outlet dot sits in the bottom rows"


def test_the_river_starts_on_the_mountain(lesson):
    run = lesson.run(0)
    assert max(run.frames[0]) > 1500, "the head of the river is high on the range"


def test_other_cut_land_comes_as_a_separate_transparent_overlay(lesson):
    fall = lesson.run(-500)
    overlay = Image.open(io.BytesIO(base64.b64decode(fall.cut_overlays[-1]))).convert("RGBA")
    assert overlay.size == (lesson_river.GRID_CELLS, lesson_river.GRID_CELLS)
    alpha = np.asarray(overlay)[..., 3]
    assert alpha.max() > 0 and (alpha == 0).mean() > 0.5, "mostly transparent, with cut land tinted"
    assert np.asarray(Image.open(io.BytesIO(base64.b64decode(lesson.run(0).cut_overlays[-1]))).convert("RGBA"))[..., 3].max() == 0


def test_a_sinking_outlet_never_shows_the_river_running_uphill(lesson):
    for change in (0, -500):
        for frame in lesson.run(change).frames:
            assert all(a <= b for a, b in zip(frame[1:], frame[2:])), "the bed never rises toward the outlet"
            assert frame[0] <= frame[1] + 10, "the outlet is no higher than the bed beside it, give or take noise"
    dam = lesson.run(300)
    assert dam.frames[1][0] > dam.frames[1][len(dam.frames[1]) // 2], "a dome really does dam the river"
