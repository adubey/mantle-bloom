"""Recording the tessellated map views (#1166).

The tessellated views are drawn in the browser with WebGL, so the browser renders their video
frames. The server still steps the world and encodes the MP4. At each frame boundary the run
publishes a snapshot of the frame's data (the globe mesh plus the enabled line layers); the tab
renders it offscreen and POSTs the PNG back, and the run encodes the uploads in order.

`ClientFrameExchange` is the thread-safe hand-off between the run (on the animation worker)
and the frame routes (on request threads). `stream_client_rendered_animation` is the run, a
sibling of `render_image.stream_animation_mp4` that yields the same message shapes plus
`("frame_ready", ...)`. Only one frame is ever rendered at a time and at most
`MAX_PENDING_CLIENT_FRAMES` snapshots exist at once, so neither side holds more than a few
frames; when the queue is full the run waits at the frame boundary and the world stops stepping.
"""

from __future__ import annotations

import io
import logging
import threading
import time
from collections import deque
from typing import Callable

import numpy as np
from PIL import Image

from . import render_image
from .world import HeartbeatClock, World

# Unrendered snapshots allowed at once. A tab that isn't attached stalls the run after this many.
MAX_PENDING_CLIENT_FRAMES = 3
# How often a waiting run re-checks for Stop and for uploads.
_WAIT_POLL_S = 0.25


class FrameUploadError(ValueError):
    """An uploaded frame the run can't use (wrong size, undecodable)."""


