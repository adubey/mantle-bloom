"""Single-owner GitHub login guarding the full app (#372).

The full app at `/`, every `/worlds/{world_id}/*` route, and `/debug/scenarios` are for
one person: the GitHub account whose numeric user ID is in
`MANTLE_BLOOM_GITHUB_OWNER_ID`. The ID is stable where the login name
isn't -- a renamed or recycled login can't inherit admin. Everyone else is sent to `/view`.

Sessions are stateless: an HMAC-signed cookie carrying the owner's ID and an expiry, so there's
no session store to add. Rotating `MANTLE_BLOOM_SESSION_SECRET` signs everyone out. CSRF is
refused by origin: a state-changing request whose `Origin` isn't this server's own (or the
dev frontend's) is rejected before it reaches a route. The session cookie is also
`SameSite=Lax`, so a cross-site form post never carries it in the first place.

Requests made on this machine -- a loopback client, a loopback `Host`, and no proxy forwarding
headers -- skip login (the #372 thread), so `bin/restart.sh` and the desktop build keep working
with no OAuth app configured. A reverse proxy on the same host connects from loopback too, so
the `Host` and forwarding-header checks are what keep its traffic out of the bypass. Set
`MANTLE_BLOOM_LOCAL_NO_LOGIN=0` behind a proxy that rewrites `Host` and strips those headers.

Without a complete OAuth configuration, the guard fails closed: remote requests get no admin
access, and `/login` says login isn't configured.

Google sign-in (#929, the first of #560's providers) makes signed-in free users. It is a
second kind of session in the same cookie: its payload names a row in the user store
(`users.py`) under `user`, where the owner's carries the GitHub ID under `uid`. Admin is
read only from `uid`, so no Google account, the owner's own included, can become admin.
Google is configured by its own two variables and works with or without the GitHub login.
"""

from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

from . import users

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
# Google's OpenID Connect endpoints. They are fixed, so the discovery document isn't fetched.
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
PROVIDER_TIMEOUT_S = 10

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
    "denied": "GitHub sign-in was cancelled.",
    "state": "That sign-in attempt expired or was already used. Please try again.",
    "github": "Couldn't reach GitHub to finish signing in. Please try again.",
    "forbidden": "That GitHub account isn't allowed to administer this server.",
    "google": "Couldn't reach Google to finish signing in. Please try again.",
    "unconfigured": "Sign-in isn't configured on this server.",
}


@dataclass(frozen=True)
class AuthConfig:
    client_id: str
    client_secret: str
    owner_id: int | None
    session_secret: bytes
    public_url: str
    local_no_login: bool
    google_client_id: str = ""
    google_client_secret: str = ""

    @property
    def login_configured(self) -> bool:
        """Whether the owner's GitHub login, the only way to admin, is usable."""
        return bool(
            self.client_id
            and self.client_secret
            and self.owner_id is not None
            and len(self.session_secret) >= MIN_SESSION_SECRET_BYTES
        )

    @property
    def google_configured(self) -> bool:
        # No owner ID needed: a Google session is never admin (#929).
        return bool(
            self.google_client_id
            and self.google_client_secret
            and len(self.session_secret) >= MIN_SESSION_SECRET_BYTES
        )


