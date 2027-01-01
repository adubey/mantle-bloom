import json
import struct

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth, range_api, range_model

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(range_api, "_range", None)
    # A small stand-in grid: the routes' smallest real one is too slow for a unit test.
    real = range_model.MountainRange
    monkeypatch.setattr(range_model, "MountainRange", lambda n, **kw: real(n=100, **kw))
    app = FastAPI()
    app.include_router(range_api.router)
    return TestClient(app)


def test_missing_glacier_kernel_only_disables_glacier_lesson(client, monkeypatch):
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


def test_save_and_load_round_trip_preserves_arbitrary_terrain(monkeypatch):
    monkeypatch.setattr(range_api, "_range", None)
    app = FastAPI()
    app.include_router(range_api.router)
    real_client = TestClient(app)

    # Create an arbitrary flat-with-bowl terrain (no forced central mountain range).
    grid = np.full((100, 100), 300.0)
    grid[40:60, 40:60] = 120.0
    created = real_client.post("/range/api/custom", json={"elevation_m": grid.tolist()})
    assert created.status_code == 200
    assert created.json()["max_elevation_m"] == pytest.approx(300.0)

    stepped = real_client.post("/range/api/step", json={"steps": 1, "step_years": 10_000})
    assert stepped.status_code == 200
    z_before = range_api._range.z.copy()
    saved = real_client.get("/range/api/save")
    assert saved.status_code == 200
    assert "range.mbrange.npz" in saved.headers["content-disposition"]

    # Wipe the in-memory range and restore from the saved archive.
    range_api._range = None
    assert real_client.get("/range/api/state").status_code == 404
    loaded = real_client.post("/range/api/load", content=saved.content)
    assert loaded.status_code == 200
    assert loaded.json()["years"] == 10_000
    np.testing.assert_array_equal(range_api._range.z, z_before)

    # Corrupt archives and non-square grids are rejected with 400.
    assert real_client.post("/range/api/load", content=b"not-an-npz").status_code == 400
    assert real_client.post("/range/api/custom", json={"elevation_m": [[1, 2, 3]]}).status_code == 400


def test_brush_modes_edit_terrain(client):
    client.post("/range/api/new", json={"resolution_m": 2000})
    model = range_api._range
    row, col = 50, 50
    east = (col + 0.5) * model.dx / 1000
    north = (row + 0.5) * model.dx / 1000
    before = float(model.z[row, col])

    r = client.post("/range/api/brush", json={
        "mode": "raise", "east_km": east, "north_km": north, "radius_km": 20, "strength_m": 50})
    assert r.status_code == 200
    assert model.z[row, col] == pytest.approx(before + 50, abs=0.5)

    r = client.post("/range/api/brush", json={
        "mode": "lower", "east_km": east, "north_km": north, "radius_km": 20, "strength_m": 50})
    assert r.status_code == 200
    assert model.z[row, col] == pytest.approx(before, abs=0.5)

    r = client.post("/range/api/brush", json={
        "mode": "blend", "east_km": east, "north_km": north, "radius_km": 20, "strength_m": 50})
    assert r.status_code == 200

    bad = client.post("/range/api/brush", json={
        "mode": "unknown", "east_km": east, "north_km": north, "radius_km": 20, "strength_m": 50})
    assert bad.status_code == 422


def test_suture_route_updates_the_plate_suture(client):
    client.post("/range/api/new", json={"resolution_m": 2000})
    reply = client.post("/range/api/suture", json={
        "prev_east_km": 200, "prev_north_km": 300, "east_km": 800, "north_km": 700,
    })
    assert reply.status_code == 200
    suture = reply.json()["suture_km"]
    assert suture[50] == pytest.approx(500.0, abs=10.0)
