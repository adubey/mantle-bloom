"""Floating crust uses a finite mountain load and a fixed sea line (#1410)."""

import numpy as np
import pytest
from fastapi import Response
from fastapi.testclient import TestClient

from app import hosted, lesson_floating_crust, main
from app.hosted_worker import HostedWorker
from unit_tests.hosted_test_helpers import checkpoint_fixture

ROUTE = "/public/lessons/floating-crust"


def test_all_five_equilibria_in_one_public_response():
    with TestClient(main.app) as client:
        reply = client.get(ROUTE)
        assert reply.status_code == 200
        assert reply.headers["cache-control"] == "public, max-age=3600"
        data = reply.json()
    x = np.array(data["distance_km"])
    summit = data["distance_km"].index(0)
    marker = data["distance_km"].index(52)
    assert data["marker_km"] == 52
    frames = data["frames"]
    assert [f["removed_m"] for f in frames] == [0, 250, 500, 750, 1000]
    assert [f["shore_km"] for f in frames] == [[48, 52], [52, 56], [56, 60], [56, 60], [60, 64]]
    before = frames[0]["surface_m"]
    assert before[marker] == pytest.approx(-5.147, abs=0.001)
    for frame in frames:
        rise = np.array(frame["base_rise_m"])
        change = np.array(frame["surface_m"]) - before
        assert change[summit] - rise[summit] == pytest.approx(-frame["removed_m"])
        np.testing.assert_allclose(change[np.abs(x) >= 40], rise[np.abs(x) >= 40], atol=1e-9)
    np.testing.assert_allclose(frames[0]["base_rise_m"], 0)
    assert frames[-1]["base_rise_m"][summit] == pytest.approx(77.783, abs=0.001)
    np.testing.assert_allclose(frames[-1]["surface_m"], 120 - 4 * np.maximum(x - 32, 0))


def test_shore_needs_land_and_an_open_seaward_edge():
    x = np.arange(4)
    assert lesson_floating_crust._shore(x, np.array([1, -1, 2, 0])) == [2, 3]
    assert lesson_floating_crust._shore(x, np.array([1, -1, 2, 3])) is None
    assert lesson_floating_crust._shore(x, np.zeros(4)) is None


def test_hosted_route_limits_before_forwarding(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    calls = []

    async def forward(self, request, activity=True):
        calls.append(request.url.path)
        return Response(status_code=200)

    monkeypatch.setattr(HostedWorker, "forward", forward)
    monkeypatch.setattr(hosted, "_LESSON_REQUESTS", 1)
    with TestClient(hosted.create_app()) as client:
        assert client.get(ROUTE).status_code == 200
        assert client.get(ROUTE).status_code == 429
    assert calls == [ROUTE]
