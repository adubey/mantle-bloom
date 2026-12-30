"""Hosted sign-in, session cookies and route authorization (#372, #1023).

Only the configured numeric GitHub owner ID can mint an admin session (`uid`).
All other sign-ins name a store account (`user`), even when linked by email.
Rotating MANTLE_BLOOM_SESSION_SECRET signs everyone out.

Requests made on this machine -- a loopback client, a loopback `Host`, and no proxy forwarding
headers -- skip login (the #372 thread), so `bin/restart.sh` and the desktop build keep working
with no OAuth app configured. A reverse proxy on the same host connects from loopback too, so
the `Host` and forwarding-header checks are what keep its traffic out of the bypass. Set
`MANTLE_BLOOM_LOCAL_NO_LOGIN=0` behind a proxy that rewrites `Host` and strips those headers.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass

import jwt
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from . import login_page, users

SESSION_COOKIE = "mb_session"
STATE_COOKIE = "mb_oauth_state"
SESSION_MAX_AGE_S = 14 * 24 * 3600
# The authorize-and-return round trip happens in seconds; ten minutes is generous.
STATE_MAX_AGE_S = 10 * 60
# Shorter secrets make the HMAC guessable offline from a single cookie.
MIN_SESSION_SECRET_BYTES = 32

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"
# Google's OpenID Connect endpoints. They are fixed, so the discovery document isn't fetched.
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
PROVIDER_TIMEOUT_S = 10
APPLE_ISSUER = "https://appleid.apple.com"
_APPLE_KEYS = jwt.PyJWKClient(f"{APPLE_ISSUER}/auth/keys", timeout=PROVIDER_TIMEOUT_S)
META_GRAPH = "https://graph.facebook.com/v27.0"


@dataclass(frozen=True)
class Provider:
    authorize_url: str
    token_url: str
    scope: str


PROVIDERS = {
    "github": Provider(GITHUB_AUTHORIZE_URL, GITHUB_TOKEN_URL, "user:email"),
    "google": Provider(GOOGLE_AUTHORIZE_URL, GOOGLE_TOKEN_URL, "openid email profile"),
    "apple": Provider(f"{APPLE_ISSUER}/auth/authorize", f"{APPLE_ISSUER}/auth/token", "email"),
    "meta": Provider("https://www.facebook.com/v27.0/dialog/oauth", f"{META_GRAPH}/oauth/access_token", "public_profile"),
}

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_LOOPBACK_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1"})
# Any of these on a loopback request means a proxy relayed it from elsewhere. Every
# `X-Forwarded-*` header counts, not just -For/-Host: a proxy that rewrites Host to localhost
# may forward only -Proto or -Port (PR #377 review).
_PROXY_HEADERS = frozenset({
    "forwarded", "via", "x-real-ip", "x-client-ip", "true-client-ip", "cf-connecting-ip",
    "fastly-client-ip", "x-original-forwarded-for",
})
_PROXY_HEADER_PREFIX = "x-forwarded"

# /login?error=<code> only ever shows one of these, so the page never reflects input.
LOGIN_ERRORS = {
    "denied": "Sign-in was cancelled.",
    "state": "That sign-in attempt expired or was already used. Please try again.",
    "github": "Couldn't reach GitHub to finish signing in. Please try again.",
    "apple": "Couldn’t finish signing in with Apple. Please try again.",
    "meta": "Couldn’t finish signing in with Facebook. Please try again.",
    "google": "Couldn't reach Google to finish signing in. Please try again.",
    "unconfigured": "Sign-in isn't configured on this server.",
}


@dataclass(frozen=True)
class AuthConfig:
    clients: dict[str, tuple[str, str]]
    owner_id: int | None
    session_secret: bytes
    public_url: str
    local_no_login: bool

    @property
    def login_configured(self) -> bool:
        return bool(self.clients)


def load_config(request: Request | None = None) -> AuthConfig:
    """Read the auth settings from the environment on every call, so tests and a restarted
    process see changes without a reload."""
    owner = os.environ.get("MANTLE_BLOOM_GITHUB_OWNER_ID", "").strip()
    secret = os.environ.get("MANTLE_BLOOM_SESSION_SECRET", "").encode()
    clients = {}
    if len(secret) >= MIN_SESSION_SECRET_BYTES:
        for name in PROVIDERS:
            prefix = f"MANTLE_BLOOM_{name.upper()}_CLIENT_"
            client_id = os.environ.get(prefix + "ID", "").strip()
            client_secret = os.environ.get(prefix + "SECRET", "").strip()
            if client_id and client_secret:
                clients[name] = (client_id, client_secret)
    return AuthConfig(
        clients=clients,
        owner_id=int(owner) if owner.isdecimal() else None,
        session_secret=secret,
        public_url=os.environ.get("MANTLE_BLOOM_PUBLIC_URL", "").strip().rstrip("/"),
        local_no_login=(
            os.environ.get("MANTLE_BLOOM_LOCAL_NO_LOGIN", "1").strip() != "0"
            and (request is None or request.scope.get("mantle_bloom_allow_local", True))
        ),
    )


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _same(a: str, b: str) -> bool:
    # compare_digest raises on non-ASCII str; a crafted cookie or query value must just fail.
    return hmac.compare_digest(a.encode(), b.encode())


def _mac(secret: bytes, purpose: str, body: str) -> str:
    # `purpose` keeps a token minted for one cookie from validating as the other.
    return _b64(hmac.new(secret, f"{purpose}.{body}".encode(), hashlib.sha256).digest())


def sign_token(payload: dict, secret: bytes, purpose: str, max_age_s: int) -> str:
    body = _b64(json.dumps({**payload, "exp": int(time.time()) + max_age_s}, separators=(",", ":")).encode())
    return f"{body}.{_mac(secret, purpose, body)}"


def read_token(token: str | None, secret: bytes, purpose: str) -> dict | None:
    """The payload of a token `sign_token` made with the same secret and purpose, or None if
    it's missing, forged, malformed or expired."""
    if not token or not secret or token.count(".") != 1:
        return None
    body, mac = token.split(".")
    if not _same(mac, _mac(secret, purpose, body)):
        return None
    try:
        payload = json.loads(_unb64(body))
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("exp"), int) or payload["exp"] < time.time():
        return None
    return payload


