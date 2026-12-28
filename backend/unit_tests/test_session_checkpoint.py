"""Focused tests for the production checkpoint service."""

import logging
import threading
from types import SimpleNamespace

from app import checkpoint
from app.public_view import WorldFeed
from app.session_checkpoint import SessionCheckpointService
from app.world_registry import WorldRegistry


def test_index_failure_is_marked_dirty_and_retry_clears_it():
    service = SessionCheckpointService(logging.getLogger(__name__))

    class Store:
        fail = True

        def save_index(self, records):
            if self.fail:
                raise OSError("read-only")
            self.records = records

    store = Store()
    session = SimpleNamespace(record=lambda: {"world_id": "one"})
    service.save_index(store, lambda: [session])
    assert service.index_dirty is True

    store.fail = False
    service.save_index(store, lambda: [session])
    assert service.index_dirty is False
    assert store.records == [{"world_id": "one"}]


def test_world_save_failure_keeps_checkpoint_dirty():
    service = SessionCheckpointService(logging.getLogger(__name__))

    class Store:
        def save_world(self, _world):
            raise OSError("full")

    session = SimpleNamespace(
        world=object(),
        checkpoint_store=Store(),
        deleted=False,
        checkpoint_dirty=False,
        runner=None,
    )

    assert (
        service.save_world(session, save_summary=lambda _session: None)
        is False
    )
    assert session.checkpoint_dirty is True


def test_concurrent_index_saves_converge_on_memory(tmp_path):
    """Concurrent session snapshots serialize without losing a completed mutation."""
    registry = WorldRegistry(max_worlds=3)
    sessions = [registry.create(name=f"w{i}") for i in range(3)]
    store = checkpoint.CheckpointStore(tmp_path)
    service = SessionCheckpointService(logging.getLogger(__name__))

    def hammer(session, tag: str) -> None:
        for i in range(20):
            with session.lock:
                session.name = f"{tag}-{i}"
                session.touch()
            service.save_index(store, registry.list)

    threads = [
        threading.Thread(target=hammer, args=(session, f"t{n}"))
        for n, session in enumerate(sessions)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not any(thread.is_alive() for thread in threads)
    index = {record["world_id"]: record for record in store.load_index()}
    for session in sessions:
        assert index[session.world_id] == session.record()


def test_stopped_hosted_restore_keeps_the_committed_revision_for_lazy_load():
    service = SessionCheckpointService(logging.getLogger(__name__))
    status = checkpoint.RunStatus(running=False, step_years=50_000)
    summary = {"revision": "fedcba98-4", "seed": 7, "elapsed_years": 100_000.0, "climate_availability": "available"}
    world = SimpleNamespace(seed=7, elapsed_years=100_000.0)

    class Store:
        def prepare(self):
            pass

        def has_world(self):
            return True

        def load_status(self):
            return status

        def load_hosted_summary(self):
            return summary

        def load(self):
            return world, status

    class Runner:
        def __init__(self):
            self.status_calls = []

        def set_status(self, value, persist=True):
            self.status_calls.append((value, persist))

    session = SimpleNamespace(
        world_id="one",
        name="One",
        world=world,
        load_error="old error",
        deferred_summary=None,
        checkpoint_dirty=False,
        checkpoint_store=Store(),
        feed=WorldFeed(),
        public_renders=SimpleNamespace(clear=lambda: None),
        runner=Runner(),
    )

    service.restore_session(session)

    assert session.world is None
    assert session.load_error is None
    assert session.deferred_summary == summary
    assert session.feed.revision() == summary["revision"]
    assert session.runner.status_calls == [(status, False)]

    assert service.load_session(
        session, save_summary=lambda _session: None
    )
    assert session.world is world
    assert session.feed.revision() == summary["revision"]
    assert session.deferred_summary is None
    assert session.runner.status_calls[-1] == (status, False)
