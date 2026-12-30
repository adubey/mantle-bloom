"""Provider stubs shared by focused auth-router and full-app integration tests."""

import urllib.parse

from fastapi.testclient import TestClient

from app import auth

OWNER_ID = 4242
SECRET = "s" * 40
GOOGLE_USER = {
    "sub": "1077",
    "name": "Ada Lovelace",
    "email": "ada@example.com",
    "email_verified": True,
}


def _fake_github(monkeypatch, user: dict, token: dict | None = None, emails: list | None = None) -> list:
    calls = []

    def fake(req):
        calls.append(req)
        if req.full_url == auth.GITHUB_TOKEN_URL:
            return {"access_token": "gho_x"} if token is None else token
        if req.full_url == auth.GITHUB_EMAILS_URL:
            return emails or []
        assert req.full_url == auth.GITHUB_USER_URL
        assert req.get_header("Authorization") == "Bearer gho_x"
        return user

    monkeypatch.setattr(auth, "_http_json", fake)
    return calls


def _start(client: TestClient) -> str:
    response = client.get("/auth/github")
    assert response.status_code == 303
    return urllib.parse.parse_qs(
        urllib.parse.urlsplit(response.headers["location"]).query
    )["state"][0]


def _sign_in(client: TestClient, monkeypatch, user_id: int = OWNER_ID):
    _fake_github(monkeypatch, {"id": user_id, "login": "owner"})
    state = _start(client)
    return client.get("/auth/github/callback", params={"code": "abc", "state": state})


def _fake_google(monkeypatch, info: dict, token: dict | None = None) -> list:
    calls = []

    def fake(req):
        calls.append(req)
        if req.full_url == auth.GOOGLE_TOKEN_URL:
            return {"access_token": "ya29.x"} if token is None else token
        assert req.full_url == auth.GOOGLE_USERINFO_URL
        assert req.get_header("Authorization") == "Bearer ya29.x"
        return info

    monkeypatch.setattr(auth, "_http_json", fake)
    return calls


def _google_sign_in(client: TestClient, monkeypatch, info: dict = GOOGLE_USER):
    _fake_google(monkeypatch, info)
    start = client.get("/auth/google")
    state = urllib.parse.parse_qs(
        urllib.parse.urlsplit(start.headers["location"]).query
    )["state"][0]
    return client.get("/auth/google/callback", params={"code": "abc", "state": state})


def _signed(body: bytes) -> str:
    encoded = auth._b64(body)
    return f"{encoded}.{auth._mac(SECRET.encode(), 'session', encoded)}"
