"""The hand-off between a client-rendered recording and the browser tab rendering it (#1166).

`ClientFrameExchange` is thread-safe: the run (on the animation worker) publishes frame
snapshots and encodes uploads in order, and the frame routes (on request threads) serve
snapshots and accept the tab's PNGs. It holds only bytes and pixels, so the session registry
and animation job can refer to it without importing the run in `client_animation`, and through
it the renderer and the world (#1184).
"""

from __future__ import annotations

import io
import threading

import numpy as np
from PIL import Image

# How often a waiting run re-checks for Stop and for uploads.
WAIT_POLL_S = 0.25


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

    def wait(self, timeout: float = WAIT_POLL_S) -> None:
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
