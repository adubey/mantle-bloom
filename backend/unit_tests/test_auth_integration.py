import re
import urllib.parse
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, main, users
from app.main import app
from unit_tests.auth_test_helpers import (
    GOOGLE_USER,
    OWNER_ID,
    SECRET,
    _fake_google,
    _fake_github,
    _google_sign_in,
    _sign_in,
    _start,
)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    """A fully configured GitHub login; tests that need it missing unset it themselves."""
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_ID", "client-id")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_OWNER_ID", str(OWNER_ID))
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", SECRET)
    monkeypatch.delenv("MANTLE_BLOOM_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_LOCAL_NO_LOGIN", raising=False)
    # Google is off unless a test turns it on, and every test gets an empty user store.
    for provider in ("GOOGLE", "APPLE", "META"):
        monkeypatch.delenv(f"MANTLE_BLOOM_{provider}_CLIENT_ID", raising=False)
        monkeypatch.delenv(f"MANTLE_BLOOM_{provider}_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("POLAR_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("POLAR_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("POLAR_PRODUCT_ID", raising=False)
    monkeypatch.delenv("POLAR_ENVIRONMENT", raising=False)
    monkeypatch.setattr(users, "_shared", users.MemoryUserStore())


@pytest.fixture(autouse=True)
def _fresh_app_state():
    """One empty world record (ID `test-world`) and no pending animation stop,
    before and after: the CSRF tests post its animate/stop, which would
    otherwise leak a stop signal into later tests."""
    from app.world_registry import WorldSession

    for session in main._registry.list():
        if session.runner is not None:
            session.runner.close()
        main._registry.remove(session.world_id)
    session = main._wire_session(
        main._registry.adopt(WorldSession(world_id="test-world"))
    )
    session.animation_stop_event.clear()
    yield
    session.world = None
    session.animation_stop_event.clear()
    # Drain what this test created (#1137): leaving the registry at the world
    # cap breaks whichever file xdist schedules next on this worker.
    for leftover in main._registry.list():
        if leftover.runner is not None:
            leftover.runner.close()
        main._registry.remove(leftover.world_id)


@pytest.fixture
def remote():
    """A remote browser: not loopback, and https so the Secure cookies round-trip."""
    return TestClient(app, base_url="https://testserver", follow_redirects=False)


def _local(**kwargs) -> TestClient:
    return TestClient(
        app,
        base_url="http://localhost",
        client=("127.0.0.1", 50000),
        follow_redirects=False,
        **kwargs,
    )


def test_view_and_login_stay_public(remote):
    assert remote.get("/login").status_code == 200
    assert remote.get("/auth/session").json() == {
        "admin": False,
        "local": False,
        "login": None,
        "login_available": True,
        "billing_available": False,
        "email_available": False,
        "user": None,
    }


def test_railway_health_check_is_public(remote):
    # Railway's deploy health check (.railway/railway.ts) carries no session (#376).
    config = (
        Path(__file__).resolve().parents[2] / ".railway" / "railway.ts"
    ).read_text()
    match = re.search(r'healthcheckPath:\s*"([^"]+)"', config)
    assert match, "no healthcheckPath in .railway/railway.ts"
    assert remote.get(match.group(1)).json() == {"status": "ok"}


def test_owner_signs_in_and_reaches_the_full_app(monkeypatch, remote):
    calls = _fake_github(monkeypatch, {"id": OWNER_ID, "login": "owner"})
    state = _start(remote)
    resp = remote.get("/auth/github/callback", params={"code": "abc", "state": state})
    assert resp.status_code == 303 and resp.headers["location"] == "/"
    token_form = urllib.parse.parse_qs(calls[0].data.decode())
    assert token_form["code"] == ["abc"] and token_form["code_verifier"][0]
    assert (
        remote.get("/worlds/test-world/summary").status_code == 404
    )  # authorized; just no world yet
    assert remote.get("/").status_code != 302
    assert remote.get("/auth/session").json() == {
        "admin": True,
        "local": False,
        "login": "owner",
        "login_available": True,
        "billing_available": False,
        "email_available": False,
        "user": None,
    }
    assert remote.get("/login").headers["location"] == "/"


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


# Every route the simulator app answers without a session. A new route must be added here
# on purpose, or the test below fails: nothing becomes public by accident (#920).
_PUBLIC_ROUTES = {
    "/login",
    "/auth/github",
    "/auth/github/callback",
    "/auth/google",
    "/auth/google/callback",
    "/logout",
    "/auth/session",
    "/healthz",
    "/auth/apple", "/auth/apple/callback", "/auth/meta", "/auth/meta/callback",
    "/billing/checkout",
    "/billing/portal",
    "/billing/webhook",
    "/demo",
    "/demo/",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/public/worlds",
    "/public/worlds/{world_id}/world",
    "/public/worlds/{world_id}/render",
    "/public/worlds/{world_id}/overlay",
    "/public/worlds/{world_id}/step",
    "/public/lessons/floating-crust",
    "/public/lessons/ice-sea",
    "/public/lessons/sea-level", "/public/lessons/river", "/public/lessons/glacier", "/public/lessons/glacier/custom", "/public/lessons/rain-shadow", "/public/lessons/rain-shadow/sandbox",
    # The water lesson's prepared dataset, served from a file without waking the worker (#1220).
    "/public/lessons/water",
    "/public/lessons/water/map",
    "/public/lessons/melting",
    # The worker's copy of the classroom lesson (#1236); the hosted front process gates it.
    "/classroom/lessons/sea-level",
}


def test_every_route_is_owner_only_or_listed_as_public(remote):
    routes = _all_routes(app.routes)
    guarded = [route for route in routes if auth._is_world_route(route.path)]
    assert {route.path for route in routes} - {
        route.path for route in guarded
    } == _PUBLIC_ROUTES
    assert len(guarded) > 40
    for route in guarded:
        path = route.path.replace("{world_id}", "test-world")
        for method in route.methods - {"HEAD", "OPTIONS"}:
            assert remote.request(method, path).status_code == 401, (method, path)


# --- Google sign-in: signed-in free users (#929) ---


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "google-secret")


@pytest.mark.usefixtures("google")
def test_google_account_signs_in_as_a_free_user_not_admin(monkeypatch, remote):
    calls = _fake_google(monkeypatch, GOOGLE_USER)
    start = remote.get("/auth/google")
    state = urllib.parse.parse_qs(
        urllib.parse.urlsplit(start.headers["location"]).query
    )["state"][0]
    resp = remote.get("/auth/google/callback", params={"code": "abc", "state": state})
    assert resp.status_code == 303 and resp.headers["location"] == "/view"
    form = urllib.parse.parse_qs(calls[0].data.decode())
    assert form["grant_type"] == ["authorization_code"] and form["code"] == ["abc"]
    assert form["client_secret"] == ["google-secret"] and form["code_verifier"][0]
    assert form["redirect_uri"] == ["https://testserver/auth/google/callback"]
    assert remote.get("/auth/session").json() == {
        "admin": False,
        "local": False,
        "login": None,
        "login_available": True,
        "billing_available": False,
        "email_available": False,
        "user": {
            "name": "Ada Lovelace",
            "provider": "google",
            "tier": "free",
            "manage_subscription": False,
        },
    }
    # Signed in free user can list their own worlds (empty) but cannot open / or mutate/inspect worlds.
    assert remote.get("/worlds").json() == {"worlds": []}
    assert remote.get("/worlds/test-world/summary").status_code == 403
    assert remote.get("/worlds/test-world/render").status_code == 403
    assert remote.get("/worlds/test-world/globe").status_code == 403
    assert (
        remote.post(
            "/worlds/test-world/step", headers={"Origin": "https://testserver"}
        ).status_code
        == 403
    )
    assert remote.get("/").headers["location"] == "/view"
    assert remote.get("/public/worlds").status_code == 200


def test_shared_store_is_one_instance_per_process(monkeypatch):
    monkeypatch.setattr(users, "_shared", None)
    monkeypatch.delenv("MANTLE_BLOOM_USER_DB_PATH", raising=False)
    assert users.shared_store() is users.shared_store()


def _subscribe_user(sub: str, status: str = "active") -> users.User:
    user = users.shared_store().user_for_identity("google", sub)
    assert user is not None
    users.shared_store().set_subscription(
        user.id,
        status=status,
        provider_customer_id=f"cus_{sub}",
        provider_subscription_id=f"sub_{sub}",
    )
    return user


@pytest.mark.usefixtures("google")
def test_paid_user_can_open_root_and_isolate_worlds(monkeypatch, remote):
    # Free user stays redirected from / and cannot create worlds, but can list their own (empty).
    _google_sign_in(remote, monkeypatch, {**GOOGLE_USER, "sub": "sub-ada"})
    assert remote.get("/").status_code == 302
    assert remote.get("/worlds").json() == {"worlds": []}
    assert remote.post("/worlds", json={"name": "Nope"}).status_code == 403

    # Activating a subscription unlocks / and their own worlds, but never admin debug routes.
    _subscribe_user("sub-ada")
    assert remote.get("/").status_code != 302
    assert remote.get("/debug/scenarios").status_code == 403
    assert (
        remote.post(
            "/worlds/test-world/generate_debug", json={"scenario": "x"}
        ).status_code
        == 403
    )
    assert remote.get("/worlds/test-world/replay-logs").status_code == 403

    # Pre-existing admin world (`test-world`) is invisible and untouchable to the paid user.
    assert remote.get("/worlds").json()["worlds"] == []
    assert remote.get("/worlds/test-world").status_code == 404
    assert (
        remote.patch("/worlds/test-world", json={"name": "Stolen"}).status_code == 404
    )
    assert remote.delete("/worlds/test-world").status_code == 404

    # Paid user creates, lists, publishes, and deletes their own world, but cannot claim /view default.
    created = remote.post("/worlds", json={"name": "Ada World", "is_public": False})
    assert created.status_code == 201
    ada_id = created.json()["world_id"]
    assert [w["world_id"] for w in remote.get("/worlds").json()["worlds"]] == [ada_id]
    assert (
        remote.patch(f"/worlds/{ada_id}", json={"is_public": True}).status_code == 200
    )
    assert (
        remote.patch(f"/worlds/{ada_id}", json={"is_default": True}).status_code == 403
    )

    # A second paid user cannot see or delete Ada's world.
    bob = TestClient(app, base_url="https://testserver", follow_redirects=False)
    _google_sign_in(bob, monkeypatch, {**GOOGLE_USER, "sub": "sub-bob", "name": "Bob"})
    _subscribe_user("sub-bob")
    assert bob.get("/worlds").json()["worlds"] == []
    assert bob.get(f"/worlds/{ada_id}").status_code == 404
    assert bob.delete(f"/worlds/{ada_id}").status_code == 404

    # Admin still sees both worlds and debug routes.
    admin_client = TestClient(
        app, base_url="https://testserver", follow_redirects=False
    )
    _sign_in(admin_client, monkeypatch)
    assert admin_client.get("/debug/scenarios").status_code == 200
    admin_ids = {w["world_id"] for w in admin_client.get("/worlds").json()["worlds"]}
    assert {"test-world", ada_id} <= admin_ids

    # Ada can delete her own world.
    assert remote.delete(f"/worlds/{ada_id}").status_code == 200
    assert remote.get("/worlds").json()["worlds"] == []
    assert auth.current_actor() == auth.Actor(is_admin=False)

    # Per-user world cap: Ada filling max_worlds does not block Bob from creating his own.
    cap = main._registry.max_worlds
    for i in range(cap):
        assert (
            remote.post(
                "/worlds", json={"name": f"Ada {i}", "is_public": False}
            ).status_code
            == 201
        )
    assert (
        remote.post(
            "/worlds", json={"name": "Ada Over", "is_public": False}
        ).status_code
        == 409
    )
    assert (
        bob.post("/worlds", json={"name": "Bob Own", "is_public": False}).status_code
        == 201
    )
    # Paid records do not consume admin's own allowance (#1024).
    assert admin_client.post("/worlds", json={"name": "Admin"}).status_code == 201


@pytest.mark.usefixtures("google")
def test_downgraded_free_user_can_list_and_export_own_worlds_only(monkeypatch, remote):
    from app import npz_save, persistence
    from app.world import generate_world

    # Ada and Bob sign in and subscribe; each creates and populates a world.
    _google_sign_in(remote, monkeypatch, {**GOOGLE_USER, "sub": "sub-ada"})
    ada = _subscribe_user("sub-ada", "active")
    ada_id = remote.post(
        "/worlds", json={"name": "Ada Preserved", "is_public": False}
    ).json()["world_id"]
    save_bytes = persistence.save_world_bytes(
        generate_world(seed=5, num_plates=2, node_density=0.5)
    )
    assert remote.post(f"/worlds/{ada_id}/load", content=save_bytes).status_code == 200

    bob_client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    _google_sign_in(
        bob_client, monkeypatch, {**GOOGLE_USER, "sub": "sub-bob", "name": "Bob"}
    )
    _subscribe_user("sub-bob", "active")
    bob_id = bob_client.post(
        "/worlds", json={"name": "Bob Active", "is_public": False}
    ).json()["world_id"]
    assert (
        bob_client.post(f"/worlds/{bob_id}/load", content=save_bytes).status_code == 200
    )

    # Ada's subscription is revoked / past_due -> tier drops to free, worlds remain owned by Ada.
    for status in ("past_due", "canceled"):
        users.shared_store().set_subscription(
            ada.id,
            status=status,
            provider_customer_id="cus_sub-ada",
            provider_subscription_id="sub_sub-ada",
        )
        assert users.shared_store().tier(ada.id) == "free"

        # Redirected from /, but can list and export her own preserved world.
        assert remote.get("/").status_code == 302
        listed = remote.get("/worlds")
        assert listed.status_code == 200
        assert [w["world_id"] for w in listed.json()["worlds"]] == [ada_id]

        exported = remote.get(f"/worlds/{ada_id}/save")
        assert exported.status_code == 200
        assert npz_save.is_v5(exported.content)
        assert ".bloom" in exported.headers.get("content-disposition", "")

        # Strict ownership: cannot export Bob's or admin's worlds.
        assert remote.get(f"/worlds/{bob_id}/save").status_code == 404
        assert remote.get("/worlds/test-world/save").status_code == 404

        # Non-export reads and all mutations are refused with 403.
        assert remote.get(f"/worlds/{ada_id}").status_code == 403
        assert remote.get(f"/worlds/{ada_id}/summary").status_code == 403
        assert remote.post("/worlds", json={"name": "New"}).status_code == 403
        assert remote.post("/worlds/import", content=save_bytes).status_code == 403
        assert (
            remote.post(f"/worlds/{ada_id}/generate", json={"seed": 1}).status_code
            == 403
        )
        assert (
            remote.post(f"/worlds/{ada_id}/step", json={"years": 1000}).status_code
            == 403
        )
        assert (
            remote.post(f"/worlds/{ada_id}/load", content=save_bytes).status_code == 403
        )
        assert (
            remote.patch(f"/worlds/{ada_id}", json={"name": "Renamed"}).status_code
            == 403
        )
        assert (
            remote.patch(f"/worlds/{ada_id}", json={"is_public": True}).status_code
            == 403
        )
        assert remote.delete(f"/worlds/{ada_id}").status_code == 403

    # Bob (paid) and admin still have normal access.
    assert bob_client.get("/").status_code != 302
    assert [w["world_id"] for w in bob_client.get("/worlds").json()["worlds"]] == [
        bob_id
    ]
    assert bob_client.get(f"/worlds/{bob_id}/save").status_code == 200
    admin_client = TestClient(
        app, base_url="https://testserver", follow_redirects=False
    )
    _sign_in(admin_client, monkeypatch)
    assert admin_client.get(f"/worlds/{ada_id}/save").status_code == 200


@pytest.mark.usefixtures("google")
def test_two_paid_users_then_admin_survive_restart_above_budget(tmp_path, monkeypatch):
    from app import checkpoint, hosted, persistence
    from app.world import World
    from app.world_registry import WorldRegistry

    db = str(tmp_path / "accounts.sqlite")
    monkeypatch.setattr(users, "_shared", users.SqliteUserStore(db))
    monkeypatch.setenv(checkpoint.CHECKPOINT_DIR_ENV, str(tmp_path))
    monkeypatch.setenv("MANTLE_BLOOM_MAX_WORLDS", "2")
    monkeypatch.setattr(main, "_checkpoint_root", checkpoint.CheckpointStore(tmp_path))
    monkeypatch.setattr(main, "_registry", WorldRegistry(2))
    monkeypatch.setattr(main, "_hosted_worker", True)
    monkeypatch.setattr(main, "_prerender_viewer_image", lambda session: None)
    clients = [TestClient(app, base_url="https://testserver", follow_redirects=False) for _ in range(3)]
    ids = []
    for seed, client in enumerate(clients):
        if seed < 2:
            sub = f"paid-{seed}"
            _google_sign_in(client, monkeypatch, {**GOOGLE_USER, "sub": sub})
            _subscribe_user(sub)
        else:
            _sign_in(client, monkeypatch)
        created = client.post("/worlds", json={"name": str(seed), "is_public": seed != 1})
        assert created.status_code == 201
        wid = created.json()["world_id"]
        ids.append(wid)
        data = persistence.save_world_bytes(World(seed=seed, elapsed_years=seed * 100))
        assert client.post(f"/worlds/{wid}/load", content=data).status_code == 200
        assert sum(s.world is not None for s in main._registry.list()) <= 2

    monkeypatch.setattr(users, "_shared", users.SqliteUserStore(db))
    monkeypatch.setattr(main, "_registry", WorldRegistry(2))
    reads = []
    load = persistence.load_world_file

    def count(file):
        reads.append(file.name)
        return load(file)

    monkeypatch.setattr(persistence, "load_world_file", count)
    main._restore_checkpoint()
    for i, client in enumerate(clients):
        rows = client.get("/worlds").json()["worlds"]
        assert {row["world_id"] for row in rows} == ({ids[i]} if i < 2 else set(ids))
        assert all(row["summary"] and not row["load_error"] for row in rows)
    assert clients[0].get(f"/worlds/{ids[1]}/summary").status_code == 404
    with TestClient(hosted.create_app(), base_url="https://testserver") as cold:
        for i, client in enumerate(clients):
            cold.cookies.clear()
            cold.cookies.update(client.cookies)
            rows = cold.get("/worlds").json()["worlds"]
            assert {row["world_id"] for row in rows} == ({ids[i]} if i < 2 else set(ids))
            assert all(row["summary"] and not row["load_error"] for row in rows)
        assert cold.get(f"/worlds/{ids[0]}/run").json()["world"]["seed"] == 0
        for surface in (cold, clients[2]):
            public = surface.get("/public/worlds").json()["worlds"]
            assert {row["world_id"] for row in public} == {ids[0], ids[2]}
            assert surface.get(f"/public/worlds/{ids[0]}/world").json()["world"]["seed"] == 0
        assert not cold.app.state.worker.running
    assert not reads
    for i in (0, 1, 2, 0):
        response = clients[i].get(f"/worlds/{ids[i]}/summary").json()
        assert (response["seed"], response["elapsed_years"]) == (i, i * 100)
        assert sum(s.world is not None for s in main._registry.list()) <= 2
    assert len(reads) == 4
