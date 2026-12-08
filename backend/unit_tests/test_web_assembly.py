"""Production ASGI assembly checks kept apart from focused middleware tests."""

import pytest
from fastapi.testclient import TestClient

from app import body_limit, hosted, main
from app.body_limit import MAX_BODY_BYTES, MAX_PUBLIC_BODY_BYTES


def test_simulator_413_carries_cors_and_security_headers():
    origin = next(iter(main._frontend_origins))
    response = TestClient(main.app).post(
        "/public/worlds/abc/step",
        content=b" " * (MAX_PUBLIC_BODY_BYTES + 1),
        headers={"Origin": origin},
    )

    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["x-content-type-options"] == "nosniff"


def test_hosted_rejects_oversize_before_auth_and_keeps_security_headers():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("MANTLE_BLOOM_LOCAL_NO_LOGIN", "0")
        app = hosted.create_app()
        response = TestClient(app).post(
            "/worlds/abc/generate", content=b" " * (MAX_BODY_BYTES + 1)
        )

    assert response.status_code == 413
    assert response.headers["x-frame-options"] == "DENY"


def test_both_production_entry_points_install_the_body_cap():
    for app in (main.app, hosted.create_app()):
        assert any(m.cls is body_limit.BodyLimitMiddleware for m in app.user_middleware)
