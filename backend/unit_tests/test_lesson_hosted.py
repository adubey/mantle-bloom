"""The lessons behind the two entry points: the hosted process and the simulator app (#1184).

Every lesson test that imports `app.hosted` or `app.main`, including in a subprocess, lives here,
so an edit to auth, billing, the public view or the body limit selects no other lesson file.
Route behaviour itself is tested against `lesson_routes` on a small app, in each lesson's file.
"""

import base64
import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from PIL import Image

from app import (
    classes, hosted, lesson_ice_sea, lesson_limits, lesson_melting, lesson_params, lesson_routes, lesson_store, lesson_water, main, persistence,
    range_model, users,
)
from app.hosted_worker import HostedWorker
from app.world import generate_world
from unit_tests.hosted_test_helpers import checkpoint_fixture

BACKEND = Path(__file__).resolve().parents[1]
MELTING_ROUTE = "/public/lessons/melting"
FLOATING_CRUST_ROUTE = "/public/lessons/floating-crust"
# A north-south ridge for the rain sandbox, the way a brush stroke paints one.
RIDGE_TERRAIN = "".join(
    "8" if 20 <= col < 24 else "0"
    for _ in range(lesson_params.SANDBOX_CELLS) for col in range(lesson_params.SANDBOX_CELLS)
)


@pytest.fixture(scope="module")
def lesson_dir(tmp_path_factory):
    """A small generated world saved where the store looks for the sea-level lesson."""
    directory = tmp_path_factory.mktemp("lessons")
    world = generate_world(seed=321, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    (directory / lesson_params.LESSON_SAVE_FILES["sea-level"]).write_bytes(
        persistence.save_world_bytes(world, name="lesson test world"))
    return directory


# --- the sea-level lesson --------------------------------------------------------------------------------


def test_lessons_do_not_use_up_the_user_world_limit(lesson_dir, monkeypatch):
    monkeypatch.setenv(lesson_store.LESSON_DIR_ENV, str(lesson_dir))
    app = FastAPI()
    # The app's own factory, so this also checks that it hands the store a real renderer.
    app.include_router(lesson_routes.create_router(main._create_lesson_store()))
    before = len(main._registry.list())
    reply = TestClient(app).get("/public/lessons/sea-level")
    assert reply.status_code == 200
    body = reply.json()
    assert body["land_area_km2"] > 0
    with Image.open(io.BytesIO(base64.b64decode(body["image_base64"]))) as image:
        image.load()  # opening reads only the header, so decode the pixels too
        assert image.format == "PNG"
        assert image.size == (lesson_params.SEA_LEVEL_LESSON_WIDTH, lesson_params.SEA_LEVEL_LESSON_HEIGHT)
    assert len(main._registry.list()) == before


def test_the_real_backend_app_serves_the_water_lesson_without_touching_the_world_registry():
    before = len(main._registry.list())
    reply = TestClient(main.app).get("/public/lessons/water", params={"sunlight": 4})
    assert reply.status_code == 200 and reply.json()["sunlight"] == 4
    assert len(main._registry.list()) == before


def test_hosted_process_validates_and_limits_before_waking_the_worker(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.query)
        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 3)
    with TestClient(hosted.create_app()) as client:
        assert client.get("/public/lessons/sea-level", params={"level": "nan"}).status_code == 400
        assert forwarded == [], "a bad request never reaches the worker"
        assert [client.get("/public/lessons/sea-level", params={"level": v}).status_code for v in (0, 10, 20, 30)] == [200, 200, 200, 429]
        assert len(forwarded) == 3
        # Another client address has its own allowance; a spoofed leftmost entry does not help.
        other = client.get("/public/lessons/sea-level", headers={"x-forwarded-for": "1.2.3.4, 9.9.9.9"})
        assert other.status_code == 200
        assert client.get("/public/lessons/sea-level", headers={"x-forwarded-for": "6.6.6.6, 9.9.9.9"}).status_code == 200
        assert client.get("/public/lessons/sea-level", headers={"x-forwarded-for": "7.7.7.7, 9.9.9.9"}).status_code == 200
        assert client.get("/public/lessons/sea-level", headers={"x-forwarded-for": "8.8.8.8, 9.9.9.9"}).status_code == 429


