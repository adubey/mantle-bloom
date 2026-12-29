"""Optional, teacher-initiated classroom QR delivery through Resend (#1445)."""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import threading

from .lesson_limits import RateLimiter

_SENDER = "noreply@mantle-bloom.com"
_LOG = logging.getLogger(__name__)
_DAY = 24 * 3600


def configured(public_url: str) -> bool:
    """Never build a mailed bearer link from a browser's Host header."""
    key = os.environ.get("RESEND_API_KEY", "").strip()
    return (
        bool(key) and key.isascii() and key.isprintable() and " " not in key
        and os.environ.get("MANTLE_BLOOM_EMAIL_FROM", "").strip() == _SENDER
        and len(public_url) <= 261
        and re.fullmatch(r"https://(?:(?!-)[a-zA-Z0-9-]{1,63}(?<!-)\.)+[a-zA-Z]{2,63}", public_url) is not None
    )


class EmailLimits:
    """Reserve all three allowances together. Neither a refusal nor a slow send blocks other teachers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hourly = RateLimiter(5, 3600)
        self._daily = RateLimiter(10, _DAY)
        self._total = RateLimiter(90, _DAY, max_keys=1)

    def allow(self, teacher: int) -> bool:
        checks = ((self._hourly, str(teacher)), (self._daily, str(teacher)), (self._total, "all"))
        with self._lock:
            if any(limit.exhausted(key) for limit, key in checks):
                return False
            for limit, key in checks:
                limit.allow(key)
            return True


def qr_png(join_url: str) -> bytes:
    import segno

    image = io.BytesIO()
    qr = segno.make_qr(join_url, error="M", boost_error=False)
    qr.save(image, kind="png", scale=8, border=4)
    return image.getvalue()


class DeliveryError(Exception):
    """Only safe, teacher-facing messages may cross the provider boundary."""


def submit(recipient: str, name: str, join_url: str) -> None:
    import httpx

    label = " ".join(name.split())
    message = {
        "from": f"Mantle Bloom <{_SENDER}>",
        "to": [recipient],
        "subject": "Your Mantle Bloom class QR code",
        "text": (
            f"Here is the join QR code for {label}.\n\n{join_url}\n\n"
            "Share it only with your class. Students can join while joining is open. "
            "If you paused joining, reopen it on the teacher page when you're ready."
        ),
        "attachments": [{
            "filename": "class-qr.png",
            "content": base64.b64encode(qr_png(join_url)).decode("ascii"),
        }],
    }
    key = os.environ["RESEND_API_KEY"].strip()
    uncertain = "We couldn't confirm the email. Check your inbox before trying again."
    try:
        response = httpx.post(
            "https://api.resend.com/emails", headers={"Authorization": f"Bearer {key}"},
            json=message, timeout=8.0, follow_redirects=False,
        )
        if not response.is_success:
            _LOG.warning("Class QR email service returned HTTP %d", response.status_code)
            if response.is_server_error:
                raise DeliveryError(uncertain)
            raise DeliveryError("Email service unavailable. Try again later or download the QR code.")
        result = response.json()
    except (httpx.HTTPError, ValueError):
        _LOG.warning("Class QR email submission could not be confirmed")
        raise DeliveryError(uncertain) from None
    if not isinstance(result, dict) or not isinstance(result.get("id"), str) or not result["id"].strip():
        _LOG.warning("Class QR email service returned no message ID")
        raise DeliveryError(uncertain)
