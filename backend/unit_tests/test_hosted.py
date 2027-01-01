"""Exercise the snapshot API and idle lifecycle without starting a real simulation."""

import os
import time
import asyncio
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import Request, Response
from fastapi.testclient import TestClient

from app import checkpoint, hosted, public_view
from app.hosted_worker import HostedWorker, _upstream_request
from unit_tests.hosted_test_helpers import PATH, PNG, REVISION, WORLD_ID, checkpoint_fixture as _checkpoint


def test_bad_overlay_requests_never_wake_the_worker(tmp_path, monkeypatch):
    # #1132: an unknown layer, an oversize image or an unknown world is refused here; only a
    # valid overlay request reaches the worker, which renders and caches it.
    _checkpoint(tmp_path, monkeypatch)
    forwarded = []

    async def forward(self, request, activity=True):
        forwarded.append(request.url.path)
        return Response(b"{}", media_type="application/json")

    monkeypatch.setattr(HostedWorker, "forward", forward)
    with TestClient(hosted.create_app()) as client:
        assert client.get(f"{PATH}/overlay", params={"layer": "cratonLayer"}).status_code == 400
        too_wide = {"layer": "windLayer", "width": public_view.GUEST_MAX_RENDER_PX + 1}
        assert client.get(f"{PATH}/overlay", params=too_wide).status_code == 400
        assert client.get(f"/public/worlds/{'f' * 32}/overlay", params={"layer": "windLayer"}).status_code == 404
        assert forwarded == []
        assert client.get(f"{PATH}/overlay", params={"layer": "windLayer"}).status_code == 200
        assert forwarded == [f"{PATH}/overlay"]


def _preview(client, revision=REVISION):
    return client.get(f"{PATH}/preview.png", params={
        "revision": revision, "view": public_view.GUEST_DEFAULT_VIEW,
        "rotation": ",".join(str(value) for value in public_view.GUEST_IDENTITY_ROTATION),
    })


