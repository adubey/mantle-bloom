import json
import struct

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import auth, range_api, range_model
from app.main import app

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(range_api, "_range", None)
    # A small stand-in grid: the routes' smallest real one is too slow for a unit test.
    real = range_model.MountainRange
    monkeypatch.setattr(range_model, "MountainRange", lambda n, **kw: real(n=100, **kw))
    return TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 5000))


def test_missing_glacier_kernel_only_disables_glacier_lesson(client, monkeypatch):
    from fastapi import FastAPI
    from app import lesson_routes, lesson_store

    monkeypatch.delattr(range_model._rust, "range_glacier_sia_step_rs")
    assert client.post("/range/api/new", json={"resolution_m": 2000}).status_code == 200
    lessons = FastAPI()
    lessons.include_router(lesson_routes.create_router(lesson_store.LessonStore(None)))
    assert TestClient(lessons).get("/public/lessons/glacier?temp=2").status_code == 503


def test_create_step_and_read_a_frame(client):
    assert client.get("/range/api/state").status_code == 404
    assert client.post("/range/api/new", json={"resolution_m": 2000}).status_code == 200

    stepped = client.post("/range/api/step", json={"steps": 2, "step_years": 10_000}).json()
    frame = client.get("/range/api/frame").content

    assert stepped["years"] == 20_000
    magic, n, coarse, state_bytes = struct.unpack_from("<4sIII", frame)
    assert (magic, n, coarse) == (b"MBR2", 100, 100)
    assert len(frame) == 16 + state_bytes + 7 * n * n + 2 * coarse * coarse
    assert json.loads(frame[16:16 + state_bytes])["years"] == 20_000  # travels with the grids
    elevation = np.frombuffer(frame, "<u2", n * n, 16 + state_bytes) * range_api.ELEVATION_STEP_M
    np.testing.assert_allclose(
        elevation + range_api.ELEVATION_OFFSET_M, range_api._range.z.ravel(), atol=0.2)


def test_unsupported_resolution_is_refused(client):
    assert client.post("/range/api/new", json={"resolution_m": 100}).status_code == 422


@pytest.mark.parametrize("years", [1000, 100_000])
def test_step_length_outside_the_tested_range_is_refused(client, years):
    assert client.post("/range/api/step", json={"step_years": years}).status_code == 422


def test_routes_are_owner_only():
    assert auth._is_admin_only_route("/range/api/step")
    assert not auth._is_admin_only_route("/range")


def test_lower_brush_edits_the_ground_and_it_persists_through_steps(client):
    client.post("/range/api/new", json={"resolution_m": 2000})
    model = range_api._range
    row, col = 50, 50
    before = float(model.z[row, col])
    far = model.z[60, 90].copy()
    assert before > range_model.BASE_ELEVATION_M + 50

    reply = client.post("/range/api/lower", json={
        "east_km": 50.5 * model.dx / 1000, "north_km": 50.5 * model.dx / 1000,
        "radius_km": 20, "depth_m": 40})
    assert reply.status_code == 200
    assert reply.json()["edited_km3"] > 0
    assert model.z[row, col] == pytest.approx(before - 40, abs=0.5)  # centre takes the full depth
    assert model.z[60, 90] == far  # outside the circle is untouched
    assert model.z[0].max() == range_model.BASE_ELEVATION_M

    # The next step starts from the edit rather than from the old ground.
    unedited = range_model.MountainRange(n=100, seed=1)
    unedited.step(10_000)
    client.post("/range/api/step", json={"steps": 1, "step_years": 10_000})
    assert model.z[row, col] != pytest.approx(unedited.z[row, col], abs=1.0)


def test_lower_brush_never_digs_below_base_level_or_into_the_edge_rows(client):
    client.post("/range/api/new", json={"resolution_m": 2000})
    model = range_api._range
    lowest_before = float(model.z.min())
    client.post("/range/api/lower", json={"east_km": 500, "north_km": 0, "radius_km": 100, "depth_m": 2000})
    assert model.z.min() >= min(range_model.BASE_ELEVATION_M, lowest_before)
    assert np.all(model.z[[0, -1]] == range_model.BASE_ELEVATION_M)
    assert client.post("/range/api/lower", json={"east_km": 5000, "north_km": 0}).status_code == 422


def test_describe_exposes_the_frontal_thrust_trace_south_of_the_suture():
    from types import SimpleNamespace

    import numpy as np

    from app import range_api, range_tectonics

    collision = range_tectonics.Collision(np.random.default_rng(0), 40, 1_000_000.0)
    model = SimpleNamespace(
        collision=collision, controls=SimpleNamespace(), stats=lambda: {"years": 0.0},
    )

    state = range_api._describe(model)

    thrust = state["faults_km"]["frontal_thrust"]
    assert len(thrust) == len(state["suture_km"]) == 40
    assert all(f < s for f, s in zip(thrust, state["suture_km"]))
    assert thrust == [round(v / 1000.0, 2) for v in collision.front_y()]
