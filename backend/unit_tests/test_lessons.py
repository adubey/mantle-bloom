"""The lesson routes and their store (#1229)."""

import base64
import math

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_limits, lesson_params, lesson_routes, lesson_store, persistence
from app.world import generate_world

SAVE = lesson_params.LESSON_SAVE_FILES["sea-level"]


@pytest.fixture(scope="module")
def lesson_dir(tmp_path_factory):
    """A small generated world saved where the store looks for the sea-level lesson."""
    directory = tmp_path_factory.mktemp("lessons")
    world = generate_world(seed=321, num_plates=8, continental_fraction=0.5, node_density=0.3, cratons_first=False)
    (directory / SAVE).write_bytes(persistence.save_world_bytes(world, name="lesson test world"))
    return directory


def _fake_png(world, projection, view, width, height) -> bytes:
    return b"\x89PNG fake"


def _store(directory, render_png=_fake_png) -> lesson_store.LessonStore:
    return lesson_store.LessonStore(directory, render_png=render_png)


def test_levels_snap_to_the_grid_and_clamp_to_the_range():
    snap = lesson_params.snap_sea_level
    assert [snap(v) for v in (0, 4.9, 5, 14, -120, 99.4)] == [0, 0, 0, 10, -120, 100]
    assert snap(-1e9) == lesson_params.SEA_LEVEL_MIN_M
    assert snap(1e9) == lesson_params.SEA_LEVEL_MAX_M
    for bad in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError):
            snap(bad)
    assert len({snap(v / 10) for v in range(-3000, 5001)}) == 41  # all a client can ever ask for


def test_rate_limiter_counts_per_client_and_forgets_old_events():
    now = [0.0]
    limiter = lesson_limits.RateLimiter(3, 10.0, max_keys=2, clock=lambda: now[0])
    assert [limiter.allow("a") for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("b")
    now[0] = 10.0
    assert limiter.allow("a"), "the window has passed"
    limiter.allow("c")
    limiter.allow("d")
    assert len(limiter._events) == 2, "old keys are dropped, so distinct clients cannot grow memory"


def test_each_level_is_rendered_once(lesson_dir):
    calls = []

    def recording(world, *args):
        calls.append((world.sea_level_m, *args))
        return b"png"

    lesson = _store(lesson_dir, recording).sea_level()
    for level in (30, 40, 30, 40, 30):
        lesson.frame(level)
    assert calls == [(level, "eckert4", "elevation", lesson_params.SEA_LEVEL_LESSON_WIDTH,
                      lesson_params.SEA_LEVEL_LESSON_HEIGHT) for level in (30, 40)]


def test_a_store_with_no_renderer_is_a_wiring_error_not_a_missing_save(lesson_dir):
    with pytest.raises(RuntimeError, match="renderer") as raised:
        lesson_store.LessonStore(lesson_dir).sea_level()
    assert not isinstance(raised.value, lesson_store.LessonUnavailable)


@pytest.mark.parametrize("variable", [lesson_store.LESSON_DIR_ENV, "RAILWAY_VOLUME_MOUNT_PATH"])
def test_from_env_passes_the_renderer_on(tmp_path, monkeypatch, variable):
    monkeypatch.delenv(lesson_store.LESSON_DIR_ENV, raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_CHECKPOINT_DIR", raising=False)
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    monkeypatch.setenv(variable, str(tmp_path))
    store = lesson_store.LessonStore.from_env(render_png=_fake_png)
    assert store.directory is not None and store._render_png is _fake_png


def test_missing_or_damaged_save_is_unavailable_not_a_crash(tmp_path):
    for store in (_store(None), _store(tmp_path)):
        with pytest.raises(lesson_store.LessonUnavailable):
            store.sea_level()
    (tmp_path / SAVE).write_bytes(b"not a save")
    with pytest.raises(lesson_store.LessonUnavailable, match="could not be read"):
        _store(tmp_path).sea_level()


def _client(store):
    app = FastAPI()
    app.include_router(lesson_routes.create_router(store))
    return TestClient(app)


def test_route_returns_the_snapped_map_and_area(lesson_dir):
    client = _client(_store(lesson_dir))
    reply = client.get("/public/lessons/sea-level", params={"level": 104})
    assert reply.status_code == 200
    body = reply.json()
    assert body["sea_level_m"] == 100 and body["land_area_km2"] > 0
    assert base64.b64decode(body["image_base64"]) == _fake_png(None, "", "", 0, 0)
    assert "max-age" in reply.headers["cache-control"]
    assert client.get("/public/lessons/sea-level", params={"level": 1e9}).json()["sea_level_m"] == 250
    assert client.get("/public/lessons/sea-level").json()["sea_level_m"] == 0


def test_route_rejects_nonsense_and_reports_a_missing_save(lesson_dir, tmp_path):
    client = _client(_store(lesson_dir))
    assert client.get("/public/lessons/sea-level", params={"level": "nan"}).status_code == 400
    assert client.get("/public/lessons/sea-level", params={"level": "deep"}).status_code == 422
    missing = _client(_store(tmp_path)).get("/public/lessons/sea-level")
    assert missing.status_code == 503


def test_lesson_environment_variable_and_volume_default(tmp_path, monkeypatch):
    monkeypatch.delenv(lesson_store.LESSON_DIR_ENV, raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_CHECKPOINT_DIR", raising=False)
    monkeypatch.delenv("RAILWAY_VOLUME_MOUNT_PATH", raising=False)
    assert lesson_store.LessonStore.from_env().directory is None
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path))
    assert lesson_store.LessonStore.from_env().directory == tmp_path / "lessons"
    monkeypatch.setenv(lesson_store.LESSON_DIR_ENV, str(tmp_path / "elsewhere"))
    assert lesson_store.LessonStore.from_env().directory == tmp_path / "elsewhere"


def test_worker_serves_the_lesson_under_both_prefixes(lesson_dir):
    client = _client(_store(lesson_dir))
    public = client.get("/public/lessons/sea-level", params={"level": 20})
    classroom = client.get("/classroom/lessons/sea-level", params={"level": 20})
    assert public.status_code == classroom.status_code == 200
    assert public.json() == classroom.json()


def test_only_the_public_lesson_may_be_cached_by_a_shared_cache(lesson_dir):
    client = _client(_store(lesson_dir))
    assert client.get("/public/lessons/sea-level").headers["cache-control"].startswith("public")
    assert client.get("/classroom/lessons/sea-level").headers["cache-control"].startswith("private")
