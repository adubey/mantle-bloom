"""Focused tests for the production checkpoint service."""

import logging
from types import SimpleNamespace

from app.session_checkpoint import SessionCheckpointService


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
        service.save_world(session, hosted=False, save_summary=lambda _session: None)
        is False
    )
    assert session.checkpoint_dirty is True
