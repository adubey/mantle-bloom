import asyncio
import base64
import concurrent.futures
import gc
import io
import json
import math
import tempfile
import threading
import time
import zipfile
from types import SimpleNamespace
import av
import numpy as np
import pytest
import re
from fastapi.testclient import TestClient
from PIL import Image
from app.lithosphere_plate import generate_plates
from app import geodesic, main, persistence, plates
from app.main import app
from app.plates import MAX_AUTO_PLATES, MIN_AUTO_PLATES
from app.plate_partition import MICROPLATE_TARGETS_KM2



_default_session = None


def _reset_app_state():
    """Drop every registered world and create one fresh empty default session
    (#563). Tests address it through the `_WorldClient` wrapper below, which
    maps the old unqualified `/world/*` paths onto its `/worlds/{id}/*` paths,
    so test bodies keep the URLs they were written against."""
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
    """Maps `/world/*` (and `/world/debug_scenarios`) onto the default test
    world's `/worlds/{id}/*` (and `/debug/scenarios`) paths."""

    def __init__(self, inner):
        self._inner = inner

    def _map(self, url: str) -> str:
        if url.startswith("/world/debug_scenarios"):
            return "/debug/scenarios" + url[len("/world/debug_scenarios"):]
        if url == "/world" or url.startswith("/world/") or url.startswith("/world?"):
            return f"/worlds/{_default_session.world_id}" + url[len("/world"):]
        return url

    def get(self, url, **kwargs):
        return self._inner.get(self._map(url), **kwargs)

    def post(self, url, **kwargs):
        return self._inner.post(self._map(url), **kwargs)

    def delete(self, url, **kwargs):
        return self._inner.delete(self._map(url), **kwargs)


@pytest.fixture
def client():
    """A TestClient over a fresh app.main: one empty default world, no pending
    animation stop. Without this reset each test saw whatever world the
    previous one left behind. Each test installs or generates the
    world it needs. Teardown also fails a test that leaves the session lock held.
    A background animation owns that lock; releasing it from the test thread
    would let the worker continue and then crash when it releases the lock a
    second time. Replacing the session below isolates any still-running worker."""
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
            pytest.fail("test left the default session lock held")
    finally:
        _reset_app_state()


def _install_empty_world(session):
    # Use the normal publication path without generating terrain for route tests (#1362, #1369).
    with session.lock:
        world = main.World(seed=0, plates=[])
        main._set_world(session, world)
    return world


@pytest.fixture
def validation_world(client):
    """A fresh live world for requests that need no generated surface or generation defaults."""
    return _install_empty_world(_default_session)


def _decode_image(body: dict) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(body["image_base64"])))


class _NdjsonResponse:
    """Wraps a TestClient response from /world/generate or /world/step -- both now stream
    NDJSON progress (see backend app/main.py, issue #195) instead of returning one JSON body
    -- so the many existing `resp.json()` assertions below still work unmodified: `.json()`
    returns the stream's final `{"type": "done", ...}` message's fields, same shape the old
    single-JSON-body response used to have. A non-200 response (400/404/503, raised before
    the stream ever starts) is still ordinary single-line JSON, so `.json()` falls back to
    the real response's own method for those. Every other attribute (`.status_code`, `.text`,
    `.headers`, ...) passes straight through to the wrapped response, same as the real
    `httpx.Response` would give -- see test_animate_* below for the lower-level
    `resp.text.splitlines()` parsing this wraps, used directly where a test needs the
    intermediate `"progress"` lines rather than just the final result."""

    def __init__(self, resp):
        self._resp = resp

    def __getattr__(self, name):
        return getattr(self._resp, name)

    def json(self):
        if self._resp.status_code != 200:
            return self._resp.json()
        messages = [json.loads(line) for line in self._resp.text.splitlines() if line.strip()]
        done = messages[-1]
        assert done["type"] == "done", f"expected a final done message, got {done}"
        return done


# Coarse grids unless a test sets its own (#1184): most of these tests check routes and
# bookkeeping, and generation at default density dominates their time.
_COARSE_GRIDS = {"node_density": 0.5, "climate_density": 0.5, "fluid_density": 0.5}


def _post_generate(client, **kwargs):
    if isinstance(kwargs.get("json"), dict):
        kwargs["json"] = {**_COARSE_GRIDS, **kwargs["json"]}
    return _NdjsonResponse(client.post("/world/generate", **kwargs))


def _post_step(client, **kwargs):
    return _NdjsonResponse(client.post("/world/step", **kwargs))


def _post_streaming_then_disconnect(path: str, body: dict, disconnect_after_chunks: int) -> int:
    """Drives app.main's ASGI app directly for one streaming POST, with a hand-rolled
    receive/send pair (the same technique Starlette's own test suite uses to simulate a
    disconnect) that reports the client as gone exactly once `send()` has recorded
    `disconnect_after_chunks` response body chunks -- TestClient's httpx-based streaming
    doesn't expose enough control over response timing to cut a stream short at an exact
    chunk deterministically, which is why this bypasses it. Used to prove /world/generate's
    and /world/step's own GeneratorExit handling (see their comments on it) really does
    finish the underlying world mutation when a client walks away mid-stream, rather than
    leaving `_state["world"]` half-built/half-stepped forever. Returns the number of body
    chunks actually delivered before the simulated disconnect (i.e. `disconnect_after_chunks`
    itself, confirming the scenario really did cut the stream short rather than racing it to
    a normal finish)."""

    async def _drive() -> int:
        body_bytes = json.dumps(body).encode()
        # Loopback client and host, like the `client` fixture, so the auth guard lets it through (#372).
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"host", b"localhost"),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body_bytes)).encode()),
            ],
            "client": ("127.0.0.1", 123),
            "server": ("localhost", 80),
        }

        request_body_sent = False
        disconnect_now = asyncio.Event()
        chunk_count = 0

        async def receive():
            nonlocal request_body_sent
            if not request_body_sent:
                request_body_sent = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            # Starlette's listen_for_disconnect polls receive() in a loop once the response
            # starts streaming -- block until send() below has recorded the target chunk
            # count, then report the client as gone.
            await disconnect_now.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal chunk_count
            if message["type"] == "http.response.body":
                chunk_count += 1
                if chunk_count == disconnect_after_chunks:
                    disconnect_now.set()

        await app(scope, receive, send)

        # The GeneratorExit-triggered drain only runs once nothing references the endpoint's
        # closed-over `_stream()` generator any more -- CPython's refcounting GC calls
        # `.close()` on it, raising GeneratorExit at its suspended yield, as soon as the last
        # reference drops, which can be slightly after `await app(...)` itself returns.
        # Forcing collection here makes that prompt; the caller still polls for its own
        # expected end state afterward (see _wait_until below) rather than this function
        # guessing how long the drain's actual plate-geometry/world-generation work takes.
        gc.collect()
        return chunk_count

    return asyncio.run(_drive())


def _wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    """Polls `predicate()` until it returns truthy or `timeout` seconds pass -- used below to
    wait for _post_streaming_then_disconnect's GeneratorExit-triggered drain to actually
    finish applying its world mutation, without hardcoding how long that background work
    should take (a fixed sleep long enough for a 10-plate world locally could still be too
    short under CI load). Returns the last (falsy) result on timeout rather than raising, so
    the caller's own `assert` gives a clearer failure message than a bare timeout would."""
    deadline = time.monotonic() + timeout
    result = predicate()
    while not result and time.monotonic() < deadline:
        time.sleep(interval)
        result = predicate()
    return result


def test_client_fixture_discards_state_left_by_an_earlier_test(client):
    # Stand-ins for what a previous test could leave behind: its generated world and an
    # animate stop that nothing consumed. A fresh setup must clear both, or the 404 tests
    # below depend on their position in the file (#334).
    _default_session.world = object()
    _default_session.animation_stop_event.set()
    _reset_app_state()
    assert _default_session.world is None
    assert not _default_session.animation_stop_event.is_set()
    assert client.get("/world/stats").status_code == 404


def test_premade_earth_prefers_v3_and_respects_explicit_path(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("MANTLE_BLOOM_EARTH_SAVE", raising=False)
    saves = tmp_path / "Documents" / "Mantle-Bloom Saves"
    saves.mkdir(parents=True)
    assert main._find_etopo_earth_save() is None
    for version in (2, 3):
        path = saves / f"earth-etopo-v{version}.bloom"
        path.touch()
        assert main._find_etopo_earth_save() == path
        first = next(main._stream_etopo_earth(None, None, path))
        assert json.loads(first)["phase"] == f"Loading ETOPO Earth v{version}"

    monkeypatch.setenv("MANTLE_BLOOM_EARTH_SAVE", "~/other.bloom")
    assert main._find_etopo_earth_save() is None
    override = tmp_path / "other.bloom"
    override.touch()
    assert main._find_etopo_earth_save() == override


def test_generate_forwards_cratons_first_choice(client, monkeypatch):
    captured = {}

    def fake_generate_world_progress(seed, **kwargs):
        captured.update(kwargs)
        yield ("done", object())

    monkeypatch.setattr(main, "generate_world_progress", fake_generate_world_progress)
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    response = _post_generate(client, json={"seed": 7, "cratons_first": True})

    assert response.json()["seed"] == 7
    assert captured["cratons_first"] is True


def test_generate_progress_lines_carry_phase_labels(client, monkeypatch):
    # The run overlay's phase text rides the NDJSON stream (#629): every progress
    # line carries the generator's label alongside its fraction.
    def fake_generate_world_progress(seed, **kwargs):
        yield ("progress", 1 / 3, "Creating continents")
        yield ("progress", 2 / 3, "Starting mantle convection")
        yield ("progress", 1.0, "Seeding climate and oceans")
        yield ("done", object())

    monkeypatch.setattr(main, "generate_world_progress", fake_generate_world_progress)
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    lines = [json.loads(line) for line in _post_generate(client, json={"seed": 7}).text.splitlines() if line.strip()]
    assert [(m["fraction"], m["phase"]) for m in lines if m["type"] == "progress"] == [
        (pytest.approx(1 / 3), "Creating continents"),
        (pytest.approx(2 / 3), "Starting mantle convection"),
        (pytest.approx(1.0), "Seeding climate and oceans"),
    ]




def test_render_before_generate_returns_404(client):
    resp = client.get("/world/render")
    assert resp.status_code == 404


def _globe_header(resp) -> dict:
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/octet-stream"
    body = resp.content
    assert body[:4] == b"MBGL"
    header_len = int.from_bytes(body[8:12], "little")
    return json.loads(body[12 : 12 + header_len])


@pytest.mark.usefixtures("climate_on")
def test_globe_route_serves_the_mesh_and_refreshes_after_a_step(client):
    assert client.get("/world/globe").status_code == 404
    _post_generate(client, json={"seed": 3, "num_plates": 2, "node_density": 0.5})
    assert client.get("/world/globe", params={"field": "bogus"}).status_code == 400
    node_count = len(plates.collect_all_points(_default_session.world.plates)[0])
    for field in ("elevation", "biome", "combined"):
        header = _globe_header(client.get("/world/globe", params={"field": field}))
        assert header["field"] == field
        assert 0 < header["vertex_count"] <= node_count
    for field in ("biome", "combined"):
        grids_header = _globe_header(client.get("/world/globe", params={"field": field}))
        assert grids_header["grids"]["biome_land_rgb"] == grids_header["grids"]["biome_ocean_rgb"]
        assert grids_header["grids"]["biome_land_rgb"]["height"] > 0
    before = _globe_header(client.get("/world/globe"))
    _post_step(client, json={"years": 1_000_000})
    after = _globe_header(client.get("/world/globe"))
    assert after["steps_taken"] == before["steps_taken"] + 1


def test_section_profile_validation_and_revision(client, monkeypatch):
    url = "/world/cross-section/profile"
    assert client.get(url).status_code == 404
    _default_session.world = object()

    def explore(world, category, index, cut):
        if cut is not None:
            return {"kind": cut.kind, "center": cut.center.tolist()}
        assert world is _default_session.world
        if category == "auto":
            raise ValueError("world has no active surface nodes")
        return {"category": category, "index": index}

    monkeypatch.setattr(main.section_explorer, "explore", explore)
    assert client.get(url).status_code == 409
    assert client.get(url, params={"category": "bad"}).status_code == 422
    params = {"lat": 0, "lon": 0, "bearing": 90}
    custom = client.get(url, params=params).json()
    assert custom["kind"] == "custom" and custom["center"] == [1, 0, 0]
    for invalid in ({"lat": 0}, {"lon": 1, "lat": 0}, params | {"lon": 181},
                    params | {"lat": -91}, params | {"bearing": "NaN"}, params | {"lat": "inf"}):
        assert client.get(url, params=invalid).status_code == 422
    assert client.get(url, params={"category": "plume", "index": -1}).json() == {
        "revision": _default_session.feed.revision(), "category": "plume", "index": -1,
    }


def test_cross_section_route_renders_image_and_keeps_request_validation(client, monkeypatch):
    assert client.get("/world/cross-section").status_code == 404

    _default_session.world = object()
    monkeypatch.setattr(
        main.cross_section_view,
        "render_png_base64",
        lambda *args, **kwargs: ("cG5n", {"image_base64": "cG5n", "world_revision": "revision"}),
    )
    response = client.get("/world/cross-section")
    assert response.status_code == 200
    assert response.json()["image_base64"] == "cG5n"
    assert response.json()["world_revision"] == "revision"
    assert client.get("/world/cross-section", params={"position_index": 120}).status_code == 400
    assert client.get("/world/cross-section", params={"width": main.MAX_RENDER_DIMENSION_PX + 1}).status_code == 400
    assert client.get("/world/cross-section", params={"depth_km": "nan"}).status_code == 400
    assert client.get("/world/cross-section", params={"depth_km": "inf"}).status_code == 400
    assert client.get("/world/cross-section", params={"depth_km": "-inf"}).status_code == 400

    captured = {}

    def _capture(*args, **kwargs):
        captured.update(kwargs)
        return ("cG5n", {"image_base64": "cG5n", "world_revision": "revision"})

    monkeypatch.setattr(main.cross_section_view, "render_png_base64", _capture)
    resp = client.get("/world/cross-section", params={"depth_km": 1400, "show_slabs": "false"})
    assert resp.status_code == 200
    assert captured["depth_km"] == 1400.0
    assert captured["show_slabs"] is False


def test_step_before_generate_returns_404(client):
    resp = _post_step(client, json={"years": 1_000_000})
    assert resp.status_code == 404


@pytest.mark.usefixtures("validation_world")
def test_step_rejects_invalid_years(client):
    # #557: years must be positive, finite, and under the per-request ceiling;
    # each step costs seconds of CPU regardless of its size. Non-finite values
    # go as raw bodies: httpx's json= refuses to serialize them.
    before = _default_session.world.elapsed_years
    for years in (0, -1_000_000, main.MAX_STEP_YEARS + 1):
        resp = _post_step(client, json={"years": years})
        assert resp.status_code == 400, years
    for raw in (b'{"years": Infinity}', b'{"years": NaN}'):
        resp = _post_step(
            client, content=raw, headers={"Content-Type": "application/json"}
        )
        assert resp.status_code == 400, raw
    # Rejected before any stepping: the world has not advanced.
    assert _default_session.world.elapsed_years == before


def test_step_accepts_ui_step_sizes_and_run_accepts_the_max(client):
    # #557 verification: ordinary UI step sizes still work, and exactly
    # MAX_STEP_YEARS is allowed (the cap is inclusive). The max itself is
    # exercised through /world/run, which validates without stepping.
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = _post_step(client, json={"years": 10_000_000})
    assert resp.status_code == 200
    assert _default_session.world.elapsed_years == 10_000_000.0
    resp = client.post(
        "/world/run", json={"running": False, "step_years": main.MAX_STEP_YEARS}
    )
    assert resp.status_code == 200


@pytest.mark.usefixtures("validation_world")
def test_step_progress_lines_carry_phase_labels(client, monkeypatch):
    # Same NDJSON contract as generate above (#629).
    def fake_step_world_progress(world, years):
        yield ("progress", 0.5, "Moving plates")
        yield ("progress", 1.0, "Balancing sea level")

    monkeypatch.setattr(main, "step_world_progress", fake_step_world_progress)
    lines = [json.loads(line) for line in _post_step(client, json={"years": 1_000_000}).text.splitlines() if line.strip()]
    assert [(m["fraction"], m["phase"]) for m in lines if m["type"] == "progress"] == [
        (0.5, "Moving plates"),
        (1.0, "Balancing sea level"),
    ]


def test_step_progress_source_accepts_a_world_stepper_without_a_world():
    world_marker = object()

    class TinyStepper:
        def progress(self, world, years):
            assert world is world_marker
            assert years == 12.5
            return iter((("progress", 1.0, "finished"),))

    session = type("Session", (), {"replay_log": None})()

    progress = main._step_progress(session, world_marker, 12.5, TinyStepper())

    assert list(progress) == [("progress", 1.0, "finished")]


@pytest.mark.usefixtures("climate_on")
def test_real_step_progress_lines_all_carry_phase_labels(client):
    # The full path, not a fake: every line of a real step's stream carries a usable
    # label for the run overlay (#629).
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    before = client.get(f"/public/worlds/{_default_session.world_id}/world").json()["world"]
    lines = [json.loads(line) for line in _post_step(client, json={"years": 1_000_000}).text.splitlines() if line.strip()]
    after = client.get(f"/public/worlds/{_default_session.world_id}/world").json()["world"]
    assert after["revision"] != before["revision"]
    assert after["elapsed_years"] == before["elapsed_years"] + 1_000_000
    progress = [m for m in lines if m["type"] == "progress"]
    # One line per user-visible span (#801), each with its label and group; the bar's
    # fraction never decreases and only the final "done" line completes it.
    assert len(progress) > 5
    assert all(isinstance(m["phase"], str) and m["phase"] for m in progress)
    assert all(isinstance(m["group"], str) and "/" in m["group"] for m in progress)
    fractions = [m["fraction"] for m in progress]
    assert all(b >= a for a, b in zip(fractions, fractions[1:]))
    assert fractions[-1] < 1.0
    assert lines[-1]["type"] == "done"
    assert {"Updating faults", "Resolving rivers and lakes", "Balancing sea level"} <= {m["phase"] for m in progress}


@pytest.mark.usefixtures("validation_world")
def test_animate_rejects_invalid_step_years(client):
    for step_years in (0, -1_000_000, main.MAX_STEP_YEARS + 1):
        resp = client.post(
            "/world/animate", json={"step_years": step_years, "num_frames": 2}
        )
        assert resp.status_code == 400, step_years
    for raw in (b'{"step_years": Infinity, "num_frames": 2}', b'{"step_years": NaN, "num_frames": 2}'):
        resp = client.post(
            "/world/animate", content=raw, headers={"Content-Type": "application/json"}
        )
        assert resp.status_code == 400, raw


@pytest.mark.usefixtures("validation_world")
def test_animate_rejects_out_of_range_steps_per_frame(client):
    # #557: steps_per_frame is capped as well as floored, so a request's total
    # step count (num_frames x steps_per_frame) is bounded through both factors.
    resp = client.post(
        "/world/animate",
        json={"step_years": 1_000_000, "steps_per_frame": main.MAX_STEPS_PER_FRAME + 1, "num_frames": 2},
    )
    assert resp.status_code == 400


def test_run_rejects_step_years_over_the_max(client):
    # #557: /world/run gets the same MAX_STEP_YEARS cap as /world/step.
    assert (
        client.post(
            "/world/run", json={"running": False, "step_years": main.MAX_STEP_YEARS + 1}
        ).status_code
        == 400
    )


def test_plates_before_generate_returns_404(client):
    assert client.get("/world/plates").status_code == 404


def test_plate_at_before_generate_returns_404(client):
    assert client.get("/world/plate_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_rivers_before_generate_returns_404(client):
    assert client.get("/world/rivers").status_code == 404


def test_river_at_before_generate_returns_404(client):
    assert client.get("/world/river_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_sample_at_before_generate_returns_404(client):
    assert client.get("/world/sample_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_node_at_before_generate_returns_404(client):
    assert client.get("/world/node_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_elevation_point_at_before_generate_returns_404(client):
    assert client.get("/world/elevation_point_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_lakes_before_generate_returns_404(client):
    assert client.get("/world/lakes").status_code == 404


def test_faults_before_generate_returns_404(client):
    assert client.get("/world/faults").status_code == 404
    assert client.get("/world/earthquakes").status_code == 404


def test_fault_at_before_generate_returns_404(client):
    assert client.get("/world/fault_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_lake_at_before_generate_returns_404(client):
    assert client.get("/world/lake_at", params={"lat_deg": 0, "lon_deg": 0}).status_code == 404


def test_stranded_basins_before_generate_returns_404(client):
    assert client.get("/world/stranded_basins").status_code == 404


def test_volcanoes_before_generate_returns_404(client):
    assert client.get("/world/volcanoes").status_code == 404


def test_save_before_generate_returns_404(client):
    assert client.get("/world/save").status_code == 404


def test_animate_before_generate_returns_404(client):
    resp = client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 2})
    assert resp.status_code == 404


def test_export_hexgrid_before_generate_returns_404(client):
    assert client.post("/world/export_hexgrid", json={}).status_code == 404


def test_stats_before_generate_returns_404(client):
    assert client.get("/world/stats").status_code == 404


def test_stats_history_before_generate_returns_404(client):
    assert client.get("/world/stats_history").status_code == 404


def test_step_disconnect_mid_stream_still_finishes_the_step(client):
    # Regression test for a code-review finding on issue #195's streaming /world/step:
    # step_world_progress mutates `world` in place across many per-plate yield points, so if
    # main.py's step() just let a client disconnect abandon the generator wherever it
    # happened to be suspended, the world would be left permanently half-stepped -- some
    # plates shifted but not deformed, elapsed_years never advanced, no topology/climate/
    # erosion/sea-level pass. step()'s own `except GeneratorExit` drains step_world_progress
    # to completion first, so the step still fully applies -- proven here by disconnecting
    # after only 3 of a 10-plate step's NDJSON lines (per-plate fractions plus one
    # labeled line per tail phase boundary, then done).
    _post_generate(client, json={"seed": 1, "num_plates": 10})
    chunk_count = _post_streaming_then_disconnect(f"/worlds/{_default_session.world_id}/step", {"years": 1_000_000}, disconnect_after_chunks=3)
    assert chunk_count == 3  # confirms the scenario really did cut the stream short

    _wait_until(lambda: client.get("/world/summary").json()["elapsed_years"] == 1_000_000.0)
    assert client.get("/world/summary").json()["elapsed_years"] == 1_000_000.0


def test_generate_disconnect_mid_stream_still_finishes_generating(client):
    # Same regression test as test_step_disconnect_mid_stream_still_finishes_the_step above,
    # for /world/generate -- disconnecting after just the first of generate_world_progress's
    # three phase-boundary progress lines (plate/site generation) should still leave a
    # complete, usable world in `_state` once mantle-center fitting and the
    # finish_generation bootstrap finish server-side.
    chunk_count = _post_streaming_then_disconnect(
        f"/worlds/{_default_session.world_id}/generate", {"seed": 1, "num_plates": 10}, disconnect_after_chunks=1,
    )
    assert chunk_count == 1  # confirms the scenario really did cut the stream short

    _wait_until(lambda: client.get("/world/summary").status_code == 200)
    summary = client.get("/world/summary").json()
    assert summary["seed"] == 1
    assert summary["num_plates"] == 10 + len(MICROPLATE_TARGETS_KM2)


def test_overlapping_step_returns_503(client, monkeypatch):
    _post_generate(client, json={"seed": 1, "num_plates": 6})

    # Makes the first /world/step's own critical section deterministically overlap the
    # second's: the blocking replacement only runs (and lets app._default_session.lock be released)
    # once entered_step_world confirms the first request is already holding the lock, so the
    # second request's 503 isn't a race on request scheduling order.
    entered_step_world = threading.Event()
    release_step_world = threading.Event()

    def blocking_step_world_progress(world, years):
        entered_step_world.set()
        release_step_world.wait(timeout=5)
        yield ("progress", 1.0, "Moving plates")

    import app.main as main_module

    monkeypatch.setattr(main_module, "step_world_progress", blocking_step_world_progress)

    results: list[int] = []
    t1 = threading.Thread(target=lambda: results.append(_post_step(client, json={"years": 1_000_000}).status_code))
    t1.start()
    assert entered_step_world.wait(timeout=5)

    t2_response = _post_step(client, json={"years": 1_000_000})
    release_step_world.set()
    t1.join()

    assert t2_response.status_code == 503
    assert results == [200]


def test_overlapping_generate_returns_503(client, monkeypatch):
    # Same coverage as test_overlapping_step_returns_503 above, for /world/generate's own
    # (now inline, since the shared _reject_if_busy helper this used to go through was
    # removed -- see issue #195) non-blocking `_world_lock.acquire` + 503 path.
    entered_generate = threading.Event()
    release_generate = threading.Event()

    from app.world import generate_world_progress as real_generate_world_progress

    def blocking_generate_world_progress(seed, **kwargs):
        entered_generate.set()
        release_generate.wait(timeout=5)
        yield from real_generate_world_progress(seed, **kwargs)

    import app.main as main_module

    monkeypatch.setattr(main_module, "generate_world_progress", blocking_generate_world_progress)

    results: list[int] = []
    t1 = threading.Thread(
        target=lambda: results.append(_post_generate(client, json={"seed": 1, "num_plates": 6}).status_code)
    )
    t1.start()
    assert entered_generate.wait(timeout=5)

    t2_response = _post_generate(client, json={"seed": 2, "num_plates": 6})
    release_generate.set()
    t1.join()

    assert t2_response.status_code == 503
    assert results == [200]


def test_render_waits_for_an_in_progress_step_instead_of_racing_it(client, monkeypatch):
    # Regression test: GET /world/render used to run with no lock at all, so it could read
    # plates.collect_all_points/collect_all_lake_depth/etc. (each independently walking
    # world.plates) while an in-progress step's own deform() was mid-mutation, desyncing
    # those separately-gathered arrays and crashing with an IndexError -- confirmed directly
    # by deliberately racing a step against repeated renders before this fix existed. Same
    # blocking_step_world technique as test_overlapping_step_returns_503 above, but this
    # time proving render *waits out* the lock (and then succeeds) rather than either racing
    # past it or being rejected with a 503 the way the write endpoints are -- a render is a
    # read, called far more often, so it should wait a moment, not fail.
    _post_generate(client, json={"seed": 1, "num_plates": 6})

    entered_step_world = threading.Event()
    release_step_world = threading.Event()

    def blocking_step_world_progress(world, years):
        entered_step_world.set()
        release_step_world.wait(timeout=5)
        yield ("progress", 1.0, "Moving plates")

    import app.main as main_module

    monkeypatch.setattr(main_module, "step_world_progress", blocking_step_world_progress)

    step_results: list[int] = []
    t1 = threading.Thread(target=lambda: step_results.append(_post_step(client, json={"years": 1_000_000}).status_code))
    t1.start()
    assert entered_step_world.wait(timeout=5)

    render_results: list[int] = []
    t2 = threading.Thread(target=lambda: render_results.append(client.get("/world/render").status_code))
    t2.start()
    # The render thread must actually be blocked on _world_lock right now, not racing through
    # -- confirmed by it still not having finished shortly after starting, while the step
    # still holds the lock.
    t2.join(timeout=0.5)
    assert t2.is_alive()
    assert render_results == []

    release_step_world.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert step_results == [200]
    assert render_results == [200]


def test_step_compute_routes_do_not_race_an_in_progress_step(client, monkeypatch):
    # Regression test: /world/animate, /world/controls, /world/stats and /world/generate all
    # ran with no lock, so each could launch a Numba parallel=True kernel (fluid_dynamics.py
    # etc.) concurrently with an in-flight step's own kernel -- the default `workqueue`
    # threading layer is not safe against that and crashes the interpreter. They now share
    # `_world_lock` with step/render: the long writes (animate) 503 like an overlapping step,
    # the quick/read holders (controls, stats, generate) block and wait it out.
    _post_generate(client, json={"seed": 1, "num_plates": 6})

    entered_step_world = threading.Event()
    release_step_world = threading.Event()

    def blocking_step_world_progress(world, years):
        entered_step_world.set()
        release_step_world.wait(timeout=5)
        yield ("progress", 1.0, "Moving plates")

    import app.main as main_module

    monkeypatch.setattr(main_module, "step_world_progress", blocking_step_world_progress)

    step_results: list[int] = []
    t1 = threading.Thread(target=lambda: step_results.append(_post_step(client, json={"years": 1_000_000}).status_code))
    t1.start()
    assert entered_step_world.wait(timeout=5)

    # animate is a long-running write -- rejected outright while the step holds the lock.
    animate_resp = client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 2})
    assert animate_resp.status_code == 503

    # stats is a read -- it must block, not race straight through into a climate recompute.
    stats_results: list[int] = []
    t2 = threading.Thread(target=lambda: stats_results.append(client.get("/world/stats").status_code))
    t2.start()
    t2.join(timeout=0.5)
    assert t2.is_alive()
    assert stats_results == []

    release_step_world.set()
    t1.join(timeout=5)
    t2.join(timeout=5)

    assert step_results == [200]
    assert stats_results == [200]


def test_generate_returns_summary(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6})
    assert resp.status_code == 200
    body = resp.json()
    assert body["num_plates"] == 6 + len(MICROPLATE_TARGETS_KM2)
    assert body["elapsed_years"] == 0.0
    assert body["seed"] == 1
    assert body["surface"] == "quad"

    # Check generation defaults here because the control round trips use a bare World (#1369).
    controls = client.get("/world/controls").json()
    assert controls["ice_age_period_years"] == 0.0
    assert controls["lake_step_years"] == 1000.0
    assert controls["lake_stop_mode"] == "resolve"
    assert controls["lake_max_substeps"] == 20
    assert controls["glacier_step_years"] == 250.0
    assert controls["glacier_stop_mode"] == "resolve"
    assert controls["glacier_max_substeps"] == 40
    assert controls["debug_diagnostics"] is False
    assert controls["fault_deformation_mode"] == "fault"
    assert controls["split_method"] == "great_circle"
    assert controls["node_cloud_resample_mode"] == "kdtree"


def test_generate_defaults_to_quad_surfaces(client):
    from app.sparse_quad_patch import PlateWithSparseQuadPatch

    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "node_density": 0.5})

    assert resp.status_code == 200
    assert all(isinstance(plate, PlateWithSparseQuadPatch) for plate in _default_session.world.plates)


