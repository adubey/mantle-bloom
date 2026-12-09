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