def test_classroom_lesson_needs_a_joined_class_and_is_limited_per_session(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(users, "_shared", users.MemoryUserStore())
    monkeypatch.setattr(classes, "_shared", classes.ClassStore())
    record = classes.shared_store().create_class(1, "Period 3", 5)
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.path)
        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    with TestClient(hosted.create_app(), base_url="https://testserver") as student:
        assert student.get("/classroom/lessons/sea-level").status_code == 401
        assert forwarded == [], "no class session never reaches the worker"
        assert student.post("/class/join", json={"credential": record.short_code}).status_code == 200
        assert [student.get("/classroom/lessons/sea-level", params={"level": v}).status_code for v in (0, 10, 20)] == [200, 200, 429]
        # The public lesson is still open, and a second device in the same class has its own allowance.
        assert student.get("/public/lessons/sea-level").status_code == 200
        with TestClient(student.app, base_url="https://testserver") as second:
            assert second.post("/class/join", json={"credential": record.short_code}).status_code == 200
            assert second.get("/classroom/lessons/sea-level").status_code == 200
        assert "/classroom/lessons/sea-level" in forwarded


# --- the water lesson ------------------------------------------------------------------------------------


@pytest.fixture
def worker_calls(monkeypatch):
    """Every request the hosted process forwards to the worker, which a prepared lesson must never make."""
    calls: list[str] = []

    async def forward(self, request, activity=True):
        calls.append(request.url.path)
        return Response(b"{}", media_type="application/json")

    async def ensure_ready(self):
        calls.append("wake")  # the one place the hosted process starts the worker

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(HostedWorker, "_ensure_ready", ensure_ready)
    return calls


@pytest.fixture
def hosted_client(tmp_path, monkeypatch, worker_calls):
    checkpoint_fixture(tmp_path, monkeypatch)
    with TestClient(hosted.create_app()) as client:
        yield client


@pytest.fixture
def worker_client():
    app = FastAPI()
    app.include_router(lesson_routes.create_router(lesson_store.LessonStore(None)))
    return TestClient(app)


def test_the_hosted_process_and_the_worker_serve_the_same_answer_for_every_stop(hosted_client, worker_client, worker_calls):
    for stop in lesson_params.WATER_SUNLIGHT_STOPS:
        hosted_reply = hosted_client.get("/public/lessons/water", params={"sunlight": stop})
        worker_reply = worker_client.get("/public/lessons/water", params={"sunlight": stop})
        assert hosted_reply.status_code == worker_reply.status_code == 200
        assert hosted_reply.json() == worker_reply.json()
        assert hosted_reply.json()["sunlight"] == stop
        assert hosted_reply.headers["cache-control"] == worker_reply.headers["cache-control"] == "public, max-age=3600"
    assert worker_calls == [], "a prepared lesson never wakes the worker"


def test_both_entry_points_default_to_todays_sunlight_and_snap_and_clamp(hosted_client, worker_client):
    for client in (hosted_client, worker_client):
        assert client.get("/public/lessons/water").json()["sunlight"] == 0
        assert client.get("/public/lessons/water", params={"sunlight": 2.7}).json()["sunlight"] == 2
        assert client.get("/public/lessons/water", params={"sunlight": 1e9}).json()["sunlight"] == 4
        assert client.get("/public/lessons/water", params={"sunlight": -1e9}).json()["sunlight"] == -4