def is_local_request(request: Request, config: AuthConfig) -> bool:
    if not config.local_no_login or request.client is None:
        return False
    try:
        if not ipaddress.ip_address(request.client.host).is_loopback:
            return False
    except ValueError:
        return False
    if request.url.hostname not in _LOOPBACK_HOSTNAMES:
        return False
    return not any(_is_proxy_header(name) for name in request.headers.keys())


def _is_proxy_header(name: str) -> bool:
    # Starlette lowercases header names.
    return name in _PROXY_HEADERS or name.startswith(_PROXY_HEADER_PREFIX)


def session_user(request: Request, config: AuthConfig) -> dict | None:
    """The signed-in owner's session payload, or None. The ID is checked against the current
    owner, not just the signature, so changing the owner ID revokes old sessions."""
    if "github" not in config.clients or config.owner_id is None:
        return None
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session")
    if payload is None or payload.get("uid") != config.owner_id:
        return None
    return payload


def signed_in_user(request: Request, config: AuthConfig) -> tuple[users.User, str] | None:
    """The store user behind a provider session and the provider they signed in with, or
    None (#929). The user is looked up on every call, so a session outlives neither its
    user nor, on a memory-backed store, a restart. Never admin: see `session_user`."""
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session")
    if payload is None:
        return None
    provider = payload.get("via")
    if not isinstance(provider, str) or provider not in config.clients:
        return None
    user_id = payload.get("user")
    # bool is an int subclass; a forged-shape payload must not index the store with True.
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None
    user = users.shared_store().get_user(user_id)
    return None if user is None else (user, provider)


def is_admin(request: Request, config: AuthConfig) -> bool:
    return is_local_request(request, config) or session_user(request, config) is not None


@dataclass(frozen=True)
class Actor:
    """Who is making the current request: admin, paid user, or free user (#953, #1022)."""

    is_admin: bool
    user_id: int | None = None
    is_paid: bool = False


# Set per HTTP request by AuthMiddleware so /worlds/* handlers can check ownership without
# threading `request` through every route. Anyio copies contextvars into sync-endpoint
# worker threads, so `current_actor()` is visible inside sync FastAPI handlers. Defaults to
# non-admin so an ungated caller never fails open.
_CURRENT_ACTOR: contextvars.ContextVar[Actor | None] = contextvars.ContextVar("mantle_bloom_actor", default=None)


def current_actor() -> Actor:
    return _CURRENT_ACTOR.get() or Actor(is_admin=False)


