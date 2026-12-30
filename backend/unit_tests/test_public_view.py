"""Focused tests for the production public viewer router."""

import threading
import time
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import auth, public_routes, public_view


def _router_app(*, is_public=True, running=False, remaining=None, hosted=False):
    session = SimpleNamespace(
        world_id="public-test",
        name="Public test",
        is_public=is_public,
        is_default=False,
        deleted=False,
        deferred_summary=None,
        world=SimpleNamespace(seed=7, elapsed_years=0.0),
        lock=threading.Lock(),
        feed=public_view.WorldFeed(),
        public_renders=public_view.RenderCache(),
        guest_steps=public_view.GuestStepCoordinator(),
        progress_seq=lambda: 0,
        running=running,
        step_calls=0,
        render_calls=0,
        saved_images=[],
    )
    session.feed.publish(session.world, session.name)

    def run_step(stepping_session):
        stepping_session.step_calls += 1
        stepping_session.world.elapsed_years += public_view.GUEST_STEP_YEARS
        stepping_session.feed.publish(stepping_session.world, stepping_session.name)

    def render(*_args, **_kwargs):
        session.render_calls += 1
        return f"image-{session.render_calls}"

    services = public_routes.PublicRouteServices(
        hosted=lambda: hosted,
        find_session=lambda world_id: session if world_id == session.world_id else None,
        list_sessions=lambda: [session],
        is_running=lambda current: current.running,
        is_visible=lambda _world_id, is_public, running: is_public or running,
        guest_allowance=lambda _request, _guest_demo: (auth.load_config(), remaining),
        hydrate_locked=lambda _session: False,
        retry_summary_locked=lambda _session: None,
        require_world=lambda s: s.world,
        viewer_view=lambda _session: public_view.GUEST_DEFAULT_VIEW,
        climate_availability=lambda _session: "available",
        viewer_rotation=lambda _session: None,
        viewer_rotation_list=lambda _session: list(public_view.GUEST_IDENTITY_ROTATION),
        step_progress=lambda _session: None,
        render_png_base64=render,
        disk_viewer_image=lambda *_args: None,
        save_disk_viewer_image=lambda *_args: session.saved_images.append(_args),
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


def test_private_running_session_is_listed_by_production_router():
    app, session = _router_app(is_public=False, running=True)

    response = TestClient(app).get("/public/worlds")

    assert response.json()["worlds"][0]["world_id"] == session.world_id
    assert response.json()["worlds"][0]["running"] is True


def test_stale_revision_shares_existing_publication_without_charging_or_stepping():
    app, session = _router_app(remaining=2)

    response = TestClient(app).post(
        f"/public/worlds/{session.world_id}/step",
        json={"revision": "stale-revision"},
    )

    assert response.status_code == 200
    assert response.json()["computed"] is False
    assert response.json()["steps_remaining"] == 2
    assert session.step_calls == 0


def test_guest_step_exhaustion_is_enforced_by_production_router():
    app, session = _router_app(remaining=0)
    revision = session.feed.revision()

    response = TestClient(app).post(
        f"/public/worlds/{session.world_id}/step", json={"revision": revision}
    )

    assert response.status_code == 429
    assert session.step_calls == 0


def test_render_cache_hit_uses_the_current_publication_without_rendering():
    app, session = _router_app()
    view = public_view.GUEST_DEFAULT_VIEW
    entry = {**session.feed.summary(), "image_base64": "cached"}
    session.public_renders.put(session.feed.revision(), (view, 64, 32), entry)

    response = TestClient(app).get(
        f"/public/worlds/{session.world_id}/render",
        params={"view": view, "width": 64, "height": 32},
    )

    assert response.status_code == 200
    assert response.json() == entry
    assert session.render_calls == 0


def test_guest_step_shares_an_owner_publication_that_arrives_while_busy():
    app, session = _router_app(remaining=2)
    client = TestClient(app)
    revision = session.feed.revision()

    def publish_owner_step():
        time.sleep(0.01)
        session.world.elapsed_years += 100_000
        session.feed.publish(session.world, session.name)

    publisher = threading.Thread(target=publish_owner_step)
    publisher.start()
    with session.lock:
        response = client.post(
            f"/public/worlds/{session.world_id}/step", json={"revision": revision}
        )
    publisher.join(timeout=1)

    assert not publisher.is_alive()
    assert response.status_code == 200
    assert response.json()["computed"] is False
    assert response.json()["steps_remaining"] == 2
    assert session.step_calls == 0


def test_public_lock_wait_is_bounded_by_production_router(monkeypatch):
    monkeypatch.setattr(public_view, "GUEST_LOCK_WAIT_S", 0)
    app, session = _router_app()
    with session.lock:
        response = TestClient(app).get(
            f"/public/worlds/{session.world_id}/render",
            params={"width": 64, "height": 32},
        )

    assert response.status_code == 503
    assert session.render_calls == 0


def test_hosted_follower_mode_is_read_when_the_route_runs():
    app, session = _router_app(hosted=True)
    followers = []
    session.feed.note_follower = lambda: followers.append(True)

    response = TestClient(app).get(
        f"/public/worlds/{session.world_id}/world", params={"following": "true"}
    )

    assert response.status_code == 200
    assert followers == [True]