def test_both_entry_points_reject_nonsense_the_way_the_other_lessons_do(hosted_client, worker_client, worker_calls):
    for client in (hosted_client, worker_client):
        for bad in ("nan", "inf", "-inf"):
            assert client.get("/public/lessons/water", params={"sunlight": bad}).status_code == 400, bad
        assert client.get("/public/lessons/water", params={"sunlight": "warm"}).status_code == 422
    assert worker_calls == []


def test_the_hosted_process_limits_water_requests_per_client_before_reading_the_dataset(tmp_path, monkeypatch, worker_calls):
    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 3)  # read when the app starts, so patch before building it
    with TestClient(hosted.create_app()) as client:
        codes = [client.get("/public/lessons/water", params={"sunlight": s}).status_code for s in (0, 2, 4)]
        assert codes == [200, 200, 200]
        # The allowance is spent. A request over it must be refused without touching the dataset at all: with
        # the dataset unusable and counting every read, the answer is still 429, not 503, and no read happens.
        reads = []

        def unusable(planet="earth"):
            reads.append(1)
            return lesson_water.WaterLesson(tmp_path / "absent.json")

        monkeypatch.setattr(lesson_water, "shared", unusable)
        assert client.get("/public/lessons/water").status_code == 429
        assert reads == []
        # Another client address has its own allowance, and then meets the (now unusable) dataset.
        assert client.get("/public/lessons/water", headers={"x-forwarded-for": "1.2.3.4, 9.9.9.9"}).status_code == 503
        assert reads == [1]
    assert worker_calls == []


def test_an_unusable_dataset_is_a_503_from_both_entry_points_and_never_a_crash(hosted_client, worker_client, monkeypatch, tmp_path, worker_calls):
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    monkeypatch.setattr(lesson_water, "shared", lambda planet="earth": lesson_water.WaterLesson(bad))
    for client in (hosted_client, worker_client):
        reply = client.get("/public/lessons/water")
        assert reply.status_code == 503
        assert reply.json()["detail"] == lesson_water.UNAVAILABLE_MESSAGE  # no file path reaches an anonymous client
    assert worker_calls == []


def test_repeated_and_interleaved_requests_return_the_stops_own_numbers(hosted_client, worker_client):
    order = [4, -4, 0, 4, 2, -2, 0, -4, 4]
    seen = {}
    for stop in order:
        for client in (hosted_client, worker_client):
            body = client.get("/public/lessons/water", params={"sunlight": stop}).json()
            assert body["sunlight"] == stop
            ocean = next(r for r in body["reservoirs"] if r["key"] == "ocean")
            assert seen.setdefault(stop, ocean["residence_years"]) == ocean["residence_years"]
    assert seen[4] < seen[0] < seen[-4]


def test_the_hosted_limit_is_the_documented_sixty_per_ten_seconds():
    assert (hosted._LESSON_REQUESTS, hosted._LESSON_WINDOW_S) == (60, 10.0)


def test_serving_never_changes_the_cached_answers(hosted_client, worker_client):
    """The responses are shared by every request, so a handler that annotated or rounded one in place would change
    all later answers (and the other entry point's). Request every stop several times through both entry points,
    then compare what each served and what is cached with the committed file's rows, untouched."""
    committed_rows = json.loads(lesson_water.DATA_PATH.read_text())["scenarios"]
    for _ in range(2):
        for stop in (4, -4, 0, 2, -2, 4):
            for client in (hosted_client, worker_client):
                reply = client.get("/public/lessons/water", params={"sunlight": stop}).json()
                expected = [committed_rows[str(stop)]["rows"][key] for key in lesson_water.RESERVOIR_IDS]
                assert reply["reservoirs"] == expected, stop
    cached = lesson_water.shared()._responses
    assert sorted(cached) == sorted(lesson_params.WATER_SUNLIGHT_STOPS)
    fresh = lesson_water.load()
    for stop, answer in cached.items():
        assert answer == lesson_water.WaterLesson._build(fresh, stop), stop