def request_actor(request: Request, config: AuthConfig) -> Actor | None:
    """Authenticated caller (`admin`, `paid`, or `free`), or None when signed out."""
    if is_admin(request, config):
        return Actor(is_admin=True)
    signed_in = signed_in_user(request, config)
    if signed_in is not None:
        user = signed_in[0]
        is_paid = users.shared_store().tier(user.id) == "paid"
        return Actor(is_admin=False, user_id=user.id, is_paid=is_paid)
    return None


def _origin_of(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}"


def is_cross_site_write(request: Request, config: AuthConfig, extra_origins: frozenset[str]) -> bool:
    """Whether a state-changing request came from another site's page. Browsers attach
    `Origin` to every POST, so a write without one is a non-browser client (curl, a script),
    which can't ride a victim's cookie anyway. `Sec-Fetch-Site` covers older browsers that
    omit `Origin` on same-origin posts.

    Same-site means the `Host` the request arrived with, or `MANTLE_BLOOM_PUBLIC_URL` for a
    proxy that rewrites `Host`. The dev frontend's origins count only for local requests, so
    a page on the owner's own localhost can't post to a remote deployment (PR #377 review)."""
    if request.method in _SAFE_METHODS:
        return False
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site") == "cross-site"
    # Apple requires a cross-site form POST for email scope. Only this callback
    # accepts that origin, and still checks provider-bound state and nonce (#1023).
    if (origin == APPLE_ISSUER and request.method == "POST"
            and _route_path(request.scope)[1] == "/auth/apple/callback"):
        return False
    if config.public_url and origin == _origin_of(config.public_url):
        return False
    if origin in extra_origins and is_local_request(request, config):
        return False
    return urllib.parse.urlsplit(origin).netloc != request.headers.get("host")


def _route_path(scope) -> tuple[str, str]:
    """(root_path, the path the router matches). Starlette keeps root_path inside
    scope["path"] (uvicorn --root-path, a mount) and strips it when routing, so the guard must
    strip it too or /<prefix>/worlds/{world_id}/... slips past (PR #377 review)."""
    path, root = scope["path"], scope.get("root_path", "")
    if root and (path == root or path.startswith(root + "/")):
        return root, path[len(root):] or "/"
    return root, path


def _is_admin_only_route(path: str) -> bool:
    # /debug/scenarios, generate_debug, and replay-logs stay owner/local-only (#953).
    # /range/api: the mountain-range view's simulation is heavy compute (range_api.py).
    return (path.startswith(("/debug/", "/range/api/"))
            or path.endswith("/generate_debug") or path.endswith("/replay-logs"))


def _is_world_route(path: str) -> bool:
    return path == "/worlds" or path.startswith("/worlds/") or _is_admin_only_route(path)


def _is_free_world_read_route(method: str, path: str) -> bool:
    """Signed-in free users may only list their owned worlds and export `.bloom` saves (#1022)."""
    if method not in ("GET", "HEAD"):
        return False
    if path == "/worlds":
        return True
    parts = path.split("/")
    return len(parts) == 4 and parts[0] == "" and parts[1] == "worlds" and bool(parts[2]) and parts[3] == "save"


def gate_resolved(
    request: Request,
    config: AuthConfig,
    extra_origins: frozenset[str],
    actor: Actor | None,
) -> Response | None:
    """The response that refuses `request` for a pre-resolved `actor`, or None."""
    if is_cross_site_write(request, config, extra_origins):
        return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    root, path = _route_path(request.scope)
    can_open_app = actor is not None and (actor.is_admin or actor.is_paid)
    if path == "/" and request.method in ("GET", "HEAD") and not can_open_app:
        return RedirectResponse(f"{root}/view", status_code=302)
    if _is_admin_only_route(path) and (actor is None or not actor.is_admin):
        if actor is not None:
            return JSONResponse({"detail": "Admin required"}, status_code=403)
        return JSONResponse({"detail": "Login required"}, status_code=401)
    if _is_world_route(path):
        if actor is None:
            return JSONResponse({"detail": "Login required"}, status_code=401)
        if not can_open_app and not _is_free_world_read_route(request.method, path):
            return JSONResponse({"detail": "Paid subscription required"}, status_code=403)
    return None


def gate(request: Request, config: AuthConfig, extra_origins: frozenset[str]) -> Response | None:
    """The response that refuses `request`, or None to let it through."""
    return gate_resolved(request, config, extra_origins, request_actor(request, config))


