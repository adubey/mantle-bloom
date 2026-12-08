"""The frame exchange between a client-rendered recording and the tab (#1166), on its own (#1184).
The run loop is tested in test_client_animation.py."""

import io
from unittest import mock

import pytest
from PIL import Image

from app.client_frames import ClientFrameExchange, FrameUploadError

W, H = 64, 48


def _png(width=W, height=H, mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, (width, height), (0, 40, 90) if mode == "RGB" else (0, 40, 90, 255)).save(buf, "PNG")
    return buf.getvalue()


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


def test_an_upload_racing_a_close_is_not_kept():
    exchange = ClientFrameExchange(W, H)
    exchange.offer(0, b"s", 0.0)
    real_open = Image.open

    def closing_open(*args, **kwargs):  # the run ends while the PNG is being decoded
        exchange.close()
        return real_open(*args, **kwargs)

    with mock.patch.object(Image, "open", closing_open):
        assert exchange.submit(0, _png()) is False
    assert exchange.take_ready() is None