def test_saved_map_and_state_serve_before_waking(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    warm = AsyncMock()
    monkeypatch.setattr(HostedWorker, "warm", warm)
    app = hosted.create_app()
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/public/worlds").json()["worlds"][0]["revision"] == REVISION
        state = client.get(f"{PATH}/world").json()
        assert state["snapshot_first"] and state["world"]["revision"] == REVISION
        assert _preview(client).content == PNG
        assert _preview(client, "old").status_code == 404
        warm.assert_not_called()
        assert client.post(f"{PATH}/warm").status_code == 202
        assert client.post(f"{PATH}/warm").status_code == 202
    warm.assert_awaited_once_with(WORLD_ID)


def test_a_poll_with_a_stale_progress_cursor_answers_at_once(tmp_path, monkeypatch):
    # Gemini review on #993: the hosted long poll honours the viewer's `progress` cursor, so a
    # finished step's progress bar doesn't wait out the 25 s poll. A sleeping worker has no
    # cursor, so a viewer holding one is answered once and drops it.
    _checkpoint(tmp_path, monkeypatch)
    monkeypatch.setattr(HostedWorker, "warm", AsyncMock())
    app = hosted.create_app()
    with TestClient(app) as client:
        started = time.monotonic()
        state = client.get(f"{PATH}/world", params={"after": REVISION, "progress": 3}).json()
        assert time.monotonic() - started < 5.0
        assert state["world"]["revision"] == REVISION


def test_snapshot_refuses_private_and_unmatched_checkpoint(tmp_path, monkeypatch):
    root, record, store = _checkpoint(tmp_path, monkeypatch)
    with TestClient(hosted.create_app()) as client:
        replacement = store.world_path.with_suffix(".tmp")
        replacement.write_bytes(b"replacement")
        replacement.replace(store.world_path)
        assert _preview(client).status_code == 404
        record["is_public"] = False
        root.save_index([record])
        assert client.get("/public/worlds").json() == {"worlds": []}
        assert client.get(f"{PATH}/world").status_code == 404
        assert client.post(f"{PATH}/warm").status_code == 404
        assert client.post(f"{PATH}/step", json={"revision": REVISION}).status_code == 404


def test_stale_step_does_not_start_worker(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    with TestClient(hosted.create_app()) as client:
        response = client.post(f"{PATH}/step", json={"revision": "old"})
        assert response.json()["computed"] is False
        assert response.json()["world"]["revision"] == REVISION
        assert not client.app.state.worker.running


def test_saved_private_run_remains_visible_during_worker_recovery(tmp_path, monkeypatch):
    root, record, store = _checkpoint(tmp_path, monkeypatch)
    record["is_public"] = False
    root.save_index([record])
    store.save_status(checkpoint.RunStatus(running=True, step_years=100_000))
    monkeypatch.setattr(HostedWorker, "prepare", AsyncMock())
    with TestClient(hosted.create_app()) as client:
        assert client.get("/public/worlds").json()["worlds"][0]["running"]
        assert client.get(f"{PATH}/world").json()["running"]
        assert client.post(f"{PATH}/step", json={"revision": "old"}).json()["world"]["revision"] == REVISION
        assert _preview(client).status_code == 404






def test_auth_guard_runs_before_proxy_and_worker_routes_are_private(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    with TestClient(hosted.create_app(), follow_redirects=False) as client:
        assert client.get("/").headers["location"] == "/view"
        assert client.get("/worlds").status_code == 401
        assert client.get(f"/worlds/{WORLD_ID}/controls").status_code == 401
        assert client.get("/_worker/idle").status_code == 404
        assert client.post(f"{PATH}/warm", headers={"Origin": "https://other.example"}).status_code == 403
        assert not client.app.state.worker.running
    with TestClient(hosted.create_app(), base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
        assert client.get("/worlds").status_code == 401
        assert not client.get("/auth/session").json()["admin"]
        assert client.get("/login", follow_redirects=False).status_code == 200


def test_idle_retirement_respects_active_requests_and_worker_veto(tmp_path, monkeypatch):
    async def run():
        worker = HostedWorker(tmp_path / "worker.sock", 0.01)
        worker._ready = True
        monkeypatch.setattr(HostedWorker, "running", property(lambda _worker: True))
        stop = AsyncMock()
        monkeypatch.setattr(worker, "_stop", stop)
        results = [
            httpx.Response(200, json={"idle": False}),
            httpx.Response(200, json={"idle": True}),
        ]
        probe = AsyncMock(side_effect=results)
        monkeypatch.setattr(worker._client, "get", probe)
        try:
            await worker.retire_if_idle()
            stop.assert_not_called()
            async with worker.lease(wake=False, activity=False):
                await worker.retire_if_idle()
                stop.assert_not_called()
            await worker.retire_if_idle()
            stop.assert_awaited_once()
        finally:
            await worker._client.aclose()
    asyncio.run(run())


def test_hosted_entry_point_does_not_import_simulation():
    import subprocess

    subprocess.run(
        [sys.executable, "-c", "import sys, app.hosted; assert not {'app.main', 'numpy', 'scipy'} & sys.modules.keys()"],
        check=True,
    )


def test_first_publish_after_wake_cannot_reuse_an_uncommitted_revision(monkeypatch):
    tokens = iter(["ab" * 16, "cd" * 16])
    monkeypatch.setattr(public_view.secrets, "token_hex", lambda _size: next(tokens))
    world = SimpleNamespace(seed=7, elapsed_years=0)
    original = public_view.WorldFeed()
    original.publish(world)
    saved = original.summary()
    world.elapsed_years = 100
    original.publish(world)
    already_seen = original.revision()

    restarted = public_view.WorldFeed()
    restarted.restore(saved, "Sleep test")
    assert restarted.revision() == saved["revision"]
    world.elapsed_years = 200
    restarted.publish(world)
    assert restarted.revision() not in (already_seen, saved["revision"])










def test_proxy_does_not_keep_cookies_or_hide_a_snapshot_when_the_worker_exits(tmp_path, monkeypatch):
    async def run():
        worker = HostedWorker(tmp_path / "worker.sock", 90)
        headers = []

        def handle(request):
            headers.append(request.headers.get("cookie"))
            if len(headers) == 3:
                worker.process = None
                raise httpx.ConnectError("worker exited", request=request)
            return httpx.Response(200, headers={"Set-Cookie": "mb_guest=someone-elses-allowance; Path=/"})

        cookies = worker._client.cookies.jar
        await worker._client.aclose()
        async with httpx.AsyncClient(
            base_url="http://simulation", transport=httpx.MockTransport(handle), cookies=cookies,
        ) as client:
            with monkeypatch.context() as patch:
                patch.setattr(worker, "_client", client)
                worker._ready = True
                worker.process = SimpleNamespace(returncode=None)
                first = Request({"type": "http", "headers": [(b"cookie", b"mb_guest=first")]})
                second = Request({"type": "http", "headers": []})
                assert (await worker.read("/first", first)).status_code == 200
                assert (await worker.read("/second", second)).status_code == 200
                assert headers == ["mb_guest=first", None]
                assert await worker.read("/second", second) is None
    asyncio.run(run())


def test_supervisor_retries_a_saved_run_and_recovers_after_a_child_exit(tmp_path, monkeypatch):
    root, _, store = _checkpoint(tmp_path, monkeypatch)
    store.save_status(checkpoint.RunStatus(running=True))
    monkeypatch.setattr(hosted, "_RECOVERY_RETRY_SECONDS", 0)
    calls = []
    worker = SimpleNamespace(ready=False, idle_seconds=1)
    restarted = asyncio.Event()

    async def prepare():
        calls.append("start")
        if len(calls) == 1:
            raise OSError("startup transient")
        worker.ready = True
        if len(calls) >= 4:
            restarted.set()

    async def retire():
        calls.append("exit")
        worker.ready = False

    worker.prepare = prepare
    worker.retire_if_idle = retire

    async def run():
        task = asyncio.create_task(hosted._supervise_worker(root, worker))
        try:
            # The saved-run scan now runs on a thread (#1024).
            await asyncio.wait_for(restarted.wait(), timeout=2)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(run())
    assert calls[:4] == ["start", "start", "exit", "start"]


def _owner_client(client, monkeypatch):
    from app import auth

    secret = "s" * 32
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_ID", "id")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_SECRET", "secret")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_OWNER_ID", "7")
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", secret)
    client.cookies.set(auth.SESSION_COOKIE, auth.sign_token({"uid": 7, "login": "o"}, secret.encode(), "session", 60))
    return client


def test_openapi_includes_worker_admin_routes_and_hosted_routes(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    schema = AsyncMock(return_value={"paths": {"/worlds/{world_id}/generate": {"post": {}}}})
    monkeypatch.setattr(HostedWorker, "openapi", schema)
    with TestClient(hosted.create_app()) as client:
        _owner_client(client, monkeypatch)
        assert client.get("/docs").status_code == 200
        paths = client.get("/openapi.json").json()["paths"]
        assert "/worlds/{world_id}/generate" in paths
        assert f"{hosted._WORLD_PATH}/preview.png" in paths
        assert client.get("/openapi.json").status_code == 200
    schema.assert_awaited_once()


def test_api_schema_and_docs_are_owner_only_and_do_not_wake_the_worker(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    schema = AsyncMock(return_value={"paths": {}})
    monkeypatch.setattr(HostedWorker, "openapi", schema)
    with TestClient(hosted.create_app()) as client:
        for path in ("/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc"):
            assert client.get(path).status_code == 401, path
    schema.assert_not_awaited()


def test_statusz_is_owner_only_and_reports_without_waking_the_worker(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    with TestClient(hosted.create_app()) as client:
        assert client.get("/statusz").status_code == 401
        _owner_client(client, monkeypatch)
        response = client.get("/statusz")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        report = response.json()
        assert report["worker"]["running"] is False
        assert {"container", "public", "uptime_s"} <= report.keys()
        assert not client.app.state.worker.running


def test_invalid_idle_timeout_names_the_environment_variable(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_IDLE_SECONDS", "invalid")
    with pytest.raises(ValueError, match="MANTLE_BLOOM_IDLE_SECONDS"):
        hosted._idle_seconds()


def _forwarded(method: str, raw_path: str, query: bytes = b"") -> Request:
    from urllib.parse import unquote

    return Request({
        "type": "http", "method": method, "path": unquote(raw_path), "raw_path": raw_path.encode(),
        "query_string": query, "headers": [(b"host", b"testserver")], "root_path": "",
    })


def test_proxy_forwards_the_path_this_process_matched():
    """The worker must see the path the public process routed and authorised (#920)."""
    upstream = _upstream_request(_forwarded("GET", f"{PATH}/render", b"view=elevation&width=10"))
    assert upstream.url.raw_path == f"{PATH}/render?view=elevation&width=10".encode()
    # Percent-encoding is left as sent, so both processes decode it to the same route.
    for raw in ("/worlds/a%20b/summary", "/public/worlds/%2e%2e/step"):
        assert _upstream_request(_forwarded("GET", raw)).url.raw_path == raw.encode()


@pytest.mark.parametrize("raw_path", ["/public/worlds/../step", "/worlds/../_worker/idle", "/worlds/./x"])
def test_proxy_refuses_a_path_the_client_library_would_rewrite(raw_path):
    with pytest.raises(hosted.HTTPException) as refused:
        _upstream_request(_forwarded("POST", raw_path))
    assert refused.value.status_code == 404


def test_refused_path_releases_the_worker_lease(tmp_path, monkeypatch):
    async def run():
        worker = HostedWorker(tmp_path / "worker.sock", 60)
        monkeypatch.setattr(HostedWorker, "running", property(lambda _worker: True))
        worker._ready = True
        send = AsyncMock()
        monkeypatch.setattr(worker._client, "send", send)
        try:
            with pytest.raises(hosted.HTTPException) as refused:
                await worker.forward(_forwarded("POST", "/public/worlds/../step"))
            assert refused.value.status_code == 404
            send.assert_not_called()
            assert worker._requests == 0
        finally:
            await worker._client.aclose()

    asyncio.run(run())


def _all_routes(routes) -> list:
    """Every route with methods, including those behind `include_router`."""
    found = []
    for route in routes:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            found.extend(_all_routes(inner.routes))
        elif hasattr(route, "methods"):
            found.append(route)
    return found


def _owner_only(path: str) -> bool:
    return path == "/worlds" or path.startswith(("/worlds/", "/debug/")) or path in {
        "/openapi.json", "/docs", "/docs/oauth2-redirect", "/redoc", "/statusz",
    }


# Every route the hosted public process answers without a session. A new route must be
# added here on purpose, or the test below fails: nothing becomes public by accident.
_HOSTED_PUBLIC_ROUTES = {
    "/login", "/auth/github", "/auth/github/callback", "/auth/google", "/auth/google/callback", "/logout", "/auth/session", "/healthz", "/demo",
    "/auth/microsoft", "/auth/microsoft/callback",
    "/billing/checkout", "/billing/portal", "/billing/webhook",
    "/public/worlds", "/public/worlds/{world_id}/world", "/public/worlds/{world_id}/render",
    "/public/worlds/{world_id}/overlay",
    "/public/worlds/{world_id}/preview.png", "/public/worlds/{world_id}/warm", "/public/worlds/{world_id}/step",
    "/public/lessons/floating-crust",
    "/public/lessons/ice-sea",
    "/public/lessons/sea-level", "/public/lessons/river", "/public/lessons/glacier", "/public/lessons/glacier/custom", "/public/lessons/rain-shadow", "/public/lessons/rain-shadow/sandbox", "/public/lessons/watershed", "/public/lessons/watershed/basin", "/public/lessons/water", "/public/lessons/water/map", "/public/lessons/melting", "/classroom/lessons/sea-level",
    # Classroom access (#1236): teacher routes check the account themselves, student routes
    # check a join credential or device session; test_classes.py covers each refusal.
    "/classes/{class_id}/email-qr",
    "/classes", "/classes/{class_id}", "/classes/{class_id}/rotate-code", "/classes/{class_id}/joining",
    "/classes/{class_id}/sessions/{session_id}", "/class/join", "/class/session",
    "/_worker/{path:path}",
}


def test_every_hosted_route_is_owner_only_or_listed_as_public(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    app = hosted.create_app()
    routes = _all_routes(app.routes)
    paths = {route.path for route in routes}
    assert {path for path in paths if not _owner_only(path)} == _HOSTED_PUBLIC_ROUTES
    with TestClient(app, follow_redirects=False) as client:
        for route in routes:
            if not _owner_only(route.path):
                continue
            path = route.path.replace("{world_id}", WORLD_ID).replace("{path:path}", "anything")
            for method in route.methods - {"HEAD", "OPTIONS"}:
                assert client.request(method, path).status_code == 401, (method, path)
        assert not client.app.state.worker.running


def test_hosted_paid_users_only_see_their_own_worlds(tmp_path, monkeypatch):
    from app import auth, users

    _checkpoint(tmp_path, monkeypatch)
    world_b = "b" * 32
    root = checkpoint.CheckpointStore(tmp_path)
    root.save_index([
        {"world_id": WORLD_ID, "name": "Ada World", "is_public": True, "is_default": False, "created_at": 1.0, "updated_at": 1.0},
        {"world_id": world_b, "name": "Bob World", "is_public": False, "is_default": False, "created_at": 2.0, "updated_at": 2.0},
    ])
    summary_a = root.for_world(WORLD_ID).load_hosted_summary()
    assert summary_a is not None
    store_b = root.for_world(world_b)
    store_b.directory.mkdir(parents=True)
    store_b.world_path.write_bytes(b"checkpoint")
    store_b.save_hosted_summary(summary_a)
    store_b.save_status(checkpoint.RunStatus(running=False, step_years=50_000))

    async def fail_proxy(_request):
        raise AssertionError("sleeping-worker path should not wake the worker")

    monkeypatch.setattr(hosted, "_proxy", fail_proxy)

    secret = "s" * 40
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", secret)
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "g-id")
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "g-secret")
    store = users.MemoryUserStore()
    monkeypatch.setattr(users, "_shared", store)
    ada = store.create_user("Ada")
    bob = store.create_user("Bob")
    store.set_subscription(ada.id, status="active", provider_customer_id="c1", provider_subscription_id="s1")
    store.set_subscription(bob.id, status="active", provider_customer_id="c2", provider_subscription_id="s2")
    store.add_world(WORLD_ID, ada.id)
    store.add_world(world_b, bob.id)

    ada_cookie = auth.sign_token({"user": ada.id, "via": "google"}, secret.encode(), "session", 60)
    bob_cookie = auth.sign_token({"user": bob.id, "via": "google"}, secret.encode(), "session", 60)

    app = hosted.create_app()
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        # Worker asleep: /worlds and /worlds/{id}/run filter by owner.
        ada_resp = client.get("/worlds", cookies={auth.SESSION_COOKIE: ada_cookie})
        assert ada_resp.status_code == 200
        assert [w["world_id"] for w in ada_resp.json()["worlds"]] == [WORLD_ID]
        assert client.get(f"/worlds/{WORLD_ID}/run", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 200
        assert client.get(f"/worlds/{world_b}/run", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 404

        # Worker active: front reads from worker and filters for non-admins.
        async def fake_read(path, request, params=None):
            assert path == "/worlds"
            return httpx.Response(200, json={"worlds": [{"world_id": WORLD_ID}, {"world_id": world_b}]})

        monkeypatch.setattr(app.state.worker, "read", fake_read)
        bob_resp = client.get("/worlds", cookies={auth.SESSION_COOKIE: bob_cookie})
        assert bob_resp.status_code == 200
        assert [w["world_id"] for w in bob_resp.json()["worlds"]] == [world_b]


def test_hosted_downgraded_free_user_can_list_and_export_own_worlds_only(tmp_path, monkeypatch):
    from fastapi import Response

    from app import auth, users

    _checkpoint(tmp_path, monkeypatch)
    world_b = "b" * 32
    root = checkpoint.CheckpointStore(tmp_path)
    root.save_index([
        {"world_id": WORLD_ID, "name": "Ada World", "is_public": False, "is_default": False, "created_at": 1.0, "updated_at": 1.0},
        {"world_id": world_b, "name": "Bob World", "is_public": False, "is_default": False, "created_at": 2.0, "updated_at": 2.0},
    ])
    summary_a = root.for_world(WORLD_ID).load_hosted_summary()
    assert summary_a is not None
    store_b = root.for_world(world_b)
    store_b.directory.mkdir(parents=True)
    store_b.world_path.write_bytes(b"checkpoint")
    store_b.save_hosted_summary(summary_a)
    store_b.save_status(checkpoint.RunStatus(running=False, step_years=50_000))

    proxy_paths: list[str] = []
    binary_body = bytes(range(256)) * 4

    async def fake_proxy(request):
        proxy_paths.append(request.url.path)
        return Response(binary_body if request.url.path.endswith("/globe") else b"bloom-bytes", media_type="application/octet-stream")

    monkeypatch.setattr(hosted, "_proxy", fake_proxy)

    secret = "s" * 40
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", secret)
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "g-id")
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "g-secret")
    store = users.MemoryUserStore()
    monkeypatch.setattr(users, "_shared", store)
    ada = store.create_user("Ada")
    bob = store.create_user("Bob")
    store.set_subscription(ada.id, status="canceled", provider_customer_id="c1", provider_subscription_id="s1")
    store.set_subscription(bob.id, status="active", provider_customer_id="c2", provider_subscription_id="s2")
    store.add_world(WORLD_ID, ada.id)
    store.add_world(world_b, bob.id)

    ada_cookie = auth.sign_token({"user": ada.id, "via": "google"}, secret.encode(), "session", 60)

    app = hosted.create_app()
    with TestClient(app, base_url="https://testserver", follow_redirects=False) as client:
        assert client.get("/", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 302
        listed = client.get("/worlds", cookies={auth.SESSION_COOKIE: ada_cookie})
        assert listed.status_code == 200
        assert [w["world_id"] for w in listed.json()["worlds"]] == [WORLD_ID]

        # Exporting another user's world is refused with 404 without waking the worker.
        assert client.get(f"/worlds/{world_b}/save", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 404
        assert proxy_paths == []

        # Mutations and non-export reads are refused with 403 without waking the worker.
        assert client.post("/worlds", json={"name": "Nope"}, cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 403
        assert client.patch(f"/worlds/{WORLD_ID}", json={"name": "Nope"}, cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 403
        assert client.delete(f"/worlds/{WORLD_ID}", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 403
        assert client.get(f"/worlds/{WORLD_ID}/run", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 403
        assert client.get(f"/worlds/{WORLD_ID}/globe", cookies={auth.SESSION_COOKIE: ada_cookie}).status_code == 403
        assert proxy_paths == []

        # A paid user's 3D globe mesh is binary and passes through byte for byte.
        bob_cookie = auth.sign_token({"user": bob.id, "via": "google"}, secret.encode(), "session", 60)
        mesh = client.get(f"/worlds/{world_b}/globe?field=biome", cookies={auth.SESSION_COOKIE: bob_cookie})
        assert mesh.status_code == 200
        assert mesh.content == binary_body
        assert proxy_paths == [f"/worlds/{world_b}/globe"]
        proxy_paths.clear()

        # Exporting Ada's own world proxies to the worker.
        exported = client.get(f"/worlds/{WORLD_ID}/save", cookies={auth.SESSION_COOKIE: ada_cookie})
        assert exported.status_code == 200
        assert exported.content == b"bloom-bytes"
        assert proxy_paths == [f"/worlds/{WORLD_ID}/save"]


def test_private_paid_run_beyond_cap_wakes_worker_but_never_leaks(tmp_path, monkeypatch):
    from app import users

    root, record, store = _checkpoint(tmp_path, monkeypatch)
    monkeypatch.setenv("MANTLE_BLOOM_MAX_WORLDS", "1")
    record.update(is_public=False, is_default=False)
    root.save_index([record, {**record, "world_id": "b" * 32, "updated_at": 2}])
    store.save_status(checkpoint.RunStatus(running=True))
    accounts = users.MemoryUserStore()
    accounts.add_world(WORLD_ID, accounts.create_user().id)
    monkeypatch.setattr(users, "_shared", accounts)
    monkeypatch.setattr(HostedWorker, "prepare", AsyncMock())
    with TestClient(hosted.create_app()) as client:
        assert hosted._saved_run_to_resume(root)
        assert client.get("/public/worlds").json()["worlds"] == []
        assert client.get(f"{PATH}/world").status_code == 404
        assert client.get(f"{PATH}/render").status_code == 404
        assert client.post(f"{PATH}/step", json={"revision": "old"}).status_code == 404


def test_public_scan_discards_replacement_after_worker_cycle(tmp_path, monkeypatch):
    root, record, store = _checkpoint(tmp_path, monkeypatch)
    private = {**store.load_hosted_summary(), "seed": 99, "revision": "abcdabcd-7"}
    entered, release = threading.Event(), threading.Event()
    summary = hosted._summary

    def pause(current):
        entered.set()
        assert release.wait(5)
        return summary(current)

    monkeypatch.setattr(hosted, "_summary", pause)
    with TestClient(hosted.create_app()) as client, ThreadPoolExecutor(1) as pool:
        request = pool.submit(client.get, "/public/worlds")
        try:
            assert entered.wait(5)
            client.app.state.worker.generation += 1
            record["is_public"] = False
            root.save_index([record])
            store.world_path.write_bytes(b"private replacement")
            store.save_hosted_summary(private)
        finally:
            release.set()
        assert request.result().json() == {"worlds": []}


@pytest.mark.parametrize("file", ["index", "world", "status"])
def test_unavailable_metadata_is_not_an_empty_listing(tmp_path, monkeypatch, file):
    root, _, store = _checkpoint(tmp_path, monkeypatch)
    store.save_status(checkpoint.RunStatus())
    path = {"index": root.index_path, "world": store.world_path, "status": store.status_path}[file]
    method = "stat" if file == "world" else "read_text"
    read = getattr(Path, method)

    def unavailable(current, *args, **kwargs):
        if current == path:
            raise OSError("read failed")
        return read(current, *args, **kwargs)

    with TestClient(hosted.create_app()) as client:
        _owner_client(client, monkeypatch)
        with monkeypatch.context() as fault:
            fault.setattr(Path, method, unavailable)
            assert client.get("/worlds").status_code == 503
            assert client.get("/public/worlds").status_code == 503
        assert client.get("/worlds").json()["worlds"][0]["summary"]["seed"] == 7


def test_owner_scan_rechecks_after_worker_cycle(tmp_path, monkeypatch):
    root, record, _ = _checkpoint(tmp_path, monkeypatch)
    scan = hosted._admin_records

    with TestClient(hosted.create_app()) as client:
        _owner_client(client, monkeypatch)

        def rename_after_scan(*args, **kwargs):
            result = scan(*args, **kwargs)
            if record["name"] != "Renamed":
                client.app.state.worker.generation += 1
                record["name"] = "Renamed"
                root.save_index([record])
            return result

        monkeypatch.setattr(hosted, "_admin_records", rename_after_scan)
        assert client.get("/worlds").json()["worlds"][0]["name"] == "Renamed"


def test_worker_inherits_compute_policy(tmp_path, monkeypatch):
    _checkpoint(tmp_path, monkeypatch)
    # Isolate all environment changes made by the hosted lifespan.
    monkeypatch.setattr(os, "environ", dict(os.environ, MANTLE_BLOOM_THREADS="2", OPENBLAS_NUM_THREADS="8"))
    spawn = AsyncMock(side_effect=OSError("captured worker launch"))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with TestClient(hosted.create_app()) as client:
        with pytest.raises(OSError, match="captured worker launch"):
            client.portal.call(client.app.state.worker.prepare)
    env = spawn.await_args.kwargs["env"]
    assert env["MANTLE_BLOOM_THREADS"] == env["RAYON_NUM_THREADS"] == "2"
    assert env["OPENBLAS_NUM_THREADS"] == "1"
