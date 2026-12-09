"""Focused token contract tests independent of the simulator app."""

from app import auth


def test_token_round_trips_only_with_same_secret_and_purpose():
    secret = b"k" * 32
    token = auth.sign_token({"uid": 1}, secret, "session", 60)
    assert auth.read_token(token, secret, "session")["uid"] == 1
    assert auth.read_token(token, b"j" * 32, "session") is None
    assert auth.read_token(token, secret, "oauth-state") is None
    body, mac = token.split(".")
    assert auth.read_token(f"{body}x.{mac}", secret, "session") is None
    assert auth.read_token("garbage", secret, "session") is None
    assert auth.read_token(f"{body}.\u00e9", secret, "session") is None


def test_expired_token_is_rejected(monkeypatch):
    secret = b"k" * 32
    token = auth.sign_token({"uid": 1}, secret, "session", 60)
    monkeypatch.setattr(auth.time, "time", lambda: 10**12)
    assert auth.read_token(token, secret, "session") is None
