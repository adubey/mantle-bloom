"""Exercise slot reservations, durable eviction and request teardown (#1024)."""

import asyncio
import gc
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import checkpoint, globe_mesh, main, persistence
from app.world import World
from app.world_registry import WorldRegistry


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    registry = WorldRegistry(2)
    monkeypatch.setattr(main, "_registry", registry)
    monkeypatch.setattr(main, "_checkpoint_error", None)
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


def test_full_budget_rejects_warm_invalid_inspector_and_animation_without_eviction(catalog, client):
    a, b, c = catalog
    for seed, session in enumerate(catalog):
        _load(client, session, seed)
    a.is_public = True
    assert main._worker_warm(a.world_id) == {"warmed": False}
    assert client.get(_path(a, "cross-section?plane_angle_deg=999")).status_code == 400
    assert client.get(_path(a, "plate_at?lat_deg=nan&lon_deg=0")).status_code == 400
    params = {"view": "temperature", "step_years": 100, "num_frames": 2}
    assert client.post(_path(a, "animate"), json=params).status_code == 409
    assert a.world is None
    with b.lock, c.lock:
        params["view"] = "plates"
        assert client.post(_path(a, "animate"), json=params).status_code == 503
        assert not a.operation_busy() and a.get_animation_job() is None
    assert b.world is not None and c.world is not None


def test_rollback_keeps_slot_until_fallback_load_finishes(catalog, client, monkeypatch):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    held = a.world
    monkeypatch.setattr(a.checkpoint_store, "load_hosted_summary", lambda: None)

    def fallback(session, *, restore_run_status):
        assert not restore_run_status and session.world is held
        assert _load(client, c, 3).status_code == 503
        return True

    with a.lock, b.lock:
        main._checkpoint_service.rollback_hosted_world(a, fallback)


@pytest.mark.parametrize("route", ["plate_at?lat_deg=0&lon_deg=0", "rivers"])
def test_inspector_protects_its_world_until_return(catalog, client, monkeypatch, route):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    entered, release = threading.Event(), threading.Event()

    def inspect(*_args):
        entered.set()
        assert release.wait(5)
        return None if route == "rivers" else 7

    # Point queries hold the session lock (#1409). The river list still
    # relies on its request pin to prevent eviction and deletion (#1024).
    if route == "rivers":
        monkeypatch.setattr(main.hydrology, "display_cache", inspect)
    else:
        monkeypatch.setattr(main.plates, "nearest_plate_id", inspect)
    with ThreadPoolExecutor(1) as pool, b.lock:
        read = pool.submit(client.get, _path(a, route))
        try:
            assert entered.wait(5)
            assert _load(client, c, 3).status_code == 503
            assert client.delete(f"/worlds/{a.world_id}").status_code == 409
        finally:
            release.set()
        result = read.result().json()
        if route == "rivers":
            assert result["rivers"] == []
        else:
            assert result == {"plate_id": 7}


@pytest.mark.parametrize("stale", ["generation", "revision"])
def test_stale_disk_summary_never_permits_eviction(catalog, client, stale):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    store = a.checkpoint_store
    if stale == "generation":
        store.save_world(a.world)
    else:
        store.save_hosted_summary({**store.load_hosted_summary(), "revision": "01234567-9"})
    with b.lock:
        assert _load(client, c, 3).status_code == 503
    assert a.world is not None


def test_reader_waits_for_its_own_eviction_and_reservations_stay_bounded(catalog, client, monkeypatch):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    a.checkpoint_dirty = True
    entered, release, waiting = threading.Event(), threading.Event(), threading.Event()
    registry = main._registry
    save = a.checkpoint_store.save_world
    wait = registry._eviction_done.wait

    def blocked(world):
        entered.set()
        assert release.wait(5)
        save(world)

    def observe(*args, **kwargs):
        waiting.set()
        return wait(*args, **kwargs)

    monkeypatch.setattr(a.checkpoint_store, "save_world", blocked)
    monkeypatch.setattr(registry._eviction_done, "wait", observe)
    with ThreadPoolExecutor(2) as pool:
        incoming = pool.submit(_load, client, c, 3)
        try:
            assert entered.wait(5)
            read = pool.submit(client.get, _path(a, "rivers"))
            assert waiting.wait(2)
            occupied = {s.world_id for s in catalog if s.world is not None} | registry._pins.keys()
            assert len(occupied) == registry.max_worlds
        finally:
            release.set()
        assert incoming.result().status_code == read.result().status_code == 200
    assert sum(s.world is not None for s in catalog) == 2