def test_generate_returns_a_generation_event(client):
    resp = _post_generate(client, json={"cratons_first": False, "seed": 1, "num_plates": 6, "continental_fraction": 0.5})
    body = resp.json()
    assert len(body["events"]) == 1
    assert "6 plates" in body["events"][0]["message"]
    assert "3 continental" in body["events"][0]["message"]
    assert body["events"][0]["elapsed_years"] == 0.0


def test_debug_scenarios_lists_every_scenario_with_a_label(client):
    from app import debug_worlds

    resp = client.get("/world/debug_scenarios")
    assert resp.status_code == 200
    scenarios = resp.json()["scenarios"]
    assert {s["name"] for s in scenarios} == set(debug_worlds.DEBUG_SCENARIOS)
    assert all(isinstance(s["label"], str) and s["label"] for s in scenarios)


def test_generate_debug_returns_summary_with_diagnostics_on(client):

    resp = client.post("/world/generate_debug", json={"scenario": "two_plate_divergent", "seed": 3})
    assert resp.status_code == 200
    body = resp.json()
    assert body["num_plates"] == 2
    assert body["elapsed_years"] == 0.0
    assert body["seed"] == 3
    world = _default_session.world
    assert world.debug_diagnostics is True
    assert len(world.pinned_omegas) == 2


def test_generate_debug_unknown_scenario_returns_400(client):
    resp = client.post("/world/generate_debug", json={"scenario": "not_a_real_scenario"})
    assert resp.status_code == 400


def test_generate_debug_applies_glacier_march_flag(client):
    # Without the flag a debug world marches while the fresh-world checkbox shows
    # off (#806 review): the debug request carries the same UI default.
    resp = client.post("/world/generate_debug", json={"scenario": "two_plate_divergent", "seed": 3, "simulate_glacier_march": False})
    assert resp.status_code == 200
    assert _default_session.world.simulate_glacier_march is False


def test_generate_debug_replaces_previous_world(client):
    _post_generate(client, json={"seed": 1, "num_plates": 6})
    resp = client.post("/world/generate_debug", json={"scenario": "four_plate_grid"})
    assert resp.status_code == 200
    assert resp.json()["num_plates"] == 4


def test_generate_with_continental_fraction_gives_exact_count(client):
    # crust_type per plate isn't part of the render response (see render_image.py) -- the
    # generation event log is the documented way to confirm the exact count (also covered by
    # test_generate_returns_a_generation_event above; this locks in a second seed/count pair).
    resp = _post_generate(client, json={"cratons_first": False, "seed": 1, "num_plates": 10, "continental_fraction": 0.4})
    assert "4 continental" in resp.json()["events"][0]["message"]


def test_generate_with_land_fraction(client):
    resp = _post_generate(
        client,
        json={"seed": 1, "num_plates": 10, "continental_fraction": 0.7, "land_fraction": 0.29},
    )
    assert resp.status_code == 200


def test_generate_with_node_density(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "node_density": 4.0})
    assert resp.status_code == 200


def test_generate_with_the_coarsest_node_density(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "node_density": 0.5})
    assert resp.status_code == 200


def test_generate_with_unknown_node_density_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "node_density": 2.5})
    assert resp.status_code == 400


def test_generate_with_the_max_allowed_voronoi_points(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "voronoi_points": 2000})
    assert resp.status_code == 200


def test_generate_with_voronoi_points_over_the_max_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "voronoi_points": 2001})
    assert resp.status_code == 400


def test_generate_with_zero_voronoi_points_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "voronoi_points": 0})
    assert resp.status_code == 400


def test_generate_with_climate_density(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "climate_density": 2.0})
    assert resp.status_code == 200


def test_generate_with_the_finest_climate_density(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "climate_density": 4.0})
    assert resp.status_code == 200


def test_generate_with_unknown_climate_density_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "climate_density": 3.0})
    assert resp.status_code == 400


def test_generate_with_ocean_nside(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "ocean_nside": 32})
    assert resp.status_code == 200


def test_generate_with_unknown_ocean_nside_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "ocean_nside": 24})
    assert resp.status_code == 400


def test_render_defaults_to_plates_view_at_1100x611(client):
    _post_generate(client, json={"seed": 3, "num_plates": 6})
    resp = client.get("/world/render")
    assert resp.status_code == 200
    assert _decode_image(resp.json()).size == (1100, 611)


def test_elevation_map_thumbnail_serves_the_small_globe_map(client):
    _post_generate(client, json={"seed": 3, "num_plates": 6})
    resp = client.get(f"/worlds/{_default_session.world_id}/elevation-map", params={"width": 120, "height": 60})
    assert resp.status_code == 200
    assert _decode_image(resp.json()).size == (120, 60)
    assert client.get(f"/worlds/{_default_session.world_id}/elevation-map", params={"width": 0, "height": 60}).status_code == 400


@pytest.mark.usefixtures("climate_on")
def test_render_different_views_produce_different_images(client):
    """Not a pixel-exact check (that would just re-derive render_image.py's own math) --
    just confirms the `view` param actually changes what's drawn, at the HTTP layer."""
    _post_generate(client, json={"seed": 3, "num_plates": 8, "continental_fraction": 0.5})
    bodies = {
        view: client.get("/world/render", params={"view": view, "width": 300, "height": 200}).json()["image_base64"]
        for view in ("temperature", "plates", "platesDetail")
    }
    assert len(set(bodies.values())) == 3


def test_render_serves_the_map_overlay_layers(client):
    # #1132: the climate and plate-boundary overlays are transparent layers the client
    # composites over the Elevation, Biome and Elevation & Biome maps.
    _post_generate(client, json={"seed": 3, "num_plates": 6})
    resp = client.get("/world/render", params={"view": "plateBoundariesLayer", "width": 300, "height": 200})
    assert resp.status_code == 200
    image = _decode_image(resp.json())
    assert image.mode == "RGBA" and image.size == (300, 200)


def test_render_different_resolutions_produce_different_size_images(client):
    _post_generate(client, json={"seed": 3, "num_plates": 6})
    small = client.get("/world/render", params={"width": 200, "height": 100}).json()
    large = client.get("/world/render", params={"width": 800, "height": 400}).json()
    assert _decode_image(small).size == (200, 100)
    assert _decode_image(large).size == (800, 400)


@pytest.mark.usefixtures("validation_world")
def test_render_unknown_projection_returns_400(client):
    resp = client.get("/world/render", params={"projection": "mercator"})
    assert resp.status_code == 400


@pytest.mark.usefixtures("validation_world")
def test_render_unknown_view_returns_400(client):
    resp = client.get("/world/render", params={"view": "topographic"})
    assert resp.status_code == 400


@pytest.mark.usefixtures("validation_world")
def test_render_out_of_range_dimensions_return_400(client):
    assert client.get("/world/render", params={"width": 0, "height": 100}).status_code == 400
    assert client.get("/world/render", params={"width": 100, "height": 0}).status_code == 400
    assert client.get("/world/render", params={"width": 100_000, "height": 100}).status_code == 400


def test_generate_replaces_previous_world(client):
    _post_generate(client, json={"seed": 5, "num_plates": 6})
    resp = _post_generate(client, json={"seed": 6, "num_plates": 8})
    assert resp.json()["num_plates"] == 8 + len(MICROPLATE_TARGETS_KM2)


def test_generate_without_num_plates_picks_a_plausible_count(client):
    resp = _post_generate(client, json={"cratons_first": False, "seed": 7})
    assert resp.status_code == 200
    assert MIN_AUTO_PLATES <= resp.json()["num_plates"] <= MAX_AUTO_PLATES


def test_render_omitted_rotation_matches_explicit_identity(client):
    _post_generate(client, json={"seed": 8, "num_plates": 8})
    identity = "1,0,0,0,1,0,0,0,1"
    default_body = client.get("/world/render", params={"width": 300, "height": 200}).json()
    explicit_body = client.get("/world/render", params={"width": 300, "height": 200, "rotation": identity}).json()
    assert default_body["image_base64"] == explicit_body["image_base64"]


def test_render_nontrivial_rotation_changes_the_image(client):
    _post_generate(client, json={"seed": 8, "num_plates": 8})
    identity = "1,0,0,0,1,0,0,0,1"
    rotated = "0,0,1,0,1,0,-1,0,0"  # a valid 90-degree rotation matrix
    identity_body = client.get("/world/render", params={"width": 300, "height": 200, "rotation": identity}).json()
    rotated_body = client.get("/world/render", params={"width": 300, "height": 200, "rotation": rotated}).json()
    assert identity_body["image_base64"] != rotated_body["image_base64"]


@pytest.mark.usefixtures("validation_world")
def test_render_malformed_rotation_returns_400(client):
    assert client.get("/world/render", params={"rotation": "1,0,0,0,1,0,0,0"}).status_code == 400  # only 8 values
    assert client.get("/world/render", params={"rotation": "not,a,valid,rotation,matrix,at,all,here,either"}).status_code == 400
    assert client.get("/world/render", params={"rotation": "1,0,0,0,1,0,0,0,nan"}).status_code == 400


def test_plates_endpoint_matches_directly_generated_plate_state(client):
    resp = _post_generate(client, json={"seed": 11, "num_plates": 9, "continental_fraction": 0.5})
    assert resp.status_code == 200

    ground_truth = {p.plate_id: p for p in generate_plates(seed=11, num_plates=9, continental_fraction=0.5, node_density=_COARSE_GRIDS["node_density"])}
    body = client.get("/world/plates").json()
    assert len(body["plates"]) == len(ground_truth)

    for entry in body["plates"]:
        truth = ground_truth[entry["plate_id"]]
        assert entry["crust_type"] == truth.crust_type
        assert entry["num_points"] == truth.node_count()
        assert len(entry["outline"]) == len(truth.outline_world())
        assert len(entry["points"]) == truth.node_count()
        if truth.node_count() > 0:
            assert entry["bounding_ellipse"] is not None
            assert entry["bounding_ellipse"]["diameter_a_km"] >= entry["bounding_ellipse"]["diameter_b_km"] >= 0.0
        else:
            assert entry["bounding_ellipse"] is None


def test_plates_endpoint_reports_motion_shape_and_overlap_diagnostics(client):
    from app import mantle

    _post_generate(client, json={"seed": 11, "num_plates": 9, "continental_fraction": 0.5})
    plates = client.get("/world/plates").json()["plates"]

    for entry in plates:
        assert entry["speed_cm_per_yr"] >= 0.0
        # A freshly generated world is clamped into [MIN, MAX]; `at_max_rate` must agree with
        # the reported speed.
        assert entry["at_max_rate"] == (entry["speed_cm_per_yr"] >= mantle.rad_per_yr_to_cm_per_yr(mantle.MAX_PLATE_RATE) - 1e-9)
        assert 0.0 <= entry["submerged_fraction"] <= 1.0
        assert entry["age_years"] >= 0.0
        # A plate never overlaps itself. (Overlap is read by containment of cell centres, so it
        # can be one-sided where two lattices meet: A's centre inside B, but no centre of B's
        # inside A.)
        for over in entry["overlaps"]:
            assert over["plate_id"] != entry["plate_id"]
            assert 0.0 < over["fraction"] <= 1.0


def test_plate_at_returns_the_owning_plate_id(client):
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    plates = client.get("/world/plates").json()["plates"]
    target = next(p for p in plates if p["num_points"] > 0)
    x, y, z = target["points"][0]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/plate_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})
    assert resp.status_code == 200
    assert resp.json()["plate_id"] == target["plate_id"]


