"""Small checkpoint operations used by the simulator's session assembly."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from .checkpoint import RunStatus
from .hydroclimate import climate


class SessionCheckpointService:
    """Serialize registry writes and commit one session's world and hosted summary."""

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger
        self._index_lock = threading.Lock()
        self.index_dirty = False

    def save_index(self, store, sessions: Callable[[], list]) -> None:
        if store is None:
            return
        # Lock order is index -> registry only: callers release registry mutation locks
        # before saving, so a create/rename/delete cannot deadlock with this snapshot.
        with self._index_lock:
            try:
                store.save_index([session.record() for session in sessions()])
                self.index_dirty = False
            except Exception:  # noqa: BLE001 -- disk errors must not wedge a request
                # Keep requests moving, but retry before the worker sleeps; otherwise disk
                # would advertise stale visibility after a restart.
                self.index_dirty = True
                self._logger.exception("checkpoint: couldn't save the registry index")

    def save_world(self, session, save_summary: Callable) -> bool:
        """Best-effort checkpoint; false means animation progress must not advance (#638).

        The animation recovery sidecar is written only after this returns true, so a failed
        world write resumes from the previous committed frame instead of skipping work.
        """
        world = session.world
        if session.checkpoint_store is None or world is None or session.deleted:
            return True
        try:
            session.checkpoint_store.save_world(world)
        except Exception:  # noqa: BLE001 -- failed writes are retried on the next change
            session.checkpoint_dirty = True
            self._logger.exception("checkpoint: couldn't save the world")
            return False
        session.checkpoint_dirty = False
        save_summary(session)
        if session.runner is not None:
            session.runner.retry_unsaved_status()
        return True

    def rollback_hosted_world(self, session, load_checkpoint: Callable) -> None:
        """Discard an incomplete hosted operation and restore its last published state."""
        if session.deleted:
            return
        store = session.checkpoint_store
        session.public_renders.clear()
        session.deferred_summary = store.load_hosted_summary() if store else None
        # Retain the occupied slot through a fallback reload when no summary
        # survived. Otherwise an admission could take it between drop and load.
        if session.deferred_summary is not None:
            session.world = None
            session.feed.restore(session.deferred_summary, session.name)
            session.checkpoint_dirty = False
        elif store is None or not load_checkpoint(session, restore_run_status=False):
            session.world = None
            session.feed.publish(None, session.name)
            session.checkpoint_dirty = False
        self._logger.warning(
            "discarded incomplete operation for world %s", session.world_id
        )

    def restore_session(self, session) -> RunStatus:
        """Rebuild metadata only. The registry resumes saved runs after backfill (#1024)."""
        store = session.checkpoint_store
        session.world = None
        session.load_error = None
        session.incomplete = session.checkpoint_dirty = session.retry_load = False
        session.deferred_summary = None
        session.public_renders.clear()
        try:
            status = store.load_status()
        except OSError:
            # Retry once, then fail startup. Guessing Stop here leaves a saved
            # Play that the supervisor could silently restart later (#1024).
            status = store.load_status()
        stopped = RunStatus(False, status.step_years)
        session.runner.set_status(stopped, persist=False)
        try:
            store.prepare()
            if not store.has_world():
                if status.running:
                    store.save_status(stopped)
                status = stopped
            else:
                session.deferred_summary = store.load_hosted_summary()
                session.retry_load = session.deferred_summary is None
        except OSError as exc:
            session.load_error = f"checkpoint unavailable: {exc}"
            session.retry_load = True
        if session.deferred_summary is not None:
            session.feed.restore(session.deferred_summary, session.name)
        else:
            session.feed.publish(None, session.name)
        return status

    def load_session(
        self,
        session,
        save_summary: Callable,
        *,
        restore_run_status: bool = True,
    ) -> bool:
        """Load one world with the session locked, keeping a committed revision on wake."""
        store = session.checkpoint_store
        try:
            had_world_file = store.has_world()
            world, status = store.load()
        except OSError as exc:
            self._logger.exception(
                "checkpoint: couldn't load world %s", session.world_id
            )
            session.retry_load = True
            session.load_error = f"couldn't load the checkpointed world: {exc}"
            return False
        saved = store.load_hosted_summary()
        session.world = world
        session.incomplete = False
        session.retry_load = False
        session.load_error = None
        if (
            world is not None
            and saved is not None
            and (world.seed, world.elapsed_years)
            == (saved["seed"], saved["elapsed_years"])
            # The revision stands for what viewers were shown: a changed availability (the toggle
            # flipped while it slept, say) is a new publication.
            and saved.get("climate_availability") == climate.climate_availability(world)
        ):
            session.feed.restore(saved, session.name)
        else:
            session.feed.publish(world, session.name)
        if world is None and had_world_file:
            session.load_error = (
                "the checkpointed world couldn't be loaded; the unreadable file "
                "was moved aside with an `.invalid-` suffix for inspection"
            )
        # A completed rollback may have discarded the only unsaved world.
        # An empty session has no pending write to keep the worker awake (#1024).
        session.checkpoint_dirty = False
        if world is not None:
            # A pre-sleep checkpoint can acquire metadata without rewriting its arrays.
            if saved is None or saved["revision"] != session.feed.revision():
                save_summary(session)
        if restore_run_status:
            session.runner.set_status(status, persist=False)
        session.deferred_summary = None
        return True