def test_background_animation_owns_pin_after_disconnect(catalog, client, monkeypatch):
    from unit_tests.test_main import _post_streaming_then_disconnect

    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    release = threading.Event()
    started = []

    def recording(session, _req, _rotation, job):
        started.append(threading.current_thread())
        job.publish_progress('{"frame": 1}\n', frame=1, elapsed_years=100, seconds_per_step=None)
        release.wait(5)
        session.finish_animation_operation(job.finish_empty)

    monkeypatch.setattr(main, "_run_animation_worker", recording)
    try:
        assert _post_streaming_then_disconnect(_path(a, "animate"), {"step_years": 10, "num_frames": 2}, 1) == 1
        assert main._registry._pins == {a.world_id: 1}
        with b.lock:
            assert _load(client, c, 3).status_code == 503
    finally:
        release.set()
        for worker in started:
            worker.join(5)
    assert not main._registry._pins


@pytest.mark.parametrize("hosted", [False, True])
def test_failed_disconnect_drain_preserves_last_whole_step(catalog, client, monkeypatch, hosted):
    from unit_tests.test_main import _post_streaming_then_disconnect, _wait_until

    a = catalog[0]
    monkeypatch.setattr(main, "_hosted_worker", hosted)
    _load(client, a, 1)

    def fail(world, _years):
        yield "progress", 0.5, "partial"
        world.elapsed_years = 999
        raise RuntimeError("interrupted")

    monkeypatch.setattr(main, "step_world_progress", fail)
    assert _post_streaming_then_disconnect(_path(a, "step"), {"years": 10}, 1) == 1
    assert _wait_until(lambda: not a.operation_busy())
    assert a.checkpoint_store.load()[0].elapsed_years == 100
    assert a.world is None if hosted else a.incomplete


def test_missing_summary_and_transient_rollback_can_retry(catalog, client, monkeypatch):
    a = catalog[0]
    _load(client, a, 1)
    with monkeypatch.context() as patch:
        patch.setattr(a.checkpoint_store, "load_hosted_summary", lambda: None)
        patch.setattr(a.checkpoint_store, "load", _fail)
        with a.lock:
            main._rollback_hosted_world(a)
        assert a.world is None
        assert _load(client, a, 2).status_code == 503
    assert client.get(_path(a)).json()["seed"] == 1


def test_transient_stat_error_never_clears_a_deferred_world(catalog, client, monkeypatch):
    from pathlib import Path

    a = catalog[0]
    for seed, session in enumerate(catalog):
        _load(client, session, seed)
    revision = a.feed.revision()
    stat = Path.stat

    def unavailable(path, *args, **kwargs):
        if path == a.checkpoint_store.world_path:
            raise OSError("volume busy")
        return stat(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "stat", unavailable)
        assert client.get(_path(a)).status_code == 503
        assert a.feed.revision() == revision and a.deferred_summary
    assert client.get(_path(a)).json()["revision"] == revision


def test_local_recording_persists_the_new_frame_revision(catalog, client):
    a = catalog[0]
    before = _load(client, a, 1).json()
    with a.lock:
        a.world.elapsed_years += 50
        main._record_frame_checkpoint_locked(a, a.world, {}, 2)
        revision = a.feed.revision()
        assert revision != before["revision"]
        assert main._evict_locked(a)
    after = client.get(_path(a)).json()
    assert after["revision"] == revision and after["elapsed_years"] == 150


def test_detached_render_drops_world_before_waiting_for_permit(catalog, client, monkeypatch):
    a, b, c = catalog
    _load(client, a, 1)
    _load(client, b, 2)
    ref = weakref.ref(a.world)
    renderer = main.render_image.map_renderer
    monkeypatch.setattr(renderer, "prepare", lambda *_args: "snapshot")

    def render(*_args):
        with b.lock:
            assert _load(client, c, 3).status_code == 200
        gc.collect()
        assert ref() is None
        return b"png", None

    monkeypatch.setattr(renderer, "render", render)
    assert client.get(_path(a, "render?view=plates")).status_code == 200