class AuthMiddleware:
    """Pure ASGI rather than BaseHTTPMiddleware, so the streamed /worlds/{world_id}/generate,
    /worlds/{world_id}/step and /worlds/{world_id}/animate responses pass through untouched."""

    def __init__(self, app, extra_origins: frozenset[str] = frozenset(), *, allow_local: bool = True):
        self.app = app
        self.extra_origins = extra_origins
        self.allow_local = allow_local

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        scope["mantle_bloom_allow_local"] = self.allow_local
        request = Request(scope)
        config = load_config(request)
        _, path = _route_path(scope)
        # Only resolve the store-backed actor on gated paths (/, /worlds/*, /debug/*) so
        # healthchecks, static assets, and public long-polls don't hit the user DB lock.
        actor = request_actor(request, config) if (path == "/" or _is_world_route(path)) else None
        refusal = gate_resolved(request, config, self.extra_origins, actor)
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        token = _CURRENT_ACTOR.set(actor)
        try:
            await self.app(scope, receive, send)
        finally:
            _CURRENT_ACTOR.reset(token)


class ProviderError(Exception):
    pass


def _http_json(req: urllib.request.Request) -> dict | list:
    try:
        with urllib.request.urlopen(req, timeout=PROVIDER_TIMEOUT_S) as resp:
            return json.load(resp)
    except (OSError, ValueError) as exc:
        raise ProviderError("provider request failed") from exc


def _object(req: urllib.request.Request) -> dict:
    data = _http_json(req)
    if not isinstance(data, dict) or "error" in data:
        raise ProviderError("unexpected sign-in provider response")
    return data


@dataclass(frozen=True)
class Identity:
    subject: str
    name: str | None
    verified_email: str | None = None


def _verified_address(email: object) -> str | None:
    if not isinstance(email, str) or not email.isprintable():
        return None
    return email if re.fullmatch(r"[^@,;<>\s]+@[^@,;<>\s]+", email) else None


def _subject(info: dict, key: str) -> str:
    value = info.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProviderError("missing account ID")
    return value


def _github_identity(headers: dict, owner_id: int | None) -> Identity:
    info = _object(urllib.request.Request(GITHUB_USER_URL, headers=headers))
    uid = info.get("id")
    if type(uid) is not int or uid <= 0:
        raise ProviderError("invalid GitHub ID")
    email = None
    if uid != owner_id:
        # The public profile's email has no verification flag. Only use the primary
        # address explicitly verified by GitHub, never an arbitrary alias (#1023).
        addresses = _http_json(urllib.request.Request(GITHUB_EMAILS_URL, headers=headers))
        if not isinstance(addresses, list):
            raise ProviderError("unexpected GitHub email response")
        email = next((
            _verified_address(item.get("email")) for item in addresses
            if isinstance(item, dict) and item.get("primary") is True and item.get("verified") is True
        ), None)
    login = info.get("login")
    return Identity(str(uid), login if uid == owner_id else info.get("name") or login, email)


def _apple_nonce(verifier: str) -> str:
    return _b64(hashlib.sha256(f"apple-nonce:{verifier}".encode()).digest())


def _apple_identity(token: dict, client_id: str, verifier: str) -> Identity:
    # Apple has no userinfo endpoint. Trust only the signed token received directly
    # from the token endpoint, never profile data posted by the browser.
    encoded = _subject(token, "id_token")
    try:
        key = _APPLE_KEYS.get_signing_key_from_jwt(encoded)
        info = jwt.decode(
            encoded, key.key, algorithms=["RS256"], audience=client_id, issuer=APPLE_ISSUER,
            options={"require": ["exp", "iat", "sub", "nonce"]},
        )
    except (jwt.PyJWTError, ValueError, TypeError, OSError) as exc:
        raise ProviderError("invalid Apple token") from exc
    if not _same(_subject(info, "nonce"), _apple_nonce(verifier)):
        raise ProviderError("wrong Apple nonce")
    verified = info.get("email_verified")
    email = _verified_address(info.get("email")) if verified is True or verified == "true" else None
    return Identity(_subject(info, "sub"), None, email)


