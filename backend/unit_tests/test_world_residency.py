"""Exercise slot reservations, durable eviction and request teardown (#1024)."""

import asyncio
import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app import checkpoint, globe_mesh, main, persistence
from app.world import World
from app.world_registry import WorldRegistry


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    registry = WorldRegistry(2)
    monkeypatch.setattr(main, "_registry", registry)
    monkeypatch.setattr(main, "_checkpoint_root", checkpoint.CheckpointStore(tmp_path))
    monkeypatch.setattr(main, "_hosted_worker", False)
    sessions = [main._wire_session(registry.create(name, enforce_limit=False)) for name in "ABC"]
    yield sessions
    for session in registry.list():
        session.runner.close()


@pytest.fixture
def client():
    return TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 51000))


def _path(session, action="summary"):
    return f"/worlds/{session.world_id}/{action}"


def _load(client, session, seed):
    data = persistence.save_world_bytes(World(seed=seed, elapsed_years=seed * 100))
    return client.post(_path(session, "load"), content=data)


@pytest.mark.parametrize("hosted", [False, True])
def test_lru_preserves_committed_revision_and_releases_arrays(catalog, client, monkeypatch, hosted):
    monkeypatch.setattr(main, "_hosted_worker", hosted)
    a, b, c = catalog
    assert _load(client, a, 1).status_code == 200
    before = _load(client, b, 2).json()
    ref = weakref.ref(b.world)
    key = id(b.world)
    monkeypatch.setitem(globe_mesh._mesh_cache, key, ((), None))
    stamp = a.updated_at
    assert client.get(_path(a)).status_code == 200
    assert a.updated_at == stamp
    assert _load(client, c, 3).status_code == 200
    assert b.world is None and a.world is not None
    assert key not in globe_mesh._mesh_cache
    gc.collect()
    assert ref() is None
    assert client.get(_path(b)).json() == before
    assert a.world is None and c.world is not None


def _fail(*_args, **_kwargs):
    raise OSError("volume unavailable")


@pytest.mark.parametrize("failure", ["save_world", "save_hosted_summary", "status", "partial", "no_store"])
def test_unsafe_resident_is_retained(catalog, client, monkeypatch, failure):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    world = b.world
    if failure == "no_store":
        b.checkpoint_store = None
    elif failure == "partial":
        world.elapsed_years += 1
        main._world_changed(b, completed=False)
    elif failure == "status":
        monkeypatch.setattr(b.checkpoint_store, "save_status", _fail)
        assert client.post(_path(b, "run"), json={"running": False}).status_code == 500
    else:
        monkeypatch.setattr(b.checkpoint_store, failure, _fail)
        b.checkpoint_dirty = True
    with a.lock:
        assert _load(client, c, 3).status_code == 503
        assert b.world is world and c.world is None
    if failure == "partial":
        assert b.checkpoint_store.load()[0].elapsed_years == 200


def test_competing_misses_coalesce_and_delete_cannot_detach_loader(catalog, client, monkeypatch):
    a, b, c = catalog
    for seed, session in enumerate(catalog):
        _load(client, session, seed)
    assert a.world is None
    entered, release = threading.Event(), threading.Event()
    calls = []
    load = a.checkpoint_store.load

    def blocked():
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return load()

    monkeypatch.setattr(a.checkpoint_store, "load", blocked)
    with ThreadPoolExecutor(2) as pool, c.lock:
        first = pool.submit(client.get, _path(a))
        try:
            assert entered.wait(5)
            second = pool.submit(client.get, _path(a))
            assert client.delete(f"/worlds/{a.world_id}").status_code == 409
            assert client.get(_path(b)).status_code == 503
        finally:
            release.set()
        assert first.result().json() == second.result().json()
        assert calls == [True]


def test_play_and_manual_work_refuse_admission_before_stream(catalog, client, monkeypatch):
    a, b, c = catalog
    for seed, session in enumerate(catalog):
        _load(client, session, seed)
    monkeypatch.setattr(b.runner, "_ensure_thread", lambda: None)
    assert client.post(_path(b, "run"), json={"running": True}).status_code == 200
    assert c.begin_operation()
    try:
        response = client.post(_path(a, "step"), json={"years": 1})
        assert response.status_code == 503 and "busy" in response.json()["detail"]
        assert not a.operation_busy() and a.world is None
        assert b.runner.status().running and c.world is not None
        assert client.post(_path(a, "generate_debug"), json={"scenario": "invalid"}).status_code == 400
        assert client.post(_path(a, "run"), json={"running": False}).status_code == 200
    finally:
        c.end_operation()
    assert client.get(_path(a)).status_code == 200