def test_cancelled_upload_drops_spool_and_does_not_commit(catalog, client, tmp_path, monkeypatch):
    a = catalog[0]
    _load(client, a, 1)
    path = tmp_path / "spool"
    started, release = threading.Event(), threading.Event()

    def blocked(_path):
        started.set()
        release.wait(5)
        return None, World(seed=99)

    monkeypatch.setattr(main, "_load_uploaded_world", blocked)

    async def cancel():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(1))
        path.touch()
        task = asyncio.create_task(main._install_upload(path, a))
        while not started.is_set():
            await asyncio.sleep(0.001)
        queued_path = tmp_path / "queued"
        queued_path.touch()
        queued = asyncio.create_task(main._install_upload(queued_path, a))
        await asyncio.sleep(0)
        for future in (queued, task):
            future.cancel()
            with pytest.raises(asyncio.CancelledError):
                await future
        release.set()
        assert not path.exists() and not queued_path.exists()

    asyncio.run(cancel())
    assert a.world.seed == 1 and not main._registry._pins


def test_import_install_failure_releases_record_and_slot(catalog, client, monkeypatch):
    for session in catalog:
        main._registry.remove(session.world_id)
    data = persistence.save_world_bytes(World(seed=1))
    with monkeypatch.context() as patch:
        patch.setattr(main, "_controls_state", _fail)
        with pytest.raises(OSError):
            client.post("/worlds/import", content=data)
    assert not main._registry.list() and not main._registry._pins
    assert client.post("/worlds/import", content=data).status_code == 201


def test_duplicate_import_check_is_serialized_with_creation(catalog, client, monkeypatch):
    for session in catalog:
        main._registry.remove(session.world_id)
    data = persistence.save_world_bytes(World(seed=2))
    barrier = threading.Barrier(2)
    load = main._load_uploaded_world

    def overlap(*args, **kwargs):
        decoded = load(*args, **kwargs)
        barrier.wait(timeout=5)
        return decoded

    monkeypatch.setattr(main, "_load_uploaded_world", overlap)
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(client.post, "/worlds/import?name=Same", content=data) for _ in range(2)]
        assert sorted(job.result().status_code for job in jobs) == [201, 409]
    assert len(main._registry) == 1


def test_recording_stopped_before_first_frame_allows_later_saves(catalog, client, monkeypatch):
    from unit_tests.test_main import _tessellated_animate_body, _wait_until

    a = catalog[0]
    _load(client, a, 1)
    monkeypatch.setattr(main, "_client_frame_snapshot", lambda *_args: b"frame")
    with ThreadPoolExecutor(1) as pool:
        recording = pool.submit(client.post, _path(a, "animate"), json=_tessellated_animate_body(num_frames=1))
        try:
            assert _wait_until(lambda: client.get(_path(a, "animate/frames/0")).status_code == 200)
        finally:
            client.post(_path(a, "animate/stop"))
        assert "stopped before the first frame" in recording.result().text

    def advance(world, years):
        world.elapsed_years += years
        yield "progress", 1.0, "Complete"

    monkeypatch.setattr(main, "step_world_progress", advance)
    assert '"done"' in client.post(_path(a, "step"), json={"years": 40}).text
    assert a.checkpoint_store.load()[0].elapsed_years == 140
    with a.lock:
        assert main._evict_locked(a)


def _saved_catalog(catalog, monkeypatch, running):
    root = main._checkpoint_root
    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(root.directory))
    monkeypatch.setattr(main.run_control.WorldRunner, "_ensure_thread", lambda self: None)
    root.save_index([session.record() for session in catalog])
    for seed, session in enumerate(catalog):
        store = session.checkpoint_store
        store.save_world(World(seed=seed))
        store.save_status(checkpoint.RunStatus(session.name in running, 10 + seed))


def test_backfill_precedes_full_play_and_excess_runs_stay_stopped(catalog, monkeypatch, client):
    _saved_catalog(catalog, monkeypatch, "ABC")
    a, b, c = catalog
    a.checkpoint_store.save_hosted_summary({
        "revision": "12345678-5", "seed": 0, "elapsed_years": 0, "climate_availability": "off",
    })
    a.checkpoint_store.save_world(World(seed=9))
    main._restore_checkpoint()
    assert [s.runner.status().running for s in catalog] == [False, True, True]
    assert a.deferred_summary["seed"] == 9 and a.world is None
    assert a.checkpoint_store.load_status() == checkpoint.RunStatus(False, 10)
    assert client.get(_path(a)).status_code == 503
    assert client.post(_path(b, "run"), json={"running": False}).status_code == 200
    assert client.get(_path(a)).json()["seed"] == 9
    assert c.runner.status().running and c.world is not None


