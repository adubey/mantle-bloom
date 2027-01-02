"""`stream_animation_mp4` with parallel rendering: determinism against the sequential path,
stop and failure handling, thread cleanup and age ordering (#1039, #1184). The animation
worker behind the HTTP route is tested in test_render_routes.py."""

from __future__ import annotations

import copy
from concurrent.futures import Future
from functools import partial
import io
import threading
import time

import av
import numpy as np
import pytest

from app import animation_render, compute_threads, mp4_encoder
from app.world import step_world

from .render_fixtures import stepped_world

# These render biome and combined frames, so their worlds simulate climate (suite default is
# off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


@pytest.mark.parametrize("view", ["combined", "elevation"])
@pytest.mark.usefixtures("concurrent_compute")
def test_parallel_animation_matches_sequential_deterministically(view):
    w_seq = stepped_world(seed=9, steps=1, mutate=True)
    w_par = copy.deepcopy(w_seq)

    seq_msgs = list(
        animation_render.stream_animation_mp4(
            w_seq, "behrmann", view, 180, 100, None, 500_000.0, 1, 4,
            parallel_render=False,
        )
    )
    par_msgs = list(
        animation_render.stream_animation_mp4(
            w_par, "behrmann", view, 180, 100, None, 500_000.0, 1, 4,
            parallel_render=True,
        )
    )

    seq_prog = [m for m in seq_msgs if m[0] == "progress"]
    par_prog = [m for m in par_msgs if m[0] == "progress"]
    assert [m[1] for m in seq_prog] == [1, 2, 3, 4]
    assert [m[1] for m in par_prog] == [1, 2, 3, 4]
    assert [m[4] for m in par_prog] == [m[4] for m in seq_prog]
    for ms, mp in zip(seq_prog, par_prog):
        assert mp[3] == ms[3]

    assert w_par.steps_taken == w_seq.steps_taken
    assert w_par.elapsed_years == w_seq.elapsed_years
    for ps, pp in zip(w_seq.plates, w_par.plates):
        np.testing.assert_array_equal(pp._field_storage("elevation"), ps._field_storage("elevation"))

    with av.open(io.BytesIO(par_msgs[-1][1])) as c_par, av.open(io.BytesIO(seq_msgs[-1][1])) as c_seq:
        assert sum(1 for _ in c_par.decode(video=0)) == sum(1 for _ in c_seq.decode(video=0)) == 4


@pytest.mark.usefixtures("concurrent_compute")
def test_parallel_animation_stop_event_and_previews_leak_zero_threads():
    w = stepped_world(seed=13, steps=1, mutate=True)
    stop_event = threading.Event()
    previews: list[tuple[bytes, float]] = []
    calls = 0

    def _step(world, years):
        nonlocal calls
        calls += 1
        time.sleep(0.03)
        step_world(world, years)
        if calls == 4:
            stop_event.set()

    def _on_preview(png_bytes, elapsed_years, _stats, _rate):
        previews.append((png_bytes, elapsed_years))

    msgs = list(
        animation_render.stream_animation_mp4(
            w, "globe", "combined", 160, 90, None, 250_000.0, 3, 5,
            step_fn=_step,
            stop_event=stop_event,
            on_preview=_on_preview,
            parallel_render=True,
        )
    )
    prog = [m for m in msgs if m[0] == "progress"]
    assert [m[1] for m in prog] == [1, 2]
    assert msgs[-1][0] == "done"
    assert msgs[-1][2] is True
    assert len(previews) >= 1
    assert previews[0][0][:8] == b"\x89PNG\r\n\x1a\n"

    leaked = [
        t.name
        for t in threading.enumerate()
        if t.name.startswith("animate-render") or t.name.startswith("animate-preview")
    ]
    assert leaked == []