def test_a_water_request_in_a_fresh_hosted_process_still_imports_no_simulation(tmp_path):
    """The existing import test never serves a request; a lazy import inside the water path would slip past it."""
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from app import hosted\n"
        "from app import lesson_limits\n"
        "app = hosted.create_app()\n"
        "app.state.lesson_limiter = lesson_limits.RateLimiter(60, 10.0)  # the lifespan sets it; it would also warm the worker\n"
        "client = TestClient(app)\n"
        "for sunlight in (4, 0):\n"
        "    reply = client.get('/public/lessons/water', params={'sunlight': sunlight})\n"
        "    assert reply.status_code == 200, reply.text\n"
        "reply = client.get('/public/lessons/water/map')\n"
        "assert reply.status_code == 200, reply.text\n"
        "assert client.get('/public/lessons/ice-sea').status_code == 200\n"
        "banned = {'app.main', 'numpy', 'scipy', 'app.lesson_routes', 'app.lesson_store', 'app.plates', 'app.lesson_water_map'}\n"
        "found = sorted(banned & sys.modules.keys())\n"
        "assert not found, found\n"
    )
    env = {**os.environ, "MANTLE_BLOOM_CHECKPOINT_DIR": str(tmp_path)}
    result = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_both_entry_points_serve_the_same_map_and_never_wake_the_worker(hosted_client, worker_client, worker_calls):
    hosted_reply = hosted_client.get("/public/lessons/water/map")
    worker_reply = worker_client.get("/public/lessons/water/map", params={"planet": "earth"})
    assert hosted_reply.status_code == worker_reply.status_code == 200
    assert hosted_reply.json() == worker_reply.json()
    body = hosted_reply.json()
    assert body["planet"] == "earth" and body["dataset"]["fingerprint"] == lesson_water.load()["fingerprints"]["content"]
    assert body["map"] == lesson_water.load()["map"]
    assert hosted_reply.headers["cache-control"] == worker_reply.headers["cache-control"] == "public, max-age=3600"
    assert worker_calls == []


def test_both_entry_points_refuse_an_unknown_planet_on_both_routes(hosted_client, worker_client, worker_calls):
    for client in (hosted_client, worker_client):
        for path in ("/public/lessons/water", "/public/lessons/water/map"):
            assert client.get(path, params={"planet": "mars"}).status_code == 400, path
            assert client.get(path, params={"planet": "earth"}).status_code == 200, path
        assert client.get("/public/lessons/water", params={"planet": "earth", "sunlight": 4}).json()["planet"] == "earth"
    assert worker_calls == []


def test_serving_the_map_never_changes_the_cached_answer(hosted_client, worker_client):
    committed_map = json.loads(lesson_water.DATA_PATH.read_text())["map"]
    for _ in range(3):
        for client in (hosted_client, worker_client):
            assert client.get("/public/lessons/water/map").json()["map"] == committed_map
    assert lesson_water.shared()._map_response["map"] == committed_map
    assert lesson_water.shared().map_response() is lesson_water.shared().map_response(), "built once"


