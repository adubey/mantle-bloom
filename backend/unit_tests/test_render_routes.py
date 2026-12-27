"""The render route and the animation worker through the full app: answering while another
world steps, bounded render admission, and pipelined checkpoints and controls (#1039, #1043,
#1184)."""

from __future__ import annotations

import base64
import concurrent.futures
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import _render_rust, animation_job, checkpoint, main, persistence, render_image
from app.hydroclimate import climate
from app.world import step_world

from .render_fixtures import stepped_world

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


def test_map_renderer_prepares_under_lock_and_renders_snapshot_after(monkeypatch):
    session = SimpleNamespace(
        lock=threading.Lock(),
        world=SimpleNamespace(climate_cache=None, elapsed_years=42.0),
        is_public=False,
    )
    permit = {"active": False}

    class Permit:
        def __enter__(self):
            permit["active"] = True

        def __exit__(self, *_exc):
            permit["active"] = False

    class TinyRenderer:
        def prepare(self, world, request):
            assert world is session.world
            assert session.lock.locked()
            assert request.view == "elevation"
            return "detached snapshot"

        def render(self, snapshot, *, want_rgb=False):
            assert snapshot == "detached snapshot"
            assert not session.lock.locked()
            assert permit["active"]
            return b"snapshot png", None

    monkeypatch.setattr(main, "_session_or_404", lambda _world_id: session)
    monkeypatch.setattr(main, "_rust_render_permit", Permit)
    monkeypatch.setattr(render_image, "map_renderer", TinyRenderer())

    response = main.render("tiny-world", view="elevation", width=80, height=40)

    assert response["elapsed_years"] == 42.0
    assert base64.b64decode(response["image_base64"]) == b"snapshot png"


def test_map_renderer_fallback_for_unsupported_view_stays_under_lock(monkeypatch):
    session = SimpleNamespace(
        lock=threading.Lock(),
        world=SimpleNamespace(climate_cache=None, elapsed_years=17.0),
        is_public=False,
    )
    prepare_calls = []
    draw_calls = []

    class TinyRenderer:
        def prepare(self, world, request):
            assert session.lock.locked()
            prepare_calls.append(request.view)
            return None

    def draw_python_fallback(world, projection, view, width, height, *options):
        assert session.lock.locked()
        assert view == "plates"
        draw_calls.append(view)
        return b"python png"

    monkeypatch.setattr(main, "_session_or_404", lambda _world_id: session)
    monkeypatch.setattr(render_image, "map_renderer", TinyRenderer())
    monkeypatch.setattr(render_image, "_render_map_png", draw_python_fallback)

    response = main.render("tiny-world", view="plates", width=80, height=40)

    assert prepare_calls == ["plates"]
    assert draw_calls == ["plates"]
    assert response["elapsed_years"] == 17.0
    assert base64.b64decode(response["image_base64"]) == b"python png"


def test_http_render_endpoint_answers_while_another_world_steps():
    w = stepped_world(seed=3, steps=1)
    climate.compute_climate_cached(w)
    session = main._registry.create(name="rust-render-test")
    main._wire_session(session)
    session.world = w
    other = main._registry.create(name="rust-render-other")
    main._wire_session(other)
    lock_held = threading.Event()
    release_lock = threading.Event()

    def _hold_other_lock():
        # Another world's step holds only its own session lock (#1043).
        with other.lock:
            lock_held.set()
            release_lock.wait(timeout=60.0)

    t = threading.Thread(target=_hold_other_lock, daemon=True)
    t.start()
    assert lock_held.wait(timeout=15.0)
    try:
        with TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
            resp = client.get(
                f"/worlds/{session.world_id}/render",
                params={"projection": "behrmann", "view": "combined", "width": 120, "height": 68},
            )
        assert resp.status_code == 200
        decoded = base64.b64decode(resp.json()["image_base64"])
        assert decoded[:8] == b"\x89PNG\r\n\x1a\n"
    finally:
        release_lock.set()
        t.join(timeout=60.0)
        main._registry.remove(session.world_id)
        main._registry.remove(other.world_id)