def test_corrupt_newest_play_does_not_consume_a_slot(catalog, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "ABC")
    a, b, c = catalog
    c.checkpoint_store.world_path.write_bytes(b"broken")
    main._restore_checkpoint()
    assert c.load_error and not c.checkpoint_store.load_status().running
    assert all(s.runner.status().running and s.world is not None for s in (a, b))


def test_large_summary_upgrade_keeps_health_live_and_excludes_traffic(catalog, client, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "")
    entered, release = threading.Event(), threading.Event()
    load = persistence.load_world_file
    peaks = []

    def blocked(file):
        entered.set()
        assert release.wait(5)
        peaks.append(sum(s.world is not None for s in catalog) + 1)
        return load(file)

    monkeypatch.setattr(persistence, "load_world_file", blocked)
    thread = main._restore_checkpoint(background=True)
    try:
        assert entered.wait(5)
        assert client.get("/healthz").status_code == 200
        assert not main._worker_idle()["idle"]
        assert client.get("/worlds").status_code == 503
    finally:
        release.set()
        thread.join(5)
    assert not thread.is_alive()
    assert peaks == [1, 1, 1]
    assert all(row["summary"] for row in client.get("/worlds").json()["worlds"])
    assert not any(session.world for session in catalog)


def test_failed_background_upgrade_blocks_partial_catalog(catalog, client, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "")
    monkeypatch.setattr(main, "_hosted_worker", True)

    def fail(sessions):
        raise RuntimeError("recovery interrupted")

    monkeypatch.setattr(main, "_recover_worlds", fail)
    thread = main._restore_checkpoint(background=True)
    thread.join(5)
    assert not thread.is_alive()
    assert client.get("/healthz").status_code == 503
    assert client.get("/worlds").status_code == 503
    assert not main._worker_idle()["idle"]


def test_backfill_retries_unsaved_summary_before_sleep(catalog, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "")
    a = catalog[0]
    with monkeypatch.context() as fault:
        fault.setattr(a.checkpoint_store, "save_hosted_summary", _fail)
        main._restore_checkpoint()
        assert a.world is None and a.deferred_summary and a.checkpoint_dirty
        assert not main._worker_idle()["idle"]
    assert main._worker_idle()["idle"]
    assert not a.checkpoint_dirty and a.world is None
    assert a.checkpoint_store.load_hosted_summary() == a.deferred_summary


def test_excess_play_retries_failed_pause_before_sleep(catalog, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "ABC")
    a, b, c = catalog
    with monkeypatch.context() as fault:
        fault.setattr(a.checkpoint_store, "save_status", _fail)
        main._restore_checkpoint()
        assert b.runner.status().running and c.runner.status().running
        assert not a.runner.status().running and not a.runner.can_sleep()
        assert a.checkpoint_store.load_status().running
    for session in (b, c):
        session.runner.set_status(checkpoint.RunStatus(False, 20))
    assert main._worker_idle()["idle"]
    assert a.checkpoint_store.load_status() == checkpoint.RunStatus(False, 10)


@pytest.mark.parametrize("failure", ["load", "summary", "runner"])
def test_failed_play_restore_stays_stopped_after_retry(catalog, client, monkeypatch, failure):
    _saved_catalog(catalog, monkeypatch, "BC")
    a, b, c = catalog
    with monkeypatch.context() as fault:
        if failure == "load":
            main._restore_checkpoint()
            fault.setattr(c.checkpoint_store, "load", _fail)
        elif failure == "runner":
            fault.setattr(c.runner, "_ensure_thread", _fail)
        else:
            summary = main._summary

            def fail_one(session, world):
                if session is c:
                    raise MemoryError
                return summary(session, world)

            fault.setattr(main, "_summary", fail_one)
        main._restore_checkpoint()
        assert b.runner.status().running
        assert c.load_error and c.retry_load and c.world is None
        assert c.checkpoint_store.load_status() == checkpoint.RunStatus(False, 12)
    assert client.get(_path(c)).status_code == 200
    assert not c.runner.status().running
    main._restore_checkpoint()
    assert not c.runner.status().running and b.runner.status().running


