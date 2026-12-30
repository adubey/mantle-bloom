import base64
import io
import json
import math
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from app import main
from app.main import app


_default_session = None


def _reset_app_state():
    """Drop every registered world and create one fresh empty default session
    (#563) -- mirrors unit_tests/test_main.py's own `_reset_app_state`, which
    this file's fixture follows, so the stress suite keeps working after the
    single-world module globals (`main._state`, `main._world_lock`) were
    replaced by the per-session `WorldRegistry`. Tests address the session
    through the `_WorldClient` wrapper below, which maps the old unqualified
    `/world/*` paths onto its `/worlds/{id}/*` paths, so test bodies keep the
    URLs they were written against."""
    global _default_session
    for session in main._registry.list():
        if session.runner is not None:
            session.runner.close()
        main._registry.remove(session.world_id)
    _default_session = main._registry.create(name="test")
    main._wire_session(_default_session)
    _default_session.is_public = True
    _default_session.world = None
    _default_session.animation_stop_event.clear()


class _WorldClient:
    """Maps `/world/*` onto the default test world's `/worlds/{id}/*` paths."""

    def __init__(self, inner):
        self._inner = inner

    def _map(self, url: str) -> str:
        if url == "/world" or url.startswith("/world/") or url.startswith("/world?"):
            return f"/worlds/{_default_session.world_id}" + url[len("/world"):]
        return url

    def get(self, url, **kwargs):
        return self._inner.get(self._map(url), **kwargs)

    def post(self, url, **kwargs):
        return self._inner.post(self._map(url), **kwargs)


@pytest.fixture
def client():
    """A TestClient over a fresh app.main: one empty default world, no pending
    animation stop. Without this reset each test saw whatever world the
    previous one left behind. A test that needs a populated world generates
    its own. Teardown also fails a test that leaves the session lock held
    (releasing it first, so the leak doesn't cascade into every later test
    as a 503 or a hang)."""
    _reset_app_state()
    # A loopback client on a loopback host: the local no-login path, so these tests exercise
    # the routes rather than the auth guard (test_auth.py covers that, #372).
    yield _WorldClient(TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000)))
    # Check the test's own session before the reset below replaces it: a fresh
    # session's lock is always unlocked, so checking after would never catch a
    # leak (#586).
    session = _default_session
    try:
        if session.lock.locked():
            session.lock.release()
            pytest.fail("test left the default session lock held")
    finally:
        _reset_app_state()


def _decode_image(body: dict) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(body["image_base64"])))


def _post_step(client, **kwargs) -> dict:
    """/world/step now streams NDJSON progress (see backend app/main.py, issue #195) instead
    of returning one JSON body -- returns the final `{"type": "done", ...}` line's fields,
    same shape a plain `resp.json()` used to give directly (see unit_tests/test_main.py's
    own `_NdjsonResponse` for the fuller version of this wrapper)."""
    resp = client.post("/world/step", **kwargs)
    assert resp.status_code == 200, resp.text[:2000]
    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    done = messages[-1]
    assert done["type"] == "done", done
    return done


def test_volcanoes_returns_well_formed_entries(client, monkeypatch):
    from functools import partialmethod

    from app.hydroclimate import hydrology
    from app.world import World

    # Keep the original unit trajectory through generation and every step/pass (#1340).
    monkeypatch.setattr(World, "__init__", partialmethod(World.__init__, simulate_climate_biomes=False))
    monkeypatch.setattr(hydrology, "MARCH_GLACIERS", False)
    monkeypatch.setattr(hydrology, "SUBSTEP_LAKES", False)
    response = client.post("/world/generate", json={
        "seed": 20, "num_plates": 10, "continental_fraction": 0.5,
        "node_density": 0.5, "climate_density": 0.5, "fluid_density": 0.5,
    })
    assert response.status_code == 200
    assert client.get("/world/volcanoes").json()["volcanoes"] == []
    for _ in range(12):
        _post_step(client, json={"years": 12_000_000})
    body = client.get("/world/volcanoes").json()
    assert body["elapsed_years"] == 144_000_000
    assert body["volcanoes"], "expected some volcano nodes after 144 Myr of subduction"
    for v in body["volcanoes"]:
        assert len(v["position"]) == 3 and all(isinstance(c, float) for c in v["position"])
        assert isinstance(v["active"], bool)


def test_step_response_includes_growing_event_log(client):
    client.post("/world/generate", json={"seed": 2, "num_plates": 6})
    body = _post_step(client, json={"years": 1_000_000})
    assert len(body["events"]) >= 1  # at least the generation event


def test_step_advances_elapsed_years(client):
    client.post("/world/generate", json={"seed": 2, "num_plates": 6})
    body = _post_step(client, json={"years": 1_000_000})
    assert body["elapsed_years"] == 1_000_000