def load_config(request: Request | None = None) -> AuthConfig:
    """Read the auth settings from the environment on every call, so tests and a restarted
    process see changes without a reload."""
    owner = os.environ.get("MANTLE_BLOOM_GITHUB_OWNER_ID", "").strip()
    return AuthConfig(
        client_id=os.environ.get("MANTLE_BLOOM_GITHUB_CLIENT_ID", "").strip(),
        client_secret=os.environ.get("MANTLE_BLOOM_GITHUB_CLIENT_SECRET", "").strip(),
        owner_id=int(owner) if owner.isdigit() else None,
        session_secret=os.environ.get("MANTLE_BLOOM_SESSION_SECRET", "").encode(),
        public_url=os.environ.get("MANTLE_BLOOM_PUBLIC_URL", "").strip().rstrip("/"),
        local_no_login=(
            os.environ.get("MANTLE_BLOOM_LOCAL_NO_LOGIN", "1").strip() != "0"
            and (request is None or request.scope.get("mantle_bloom_allow_local", True))
        ),
        google_client_id=os.environ.get("MANTLE_BLOOM_GOOGLE_CLIENT_ID", "").strip(),
        google_client_secret=os.environ.get("MANTLE_BLOOM_GOOGLE_CLIENT_SECRET", "").strip(),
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
    if not config.login_configured:
        return None
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session")
    if payload is None or payload.get("uid") != config.owner_id:
        return None
    return payload


def signed_in_user(request: Request, config: AuthConfig) -> tuple[users.User, str] | None:
    """The store user behind a provider session and the provider they signed in with, or
    None (#929). The user is looked up on every call, so a session outlives neither its
    user nor, on a memory-backed store, a restart. Never admin: see `session_user`."""
    if not config.google_configured:
        return None
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session")
    if payload is None:
        return None
    user_id = payload.get("user")
    # bool is an int subclass; a forged-shape payload must not index the store with True.
    if not isinstance(user_id, int) or isinstance(user_id, bool):
        return None
    user = users.shared_store().get_user(user_id)
    return None if user is None else (user, str(payload.get("via", "")))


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


def _http_json(req: urllib.request.Request) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=PROVIDER_TIMEOUT_S) as resp:
            payload = json.load(resp)
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise ProviderError(str(exc)) from exc
    if not isinstance(payload, dict):
        raise ProviderError("unexpected sign-in provider response")
    return payload


def fetch_github_user(config: AuthConfig, code: str, verifier: str, redirect_uri: str) -> dict:
    """Trade an authorization code for the GitHub user it was issued to."""
    form = urllib.parse.urlencode({
        "client_id": config.client_id,
        "client_secret": config.client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }).encode()
    token = _http_json(urllib.request.Request(
        GITHUB_TOKEN_URL, data=form, headers={"Accept": "application/json"}, method="POST",
    ))
    access_token = token.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise ProviderError(f"token exchange failed: {token.get('error', 'no access_token')}")
    return _http_json(urllib.request.Request(GITHUB_USER_URL, headers={
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {access_token}",
        "User-Agent": "mantle-bloom",
    }))


def fetch_google_user(config: AuthConfig, code: str, verifier: str, redirect_uri: str) -> dict:
    """Trade an authorization code for the Google account it was issued to. The claims come
    from the userinfo endpoint over TLS, using the access token this server was just handed
    by the token endpoint, so there is no ID token whose signature needs checking."""
    form = urllib.parse.urlencode({
        "grant_type": "authorization_code",
        "client_id": config.google_client_id,
        "client_secret": config.google_client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": verifier,
    }).encode()
    token = _http_json(urllib.request.Request(
        GOOGLE_TOKEN_URL, data=form, headers={"Accept": "application/json"}, method="POST",
    ))
    access_token = token.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise ProviderError(f"token exchange failed: {token.get('error', 'no access_token')}")
    return _http_json(urllib.request.Request(GOOGLE_USERINFO_URL, headers={
        "Accept": "application/json",
        "Authorization": f"Bearer {access_token}",
    }))


def _set_cookie(response: Response, name: str, value: str, max_age: int, path: str = "/") -> None:
    response.set_cookie(name, value, max_age=max_age, path=path, secure=True, httponly=True, samesite="lax")


def _delete_cookie(response: Response, name: str, path: str = "/") -> None:
    response.delete_cookie(name, path=path, secure=True, httponly=True, samesite="lax")


