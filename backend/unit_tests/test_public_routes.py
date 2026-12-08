"""Focused tests for the production public viewer router."""

import threading
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import public_routes, public_view


def _router_app():
    session = SimpleNamespace(
        world_id="public-test",
        name="Public test",
        is_public=True,
        is_default=False,
        deleted=False,
        deferred_summary=None,
        world=SimpleNamespace(seed=7, elapsed_years=0.0),
        lock=threading.Lock(),
        feed=public_view.WorldFeed(),
        public_renders=public_view.RenderCache(),
        guest_steps=public_view.GuestStepCoordinator(),
        progress_seq=lambda: 0,
    )
    session.feed.publish(session.world, session.name)

    def run_step(stepping_session):
        stepping_session.world.elapsed_years += public_view.GUEST_STEP_YEARS
        stepping_session.feed.publish(stepping_session.world, stepping_session.name)

    services = public_routes.PublicRouteServices(
        hosted=False,
        find_session=lambda world_id: session if world_id == session.world_id else None,
        list_sessions=lambda: [session],
        is_running=lambda _session: False,
        is_visible=lambda _world_id, is_public, running: is_public or running,
        guest_allowance=lambda _request, _guest_demo: (None, None),
        hydrate_locked=lambda _session: False,
        require_world=lambda s: s.world,
        viewer_view=lambda _session: public_view.GUEST_DEFAULT_VIEW,
        viewer_rotation=lambda _session: None,
        viewer_rotation_list=lambda _session: list(public_view.GUEST_IDENTITY_ROTATION),
        step_progress=lambda _session: None,
        render_png_base64=lambda *_args, **_kwargs: "image",
        disk_viewer_image=lambda *_args: None,
        save_disk_viewer_image=lambda *_args: None,
        run_guest_step=run_step,
    )
    app = FastAPI()
    app.include_router(public_routes.create_router(services))
    return app, session


def test_guest_step_uses_production_router_and_publishes_revision():
    app, session = _router_app()
    client = TestClient(app, base_url="https://testserver")
    before = client.get(f"/public/worlds/{session.world_id}/world").json()["world"]

    response = client.post(
        f"/public/worlds/{session.world_id}/step",
        json={"revision": before["revision"]},
    )

    assert response.status_code == 200
    assert response.json()["computed"] is True
    assert response.json()["world"]["revision"] != before["revision"]
    assert response.json()["world"]["elapsed_years"] == public_view.GUEST_STEP_YEARS


def test_private_idle_session_is_hidden_by_production_router():
    app, session = _router_app()
    session.is_public = False
    client = TestClient(app)

    assert client.get(f"/public/worlds/{session.world_id}/world").status_code == 404
