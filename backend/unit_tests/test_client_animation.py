"""Client-rendered (tessellated) recordings (#1166): the frame exchange and the run loop."""

import io
import threading
import time
from types import SimpleNamespace

import av
import pytest
from PIL import Image

from app import client_animation
from app.client_animation import ClientFrameExchange, FrameUploadError, stream_client_rendered_animation

W, H = 64, 48


def _png(width=W, height=H, shade=0, mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (width, height), (shade, 40, 90) if mode == "RGB" else (shade, 40, 90, 255)).save(buf, "PNG")
    return buf.getvalue()


def _fake_world():
    return SimpleNamespace(elapsed_years=0.0)


def _step(world, years):
    world.elapsed_years += years


def _run(world, exchange, uploader=None, stop=None, **kwargs):
    """Drives the generator, collecting its messages; `uploader(message)` reacts to each."""
    gen = stream_client_rendered_animation(
        world, exchange, lambda: b"snap", 1000.0, 1, kwargs.pop("num_frames", 3),
        step_fn=_step, stop_event=stop, **kwargs,
    )
    messages = []
    for message in gen:
        messages.append(message)
        if uploader is not None:
            uploader(message)
    return messages


def _frame_count(mp4: bytes) -> int:
    with av.open(io.BytesIO(mp4)) as container:
        return sum(1 for _ in container.decode(video=0))


def test_three_frames_are_published_uploaded_and_encoded_in_order():
    exchange = ClientFrameExchange(W, H)
    world = _fake_world()

    def upload(message):
        if message[0] == "frame_ready":
            assert exchange.snapshot(message[1]) == b"snap"
            assert exchange.submit(message[1], _png(shade=10 * message[1]))

    messages = _run(world, exchange, upload)
    kinds = [m[0] for m in messages]
    assert [m for m in messages if m[0] == "frame_ready"] == [
        ("frame_ready", 0, 3, 0.0), ("frame_ready", 1, 3, 1000.0), ("frame_ready", 2, 3, 2000.0),
    ]
    progress = [m for m in messages if m[0] == "progress"]
    assert [(m[1], m[3], m[4]) for m in progress] == [(1, None, 0.0), (2, None, 1000.0), (3, None, 2000.0)]
    assert kinds[-1] == "done"
    _, mp4, stopped, error = messages[-1]
    assert (stopped, error) == (False, None)
    assert _frame_count(mp4) == 3
    with av.open(io.BytesIO(mp4)) as container:
        stream = container.streams.video[0]
        assert (stream.width, stream.height) == (W, H)
    assert world.elapsed_years == 2000.0


def test_the_run_stops_stepping_when_the_tab_falls_behind_and_stop_ends_it():
    exchange = ClientFrameExchange(W, H)
    world = _fake_world()
    stop = threading.Event()
    gen = stream_client_rendered_animation(
        world, exchange, lambda: b"snap", 1000.0, 1, 10, step_fn=_step, stop_event=stop,
    )
    ready = [next(gen) for _ in range(client_animation.MAX_PENDING_CLIENT_FRAMES)]
    assert [m[0] for m in ready] == ["frame_ready"] * client_animation.MAX_PENDING_CLIENT_FRAMES
    # Upload only frame 0, then let the generator run into the full queue with nothing more coming.
    exchange.submit(0, _png())
    threading.Timer(0.5, stop.set).start()
    started = time.monotonic()
    rest = list(gen)
    assert time.monotonic() - started >= 0.3  # it waited rather than stepping on
    # Frame 0's upload freed one slot, so exactly one more frame was stepped and published.
    assert world.elapsed_years == 1000.0 * client_animation.MAX_PENDING_CLIENT_FRAMES
    _, mp4, stopped, error = rest[-1]
    assert stopped is True and error is None
    assert _frame_count(mp4) == 1  # only the frame the tab uploaded


def test_stop_before_any_upload_is_an_error_not_an_empty_video():
    exchange = ClientFrameExchange(W, H)
    stop = threading.Event()
    stop.set()
    with pytest.raises(RuntimeError, match="first frame"):
        _run(_fake_world(), exchange, stop=stop)


