"""Production ASGI assembly checks kept apart from focused middleware tests."""

import os
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient

from app import body_limit, desktop, hosted, main, range_api
from app.body_limit import MAX_BODY_BYTES, MAX_PUBLIC_BODY_BYTES

ROOT = Path(__file__).resolve().parents[2]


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


def test_render_and_range_entry_points_share_compute_admission():
    # These decorators are chosen at import. Exercise the real entry points in
    # a fresh process and stop at their first expensive operation.
    code = """
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace
from app import compute_threads, cross_section, lithosphere_plate, painted_world, range_model, render_image, main

entered = Event()

def probe(*args, **kwargs):
    entered.set()
    raise StopIteration

lithosphere_plate.painted_layout = cross_section._build_section_frame = probe
render_image.climate.optional_climate = range_model.available = probe
model = SimpleNamespace(collision=SimpleNamespace(thickening=probe), controls=range_model.RangeControls())
main._session_or_404 = lambda key: main.WorldSession(world_id=key, world=SimpleNamespace(plates=[]))
main.stats.compute_stats = main._other_plate_trees = main.geodesic.export_hexgrid = probe
main.plates.nearest_node_index = main.plates.nearest_plate_id = probe
main.hydrology.display_cache = main.section_explorer.explore = probe
calls = [
    (main.get_stats, "stats"),
    (main.list_faults, "faults"),
    (main.export_hexgrid, "hex", main.ExportHexGridRequest()),
    # Direct calls bypass FastAPI resolution of the optional cut coordinates.
    (main.section_profile, "section", "auto", 0, None, None, None),
    (main.plate_at, "plate", 0, 0),
    (main.node_at, "node", 0, 0),
    (main.elevation_point_at, "elevation", 0, 0),
    (main.lake_at, "lake", 0, 0),
    (main.river_at, "river", 0, 0),
    (painted_world.suggest_plate_boundaries, None, 0),
    (cross_section.render_png_base64, None, 0, 0, 32, 32),
    (render_image.sample_surface_at, None, 0, 0),
    (range_model.MountainRange,),
    (range_model.MountainRange.step, model),
]
started = Barrier(len(calls) + 1)

def call(fn, *args):
    started.wait(timeout=5)
    try:
        fn(*args)
    except StopIteration:
        return True

with ThreadPoolExecutor(len(calls)) as pool:
    with compute_threads._compute:
        jobs = [pool.submit(call, *args) for args in calls]
        started.wait(timeout=5)
        assert not entered.wait(0.1)
    assert all(job.result(timeout=5) for job in jobs)
"""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), PYTHONOPTIMIZE="0", MANTLE_BLOOM_THREADS="2")
    subprocess.run([sys.executable, "-c", code], check=True, env=env, timeout=30)


@pytest.mark.parametrize(("args", "expected"), [([], "auto"), (["--threads", "3"], "3")])
def test_desktop_resolves_option_before_startup(monkeypatch, args, expected):
    def inspect_startup():
        assert os.environ["MANTLE_BLOOM_THREADS"] == expected
        if args:
            assert os.environ["RAYON_NUM_THREADS"] == expected
        raise StopIteration

    monkeypatch.setattr(desktop, "_frontend_dist", inspect_startup)
    monkeypatch.setattr(sys, "argv", ["desktop", *args])
    env = os.environ.copy()
    env.pop("MANTLE_BLOOM_THREADS", None)
    if args:
        env["MANTLE_BLOOM_THREADS"] = "bad"
    monkeypatch.setattr(os, "environ", env)
    with pytest.raises(StopIteration):
        desktop.main()


def test_the_simulator_app_serves_the_mountain_range_routes(monkeypatch):
    # test_range_api.py exercises the router on a small app (#1184); this checks that the app mounts it.
    assert {"/range/api/new", "/range/api/state", "/range/api/step", "/range/api/lower", "/range/api/frame"} <= set(
        main.app.openapi()["paths"])
    # and that nothing in front of the router turns a local request away
    monkeypatch.setattr(range_api, "_range", None)
    reply = TestClient(main.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)).get("/range/api/state")
    assert (reply.status_code, reply.json()["detail"]) == (404, "no mountain range yet")
