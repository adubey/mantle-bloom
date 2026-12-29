"""Focused auth middleware and provider behavior on production auth routes."""

import urllib.parse

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app import auth, users
from unit_tests.auth_test_helpers import (
    GOOGLE_USER,
    OWNER_ID,
    SECRET,
    _fake_google,
    _fake_github,
    _google_sign_in,
    _sign_in,
    _signed,
    _start,
)

DEV_FRONTEND_ORIGIN = "http://localhost:53127"


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_ID", "client-id")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_OWNER_ID", str(OWNER_ID))
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", SECRET)
    monkeypatch.delenv("MANTLE_BLOOM_PUBLIC_URL", raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_LOCAL_NO_LOGIN", raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("POLAR_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("POLAR_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("POLAR_PRODUCT_ID", raising=False)
    monkeypatch.delenv("POLAR_ENVIRONMENT", raising=False)
    monkeypatch.setattr(users, "_shared", users.MemoryUserStore())


def _auth_app(extra_origins=frozenset()):
    app = FastAPI()
    app.add_middleware(auth.AuthMiddleware, extra_origins=extra_origins)
    app.include_router(auth.router)

    @app.get("/worlds")
    def list_worlds():
        return {"worlds": []}

    @app.get("/worlds/test-world/summary")
    @app.get("/worlds/test-world/render")
    @app.get("/worlds/test-world/globe")
    def missing_world():
        raise HTTPException(status_code=404, detail="no such world")

    @app.post("/worlds/test-world/step")
    @app.post("/worlds/test-world/animate/stop")
    def accepted_mutation():
        return {"ok": True}

    @app.get("/public/worlds")
    def public_worlds():
        return {"worlds": []}

    return app


@pytest.fixture
def remote():
    return TestClient(
        _auth_app(), base_url="https://testserver", follow_redirects=False
    )


def _local(extra_origins=frozenset(), **kwargs):
    return TestClient(
        _auth_app(extra_origins),
        base_url="http://localhost",
        client=("127.0.0.1", 50000),
        follow_redirects=False,
        **kwargs,
    )


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "google-id")
    monkeypatch.setenv("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "google-secret")


def test_logged_out_root_redirects_to_view(remote):
    resp = remote.get("/")
    assert resp.status_code == 302
    assert resp.headers["location"] == "/view"


@pytest.mark.parametrize("method", ["HEAD", "PUT", "DELETE", "PATCH"])
def test_world_routes_reject_every_method(remote, method):
    assert remote.request(method, "/worlds/test-world/summary").status_code == 401


def test_prefixed_app_still_guards_world_routes():
    """Under a root_path the router strips the prefix, so the guard must too (PR #377 review)."""
    client = TestClient(
        _auth_app(),
        base_url="https://testserver",
        root_path="/mb",
        follow_redirects=False,
    )
    assert client.get("/mb/worlds/test-world/summary").status_code == 401
    assert (
        client.post(
            "/mb/worlds/test-world/animate/stop",
            headers={"Origin": "https://testserver"},
        ).status_code
        == 401
    )
    assert client.get("/mb/").headers["location"] == "/mb/view"


def test_world_routes_reject_unauthenticated_requests(remote):
    assert remote.get("/worlds/test-world/summary").status_code == 401
    assert remote.get("/worlds/test-world/render").status_code == 401
    assert remote.get("/worlds/test-world/globe").status_code == 401
    assert remote.post("/worlds/test-world/step", json={"years": 1}).status_code == 401
    assert remote.post("/worlds/test-world/generate", json={}).status_code == 401
    assert remote.post("/worlds/test-world/load", content=b"x").status_code == 401
    # /debug/scenarios moved out from under /worlds/ but stays owner-only (#563 review).
    assert remote.get("/debug/scenarios").status_code == 401


def test_unconfigured_server_fails_closed(monkeypatch, remote):
    for name in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_ID"):
        monkeypatch.delenv(f"MANTLE_BLOOM_GITHUB_{name}", raising=False)
    assert remote.get("/worlds/test-world/summary").status_code == 401
    page = remote.get("/login")
    assert (
        "isn&#x27;t configured" in page.text and 'href="/auth/github"' not in page.text
    )
    assert remote.get("/auth/github").headers["location"] == "/login?error=unconfigured"


def test_unconfigured_login_page_tells_the_operator_what_to_set(monkeypatch, remote):
    # The admin's only symptom on a fresh Railway deploy is a /view whose Sign in
    # entry lands here, so the page names the setup instead of dead-ending (#626).
    for name in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_ID"):
        monkeypatch.delenv(f"MANTLE_BLOOM_GITHUB_{name}", raising=False)
    page = remote.get("/login")
    assert "isn&#x27;t configured" in page.text
    for name in (
        "MANTLE_BLOOM_GITHUB_CLIENT_ID",
        "MANTLE_BLOOM_GITHUB_CLIENT_SECRET",
        "MANTLE_BLOOM_GITHUB_OWNER_ID",
        "MANTLE_BLOOM_SESSION_SECRET",
        "MANTLE_BLOOM_PUBLIC_URL",
    ):
        assert name in page.text
    assert "/auth/github/callback" in page.text
    assert 'href="/auth/github"' not in page.text


def test_short_session_secret_leaves_login_unconfigured(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", "short")
    assert not auth.load_config().login_configured


def test_local_requests_skip_login():
    with _local() as client:
        assert (
            client.get("/worlds/test-world/summary").status_code == 404
        )  # no world yet, but let through
        assert client.get("/auth/session").json()["admin"] is True
        assert client.get("/worlds").status_code == 200


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Forwarded-For": "203.0.113.9"},
        {"Forwarded": "for=203.0.113.9"},
        {"Host": "mantle.example.com"},
        # A proxy that rewrites Host to localhost may forward only these (PR #377 review).
        {"X-Forwarded-Proto": "https"},
        {"X-Forwarded-Port": "443"},
        {"Via": "1.1 caddy"},
        {"CF-Connecting-IP": "203.0.113.9"},
    ],
)
def test_proxied_loopback_requests_need_login(headers):
    with _local() as client:
        assert (
            client.get("/worlds/test-world/summary", headers=headers).status_code == 401
        )


def test_local_bypass_can_be_disabled(monkeypatch):
    monkeypatch.setenv("MANTLE_BLOOM_LOCAL_NO_LOGIN", "0")
    with _local() as client:
        assert client.get("/worlds/test-world/summary").status_code == 401


def test_login_start_redirects_to_github_with_state_and_pkce(remote):
    resp = remote.get("/auth/github")
    url = urllib.parse.urlsplit(resp.headers["location"])
    query = urllib.parse.parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.GITHUB_AUTHORIZE_URL
    assert query["client_id"] == ["client-id"]
    assert query["redirect_uri"] == ["https://testserver/auth/github/callback"]
    assert query["code_challenge_method"] == ["S256"]
    cookie = resp.cookies[auth.STATE_COOKIE]
    assert (
        auth.read_token(cookie, SECRET.encode(), "oauth-state-github")["state"]
        == query["state"][0]
    )
    set_cookie = resp.headers["set-cookie"].lower()
    assert (
        "httponly" in set_cookie
        and "secure" in set_cookie
        and "samesite=lax" in set_cookie
    )


def test_public_url_sets_redirect_uri(monkeypatch, remote):
    monkeypatch.setenv("MANTLE_BLOOM_PUBLIC_URL", "https://mantle.example.com/")
    query = urllib.parse.parse_qs(
        urllib.parse.urlsplit(remote.get("/auth/github").headers["location"]).query
    )
    assert query["redirect_uri"] == ["https://mantle.example.com/auth/github/callback"]


def test_other_github_account_gets_no_session(monkeypatch, remote):
    resp = _sign_in(remote, monkeypatch, user_id=OWNER_ID + 1)
    assert resp.headers["location"] == "/login?error=forbidden"
    assert auth.SESSION_COOKIE not in remote.cookies
    assert remote.get("/worlds/test-world/summary").status_code == 401


@pytest.mark.parametrize(
    "params, error",
    [
        ({"error": "access_denied", "state": "x"}, "denied"),
        ({"code": "abc", "state": "wrong"}, "state"),
        ({"code": "abc"}, "state"),
        ({"code": "abc", "state": "\u00e9"}, "state"),
    ],
)
def test_callback_failures_redirect_to_login(monkeypatch, remote, params, error):
    _fake_github(monkeypatch, {"id": OWNER_ID})
    _start(remote)
    resp = remote.get("/auth/github/callback", params=params)
    assert resp.headers["location"] == f"/login?error={error}"
    assert auth.SESSION_COOKIE not in remote.cookies


def test_callback_without_state_cookie_fails(monkeypatch, remote):
    _fake_github(monkeypatch, {"id": OWNER_ID})
    resp = remote.get(
        "/auth/github/callback", params={"code": "abc", "state": "anything"}
    )
    assert resp.headers["location"] == "/login?error=state"


def test_callback_reports_github_failures(monkeypatch, remote):
    _fake_github(
        monkeypatch, {"id": OWNER_ID}, token={"error": "bad_verification_code"}
    )
    state = _start(remote)
    resp = remote.get("/auth/github/callback", params={"code": "abc", "state": state})
    assert resp.headers["location"] == "/login?error=github"


def test_login_page_shows_only_known_error_messages(remote):
    assert (
        auth.LOGIN_ERRORS["forbidden"].replace("'", "&#x27;")
        in remote.get("/login?error=forbidden").text
    )
    assert "<script>" not in remote.get("/login", params={"error": "<script>"}).text


def test_forged_or_stale_sessions_are_rejected(monkeypatch, remote):
    remote.cookies.set(
        auth.SESSION_COOKIE,
        auth.sign_token({"uid": OWNER_ID}, b"x" * 40, "session", 60),
    )
    assert remote.get("/worlds/test-world/summary").status_code == 401
    # A session minted for a previous owner ID stops working when the owner changes.
    remote.cookies.set(
        auth.SESSION_COOKIE,
        auth.sign_token({"uid": OWNER_ID}, SECRET.encode(), "session", 60),
    )
    monkeypatch.setenv("MANTLE_BLOOM_GITHUB_OWNER_ID", str(OWNER_ID + 1))
    assert remote.get("/worlds/test-world/summary").status_code == 401


def test_logout_clears_the_session(monkeypatch, remote):
    _sign_in(remote, monkeypatch)
    resp = remote.post("/logout", headers={"Origin": "https://testserver"})
    assert resp.status_code == 303 and resp.headers["location"] == "/view"
    assert auth.SESSION_COOKIE not in remote.cookies
    assert remote.get("/worlds/test-world/summary").status_code == 401


def test_cross_site_writes_are_refused(monkeypatch, remote):
    _sign_in(remote, monkeypatch)
    evil = {"Origin": "https://evil.example"}
    assert (
        remote.post("/worlds/test-world/animate/stop", headers=evil).status_code == 403
    )
    assert remote.post("/logout", headers=evil).status_code == 403
    assert (
        remote.post(
            "/worlds/test-world/animate/stop", headers={"Origin": "null"}
        ).status_code
        == 403
    )
    assert (
        remote.post(
            "/worlds/test-world/animate/stop", headers={"Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )
    assert (
        remote.post(
            "/worlds/test-world/animate/stop", headers={"Origin": "https://testserver"}
        ).status_code
        == 200
    )


def test_dev_frontend_origin_may_write_locally():
    with _local(extra_origins=frozenset({DEV_FRONTEND_ORIGIN})) as client:
        resp = client.post(
            "/worlds/test-world/animate/stop",
            headers={"Origin": DEV_FRONTEND_ORIGIN},
        )
        assert resp.status_code == 200
        assert (
            client.post(
                "/worlds/test-world/animate/stop",
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )


def test_public_url_origin_may_write_behind_a_host_rewriting_proxy(monkeypatch, remote):
    """A proxy that sends Host: 127.0.0.1:<port> still lets the owner's own pages write."""
    _sign_in(remote, monkeypatch)
    origin = {"Origin": "https://mantle.example.com"}
    assert (
        remote.post("/worlds/test-world/animate/stop", headers=origin).status_code
        == 403
    )
    monkeypatch.setenv("MANTLE_BLOOM_PUBLIC_URL", "https://mantle.example.com/")
    assert (
        remote.post("/worlds/test-world/animate/stop", headers=origin).status_code
        == 200
    )


def test_dev_frontend_origin_may_not_write_remotely(monkeypatch):
    remote = TestClient(
        _auth_app(extra_origins=frozenset({DEV_FRONTEND_ORIGIN})),
        base_url="https://testserver",
        follow_redirects=False,
    )
    _sign_in(remote, monkeypatch)
    dev = {"Origin": DEV_FRONTEND_ORIGIN}
    assert (
        remote.post("/worlds/test-world/animate/stop", headers=dev).status_code == 403
    )


def test_tokens_minted_for_another_purpose_are_not_sessions(remote):
    """The guest allowance and OAuth state cookies share the session's secret; neither
    may pass as a session even when it names the owner (#920)."""
    for purpose in ("guest-steps", "oauth-state"):
        token = auth.sign_token(
            {"uid": OWNER_ID, "used": 0}, SECRET.encode(), purpose, 60
        )
        remote.cookies.set(auth.SESSION_COOKIE, token)
        assert remote.get("/worlds/test-world/summary").status_code == 401, purpose
        assert remote.get("/auth/session").json()["admin"] is False


@pytest.mark.parametrize(
    "cookie",
    [
        "",
        ".",
        "a.b.c",
        "not-a-token",
        "%00.%00",
        "ZZZ.ZZZ",
        _signed(b"not json"),
        _signed(b"[]"),
        _signed(b'"owner"'),
        _signed(b'{"uid":4242}'),
        _signed(b'{"uid":4242,"exp":"never"}'),
        _signed(b'{"uid":4242,"exp":1e99}'),
        _signed(b'{"uid":"4242","exp":99999999999}'),
        _signed(b'{"uid":true,"exp":99999999999}'),
    ],
)
def test_malformed_session_cookies_are_refused_not_errors(cookie):
    """A correctly signed body that isn't a well-formed session is still no session, and
    nothing a client puts in the cookie can cause a 500 (#920)."""
    client = TestClient(
        _auth_app(),
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=True,
    )
    headers = {"Cookie": f"{auth.SESSION_COOKIE}={cookie}"}
    assert client.get("/worlds/test-world/summary", headers=headers).status_code == 401
    assert client.get("/auth/session", headers=headers).json()["admin"] is False


def test_copied_session_outlives_logout_until_it_expires(monkeypatch, remote):
    """Accepted for a single-owner service (#920 S10): sessions are stateless, so logout
    clears the browser's cookie but can't revoke a copy. Rotating the secret does."""
    _sign_in(remote, monkeypatch)
    copied = remote.cookies.get(auth.SESSION_COOKIE)
    remote.post("/logout", headers={"Origin": "https://testserver"})
    other = TestClient(
        _auth_app(), base_url="https://testserver", follow_redirects=False
    )
    other.cookies.set(auth.SESSION_COOKIE, copied)
    assert other.get("/worlds/test-world/summary").status_code != 401
    monkeypatch.setenv("MANTLE_BLOOM_SESSION_SECRET", "r" * 40)
    assert other.get("/worlds/test-world/summary").status_code == 401


def test_a_finished_sign_in_cannot_be_replayed_in_the_same_browser(monkeypatch, remote):
    """The callback clears the state cookie, so a second callback with the same `state`
    and `code` starts no new session (#920)."""
    _fake_github(monkeypatch, {"id": OWNER_ID, "login": "owner"})
    state = _start(remote)
    params = {"code": "abc", "state": state}
    assert remote.get("/auth/github/callback", params=params).headers["location"] == "/"
    assert auth.STATE_COOKIE not in remote.cookies
    remote.cookies.delete(auth.SESSION_COOKIE)
    again = remote.get("/auth/github/callback", params=params)
    assert again.headers["location"] == "/login?error=state"
    assert auth.SESSION_COOKIE not in remote.cookies


@pytest.mark.usefixtures("google")
def test_google_start_redirects_with_state_pkce_and_openid_scope(remote):
    resp = remote.get("/auth/google")
    url = urllib.parse.urlsplit(resp.headers["location"])
    query = urllib.parse.parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.GOOGLE_AUTHORIZE_URL
    assert query["client_id"] == ["google-id"] and query["response_type"] == ["code"]
    assert query["redirect_uri"] == ["https://testserver/auth/google/callback"]
    assert query["scope"] == ["openid email profile"] and query[
        "code_challenge_method"
    ] == ["S256"]
    cookie = resp.cookies[auth.STATE_COOKIE]
    assert (
        auth.read_token(cookie, SECRET.encode(), "oauth-state-google")["state"]
        == query["state"][0]
    )
    assert "path=/auth/google" in resp.headers["set-cookie"].lower()


@pytest.mark.usefixtures("google")
def test_same_google_account_reaches_the_same_user(monkeypatch, remote):
    _google_sign_in(remote, monkeypatch)
    store = users.shared_store()
    first = store.user_for_identity("google", "1077")
    remote.post("/logout", headers={"Origin": "https://testserver"})
    assert remote.get("/auth/session").json()["user"] is None
    # A changed name or email is still the same account: it is keyed by `sub`.
    _google_sign_in(
        remote,
        monkeypatch,
        {**GOOGLE_USER, "name": "Ada King", "email": "new@example.com"},
    )
    assert store.user_for_identity("google", "1077") == first
    assert store.identity_email("google", "1077", first.id) == "new@example.com"
    assert remote.get("/auth/session").json()["user"] == {
        "name": "Ada Lovelace",
        "provider": "google",
        "tier": "free",
        "manage_subscription": False,
    }
    other = TestClient(
        _auth_app(), base_url="https://testserver", follow_redirects=False
    )
    _google_sign_in(other, monkeypatch, {**GOOGLE_USER, "sub": "2088"})
    assert store.user_for_identity("google", "2088").id != first.id


@pytest.mark.usefixtures("google")
def test_google_owner_id_collision_is_not_admin(monkeypatch, remote):
    """A Google `sub`, or a store user ID, equal to the owner's GitHub ID confers nothing:
    admin is read only from the GitHub session's `uid`."""
    store = users.shared_store()
    while store.create_user().id < OWNER_ID:
        pass
    _google_sign_in(remote, monkeypatch, {**GOOGLE_USER, "sub": str(OWNER_ID)})
    assert remote.get("/auth/session").json()["admin"] is False
    remote.cookies.set(
        auth.SESSION_COOKIE,
        auth.sign_token({"user": OWNER_ID}, SECRET.encode(), "session", 60),
    )
    assert remote.get("/auth/session").json()["admin"] is False
    assert remote.get("/worlds/test-world/summary").status_code == 403


@pytest.mark.usefixtures("google")
@pytest.mark.parametrize(
    "info",
    [
        {"name": "No Subject"},
        {"sub": ""},
        {"sub": 1077},
    ],
)
def test_google_response_without_a_subject_gets_no_session(monkeypatch, remote, info):
    resp = _google_sign_in(remote, monkeypatch, info)
    assert resp.headers["location"] == "/login?error=google"
    assert auth.SESSION_COOKIE not in remote.cookies


@pytest.mark.usefixtures("google")
@pytest.mark.parametrize(
    "info, email",
    [
        (GOOGLE_USER, "ada@example.com"),
        ({**GOOGLE_USER, "email_verified": False}, None),
        ({**GOOGLE_USER, "email_verified": "true"}, None),
        ({**GOOGLE_USER, "email": " "}, None),
        ({**GOOGLE_USER, "email": "bad\n@example.com"}, None),
        ({**GOOGLE_USER, "email": "a@x.com,b@x.com"}, None),
        ({"sub": "1077"}, None),
    ],
)
def test_only_a_verified_google_email_is_stored(monkeypatch, remote, info, email):
    _google_sign_in(remote, monkeypatch)
    seen = []
    store = users.shared_store()
    link = store.link_identity
    monkeypatch.setattr(
        store,
        "link_identity",
        lambda *a, **kw: (seen.append(kw.get("email")), link(*a, **kw))[1],
    )
    assert _google_sign_in(remote, monkeypatch, info).headers["location"] == "/view"
    assert seen == [email]
    user = store.user_for_identity("google", "1077")
    assert store.identity_email("google", "1077", user.id) == email


@pytest.mark.usefixtures("google")
def test_overlong_google_name_is_trimmed(monkeypatch, remote):
    _google_sign_in(remote, monkeypatch, {**GOOGLE_USER, "name": "x" * 500})
    assert (
        remote.get("/auth/session").json()["user"]["name"]
        == "x" * users.MAX_DISPLAY_NAME_LEN
    )


@pytest.mark.usefixtures("google")
@pytest.mark.parametrize(
    "params, error",
    [
        ({"error": "access_denied", "state": "x"}, "denied"),
        ({"code": "abc", "state": "wrong"}, "state"),
        ({"code": "abc"}, "state"),
    ],
)
def test_google_callback_failures_redirect_to_login(monkeypatch, remote, params, error):
    _fake_google(monkeypatch, GOOGLE_USER)
    remote.get("/auth/google")
    resp = remote.get("/auth/google/callback", params=params)
    assert resp.headers["location"] == f"/login?error={error}"
    assert auth.SESSION_COOKIE not in remote.cookies


@pytest.mark.usefixtures("google")
def test_github_state_cannot_complete_a_google_sign_in(monkeypatch, remote):
    _fake_google(monkeypatch, GOOGLE_USER)
    state = _start(remote)
    # Replay the GitHub flow's cookie on Google's callback, as if its path scoping failed.
    cookie = remote.cookies.get(auth.STATE_COOKIE)
    stolen = TestClient(
        _auth_app(),
        base_url="https://testserver",
        follow_redirects=False,
        cookies={auth.STATE_COOKIE: cookie},
    )
    resp = stolen.get("/auth/google/callback", params={"code": "abc", "state": state})
    assert resp.headers["location"] == "/login?error=state"


@pytest.mark.usefixtures("google")
def test_google_token_failure_is_reported(monkeypatch, remote):
    _fake_google(monkeypatch, GOOGLE_USER, token={"error": "invalid_grant"})
    start = remote.get("/auth/google")
    state = urllib.parse.parse_qs(
        urllib.parse.urlsplit(start.headers["location"]).query
    )["state"][0]
    resp = remote.get("/auth/google/callback", params={"code": "abc", "state": state})
    assert resp.headers["location"] == "/login?error=google"


def test_google_unconfigured_fails_closed(monkeypatch, remote):
    assert remote.get("/auth/google").headers["location"] == "/login?error=unconfigured"
    assert remote.get(
        "/auth/google/callback", params={"code": "a", "state": "b"}
    ).headers["location"] == ("/login?error=unconfigured")
    assert 'href="/auth/google"' not in remote.get("/login").text
    # A user session minted while Google was configured stops counting once it isn't.
    user = users.shared_store().create_user("Ada")
    remote.cookies.set(
        auth.SESSION_COOKIE,
        auth.sign_token({"user": user.id}, SECRET.encode(), "session", 60),
    )
    assert remote.get("/auth/session").json()["user"] is None


@pytest.mark.usefixtures("google")
def test_session_for_a_missing_user_is_signed_out(monkeypatch, remote):
    _google_sign_in(remote, monkeypatch)
    # A memory-backed store after a restart, or a deleted user.
    monkeypatch.setattr(users, "_shared", users.MemoryUserStore())
    assert remote.get("/auth/session").json()["user"] is None


@pytest.mark.usefixtures("google")
def test_login_page_offers_google_without_the_github_login(monkeypatch, remote):
    both = remote.get("/login").text
    assert 'href="/auth/google"' in both and "Sign in with Google" in both
    assert 'href="/auth/github"' in both and "Administrator" in both
    for name in ("CLIENT_ID", "CLIENT_SECRET", "OWNER_ID"):
        monkeypatch.delenv(f"MANTLE_BLOOM_GITHUB_{name}", raising=False)
    page = remote.get("/login").text
    assert 'href="/auth/google"' in page and 'href="/auth/github"' not in page
    assert "configured" not in page
    assert remote.get("/auth/session").json()["login_available"] is True


@pytest.mark.usefixtures("google")
def test_owner_github_session_is_unaffected_by_google(monkeypatch, remote):
    _sign_in(remote, monkeypatch)
    session = remote.get("/auth/session").json()
    assert session["admin"] is True and session["user"] is None
