"""Server-rendered MP4 animation pipeline (`stream_animation_mp4`) and parallel Rust preview renderer."""

from __future__ import annotations

from collections import deque
import concurrent.futures
import copy
import logging
import os
import threading
import time
from collections.abc import Callable

import numpy as np

from . import _render_rust, compute_threads, render_image
from .mp4_encoder import (
    ANIMATION_CRF as ANIMATION_CRF,
    ANIMATION_FPS as ANIMATION_FPS,
    ANIMATION_FRAME_DURATION_MS as ANIMATION_FRAME_DURATION_MS,
    ANIMATION_HEARTBEAT_INTERVAL_S as ANIMATION_HEARTBEAT_INTERVAL_S,
    ANIMATION_PRESET as ANIMATION_PRESET,
    Mp4FrameEncoder as Mp4FrameEncoder,
    _encode_png_to_mp4,
    _encode_rgb_to_mp4,
    _run_cancellable_step,
)
from .world import HeartbeatClock, World, step_world


class _ParallelRustPreviewRenderer:
    """Renders intermediate step previews on a background thread via Rust without holding the session lock."""

    def __init__(
        self,
        projection: str,
        view: str,
        width: int,
        height: int,
        view_rotation: np.ndarray | None,
        on_preview: Callable[[bytes, float, dict | None, float | None], None],
    ) -> None:
        self._projection = projection
        self._view = view
        self._width = width
        self._height = height
        self._view_rotation = None if view_rotation is None else np.array(view_rotation, copy=True)
        self._on_preview = on_preview
        self._closed = threading.Event()
        self._floor_lock = threading.Lock()
        self._min_elapsed_years = float("-inf")
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="animate-preview")
        self._pending: concurrent.futures.Future | None = None

    def advance_floor(self, elapsed_years: float) -> None:
        with self._floor_lock:
            if elapsed_years > self._min_elapsed_years:
                self._min_elapsed_years = elapsed_years

    def maybe_submit(self, world: World, seconds_per_step: float | None) -> None:
        if self._closed.is_set():
            return
        if self._pending is not None and not self._pending.done():
            return
        snap = _render_rust.build_render_snapshot(
            world, self._projection, self._view, self._width, self._height, self._view_rotation
        )
        if snap is None:
            return
        elapsed_years = world.elapsed_years
        stats = copy.deepcopy(world.stats_history[-1]) if world.stats_history else None
        self._pending = self._pool.submit(self._render_one, snap, elapsed_years, stats, seconds_per_step)

    def _render_one(
        self,
        snap: _render_rust.RenderSnapshot,
        elapsed_years: float,
        stats: dict | None,
        seconds_per_step: float | None,
    ) -> None:
        with self._floor_lock:
            if self._closed.is_set() or elapsed_years < self._min_elapsed_years:
                return
        try:
            png_bytes, _ = _render_rust.render_snapshot(snap, want_png=True, want_rgb=False)
            if png_bytes is None:
                return
            with self._floor_lock:
                if self._closed.is_set() or elapsed_years < self._min_elapsed_years:
                    return
                self._min_elapsed_years = elapsed_years
                # Publish before a newer heartbeat or frame can advance the floor (#1409).
                self._on_preview(png_bytes, elapsed_years, stats, seconds_per_step)
        except Exception:  # noqa: BLE001 -- preview render must never fail the real animation
            logging.getLogger(__name__).debug("intermediate Rust animation preview render failed", exc_info=True)

    def close(self) -> None:
        self._closed.set()
        self._pool.shutdown(wait=True)


def _render_rust_frame_pair(snap: _render_rust.RenderSnapshot) -> tuple[bytes, np.ndarray]:
    png_bytes, rgb24 = _render_rust.render_snapshot(snap, want_png=True, want_rgb=True)
    assert png_bytes is not None and rgb24 is not None
    return png_bytes, rgb24


def _flush_pending_frame(pending_frame, enc_w: int, enc_h: int, stream, container) -> tuple[int, bytes, float]:
    prev_num, prev_elapsed, prev_future = pending_frame
    png_bytes, rgb24 = prev_future.result()
    _encode_rgb_to_mp4(rgb24, enc_w, enc_h, stream, container)
    return prev_num, png_bytes, prev_elapsed