def test_render_returns_a_decodable_png_at_the_requested_size(client):
    client.post("/world/generate", json={"seed": 3, "num_plates": 6})
    for projection in ("behrmann", "eckert4"):
        for view in ("elevation", "plates", "platesDetail"):
            resp = client.get(
                "/world/render",
                params={"projection": projection, "view": view, "width": 400, "height": 300},
            )
            assert resp.status_code == 200
            body = resp.json()
            assert body["projection"] == projection
            assert "elapsed_years" in body

            image = _decode_image(body)
            assert image.format == "PNG"
            assert image.size == (400, 300)


def test_rivers_endpoint_returns_networks_with_expected_shape_after_stepping(client):
    client.post("/world/generate", json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    for _ in range(3):
        client.post("/world/step", json={"years": 2_000_000})

    body = client.get("/world/rivers").json()
    rivers = body["rivers"]
    assert len(rivers) > 0  # seed 20 reliably produces rivers after 3 steps

    seen_ids = set()
    for river in rivers:
        assert river["river_id"] not in seen_ids
        seen_ids.add(river["river_id"])
        assert river["num_nodes"] >= 1
        assert len(river["mouth_xyz"]) == 3
        assert river["mouth_type"] in ("ocean", "lake", "other")
        assert river["flow_rate"] >= 0.0
        assert river["speed"] >= 0.0
        assert river["num_tributaries"] >= 0
        for a, b in river["segments"]:
            assert len(a) == 3 and len(b) == 3


def test_river_at_finds_the_river_nearest_its_own_mouth(client):
    client.post("/world/generate", json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    for _ in range(3):
        client.post("/world/step", json={"years": 2_000_000})

    rivers = client.get("/world/rivers").json()["rivers"]
    target = rivers[0]
    x, y, z = target["mouth_xyz"]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/river_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})
    assert resp.status_code == 200
    assert resp.json()["river_id"] == target["river_id"]


def test_lakes_endpoint_returns_lakes_with_expected_shape_after_stepping(client):
    client.post("/world/generate", json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    for _ in range(6):
        client.post("/world/step", json={"years": 2_000_000})

    body = client.get("/world/lakes").json()
    lakes = body["lakes"]
    assert len(lakes) > 0  # seed 20 reliably produces lakes after 6 steps

    seen_ids = set()
    for lake in lakes:
        assert lake["lake_id"] not in seen_ids
        seen_ids.add(lake["lake_id"])
        assert lake["is_lake"] is True
        assert lake["member_count"] >= 1
        assert len(lake["member_xyz"]) == lake["member_count"]
        assert len(lake["floor_xyz"]) == 3
        assert lake["water_elevation_m"] is not None
        assert lake["water_elevation_m"] >= lake["floor_elevation_m"]
        if lake["outlet_elevation_m"] is not None:
            assert len(lake["outlet_xyz"]) == 3
            assert lake["outlet_elevation_m"] >= lake["floor_elevation_m"]
        else:
            assert lake["outlet_xyz"] is None
        for river in lake["inflow_rivers"]:
            assert len(river["mouth_xyz"]) == 3
            assert river["flow_rate"] >= 0.0


def test_lake_at_finds_the_lake_at_its_own_floor(client):
    client.post("/world/generate", json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    for _ in range(6):
        client.post("/world/step", json={"years": 2_000_000})

    lakes = client.get("/world/lakes").json()["lakes"]
    target = lakes[0]
    x, y, z = target["floor_xyz"]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/lake_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "lake"
    assert body["basin"]["lake_id"] == target["lake_id"]


def test_lake_at_reports_a_dry_basin_nonetheless(client):
    client.post("/world/generate", json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    for _ in range(6):
        client.post("/world/step", json={"years": 2_000_000})

    found_basin = False
    for lat_deg in range(-80, 81, 10):
        for lon_deg in range(-170, 171, 10):
            body = client.get("/world/lake_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg}).json()
            assert body["kind"] in ("lake", "basin", "no_basin", "ocean")
            if body["kind"] == "basin":
                found_basin = True
                basin = body["basin"]
                assert basin["is_lake"] is False
                assert basin["lake_id"] is None
                assert len(basin["floor_xyz"]) == 3
    assert found_basin  # seed 20 reliably has some never-flooded catchment after 6 steps


def test_stats_reflects_world_stepping(client):
    client.post("/world/generate", json={"seed": 14, "num_plates": 8})
    before = client.get("/world/stats").json()
    client.post("/world/step", json={"years": 5_000_000})
    after = client.get("/world/stats").json()
    assert after["elapsed_years"] > before["elapsed_years"]