@pytest.mark.parametrize(("limit", "reported"), [(None, [1]), (1, [1, 2])])
def test_mid_batch_failure_keeps_mp4_frame(monkeypatch, limit, reported):
    # Bounded rendering reports frames immediately. The pipeline can still
    # have the second frame pending when the third step fails.
    monkeypatch.setattr(animation_render.compute_threads, "LIMIT", limit)
    w = stepped_world(seed=15, steps=1, mutate=True)
    step_calls = 0

    def _step_then_fail(world, years):
        nonlocal step_calls
        step_calls += 1
        if step_calls == 3:
            raise RuntimeError("boom")
        step_world(world, years)

    msgs = list(
        animation_render.stream_animation_mp4(
            w, "behrmann", "combined", 160, 90, None, 250_000.0, 2, 4,
            step_fn=_step_then_fail,
            parallel_render=True,
        )
    )
    progress_frames = [m[1] for m in msgs if m[0] == "progress"]
    assert progress_frames == reported

    done = msgs[-1]
    assert done[0] == "done"
    assert done[2] is False
    assert "RuntimeError: boom" in done[3]

    with av.open(io.BytesIO(done[1])) as container:
        assert sum(1 for _ in container.decode(video=0)) == 2


@pytest.mark.usefixtures("concurrent_compute")
def test_parallel_animation_keeps_stream_ages_monotonic_and_never_clobbers_preview(monkeypatch):
    w = stepped_world(seed=21, steps=1, mutate=True)
    now = [0.0]

    def _fast_clock():
        now[0] += animation_render.ANIMATION_HEARTBEAT_INTERVAL_S + 1.0
        return now[0]

    monkeypatch.setattr("app.world._monotonic", _fast_clock)
    events: list[tuple[str, float]] = []

    def _on_preview(_png, elapsed_years, _stats, _rate):
        events.append(("preview", float(elapsed_years)))

    for msg in animation_render.stream_animation_mp4(
        w, "behrmann", "combined", 120, 68, None, 250_000.0, 3, 5,
        on_preview=_on_preview,
        parallel_render=True,
    ):
        if msg[0] == "progress":
            events.append(("progress", float(msg[4])))
        elif msg[0] == "heartbeat":
            events.append(("heartbeat", float(msg[3])))

    ages = [age for _, age in events]
    assert ages == sorted(ages)
    assert any(kind == "preview" for kind, _ in events)
    assert any(kind == "heartbeat" for kind, _ in events)


@pytest.mark.usefixtures("concurrent_compute")
def test_late_preview_cannot_follow_a_newer_heartbeat(monkeypatch):
    world = stepped_world(seed=21, steps=1, mutate=True)
    monkeypatch.setattr(animation_render.HeartbeatClock, "due", lambda self: True)
    # Queue the real snapshot and callback until the second heartbeat. A
    # simulation step on a shared CI runner can take seconds (#1409).
    pending = []

    def defer(fn, *args):
        pending.append(partial(fn, *args))
        return Future()

    class DeferredPreview(animation_render._ParallelRustPreviewRenderer):
        def __init__(self, *args):
            super().__init__(*args)
            self._pool.submit = defer

    def advance_age(world, years):
        world.elapsed_years += years

    monkeypatch.setattr(animation_render, "_ParallelRustPreviewRenderer", DeferredPreview)
    previews = []
    heartbeats = []
    for msg in animation_render.stream_animation_mp4(
        world, "behrmann", "combined", 120, 68, None, 250_000.0, 2, 2,
        step_fn=advance_age, parallel_render=True, on_preview=lambda *args: previews.append(args[1]),
    ):
        if msg[0] == "heartbeat":
            heartbeats.append(msg[3])
            if len(heartbeats) == 2:
                assert heartbeats[0] < heartbeats[1]
                (preview,) = pending
                preview()
    assert len(heartbeats) == 2
    assert previews == []


def test_video_pixels_do_not_depend_on_compute_budget(monkeypatch):
    pattern = np.random.default_rng(1409).integers(256, size=(144, 256, 3), dtype=np.uint8)
    sequences = []
    for limit in (None, 1, 4):
        monkeypatch.setattr(compute_threads, "LIMIT", limit)
        encoder = mp4_encoder.Mp4FrameEncoder(256, 144)
        try:
            for offset in range(5):
                encoder.add_rgb(np.roll(pattern, offset, axis=1))
            encoder.flush()
            threads = encoder.stream.codec_context.thread_count
        finally:
            encoder.close()
        with av.open(io.BytesIO(encoder.getvalue())) as recording:
            frames = [frame.to_ndarray(format="rgb24").tobytes() for frame in recording.decode(video=0)]
        assert len(frames) == 5
        sequences.append((threads, frames))
    assert all(frames == sequences[0][1] for _, frames in sequences)
    assert [threads for threads, _ in sequences] == [1, 1, 1]