def _fetch_identity(config: AuthConfig, provider: str, code: str, verifier: str, redirect_uri: str) -> Identity:
    client_id, secret = config.clients[provider]
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code", "client_id": client_id, "client_secret": secret,
        "code": code, "redirect_uri": redirect_uri, "code_verifier": verifier,
    }).encode()
    token = _object(urllib.request.Request(
        PROVIDERS[provider].token_url, data=form, headers={"Accept": "application/json"}, method="POST",
    ))
    if provider == "apple":
        return _apple_identity(token, client_id, verifier)
    access = _subject(token, "access_token")
    headers = {"Accept": "application/json", "Authorization": f"Bearer {access}", "User-Agent": "mantle-bloom"}
    if provider == "github":
        return _github_identity(headers, config.owner_id)
    if provider == "meta":
        # Facebook Login has no per-address verification claim. Request no email.
        proof = hmac.new(secret.encode(), access.encode(), hashlib.sha256).hexdigest()
        url = f"{META_GRAPH}/me?fields=id,name&appsecret_proof={proof}"
        profile = _object(urllib.request.Request(url, headers=headers))
        return Identity(_subject(profile, "id"), profile.get("name"))
    info = _object(urllib.request.Request(GOOGLE_USERINFO_URL, headers=headers))
    email = _verified_address(info.get("email")) if info.get("email_verified") is True else None
    return Identity(_subject(info, "sub"), info.get("name"), email)


def _set_cookie(response: Response, name: str, value: str, max_age: int, path: str = "/") -> None:
    response.set_cookie(name, value, max_age=max_age, path=path, secure=True, httponly=True, samesite="lax")


def _delete_cookie(response: Response, name: str, path: str = "/") -> None:
    response.delete_cookie(name, path=path, secure=True, httponly=True, samesite="lax")


def _callback_url(request: Request, config: AuthConfig, provider: str) -> str:
    # Behind a TLS-terminating proxy, request.base_url says http://; MANTLE_BLOOM_PUBLIC_URL
    # pins the URL that's registered with the provider's OAuth app.
    base = config.public_url or str(request.base_url).rstrip("/")
    return f"{base}/auth/{provider}/callback"


def _login_failure(code: str, provider: str) -> RedirectResponse:
    response = RedirectResponse(f"/login?error={code}", status_code=303)
    _delete_cookie(response, STATE_COOKIE, path=f"/auth/{provider}")
    return response


# Pages a sign-in may return to (#1236). A fixed list, never the caller's text, so the sign-in
# can't be turned into a redirect to another site.
_RETURN_PATHS = frozenset({"/teacher"})