class ClientFrameExchange:
    """Frames the run has published and the PNGs the tab has uploaded for them."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self._cond = threading.Condition()
        # frame index -> (snapshot bytes, elapsed_years): published and not yet encoded.
        self._snapshots: dict[int, tuple[bytes, float]] = {}
        # frame index -> RGB pixels, uploaded but waiting for earlier frames.
        self._uploaded: dict[int, np.ndarray] = {}
        self._next_encode = 0
        self._closed = False

    def offer(self, frame: int, snapshot: bytes, elapsed_years: float) -> None:
        with self._cond:
            self._snapshots[frame] = (snapshot, elapsed_years)
            self._cond.notify_all()

    def snapshot(self, frame: int) -> bytes | None:
        with self._cond:
            entry = self._snapshots.get(frame)
            return None if entry is None else entry[0]

    def pending_count(self) -> int:
        with self._cond:
            return len(self._snapshots)

    def next_encode(self) -> int:
        with self._cond:
            return self._next_encode

    def submit(self, frame: int, png: bytes) -> bool:
        """Accept an uploaded frame. False if it was already encoded (nothing to do); raises
        `KeyError` if the frame was never published, `FrameUploadError` for a bad image."""
        with self._cond:
            if frame < self._next_encode or frame in self._uploaded:
                return False
            if frame not in self._snapshots:
                raise KeyError(frame)
        try:
            image = Image.open(io.BytesIO(png))  # reads the header only
            # Check the size before decoding, so an oversized image is never inflated.
            if image.size != (self.width, self.height):
                raise FrameUploadError(
                    f"frame is {image.size[0]}x{image.size[1]}, expected {self.width}x{self.height}"
                )
            image.load()
        except FrameUploadError:
            raise
        except Exception as exc:  # noqa: BLE001 -- any decoder failure is the client's bad upload
            raise FrameUploadError(f"unreadable PNG: {exc}") from exc
        rgb = np.asarray(image.convert("RGB"))
        with self._cond:
            if self._closed or frame < self._next_encode or frame in self._uploaded:
                return False
            self._uploaded[frame] = rgb
            self._cond.notify_all()
        return True

    def take_ready(self) -> tuple[int, np.ndarray, float] | None:
        """The next frame to encode if its upload has arrived, removing it from the exchange."""
        with self._cond:
            rgb = self._uploaded.pop(self._next_encode, None)
            if rgb is None:
                return None
            frame = self._next_encode
            _, elapsed = self._snapshots.pop(frame)
            self._next_encode += 1
            self._cond.notify_all()
            return frame, rgb, elapsed

    def wait(self, timeout: float = _WAIT_POLL_S) -> None:
        with self._cond:
            if not self._closed:
                self._cond.wait(timeout)

    def close(self) -> None:
        """Drop everything still queued (the run ended)."""
        with self._cond:
            self._closed = True
            self._snapshots.clear()
            self._uploaded.clear()
            self._cond.notify_all()


def _drain_uploads(exchange: ClientFrameExchange, encoder: render_image.Mp4FrameEncoder, num_frames: int):
    """Encode every in-order uploaded frame, yielding a `progress` message for each."""
    while (ready := exchange.take_ready()) is not None:
        frame, rgb, elapsed = ready
        encoder.add_rgb(rgb)
        yield ("progress", frame + 1, num_frames, None, elapsed)


def stream_client_rendered_animation(
    world: World,
    exchange: ClientFrameExchange,
    snapshot_fn: Callable[[], bytes],
    step_years: float,
    steps_per_frame: int,
    num_frames: int,
    step_fn=render_image.step_world,
    stop_event: threading.Event | None = None,
    on_step_timing: Callable[[float], None] | None = None,
    on_frame_boundary: Callable[[int, float], None] | None = None,
):
    """The client-rendered counterpart of `render_image.stream_animation_mp4`: the same
    steps-per-frame loop, cancellation and rollback rules, but each frame's pixels come from the
    tab's uploads (`exchange`) rather than a server render.

    Yields `("frame_ready", frame_index, num_frames, elapsed_years)` when frame `frame_index`'s
    snapshot (`snapshot_fn()`, built at the exact frame boundary) is published,
    `("progress", frames_done, num_frames, None, elapsed_years)` as each frame is encoded (no
    image: the tab already has it), `("heartbeat", ...)` during long steps, and finally
    `("done", mp4_bytes, stopped_early, error)`. Stop ends the run with the frames encoded so
    far; snapshots whose uploads hadn't arrived are dropped, and `world` stays at a whole-step
    state."""
    encoder = render_image.Mp4FrameEncoder(exchange.width, exchange.height)
    clock = HeartbeatClock()
    step_durations: deque[float] = deque(maxlen=10)
    stopped_early = False
    failure = None
    published = 0

    def stopping() -> bool:
        return stop_event is not None and stop_event.is_set()

    try:
        try:
            for i in range(num_frames):
                if i > 0:
                    # Backpressure: don't step further while the tab is behind.
                    while exchange.pending_count() >= MAX_PENDING_CLIENT_FRAMES and not stopping():
                        yield from _drain_uploads(exchange, encoder, num_frames)
                        exchange.wait()
                    if stopping():
                        stopped_early = True
                        break
                    for _ in range(steps_per_frame):
                        t0 = time.monotonic()
                        if not render_image._run_cancellable_step(world, step_fn, step_years, stop_event):
                            stopped_early = True
                            break
                        step_durations.append(time.monotonic() - t0)
                        if on_step_timing is not None:
                            on_step_timing(sum(step_durations) / len(step_durations))
                        yield from _drain_uploads(exchange, encoder, num_frames)
                        if clock.due():
                            yield ("heartbeat", i + 1, num_frames, world.elapsed_years)
                    if stopped_early:
                        break
                exchange.offer(i, snapshot_fn(), world.elapsed_years)
                published = i + 1
                if on_frame_boundary is not None:
                    on_frame_boundary(i + 1, world.elapsed_years)
                yield ("frame_ready", i, num_frames, world.elapsed_years)
                clock.stamp()
            # Collect the uploads for what was published (all of it, unless stopped).
            while exchange.next_encode() < published and not stopping():
                yield from _drain_uploads(exchange, encoder, num_frames)
                exchange.wait()
            yield from _drain_uploads(exchange, encoder, num_frames)
            if exchange.next_encode() < published:
                stopped_early = True
            if exchange.next_encode() == 0:
                raise RuntimeError("stopped before the first frame was rendered in the browser")
        except Exception as exc:  # noqa: BLE001 -- preserve encoded frames on a failed step
            # Encode what the tab already uploaded, without yielding "progress": `world` may be
            # half-stepped, and a progress line would checkpoint it (#638).
            for _ in _drain_uploads(exchange, encoder, num_frames):
                pass
            encoded = exchange.next_encode()
            if not encoded:
                raise
            logging.getLogger(__name__).exception("client-rendered animation failed after frame %s", encoded)
            failure = f"{type(exc).__name__}: {exc}"
        encoder.flush()
    finally:
        exchange.close()
        encoder.close()
    yield ("done", encoder.getvalue(), stopped_early, failure)