def test_unstarted_stream_disconnect_releases_operation_and_slot(catalog, client):
    a, b, c = catalog
    _load(client, b, 2)

    async def disconnect(scope, receive, send):
        main._reserve_stream(a, replace=True)
        assert a.operation_busy()
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(main._WorldRequest(disconnect)({"type": "http"}, None, None))
    assert not a.operation_busy()
    assert _load(client, c, 3).status_code == 200
    assert b.world is not None


def test_replacement_is_pinned_through_decode(catalog, client, monkeypatch):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    entered, release = threading.Event(), threading.Event()
    decode = main._load_uploaded_world

    def blocked(path):
        entered.set()
        assert release.wait(5)
        return decode(path)

    monkeypatch.setattr(main, "_load_uploaded_world", blocked)
    with ThreadPoolExecutor(1) as pool, b.lock:
        replacement = pool.submit(_load, client, a, 4)
        try:
            assert entered.wait(5)
            assert _load(client, c, 3).status_code == 503
        finally:
            release.set()
        assert replacement.result().json()["seed"] == 4


def test_rejected_import_does_not_publish_or_leak_capacity(catalog, client):
    a, b, c = catalog
    for session in (b, c):
        main._registry.remove(session.world_id)
    _load(client, a, 1)
    data = persistence.save_world_bytes(World(seed=2))
    assert client.post("/worlds/import?name=A", content=data).status_code == 409
    assert client.post("/worlds/import", content=data[:10]).status_code == 400
    assert main._registry.list() == [a]
    assert client.post("/worlds/import?name=B", content=data).status_code == 201
    assert a.world is not None


def test_transient_read_can_retry_without_a_restart(catalog, client, monkeypatch):
    a, b, c = catalog
    for seed, session in enumerate(catalog):
        _load(client, session, seed)
    with monkeypatch.context() as patch:
        patch.setattr(a.checkpoint_store, "load", _fail)
        assert client.get(_path(a)).status_code == 503
    assert a.deferred_summary and a.checkpoint_store.world_path.exists()
    assert client.get(_path(b)).status_code == 200
    assert client.get(_path(a)).json()["seed"] == 0
    assert a.load_error is None


def test_pin_spans_lookup_until_play_has_published_status(catalog, client, monkeypatch):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(a.runner, "_ensure_thread", lambda: None)
    set_status = a.runner.set_status

    def blocked(status):
        entered.set()
        assert release.wait(5)
        set_status(status)

    monkeypatch.setattr(a.runner, "set_status", blocked)
    with ThreadPoolExecutor(1) as pool, b.lock:
        play = pool.submit(client.post, _path(a, "run"), json={"running": True})
        try:
            assert entered.wait(5)
            assert _load(client, c, 3).status_code == 503
            assert client.delete(f"/worlds/{a.world_id}").status_code == 409
        finally:
            release.set()
        assert play.result().json()["running"] is True


def test_idle_dirty_world_is_flushed_before_eviction(catalog, client):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    a.world.elapsed_years = 350
    a.feed.publish(a.world)
    a.checkpoint_dirty = True
    _load(client, c, 3)
    assert a.world is None and not a.checkpoint_dirty
    assert client.get(_path(a)).json()["elapsed_years"] == 350


def test_no_checkpoint_storage_cannot_discard_residents(catalog, client):
    a, b, c = catalog
    for session in catalog:
        session.checkpoint_store = None
    assert _load(client, a, 1).status_code == 200
    assert _load(client, b, 2).status_code == 200
    assert _load(client, c, 3).status_code == 503
    assert [a.world.seed, b.world.seed] == [1, 2]


def test_queued_animation_keeps_slot_after_request_cleanup(catalog, client):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    with b.lock:
        assert a.begin_animation_operation(object()) is None
        try:
            assert _load(client, c, 3).status_code == 503
        finally:
            a.finish_animation_operation(lambda: None)