def _callback_url(request: Request, config: AuthConfig, provider: str = "github") -> str:
    # Behind a TLS-terminating proxy, request.base_url says http://; MANTLE_BLOOM_PUBLIC_URL
    # pins the URL that's registered with the provider's OAuth app.
    base = config.public_url or str(request.base_url).rstrip("/")
    return f"{base}/auth/{provider}/callback"


def _login_failure(code: str, provider: str = "github") -> RedirectResponse:
    response = RedirectResponse(f"/login?error={code}", status_code=303)
    _delete_cookie(response, STATE_COOKIE, path=f"/auth/{provider}")
    return response


# Pages a sign-in may return to (#1236). A fixed list, never the caller's text, so the sign-in
# can't be turned into a redirect to another site.
_RETURN_PATHS = frozenset({"/teacher"})


def _state_return_path(request: Request, config: AuthConfig, provider: str, default: str) -> str:
    """The allowed page this sign-in started from, else `default`. The state cookie is signed,
    so the value is the one `_start_oauth` stored."""
    expected = read_token(request.cookies.get(STATE_COOKIE), config.session_secret, f"oauth-state-{provider}")
    back = expected.get("next") if expected else None
    return back if isinstance(back, str) and back in _RETURN_PATHS else default


def _start_oauth(
    config: AuthConfig, provider: str, authorize_url: str, params: dict, back: str | None = None,
) -> Response:
    """Redirect to a provider's authorize page with fresh state and a PKCE challenge, both
    kept in a signed cookie scoped to that provider's routes."""
    state = secrets.token_urlsafe(24)
    # PKCE, so a leaked authorization code is useless without this cookie's verifier.
    verifier = secrets.token_urlsafe(48)
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    query = urllib.parse.urlencode({
        **params, "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    })
    response = RedirectResponse(f"{authorize_url}?{query}", status_code=303)
    # The purpose names the provider, so one provider's state can't complete another's flow.
    payload = {"state": state, "verifier": verifier}
    if back in _RETURN_PATHS:
        payload["next"] = back
    token = sign_token(payload, config.session_secret, f"oauth-state-{provider}", STATE_MAX_AGE_S)
    _set_cookie(response, STATE_COOKIE, token, STATE_MAX_AGE_S, path=f"/auth/{provider}")
    return response


def _callback_verifier(
    request: Request, config: AuthConfig, provider: str, code: str | None, state: str | None, error: str | None
) -> str | RedirectResponse:
    """The PKCE verifier for a callback whose state matches this browser's cookie, or the
    redirect that refuses it."""
    if error:
        return _login_failure("denied", provider)
    expected = read_token(request.cookies.get(STATE_COOKIE), config.session_secret, f"oauth-state-{provider}")
    if not code or not state or expected is None or not _same(state, str(expected.get("state"))):
        return _login_failure("state", provider)
    return str(expected.get("verifier"))


def _signed_in(config: AuthConfig, provider: str, payload: dict, destination: str) -> RedirectResponse:
    response = RedirectResponse(destination, status_code=303)
    _delete_cookie(response, STATE_COOKIE, path=f"/auth/{provider}")
    session = sign_token(payload, config.session_secret, "session", SESSION_MAX_AGE_S)
    _set_cookie(response, SESSION_COOKIE, session, SESSION_MAX_AGE_S)
    return response


_LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in - Mantle-Bloom</title>
<style>
body {{ margin: 0; min-height: 100vh; display: grid; place-items: center; background: #0f1117;
  color: #e6e8ef; font-family: system-ui, sans-serif; }}
main {{ width: min(360px, calc(100vw - 32px)); text-align: center; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
p {{ opacity: 0.75; }}
.error {{ opacity: 1; color: #ff9b9b; }}
a.button {{ display: inline-block; margin: 16px 0; padding: 10px 18px; border-radius: 6px;
  background: #e6e8ef; color: #0f1117; text-decoration: none; font-weight: 600; }}
a {{ color: #9db8ff; }}
/* Google's light sign-in button, per its branding guidelines: white fill, #747775 border,
   #1f1f1f label, the unmodified four-colour "G" at 18px. */
a.google {{ display: inline-flex; align-items: center; gap: 10px; margin: 16px 0; height: 40px;
  padding: 0 12px; border: 1px solid #747775; border-radius: 4px; background: #fff;
  color: #1f1f1f; text-decoration: none; font: 500 14px/20px Roboto, system-ui, sans-serif; }}
</style></head>
<body><main>
<h1>Mantle-Bloom</h1>
<p>{lead}</p>
{error}{action}{help}
<p><a href="/view">Back to the viewer</a></p>
</main></body></html>
"""


_GOOGLE_BUTTON_HTML = """<a class="google" href="/auth/google"><svg aria-hidden="true" width="18"
height="18" viewBox="0 0 48 48"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9
2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path
fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78
7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92
16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"/><path fill="#34A853" d="M24 48c6.48 0
11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98
6.19C6.51 42.62 14.62 48 24 48z"/></svg>Sign in with Google</a>"""


def _login_actions(config: AuthConfig) -> tuple[str, str]:
    """(lead sentence, sign-in controls) for whichever providers are configured. With Google
    present it is the branded button and the owner's GitHub login drops to a text link
    (#560's layout); alone, GitHub keeps the button it has always had."""
    if not config.google_configured:
        button = '<a class="button" href="/auth/github">Sign in with GitHub</a>' if config.login_configured else ""
        return "Sign in to run the full simulator.", button
    owner = '<p><a href="/auth/github">Administrator sign-in with GitHub</a></p>' if config.login_configured else ""
    lead = "Sign in for a free account. It shows the same shared world today; your own worlds are planned."
    return lead, _GOOGLE_BUTTON_HTML + owner


router = APIRouter()


# Operator help for the unconfigured login page: variable names only, no values --
# they're already public in docs/hosting.md. Without this, the admin's only symptom
# on a fresh Railway deploy is a /view with no Sign in entry (#626).
_UNCONFIGURED_HELP_HTML = """<p>If you run this server: set MANTLE_BLOOM_GITHUB_CLIENT_ID,
MANTLE_BLOOM_GITHUB_CLIENT_SECRET, MANTLE_BLOOM_GITHUB_OWNER_ID, MANTLE_BLOOM_SESSION_SECRET
and MANTLE_BLOOM_PUBLIC_URL, and register &lt;public-url&gt;/auth/github/callback with your
GitHub OAuth app (see docs/hosting.md). The /view header's Sign in link lands here until
login is configured.</p>"""


@router.get("/login", include_in_schema=False)
def login_page(request: Request, error: str | None = None, demo: bool = False) -> Response:
    config = load_config(request)
    if is_admin(request, config) and not demo:
        return RedirectResponse("/", status_code=303)
    configured = config.login_configured or config.google_configured
    if not configured:
        error = "unconfigured"
    message = LOGIN_ERRORS.get(error or "")
    error_html = f'<p class="error" role="alert">{html.escape(message)}</p>' if message else ""
    lead, action = _login_actions(config)
    help_html = "" if configured else _UNCONFIGURED_HELP_HTML
    return HTMLResponse(_LOGIN_PAGE.format(lead=lead, error=error_html, action=action, help=help_html))


@router.get("/auth/github", include_in_schema=False)
def github_start(request: Request) -> Response:
    config = load_config()
    if not config.login_configured:
        return RedirectResponse("/login?error=unconfigured", status_code=303)
    return _start_oauth(config, "github", GITHUB_AUTHORIZE_URL, {
        "client_id": config.client_id,
        "redirect_uri": _callback_url(request, config),
        "scope": "",
        "allow_signup": "false",
    })


@router.get("/auth/github/callback", include_in_schema=False)
def github_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> Response:
    config = load_config()
    if not config.login_configured:
        return _login_failure("unconfigured")
    verifier = _callback_verifier(request, config, "github", code, state, error)
    if not isinstance(verifier, str):
        return verifier
    try:
        user = fetch_github_user(config, code or "", verifier, _callback_url(request, config))
    except ProviderError:
        return _login_failure("github")
    if user.get("id") != config.owner_id:
        return _login_failure("forbidden")
    return _signed_in(config, "github", {"uid": config.owner_id, "login": str(user.get("login", ""))}, "/")


@router.get("/auth/google", include_in_schema=False)
def google_start(request: Request, next: str | None = None) -> Response:
    config = load_config()
    if not config.google_configured:
        return RedirectResponse("/login?error=unconfigured", status_code=303)
    return _start_oauth(config, "google", GOOGLE_AUTHORIZE_URL, {
        "client_id": config.google_client_id,
        "redirect_uri": _callback_url(request, config, "google"),
        "response_type": "code",
        "scope": "openid email profile",
    }, back=next)


def google_session_email(request: Request, user_id: int) -> str | None:
    """Older cookies lack a subject. Require another Google sign-in before emailing a join link (#1445)."""
    config = load_config(request)
    payload = read_token(request.cookies.get(SESSION_COOKIE), config.session_secret, "session") or {}
    subject = payload.get("google_sub")
    if payload.get("via") != "google" or payload.get("user") != user_id or not isinstance(subject, str):
        return None
    return users.shared_store().identity_email("google", subject, user_id)


def _verified_google_email(info: dict) -> str | None:
    email = info.get("email")
    if info.get("email_verified") is not True or not isinstance(email, str) or not email.isprintable():
        return None
    return email if re.fullmatch(r"[^@,;<>\s]+@[^@,;<>\s]+", email) else None


def _google_store_user(info: dict) -> users.User | None:
    """Find or create the store user behind a Google account (#929). The account is keyed
    by Google's `sub`, which never changes, not by its email, which can. Refresh or clear
    the verified delivery address on every sign-in so a class link cannot go to an old address."""
    subject = info.get("sub")
    if not isinstance(subject, str) or not subject:
        return None
    store = users.shared_store()
    user = store.user_for_identity("google", subject)
    name, email = info.get("name"), _verified_google_email(info)
    if user is None:
        display_name = name.strip()[:users.MAX_DISPLAY_NAME_LEN] if isinstance(name, str) else None
        user = store.create_user(display_name or None)
    try:
        store.link_identity("google", subject, user.id, email=email)
    except ValueError:
        # A competing first login won the link. Refresh its row too, even to clear an address (#1445).
        user = store.user_for_identity("google", subject)
        if user is None:
            return None
        store.link_identity("google", subject, user.id, email=email)
    return user


@router.get("/auth/google/callback", include_in_schema=False)
def google_callback(
    request: Request, code: str | None = None, state: str | None = None, error: str | None = None
) -> Response:
    config = load_config()
    if not config.google_configured:
        return _login_failure("unconfigured", "google")
    verifier = _callback_verifier(request, config, "google", code, state, error)
    if not isinstance(verifier, str):
        return verifier
    try:
        info = fetch_google_user(config, code or "", verifier, _callback_url(request, config, "google"))
    except ProviderError:
        return _login_failure("google", "google")
    user = _google_store_user(info)
    if user is None:
        return _login_failure("google", "google")
    # `user`, never `uid`: this session can't satisfy session_user, so it is never admin.
    destination = _state_return_path(request, config, "google", "/view")
    return _signed_in(config, "google", {
        "user": user.id, "via": "google",
        "google_sub": info["sub"] if _verified_google_email(info) else None,
    }, destination)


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
        "login_available": config.login_configured or config.google_configured,
        "billing_available": billing.load_config().configured,
        "email_available": class_email.configured(config.public_url),
        # A signed-in user (#929, #945): identity and subscription status for UI controls.
        "user": user_payload,
    }