def test_wrong_size_unreadable_and_unpublished_uploads_are_refused():
    exchange = ClientFrameExchange(W, H)
    exchange.offer(0, b"x", 0.0)
    with pytest.raises(FrameUploadError, match="expected 64x48"):
        exchange.submit(0, _png(width=W + 2))
    with pytest.raises(FrameUploadError):
        exchange.submit(0, b"not a png")
    with pytest.raises(KeyError):
        exchange.submit(5, _png())
    assert exchange.submit(0, _png(mode="RGBA"))  # alpha is dropped


def test_duplicate_uploads_do_nothing_and_out_of_order_uploads_wait():
    exchange = ClientFrameExchange(W, H)
    for k in range(3):
        exchange.offer(k, b"s", float(k))
    assert exchange.submit(1, _png())
    assert exchange.take_ready() is None  # frame 0 hasn't arrived
    assert exchange.submit(1, _png()) is False  # same frame again
    assert exchange.submit(0, _png())
    assert [exchange.take_ready()[0], exchange.take_ready()[0]] == [0, 1]
    assert exchange.submit(0, _png()) is False  # already encoded
    assert exchange.snapshot(0) is None  # ...so its snapshot is gone
    assert exchange.snapshot(2) == b"s"


def test_an_odd_size_is_cropped_to_even_like_the_2d_path():
    exchange = ClientFrameExchange(W + 1, H + 1)

    def upload(message):
        if message[0] == "frame_ready":
            exchange.submit(message[1], _png(W + 1, H + 1))

    mp4 = _run(_fake_world(), exchange, upload, num_frames=1)[-1][1]
    with av.open(io.BytesIO(mp4)) as container:
        assert (container.streams.video[0].width, container.streams.video[0].height) == (W, H)


def test_a_step_failure_keeps_the_encoded_frames():
    exchange = ClientFrameExchange(W, H)
    calls = []

    def step(world, years):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("boom")
        world.elapsed_years += years

    gen = stream_client_rendered_animation(
        _fake_world(), exchange, lambda: b"s", 1.0, 1, 5, step_fn=step,
    )
    messages = []
    for message in gen:
        messages.append(message)
        if message[0] == "frame_ready":
            exchange.submit(message[1], _png())
    _, mp4, stopped, error = messages[-1]
    assert "boom" in error
    assert _frame_count(mp4) == 2


def test_reattaching_subscribers_are_replayed_the_pending_frame_ready_lines():
    from app.animation_job import AnimationJob

    job = AnimationJob(total=3, unbounded=False, projection="globe", view="biomeTessellated",
                       client_render={"rivers": True}, exchange=ClientFrameExchange(W, H))
    for k in range(3):
        job.publish_frame_ready(f'{{"frame":{k}}}\n', frame=k)
    job.publish_progress("p\n", frame=2, elapsed_years=1.0)  # frames 0 and 1 are encoded
    sub = job.subscribe(replay_latest=True)
    assert sorted(sub.next_line() for _ in range(2)) == sorted(["p\n", '{"frame":2}\n'])
    summary = job.summary()
    assert summary["mode"] == "client_rendered" and summary["client_render"] == {"rivers": True}


def test_frame_ready_is_not_dropped_when_a_slow_subscriber_overflows_its_preview_backlog():
    from app.animation_job import MAX_SUBSCRIBER_BACKLOG, AnimationJob

    job = AnimationJob(total=9, unbounded=False, projection="globe", view="biomeTessellated",
                       client_render={}, exchange=ClientFrameExchange(W, H))
    sub = job.subscribe(replay_latest=False)
    job.publish_frame_ready("ready0\n", frame=0)
    for k in range(MAX_SUBSCRIBER_BACKLOG * 2):  # heartbeats flood the lossy backlog
        job.publish_heartbeat(f"beat{k}\n")
    lines = []
    job.finish_done("done\n", stopped_early=False, error=None, elapsed_years=0.0)
    lines = list(job.iter_stream(sub))
    assert "ready0\n" in lines


def test_an_upload_racing_a_close_is_not_kept():
    exchange = ClientFrameExchange(W, H)
    exchange.offer(0, b"s", 0.0)
    real_open = Image.open

    def closing_open(*args, **kwargs):  # the run ends while the PNG is being decoded
        exchange.close()
        return real_open(*args, **kwargs)

    from unittest import mock

    with mock.patch.object(Image, "open", closing_open):
        assert exchange.submit(0, _png()) is False
    assert exchange.take_ready() is None