def test_status_read_retry_preserves_play_across_retirement(catalog, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "A")
    a = catalog[0]
    read = Path.read_text
    failed = False

    def fail_once(path, *args, **kwargs):
        nonlocal failed
        if path == a.checkpoint_store.status_path and not failed:
            failed = True
            _fail()
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", fail_once)
    main._restore_checkpoint()
    assert failed and a.runner.status() == checkpoint.RunStatus(True, 10)
    assert not main._worker_idle()["idle"]
    a.runner.set_status(checkpoint.RunStatus(False, 10))
    assert main._worker_idle()["idle"]
    main._restore_checkpoint()
    assert a.runner.status() == checkpoint.RunStatus(False, 10)


@pytest.mark.parametrize("route", ["public_list", "public_world", "owner"])
def test_public_backfill_retries_without_a_restart(catalog, client, monkeypatch, route):
    a, b, c = catalog
    a.is_public = True
    b.is_public = False
    _saved_catalog(catalog, monkeypatch, "C")
    path = f"/public/worlds/{a.world_id}/world"
    with monkeypatch.context() as fault:
        for session in (a, b):
            fault.setattr(session.checkpoint_store, "load", _fail)
        main._restore_checkpoint()
        assert client.get(path).status_code == 503
        assert client.get(f"/public/worlds/{b.world_id}/world").status_code == 404
    if route == "public_list":
        assert a.world_id in {r["world_id"] for r in client.get("/public/worlds").json()["worlds"]}
    elif route == "owner":
        records = client.get("/worlds").json()["worlds"]
        assert next(r for r in records if r["world_id"] == a.world_id)["summary"]["seed"] == 0
    else:
        assert client.get(path).json()["world"]["seed"] == 0
    assert c.runner.status().running and not a.retry_load
    assert client.get(path).json()["world"]["seed"] == 0


def test_persistent_status_read_failure_aborts_before_play(catalog, monkeypatch):
    _saved_catalog(catalog, monkeypatch, "ABC")
    a, b, c = catalog
    monkeypatch.setattr(a.checkpoint_store, "load_status", _fail)
    with pytest.raises(OSError, match="volume unavailable"):
        main._restore_checkpoint()
    assert not any(s.runner.status().running for s in (a, b, c))


def test_missing_summary_poll_and_warm_never_evict(catalog, client, monkeypatch):
    a, b, c = catalog
    a.is_public = True
    _saved_catalog(catalog, monkeypatch, "")
    with monkeypatch.context() as fault:
        fault.setattr(a.checkpoint_store, "load", _fail)
        main._restore_checkpoint()
    for session in (b, c):
        assert client.get(_path(session)).status_code == 200
    assert client.get("/worlds").status_code == 200
    assert client.get("/public/worlds").status_code == 200
    assert main._worker_warm(a.world_id) == {"warmed": False}
    assert a.retry_load and a.world is None and b.world is not None and c.world is not None
    assert client.get(f"/public/worlds/{a.world_id}/world").status_code == 200
    assert a.world is not None and b.world is None


def test_empty_rollback_releases_dirty_flag_after_failed_initial_write(catalog, monkeypatch):
    a = catalog[0]
    a.world = World(seed=1)
    monkeypatch.setattr(a.checkpoint_store, "save_world", _fail)
    with a.lock:
        assert not main._checkpoint_world(a) and a.checkpoint_dirty
        main._rollback_hosted_world(a)
    assert a.world is None and not a.checkpoint_dirty
    assert main._session_can_sleep(a)


def test_render_retries_after_rollback_under_existing_lock(catalog, client, monkeypatch):
    a = catalog[0]
    a.is_public = True
    _load(client, a, 1)
    a.world = None
    a.retry_load = True
    monkeypatch.setattr(main.render_image, "render_png_base64", lambda *args: "image")
    assert main._public_router.render_uncached(a, 32, 16)["image_base64"] == "image"
    assert a.world.seed == 1


def test_long_poll_retry_loads_off_event_loop(catalog, client, monkeypatch):
    a = catalog[0]
    a.is_public = True
    _load(client, a, 1)
    load = a.checkpoint_store.load
    calls = []

    async def rollback(*args, **kwargs):
        calls.append(threading.get_ident())
        a.world = None
        a.retry_load = True

    def retry():
        calls.append(threading.get_ident())
        return load()

    monkeypatch.setattr(a.feed, "wait_past", rollback)
    monkeypatch.setattr(a.checkpoint_store, "load", retry)
    response = client.get(f"/public/worlds/{a.world_id}/world", params={"after": a.feed.revision()})
    assert response.json()["world"]["seed"] == 1
    assert len(calls) == 2 and calls[0] != calls[1]
