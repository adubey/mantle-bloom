"""Public viewer routes wired to explicit simulator services."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import dataclass
from typing import Callable

from fastapi import APIRouter, HTTPException, Request, Response

from . import climate_status, public_view


@dataclass
class PublicRouteServices:
    hosted: Callable[[], bool]
    find_session: Callable[[str], object]
    list_sessions: Callable[[], list]
    is_running: Callable[[object], bool]
    is_visible: Callable[[str, bool, bool], bool]
    guest_allowance: Callable[[Request, bool], tuple]
    hydrate_locked: Callable[[object], bool]
    retry_summary_locked: Callable[[object], None]
    require_world: Callable[[object], object]
    viewer_view: Callable[[object], str]
    climate_availability: Callable[[object], str | None]
    viewer_rotation: Callable[[object], object]
    viewer_rotation_list: Callable[[object], list[float]]
    step_progress: Callable[[object], dict | None]
    render_png_base64: Callable[..., str]
    disk_viewer_image: Callable[..., dict | None]
    save_disk_viewer_image: Callable[..., None]
    run_guest_step: Callable[[object], None]


def create_router(services: PublicRouteServices) -> APIRouter:
    return PublicRoutes(services).router


class PublicRoutes:
    def __init__(self, services: PublicRouteServices) -> None:
        self.services = services
        self.router = APIRouter()
        self.render_slots = threading.BoundedSemaphore(public_view.GUEST_MAX_WAITERS)
        self.owner_step_waiters = threading.BoundedSemaphore(
            public_view.GUEST_MAX_WAITERS
        )
        self.router.add_api_route("/public/worlds", self.public_worlds, methods=["GET"])
        self.router.add_api_route(
            "/public/worlds/{world_id}/world", self.public_world, methods=["GET"]
        )
        self.router.add_api_route(
            "/public/worlds/{world_id}/render", self.public_render, methods=["GET"]
        )
        self.router.add_api_route(
            "/public/worlds/{world_id}/overlay", self.public_overlay, methods=["GET"]
        )
        self.router.add_api_route(
            "/public/worlds/{world_id}/step", self.public_step, methods=["POST"]
        )

    def _visible(self, session) -> bool:
        return not session.deleted and self.services.is_visible(
            session.world_id, session.is_public, self.services.is_running(session)
        )

    def session_or_404(self, world_id: str, *, retry: bool = True):
        """Check visibility before retrying a missing summary and after any load."""
        session = self.services.find_session(world_id)
        if session is None or not self._visible(session):
            raise HTTPException(status_code=404, detail="no such public world")
        if session.world is None and session.deferred_summary is None and session.retry_load:
            if not retry:
                return session
            if not session.lock.acquire(blocking=False):
                raise HTTPException(status_code=503, detail="world busy; try again shortly")
            try:
                if self._visible(session) and session.retry_load:
                    self.services.hydrate_locked(session)
            finally:
                session.lock.release()
        if not self._visible(session) or (session.world is None and session.deferred_summary is None):
            raise HTTPException(status_code=404, detail="no such public world")
        return session

    def render_uncached(self, session, width: int, height: int) -> dict:
        # Timed, not blocking: the owner can hold the session lock for minutes, and
        # parking here would pin a viewer thread for that long.
        if not session.lock.acquire(timeout=public_view.GUEST_LOCK_WAIT_S):
            raise HTTPException(
                status_code=503, detail="the world is busy; try again shortly"
            )
        try:
            self.session_or_404(session.world_id, retry=False)
            # Hydration can restore a deferred private world; recheck visibility after it.
            self.services.hydrate_locked(session)
            self.session_or_404(session.world_id)
            view = self.services.viewer_view(session)
            key = (view, width, height)
            revision = session.feed.revision()
            entry = session.public_renders.get(revision, key)
            if entry is None:
                world = self.services.require_world(session)
                image = self.services.render_png_base64(
                    world,
                    public_view.GUEST_PROJECTION,
                    view,
                    width,
                    height,
                    self.services.viewer_rotation(session),
                    False,
                    False,
                )
                entry = {**session.feed.summary(), "image_base64": image}
                session.public_renders.put(revision, key, entry)
                if (view, width, height) == (
                    self.services.viewer_view(session),
                    public_view.GUEST_DEFAULT_WIDTH,
                    public_view.GUEST_DEFAULT_HEIGHT,
                ):
                    self.services.save_disk_viewer_image(
                        session, world, view, width, height, image
                    )
            return entry
        finally:
            session.lock.release()

    def await_owner_step(self, session, revision: str) -> bool:
        if not self.owner_step_waiters.acquire(blocking=False):
            return False
        try:
            deadline = time.monotonic() + public_view.GUEST_OWNER_STEP_WAIT_S
            while session.feed.revision() == revision:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(public_view.GUEST_OWNER_STEP_POLL_S)
            return True
        finally:
            self.owner_step_waiters.release()

    def public_worlds(
        self,
    ) -> dict:
        worlds = []
        for session in self.services.list_sessions():
            with session.lock:
                if session.feed.summary() is None and self._visible(session):
                    self.services.retry_summary_locked(session)
                summary = session.feed.summary()
                running = self.services.is_running(session)
                if summary is not None and self._visible(session):
                    worlds.append(
                        {
                            "world_id": session.world_id,
                            "name": session.feed.name(),
                            "running": running,
                            "is_default": session.is_default,
                            **summary,
                        }
                    )
        return {"worlds": worlds}

    async def _poll_session(self, world_id: str):
        # A rollback can require disk I/O even after a long poll wakes (#1024).
        session = self.session_or_404(world_id, retry=False)
        if session.world is None and session.deferred_summary is None:
            await asyncio.to_thread(self.session_or_404, world_id)
            session = self.session_or_404(world_id, retry=False)
            if session.world is None and session.deferred_summary is None:
                raise HTTPException(status_code=503, detail="world busy; try again shortly")
        return session

    async def public_world(
        self,
        world_id: str,
        request: Request,
        after: str | None = None,
        guest_demo: bool = False,
        following: bool = False,
        progress: int | None = None,
    ) -> dict:
        session = await self._poll_session(world_id)
        if self.services.hosted() and following:
            session.feed.note_follower()
        if after is not None:
            # Preserve the caller's last-seen cursor: a phase change during the poll should
            # answer this request instead of becoming the baseline of another wait (#801).
            seen_seq = session.progress_seq() if progress is None else progress
            await session.feed.wait_past(
                after,
                public_view.GUEST_POLL_WAIT_S,
                changed=lambda: session.progress_seq() != seen_seq,
            )
            # A world may have gone private while this request was waiting (#711).
            session = await self._poll_session(world_id)
        _, remaining = self.services.guest_allowance(request, guest_demo)
        # Read the cursor before the payload so a change landing after it was read can pair
        # newer progress only with an older cursor, never vice versa (#801).
        progress_seq = session.progress_seq()
        return {
            "name": session.feed.name(),
            "world": session.feed.summary(),
            "running": self.services.is_running(session),
            "is_default": session.is_default,
            "view": self.services.viewer_view(session),
            "rotation": self.services.viewer_rotation_list(session),
            "steps_remaining": remaining,
            "step_limit": public_view.GUEST_STEP_LIMIT,
            "step_years": public_view.GUEST_STEP_YEARS,
            "step_progress": self.services.step_progress(session),
            "progress_seq": progress_seq,
        }

    def public_render(
        self,
        world_id: str,
        view: str = "elevation",
        width: int = 1100,
        height: int = 611,
    ) -> dict:
        session = self.session_or_404(world_id)
        if view not in public_view.GUEST_VIEWS:
            raise HTTPException(
                status_code=400,
                detail=f"unknown view {view!r}; choices are {public_view.GUEST_VIEWS}",
            )
        limit = public_view.GUEST_MAX_RENDER_PX
        if not (1 <= width <= limit and 1 <= height <= limit):
            raise HTTPException(
                status_code=400, detail=f"width/height must be in [1, {limit}]"
            )
        view = self.services.viewer_view(session)
        key = (view, width, height)
        cached = session.public_renders.get(session.feed.revision(), key)
        if cached is not None:
            return cached
        disk_entry = self.services.disk_viewer_image(session, view, width, height)
        # Do not relabel a disk image read for an old publication with a newer revision (#756).
        if disk_entry is not None and session.feed.revision() == disk_entry["revision"]:
            session.public_renders.put(disk_entry["revision"], key, disk_entry)
            return disk_entry
        if not self.render_slots.acquire(blocking=False):
            raise HTTPException(
                status_code=503, detail="the world is busy; try again shortly"
            )
        try:
            return self.render_uncached(session, width, height)
        finally:
            self.render_slots.release()

    def require_climate_for_layer(self, session, layer: str) -> None:
        availability = self.services.climate_availability(session)
        # An unknown availability (no published summary yet) waits for the check after hydration.
        if layer in climate_status.CLIMATE_OVERLAY_LAYERS and availability not in (None, "available"):
            raise HTTPException(
                status_code=409, detail=climate_status.unavailable_detail(availability)
            )

    def public_overlay(
        self,
        world_id: str,
        layer: str,
        width: int = public_view.GUEST_DEFAULT_WIDTH,
        height: int = public_view.GUEST_DEFAULT_HEIGHT,
    ) -> dict:
        session = self.session_or_404(world_id)
        if layer not in public_view.GUEST_OVERLAY_LAYERS:
            raise HTTPException(
                status_code=400,
                detail=f"unknown layer {layer!r}; choices are {public_view.GUEST_OVERLAY_LAYERS}",
            )
        limit = public_view.GUEST_MAX_RENDER_PX
        if not (1 <= width <= limit and 1 <= height <= limit):
            raise HTTPException(
                status_code=400, detail=f"width/height must be in [1, {limit}]"
            )
        # Before any cache lookup: an overlay cached while the world had a climate must not be
        # served once it has none (#1295).
        self.require_climate_for_layer(session, layer)
        key = (layer, width, height)
        cached = session.public_renders.get_overlay(session.feed.revision(), key)
        if cached is not None:
            return cached
        if not self.render_slots.acquire(blocking=False):
            raise HTTPException(
                status_code=503, detail="the world is busy; try again shortly"
            )
        try:
            # As for map renders, don't pin a request thread while an owner holds the lock.
            if not session.lock.acquire(timeout=public_view.GUEST_LOCK_WAIT_S):
                raise HTTPException(
                    status_code=503, detail="the world is busy; try again shortly"
                )
            try:
                # Hydration can change visibility, so repeat the lookup after it completes.
                self.session_or_404(session.world_id, retry=False)
                self.services.hydrate_locked(session)
                self.session_or_404(session.world_id)
                self.require_climate_for_layer(session, layer)
                revision = session.feed.revision()
                entry = session.public_renders.get_overlay(revision, key)
                if entry is None:
                    image = self.services.render_png_base64(
                        self.services.require_world(session),
                        public_view.GUEST_PROJECTION,
                        layer,
                        width,
                        height,
                        self.services.viewer_rotation(session),
                    )
                    entry = {**session.feed.summary(), "image_base64": image}
                    session.public_renders.put_overlay(revision, key, entry)
                return entry
            finally:
                session.lock.release()
        finally:
            self.render_slots.release()

    def public_step(
        self,
        world_id: str,
        req: public_view.PublicStepRequest,
        request: Request,
        response: Response,
        guest_demo: bool = False,
    ) -> dict:
        session = self.session_or_404(world_id)
        config, remaining = self.services.guest_allowance(request, guest_demo)
        outcome = session.guest_steps.request_step(
            req.revision,
            may_compute=remaining is None or remaining > 0,
            current_revision=session.feed.revision,
            world_lock=session.lock,
            compute=lambda: self.services.run_guest_step(session),
        )
        if outcome.status == "exhausted":
            raise HTTPException(status_code=429, detail="step allowance used up")
        if outcome.status == "busy" and self.await_owner_step(session, req.revision):
            outcome = public_view.StepOutcome("shared")
        if outcome.status == "busy":
            raise HTTPException(
                status_code=503, detail="the world is busy; try again shortly"
            )
        if outcome.status == "computed" and remaining is not None:
            remaining -= 1
            public_view.set_steps_used(
                response, public_view.GUEST_STEP_LIMIT - remaining, config
            )
        return {
            "world": session.feed.summary(),
            "computed": outcome.status == "computed",
            "steps_remaining": remaining,
            # The view shown with this world, which a step can change (climate becoming available).
            "view": self.services.viewer_view(session),
        }