def test_the_hosted_process_counts_a_map_request_against_the_limit_before_reading_the_file(tmp_path, monkeypatch, worker_calls):
    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    with TestClient(hosted.create_app()) as client:
        assert [client.get("/public/lessons/water/map").status_code for _ in range(2)] == [200, 200]
        reads = []

        def unusable(planet="earth"):
            reads.append(1)
            return lesson_water.WaterLesson(tmp_path / "absent.json")

        monkeypatch.setattr(lesson_water, "shared", unusable)
        assert client.get("/public/lessons/water/map").status_code == 429 and reads == []
        assert client.get("/public/lessons/water/map", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 503
        assert client.get("/public/lessons/water/map", params={"planet": "mars"}, headers={"x-forwarded-for": "5.6.7.8"}).status_code == 400
        assert reads == [1], "a bad planet is refused before the dataset is read"
    assert worker_calls == []


def test_the_made_up_planet_is_served_by_both_entry_points_from_its_own_file(hosted_client, worker_client, worker_calls):
    expected = lesson_water.load(lesson_water.planet_path("made_up"), "made_up")
    ocean = expected["scenarios"]["4"]["rows"]["ocean"]
    for client in (hosted_client, worker_client):
        numbers = client.get("/public/lessons/water", params={"planet": "made_up", "sunlight": 4}).json()
        grid = client.get("/public/lessons/water/map", params={"planet": "made_up"}).json()
        assert numbers["planet"] == grid["planet"] == "made_up"
        assert numbers["dataset"]["fingerprint"] == grid["dataset"]["fingerprint"] == expected["fingerprints"]["content"]
        assert numbers["reservoirs"][1]["stock_m3"] == ocean["stock_m3"]
        assert grid["map"] == expected["map"]
        earth = client.get("/public/lessons/water", params={"sunlight": 4}).json()
        assert earth["planet"] == "earth" and earth["dataset"]["fingerprint"] != numbers["dataset"]["fingerprint"]
    assert worker_calls == []


# --- the rain-shadow lesson ------------------------------------------------------------------------------


def test_hosted_process_validates_and_limits_the_rain_route_before_the_worker(tmp_path, monkeypatch):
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


def test_hosted_process_validates_and_limits_the_sandbox_route_before_the_worker(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.query)
        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    terrain = RIDGE_TERRAIN
    with TestClient(hosted.create_app()) as client:
        assert client.get("/public/lessons/rain-shadow/sandbox", params={"terrain": "12"}).status_code == 400
        assert forwarded == []
        codes = [client.get("/public/lessons/rain-shadow/sandbox", params={"terrain": terrain, "wind_from": w}).status_code for w in (0, 90, 180)]
        assert codes == [200, 200, 429] and len(forwarded) == 2


# --- the river lesson ------------------------------------------------------------------------------------


@pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")
def test_hosted_process_validates_and_limits_the_river_route_before_the_worker(tmp_path, monkeypatch):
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


# --- the floating crust lesson ---------------------------------------------------------------------------


def test_hosted_route_limits_before_forwarding(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    calls = []

    async def forward(self, request, activity=True):
        calls.append(request.url.path)
        return Response(status_code=200)

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 1)
    with TestClient(hosted.create_app()) as client:
        assert client.get(FLOATING_CRUST_ROUTE).status_code == 200
        assert client.get(FLOATING_CRUST_ROUTE).status_code == 429
    assert calls == [FLOATING_CRUST_ROUTE]


# --- the melting lesson ----------------------------------------------------------------------------------


@pytest.fixture
def fresh_cache():
    lesson_melting.shared.cache_clear()
    yield
    lesson_melting.shared.cache_clear()


@pytest.fixture
def hosted_app(tmp_path, monkeypatch):
    """A function that builds the hosted app over a throwaway volume. The volume is set only then: set any earlier,
    the local app's per-process world store would pick it up and keep it for later tests."""

    def build():
        checkpoint_fixture(tmp_path, monkeypatch)
        return hosted.create_app()

    return build


@pytest.mark.usefixtures("fresh_cache")
def test_both_entry_points_answer_the_committed_dataset(hosted_app):
    for build in (lambda: main.app, hosted_app):
        with TestClient(build()) as client:
            response = client.get(MELTING_ROUTE)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "public, max-age=3600"
            assert response.json() == lesson_melting.load()
            assert len(response.content) <= lesson_melting.MAX_BYTES


@pytest.mark.usefixtures("fresh_cache")
def test_the_limit_applies_before_the_file_is_read(hosted_app, monkeypatch):
    def unreachable():
        raise AssertionError("read the file")

    app = hosted_app()
    with TestClient(app) as client:
        app.state.lesson_limiter.allow = lambda key: False
        monkeypatch.setattr(lesson_melting, "load", unreachable)
        assert client.get(MELTING_ROUTE).status_code == 429


@pytest.mark.usefixtures("fresh_cache")
def test_a_missing_file_answers_503_for_this_route_only(hosted_app, monkeypatch, tmp_path):
    monkeypatch.setattr(lesson_melting.load, "__defaults__", (tmp_path / "absent.json",))
    for build in (lambda: main.app, hosted_app):
        with TestClient(build()) as client:
            assert client.get(MELTING_ROUTE).status_code == 503
            assert client.get("/public/lessons/water").status_code == 200


@pytest.mark.usefixtures("fresh_cache")
def test_a_fresh_hosted_process_answers_without_numpy(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from app import hosted\n"
        "with TestClient(hosted.create_app()) as client:\n"
        f"    assert client.get('{MELTING_ROUTE}').status_code == 200\n"
        "assert 'numpy' not in sys.modules, 'numpy was imported'\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=True)


# --- the ice and sea level lesson (#1436) ---

ICE_SEA_PATH = "/public/lessons/ice-sea"


@pytest.fixture(params=["local", "hosted"])
def ice_sea_client(request, tmp_path, monkeypatch):
    clear = lesson_ice_sea.shared.cache_clear
    clear()
    app = main.app
    if request.param == "hosted":
        checkpoint_fixture(tmp_path, monkeypatch)
        app = hosted.create_app()
    with TestClient(app) as session:
        yield session
    clear()


def test_pair_has_only_recorded_stops(ice_sea_client):
    response = ice_sea_client.get(ICE_SEA_PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=3600"
    assert len(response.content) <= lesson_ice_sea.MAX_BYTES
    assert response.json()["map_change_m"] == lesson_ice_sea.CHANGE_M
    runs = response.json()["runs"]
    assert set(runs) == {"400", "800"}
    for ppm, run in runs.items():
        assert [row["year"] for row in run["points"]] == list(range(0, 1001, 100))
        assert all(row["map"] for row in run["points"])
        assert run["points"][-1]["level_m"] == lesson_ice_sea.load()["pairs"]["100"][ppm]["points"][-1]["level_m"]


def test_validate_and_limit_before_loading(ice_sea_client, monkeypatch):
    monkeypatch.setattr(lesson_ice_sea, "shared", lambda: pytest.fail("read dataset"))
    monkeypatch.setattr(lesson_limits.RateLimiter, "allow", lambda self, key: False)
    assert ice_sea_client.get(ICE_SEA_PATH + "?ppm=200").status_code == 400
    assert ice_sea_client.get(ICE_SEA_PATH + "?year=50").status_code == 400
    assert ice_sea_client.get(ICE_SEA_PATH).status_code == 429


def test_bad_dataset_can_be_retried(ice_sea_client, tmp_path, monkeypatch):
    bad = tmp_path / "secret.json"
    bad.write_text('{"pairs": []}')
    with monkeypatch.context() as patch:
        patch.setattr(lesson_ice_sea, "DATA_PATH", bad)
        result = ice_sea_client.get(ICE_SEA_PATH)
        assert result.status_code == 503 and "secret" not in result.text
    assert ice_sea_client.get(ICE_SEA_PATH).status_code == 200


def test_hosted_watershed_validates_before_waking_worker_and_rate_limits(tmp_path, monkeypatch, worker_calls):
    checkpoint_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 2)
    with TestClient(hosted.create_app()) as client:
        for bad in ("nan", "inf", "-inf"):
            assert client.get("/public/lessons/watershed/basin", params={"east": bad, "north": 500}).status_code == 400
        assert client.get("/public/lessons/watershed/basin", params={"east": "bad", "north": 500}).status_code == 422
        assert worker_calls == []
        assert client.get("/public/lessons/watershed").status_code == 200
        assert client.get("/public/lessons/watershed/basin", params={"east": 65, "north": 355}).status_code == 200
        assert client.get("/public/lessons/watershed").status_code == 429