def test_pipelined_animation_boundary_checkpoint_controls_and_failure_match_sequential(tmp_path, monkeypatch):
    base_world = stepped_world(seed=19, steps=1, mutate=True)
    world_bytes = persistence.save_world_bytes(base_world)

    def _run_mode(mode_name: str, *, disable_parallel: bool) -> tuple[float, int | None, list[tuple[int, float]]]:
        session = main._registry.create(name=f"test-{mode_name}")
        store = checkpoint.CheckpointStore(tmp_path / mode_name).for_world(session.world_id)
        session.checkpoint_store = store
        main._wire_session(session)
        session.world = persistence.load_world_bytes(world_bytes)
        job = animation_job.AnimationJob(
            total=5,
            unbounded=False,
            projection="behrmann",
            view="elevation",
            elapsed_years=session.world.elapsed_years,
        )
        assert session.begin_animation_operation(job) is None
        session.set_controls_snapshot(main._controls_state(session.world))

        step_solars: list[tuple[int, float]] = []
        calls = 0

        def _fake_step(_sess, w, years):
            nonlocal calls
            calls += 1
            step_solars.append((calls, float(w.solar_multiplier)))
            if calls == 6:
                raise RuntimeError("boom at frame 4")
            step_world(w, years)
            if calls == 2:
                session.try_queue_pending_controls({"solar_multiplier": 1.25})

        monkeypatch.setattr(main, "_step_world", _fake_step)
        if disable_parallel:
            monkeypatch.setenv("MANTLE_BLOOM_PARALLEL_RENDER", "0")
        else:
            monkeypatch.delenv("MANTLE_BLOOM_PARALLEL_RENDER", raising=False)

        req = main.AnimateRequest(
            projection="behrmann", view="elevation", width=120, height=68,
            step_years=250_000.0, steps_per_frame=2, num_frames=5,
        )
        try:
            main._run_animation_worker(session, req, None, job)
        finally:
            main._registry.remove(session.world_id)

        ckpt = persistence.load_world_bytes(store.world_path.read_bytes())
        rec = store.load_animation_progress()
        return float(ckpt.elapsed_years), None if rec is None else int(rec["completed_frames"]), step_solars

    try:
        seq_age, seq_completed, seq_solars = _run_mode("seq", disable_parallel=True)
        par_age, par_completed, par_solars = _run_mode("par", disable_parallel=False)
    finally:
        monkeypatch.delenv("MANTLE_BLOOM_PARALLEL_RENDER", raising=False)

    expected_frame3_age = base_world.elapsed_years + 4 * 250_000.0
    assert seq_completed == par_completed == 3
    assert seq_age == par_age == expected_frame3_age
    assert seq_solars == par_solars
    assert [s for _, s in par_solars] == [1.0, 1.0, 1.25, 1.25, 1.25, 1.25]


def test_http_render_admission_bounded_by_semaphore(monkeypatch):
    w = stepped_world(seed=23, steps=2, mutate=False)
    session = main._registry.create(name="render-limit")
    main._wire_session(session)
    session.world = w

    lock = threading.Lock()
    active = 0
    max_active = 0
    orig_render_snapshot = _render_rust.render_snapshot

    def _counted_render(*args, **kwargs):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.05)
            return orig_render_snapshot(*args, **kwargs)
        finally:
            with lock:
                active -= 1

    orig_sem = main._rust_render_semaphore
    main._rust_render_semaphore = threading.Semaphore(1)
    monkeypatch.setattr(_render_rust, "render_snapshot", _counted_render)
    try:
        with TestClient(main.app, base_url="http://localhost", client=("127.0.0.1", 50000)) as client:
            def _one():
                return client.get(
                    f"/worlds/{session.world_id}/render",
                    params={"projection": "behrmann", "view": "combined", "width": 120, "height": 68},
                ).status_code

            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                statuses = [f.result() for f in [pool.submit(_one) for _ in range(4)]]
        assert statuses == [200, 200, 200, 200]
        assert max_active == 1
    finally:
        main._rust_render_semaphore = orig_sem
        main._registry.remove(session.world_id)