def _start_oauth(
    config: AuthConfig, provider: str, authorize_url: str, params: dict, back: str | None = None,
) -> Response:
    """Redirect to a provider's authorize page with fresh state and a PKCE challenge, both
    kept in a signed cookie scoped to that provider's routes."""
    state = secrets.token_urlsafe(24)
    # Send S256 on every flow. Apple also binds the identity token to this browser via nonce.
    verifier = secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    if provider == "apple":
        params.update(response_mode="form_post", nonce=_apple_nonce(verifier))
    query = urllib.parse.urlencode({
        **params, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    response = RedirectResponse(f"{authorize_url}?{query}", status_code=303)
    # The purpose names the provider, so one provider's state can't complete another's flow.
    payload = {"state": state, "verifier": verifier}
    if back in _RETURN_PATHS:
        payload["next"] = back
    token = sign_token(payload, config.session_secret, f"oauth-state-{provider}", STATE_MAX_AGE_S)
    response.set_cookie(
        STATE_COOKIE, token, max_age=STATE_MAX_AGE_S, path=f"/auth/{provider}",
        secure=True, httponly=True, samesite="none" if provider == "apple" else "lax",
    )
    return response


def _signed_in(config: AuthConfig, provider: str, payload: dict, destination: str) -> RedirectResponse:
    response = RedirectResponse(destination, status_code=303)
    _delete_cookie(response, STATE_COOKIE, path=f"/auth/{provider}")
    session = sign_token(payload, config.session_secret, "session", SESSION_MAX_AGE_S)
    _set_cookie(response, SESSION_COOKIE, session, SESSION_MAX_AGE_S)
    return response


router = APIRouter()


@router.get("/login", include_in_schema=False)
def login(request: Request, error: str | None = None, demo: bool = False, next: str | None = None) -> Response:
    config = load_config(request)
    if is_admin(request, config) and not demo:
        return RedirectResponse("/", status_code=303)
    message = LOGIN_ERRORS.get((error or "") if config.login_configured else "unconfigured")
    return HTMLResponse(login_page.render(config.clients, message, next == "/teacher"))


def google_session_email(request: Request, user_id: int) -> str | None:
    """Older cookies lack a subject. Require another Google sign-in before emailing a join link (#1445)."""
    config = load_config(request)
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session") or {}
    subject = payload.get("google_sub")
    if payload.get("via") != "google" or payload.get("user") != user_id or not isinstance(subject, str):
        return None
    return users.shared_store().identity_email("google", subject, user_id)


def _complete_login(request: Request, provider: str, params: dict) -> Response:
    config = load_config()
    if provider not in config.clients:
        return _login_failure("unconfigured", provider)
    if params.get("error"):
        return _login_failure("denied", provider)
    code, state = params.get("code"), params.get("state")
    expected = read_token(request.cookies.get(STATE_COOKIE), config.session_secret, f"oauth-state-{provider}")
    if not code or not state or not expected or not _same(state, expected["state"]):
        return _login_failure("state", provider)
    try:
        redirect_uri = _callback_url(request, config, provider)
        identity = _fetch_identity(config, provider, code, expected["verifier"], redirect_uri)
    except ProviderError:
        return _login_failure(provider, provider)

    if provider == "github" and config.owner_id is not None and identity.subject == str(config.owner_id):
        return _signed_in(config, provider, {"uid": config.owner_id, "login": identity.name or ""}, "/")

    name = identity.name
    display_name = name.strip()[:users.MAX_DISPLAY_NAME_LEN] if isinstance(name, str) else None
    user = users.shared_store().resolve_identity(
        provider, identity.subject, display_name or None, identity.verified_email,
    )
    payload = {"user": user.id, "via": provider}
    if provider == "google" and identity.verified_email:
        payload["google_sub"] = identity.subject
    destination = expected.get("next")
    return _signed_in(config, provider, payload, destination if destination in _RETURN_PATHS else "/view")


def _register_provider(provider: str, settings: Provider) -> None:
    # Bind the provider at registration, never from an unchecked request parameter.
    @router.get(f"/auth/{provider}", include_in_schema=False)
    def start(request: Request, next: str | None = None) -> Response:
        config = load_config()
        if provider not in config.clients:
            return RedirectResponse("/login?error=unconfigured", status_code=303)
        return _start_oauth(config, provider, settings.authorize_url, {
            "client_id": config.clients[provider][0],
            "redirect_uri": _callback_url(request, config, provider),
            "response_type": "code",
            "scope": settings.scope,
        }, back=next)

    if provider != "apple":
        @router.get(f"/auth/{provider}/callback", include_in_schema=False)
        def callback(request: Request) -> Response:
            return _complete_login(request, provider, dict(request.query_params))


for _provider, _settings in PROVIDERS.items():
    _register_provider(_provider, _settings)


@router.post("/auth/apple/callback", include_in_schema=False)
async def apple_callback(request: Request) -> Response:
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/x-www-form-urlencoded":
        return _login_failure("state", "apple")
    try:
        params = dict(urllib.parse.parse_qsl((await request.body()).decode(), max_num_fields=12))
    except ValueError:
        return _login_failure("state", "apple")
    return await run_in_threadpool(_complete_login, request, "apple", params)


@router.post("/logout", include_in_schema=False)
def logout() -> Response:
    # AuthMiddleware has already refused a cross-site post here.
    response = RedirectResponse("/view", status_code=303)
    _delete_cookie(response, SESSION_COOKIE)
    return response


@router.get("/auth/session")
def auth_session(request: Request) -> dict:
    # Function-local import breaks the circular dependency with billing (which imports auth).
    from . import billing, class_email

    config = load_config(request)
    session = session_user(request, config)
    local = is_local_request(request, config)
    signed_in = signed_in_user(request, config)
    user_payload: dict | None = None
    if signed_in is not None:
        store = users.shared_store()
        sub = store.get_subscription(signed_in[0].id)
        user_payload = {
            "name": signed_in[0].display_name,
            "provider": signed_in[1],
            "tier": store.tier(signed_in[0].id),
            "manage_subscription": billing.can_manage_subscription(sub),
        }
    return {
        "admin": local or session is not None,
        "local": local,
        "login": session.get("login") if session else None,
        "login_available": config.login_configured,
        "billing_available": billing.load_config().configured,
        "email_available": "google" in config.clients and class_email.configured(config.public_url),
        # A signed-in user (#929, #945): identity and subscription status for UI controls.
        "user": user_payload,
    }
