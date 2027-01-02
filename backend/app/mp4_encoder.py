"""In-memory H.264/MP4 encoding and cancellable step helper shared by server- and client-rendered animations."""

from __future__ import annotations

import copy
from fractions import Fraction
import io
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING

import av
import numpy as np
from PIL import Image

from . import compute_threads, trace
from .world import PROGRESS_HEARTBEAT_INTERVAL_S

if TYPE_CHECKING:
    from .world import World

# How long each animation frame is shown, milliseconds -- matches frontend/src/App.tsx's own
# PLAY_INTERVAL_MS, so a saved video plays back at the same pace clicking Play already does.
ANIMATION_FRAME_DURATION_MS = 400
# The playback frame rate that duration implies (5/2 fps at 400ms/frame). H.264 is happy with
# a low fps; PyAV's add_stream wants an exact rational rate, not a float.
ANIMATION_FPS = Fraction(1000, ANIMATION_FRAME_DURATION_MS)
# libx264 quality knob (0 lossless .. 51 worst). 20 is visually lossless for a flat-shaded
# map at this scale while keeping the file a small fraction of the equivalent GIF's size.
ANIMATION_CRF = "20"
# Lower lookahead/motion-search cost while keeping serial encoding deterministic (#1409).
ANIMATION_PRESET = "veryfast"
# Same heartbeat interval world.py's generate/step streams use (#611) -- a slow frame
# batch reads as alive, not stalled, to the frontend's 3-minute idle watchdog.
ANIMATION_HEARTBEAT_INTERVAL_S = PROGRESS_HEARTBEAT_INTERVAL_S


@compute_threads.bounded
def _run_cancellable_step(
    world: World,
    step_fn: Callable[[World, float], None],
    step_years: float,
    stop_event: threading.Event | None,
) -> bool:
    """Run one `step_fn(world, step_years)` under `stop_event` cancellation.

    Stages mutations on an in-memory copy so `world` is never left half-stepped or
    observed in a torn state by lock-free readers if cancelled. Returns True if the step
    completed and was committed to `world`, False if `stop_event` cancelled it.
    """
    if stop_event is None:
        step_fn(world, step_years)
        return True
    if stop_event.is_set():
        return False
    working = copy.deepcopy(world)
    try:
        with trace.cancellation_scope(stop_event):
            step_fn(working, step_years)
        world.__dict__.update(working.__dict__)
        return True
    except trace.StepCancelled:
        return False
    finally:
        working = None


def _encode_png_to_mp4(png_bytes: bytes, enc_w: int, enc_h: int, stream, container) -> None:
    frame_img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    if frame_img.size != (enc_w, enc_h):
        frame_img = frame_img.crop((0, 0, enc_w, enc_h))
    av_frame = av.VideoFrame.from_ndarray(np.asarray(frame_img), format="rgb24")
    for packet in stream.encode(av_frame):
        container.mux(packet)


@compute_threads.bounded
def _encode_rgb_to_mp4(rgb24: np.ndarray, enc_w: int, enc_h: int, stream, container) -> None:
    if rgb24.shape[1] != enc_w or rgb24.shape[0] != enc_h:
        rgb24 = rgb24[:enc_h, :enc_w, :]
    av_frame = av.VideoFrame.from_ndarray(np.ascontiguousarray(rgb24), format="rgb24")
    for packet in stream.encode(av_frame):
        container.mux(packet)


class Mp4FrameEncoder:
    """An in-memory H.264/MP4 writer fed one frame at a time (shared by the server-rendered
    `stream_animation_mp4` and the client-rendered tessellated recordings).

    H.264's yuv420p pixel format needs even dimensions, so an odd width/height is cropped by a
    single pixel rather than rejected. `+faststart` relocates the moov atom to the front so a
    <video> element can begin playback before the whole blob has arrived."""

    def __init__(self, width: int, height: int) -> None:
        self.width, self.height = width - (width % 2), height - (height % 2)
        self._buf = io.BytesIO()
        self.container = av.open(self._buf, mode="w", format="mp4")
        self.stream = self.container.add_stream("libx264", rate=ANIMATION_FPS)
        self.stream.width, self.stream.height = self.width, self.height
        self.stream.pix_fmt = "yuv420p"
        # Frame threading changes decoded pixels and can overlap a later step
        # after encode() returns. Keep the same serial codec in all modes (#1409).
        self.stream.codec_context.thread_count = 1
        self.stream.options = {"crf": ANIMATION_CRF, "preset": ANIMATION_PRESET, "movflags": "+faststart"}

    def add_rgb(self, rgb24: np.ndarray) -> None:
        _encode_rgb_to_mp4(rgb24, self.width, self.height, self.stream, self.container)

    @compute_threads.bounded
    def flush(self) -> None:
        for packet in self.stream.encode():
            self.container.mux(packet)

    def close(self) -> None:
        """Idempotent; must run even for an abandoned run, or the native libx264 context leaks."""
        self.container.close()

    def getvalue(self) -> bytes:
        return self._buf.getvalue()
