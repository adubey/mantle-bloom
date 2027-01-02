"""Simulator lifecycle integration across the hosted checkpoint boundary."""

import asyncio
import json

from fastapi.testclient import TestClient

from app import checkpoint, public_view
from unit_tests.hosted_test_helpers import (
    PATH,
    REVISION,
    WORLD_ID,
    checkpoint_fixture as _checkpoint,
)


def test_stopped_checkpoint_restores_on_demand_with_the_same_revision(tmp_path, monkeypatch):
    from app import main
    from app.world import World
    from app.world_registry import WorldSession

    _, _, store = _checkpoint(tmp_path, monkeypatch)
    store.save_world(World(seed=7, elapsed_years=100_000))
    store.save_hosted_summary({"revision": REVISION, "seed": 7, "elapsed_years": 100_000, "climate_availability": "off"})
    monkeypatch.setattr(main, "_hosted_worker", True)
    session = main._wire_session(WorldSession(WORLD_ID, "Sleep test", is_public=True))
    session.checkpoint_store = store
    main._restore_checkpoint_session(session)
    assert session.world is None
    assert session.feed.revision() == REVISION
    restore = session.runner.set_status

    def forbid_status_reload(status, persist=True):
        assert persist, "lazy hydration overwrote the live runner status"
        return restore(status, persist=persist)

    monkeypatch.setattr(session.runner, "set_status", forbid_status_reload)
    main._hydrate(session)
    assert session.world.elapsed_years == 100_000
    assert session.feed.revision() == REVISION


def test_failed_checkpoint_keeps_the_worker_dirty(tmp_path, monkeypatch):
    from app import main
    from app.world import World
    from app.world_registry import WorldSession

    _, _, store = _checkpoint(tmp_path, monkeypatch)
    monkeypatch.setattr(main, "_hosted_worker", True)
    session = main._wire_session(WorldSession(WORLD_ID, "Sleep test", is_public=True))
    session.world = World(seed=7)
    session.checkpoint_store = store

    def fail(_world):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(store, "save_world", fail)
        assert not main._checkpoint_world(session)
        assert session.checkpoint_dirty
    session.feed.publish(session.world)
    assert main._checkpoint_world(session)
    assert not session.checkpoint_dirty
    assert store.load_hosted_summary()["revision"] == session.feed.revision()


def test_failed_operation_rolls_back_and_allows_retirement(tmp_path, monkeypatch):
    from app import main
    from app.world import World
    from app.world_registry import WorldRegistry

    root, _, store = _checkpoint(tmp_path, monkeypatch)
    registry = WorldRegistry(max_worlds=1)
    monkeypatch.setattr(main, "_registry", registry)
    monkeypatch.setattr(main, "_checkpoint_root", root)
    monkeypatch.setattr(main, "_hosted_worker", True)
    monkeypatch.setattr(main._checkpoint_service, "index_dirty", False)
    session = main._wire_session(registry.create("Sleep test", is_public=True))
    session.checkpoint_store = store
    session.world = World(seed=7)
    session.feed.publish(session.world)
    assert main._checkpoint_world(session)
    committed = session.feed.revision()
    session.world.elapsed_years = 100
    with session.lock:
        main._world_changed(session, completed=False)
    assert session.world is None
    assert session.feed.revision() == committed
    assert main._worker_idle() == {"idle": True}
    main._hydrate(session)
    assert session.world.elapsed_years == 0


def test_idle_probe_retries_failed_index_write(tmp_path, monkeypatch):
    from app import main
    from app.world_registry import WorldRegistry

    root, _, _ = _checkpoint(tmp_path, monkeypatch)
    registry = WorldRegistry(max_worlds=1)
    monkeypatch.setattr(main, "_registry", registry)
    monkeypatch.setattr(main, "_checkpoint_root", root)
    monkeypatch.setattr(main._checkpoint_service, "index_dirty", True)
    session = main._wire_session(registry.create("Sleep test"))
    assert main._worker_idle() == {"idle": True}
    assert root.load_index() == [session.record()]


def test_cold_public_requests_do_not_wait_for_unbounded_hydration(tmp_path, monkeypatch):
    from app import main
    from app.world_registry import WorldRegistry, WorldSession

    _, _, store = _checkpoint(tmp_path, monkeypatch)
    registry = WorldRegistry(max_worlds=1)
    monkeypatch.setattr(main, "_registry", registry)
    monkeypatch.setattr(main, "_hosted_worker", True)
    monkeypatch.setattr(public_view, "GUEST_LOCK_WAIT_S", 0)
    monkeypatch.setattr(public_view, "GUEST_OWNER_STEP_WAIT_S", 0)
    session = main._wire_session(registry.adopt(WorldSession(WORLD_ID, is_public=True)))
    session.checkpoint_store = store
    main._restore_checkpoint_session(session)
    client = TestClient(main.app)
    with session.lock:
        assert client.get(f"{PATH}/render").status_code == 503
        assert client.post(f"{PATH}/step", json={"revision": REVISION}).status_code == 503
    assert session.world is None


def test_done_line_commits_partial_animation_batch_before_disconnect(tmp_path, monkeypatch):
    from app import main
    from app.world import World
    from app.world_registry import WorldRegistry

    root = checkpoint.CheckpointStore(tmp_path)
    registry = WorldRegistry(max_worlds=1)
    monkeypatch.setattr(main, "_hosted_worker", True)
    monkeypatch.setattr(main, "_checkpoint_root", root)
    monkeypatch.setattr(main._checkpoint_service, "index_dirty", False)
    monkeypatch.setattr(main, "_registry", registry)
    session = main._wire_session(registry.create("Sleep test"))
    session.world = World(seed=7)

    def encode(world, *_args, **_kwargs):
        yield ("progress", 1, 2, b"png", 0.0)
        world.elapsed_years = 100
        yield ("done", b"video", True)

    monkeypatch.setattr(main.animation_render, "stream_animation_mp4", encode)
    response = main.animate(session.world_id, main.AnimateRequest(
        projection="eckert4", view="plates", width=64, height=64, num_frames=2, step_years=100, steps_per_frame=2,
    ))

    async def disconnect():
        await anext(response.body_iterator)
        line = json.loads(await anext(response.body_iterator))
        assert line["elapsed_years"] == 100
        await response.body_iterator.aclose()

    asyncio.run(disconnect())
    store = session.checkpoint_store
    assert store.load_hosted_summary()["elapsed_years"] == 100
    assert store.load()[0].elapsed_years == 100