def _flush_pending_box(
    pending_box: list,
    frames_box: list[int],
    enc_w: int,
    enc_h: int,
    stream,
    container,
    preview_renderer: _ParallelRustPreviewRenderer | None,
) -> tuple[int, bytes, float] | None:
    pending_frame = pending_box[0]
    if pending_frame is None:
        return None
    pending_box[0] = None
    prev_num, prev_png, prev_elapsed = _flush_pending_frame(pending_frame, enc_w, enc_h, stream, container)
    frames_box[0] = prev_num
    if preview_renderer is not None:
        preview_renderer.advance_floor(prev_elapsed)
    return prev_num, prev_png, prev_elapsed


@compute_threads.bounded
def _render_sync_frame(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray | None,
    enc_w: int,
    enc_h: int,
    stream,
    container,
    *,
    rust_eligible: bool,
) -> bytes:
    if rust_eligible:
        snap = _render_rust.build_render_snapshot(world, projection, view, width, height, view_rotation)
        if snap is not None:
            png_bytes, rgb24 = _render_rust_frame_pair(snap)
            _encode_rgb_to_mp4(rgb24, enc_w, enc_h, stream, container)
            return png_bytes
    png_bytes = render_image.render_png(world, projection, view, width, height, view_rotation)
    _encode_png_to_mp4(png_bytes, enc_w, enc_h, stream, container)
    return png_bytes


def _run_animation_step_batch(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    step_fn,
    step_years: float,
    steps_per_frame: int,
    stop_event,
    step_durations: deque[float],
    on_step_timing: Callable[[float], None] | None,
    on_preview: Callable[[bytes, float, dict | None, float | None], None] | None,
    preview_renderer: _ParallelRustPreviewRenderer | None,
    clock: HeartbeatClock,
    frame_num: int,
    num_frames: int,
    pending_box: list,
    frames_box: list[int],
    enc_w: int,
    enc_h: int,
    stream,
    container,
):
    """Run one frame's `steps_per_frame` steps, flushing any finished prior frame before newer output."""
    stopped_early = False
    for step_idx in range(steps_per_frame):
        t0 = time.monotonic()
        if not _run_cancellable_step(world, step_fn, step_years, stop_event):
            stopped_early = True
            break
        step_durations.append(time.monotonic() - t0)
        seconds_per_step = sum(step_durations) / len(step_durations)
        if on_step_timing is not None:
            on_step_timing(seconds_per_step)
        if pending_box[0] is not None and pending_box[0][2].done():
            flushed = _flush_pending_box(
                pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
            )
            if flushed is not None:
                prev_num, prev_png, prev_elapsed = flushed
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                clock.stamp()
        if on_preview is not None and step_idx < steps_per_frame - 1:
            if pending_box[0] is not None:
                prev_num, prev_png, prev_elapsed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                clock.stamp()
            if preview_renderer is not None:
                preview_renderer.maybe_submit(world, seconds_per_step)
            else:
                preview_png = render_image.render_png(world, projection, view, width, height, view_rotation)
                preview_stats = world.stats_history[-1] if world.stats_history else None
                on_preview(preview_png, world.elapsed_years, preview_stats, seconds_per_step)
                clock.stamp()
        if clock.due():
            if pending_box[0] is not None:
                prev_num, prev_png, prev_elapsed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
            if preview_renderer is not None:
                preview_renderer.advance_floor(world.elapsed_years)
            yield ("heartbeat", frame_num, num_frames, world.elapsed_years)
    return stopped_early