@pytest.mark.usefixtures("validation_world")
def test_plate_at_rejects_non_finite_query(client):
    assert client.get("/world/plate_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/plate_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


@pytest.mark.usefixtures("climate_on")
def test_sample_at_returns_a_full_point_report(client):
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    plates = client.get("/world/plates").json()["plates"]
    target = next(p for p in plates if p["num_points"] > 0)
    x, y, z = target["points"][0]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/sample_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {
        "lat_deg", "lon_deg", "elevation_m", "is_ocean", "biome_id", "biome",
        "temperature_c", "precipitation_mm", "plate_id", "bed_elevation_m", "surface_climate",
        "sea_ice_state", "sea_ice_fraction", "climate_availability",
    }
    assert body["climate_availability"] == "available"
    assert body["plate_id"] == target["plate_id"]
    assert isinstance(body["biome"], str) and body["biome"]
    assert math.isfinite(body["elevation_m"])
    assert math.isfinite(body["temperature_c"])
    assert body["precipitation_mm"] >= 0


@pytest.mark.usefixtures("climate_on")
def test_sample_at_reads_grounded_glacier_surface_and_bed(client):
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    world = _default_session.world
    plate = world.plates[0]
    points, elevation = plate.all_points_and_elevation()
    index = int(np.argmax(elevation))
    lat, lon = main.geometry.xyz_to_latlon(points[index])
    params = {"lat_deg": np.degrees(lat), "lon_deg": np.degrees(lon)}
    before = client.get("/world/sample_at", params=params).json()
    assert not before["is_ocean"]

    depth = np.zeros(len(elevation))
    depth[index] = 1000.0
    plate.set_fields_on_plate(glacier_depth=depth)
    after = client.get("/world/sample_at", params=params).json()
    assert after["bed_elevation_m"] == before["elevation_m"]
    assert after["elevation_m"] == pytest.approx(before["elevation_m"] + 1000.0)
    assert after["temperature_c"] == pytest.approx(before["temperature_c"] - main.climate.LAPSE_RATE_C_PER_KM)
    assert after["biome"] == "Ice Cap"
    assert after["surface_climate"]
    assert after["sea_ice_state"] is None


@pytest.mark.usefixtures("climate_on")
def test_sample_at_uses_the_terrain_surface_type_when_the_coarse_coast_disagrees(client):
    from app.hydroclimate import biomes

    _post_generate(client, json={"seed": 12, "num_plates": 8})
    world = _default_session.world
    points, bed, _owner = main.plates.collect_all_points(world.plates)
    lat, lon = (np.degrees(angle) for angle in main.geometry.xyz_to_latlon(points))
    fields = main.climate.compute_climate_cached(world)
    row, col = main.climate.grid_cell_indices(lat, lon, fields.is_ocean.shape)
    fine_ocean = bed <= world.sea_level_m
    coarse_ocean = fields.is_ocean[row, col]

    for is_ocean in (False, True):
        mismatch = np.flatnonzero((fine_ocean == is_ocean) & (coarse_ocean != is_ocean))
        index = mismatch[len(mismatch) // 2]
        response = client.get("/world/sample_at", params={"lat_deg": lat[index], "lon_deg": lon[index]})
        assert response.status_code == 200
        sample = response.json()
        assert sample["is_ocean"] is is_ocean
        assert (sample["biome_id"] in biomes.OCEAN_IDS) is is_ocean
        assert (sample["surface_climate"] in biomes.PELAGIC_NAMES) is is_ocean


@pytest.mark.parametrize(("latitude", "state", "half_year"), [
    (78., "perennial", True), (72., "seasonal", True), (66., "seasonal", False), (40., "ice-free", False),
])
@pytest.mark.usefixtures("climate_on")
def test_sample_at_reports_sea_ice_and_preserves_the_underlying_climate(client, latitude, state, half_year):
    from app.world import World

    _default_session.world = World(seed=0)
    response = client.get("/world/sample_at", params={"lat_deg": latitude, "lon_deg": 20.0})
    assert response.status_code == 200
    sample = response.json()
    assert sample["is_ocean"]
    assert sample["sea_ice_state"] == state
    assert (sample["biome"] == "Polar Sea Ice") is half_year
    assert (sample["sea_ice_fraction"] >= .5) is half_year
    assert sample["surface_climate"] != "Polar Sea Ice"
    if state == "perennial":
        assert sample["sea_ice_fraction"] == 1.0
        assert sample["temperature_c"] < -1.8
    elif state == "seasonal":
        assert 0. < sample["sea_ice_fraction"] < 1.0
    else:
        assert sample["sea_ice_fraction"] == 0.0


@pytest.mark.usefixtures("validation_world")
def test_sample_at_rejects_non_finite_query(client):
    assert client.get("/world/sample_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/sample_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_node_at_returns_the_owning_node_phi_theta_and_creation_year(client):
    import numpy as np

    _post_generate(client, json={"seed": 12, "num_plates": 8})
    plates = client.get("/world/plates").json()["plates"]
    target = next(p for p in plates if p["num_points"] > 0)
    x, y, z = target["points"][0]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/node_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"lat_deg", "lon_deg", "node", "removed"}
    assert body["removed"] is None  # nothing has been removed yet on a freshly generated world

    node = body["node"]
    assert node["plate_id"] == target["plate_id"]
    assert math.isfinite(node["phi"]) and math.isfinite(node["theta"])
    # New worlds have actual genesis rock ages before t=0; -1.0 stays reserved for old saves.
    assert node["node_created_years"] < 0.0
    assert node["node_created_years"] != -1.0

    # Round-trips through the owning plate's own frame back to (approximately) the query point.
    world_xyz = np.array([
        math.cos(node["phi"]) * math.cos(node["theta"]),
        math.cos(node["phi"]) * math.sin(node["theta"]),
        math.sin(node["phi"]),
    ])
    assert abs(np.linalg.norm(world_xyz) - 1.0) < 1e-9


@pytest.mark.usefixtures("validation_world")
def test_node_at_rejects_non_finite_query(client):
    assert client.get("/world/node_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/node_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_node_at_reports_a_nearby_removed_point(client):
    import numpy as np
    from app import geometry

    _post_generate(client, json={"seed": 12, "num_plates": 8})
    world = _default_session.world
    query_lat_deg, query_lon_deg = 10.0, 20.0
    query_xyz = geometry.latlon_to_xyz(math.radians(query_lat_deg), math.radians(query_lon_deg))
    world.elapsed_years = 7_000_000.0
    world.record_removed_points(np.array([query_xyz]), plate_id=99)

    resp = client.get("/world/node_at", params={"lat_deg": query_lat_deg, "lon_deg": query_lon_deg})
    assert resp.status_code == 200
    removed = resp.json()["removed"]
    assert removed is not None
    assert removed["plate_id"] == 99
    assert removed["removed_years"] == 7_000_000.0
    assert removed["distance_rad"] < 1e-6

    # Far from any removed point, no false match.
    far_resp = client.get("/world/node_at", params={"lat_deg": -query_lat_deg, "lon_deg": query_lon_deg + 180})
    assert far_resp.json()["removed"] is None


@pytest.mark.usefixtures("validation_world")
def test_elevation_point_at_rejects_non_finite_query(client):
    assert client.get("/world/elevation_point_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/elevation_point_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_elevation_point_at_returns_the_nearest_node(client):
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    plates_data = client.get("/world/plates").json()["plates"]
    target = next(p for p in plates_data if p["num_points"] > 0)
    x, y, z = target["points"][0]
    lat_deg = math.degrees(math.asin(max(-1.0, min(1.0, z))))
    lon_deg = math.degrees(math.atan2(y, x))

    resp = client.get("/world/elevation_point_at", params={"lat_deg": lat_deg, "lon_deg": lon_deg})

    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"plate_id", "point", "point_xyz"}
    assert body["plate_id"] == target["plate_id"]
    px, py, pz = body["point_xyz"]
    assert math.isclose(px * px + py * py + pz * pz, 1.0, abs_tol=1e-6)
    assert math.isfinite(body["point"]["phi"])
    assert math.isfinite(body["point"]["theta"])


def test_surface_node_lookup_uses_storage_neutral_node_id(client):
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    world = _default_session.world
    plate = next(plate for plate in world.plates if plate.node_count() > 0)
    node_id = plate.surface_nodes().node_ids[0]

    response = client.get(
        "/world/surface_node",
        params={"plate_id": plate.plate_id, "node_id_hi": str(int(node_id[0])), "node_id_lo": str(int(node_id[1]))},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["plate_id"] == plate.plate_id
    assert body["node_id"] == [str(int(node_id[0])), str(int(node_id[1]))]
    assert len(body["world_xyz"]) == len(body["local_xyz"]) == 3
    assert body["area_m2"] > 0.0
    assert body["area_is_exact"] is True

    invalid = client.get(
        "/world/surface_node",
        params={"plate_id": plate.plate_id, "node_id_hi": str(2**64), "node_id_lo": "0"},
    )
    assert invalid.status_code == 400


def test_rivers_and_river_at_are_empty_before_the_first_step(client):
    # hydrology_cache is None until erosion.py runs once (see World.hydrology_cache) --
    # /world/rivers should degrade to an empty list rather than erroring, same spirit as
    # /world/plates always having *something* right after generate.
    _post_generate(client, json={"cratons_first": False, "seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    resp = client.get("/world/rivers")
    assert resp.status_code == 200
    body = resp.json()
    assert body["rivers"] == []
    assert body["map_rivers"] == {"segments": [], "water_alpha": [], "canyon_alpha": [], "width_frac": []}
    assert client.get("/world/river_at", params={"lat_deg": 0, "lon_deg": 0}).json()["river_id"] is None


def test_rivers_returns_map_rivers_with_matching_array_lengths(client):
    _post_generate(client, json={"seed": 42, "num_plates": 6, "continental_fraction": 0.6, "node_density": 0.5, "climate_density": 0.5})
    step = _post_step(client, json={"years": 1_000_000})
    assert step.status_code == 200
    resp = client.get("/world/rivers")
    assert resp.status_code == 200
    map_rivers = resp.json()["map_rivers"]
    n = len(map_rivers["segments"])
    assert len(map_rivers["water_alpha"]) == n
    assert len(map_rivers["canyon_alpha"]) == n
    assert len(map_rivers["width_frac"]) == n
    for seg in map_rivers["segments"]:
        assert len(seg) == 2 and len(seg[0]) == 3 and len(seg[1]) == 3


def test_loaded_hydrology_cache_is_stale_when_external_source_fields_are_missing():
    cache = SimpleNamespace(
        flow_accum=np.zeros(3),
        discharge_m3_s=np.zeros(3),
        lake_external_supply_m3_per_yr=np.zeros(3),
        lake_external_wet_precip_m3_per_yr=np.zeros(3),
        lake_external_dry_runoff_m3_per_yr=np.zeros(3),
    )

    assert main._hydrology_cache_is_stale(cache)
    cache.lake_external_meltwater_m3_per_yr = np.zeros(3)
    assert not main._hydrology_cache_is_stale(cache)
    cache.lake_external_supply_m3_per_yr = np.zeros(2)
    assert main._hydrology_cache_is_stale(cache)


@pytest.mark.usefixtures("validation_world")
def test_river_at_rejects_non_finite_query(client):
    assert client.get("/world/river_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/river_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_lakes_and_lake_at_are_empty_before_the_first_step(client):
    # hydrology_cache is None until erosion.py runs once, same degrade-to-empty contract
    # /world/rivers already has -- see test_rivers_and_river_at_are_empty_before_the_first_step.
    _post_generate(client, json={"cratons_first": False, "seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    resp = client.get("/world/lakes")
    assert resp.status_code == 200
    assert resp.json()["lakes"] == []
    at = client.get("/world/lake_at", params={"lat_deg": 0, "lon_deg": 0}).json()
    assert at == {"kind": "no_basin", "basin": None}




@pytest.mark.usefixtures("validation_world")
def test_lake_at_rejects_non_finite_query(client):
    assert client.get("/world/lake_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/lake_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_faults_is_empty_right_after_generate(client):
    # No fault spawns before the first step, same degrade-to-empty contract /world/rivers has.
    _post_generate(client, json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    resp = client.get("/world/faults")
    assert resp.status_code == 200
    assert resp.json()["faults"] == []
    assert resp.json()["fault_systems"] == []
    assert client.get("/world/fault_at", params={"lat_deg": 0, "lon_deg": 0}).json()["fault_id"] is None


@pytest.mark.usefixtures("validation_world")
def test_fault_at_rejects_non_finite_query(client):
    assert client.get("/world/fault_at", params={"lat_deg": "nan", "lon_deg": 0}).status_code == 400
    assert client.get("/world/fault_at", params={"lat_deg": 0, "lon_deg": "inf"}).status_code == 400


def test_faults_returns_well_formed_entries_after_stepping(client):
    # Coarse grids, 10 steps (was default density, 20 steps; #826).
    _post_generate(client, json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5, "node_density": 0.5, "climate_density": 0.5, "fluid_density": 0.5})
    for _ in range(10):
        _post_step(client, json={"years": 1_000_000})
    body = client.get("/world/faults").json()
    assert body["faults"], "expected some faults after 20 Myr"
    f = body["faults"][0]
    assert f["kind"] in {"normal", "reverse", "strike_slip"}
    assert len(f["trace"]) >= 2 and all(len(p) == 3 for p in f["trace"])
    assert f["length_km"] > 0.0
    assert "system_id" in f

    # Boundary faults (faults.generate_boundary_faults) come through the same list, flagged
    # `boundary` and with a null lifespan (never aged / retired).
    boundary_faults = [x for x in body["faults"] if x["boundary"]]
    assert len(boundary_faults) > 20, "boundary faults should line the plate boundaries"
    assert all(x["lifespan_myr"] is None for x in boundary_faults)
    assert all(not x["boundary"] or x["kind"] in {"normal", "reverse", "strike_slip"} for x in body["faults"])

    # Fault systems: well-formed, and every strand's system_id points at a real system.
    systems = body["fault_systems"]
    system_ids = {s["system_id"] for s in systems}
    for s in systems:
        assert s["kind"] in {"normal", "reverse", "strike_slip"}
        assert len(s["trace"]) >= 2 and all(len(p) == 3 for p in s["trace"])
        assert s["length_km"] > 0.0
    for strand in body["faults"]:
        if strand["system_id"] is not None:
            assert strand["system_id"] in system_ids
    # a click on the first fault's own midpoint hit-tests back to it
    mid = f["trace"][len(f["trace"]) // 2]
    lat = math.degrees(math.asin(max(-1.0, min(1.0, mid[2]))))
    lon = math.degrees(math.atan2(mid[1], mid[0]))
    assert client.get("/world/fault_at", params={"lat_deg": lat, "lon_deg": lon}).json()["fault_id"] == f["fault_id"]


def test_volcanoes_preserve_sparse_legacy_fields(client, validation_world):
    from .quad_fixtures import quad_plate

    plate = quad_plate(1, columns=range(1), is_volcano=True)
    plate._fields.pop("elevation", None)
    validation_world.plates = [plate]
    before = {key: values.copy() for key, values in plate._fields.items()}
    for _ in range(2):
        entry, = client.get("/world/volcanoes").json()["volcanoes"]
        assert entry["provenance"] == {"vent": ["unknown"], "marker": []}
    assert before.keys() == plate._fields.keys()
    for key in before:
        np.testing.assert_array_equal(plate._fields[key], before[key])


def test_volcanoes_returns_well_formed_entries(client):
    # Control the two activity states here. The 144 Myr emergence check runs nightly (#1340).
    _post_generate(client, json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    assert client.get("/world/volcanoes").json()["volcanoes"] == []

    with _default_session.lock:
        plate = next(p for p in _default_session.world.plates if p.node_count() >= 5)
        points, _, _ = plates.collect_all_points([plate])
        n = plate.node_count()
        volcano = np.zeros(n, dtype=bool)
        marker = np.zeros(n, dtype=bool)
        remaining = np.zeros(n)
        # 0: active physical, 1: dormant physical, 2: marker-only,
        # 3: marker + unrelated positive countdown, 4: active physical + marker overlap.
        volcano[[0, 1, 4]] = True
        marker[[2, 3, 4]] = True
        remaining[[0, 3, 4]] = [1.0, 5.0, 1.0]
        plate.set_fields_on_plate(
            is_volcano=volcano,
            volcano_marker=marker,
            volcano_active_years_remaining=remaining,
        )

    entries = client.get("/world/volcanoes").json()["volcanoes"]
    assert len(entries) == 5
    assert entries[0]["provenance"] == {"vent": ["unknown"], "marker": []}
    assert entries[2]["provenance"] == {"vent": [], "marker": ["unknown"]}
    assert entries[4]["provenance"] == {"vent": ["unknown"], "marker": ["unknown"]}
    for entry, point, active in zip(entries, points[:5], (True, False, False, False, True), strict=True):
        assert len(entry["position"]) == 3 and all(isinstance(c, float) for c in entry["position"])
        assert entry["position"] == pytest.approx(point, abs=1e-6)
        assert entry["active"] is active


def test_real_arc_and_hotspot_producers_reach_volcano_endpoint_and_cross_section(client):
    """End-to-end integration (#1316): genuine `deform_columns` arc markers and
    `plumes.apply` tail markers propagate to `/world/volcanoes` (with `active: False`)
    and real `cross_section._world_surface`."""
    from types import SimpleNamespace
    from app import cross_section, elevation_lines, lithosphere_plate, plumes, rheology

    _post_generate(client, json={"seed": 22, "num_plates": 4, "continental_fraction": 0.5, "node_density": 0.5})
    with _default_session.lock:
        world = _default_session.world
        cont_plate = next(p for p in world.plates if p.crust_type == "continental" and p.node_count() >= 4)
        ocean_plate = next(p for p in world.plates if p.plate_id != cont_plate.plate_id and p.node_count() >= 1)
        n = cont_plate.node_count()
        spacing = elevation_lines.line_spacing_rad(world.node_density)
        pts = cont_plate.all_points_and_elevation()[0]
        ctx = SimpleNamespace(
            convergent=np.zeros(n, dtype=bool),
            divergent=np.zeros(n, dtype=bool),
            transform=np.zeros(n, dtype=bool),
            contested=np.zeros(n, dtype=bool),
            shrinkable=np.zeros(n, dtype=bool),
            accrete=np.zeros(n, dtype=bool),
            terrane=np.zeros(n, dtype=bool),
            closing_rate=np.full(n, 0.05 / rheology.SECONDS_PER_YEAR),
            arc_band=np.ones(n, dtype=bool),
            arc_intensity=np.ones(n),
            fault_influence=np.ones(n),
            suppress_growth=np.zeros(n, dtype=bool),
            oceanic_override_retreat_budget_hc=np.zeros(n),
            suture_hm_subduct=np.zeros(n),
            suture_upper_plate_id=np.full(n, -1, dtype=np.int64),
            orogen_amount=0.0,
            orogen_contested_strength=0.0,
            fault_noise=None,
            own_points=pts,
            spacing_rad=spacing,
            inputs=SimpleNamespace(
                neighbor_is_oceanic=np.ones(n, dtype=bool),
                dist_to_neighbor=np.full(n, 0.5 * spacing),
                own_crust_type_codes=cont_plate.collect("crust_type_code"),
            ),
        )
        fields = {name: cont_plate.collect(name) for name in lithosphere_plate.COLUMN_FIELDS}
        updated = lithosphere_plate.deform_columns(
            world, cont_plate, ctx, fields, lambda: None, cont_plate.node_areas_m2(), 0, 1e6,
        )
        cont_plate.set_fields_on_plate(**updated)
        assert cont_plate.collect("volcano_marker").any()

        # Add a live hotspot tail over the second plate and run plumes.apply.
        tail_pos = ocean_plate.all_points_and_elevation()[0][0]
        tail_pos = tail_pos / np.linalg.norm(tail_pos)
        world.plume_multiplier = 1.0
        world.simulate_plate_movement = True
        world.plume_stream = {"head": [10**9, 1e18], "tail": [10**9, 1e18]}
        world.elapsed_years = 1e6
        world.mantle_plumes = [
            plumes.MantlePlume(
                plume_id=-42,
                position=tuple(tail_pos.tolist()),
                born_years=-1e6,
                tail_flux_m3_per_yr=5e7,
                tail_end_years=50e6,
            )
        ]
        plumes.apply(world, 1e6)
        assert ocean_plate.collect("volcano_marker").any()

        all_pts, _, _ = plates.collect_all_points(world.plates)
        visible, active = plates.collect_all_volcano_display(world.plates)
        assert not np.any(plates.collect_all_is_volcano(world.plates))
        _xyz, sec_fields, _cont = cross_section._world_surface(world)
        assert int(sec_fields["volcano_marker"].sum()) == int(visible.sum())

    entries = client.get("/world/volcanoes").json()["volcanoes"]
    assert len(entries) == int(visible.sum()) and len(entries) >= 2
    assert all(e["active"] is False for e in entries)
    owners = sec_fields["plate_id"][visible]
    assert [e["provenance"] for e in entries] == [
        {"marker": ["continental_arc" if owner == cont_plate.plate_id else "hotspot_tail"], "vent": []}
        for owner in owners
    ]
    for entry, pt in zip(entries, all_pts[visible], strict=True):
        assert entry["position"] == pytest.approx(pt, abs=1e-6)
        assert not np.any(active)


def test_stranded_basins_is_empty_before_the_first_step(client):
    _post_generate(client, json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    resp = client.get("/world/stranded_basins")
    assert resp.status_code == 200
    body = resp.json()
    assert body["stranded_basins"] == []
    assert body["sea_level_m"] == 0.0


def test_stranded_basins_returns_well_formed_entries_after_stepping(client):
    _post_generate(client, json={"seed": 20, "num_plates": 10, "continental_fraction": 0.5})
    _post_step(client, json={"years": 3_000_000})
    body = client.get("/world/stranded_basins").json()
    for basin in body["stranded_basins"]:
        assert basin["depth_below_sea_level_m"] > 0.0
        assert basin["floor_elevation_m"] < body["sea_level_m"]
        assert basin["catchment_node_count"] >= 1
        assert basin["steps_seen"] >= 1
        assert basin["persisted_years"] >= 0.0


def test_stranded_basin_summary_wire_shape():
    from app.main import _stranded_basin_summary
    from app.hydroclimate.stranded_basins import StrandedBasin

    basin = StrandedBasin(
        floor_elevation_m=-1770.58,
        depth_below_sea_level_m=1770.58,
        catchment_node_count=435,
        flooded_node_count=412,
        water_elevation_m=-1750.2,
        centroid_xyz=(0.6234567, 0.55, -0.21),
        centroid_lat_deg=-12.3,
        centroid_lon_deg=45.6,
        floor_xyz=(0.61, 0.56, -0.22),
        first_seen_years=72_700_000.0,
        persisted_years=12_400_000.0,
        steps_seen=124,
    )
    out = _stranded_basin_summary(basin)
    assert out["floor_elevation_m"] == -1770.6  # rounded to 1 dp
    assert out["catchment_node_count"] == 435 and out["flooded_node_count"] == 412
    assert len(out["centroid_xyz"]) == 3 and out["centroid_xyz"][0] == 0.623457
    assert out["persisted_years"] == 12_400_000.0 and out["steps_seen"] == 124


@pytest.mark.usefixtures("climate_on")
def test_stats_returns_expected_shape(client):
    _post_generate(client, json={"seed": 13, "num_plates": 8, "continental_fraction": 0.5})
    resp = client.get("/world/stats")
    assert resp.status_code == 200
    body = resp.json()

    assert body["elapsed_years"] == 0.0
    assert 0.0 <= body["land_fraction"] <= 1.0
    assert 0.0 <= body["ocean_fraction"] <= 1.0
    assert math.isclose(body["land_fraction"] + body["ocean_fraction"], 1.0, abs_tol=1e-9)
    assert body["elevation_min_m"] <= body["elevation_mean_m"] <= body["elevation_max_m"]
    # A seed/continental_fraction generating both crust types should have both land and
    # ocean grid cells, so none of these should fall back to their None (empty-mask) case.
    for key in (
        "land_temperature_min_c", "land_temperature_max_c", "land_temperature_mean_c",
        "air_temperature_min_c", "air_temperature_max_c", "air_temperature_mean_c",
        "ocean_temperature_min_c", "ocean_temperature_max_c", "ocean_temperature_mean_c",
    ):
        assert body[key] is not None
    assert body["precipitation_min_mm"] <= body["precipitation_mean_mm"] <= body["precipitation_max_mm"]
    # Both biome breakdowns are present and each sums to ~1 over its own domain (land / ocean).
    assert math.isclose(sum(body["biome_land_fraction"].values()), 1.0, abs_tol=1e-6)
    assert math.isclose(sum(body["biome_ocean_fraction"].values()), 1.0, abs_tol=1e-6)


@pytest.mark.usefixtures("climate_on")
def test_stats_history_records_generate_and_each_step_and_survives_save_load(client):
    # The whole point of World.stats_history (see world.py/persistence.py): a save/load round
    # trip should keep the Stats panel's history charts, not silently drop them.
    _post_generate(client, json={"seed": 13, "num_plates": 8, "continental_fraction": 0.5})
    history = client.get("/world/stats_history").json()
    assert history["format"] == "columnar-v1"
    assert history["length"] == 1
    assert history["columns"]["elapsed_years"] == [0.0]
    land_biomes = history["columns"]["biome_land_fraction"]
    assert land_biomes["states"] == [2]
    assert land_biomes["keys"]
    assert all(len(values) == 1 for values in land_biomes["columns"].values())

    _post_step(client, json={"years": 1_000_000})
    history = client.get("/world/stats_history").json()
    assert history["length"] == 2
    assert history["columns"]["elapsed_years"] == [0.0, 1_000_000.0]

    saved = client.get("/world/save").content
    _post_generate(client, json={"seed": 99, "num_plates": 4})  # replace with something else
    assert client.get("/world/stats_history").json()["columns"]["elapsed_years"] == [0.0]

    client.post("/world/load", content=saved)
    reloaded_history = client.get("/world/stats_history").json()
    assert reloaded_history["columns"]["elapsed_years"] == [0.0, 1_000_000.0]
    assert reloaded_history == history


def test_stats_history_columns_keep_mixed_full_and_partial_rows_aligned():
    # A run toggled between climate on and off holds rows with real grid metrics and rows with
    # null scalars and empty biome maps (#1295); the columnar transfer keeps one entry per row.
    full = {"elapsed_years": 0.0, "land_fraction": 0.3, "biome_land_fraction": {"Tundra": 1.0}}
    partial = {"elapsed_years": 1.0, "land_fraction": None, "biome_land_fraction": {}}

    columns = main._columnar_stats_history([full, partial, full])["columns"]

    assert columns["land_fraction"] == [0.3, None, 0.3]
    assert columns["biome_land_fraction"]["states"] == [2, 1, 2]
    assert columns["biome_land_fraction"]["columns"] == {"Tundra": [1.0, None, 1.0]}


def test_save_then_load_round_trips_the_exact_world_state(client):
    _post_generate(client, json={"seed": 5, "num_plates": 8, "continental_fraction": 0.5})
    _post_step(client, json={"years": 2_000_000})
    generated_summary = client.get("/world/plates").json()

    saved = client.get("/world/save")
    assert saved.status_code == 200
    assert saved.headers["content-type"] == "application/octet-stream"
    assert "attachment" in saved.headers["content-disposition"]

    # Advance further so the live world visibly differs from the snapshot just saved.
    _post_step(client, json={"years": 2_000_000})
    assert client.get("/world/render").json()["elapsed_years"] == 4_000_000.0

    loaded = client.post("/world/load", content=saved.content)
    assert loaded.status_code == 200
    body = loaded.json()
    assert body["seed"] == 5
    assert body["elapsed_years"] == 2_000_000.0
    assert client.get("/world/plates").json() == generated_summary


def test_load_with_malformed_bytes_returns_400(client):
    resp = client.post("/world/load", content=b"definitely not a saved world")
    assert resp.status_code == 400
    assert "not a v5 .bloom save" in resp.json()["detail"]


def test_load_rejects_an_upload_over_the_size_cap(client, monkeypatch, tmp_path):
    # A huge upload must be refused while it is still streaming in (#376): a hosted
    # container has no RAM to spare for buffering it before unpickling even starts.
    # Spool into the test's tmp dir and require it to be empty afterwards: the refused
    # upload's temp file must not leak.
    monkeypatch.setattr(main, "MAX_LOAD_WORLD_BYTES", 10)
    real_mkstemp = tempfile.mkstemp

    def mkstemp_in_tmp_dir(*args, **kwargs):
        kwargs.setdefault("dir", str(tmp_path))
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp_in_tmp_dir)
    resp = client.post("/world/load", content=b"PK\x03\x04" + b"0123456789ABCDEF")
    assert resp.status_code == 413
    assert list(tmp_path.iterdir()) == []


def test_load_reports_a_save_from_a_newer_build_as_unsupported(client):
    import io
    import json
    import zipfile

    _post_generate(client, json={"seed": 5, "num_plates": 4})
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(client.get("/world/save").content)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "manifest.json":
                data = json.dumps({**json.loads(data), "version": 999}).encode()
            dst.writestr(item, data)
    resp = client.post("/world/load", content=out.getvalue())
    assert resp.status_code == 400
    assert "unsupported save format version" in resp.json()["detail"]


def test_load_enforces_online_v5_manifest_cap_and_allows_over_16_mib(client, monkeypatch):
    import io
    import json
    import zipfile
    from app import npz_save

    raw = _saved_bytes(client, seed=5)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for item in src.infolist():
            data = src.read(item.filename)
            if item.filename == "manifest.json":
                manifest = json.loads(data)
                manifest["_pad"] = "x" * (17 * 1024 * 1024)
                data = json.dumps(manifest).encode()
            dst.writestr(item, data)
    padded = out.getvalue()
    assert client.post("/world/load", content=padded).status_code == 200

    monkeypatch.setattr(npz_save, "MAX_V5_MANIFEST_BYTES", 1024)
    resp = client.post("/world/load", content=padded)
    assert resp.status_code == 400
    assert "manifest exceeds" in resp.json()["detail"]


def test_uploads_refuse_a_legacy_pickled_save_without_unpickling_it(client, monkeypatch):
    # #555 F1: unpickling runs code, so no upload route loads a v1-v4 save. The loader must
    # never be reached, and the refusal says how to convert the file offline.
    import pickle

    from app import persistence

    def unreachable(*_args, **_kwargs):
        raise AssertionError("a pickled upload reached the loader")

    monkeypatch.setattr(persistence, "load_world_file", unreachable)
    monkeypatch.setattr(persistence, "load_world_name_file", unreachable)
    legacy = pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 4, "world": None})
    for path in ("/world/load", "/worlds/import"):
        for body in (legacy, b"", b"PK"):  # a pickle, an empty body, a truncated zip magic
            resp = client.post(path, content=body)
            assert resp.status_code == 400, (path, body)
            assert "bin/convert_saves.py" in resp.json()["detail"]


def _saved_bytes(client, seed=5):
    """A v5 save of a small generated world, via the default test session (whose
    record name, "test", the save's manifest therefore carries)."""
    _post_generate(client, json={"seed": seed, "num_plates": 4})
    return client.get("/world/save").content


def _saved_bytes_with_name(client, name):
    saved = _saved_bytes(client)
    with zipfile.ZipFile(io.BytesIO(saved)) as source:
        manifest = json.loads(source.read("manifest.json"))
        manifest["name"] = name
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
            target.writestr("manifest.json", json.dumps(manifest))
            for info in source.infolist():
                if info.filename != "manifest.json":
                    target.writestr(info, source.read(info.filename))
    return out.getvalue()


@pytest.mark.parametrize(
    "request_body",
    [
        {"num_plates": -1},
        {"num_plates": 0},
        {"num_plates": main.MAX_GENERATE_PLATES + 1},
        {"num_mantle_centers": -1},
        {"num_mantle_centers": main.MAX_GENERATE_MANTLE_CENTERS + 1},
    ],
)
def test_generate_rejects_unbounded_plate_and_mantle_counts(client, request_body):
    response = client.post("/world/generate", json=request_body)
    assert response.status_code == 400


@pytest.mark.parametrize(
    "request_body",
    [
        {"num_plates": 1},
        {"num_plates": main.MAX_GENERATE_PLATES},
        {"num_mantle_centers": 0},
        {"num_mantle_centers": main.MAX_GENERATE_MANTLE_CENTERS},
    ],
)
def test_generate_resource_limits_accept_boundaries(request_body):
    main._validate_generate_resource_limits(main.GenerateRequest(**request_body))


def test_import_rejects_an_overlong_query_name_before_loading(client, monkeypatch):
    def unexpected_load(_upload):
        raise AssertionError("invalid query name reached the save loader")

    monkeypatch.setattr(persistence, "load_world_file", unexpected_load)
    response = client.post("/worlds/import", params={"name": "x" * 101}, content=b"not read")
    assert response.status_code == 422


def test_import_ignores_an_overlong_manifest_name(client):
    saved = _saved_bytes_with_name(client, "x" * 101)
    response = client.post("/worlds/import", params={"name": "Valid name"}, content=saved)
    assert response.status_code == 201
    assert response.json()["name"] == "Valid name"


@pytest.mark.parametrize("route", ["/world/load", "/worlds/import"])
def test_upload_routes_load_saves_off_the_event_loop(client, monkeypatch, route):
    saved = _saved_bytes(client)
    loop_threads = []
    loader_threads = []
    real_to_thread = asyncio.to_thread
    real_loader = persistence.load_world_file

    async def recording_to_thread(func, *args, **kwargs):
        loop_threads.append(threading.get_ident())
        return await real_to_thread(func, *args, **kwargs)

    def recording_loader(upload):
        loader_threads.append(threading.get_ident())
        return real_loader(upload)

    monkeypatch.setattr(main.asyncio, "to_thread", recording_to_thread)
    monkeypatch.setattr(persistence, "load_world_file", recording_loader)
    params = {"allow_duplicate": True} if route == "/worlds/import" else None
    response = client.post(route, params=params, content=saved)

    assert response.status_code in (200, 201)
    assert loop_threads
    assert loader_threads
    assert all(loader_thread not in loop_threads for loader_thread in loader_threads)


def test_world_replacement_can_wait_for_compute_without_stalling_async_requests(client, monkeypatch):
    from unittest.mock import AsyncMock

    monkeypatch.setattr(main, "_spool_upload_to_tempfile", AsyncMock(return_value="ignored"))
    world = SimpleNamespace(hydrology_cache=None)
    monkeypatch.setattr(main, "_load_uploaded_world", lambda path: (None, world))
    monkeypatch.setattr(main, "_summary", lambda *args: {})
    monkeypatch.setattr(main, "_session_or_404", lambda *args, **kwargs: _default_session)
    released = threading.Event()

    async def run():
        loop = asyncio.get_running_loop()

        def publish(session, replacement):
            assert session.lock.locked()
            # A different request on the same event loop can release the wait.
            loop.call_soon_threadsafe(released.set)
            assert released.wait(2)

        monkeypatch.setattr(main, "_set_world", publish)
        await main.load_world(_default_session.world_id, None)

    asyncio.run(run())


def test_import_adds_a_new_record_and_leaves_the_open_world_alone(client):
    # #652: File > Load World must not destroy the current planet.
    saved = _saved_bytes(client, seed=5)
    resp = client.post("/worlds/import", params={"name": "Second"}, content=saved)
    assert resp.status_code == 201
    record = resp.json()
    assert record["name"] == "Second"
    assert record["summary"]["seed"] == 5
    worlds = client.get("/worlds").json()["worlds"]
    assert len(worlds) == 2
    default = next(w for w in worlds if w["world_id"] == _default_session.world_id)
    assert default["summary"]["seed"] == 5
    assert default["summary"]["elapsed_years"] == 0.0


def test_import_works_with_no_worlds_yet(client):
    # #652: loading is allowed when the server holds no worlds at all.
    saved = _saved_bytes(client, seed=5)
    assert client._inner.delete(f"/worlds/{_default_session.world_id}").status_code == 200
    resp = client.post("/worlds/import", params={"name": "First"}, content=saved)
    assert resp.status_code == 201
    assert resp.json()["name"] == "First"
    assert len(client.get("/worlds").json()["worlds"]) == 1


def test_import_restores_the_manifest_name(client):
    # #652: without an explicit name the record takes the save's stamped name.
    client._inner.patch(f"/worlds/{_default_session.world_id}", json={"name": "Named"})
    saved = _saved_bytes(client, seed=5)
    client._inner.patch(f"/worlds/{_default_session.world_id}", json={"name": "test"})
    resp = client.post("/worlds/import", content=saved)
    assert resp.status_code == 201
    assert resp.json()["name"] == "Named"


def test_import_duplicate_name_reports_conflict_with_same_planet_options(client):
    # #652: the manifest name "test" collides with the default session, so the
    # first import is a 409 carrying the dialog's three options; keeping both
    # (a) and the suggested rename (b) then succeed.
    saved = _saved_bytes(client, seed=5)
    resp = client.post("/worlds/import", content=saved)
    assert resp.status_code == 409
    conflict = resp.json()["detail"]
    assert conflict["duplicate_name"] == "test"
    assert conflict["existing_world_id"] == _default_session.world_id
    assert conflict["same_planet"] is True
    assert conflict["uploaded_elapsed_years"] == 0.0
    assert conflict["existing_elapsed_years"] == 0.0
    assert conflict["suggested_name"] == "test (1)"
    kept = client.post("/worlds/import", params={"allow_duplicate": True}, content=saved)
    assert kept.status_code == 201
    assert kept.json()["name"] == "test"
    renamed = client.post("/worlds/import", params={"name": conflict["suggested_name"]}, content=saved)
    assert renamed.status_code == 201
    assert renamed.json()["name"] == "test (1)"


def test_import_duplicate_name_from_another_seed_is_not_the_same_planet(client):
    # #652: equal seeds mean the same planet at another date; different seeds
    # are just a name collision, and the dialog must not claim otherwise.
    saved5 = _saved_bytes(client, seed=5)
    assert client.post("/worlds/import", params={"name": "Other"}, content=saved5).status_code == 201
    saved6 = _saved_bytes(client, seed=6)
    resp = client.post("/worlds/import", params={"name": "Other"}, content=saved6)
    assert resp.status_code == 409
    assert resp.json()["detail"]["same_planet"] is False


def test_import_with_malformed_bytes_returns_400(client):
    resp = client.post("/worlds/import", content=b"definitely not a saved world")
    assert resp.status_code == 400
    assert "not a v5 .bloom save" in resp.json()["detail"]


def test_animate_advances_the_world_and_streams_progress_then_an_mp4(client):
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = client.post(
        "/world/animate",
        json={"projection": "eckert4", "view": "plates", "width": 200, "height": 110, "step_years": 1_000_000, "num_frames": 3},
    )
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    progress = [m for m in messages if m["type"] == "progress"]
    assert [m["frame"] for m in progress] == [1, 2, 3]
    assert all(m["total"] == 3 for m in progress)
    # Each progress tick carries that frame's own PNG so the client can paint it live.
    assert all(Image.open(io.BytesIO(base64.b64decode(m["image_base64"]))).size == (200, 110) for m in progress)
    # ...and its own elapsed_years, so the client can drive a live counter off the stream
    # instead of it sitting frozen until the final "done" message.
    assert [m["elapsed_years"] for m in progress] == [0.0, 1_000_000.0, 2_000_000.0]

    done = messages[-1]
    assert done["type"] == "done"
    assert done["mime"] == "video/mp4"
    assert done["elapsed_years"] == 2_000_000.0  # (num_frames - 1) * steps_per_frame * step_years

    video = base64.b64decode(done["video_base64"])
    assert video[4:12] == b"ftypisom"  # an MP4 container
    with av.open(io.BytesIO(video)) as container:
        assert sum(1 for _ in container.decode(video=0)) == 3


def test_animate_publishes_each_step_s_phases_on_the_runner(client, monkeypatch):
    # #801: a recording's overlay and /view name the phase of the step under way, from the same
    # spans Play publishes, and the phase is cleared once each frame's steps end.
    from app import trace

    @trace.traced("Updating faults", trace.PLATES, user=True)
    def faults():
        pass

    def fake_progress(session, world, years):
        faults()
        yield ("progress", 1.0, "Balancing sea level")

    _post_generate(client, json={"seed": 9, "num_plates": 3, "node_density": 0.5})
    published = []
    monkeypatch.setattr(_default_session.runner, "set_phase", lambda label, group=None, fraction=0.0: published.append(label))
    monkeypatch.setattr(main, "_step_progress", fake_progress)
    resp = client.post(
        "/world/animate",
        json={"projection": "eckert4", "view": "plates", "width": 80, "height": 44, "step_years": 1_000_000, "num_frames": 2},
    )
    assert resp.status_code == 200
    assert published == ["Updating faults", None]
    assert client.get("/world/run").json()["phase"] is None


def test_animate_keeps_the_stream_alive_while_one_step_runs_longer_than_the_watchdog(monkeypatch):
    # #801: heartbeats used to fire only between steps, so one step slower than the client's idle
    # watchdog (3 minutes) looked like a dead server. The wait now sends a heartbeat every interval.
    import time
    from types import SimpleNamespace

    monkeypatch.setattr(main, "ANIMATION_KEEPALIVE_INTERVAL_S", 0.05)
    session = SimpleNamespace(runner=None)

    def slow():
        time.sleep(0.3)
        yield ("progress", 1, 2, b"", 0.0)

    lines = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    gen = main._next_animation_message(session, SimpleNamespace(elapsed_years=7.0), slow(), 0, 2, pool)
    try:
        while True:
            lines.append(next(gen))
    except StopIteration as done:
        message = done.value
    beats = [json.loads(line) for line in lines]
    assert len(beats) >= 3
    assert all(b == {"type": "heartbeat", "frame": 1, "total": 2, "elapsed_years": 7.0} for b in beats)
    assert message[0] == "progress"


def test_the_final_flush_heartbeat_stays_within_the_frame_total(monkeypatch):
    # Gemini review on #993: after the last frame, a slow encoder flush must not report frame total + 1.
    import time
    from types import SimpleNamespace

    monkeypatch.setattr(main, "ANIMATION_KEEPALIVE_INTERVAL_S", 0.05)
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    def slow():
        time.sleep(0.2)
        yield ("done", b"", False, None)

    gen = main._next_animation_message(SimpleNamespace(runner=None), SimpleNamespace(elapsed_years=0.0), slow(), 2, 2, pool)
    beats = []
    try:
        while True:
            beats.append(json.loads(next(gen)))
    except StopIteration:
        pass
    assert beats and all(b["frame"] == 2 for b in beats)


def test_animate_stops_sending_keepalives_once_the_phase_has_not_moved_for_the_stall_limit(monkeypatch):
    # #801: a step that has shown no new phase for the stall limit is hung, not slow, so the
    # keepalives stop and the client's watchdog reports it.
    import time
    from types import SimpleNamespace

    monkeypatch.setattr(main, "ANIMATION_KEEPALIVE_INTERVAL_S", 0.05)
    monkeypatch.setattr(main, "ANIMATION_KEEPALIVE_STALL_LIMIT_S", 0.12)
    session = SimpleNamespace(runner=None)

    def slow():
        time.sleep(0.5)
        yield ("done", b"", False, None)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    gen = main._next_animation_message(session, SimpleNamespace(elapsed_years=0.0), slow(), 0, 2, pool)
    count = 0
    try:
        while True:
            next(gen)
            count += 1
    except StopIteration:
        pass
    assert 1 <= count <= 3


@pytest.mark.usefixtures("validation_world")
def test_a_manual_step_publishes_its_phases_and_clears_them(client, monkeypatch):
    # #801 review: /view names the phase of a manual Step too, not only Play, animation and guests.
    from app import trace

    @trace.traced("Updating faults", trace.PLATES, user=True)
    def faults():
        pass

    def fake_progress(session, world, years):
        faults()
        yield ("progress", 1.0, "Balancing sea level")

    published = []
    monkeypatch.setattr(_default_session.runner, "set_phase", lambda label, group=None, fraction=0.0: published.append(label))
    monkeypatch.setattr(main, "_step_progress", fake_progress)
    resp = client.post("/world/step", json={"years": 1_000.0})
    assert resp.status_code == 200
    assert published == ["Updating faults", None]


def test_animate_forwards_heartbeats_while_a_frame_batch_runs_slowly(client, monkeypatch):
    # GitHub issue #611: the client's idle watchdog aborts the stream after minutes
    # without bytes. A slow step batch must surface as imageless heartbeat lines --
    # no checkpoint, no render -- that reset that timer without disturbing the run.
    from app import render_image

    now = [0.0]

    def _fast_clock():
        now[0] += render_image.ANIMATION_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = client.post(
        "/world/animate",
        json={"projection": "eckert4", "view": "plates", "width": 64, "height": 64, "step_years": 100_000, "num_frames": 3},
    )
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert [m["type"] for m in messages] == ["progress", "heartbeat", "progress", "heartbeat", "progress", "done"]
    progress = [m for m in messages if m["type"] == "progress"]
    assert [m["frame"] for m in progress] == [1, 2, 3]
    assert [m["elapsed_years"] for m in progress] == [0.0, 100_000.0, 200_000.0]
    heartbeats = [m for m in messages if m["type"] == "heartbeat"]
    assert [m["frame"] for m in heartbeats] == [2, 3]
    assert [m["elapsed_years"] for m in heartbeats] == [100_000.0, 200_000.0]
    assert all(set(m) == {"type", "frame", "total", "elapsed_years"} for m in heartbeats)

    done = messages[-1]
    assert done["elapsed_years"] == 200_000.0  # the run itself is undisturbed


@pytest.mark.usefixtures("climate_on")
def test_step_forwards_heartbeats_from_its_slow_tail(client, monkeypatch):
    # GitHub issue #611, step half: the tail's overdue ticks must reach the client as
    # heartbeat lines while the progress fractions stay exactly what they were.
    from app.world import PROGRESS_HEARTBEAT_INTERVAL_S

    now = [0.0]

    def _fast_clock():
        now[0] += PROGRESS_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = client.post("/world/step", json={"years": 100_000})
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    # The generator's heartbeats still reach the client (they carry the span-driven fraction
    # now that labels come from spans, #801), between the phase lines and before "done".
    heartbeats = [m for m in messages if m["type"] == "heartbeat"]
    assert len(heartbeats) == 4  # one per slow boundary of the tail, as before
    assert all(set(m) == {"type", "fraction"} for m in heartbeats)
    fractions = [m["fraction"] for m in messages if m["type"] in ("progress", "heartbeat")]
    assert all(0.0 <= f < 1.0 for f in fractions)
    assert all(b >= a for a, b in zip(fractions, fractions[1:]))
    progress = [m for m in messages if m["type"] == "progress"]
    assert all(isinstance(m.get("phase"), str) and m["phase"] for m in progress)
    assert messages[-1]["type"] == "done"


def test_generate_forwards_heartbeats_from_its_slow_tail(client, monkeypatch):
    # GitHub issue #611, generate half: the final third's overdue ticks must reach the
    # client while the three phase boundaries stay exactly where they were.
    from app.world import PROGRESS_HEARTBEAT_INTERVAL_S

    now = [0.0]

    def _fast_clock():
        now[0] += PROGRESS_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    resp = client.post("/world/generate", json={"seed": 1, "num_plates": 6, "continental_fraction": 0.5})
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    # The final third's overdue ticks still reach the client (#611), now carrying the
    # span-driven fraction; labels come from the spans inside the work (#801).
    heartbeats = [m for m in messages if m["type"] == "heartbeat"]
    assert len(heartbeats) == 3
    assert all(set(m) == {"type", "fraction"} for m in heartbeats)
    fractions = [m["fraction"] for m in messages if m["type"] in ("progress", "heartbeat")]
    assert all(0.0 <= f < 1.0 for f in fractions)
    assert all(b >= a for a, b in zip(fractions, fractions[1:]))
    assert {"Dividing the sphere into plates"} <= {m["phase"] for m in messages if m["type"] == "progress"}
    assert messages[-1]["type"] == "done"


def test_animate_heartbeat_lines_do_not_checkpoint_the_world(client, monkeypatch):
    # Review on PR #617: a mid-batch world is only partially stepped, so persisting
    # it would corrupt resume. Heartbeats must add lines without checkpointing --
    # only progress lines (whole-step boundaries) may persist.
    from app.world import PROGRESS_HEARTBEAT_INTERVAL_S

    now = [0.0]

    def _fast_clock():
        now[0] += PROGRESS_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    checkpoints = []
    real_checkpoint = main._checkpoint_world
    def _spy(session):
        checkpoints.append(1)
        return real_checkpoint(session)
    monkeypatch.setattr(main, "_checkpoint_world", _spy)
    resp = client.post(
        "/world/animate",
        json={"projection": "eckert4", "view": "plates", "width": 64, "height": 64, "step_years": 100_000, "num_frames": 3},
    )
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    progress = [m for m in messages if m["type"] == "progress"]
    heartbeats = [m for m in messages if m["type"] == "heartbeat"]
    assert len(heartbeats) == 2  # the stream really did tick mid-batch
    # One checkpoint per progress line (whole-step boundaries) plus the completed-run
    # publish in the stream's finally -- heartbeats persist nothing.
    assert len(checkpoints) == len(progress) + 1


@pytest.mark.usefixtures("validation_world")
def test_step_unknown_tuple_message_becomes_error_line(client, monkeypatch):
    # Review on PR #617: a non-heartbeat tuple must fail loudly, never serialize as
    # a progress fraction.
    def _bogus_progress(world, years):
        yield ("progress", 0.5, "Moving plates")
        yield ("bogus", 0.75)

    monkeypatch.setattr(main, "step_world_progress", _bogus_progress)
    resp = client.post("/world/step", json={"years": 100_000})
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert [m["type"] for m in messages] == ["progress", "error"]
    assert "unexpected step progress" in messages[-1]["detail"]


def test_generate_unknown_tuple_message_becomes_error_line(client, monkeypatch):
    # Same fail-loud contract for generate: an unknown kind must never be mistaken
    # for the done payload.
    def _bogus_progress(seed, **kwargs):
        yield ("progress", 0.5, "Creating continents")
        yield ("bogus", 0.75)

    monkeypatch.setattr(main, "generate_world_progress", _bogus_progress)
    resp = client.post("/world/generate", json={"seed": 1, "num_plates": 6})
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert [m["type"] for m in messages] == ["progress", "error"]
    assert "unexpected generate progress" in messages[-1]["detail"]


def test_animate_recovery_reports_recorded_progress(client, tmp_path, monkeypatch):
    # #638: an interrupted run's sidecar must come back with its run shape, so the
    # client can resume the remaining frames from the checkpointed world.
    from app import checkpoint

    monkeypatch.setattr(main, "_checkpoint_root", checkpoint.CheckpointStore(tmp_path))
    _default_session.checkpoint_store = main._checkpoint_root.for_world(_default_session.world_id)
    try:
        payload = {
            "completed_frames": 7, "total_frames": 20, "steps_per_frame": 10,
            "step_years": 100_000, "projection": "eckert4", "view": "plates",
            "width": 64, "height": 64,
        }
        _default_session.checkpoint_store.save_animation_progress(payload)
        resp = client.get(f"/worlds/{_default_session.world_id}/animate/recovery")
        assert resp.status_code == 200
        assert resp.json() == payload
    finally:
        _default_session.checkpoint_store = None


def test_animate_recovery_404_without_a_record(client):
    # Nothing recorded (or already finished/recovered) is a 404: this is a plain
    # GET, so the status carries it -- no error line needed.
    _default_session.checkpoint_store = None
    resp = client.get(f"/worlds/{_default_session.world_id}/animate/recovery")
    assert resp.status_code == 404


def test_animate_recovery_503_while_a_run_is_active(client, tmp_path):
    # Recovery must not race a live run: refuse while the operation flag is held.
    from app import checkpoint

    _default_session.checkpoint_store = checkpoint.CheckpointStore(tmp_path)
    assert _default_session.begin_operation()
    try:
        resp = client.get(f"/worlds/{_default_session.world_id}/animate/recovery")
        assert resp.status_code == 503
    finally:
        _default_session.end_operation()
        _default_session.checkpoint_store = None


@pytest.mark.usefixtures("climate_on")
def test_animate_message_line_records_and_clears_recovery(tmp_path, monkeypatch):
    # #638: each completed frame updates the sidecar; the done line clears it, since
    # a finished run's video leaves nothing to recover.
    from app import checkpoint

    store = checkpoint.CheckpointStore(tmp_path)
    session = SimpleNamespace(
        checkpoint_store=store,
        deleted=False,
        feed=main.public_view.WorldFeed(),
        public_renders=main.public_view.RenderCache(),
    )
    world = SimpleNamespace(seed=9, elapsed_years=200_000.0, stats_history=[])
    monkeypatch.setattr(main, "_checkpoint_world", lambda session: True)
    monkeypatch.setattr(main, "_summary", lambda session, world: {})
    spec = {
        "total_frames": 3, "steps_per_frame": 1, "step_years": 100_000,
        "projection": "eckert4", "view": "plates", "width": 64, "height": 64,
    }
    line, last_frame, completed = main._animate_message_line(
        session, world, ("progress", 2, 3, b"png", 200_000.0), 1, spec)
    assert completed is False and last_frame == 2
    assert json.loads(line)["type"] == "progress"
    assert store.load_animation_progress() == {**spec, "completed_frames": 2}
    line, last_frame, completed = main._animate_message_line(
        session, world, ("done", b"mp4", False), 2, spec)
    assert completed is True
    assert store.load_animation_progress() is None



def test_animate_partial_video_keeps_recovery(tmp_path, monkeypatch):
    from app import checkpoint

    store = checkpoint.CheckpointStore(tmp_path)
    store.save_animation_progress({"completed_frames": 2})
    session = SimpleNamespace(checkpoint_store=store, deleted=False)
    monkeypatch.setattr(main, "_summary", lambda session, world: {})
    line, frame, completed = main._animate_message_line(
        session, object(), ("done", b"mp4", False, "RuntimeError: failed"), 2, {})
    assert json.loads(line)["error"] == "RuntimeError: failed"
    assert frame == 2 and completed is False
    assert store.load_animation_progress() == {"completed_frames": 2}

@pytest.mark.usefixtures("climate_on")
def test_animate_sidecar_never_passes_a_failed_checkpoint(tmp_path, monkeypatch):
    # Review on PR #647: _checkpoint_world logs and swallows a failed save, so the
    # sidecar must not advance past it -- recovery keeps the older checkpointed
    # frame (a resume may redo work, never silently skip it).
    from types import SimpleNamespace
    from app import checkpoint

    store = checkpoint.CheckpointStore(tmp_path)
    session = main.WorldSession(
        world_id="sidecar", checkpoint_store=store,
        world=SimpleNamespace(seed=9, elapsed_years=200_000.0),
    )

    def _boom(world):
        raise OSError("volume gone")

    monkeypatch.setattr(store, "save_world", _boom)
    assert main._checkpoint_world(session) is False
    assert main._animate_message_line(
        session,
        SimpleNamespace(seed=9, elapsed_years=200_000.0, stats_history=[]),
        ("progress", 2, 3, b"png", 200_000.0),
        1,
        {},
    )[2] is False
    assert store.load_animation_progress() is None


def test_animate_disconnect_mid_stream_keeps_running_and_preserves_video(client, monkeypatch):
    # Issue #1033: disconnecting mid-stream (e.g. a page refresh) must keep the
    # background animation running to completion, advance the world, and hold
    # the finished MP4 until a reconnected tab collects and dismisses it.
    # Keep this lifecycle test independent of the expensive climate/tectonic step (#1207).
    def advance_elapsed_years(_session, world, years):
        world.elapsed_years += years

    monkeypatch.setattr(main, "_step_world", advance_elapsed_years)
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    before = _default_session.feed.revision()
    wid = _default_session.world_id
    chunk_count = _post_streaming_then_disconnect(
        f"/worlds/{wid}/animate",
        {"projection": "eckert4", "view": "plates", "width": 64, "height": 64,
         "step_years": 100_000, "num_frames": 2},
        disconnect_after_chunks=1,
    )
    assert chunk_count == 1  # confirms the scenario really did cut the stream short
    assert _wait_until(lambda: not _default_session.operation_busy(), timeout=30.0)
    assert _default_session.feed.revision() != before
    assert _default_session.world.elapsed_years == 100_000.0

    run = client.get(f"/worlds/{wid}/run").json()
    anim = run["animation"]
    assert anim is not None
    assert anim["active"] is False
    assert anim["has_result"] is True
    assert anim["frame"] == 2
    assert anim["total"] == 2

    # Reconnecting via GET /animate/stream delivers the buffered MP4 immediately.
    reconnect = client.get(f"/worlds/{wid}/animate/stream")
    assert reconnect.status_code == 200
    lines = [json.loads(line) for line in reconnect.text.splitlines() if line]
    assert lines[-1]["type"] == "done"
    assert lines[-1]["job_id"] == anim["job_id"]
    mp4 = base64.b64decode(lines[-1]["video_base64"])
    assert b"ftyp" in mp4[:32]

    # While the MP4 is uncollected: hosted sleep is vetoed and a second recording 409s.
    assert main._session_can_sleep(_default_session) is False
    conflict = client.post(
        f"/worlds/{wid}/animate",
        json={"projection": "eckert4", "view": "plates", "width": 64, "height": 64,
              "step_years": 100_000, "num_frames": 2},
    )
    assert conflict.status_code == 409

    # Dismissing with a mismatched job_id leaves it alone; matching job_id clears it.
    assert client.delete(f"/worlds/{wid}/animate/result?job_id=wrong").status_code == 200
    assert client.get(f"/worlds/{wid}/run").json()["animation"] is not None
    assert client.delete(f"/worlds/{wid}/animate/result?job_id={anim['job_id']}").status_code == 200
    assert client.get(f"/worlds/{wid}/run").json()["animation"] is None
    assert client.get(f"/worlds/{wid}/animate/stream").status_code == 404
    assert main._session_can_sleep(_default_session) is True


def test_animate_reconnect_mid_run_and_stop_delivers_video(client, monkeypatch):
    # Issue #1033: a refreshed tab reconnects while an animation is still running,
    # sees active=True and unbounded=True in GET /run, can stop it cleanly via
    # POST /animate/stop, and receives the finalized video on GET /animate/stream.
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    wid = _default_session.world_id
    frame1_emitted = threading.Event()
    allow_frame2 = threading.Event()

    def fake_stream(world, *_args, stop_event=None, **_kwargs):
        yield ("progress", 1, 10, b"png-frame-1", 100.0)
        frame1_emitted.set()
        allow_frame2.wait(timeout=5.0)
        if stop_event is not None and stop_event.is_set():
            yield ("done", b"\x00\x00\x00\x18ftypisom", True)
            return
        yield ("progress", 2, 10, b"png-frame-2", 200.0)
        yield ("done", b"\x00\x00\x00\x18ftypisom", False)

    monkeypatch.setattr(main.render_image, "stream_animation_mp4", fake_stream)
    try:
        chunk_count = _post_streaming_then_disconnect(
            f"/worlds/{wid}/animate",
            {"projection": "eckert4", "view": "plates", "width": 64, "height": 64,
             "step_years": 100_000, "num_frames": 10, "unbounded": True},
            disconnect_after_chunks=1,
        )
        assert chunk_count == 1
        assert frame1_emitted.wait(timeout=5.0)

        run = client.get(f"/worlds/{wid}/run").json()
        assert run["animation"]["active"] is True
        assert run["animation"]["unbounded"] is True
        assert run["animation"]["frame"] == 1
        assert run["animation"]["stopping"] is False

        # DELETE /animate/result must not clear an active animation.
        assert client.delete(f"/worlds/{wid}/animate/result").status_code == 200
        assert client.get(f"/worlds/{wid}/run").json()["animation"]["active"] is True

        # Stop marks stopping=True and lets the background worker finish cleanly.
        assert client.post(f"/worlds/{wid}/animate/stop").status_code == 200
        assert client.get(f"/worlds/{wid}/run").json()["animation"]["stopping"] is True
    finally:
        allow_frame2.set()

    reconnect = client.get(f"/worlds/{wid}/animate/stream")
    assert reconnect.status_code == 200
    lines = [json.loads(line) for line in reconnect.text.splitlines() if line]
    assert lines[-1]["type"] == "done"
    assert lines[-1]["stopped_early"] is True
    assert _wait_until(lambda: not _default_session.operation_busy(), timeout=5.0)


@pytest.mark.usefixtures("validation_world")
def test_animate_setup_failure_emits_error_line_and_records_job_error(client, monkeypatch):
    # Muse review finding #1 on PR #1034: if _hydrate_locked raises during worker
    # setup before `animation`/`pool` exist, subscribers must receive an error line
    # (not a silent empty close) and no lock/operation flag may leak.
    wid = _default_session.world_id

    def boom(_session):
        raise RuntimeError("checkpoint hydrate failed")

    monkeypatch.setattr(main, "_hydrate_locked", boom)
    resp = client.post(
        f"/worlds/{wid}/animate",
        json={"projection": "eckert4", "view": "plates", "width": 64, "height": 64,
              "step_years": 100_000, "num_frames": 2},
    )
    assert resp.status_code == 200
    lines = [json.loads(line) for line in resp.text.splitlines() if line]
    assert len(lines) == 1
    assert lines[0]["type"] == "error"
    assert "checkpoint hydrate failed" in lines[0]["detail"]
    run = client.get(f"/worlds/{wid}/run").json()
    assert run["animation"]["active"] is False
    assert run["animation"]["has_result"] is False
    assert "checkpoint hydrate failed" in run["animation"]["error"]


def test_controls_queued_during_animation_apply_after_current_frame(client, monkeypatch):
    # Issue #1033: Controls stay editable during an active animation; changes are
    # cached on the server (`pending: true`) and applied once the current frame renders.
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    wid = _default_session.world_id
    frame1_emitted = threading.Event()
    allow_frame2 = threading.Event()
    observed_solar_at_frame2: list[float] = []

    def fake_stream(world, *_args, **_kwargs):
        yield ("progress", 1, 2, b"png-1", 0.0)
        frame1_emitted.set()
        allow_frame2.wait(timeout=30.0)
        observed_solar_at_frame2.append(world.solar_multiplier)
        yield ("progress", 2, 2, b"png-2", 100_000.0)
        yield ("done", b"\x00\x00\x00\x18ftypisom", False)

    monkeypatch.setattr(main.render_image, "stream_animation_mp4", fake_stream)
    try:
        chunk_count = _post_streaming_then_disconnect(
            f"/worlds/{wid}/animate",
            {"projection": "eckert4", "view": "plates", "width": 64, "height": 64,
             "step_years": 100_000, "num_frames": 2},
            disconnect_after_chunks=1,
        )
        assert chunk_count == 1
        assert frame1_emitted.wait(timeout=30.0)

        # POST /controls returns immediately with pending=True instead of blocking.
        resp = client.post(
            f"/worlds/{wid}/controls",
            json={"solar_multiplier": 1.25},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["pending"] is True
        assert body["solar_multiplier"] == 1.25

        # GET /controls reflects the queued values lock-free while running.
        got = client.get(f"/worlds/{wid}/controls").json()
        assert got["pending"] is True
        assert got["solar_multiplier"] == 1.25
    finally:
        allow_frame2.set()

    assert _wait_until(lambda: not _default_session.operation_busy(), timeout=30.0)
    # Queued control was NOT applied mid-frame-2, then applied cleanly once frame 2 finished.
    assert observed_solar_at_frame2 == [1.0]
    assert _default_session.world.solar_multiplier == 1.25
    assert _default_session.get_pending_controls() == {}
    queued, _base, _unapplied = _default_session.try_queue_pending_controls({"solar_multiplier": 0.9})
    assert queued is False
    # A POST /controls after finish applies directly (pending=False), never stranded.
    post_after = client.post(f"/worlds/{wid}/controls", json={"solar_multiplier": 1.1}).json()
    assert post_after["pending"] is False
    assert _default_session.world.solar_multiplier == 1.1


def test_animate_progress_carries_a_live_stats_snapshot(client):
    # GitHub issue #155: the Stats panel used to sit frozen for the whole recording, since
    # GET /world/stats blocks on the world lock that /world/animate holds throughout. Each
    # progress line should instead carry the latest World.stats_history snapshot so the
    # frontend can update it live off the stream, same as elapsed_years/frame already do.
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = client.post(
        "/world/animate",
        json={"projection": "eckert4", "view": "plates", "width": 64, "height": 64, "step_years": 100_000, "num_frames": 3},
    )
    assert resp.status_code == 200

    # Steps well inside merge_split.SPLIT_MIN_AGE_YEARS, so no plate can rift mid-recording.
    progress = [json.loads(line) for line in resp.text.splitlines() if line.strip() and json.loads(line)["type"] == "progress"]
    assert [m["stats"]["elapsed_years"] for m in progress] == [0.0, 100_000.0, 200_000.0]
    assert all(m["stats"]["plate_count"] == 6 + len(MICROPLATE_TARGETS_KM2) for m in progress)


def test_animate_steps_per_frame_runs_every_step_but_renders_only_the_last(client):
    # 3 frames * 4 steps_per_frame = 1 (frame 0, unstepped) + 2*4 = 8 real step_world calls
    # total, even though only 3 frames are ever rendered/encoded -- see
    # render_image.stream_animation_mp4's own docstring for why this isn't the same as one
    # bigger step_world(world, steps_per_frame * step_years) call per frame.

    _post_generate(client, json={"seed": 9, "num_plates": 6})
    resp = client.post(
        "/world/animate",
        json={"width": 64, "height": 64, "step_years": 250_000, "steps_per_frame": 4, "num_frames": 3},
    )
    assert resp.status_code == 200

    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    progress = [m for m in messages if m["type"] == "progress"]
    # Each rendered frame is still steps_per_frame * step_years further along than the last.
    assert [m["elapsed_years"] for m in progress] == [0.0, 1_000_000.0, 2_000_000.0]

    world = _default_session.world
    assert world.steps_taken == 8  # (num_frames - 1) * steps_per_frame real step_world calls
    assert world.elapsed_years == 2_000_000.0

    done = messages[-1]
    with av.open(io.BytesIO(base64.b64decode(done["video_base64"]))) as container:
        assert sum(1 for _ in container.decode(video=0)) == 3  # still only 3 frames encoded


@pytest.mark.usefixtures("validation_world")
def test_animate_rejects_zero_or_negative_steps_per_frame(client):
    resp = client.post("/world/animate", json={"step_years": 1_000_000, "steps_per_frame": 0, "num_frames": 2})
    assert resp.status_code == 400
    resp = client.post("/world/animate", json={"step_years": 1_000_000, "steps_per_frame": -1, "num_frames": 2})
    assert resp.status_code == 400


@pytest.mark.usefixtures("validation_world")
def test_animate_rejects_out_of_range_frame_counts(client):
    resp = client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 0})
    assert resp.status_code == 400
    resp = client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 10_000})
    assert resp.status_code == 400


@pytest.mark.usefixtures("validation_world")
def test_animate_rejects_unknown_view(client):
    resp = client.post("/world/animate", json={"view": "not-a-real-view", "step_years": 1_000_000, "num_frames": 2})
    assert resp.status_code == 400


def test_animate_stop_is_a_no_op_when_nothing_is_running(client):
    # No animation in flight (not even a world yet) -- the "Stop" toolbar button should never
    # itself be the thing that errors.
    resp = client.post("/world/animate/stop")
    assert resp.status_code == 200

    _install_empty_world(_default_session)
    resp = client.post("/world/animate/stop")
    assert resp.status_code == 200


def test_animate_clears_a_stale_stop_signal_from_a_previous_call(client):
    # A stop request that arrives after its run already finished shouldn't truncate the
    # *next* run -- animate() clears the signal itself at the start of each call, so this
    # doesn't depend on ordering against a previous test.
    _post_generate(client, json={"seed": 9, "num_plates": 6})
    client.post("/world/animate/stop")  # simulate a stray/late stop signal
    resp = client.post(
        "/world/animate",
        json={"width": 64, "height": 64, "step_years": 1_000_000, "num_frames": 3},
    )
    messages = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    progress = [m for m in messages if m["type"] == "progress"]
    assert [m["frame"] for m in progress] == [1, 2, 3]  # ran to completion, not truncated
    assert messages[-1]["stopped_early"] is False


@pytest.mark.usefixtures("climate_on")
def test_export_hexgrid_returns_the_requested_tile_count(client):
    _post_generate(client, json={"seed": 11, "num_plates": 8})
    resp = client.post("/world/export_hexgrid", json={"frequency": 8})
    assert resp.status_code == 200
    body = resp.json()
    assert body["num_tiles"] == 642 == len(body["tiles"])
    assert sum(1 for t in body["tiles"] if t["is_pentagon"]) == 12


@pytest.mark.usefixtures("validation_world")
def test_export_hexgrid_rejects_unknown_frequency(client):
    resp = client.post("/world/export_hexgrid", json={"frequency": 5})
    assert resp.status_code == 400


def test_generate_with_unknown_fluid_density_returns_400(client):
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "fluid_density": 3.0})
    assert resp.status_code == 400


def test_generate_with_the_finest_allowed_fluid_density(client):
    # fluid_density is capped at 2.0 ("High") -- unlike climate_density, which allows 4.0 --
    # since Ocean/Atmospheric Fluid Dynamics now runs every step, not just opt-in.
    resp = _post_generate(client, json={"seed": 1, "num_plates": 6, "fluid_density": 2.0})
    assert resp.status_code == 200


def test_retired_cfd_sediment_views_are_not_available(client):
    # The ocean CFD (and its sediment concentration/deposition views) was retired -- see
    # render_image.py's VIEWS, which no longer lists them at all.
    _post_generate(client, json={"seed": 12, "num_plates": 6, "fluid_density": 0.5})
    for view in ["oceanCfdSediment", "oceanCfdDeposition"]:
        assert client.get("/world/render", params={"view": view}).status_code == 400


def test_retired_2d_surface_views_are_not_available(client):
    # Elevation, Biome and Elevation & Biome are tessellated-only map views now; their old 2D
    # rasterizations are no longer /render or /animate choices.
    _post_generate(client, json={"seed": 12, "num_plates": 6, "fluid_density": 0.5})
    for view in ("elevation", "biome", "combined"):
        assert client.get("/world/render", params={"view": view, "width": 120, "height": 70}).status_code == 400
        assert client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 2, "view": view}).status_code == 400


@pytest.mark.usefixtures("climate_on")
def test_climate_views_render_natively_off_the_healpix_grid(client):
    # Every CLIMATE_VIEWS member renders directly off the world's own HEALPix grid (see
    # render_image._render_climate_view) rather than resampling down to an equirectangular
    # grid first.
    from app import render_image

    _post_generate(client, json={"seed": 21, "num_plates": 6, "node_density": 0.5, "climate_density": 0.5, "fluid_density": 0.5})
    _post_step(client, json={"years": 2_000_000})
    for view in render_image.CLIMATE_VIEWS:
        resp = client.get("/world/render", params={"view": view, "width": 100, "height": 50})
        assert resp.status_code == 200
        assert len(resp.json()["image_base64"]) > 0


@pytest.mark.usefixtures("climate_on")
def test_wind_and_ocean_currents_views_are_also_always_renderable(client):
    # `wind` draws the CFD-sourced wind; `oceanCurrents` draws climate.py's diagnostic
    # currents (see climate.py's own module docstring) -- both always renderable regardless of
    # what else the world is doing.
    _post_generate(client, json={"seed": 12, "num_plates": 6, "fluid_density": 0.5})
    assert client.get("/world/render", params={"view": "wind"}).status_code == 200
    assert client.get("/world/render", params={"view": "oceanCurrents"}).status_code == 200


def test_get_controls_does_not_recompute_or_publish(client, monkeypatch):
    from app.world import World

    world = World(seed=7)
    main._set_world(_default_session, world)
    revision = _default_session.feed.revision()

    def unexpected(*args, **kwargs):
        pytest.fail("reading controls recomputed climate")

    monkeypatch.setattr(main.climate, "compute_climate", unexpected)
    response = client.get("/world/controls")
    assert response.status_code == 200
    assert response.json()["solar_multiplier"] == world.solar_multiplier
    assert _default_session.feed.revision() == revision


def test_controls_ice_age_frequency_round_trip(client, validation_world):
    world = validation_world
    assert world.ice_age_period_years == 0.0
    assert client.post("/world/controls", json={}).json()["ice_age_period_years"] == 0.0

    resp = client.post("/world/controls", json={"ice_age_period_years": 300_000})
    assert resp.status_code == 200
    assert resp.json()["ice_age_period_years"] == 300_000
    assert world.ice_age_period_years == 300_000

    # A negative period is clamped to 0 (disabled), not an error.
    resp = client.post("/world/controls", json={"ice_age_period_years": -5})
    assert resp.status_code == 200
    assert world.ice_age_period_years == 0.0


def test_controls_glacier_march_round_trip(client):
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    # The model default marches; the UI sends its own (off) default on generate.
    assert world.simulate_glacier_march is True
    assert client.post("/world/controls", json={}).json()["simulate_glacier_march"] is True

    resp = client.post("/world/controls", json={"simulate_glacier_march": False})
    assert resp.status_code == 200
    assert resp.json()["simulate_glacier_march"] is False
    assert world.simulate_glacier_march is False

    resp = client.post("/world/controls", json={"simulate_glacier_march": True})
    assert resp.json()["simulate_glacier_march"] is True
    assert world.simulate_glacier_march is True

    _post_generate(client, json={"seed": 12, "num_plates": 6, "simulate_glacier_march": False})
    assert _default_session.world.simulate_glacier_march is False


def test_controls_groundwater_options_round_trip_and_validation(client):
    # #1285: loaded and old worlds report the options off; the controls route validates ranges.
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    defaults = client.get("/world/controls").json()
    assert defaults["groundwater_share"] == world.groundwater_share
    assert defaults["groundwater_reach_km"] is None or defaults["groundwater_reach_km"] > 0
    resp = client.post("/world/controls", json={
        "groundwater_share": 0.35, "groundwater_reach_km": 400, "lake_sediment_capture": True,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["groundwater_share"] == 0.35
    assert body["groundwater_reach_km"] == 400.0
    assert body["lake_sediment_capture"] is True
    assert world.groundwater_share == 0.35 and world.lake_sediment_capture is True
    cleared = client.post("/world/controls", json={"groundwater_reach_km": 0}).json()
    assert cleared["groundwater_reach_km"] is None and world.groundwater_reach_km is None
    omitted = client.post("/world/controls", json={"groundwater_reach_km": 250}).json()
    assert omitted["groundwater_reach_km"] == 250.0
    assert client.post("/world/controls", json={"groundwater_share": 0.5}).json()["groundwater_reach_km"] == 250.0
    for bad_payload in ({"groundwater_share": -0.1}, {"groundwater_share": 1.5}, {"groundwater_reach_km": -1}):
        assert client.post("/world/controls", json=bad_payload).status_code == 400


def test_controls_time_step_and_stop_mode_round_trip_and_validation(client, validation_world):
    world = validation_world
    defaults = client.get("/world/controls").json()
    assert defaults["lake_step_years"] == 1000.0
    assert defaults["lake_stop_mode"] == "resolve"
    assert defaults["lake_max_substeps"] == 20
    assert defaults["glacier_step_years"] == 250.0
    assert defaults["glacier_stop_mode"] == "resolve"
    assert defaults["glacier_max_substeps"] == 40

    resp = client.post("/world/controls", json={
        "lake_step_years": 150,
        "lake_stop_mode": "max",
        "lake_max_substeps": 12,
        "glacier_step_years": 500,
        "glacier_stop_mode": "max",
        "glacier_max_substeps": 8,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["lake_step_years"] == 150.0
    assert body["lake_stop_mode"] == "max"
    assert body["lake_max_substeps"] == 12
    assert body["glacier_step_years"] == 500.0
    assert body["glacier_stop_mode"] == "max"
    assert body["glacier_max_substeps"] == 8
    assert world.lake_step_years == 150.0
    assert world.lake_stop_mode == "max"
    assert world.lake_max_substeps == 12
    assert world.glacier_step_years == 500.0
    assert world.glacier_stop_mode == "max"
    assert world.glacier_max_substeps == 8

    for bad_payload in (
        {"lake_step_years": 25},
        {"lake_step_years": 2000},
        {"glacier_step_years": 50},
        {"glacier_step_years": 1500},
        {"lake_stop_mode": "invalid"},
        {"glacier_stop_mode": "invalid"},
        {"lake_max_substeps": 0},
        {"glacier_max_substeps": 0},
    ):
        bad = client.post("/world/controls", json=bad_payload)
        assert bad.status_code == 400
        (field,) = bad_payload
        assert field in bad.json()["detail"]


def test_controls_debug_diagnostics_round_trip(client, validation_world):
    world = validation_world
    assert world.debug_diagnostics is False
    assert client.post("/world/controls", json={}).json()["debug_diagnostics"] is False

    resp = client.post("/world/controls", json={"debug_diagnostics": True})
    assert resp.status_code == 200
    assert resp.json()["debug_diagnostics"] is True
    assert world.debug_diagnostics is True


@pytest.mark.usefixtures("climate_on")
def test_controls_accepts_legacy_wind_settings_and_steps_without_cfd(client):

    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    assert world.wind_model == "diagnostic"

    resp = client.post("/world/controls", json={"wind_model": "cfd"})
    assert resp.status_code == 200
    assert resp.json()["wind_model"] == "cfd"
    assert world.wind_model == "cfd"

    _post_step(client, json={"years": 1_000_000})
    assert world.atmosphere_cfd_state is None
    assert world.climate_cache.moisture_history is not None

    resp = client.post("/world/controls", json={"wind_model": "diagnostic"})
    assert resp.status_code == 200
    assert resp.json()["wind_model"] == "diagnostic"
    assert world.wind_model == "diagnostic"

    # A climate render still succeeds against the diagnostic fields.
    assert client.get("/world/render", params={"view": "wind"}).status_code == 200
    assert client.get("/world/render", params={"view": "temperature"}).status_code == 200

    assert client.post("/world/controls", json={"wind_model": "nonsense"}).status_code == 400


def test_controls_fault_deformation_mode_toggle_and_validation(client, validation_world):
    world = validation_world
    assert world.fault_deformation_mode == "fault"

    for mode in ("boundary", "both", "fault"):
        resp = client.post("/world/controls", json={"fault_deformation_mode": mode})
        assert resp.status_code == 200
        assert resp.json()["fault_deformation_mode"] == mode
        assert world.fault_deformation_mode == mode

    bad = client.post("/world/controls", json={"fault_deformation_mode": "nonsense"})
    assert bad.status_code == 400
    assert "fault_deformation_mode" in bad.json()["detail"]


def test_controls_split_method_toggle_and_validation(client, validation_world):
    world = validation_world
    assert world.split_method == "great_circle"
    assert client.get("/world/controls").json()["split_method"] == "great_circle"

    for method in ("rift_lines", "great_circle"):
        resp = client.post("/world/controls", json={"split_method": method})
        assert resp.status_code == 200
        assert resp.json()["split_method"] == method
        assert world.split_method == method
        # Omitting split_method leaves the current setting untouched.
        assert client.post("/world/controls", json={}).json()["split_method"] == method

    bad = client.post("/world/controls", json={"split_method": "nonsense"})
    assert bad.status_code == 400
    assert "split_method" in bad.json()["detail"]
    assert world.split_method == "great_circle"

    world.rift_line_params = {"not_a_knob": 1.0}
    bad = client.post("/world/controls", json={"split_method": "rift_lines"})
    assert bad.status_code == 400
    assert "not_a_knob" in bad.json()["detail"]
    assert world.split_method == "great_circle"


def test_controls_node_cloud_resample_mode_switch_keeps_relief_renderable(client, validation_world):
    from .quad_fixtures import quad_plate

    world = validation_world
    world.plates = [quad_plate(1, rows=range(3), n=240, elevation=np.tile([-10., 100., 120., 800.], 3))]
    params = {"field": "elevation", "terrain_relief": True}
    for mode in ("healpix", "kdtree"):
        assert client.post("/world/controls", json={"node_cloud_resample_mode": mode}).status_code == 200
        response = client.get("/world/globe", params=params)
        assert response.status_code == 200
        assert response.content[:4] == b"MBGL"
        assert world.node_kdtree_cache is not None


def test_controls_node_cloud_resample_mode_toggle_and_validation(client, validation_world):
    world = validation_world
    assert world.node_cloud_resample_mode == "kdtree"

    for mode in ("healpix", "kdtree"):
        resp = client.post("/world/controls", json={"node_cloud_resample_mode": mode})
        assert resp.status_code == 200
        assert resp.json()["node_cloud_resample_mode"] == mode
        assert world.node_cloud_resample_mode == mode

    bad = client.post("/world/controls", json={"node_cloud_resample_mode": "nonsense"})
    assert bad.status_code == 400
    assert "node_cloud_resample_mode" in bad.json()["detail"]


def test_earthquakes_endpoint(client):
    _post_generate(client, json={"seed": 12, "num_plates": 6, "node_density": 0.5, "climate_density": 0.5, "fluid_density": 0.5})
    assert client.get("/world/earthquakes").json()["earthquakes"] == []  # none before a step
    for _ in range(8):  # was 20 (#826)
        _post_step(client, json={"years": 1_000_000})
    body = client.get("/world/earthquakes").json()
    for q in body["earthquakes"]:
        assert len(q["epicenter"]) == 3
        assert 3.5 <= q["magnitude"] <= 9.5
        assert q["age_myr"] >= 0.0
        assert q["trigger"] in ("tectonic", "ice_unloading")


def test_controls_tuning_multipliers_round_trip_and_validate(client):
    from app.world import TUNING_MULTIPLIER_FIELDS

    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world

    # Default on Stage 3 worlds: adopted knobs set contact_drag_multiplier=0.5 and
    # mantle_flow_multiplier=0.0; every other knob reads 1.0, and an untouched POST echoes them all.
    expected_defaults = {"contact_drag_multiplier": 0.5, "mantle_flow_multiplier": 0.0}
    body = client.post("/world/controls", json={}).json()
    for name in TUNING_MULTIPLIER_FIELDS:
        expected = expected_defaults.get(name, 1.0)
        assert body[name] == expected
        assert getattr(world, name) == expected

    resp = client.post("/world/controls", json={"rain_erosion_multiplier": 0.0, "collision_uplift_multiplier": 2.5})
    assert resp.status_code == 200
    assert resp.json()["rain_erosion_multiplier"] == 0.0
    assert resp.json()["collision_uplift_multiplier"] == 2.5
    assert world.rain_erosion_multiplier == 0.0
    assert world.collision_uplift_multiplier == 2.5
    assert world.river_erosion_multiplier == 1.0  # untouched knob unchanged

    # The RFC 0008 brake tuners round-trip the same way (#760).
    resp = client.post("/world/controls", json={"contact_drag_multiplier": 0.0, "craton_drag_multiplier": 2.0})
    assert resp.status_code == 200
    assert resp.json()["contact_drag_multiplier"] == 0.0
    assert resp.json()["craton_drag_multiplier"] == 2.0
    assert world.contact_drag_multiplier == 0.0
    assert world.craton_drag_multiplier == 2.0

    # The mantle-flow amplitude (#998) rides the same route.
    resp = client.post("/world/controls", json={"mantle_flow_multiplier": 4.0})
    assert resp.status_code == 200
    assert resp.json()["mantle_flow_multiplier"] == 4.0
    assert world.mantle_flow_multiplier == 4.0

    assert client.post("/world/controls", json={"volcanism_multiplier": -0.5}).status_code == 400
    assert world.volcanism_multiplier == 1.0  # rejected write did not land
    assert client.post("/world/controls", json={"contact_drag_multiplier": -1.0}).status_code == 400
    assert world.contact_drag_multiplier == 0.0  # rejected write did not land


def test_controls_force_forms_round_trip_and_validate(client):
    # RFC 0021's B.1 to B.3 force forms default to Stage 3's adopted Candidate 2 values (#1277)
    # and remain settable back to legacy forms and forward via /world/controls.
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    body = client.post("/world/controls", json={}).json()
    assert (body["ridge_push_form"], body["slab_drag_form"], body["age_force_column"]) == ("potential_energy", "trench_normal", True)

    resp = client.post("/world/controls", json={"ridge_push_form": "water_load", "slab_drag_form": "isotropic", "age_force_column": False})
    assert resp.status_code == 200
    assert (resp.json()["ridge_push_form"], resp.json()["slab_drag_form"], resp.json()["age_force_column"]) == ("water_load", "isotropic", False)
    assert (world.ridge_push_form, world.slab_drag_form, world.age_force_column) == ("water_load", "isotropic", False)

    resp = client.post("/world/controls", json={"ridge_push_form": "potential_energy", "slab_drag_form": "trench_normal", "age_force_column": True})
    assert resp.status_code == 200
    assert (resp.json()["ridge_push_form"], resp.json()["slab_drag_form"], resp.json()["age_force_column"]) == ("potential_energy", "trench_normal", True)
    assert (world.ridge_push_form, world.slab_drag_form, world.age_force_column) == ("potential_energy", "trench_normal", True)

    assert client.post("/world/controls", json={"ridge_push_form": "nope"}).status_code == 400
    assert client.post("/world/controls", json={"slab_drag_form": "nope"}).status_code == 400
    assert world.ridge_push_form == "potential_energy"  # a rejected write did not land


# --- Run status and checkpoint (#375) -------------------------------------------------------


@pytest.fixture(scope="module")
def saved_world() -> bytes:
    from app.world import generate_world

    return persistence.save_world_bytes(generate_world(seed=5, num_plates=2, node_density=0.5))


@pytest.fixture
def store(client, tmp_path, monkeypatch):
    """Checkpointing into tmp_path, and a fake step that only advances the clock. Teardown
    stops the run loop and waits out any step it has under way."""
    from app import checkpoint

    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(tmp_path))
    monkeypatch.setattr(main, "_checkpoint_root", checkpoint.CheckpointStore(tmp_path))
    monkeypatch.setattr(main, "_checkpoint_error", None)
    _default_session.checkpoint_store = main._checkpoint_root.for_world(_default_session.world_id)
    main._save_index()

    def fake_step(world, years):
        world.elapsed_years += years
        yield ("progress", 1.0, "Moving plates")

    monkeypatch.setattr(main, "step_world_progress", fake_step)
    yield _default_session.checkpoint_store
    _default_session.runner.set_status(checkpoint.RunStatus(), persist=False)
    with _default_session.lock:
        pass


def _checkpoint(store, saved_world, running, step_years=1_000.0):
    from app.checkpoint import RunStatus

    world = persistence.load_world_bytes(saved_world)
    world.elapsed_years = 123_000.0
    store.save_world(world)
    store.save_status(RunStatus(running=running, step_years=step_years))


def _saved_elapsed(store) -> float:
    return persistence.load_world_bytes(store.world_path.read_bytes()).elapsed_years


def test_restart_restores_a_stopped_world_at_the_same_point_and_stays_stopped(client, store, saved_world):
    _checkpoint(store, saved_world, running=False)
    main._restore_checkpoint()

    assert client.get("/world/summary").json()["elapsed_years"] == 123_000.0
    assert client.get("/world/run").json()["running"] is False
    time.sleep(0.05)
    assert _default_session.world.elapsed_years == 123_000.0


def test_restart_resumes_a_running_world_from_the_same_point(client, store, saved_world):
    _checkpoint(store, saved_world, running=True, step_years=500.0)
    main._restore_checkpoint()

    run = client.get("/world/run").json()
    assert (run["running"], run["step_years"]) == (True, 500.0)
    # Resumes from the saved point: no catch-up for time spent asleep, then 500 years a step.
    assert _wait_until(lambda: _default_session.world.elapsed_years >= 123_500.0)
    assert (_default_session.world.elapsed_years - 123_000.0) % 500.0 == 0
    # Each completed step is checkpointed.
    # Checkpoint serialization can lag the in-memory step under a loaded CI runner.
    assert _wait_until(lambda: _saved_elapsed(store) >= 123_500.0, timeout=30.0)


def test_play_and_stop_save_the_run_status(client, store, saved_world):
    main._restore_checkpoint()  # nothing saved yet: no world, stopped
    assert client.post("/world/run", json={"running": True, "step_years": 10.0}).status_code == 404
    client.post("/world/load", content=saved_world)

    assert client.post("/world/run", json={"running": True, "step_years": 10.0}).json()["running"] is True
    assert json.loads(store.status_path.read_text())["running"] is True
    start = persistence.load_world_bytes(saved_world).elapsed_years
    assert _wait_until(lambda: _default_session.world.elapsed_years > start)

    body = client.post("/world/run", json={"running": False}).json()
    assert (body["running"], body["step_years"]) == (False, 10.0)
    assert json.loads(store.status_path.read_text()) == {"version": 1, "running": False, "step_years": 10.0}


def test_run_rejects_a_bad_step_size(client, store):
    assert client.post("/world/run", json={"running": False, "step_years": 0}).status_code == 400


def test_a_failed_step_does_not_overwrite_the_checkpoint(client, store, saved_world, monkeypatch):
    _checkpoint(store, saved_world, running=False)
    main._restore_checkpoint()

    def failing_step(world, years):
        world.elapsed_years += years
        yield ("progress", 0.5, "Moving plates")
        raise RuntimeError("degenerate geometry")

    monkeypatch.setattr(main, "step_world_progress", failing_step)
    lines = client.post("/world/step", json={"years": 1_000.0}).text.splitlines()
    assert json.loads(lines[-1])["type"] == "error"
    assert _default_session.world.elapsed_years == 124_000.0
    assert _saved_elapsed(store) == 123_000.0


def test_run_poll_wakes_when_another_tab_stops_the_run(client, store, saved_world):
    _checkpoint(store, saved_world, running=False)
    main._restore_checkpoint()
    client.post("/world/run", json={"running": True, "step_years": 10.0})
    result = {}

    def follow():
        # Like the full app: poll past whatever was last seen until the run has stopped.
        run = client.get("/world/run").json()
        while run["running"]:
            run = client.get("/world/run", params={"after": run["world"]["revision"], "run_version": run["run_version"]}).json()
        result.update(run)

    poller = threading.Thread(target=follow)
    started = time.monotonic()
    poller.start()
    time.sleep(0.05)
    client.post("/world/run", json={"running": False})
    poller.join(10)

    # Without the wake, the last poll would sit out the 25 s timeout: a stopped run publishes
    # no new revision.
    assert time.monotonic() - started < 5
    assert result["running"] is False


def test_a_status_that_cannot_be_saved_is_reported(client, store, saved_world, monkeypatch):
    _checkpoint(store, saved_world, running=False)
    main._restore_checkpoint()

    def fails(status):
        raise OSError("volume gone")

    monkeypatch.setattr(_default_session.checkpoint_store, "save_status", fails)
    resp = client.post("/world/run", json={"running": False, "step_years": 20.0})
    assert resp.status_code == 500
    assert client.get("/world/run").json()["step_years"] == 20.0
    monkeypatch.undo()
    _default_session.checkpoint_store = None


def test_health_check_fails_when_the_checkpoint_directory_is_unusable(client, store, tmp_path, monkeypatch):
    # A deploy whose volume can't hold a checkpoint must not pass as healthy (#376).
    from app import checkpoint

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(blocker))
    main._restore_checkpoint()

    resp = client.get("/healthz")
    assert resp.status_code == 503
    assert "not-a-directory" in resp.json()["detail"]


def test_an_animation_that_fails_keeps_the_frames_it_finished(client, store, saved_world, monkeypatch):
    _checkpoint(store, saved_world, running=False)
    main._restore_checkpoint()

    def frames(world, *args, **kwargs):
        world.elapsed_years += 1_000.0
        yield ("progress", 1, 3, b"png", world.elapsed_years)
        world.elapsed_years += 500.0  # a step that fails halfway
        raise RuntimeError("encoder died")

    monkeypatch.setattr(main.render_image, "stream_animation_mp4", frames)
    lines = client.post("/world/animate", json={"step_years": 1_000.0, "num_frames": 3}).text.splitlines()

    assert json.loads(lines[-1])["type"] == "error"
    assert _saved_elapsed(store) == 124_000.0


# --- Replay log (#442) --------------------------------------------------------------------------


@pytest.fixture
def replay_logged(client, saved_world, tmp_path, monkeypatch):
    """A world, and a replay log whose one trigger fires on every step of a clock-only step."""
    from app import replay_log

    def fake_step(world, years):
        world.elapsed_years += years
        yield ("progress", 1.0, "Moving plates")

    log = replay_log.ReplayLog(tmp_path, min_steps_between=1, triggers={"always": lambda outcome: {}}, step_progress=fake_step)
    _default_session.replay_log = log
    _default_session.world = persistence.load_world_bytes(saved_world)
    return log


def test_replay_log_is_off_without_a_directory(client, monkeypatch):
    from app import replay_log

    monkeypatch.delenv(replay_log.REPLAY_LOG_DIR_ENV, raising=False)
    _default_session.replay_log = main._make_replay_log(_default_session.world_id)
    assert _default_session.replay_log is None
    assert client.get("/world/replay-logs").json() == {"enabled": False, "directory": None, "records": []}


def test_replay_log_starts_from_the_env(client, tmp_path, monkeypatch):
    from app import replay_log

    monkeypatch.setenv(replay_log.REPLAY_LOG_DIR_ENV, str(tmp_path))
    _default_session.replay_log = main._make_replay_log(_default_session.world_id)
    assert client.get("/world/replay-logs").json() == {
        "enabled": True,
        "directory": str(tmp_path / _default_session.world_id),
        "records": [],
    }


def test_a_logged_step_is_listed_and_shown_in_the_summary(client, replay_logged):
    done = _post_step(client, json={"years": 1_000.0}).json()
    replay_logged.flush()

    [record] = client.get("/world/replay-logs").json()["records"]
    assert record["triggers"] == ["always"]
    assert [e["message"] for e in done["replay_logs"]] == [f"Replay log: always -> {record['name']}"]
    # Not world state: the world's own event log doesn't carry it.
    assert all("Replay log" not in e["message"] for e in done["events"])


def test_a_new_world_clears_the_console_s_replay_log_messages(client, replay_logged):
    _post_step(client, json={"years": 1_000.0})
    replay_logged.flush()
    assert client.get("/world/summary").json()["replay_logs"]
    done = _post_generate(client, json={"seed": 5, "num_plates": 2, "node_density": 0.5}).json()
    assert done["replay_logs"] == []
    # The record itself stays on disk.
    assert len(client.get("/world/replay-logs").json()["records"]) == 1


def test_run_loop_and_animation_steps_are_logged(client, replay_logged):
    assert main._run_step_once(_default_session, 1_000.0, lambda: True)
    main._step_world(_default_session, _default_session.world, 1_000.0)
    replay_logged.flush()
    assert len(client.get("/world/replay-logs").json()["records"]) == 2


@pytest.mark.usefixtures("validation_world")
def test_run_step_publishes_the_step_s_phases_on_the_runner(client, monkeypatch):
    # The run overlay's text for Play comes from the step's own spans (#801), published on the
    # runner for the UI's short poll of /run, and cleared once the step ends.
    from app import trace

    @trace.traced("Updating faults", trace.PLATES, user=True)
    def faults():
        pass

    def fake_progress(session, world, years):
        faults()
        yield ("progress", 1.0, "Balancing sea level")

    published = []
    runner = _default_session.runner
    monkeypatch.setattr(runner, "set_phase", lambda label, group=None, fraction=0.0: published.append((label, group)))
    monkeypatch.setattr(main, "_step_progress", fake_progress)
    monkeypatch.setattr(main, "_world_changed", lambda session, completed: None)

    assert main._run_step_once(_default_session, 1_000.0, lambda: True)
    assert published == [("Updating faults", trace.PLATES), (None, None)]
    assert client.get("/world/run").json()["phase"] is None


@pytest.mark.usefixtures("validation_world")
def test_a_step_stream_that_fails_on_this_side_waits_for_the_worker_before_unlocking(client, monkeypatch):
    # Regression (#809 review): the step runs on a worker thread, so an error while writing the
    # stream (here a failing phase line) must not release the session lock while
    # the worker is still stepping the world.
    import time as _time

    from app import trace

    @trace.traced("Updating faults", trace.PLATES, user=True)
    def faults():
        pass

    finished = []

    def fake_progress(session, world, years):
        faults()  # announces a phase, which the consumer then fails to write
        _time.sleep(0.2)  # the work is still running when the consumer fails
        finished.append(True)
        yield ("progress", 1.0, "Balancing sea level")

    def failing_line(message):
        raise ValueError("cannot write the line")

    monkeypatch.setattr(main, "_step_progress", fake_progress)
    monkeypatch.setattr(main, "_phase_line", failing_line)
    unlocked_with = []
    monkeypatch.setattr(main, "_world_changed", lambda session, completed: unlocked_with.append(list(finished)))

    lines = [json.loads(line) for line in _post_step(client, json={"years": 1_000.0}).text.splitlines() if line.strip()]

    assert lines[-1]["type"] == "error"
    assert unlocked_with == [[True]]  # the worker had finished by the time the lock was released


def test_a_stream_whose_close_raises_still_releases_the_lock(client, monkeypatch):
    # Regression (#809 CI): closing the traced stream before unlocking made a close() that raised
    # skip the release, and every later request then blocked forever on the leaked lock.
    from app import trace

    class Unclosable:
        def __init__(self, inner):
            self._inner = inner

        def __iter__(self):
            return self._inner

        def close(self):
            raise RuntimeError("close failed")

    monkeypatch.setattr(trace, "run_traced", lambda progress, weights: Unclosable(progress))
    monkeypatch.setattr(main, "generate_world_progress", lambda seed, **kwargs: iter([("done", object())]))
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    with pytest.raises(RuntimeError, match="close failed"):
        _post_generate(client, json={"seed": 7})

    assert not _default_session.lock.locked()


def test_generate_weights_follow_the_request(client, monkeypatch):
    # A sketch or premade world skips the cratons-first layout phases, so the bar must not wait for them.
    from app import trace

    captured = {}

    def fake_run_traced(progress, weights):
        captured["weights"] = weights
        yield from progress  # a generator, as the real one is: the endpoint closes it

    monkeypatch.setattr(trace, "run_traced", fake_run_traced)
    monkeypatch.setattr(main, "generate_world_progress", lambda seed, **kwargs: iter([("done", object())]))
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    _post_generate(client, json={"seed": 7, "cratons_first": True})
    assert "Dividing the sphere into plates" in captured["weights"]
    _post_generate(client, json={"seed": 7, "cratons_first": False})
    assert "Dividing the sphere into plates" not in captured["weights"]
    assert "Seeding rivers and glaciers" not in captured["weights"]


def _painted_png_base64() -> str:
    import base64
    import io
    from PIL import Image

    rgb = np.zeros((90, 180, 3), dtype=np.uint8)
    rgb[:] = (43, 93, 158)
    rgb[30:60, 40:100] = (79, 154, 62)
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_generate_forwards_a_painted_map_and_its_cratons_choice(client, monkeypatch):
    captured = {}

    def fake_progress(seed, **kwargs):
        captured.update(kwargs)
        return iter([("done", object())])

    monkeypatch.setattr(main, "generate_world_progress", fake_progress)
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    resp = _post_generate(client, json={"seed": 7, "paint": {"image_base64": _painted_png_base64(), "cratons": False}})
    assert resp.status_code == 200
    painted = captured["painted"]
    assert painted.land.shape == (main.painted_world.PAINT_GRID_H, main.painted_world.PAINT_GRID_W)
    assert 0.05 < painted.land.mean() < 0.2
    assert captured["painted_cratons"] is False
    assert captured["sketch"] is None


def _plate_map_base64(plates: int = 2) -> str:
    import base64
    import io
    from PIL import Image

    rgb = np.zeros((main.painted_world.PAINT_GRID_H, main.painted_world.PAINT_GRID_W, 3), dtype=np.uint8)
    rgb[..., 0] = np.arange(main.painted_world.PAINT_GRID_W) * plates // main.painted_world.PAINT_GRID_W
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_generate_forwards_drawn_plates_and_their_settings(client, monkeypatch):
    captured = {}

    def fake_progress(seed, **kwargs):
        captured.update(kwargs)
        return iter([("done", object())])

    monkeypatch.setattr(main, "generate_world_progress", fake_progress)
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    motion = {"lat_deg": 10.0, "lon_deg": -90.0, "east_cm_per_yr": 4.0, "north_cm_per_yr": 1.0}
    paint = {
        "image_base64": _painted_png_base64(),
        "plates": {"image_base64": _plate_map_base64(), "plates": [{"crust": "oceanic", "motion": motion}, {}]},
    }
    resp = _post_generate(client, json={"seed": 7, "paint": paint})
    assert resp.status_code == 200
    drawn = captured["painted_plates"]
    assert np.array_equal(np.unique(drawn.label), [0, 1])
    assert drawn.plates[0] == main.painted_world.PaintedPlate("oceanic", main.painted_world.PlateMotion(**motion))
    assert drawn.plates[1] == main.painted_world.PaintedPlate()


def test_generate_rejects_invalid_drawn_plates(client):
    too_fast = {"lat_deg": 0.0, "lon_deg": 0.0, "east_cm_per_yr": 40.0, "north_cm_per_yr": 0.0}
    for drawn in (
        {"image_base64": "bm90IGFuIGltYWdl", "plates": [{}, {}]},
        {"image_base64": _plate_map_base64(3), "plates": [{}, {}]},
        {"image_base64": _plate_map_base64(), "plates": [{"motion": too_fast}, {}]},
    ):
        resp = _post_generate(client, json={"seed": 7, "paint": {"image_base64": _painted_png_base64(), "plates": drawn}})
        assert resp.status_code == 400
        assert "invalid plates" in resp.json()["detail"]


def test_paint_plates_suggests_boundaries_for_a_painted_map(client):
    import base64
    import io
    from PIL import Image

    resp = client.post("/worlds/paint/plates", json={"image_base64": _painted_png_base64(), "seed": 3, "num_plates": 9, "node_density": 0.5})
    assert resp.status_code == 200
    image = np.asarray(Image.open(io.BytesIO(base64.b64decode(resp.json()["image_base64"]))))
    assert image.shape == (main.painted_world.PAINT_GRID_H, main.painted_world.PAINT_GRID_W, 4)
    assert 0.0 < np.mean(image[..., 3] > 0) < 0.2


def test_paint_plates_rejects_a_bad_map_or_density(client):
    resp = client.post("/worlds/paint/plates", json={"image_base64": "bm90IGFuIGltYWdl"})
    assert resp.status_code == 400
    resp = client.post("/worlds/paint/plates", json={"image_base64": _painted_png_base64(), "node_density": 0.3})
    assert resp.status_code == 400
    resp = client.post("/worlds/paint/plates", json={"image_base64": _painted_png_base64(), "seed": -1})
    assert resp.status_code == 400
    assert "seed" in resp.json()["detail"]


def test_generate_rejects_a_painted_map_with_a_sketch_or_premade_world(client):
    image = _painted_png_base64()
    resp = _post_generate(client, json={"seed": 7, "paint": {"image_base64": image}, "sketch": {"image_base64": image}})
    assert resp.status_code == 400
    assert "paint" in resp.json()["detail"]
    resp = _post_generate(client, json={"seed": 7, "paint": {"image_base64": image}, "premade_world_id": "got"})
    assert resp.status_code == 400
    assert "paint" in resp.json()["detail"]


def test_generate_rejects_an_invalid_painted_map(client):
    resp = _post_generate(client, json={"seed": 7, "paint": {"image_base64": "bm90IGFuIGltYWdl"}})
    assert resp.status_code == 400
    assert "invalid painted map" in resp.json()["detail"]


def test_generate_weights_for_a_painted_map_skip_the_continent_layout(client, monkeypatch):
    from app import trace

    captured = {}

    def fake_run_traced(progress, weights):
        captured["weights"] = weights
        yield from progress

    monkeypatch.setattr(trace, "run_traced", fake_run_traced)
    monkeypatch.setattr(main, "generate_world_progress", lambda seed, **kwargs: iter([("done", object())]))
    monkeypatch.setattr(main, "_set_world", lambda session, world: None)
    monkeypatch.setattr(main, "_summary", lambda session, world: {"seed": 7})

    _post_generate(client, json={"seed": 7, "paint": {"image_base64": _painted_png_base64()}})
    assert "Dividing the sphere into plates" in captured["weights"]
    assert "Laying out continents and mountain belts" not in captured["weights"]
    assert "Building pseudo-history" not in captured["weights"]


def test_paint_import_converts_an_outline_drawing_to_a_painted_map(client):
    import base64
    import io
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (360, 180), "white")
    ImageDraw.Draw(img).ellipse((120, 50, 240, 130), outline="black", width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    resp = client.post("/worlds/paint/import", json={"image_base64": base64.b64encode(buf.getvalue()).decode("ascii")})
    assert resp.status_code == 200
    masks = main.painted_world.parse_painted_image(base64.b64decode(resp.json()["image_base64"]))
    h, w = masks.land.shape
    assert masks.land[h // 2, w // 2]
    assert not masks.land[0, 0]


def test_paint_import_rejects_bytes_that_are_not_an_image(client):
    resp = client.post("/worlds/paint/import", json={"image_base64": "bm90IGFuIGltYWdl"})
    assert resp.status_code == 400
    assert "invalid image" in resp.json()["detail"]


def test_generate_rejects_disallowed_sketch_format(client):
    import base64
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (32, 16), "white").save(buf, format="GIF")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    resp = _post_generate(client, json={"seed": 7, "sketch": {"image_base64": encoded}})
    assert resp.status_code == 400
    assert "invalid sketch image" in resp.json()["detail"]


@pytest.fixture
def mounted_frontend(tmp_path):
    """A stand-in `vite build` output mounted on the real app, as the Railway image does
    (#376). mount_frontend adds a catch-all route, so the app's routes are put back after."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>bundle</title>")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)")
    routes = list(app.router.routes)
    main.mount_frontend(app, tmp_path)
    yield TestClient(app, base_url="https://mantle.example.com", follow_redirects=False)
    app.router.routes[:] = routes


def test_mounted_frontend_serves_spa_routes_and_keeps_the_backend_ones(mounted_frontend):
    for path in ("/view", "/view/some/deep/link"):
        resp = mounted_frontend.get(path)
        assert resp.status_code == 200 and "<title>bundle</title>" in resp.text, path
    assert mounted_frontend.get("/assets/index-abc.js").text == "console.log(1)"
    # Registered before the catch-all, so the bundle doesn't shadow them.
    assert "<title>bundle</title>" not in mounted_frontend.get("/login").text
    assert mounted_frontend.get("/worlds/test-world/summary").status_code == 401
    assert mounted_frontend.get("/").headers["location"].endswith("/view")


# --- Multiple worlds (#563) ------------------------------------------------------------


def _raw_client():
    from fastapi.testclient import TestClient

    return TestClient(app, base_url="http://localhost", client=("127.0.0.1", 50000))


def test_two_populated_worlds_do_not_share_state(client, saved_world):
    raw = _raw_client()
    a = raw.post("/worlds", json={"name": "A"}).json()["world_id"]
    b = raw.post("/worlds", json={"name": "B"}).json()["world_id"]
    assert a != b
    assert raw.post(f"/worlds/{a}/load", content=saved_world).status_code == 200
    assert raw.post(f"/worlds/{b}/load", content=saved_world).status_code == 200
    lines = raw.post(f"/worlds/{a}/step", json={"years": 1_000.0}).text.splitlines()
    assert json.loads(lines[-1])["type"] == "done"
    assert raw.get(f"/worlds/{a}/summary").json()["elapsed_years"] == 1_000.0
    assert raw.get(f"/worlds/{b}/summary").json()["elapsed_years"] == 0.0


def test_generate_debug_applies_dialog_name_and_public_flag(client):
    # The Generate World dialog's name + Public choice lands on the record being
    # generated into (#597).
    raw = _raw_client()
    wid = raw.post("/worlds", json={}).json()["world_id"]
    resp = raw.post(f"/worlds/{wid}/generate_debug", json={"scenario": "two_plate_divergent", "name": "Demo", "is_public": True})
    assert resp.status_code == 200
    (record,) = [w for w in raw.get("/worlds").json()["worlds"] if w["world_id"] == wid]
    assert record["name"] == "Demo"
    assert record["is_public"] is True
    listed = raw.get("/public/worlds").json()["worlds"]
    assert [w["world_id"] for w in listed] == [wid]
    assert raw.delete(f"/worlds/{wid}").status_code == 200


def test_suggest_name_returns_an_unused_exoplanet_name(client):
    raw = _raw_client()
    first = raw.get("/worlds/suggest-name").json()["name"]
    assert re.fullmatch(r".+ [b-g]", first), first
    raw.post("/worlds", json={"name": first})
    for _ in range(5):
        again = raw.get("/worlds/suggest-name").json()["name"]
        assert re.fullmatch(r".+ [b-g]", again), again
        assert again != first
    raw.delete(f"/worlds/{raw.get('/worlds').json()['worlds'][0]['world_id']}")


def test_generate_identity_applies_only_on_accepted_requests(client):
    # A rejected generate (bad params, unknown scenario) must not rename or
    # publish the record (#599 review).
    raw = _raw_client()
    wid = raw.post("/worlds", json={}).json()["world_id"]
    (before_world,) = [w for w in raw.get("/worlds").json()["worlds"] if w["world_id"] == wid]
    before = before_world["name"]
    resp = raw.post(
        f"/worlds/{wid}/generate",
        json={"seed": 1, "voronoi_points": 5000, "name": "Sneaky", "is_public": True},
    )
    assert resp.status_code == 400
    resp = raw.post(
        f"/worlds/{wid}/generate_debug",
        json={"scenario": "nope", "name": "Sneaky", "is_public": True},
    )
    assert resp.status_code == 400
    (record,) = [w for w in raw.get("/worlds").json()["worlds"] if w["world_id"] == wid]
    assert record["name"] == before
    assert record["is_public"] is False
    assert raw.delete(f"/worlds/{wid}").status_code == 200


def test_registry_crud_public_listing_and_removed_old_routes(client, saved_world):
    raw = _raw_client()
    a = raw.post("/worlds", json={"name": "A"}).json()
    b = raw.post("/worlds", json={"name": "B"}).json()
    assert a["world_id"] != b["world_id"]
    names = [w["name"] for w in raw.get("/worlds").json()["worlds"]]
    assert {"A", "B"} <= set(names)
    assert raw.post(f"/worlds/{a['world_id']}/load", content=saved_world).status_code == 200
    raw.patch(f"/worlds/{a['world_id']}", json={"name": "Renamed", "is_public": True})
    # Only populated public worlds are listed or addressable.
    public = raw.get("/public/worlds").json()["worlds"]
    assert [w["name"] for w in public] == ["Renamed"]
    assert raw.get(f"/public/worlds/{b['world_id']}/world").status_code == 404
    assert raw.get("/world/summary").status_code == 404
    assert raw.post("/world/step", json={"years": 1}).status_code == 404
    assert raw.delete(f"/worlds/{a['world_id']}").status_code == 200
    assert raw.delete(f"/worlds/{b['world_id']}").status_code == 200
    assert {w["name"] for w in raw.get("/worlds").json()["worlds"]} == {"test"}


def test_legacy_checkpoint_imports_as_one_public_world(client, store, saved_world, tmp_path):
    from app import checkpoint

    root = checkpoint.CheckpointStore(tmp_path)
    (tmp_path / checkpoint.WORLDS_INDEX_FILE).unlink()
    saved = persistence.load_world_bytes(saved_world)
    saved.elapsed_years = 123_000.0
    root.save_world(saved)
    root.save_status(checkpoint.RunStatus(running=True, step_years=500.0))
    main._restore_checkpoint()
    restored = [s for s in main._registry.list() if s.world is not None]
    assert len(restored) == 1
    assert restored[0].is_public is True
    # The saved status was running, so the run resumes and steps on its own.
    assert restored[0].runner.status().running is True
    assert restored[0].world.elapsed_years >= 123_000.0
    assert (tmp_path / checkpoint.WORLDS_INDEX_FILE).exists()
    assert (tmp_path / checkpoint.WORLD_FILE).exists()  # legacy files left in place
    assert len(raw_list_worlds()) == 2  # the restored world plus this test's default session


def raw_list_worlds():
    return _raw_client().get("/worlds").json()["worlds"]


def test_delete_while_running_is_refused(client, monkeypatch):
    raw = _raw_client()
    world_id = raw.post("/worlds", json={"name": "Running"}).json()["world_id"]
    with monkeypatch.context() as patch:
        patch.setattr(main, "_session_running", lambda session: True)
        resp = raw.delete(f"/worlds/{world_id}")
    assert resp.status_code == 409
    assert "stop it first" in resp.json()["detail"]
    assert world_id in {w["world_id"] for w in raw_list_worlds()}
    assert raw.delete(f"/worlds/{world_id}").status_code == 200


def test_delete_while_busy_is_refused(client):
    raw = _raw_client()
    world_id = raw.post("/worlds", json={"name": "Busy"}).json()["world_id"]
    session = main._registry.get(world_id)
    assert session.begin_operation()
    try:
        assert raw.delete(f"/worlds/{world_id}").status_code == 409
    finally:
        session.end_operation()
    assert raw.delete(f"/worlds/{world_id}").status_code == 200
    assert world_id not in {w["world_id"] for w in raw_list_worlds()}



def _tessellated_animate_body(**overrides) -> dict:
    body = {
        "projection": "globe", "view": "elevationTessellated", "width": 120, "height": 80,
        "step_years": 1_000_000, "num_frames": 2,
        "client_render": {"rivers": True, "plate_boundaries": True, "coastline": True, "graticule": True},
    }
    return {**body, **overrides}


def test_animate_client_render_is_required_for_tessellated_views_and_only_for_them(client):
    # Both mismatches must fail before the route requires a world (#1369).
    no_params = client.post("/world/animate", json=_tessellated_animate_body(client_render=None))
    assert no_params.status_code == 400
    flat_view = client.post("/world/animate", json=_tessellated_animate_body(view="elevation"))
    assert flat_view.status_code == 400
    for response in (no_params, flat_view):
        assert "client_render" in response.json()["detail"]


def test_a_tessellated_recording_is_rendered_by_the_browser_and_encoded_by_the_server(client):
    import struct
    import threading as _threading

    from app import globe_mesh_core as _globe_mesh_core

    _post_generate(client, json={"seed": 9, "num_plates": 6})
    result: dict = {}

    def record():
        resp = client.post("/world/animate", json=_tessellated_animate_body())
        result["messages"] = [json.loads(line) for line in resp.text.splitlines() if line.strip()]

    thread = _threading.Thread(target=record)
    thread.start()
    try:
        for frame in range(2):
            assert _wait_until(lambda: client.get(f"/world/animate/frames/{frame}").status_code == 200, timeout=60)
            snapshot = client.get(f"/world/animate/frames/{frame}").content
            (mesh_length,) = struct.unpack_from("<I", snapshot)
            assert snapshot[4:8] == _globe_mesh_core.MAGIC
            lines = json.loads(snapshot[4 + mesh_length:])
            assert set(lines) == {"map_rivers", "coastline_segments", "plates"}
            wrong = io.BytesIO()
            Image.new("RGB", (10, 10)).save(wrong, "PNG")
            assert client.post(f"/world/animate/frames/{frame}", content=wrong.getvalue()).status_code == 400
            png = io.BytesIO()
            Image.new("RGB", (120, 80), (frame * 80, 30, 60)).save(png, "PNG")
            assert client.post(f"/world/animate/frames/{frame}", content=png.getvalue()).status_code == 200
            # A second tab uploading the same frame changes nothing.
            assert client.post(f"/world/animate/frames/{frame}", content=png.getvalue()).status_code == 200
    finally:
        thread.join(timeout=60)
    messages = result["messages"]
    assert [m["frame"] for m in messages if m["type"] == "frame_ready"] == [0, 1]
    progress = [m for m in messages if m["type"] == "progress"]
    assert [m["frame"] for m in progress] == [1, 2]
    assert all("image_base64" not in m for m in progress)
    done = messages[-1]
    assert done["type"] == "done" and done["error"] is None
    with av.open(io.BytesIO(base64.b64decode(done["video_base64"]))) as container:
        assert sum(1 for _ in container.decode(video=0)) == 2
    assert client.get("/world/animate/frames/0").status_code == 404


def test_controls_reject_invalid_solar_before_mutating(client, validation_world):
    world = validation_world
    before_solar = world.solar_multiplier
    # A rejected edit must leave even an existing cache untouched.
    world.climate_cache = object()
    before_cache = world.climate_cache
    response = client.post(f"/worlds/{_default_session.world_id}/controls", json={"solar_multiplier": -1.0})
    assert response.status_code == 400
    assert "solar_multiplier" in response.json()["detail"]
    assert world.solar_multiplier == before_solar
    assert world.climate_cache is before_cache
    # Queued validation also rejects before applying any mutation.
    req = main.ControlsRequest(solar_multiplier=0.0)
    try:
        main._validate_controls_request(req)
    except main.HTTPException as exc:
        assert exc.status_code == 400
        assert "solar_multiplier" in exc.detail
    else:
        raise AssertionError("expected HTTP 400")
    assert world.solar_multiplier == before_solar
    assert world.climate_cache is before_cache


def test_planet_generate_and_controls_surface(client):
    _post_generate(client, json={
        "seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5,
        "atmosphere_pressure_bar": 0.8, "greenhouse_optical_depth": 1.0,
        "water_inventory_multiplier": 1.5, "solar_multiplier": 1.2,
        "star_temperature_k": 4500.0, "obliquity_wobble_deg": 5.0,
        "obliquity_wobble_period_years": 20000.0, "moon_count": 2,
        "moon_size_earth_moons": 1.2, "day_length_hours": 30.0,
        "year_length_earth_years": 2.0,
        "eccentricity": 0.1, "perihelion_longitude_deg": 90.0,
    })
    world = _default_session.world
    assert world.planet_radius_km == 6371.0
    assert world.surface_gravity_m_s2 == 9.81
    assert world.atmosphere_pressure_bar == 0.8
    assert world.greenhouse_optical_depth == 1.0
    assert world.water_inventory_multiplier == 1.5
    assert world.solar_multiplier == 1.2
    assert world.star_temperature_k == 4500.0
    assert world.obliquity_wobble_deg == 5.0
    assert world.obliquity_wobble_period_years == 20000.0
    assert world.moon_count == 2
    assert world.moon_size_earth_moons == 1.2
    assert world.day_length_hours == 30.0
    assert world.year_length_earth_years == 2.0
    assert world.eccentricity == 0.1
    assert world.perihelion_longitude_deg == 90.0

    state = client.get("/world/controls").json()
    assert state["eccentricity"] == 0.1
    assert state["perihelion_longitude_deg"] == 90.0
    assert state["orbit_mean_flux_factor"] == pytest.approx(1.0 / (1.0 - 0.1**2) ** 0.5)
    assert state["perihelion_flux_ratio"] == pytest.approx(1.0 / 0.9**2)
    assert state["aphelion_flux_ratio"] == pytest.approx(1.0 / 1.1**2)
    assert state["planet_radius_km"] == 6371.0
    assert state["star_temperature_k"] == 4500.0
    assert state["moon_count"] == 2
    assert state["tidal_index"] == pytest.approx(2 * 1.2**3)
    assert state["star_rgb"] == list(state["star_rgb"])
    assert state["radiative_factor"] > 1.0
    assert state["year_factor_land"] > 1.0
    assert state["liquid_ocean_water_volume_m3"] <= state["ocean_water_volume_m3"]
    assert state["reference_water_volume_m3"] > 0.0
    assert state["earth_ocean_equivalent"] > 0.0
    assert isinstance(state["validity_warnings"], list)

    resp = client.post("/world/controls", json={
        "star_temperature_k": 6000.0, "moon_count": 3, "day_length_hours": 20.0,
        "atmosphere_pressure_bar": 1.5, "greenhouse_optical_depth": 0.8,
        "obliquity_wobble_deg": 3.0, "obliquity_wobble_period_years": 30000.0,
        "moon_size_earth_moons": 0.8, "year_length_earth_years": 1.5,
        "solar_multiplier": 1.1,
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["star_temperature_k"] == 6000.0
    assert body["moon_count"] == 3
    assert body["day_length_hours"] == 20.0
    assert world.star_temperature_k == 6000.0
    assert world.moon_count == 3

    # Live radius edits rescale the world (#1291); restore Earth radius for checks below.
    before_radius = world.planet_radius_km
    resized = client.post("/world/controls", json={"planet_radius_km": 8000.0})
    assert resized.status_code == 200
    assert world.planet_radius_km == 8000.0
    same = client.post("/world/controls", json={"planet_radius_km": before_radius})
    assert same.status_code == 200
    assert world.planet_radius_km == before_radius

    # Out-of-range live and generation fields return 400.
    assert client.post("/world/controls", json={"greenhouse_optical_depth": 3.0}).status_code == 400
    assert client.post("/world/controls", json={"eccentricity": 0.5}).status_code == 400
    assert client.post("/world/controls", json={"perihelion_longitude_deg": 400.0}).status_code == 400
    assert client.post("/world/generate", json={"seed": 12, "eccentricity": 0.5}).status_code == 400
    assert client.post("/world/generate", json={"seed": 12, "greenhouse_optical_depth": 3.0}).status_code == 400
    assert client.post("/world/generate", json={"seed": 12, "planet_radius_km": 1000.0}).status_code == 400
    assert client.post("/world/generate", json={"seed": 12, "surface_gravity_m_s2": 50.0}).status_code == 400

    # Trapped water rejects a live reduction below it.
    from app.hydroclimate import eustasy
    for plate in world.plates:
        plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), 200.0))
    trapped = eustasy.trapped_water_volume_m3(world)
    assert trapped > 0.0
    budget = world.ocean_water_volume_m3
    too_low = client.post("/world/controls", json={"water_inventory_multiplier": 0.0})
    assert too_low.status_code == 400
    assert world.ocean_water_volume_m3 == budget
    assert world.water_inventory_multiplier == 1.5


@pytest.mark.usefixtures("climate_on")
def test_live_orbit_controls_re_solve_climate(client):
    _post_generate(client, json={
        "seed": 12, "num_plates": 4, "node_density": 0.5,
        "climate_density": 0.5, "fluid_density": 0.5,
        "eccentricity": 0.1, "perihelion_longitude_deg": 90.0,
    })
    world = _default_session.world
    cache_0 = world.climate_cache
    assert cache_0 is not None and cache_0.forcing is not None
    assert cache_0.forcing.eccentricity == pytest.approx(0.1)
    assert cache_0.forcing.perihelion_sin_mean == pytest.approx(1.0)

    resp_lon = client.post("/world/controls", json={"perihelion_longitude_deg": 270.0})
    assert resp_lon.status_code == 200
    cache_1 = world.climate_cache
    assert cache_1 is not None and cache_1 is not cache_0
    assert cache_1.forcing.perihelion_sin_mean == pytest.approx(-1.0)

    resp_ecc = client.post("/world/controls", json={"eccentricity": 0.2})
    assert resp_ecc.status_code == 200
    body = resp_ecc.json()
    cache_2 = world.climate_cache
    assert cache_2 is not None and cache_2 is not cache_1
    assert cache_2.forcing.eccentricity == pytest.approx(0.2)
    assert body["orbit_mean_flux_factor"] == pytest.approx(1.0 / (1.0 - 0.2**2) ** 0.5)


@pytest.mark.usefixtures("climate_on")
def test_perihelion_change_on_circular_orbit_preserves_cache(client):
    _post_generate(client, json={
        "seed": 12, "num_plates": 4, "node_density": 0.5,
        "climate_density": 0.5, "fluid_density": 0.5,
    })
    world = _default_session.world
    cache_0 = world.climate_cache
    assert cache_0 is not None and world.eccentricity == 0.0
    # Moving perihelion alone on a circular orbit stores it without re-solving climate.
    resp = client.post("/world/controls", json={"perihelion_longitude_deg": 90.0})
    assert resp.status_code == 200
    assert world.perihelion_longitude_deg == 90.0
    assert world.climate_cache is cache_0
    # Enabling eccentricity applies the stored orientation immediately.
    resp_ecc = client.post("/world/controls", json={"eccentricity": 0.1})
    assert resp_ecc.status_code == 200
    assert world.climate_cache is not None and world.climate_cache is not cache_0
    assert world.climate_cache.forcing.eccentricity == pytest.approx(0.1)
    assert world.climate_cache.forcing.perihelion_sin_mean == pytest.approx(1.0)


@pytest.mark.usefixtures("climate_on")
def test_lunar_controls_update_climate_and_reject_invalid_edits_atomically(client):
    _post_generate(client, json={
        "seed": 14, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5,
        "moon_distance_km": 768800, "moon_wobble_coupling": 0.5, "obliquity_wobble_deg": 6,
    })
    world = _default_session.world
    state = client.get("/world/controls").json()
    assert state["moon_distance_km"] == 768800
    assert state["moon_wobble_coupling"] == 0.5
    assert state["tidal_index"] == 0.125
    assert state["tidal_range_m"] == pytest.approx(0.536 / 8, abs=0.001)
    assert state["effective_obliquity_wobble_deg"] > 6
    assert state["effective_obliquity_wobble_period_years"] > 41000
    assert any("proxy" in w for w in state["validity_warnings"])

    _post_step(client, json={"years": 10000.0})
    for edit in ({"moon_distance_km": 192200}, {"moon_wobble_coupling": 1}):
        before = world.climate_cache.forcing.effective_axial_tilt_deg
        response = client.post("/world/controls", json=edit)
        assert response.status_code == 200
        state = response.json()
        assert edit.items() <= state.items()
        assert state["tidal_index"] == 8
        assert state["obliquity_wobble_deg"] == 6
        assert state["effective_obliquity_wobble_deg"] < 6
        assert state["effective_axial_tilt_deg"] != before
        assert world.climate_cache.forcing.effective_axial_tilt_deg == state["effective_axial_tilt_deg"]

    cache = world.climate_cache
    for bad in ({"moon_distance_km": 0}, {"moon_wobble_coupling": 1.1}):
        assert client.post("/world/controls", json={"moon_count": 0, **bad}).status_code == 400
        assert client.post("/world/generate", json={"seed": 2, **bad}).status_code == 400
    assert _default_session.world is world and world.climate_cache is cache
    assert world.moon_count == 1


def test_non_earth_radius_and_gravity_generate_and_invalid_stays_atomic(client):
    response = _post_generate(client, json={
        "seed": 12, "num_plates": 6,
        "planet_radius_km": 8000.0, "surface_gravity_m_s2": 12.0,
    })
    assert response.status_code == 200
    world = _default_session.world
    assert world.planet_radius_km == 8000.0
    assert world.surface_gravity_m_s2 == 12.0
    state = client.get("/world/controls").json()
    assert state["planet_radius_km"] == 8000.0
    assert state["surface_gravity_m_s2"] == 12.0
    # Live radius/gravity edits now rescale in place (#1291).
    assert client.post("/world/controls", json={"planet_radius_km": 9000.0}).status_code == 200
    assert world.planet_radius_km == 9000.0
    assert client.post("/world/controls", json={"surface_gravity_m_s2": 10.0}).status_code == 200
    assert world.surface_gravity_m_s2 == 10.0

    before_name = _default_session.name
    before_public = _default_session.is_public
    rejected = client.post("/world/generate", json={
        "seed": 12, "planet_radius_km": 1000.0, "name": "Sneaky", "is_public": True,
    })
    assert rejected.status_code == 400
    assert _default_session.name == before_name
    assert _default_session.is_public == before_public
    assert not _default_session.operation_busy()


def test_generate_dry_world_via_api(client):
    _post_generate(client, json={
        "seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5,
        "water_inventory_multiplier": 0.0,
    })
    world = _default_session.world
    assert world.ocean_water_volume_m3 == 0.0
    assert world.water_inventory_multiplier == 0.0
    state = client.get("/world/controls").json()
    assert state["ocean_water_volume_m3"] == 0.0
    assert state["earth_ocean_equivalent"] == 0.0


def test_dry_world_sea_level_slider_restores_ocean_and_rejects_large_ratio(client):
    _post_generate(client, json={
        "seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5,
        "water_inventory_multiplier": 0.0,
    })
    world = _default_session.world
    assert world.ocean_water_volume_m3 == 0.0
    assert world.hydrology_cache is not None and not world.hydrology_cache.is_ocean.any()
    response = client.post("/world/controls", json={"sea_level_m": 0.0})
    assert response.status_code == 200
    body = response.json()
    assert world.ocean_water_volume_m3 > 0.0
    assert body["water_inventory_multiplier"] == pytest.approx(
        world.ocean_water_volume_m3 / world.reference_water_volume_m3, rel=1e-9
    )
    assert world.hydrology_cache.is_ocean.any()
    assert body["liquid_ocean_water_volume_m3"] > 0.0
    # A sea level requiring more than the supported 5x multiplier is rejected.
    budget_before = world.ocean_water_volume_m3
    too_high = client.post("/world/controls", json={"sea_level_m": 100000.0})
    assert too_high.status_code == 400
    assert world.ocean_water_volume_m3 == budget_before


@pytest.mark.usefixtures("climate_on")
def test_same_value_water_control_post_preserves_lagged_rain(client):
    _post_generate(client, json={
        "seed": 14, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5,
    })
    _post_step(client, json={"years": 10_000.0})
    world = _default_session.world
    assert world.climate_cache is not None
    old_history = world.climate_cache.moisture_history
    assert old_history is not None
    response = client.post("/world/controls", json={
        "water_inventory_multiplier": world.water_inventory_multiplier,
        "star_temperature_k": 5600.0,
    })
    assert response.status_code == 200
    assert world.climate_cache is not None
    new_history = world.climate_cache.moisture_history
    assert new_history is not None
    np.testing.assert_array_equal(new_history.lagged_rain_mm, old_history.lagged_rain_mm)


def test_queued_planet_controls_reject_world_dependent_invalid_edits(client):
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    _default_session.set_controls_snapshot(main._controls_state(world))
    _default_session._accepting_pending_controls = True

    class ActiveJob:
        def is_active(self):
            return True

    _default_session.animation_job = ActiveJob()
    try:
        rejected_radius = client.post("/world/controls", json={"planet_radius_km": 1000.0})
        assert rejected_radius.status_code == 400
        for plate in world.plates:
            plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), 200.0))
        _default_session.set_controls_snapshot(main._controls_state(world))
        rejected_water = client.post("/world/controls", json={"water_inventory_multiplier": 0.0})
        assert rejected_water.status_code == 400
        assert _default_session.get_pending_controls() == {}
        valid = client.post("/world/controls", json={"star_temperature_k": 5600.0})
        assert valid.status_code == 200
        assert valid.json()["pending"] is True
        assert _default_session.get_pending_controls()["star_temperature_k"] == 5600.0
    finally:
        _default_session.animation_job = None
        _default_session._accepting_pending_controls = False
        _default_session.clear_pending_controls()


def test_rejected_mixed_controls_request_leaves_world_untouched(client):
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    before_star = world.star_temperature_k
    before_multiplier = world.water_inventory_multiplier
    before_budget = world.ocean_water_volume_m3
    before_sea = world.sea_level_m
    before_cache = world.climate_cache
    before_mask = world.hydrology_cache.is_ocean.copy()
    before_revision = _default_session.feed.revision()
    rejected = client.post("/world/controls", json={
        "star_temperature_k": 5600.0,
        "water_inventory_multiplier": 1.5,
        "sea_level_m": 100000.0,
    })
    assert rejected.status_code == 400
    assert world.star_temperature_k == before_star
    assert world.water_inventory_multiplier == before_multiplier
    assert world.ocean_water_volume_m3 == before_budget
    assert world.sea_level_m == before_sea
    assert world.climate_cache is before_cache
    np.testing.assert_array_equal(world.hydrology_cache.is_ocean, before_mask)
    assert _default_session.feed.revision() == before_revision


def test_queued_water_control_rejection_is_surfaced_not_silent(client):
    from app.hydroclimate import eustasy

    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    _default_session.set_controls_snapshot(main._controls_state(world))
    _default_session._accepting_pending_controls = True

    class ActiveJob:
        def is_active(self):
            return True

    _default_session.animation_job = ActiveJob()
    try:
        queued = client.post("/world/controls", json={"water_inventory_multiplier": 0.5})
        assert queued.status_code == 200 and queued.json()["pending"] is True
        # The trapped store grows before the queued edit drains at the frame boundary.
        for plate in world.plates:
            plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), 10_000.0))
        assert eustasy.trapped_water_volume_m3(world) > 0.0
        before_budget = world.ocean_water_volume_m3
        before_multiplier = world.water_inventory_multiplier
        assert main._apply_pending_controls_locked(_default_session, world, close_queue=True) is False
        assert world.ocean_water_volume_m3 == before_budget
        assert world.water_inventory_multiplier == before_multiplier
        assert "trapped" in (_default_session.get_last_controls_error() or "")
        state = client.get("/world/controls").json()
        assert "trapped" in state["controls_error"]
        # The rejection is surfaced once; later reads and steps do not re-show it.
        assert "controls_error" not in client.get("/world/controls").json()
    finally:
        _default_session.animation_job = None
        _default_session._accepting_pending_controls = False
        _default_session.clear_pending_controls()
        _default_session.set_last_controls_error(None)


def test_queued_mixed_water_and_sea_level_uses_level_precedence(client):
    from app.hydroclimate import eustasy

    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    for plate in world.plates:
        plate.set_fields_on_plate(glacier_depth=np.full(plate.node_count(), 200.0))
    assert eustasy.trapped_water_volume_m3(world) > 0.0
    sea = world.sea_level_m
    _default_session.set_controls_snapshot(main._controls_state(world))
    _default_session._accepting_pending_controls = True

    class ActiveJob:
        def is_active(self):
            return True

    _default_session.animation_job = ActiveJob()
    try:
        queued = client.post("/world/controls", json={
            "water_inventory_multiplier": 0.0, "sea_level_m": sea,
        })
        assert queued.status_code == 200 and queued.json()["pending"] is True
        assert main._apply_pending_controls_locked(_default_session, world, close_queue=True) is True
        assert _default_session.get_last_controls_error() is None
        assert world.ocean_water_volume_m3 > eustasy.trapped_water_volume_m3(world)
        assert world.water_inventory_multiplier > 0.0
    finally:
        _default_session.animation_job = None
        _default_session._accepting_pending_controls = False
        _default_session.clear_pending_controls()
        _default_session.set_last_controls_error(None)


def test_combined_water_and_sea_level_controls_are_atomic_and_level_authoritative(client):
    _post_generate(client, json={"seed": 12, "num_plates": 6, "climate_density": 0.5, "fluid_density": 0.5})
    world = _default_session.world
    sea = world.sea_level_m
    response = client.post("/world/controls", json={
        "water_inventory_multiplier": 0.0,
        "sea_level_m": sea,
        "atmosphere_pressure_bar": 0.5,
    })
    assert response.status_code == 200
    body = response.json()
    assert world.atmosphere_pressure_bar == 0.5
    assert world.ocean_water_volume_m3 > 0.0
    assert body["water_inventory_multiplier"] == pytest.approx(
        world.ocean_water_volume_m3 / world.reference_water_volume_m3, rel=1e-9
    )
    assert world.hydrology_cache is not None and world.hydrology_cache.is_ocean.any()


def test_legacy_negative_solar_save_clamps_to_supported_range():
    from app import persistence
    from app import world as world_mod

    world = world_mod.generate_world(seed=12, num_plates=6, node_density=0.3, climate_density=0.3, fluid_density=0.3)
    world.solar_multiplier = -0.5
    world.climate_cache = None
    loaded = persistence.load_world_bytes(persistence.save_world_bytes(world))
    assert loaded.solar_multiplier == 0.25
    assert loaded.climate_cache is None or loaded.climate_cache.forcing is not None



# --- Climate availability (GitHub #1295) -------------------------------------------------------


@pytest.fixture
def climate_off_world(client, request):
    request.getfixturevalue("climate_on")
    """A generated world whose climate was solved while on, then turned off through Controls and
    stepped with plates moving: its cached climate describes an earlier geometry."""
    _post_generate(client, json={"seed": 12, "num_plates": 8})
    assert client.post("/world/controls", json={"simulate_climate_biomes": False}).status_code == 200
    resp = _post_step(client, json={"years": 1_000_000.0})
    assert resp.status_code == 200
    return client


def _is_climate_unavailable(resp, availability="off"):
    detail = resp.json()["detail"]
    return resp.status_code == 409 and detail["code"] == "climate_unavailable" and detail["availability"] == availability and detail["message"]


@pytest.mark.usefixtures("climate_on")
def test_summary_reports_climate_availability(client):
    summary = _post_generate(client, json={"seed": 12, "num_plates": 8}).json()
    assert summary["climate_availability"] == "available"
    client.post("/world/controls", json={"simulate_climate_biomes": False})
    assert client.get("/world/summary").json()["climate_availability"] == "off"


def test_climate_views_are_refused_with_a_reason_once_climate_is_off(climate_off_world):
    client = climate_off_world
    for view in ("temperature", "humidity", "precipitation", "wind", "oceanCurrents",
                 "temperatureLayer", "windLayer", "oceanCurrentsLayer"):
        resp = client.get("/world/render", params={"view": view, "width": 120, "height": 70})
        assert _is_climate_unavailable(resp), view
    for field in ("biome", "combined"):
        assert _is_climate_unavailable(client.get("/world/globe", params={"field": field}))
    assert _is_climate_unavailable(client.post("/world/export_hexgrid", json={"frequency": geodesic.FREQUENCY_CHOICES[0]}))


def test_a_climate_recording_is_refused_before_anything_is_reserved_once_climate_is_off(climate_off_world):
    client = climate_off_world
    refused = client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 2, "view": "temperature"})
    assert _is_climate_unavailable(refused)
    # Nothing was reserved: a terrain recording starts straight away.
    assert client.post("/world/animate", json={"step_years": 1_000_000, "num_frames": 2, "view": "plates"}).status_code == 200


def test_terrain_views_still_render_once_climate_is_off(climate_off_world):
    client = climate_off_world
    for view in ("plates", "resources", "soilQuality", "plateBoundariesLayer"):
        resp = client.get("/world/render", params={"view": view, "width": 120, "height": 70})
        assert resp.status_code == 200, view
    assert client.get("/world/globe", params={"field": "elevation"}).status_code == 200
    assert client.get("/world/map-layers", params={"layers": "plateMotion"}).status_code == 200


def test_a_mixed_map_layer_request_is_refused_whole(climate_off_world):
    resp = climate_off_world.get("/world/map-layers", params={"layers": "plateMotion,temperatureLayer"})
    assert _is_climate_unavailable(resp)


def test_sample_at_keeps_the_terrain_and_nulls_the_climate_once_climate_is_off(climate_off_world):
    body = climate_off_world.get("/world/sample_at", params={"lat_deg": 10, "lon_deg": 20}).json()
    assert body["climate_availability"] == "off"
    for name in ("biome_id", "biome", "surface_climate", "temperature_c", "precipitation_mm", "sea_ice_state", "sea_ice_fraction"):
        assert body[name] is None, name
    assert math.isfinite(body["elevation_m"]) and math.isfinite(body["bed_elevation_m"])
    assert isinstance(body["is_ocean"], bool)


def test_stats_stay_available_with_partial_metrics_once_climate_is_off(climate_off_world):
    stats = climate_off_world.get("/world/stats").json()
    assert stats["land_fraction"] is None


def test_no_climate_is_solved_to_answer_a_read_with_climate_off(climate_off_world, monkeypatch):
    from app.hydroclimate import climate

    def solved(*_args, **_kwargs):
        raise AssertionError("a read solved the climate")

    monkeypatch.setattr(climate, "compute_climate", solved)
    client = climate_off_world
    client.get("/world/sample_at", params={"lat_deg": 0, "lon_deg": 0})
    client.get("/world/render", params={"view": "plates", "width": 120, "height": 70})
    client.get("/world/render", params={"view": "resources", "width": 120, "height": 70})
    client.get("/world/stats")
    client.get("/world/rivers")


def test_drawn_water_follows_the_current_routing_only(climate_off_world):
    """The routing was solved before the plates moved: no river, lake or coastline from it."""
    body = climate_off_world.get("/world/rivers").json()
    assert body["rivers"] == []
    assert body["coastline_segments"] == []
    assert body["map_rivers"]["segments"] == []
    assert climate_off_world.get("/world/lakes").json()["lakes"] == []


@pytest.fixture
def _isolated_session():
    session = main._registry.create(enforce_limit=False)
    try:
        yield session
    finally:
        main._registry.remove(session.world_id)


def test_generate_rejects_invalid_composition_before_renaming_or_publishing(_isolated_session):
    session = _isolated_session
    orig_name = session.name
    orig_public = session.is_public
    req = main.GenerateRequest(
        seed=11,
        atmosphere_mode="composition",
        co2_ppm=10000.0,
        background_pressure_bar=9.95,
        name="renamed-should-not-apply",
        is_public=True,
    )
    with pytest.raises(main.HTTPException) as exc:
        main.generate(session.world_id, req)
    assert exc.value.status_code == 400
    assert session.name == orig_name
    assert session.is_public == orig_public


def test_pending_controls_response_nulls_all_stale_diagnostics():
    base = {
        "atmosphere_mode": "manual",
        "atmosphere_pressure_bar": 1.01325,
        "greenhouse_optical_depth": 0.62,
        "radiative_factor": 1.0,
        "year_length_earth_years": 1.0,
        "year_length_days": 365.25,
        "ocean_water_volume_m3": 1.3324e18,
        "earth_ocean_equivalent": 1.0,
    }
    resp = main._pending_controls_response(base, {"year_length_earth_years": 2.0}, None)
    assert resp["pending"] is True
    assert resp["diagnostics_pending"] is True
    assert resp["year_length_earth_years"] == 2.0
    assert resp["year_length_days"] is None
    assert resp["ocean_water_volume_m3"] is None
    assert resp["earth_ocean_equivalent"] is None
    assert resp["radiative_factor"] is None


def test_controls_reject_mixed_keys_and_reset_restores_earth():
    from app import planet
    from app.world import World

    w = World(seed=3)
    w.atmosphere_mode = "composition"
    w.co2_ppm = 800.0
    w.background_pressure_bar = 1.0
    w.atmosphere_pressure_bar = 2.0
    w.greenhouse_optical_depth = 1.2
    req = main.ControlsRequest(atmosphere_pressure_bar=1.5, co2_ppm=600.0)
    with pytest.raises(main.HTTPException) as exc:
        main._validate_controls_apply(w, req)
    assert exc.value.status_code == 400
    reset_req = main.ControlsRequest(reset_atmosphere_to_earth=True)
    main._validate_controls_apply(w, reset_req)
    main._apply_planet_controls(w, reset_req)
    assert w.atmosphere_mode == "manual"
    assert w.atmosphere_pressure_bar == planet.EARTH_ATMOSPHERE_PRESSURE_BAR
    assert w.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert w.co2_ppm == planet.EARTH_CO2_PPM
    assert w.background_pressure_bar == planet.EARTH_BACKGROUND_PRESSURE_BAR


def test_queued_reset_with_followup_manual_edit_applies_atomically(_isolated_session):
    from app import planet
    from app.world import World

    session = _isolated_session
    w = World(seed=3)
    w.atmosphere_mode = "composition"
    w.co2_ppm = 1000.0
    w.background_pressure_bar = 1.0
    session.set_controls_snapshot(main.planet_controls_state(w))
    session._accepting_pending_controls = True
    session.try_queue_pending_controls({"reset_atmosphere_to_earth": True})
    session.try_queue_pending_controls({"atmosphere_pressure_bar": 1.5})
    assert main._apply_pending_controls_locked(session, w) is True
    assert w.atmosphere_mode == "manual"
    assert w.atmosphere_pressure_bar == 1.5
    assert w.greenhouse_optical_depth == planet.GREENHOUSE_OPTICAL_DEPTH_EARTH
    assert w.co2_ppm == planet.EARTH_CO2_PPM
    assert w.background_pressure_bar == planet.EARTH_BACKGROUND_PRESSURE_BAR


def test_equivalent_atmosphere_switch_and_inactive_albedo_do_not_resolve_climate(monkeypatch, _isolated_session):
    from app.hydroclimate import climate
    from app.world import World

    session = _isolated_session
    w = World(seed=3)
    w.simulate_climate_biomes = True
    monkeypatch.setattr(climate, "climate_availability", lambda _w: "available")
    calls = []
    monkeypatch.setattr(climate, "compute_climate", lambda *a, **kw: calls.append(1))
    monkeypatch.setattr(climate, "publish_climate", lambda *a, **kw: None)

    main._apply_controls_locked(session, w, main.ControlsRequest(atmosphere_mode="composition"), {})
    assert calls == []
    # Under convention 3 (#1286 M4), snow/ice albedos each trigger one climate refresh when changed.
    main._apply_controls_locked(session, w, main.ControlsRequest(snow_albedo_short=0.4), {})
    assert len(calls) == 1
    main._apply_controls_locked(session, w, main.ControlsRequest(snow_albedo_short=0.4), {})
    assert len(calls) == 1
    main._apply_controls_locked(session, w, main.ControlsRequest(ice_albedo_short=0.4), {})
    assert len(calls) == 2
    main._apply_controls_locked(session, w, main.ControlsRequest(ground_albedo_short=0.4), {})
    assert len(calls) == 3


def test_failed_mixed_batch_rolls_back_non_forcing_controls(monkeypatch, _isolated_session):
    from app.hydroclimate import climate
    from app.world import World

    session = _isolated_session
    w = World(seed=3)
    w.simulate_climate_biomes = True
    w.simulate_glacier_march = True
    w.ice_albedo_short = 0.55
    monkeypatch.setattr(climate, "climate_availability", lambda _w: "available")

    def _boom(*_a, **_kw):
        raise RuntimeError("climate solve boom")

    monkeypatch.setattr(climate, "compute_climate", _boom)
    with pytest.raises(RuntimeError, match="climate solve boom"):
        main._apply_controls_locked(
            session,
            w,
            main.ControlsRequest(ice_albedo_short=0.4, simulate_glacier_march=False),
            {},
        )
    assert w.ice_albedo_short == 0.55
    assert w.simulate_glacier_march is True


def test_failed_mixed_batch_removes_newly_materialized_class_defaults(monkeypatch, _isolated_session):
    from app.hydroclimate import climate
    from app.world import World

    session = _isolated_session
    w = World(seed=3)
    w.simulate_climate_biomes = True
    w.ice_albedo_short = 0.55
    # Simulate an older save where class-default attributes are absent from __dict__.
    for attr in ("groundwater_reach_km", "lake_sediment_capture"):
        if attr in vars(w):
            delattr(w, attr)
    monkeypatch.setattr(climate, "climate_availability", lambda _w: "available")
    monkeypatch.setattr(climate, "compute_climate", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        main._apply_controls_locked(
            session,
            w,
            main.ControlsRequest(ice_albedo_short=0.4, groundwater_reach_km=55.0, lake_sediment_capture=True),
            {},
        )
    assert w.ice_albedo_short == 0.55
    assert "groundwater_reach_km" not in vars(w)
    assert "lake_sediment_capture" not in vars(w)


def test_failed_climate_solve_rolls_back_atmosphere_and_cache(monkeypatch, _isolated_session):
    from app.hydroclimate import climate
    from app.world import World

    session = _isolated_session
    w = World(seed=3)
    w.simulate_climate_biomes = True
    sentinel_cache = object()
    w.climate_cache = sentinel_cache
    w.climate_cache_step = 2
    monkeypatch.setattr(climate, "climate_availability", lambda _w: "available")

    def boom(*_a, **_kw):
        raise RuntimeError("solve failed")

    monkeypatch.setattr(climate, "compute_climate", boom)
    with pytest.raises(RuntimeError, match="solve failed"):
        main._apply_controls_locked(
            session, w,
            main.ControlsRequest(atmosphere_mode="composition", co2_ppm=800.0), {},
        )
    assert w.atmosphere_mode == "manual"
    assert w.co2_ppm == 400.0
    assert w.climate_cache is sentinel_cache
    assert w.climate_cache_step == 2


def test_failed_solve_after_a_mixed_geometry_edit_restores_the_plates(monkeypatch):
    # A gravity edit rewrites plates and caches before the climate solve (#1291, #1287).
    from types import SimpleNamespace

    from app.hydroclimate import climate
    from app.world import generate_world

    world = generate_world(
        seed=1, num_plates=6, node_density=0.3, climate_density=0.5, fluid_density=0.3,
        cratons_first=False,
    )
    world.simulate_climate_biomes = True
    climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(0.5)))
    assert climate.climate_availability(world) == "available"
    world.hydrology_cache = SimpleNamespace()  # Only its identity matters here.
    fill = world.partial_ocean_fill = {}  # Identity only; an empty fill holds no water.
    before = (world.climate_cache, world.hydrology_cache, world.surface_gravity_m_s2)
    gravities = [plate.surface_gravity_m_s2 for plate in world.plates]

    def fail(*_args, **_kwargs):
        raise RuntimeError("forced solve failure")

    monkeypatch.setattr(climate, "compute_climate", fail)
    water = (world.ocean_water_volume_m3, world.sea_level_m)

    req = main.ControlsRequest(
        surface_gravity_m_s2=6.0, atmosphere_pressure_bar=10.0, sea_level_m=-10.0,
    )

    def reject(target, _level):
        # Passes preflight, then fails after the gravity and pressure edits have landed.
        assert (target.surface_gravity_m_s2, target.atmosphere_pressure_bar) == (6.0, 10.0)
        raise ValueError("rejected after geometry")

    with monkeypatch.context() as patched:
        patched.setattr(main.eustasy, "set_sea_level_via_water_budget", reject)
        with pytest.raises(main.HTTPException, match="rejected after geometry"):
            main._apply_controls_locked(SimpleNamespace(), world, req, {})
    assert (world.surface_gravity_m_s2, world.atmosphere_pressure_bar) == (before[2], 1.01325)
    assert [plate.surface_gravity_m_s2 for plate in world.plates] == gravities
    assert world.climate_cache is before[0] and world.hydrology_cache is before[1]

    with pytest.raises(RuntimeError, match="forced solve failure"):
        main._apply_controls_locked(SimpleNamespace(), world, req, {})
    assert world.partial_ocean_fill is fill
    assert (world.ocean_water_volume_m3, world.sea_level_m) == water
    assert world.climate_cache is before[0] and world.hydrology_cache is before[1]
    assert world.surface_gravity_m_s2 == before[2]
    assert [plate.surface_gravity_m_s2 for plate in world.plates] == gravities
    assert world.atmosphere_pressure_bar == 1.01325


def test_failed_gravity_control_restores_hydrology_with_hillshade(monkeypatch, _isolated_session):
    from app.hydroclimate import climate

    hydro = SimpleNamespace(is_ocean=np.array([True]))
    world = main.World(seed=1, plates=[], simulate_climate_biomes=True, hydrology_cache=hydro)
    shade = ("kdtree", world.planet_radius_km * 1000., np.ones(1))
    world.node_hillshade_cache = shade
    monkeypatch.setattr(climate, "climate_availability", lambda _: "available")

    def fail(*args, **kwargs):
        assert world.hydrology_cache is world.node_hillshade_cache is None
        raise RuntimeError("solve failed")

    monkeypatch.setattr(climate, "compute_climate", fail)
    with pytest.raises(RuntimeError, match="solve failed"):
        main._apply_controls_locked(_isolated_session, world, main.ControlsRequest(surface_gravity_m_s2=8.), {})
    assert world.node_hillshade_cache is shade
    assert world.hydrology_cache is hydro
