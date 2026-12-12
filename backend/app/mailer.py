"""Outbound email through Resend's HTTPS API (#1236). Off until a key is configured.

`MANTLE_BLOOM_RESEND_KEY` is the API key and `MANTLE_BLOOM_MAIL_FROM` the sender address (a
domain verified with the provider). Without both, `configured()` is False and callers hide
their email features. Callers choose recipients; the classroom code only ever mails a
teacher's own verified address.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request

API_URL = "https://api.resend.com/emails"
TIMEOUT_S = 10


class MailError(Exception):
    """The provider refused or could not be reached."""


def configured() -> bool:
    return bool(os.environ.get("MANTLE_BLOOM_RESEND_KEY") and os.environ.get("MANTLE_BLOOM_MAIL_FROM"))


def send(to: str, subject: str, text: str, attachments: list[tuple[str, bytes]] | None = None) -> None:
    """Send one plain-text email with optional (filename, bytes) attachments."""
    if not configured():
        raise MailError("Email is not configured")
    payload = {
        "from": os.environ["MANTLE_BLOOM_MAIL_FROM"],
        "to": [to],
        "subject": subject,
        "text": text,
        "attachments": [
            {"filename": name, "content": base64.b64encode(data).decode("ascii")} for name, data in attachments or []
        ],
    }
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Authorization": f"Bearer {os.environ['MANTLE_BLOOM_RESEND_KEY']}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S):
            return
    except (urllib.error.URLError, OSError) as exc:
        raise MailError("The email could not be sent") from exc