def stream_animation_mp4(
    world: World,
    projection: str,
    view: str,
    width: int,
    height: int,
    view_rotation: np.ndarray,
    step_years: float,
    steps_per_frame: int,
    num_frames: int,
    step_fn=step_world,
    stop_event=None,
    on_preview: Callable[[bytes, float, dict | None, float | None], None] | None = None,
    on_step_timing: Callable[[float], None] | None = None,
    parallel_render: bool | None = None,
    on_frame_boundary: Callable[[int, float], None] | None = None,
):
    """Generator driving the "Record" toolbar action. Renders `world`'s progress in
    `view`/`projection` as an H.264/MP4 video -- frame 0 is the world's current state, and
    each of the `num_frames - 1` frames after it is `steps_per_frame` real `step_fn` calls of
    `step_years` further along -- i.e. each frame costs `steps_per_frame` genuine simulation
    steps, only the last of which gets rendered/encoded, the same as clicking Step
    `steps_per_frame` times and only then looking at the map. This is deliberately *not* one
    bigger `step_fn(world, steps_per_frame * step_years)` call: plate deformation, erosion,
    and volcanism's per-step eruption-chance roll all key off individual step calls, so a
    coarser render cadence (a bigger `steps_per_frame`) still simulates at the same
    granularity as `step_years` alone would, it just skips rendering most of the intermediate
    states. `steps_per_frame=1` makes every frame a real step, while the UI defaults to 10.
    So this permanently advances `world` by
    `(num_frames - 1) * steps_per_frame * step_years` years total (see main.py's
    `/world/animate` -- deliberately not a side-effect-free preview, same "the map really did
    move forward" semantics manually clicking Step that many times would have).

    `stop_event` (a `threading.Event`, checked before and cooperatively during every
    `step_fn` call via `trace.cancellation_scope` -- see main.py's `animation_stop_event` /
    POST /world/animate/stop) lets a caller end the run early without losing the video:
    once set, any in-progress step is cancelled and rolled back to its pre-step whole-step
    state (so `world` is never left half-stepped), any already-rendered or currently
    rendering frame is kept, and the loop breaks so the encoder flushes and returns a
    complete (just shorter) MP4. This is what backs the frontend's "keep going until Stop
    is pressed" animation mode -- `num_frames` there is still a real, finite ceiling (so
    an unattended run can't loop forever), just one the caller isn't expected to reach.

    Yields `("progress", frames_done, num_frames, frame_png_bytes, elapsed_years)` as each
    frame finishes encoding -- `elapsed_years` is `world.elapsed_years` *after* that frame's
    step, so a caller can drive a live elapsed-time counter off the stream instead of it
    sitting frozen until the whole run (and its final world summary) completes -- then a
    final `("done", mp4_bytes, stopped_early, error)` carrying the video, whether
    `stop_event` ended the run early, and an error string if a step or render failed
    after at least one frame. By default for Rust-eligible views (`parallel_render=None`),
    background frame rendering overlaps the next frame's steps, so `("progress", ...)` for
    frame `k` can arrive mid-batch after `world` has already begun stepping frame `k + 1`.
    Callers that persist world checkpoints or drain queued controls must therefore act inside
    `on_frame_boundary(frame_num, elapsed_years)` (invoked synchronously right before queuing
    the background render at the exact end of frame `k`) rather than on `"progress"` receipt.
    While a frame's step batch runs, yields `("heartbeat", frame, num_frames, elapsed_years)`
    whenever more than ANIMATION_HEARTBEAT_INTERVAL_S has passed since the last yield:
    a batch of slow steps with no other output tripped the client's idle watchdog
    (#611), and these imageless ticks reset that timer without checkpointing or
    rendering a partially-stepped frame. Streaming frame-by-frame lets the caller
    show a real progress bar -- and paint each frame onto the live map -- instead of
    blocking the client on one opaque request that can take minutes on
    a big world (up to num_frames frames, each up to steps_per_frame step_world calls + one
    render).

    MP4 replaces the animated GIF this used to emit: an order of magnitude smaller on the
    wire for the same frames, and no 256-color quantization (the GIF path had to quantize
    every frame against the first frame's palette just to stop static regions flickering).
    H.264's yuv420p pixel format needs even dimensions, so an odd requested width/height is
    cropped by a single pixel here rather than rejected upstream."""
    encoder = Mp4FrameEncoder(width, height)
    enc_w, enc_h = encoder.width, encoder.height
    stream, container = encoder.stream, encoder.container

    rust_eligible = (
        render_image.render_png is render_image._ORIG_RENDER_PNG
        and _render_rust.can_render_rust(
            world,
            projection,
            view,
            orig_render_map_png=render_image._ORIG_RENDER_MAP_PNG,
            current_render_map_png=render_image._render_map_png,
        )
    )
    if parallel_render is None:
        use_parallel = rust_eligible and os.environ.get("MANTLE_BLOOM_PARALLEL_RENDER") != "0"
    else:
        use_parallel = bool(parallel_render) and rust_eligible

    # Do not pipeline a second CPU-intensive task alongside a bounded step.
    use_parallel = use_parallel and compute_threads.LIMIT is None
    stopped_early = False
    failure = None
    frames_box = [0]
    clock = HeartbeatClock()
    step_durations: deque[float] = deque(maxlen=10)
    preview_renderer = (
        _ParallelRustPreviewRenderer(projection, view, width, height, view_rotation, on_preview)
        if (on_preview is not None and use_parallel)
        else None
    )
    frame_pool = (
        concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="animate-render")
        if (use_parallel and num_frames > 2)
        else None
    )
    pending_box: list = [None]
    try:
        try:
            for i in range(num_frames):
                if i > 0:
                    stopped_early = yield from _run_animation_step_batch(
                        world, projection, view, width, height, view_rotation,
                        step_fn, step_years, steps_per_frame, stop_event,
                        step_durations, on_step_timing, on_preview, preview_renderer,
                        clock, i + 1, num_frames,
                        pending_box, frames_box, enc_w, enc_h, stream, container,
                    )
                    if stopped_early:
                        break
                flushed = _flush_pending_box(
                    pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                )
                if flushed is not None:
                    prev_num, prev_png, prev_elapsed = flushed
                    yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
                    clock.stamp()
                snap = (
                    _render_rust.build_render_snapshot(world, projection, view, width, height, view_rotation)
                    if (
                        frame_pool is not None
                        and 0 < i < num_frames - 1
                        and not (stop_event is not None and stop_event.is_set())
                    )
                    else None
                )
                if snap is not None:
                    assert frame_pool is not None
                    fut = frame_pool.submit(_render_rust_frame_pair, snap)
                    pending_box[0] = (i + 1, world.elapsed_years, fut)
                    if on_frame_boundary is not None:
                        on_frame_boundary(i + 1, world.elapsed_years)
                else:
                    png_bytes = _render_sync_frame(
                        world, projection, view, width, height, view_rotation,
                        enc_w, enc_h, stream, container, rust_eligible=rust_eligible,
                    )
                    frames_box[0] = i + 1
                    if preview_renderer is not None:
                        preview_renderer.advance_floor(world.elapsed_years)
                    yield ("progress", i + 1, num_frames, png_bytes, world.elapsed_years)
                    clock.stamp()
            flushed = _flush_pending_box(
                pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
            )
            if flushed is not None:
                prev_num, prev_png, prev_elapsed = flushed
                yield ("progress", prev_num, num_frames, prev_png, prev_elapsed)
        except Exception as exc:  # noqa: BLE001 -- preserve completed frames on a failed step or render
            if pending_box[0] is not None:
                try:
                    _flush_pending_box(
                        pending_box, frames_box, enc_w, enc_h, stream, container, preview_renderer
                    )
                    # Do NOT yield ("progress", ...): when a step fails mid-batch, `world` may be
                    # half-stepped, so yielding "progress" would make main._animate_message_line
                    # checkpoint a mid-batch world (#638). Keep the encoded MP4 frame only.
                except Exception:  # noqa: BLE001 -- original failure takes precedence
                    pass
            if not frames_box[0]:
                raise
            logging.getLogger(__name__).exception("animation failed after frame %s", frames_box[0])
            failure = f"{type(exc).__name__}: {exc}"

        encoder.flush()  # libx264's remaining buffered frames
    finally:
        if preview_renderer is not None:
            preview_renderer.close()
        if frame_pool is not None:
            frame_pool.shutdown(wait=True)
        # A disconnected client abandons this generator mid-loop (see main.py's animate
        # GeneratorExit path): the encoder context must still be closed, or each abandoned
        # run leaks a native libx264 context. Closed exactly once -- normal completion
        # reaches this same finally instead of closing inline above.
        encoder.close()
    yield ("done", encoder.getvalue(), stopped_early, failure)
