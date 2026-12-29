"""Exercise Resend without credentials, network access or real join links."""

import base64
import io
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
import segno
from PIL import Image

from app import class_email


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "secret-test-only")
    monkeypatch.setenv("MANTLE_BLOOM_EMAIL_FROM", "noreply@mantle-bloom.com")


@pytest.mark.usefixtures("mail")
def test_requires_a_trusted_origin_and_fixed_sender(monkeypatch):
    for url in ("", "http://example.com", "https://", "https://a@b.com", "https://a.com?x", "https://a.com/x"):
        assert not class_email.configured(url)
    origin = "https://mantle-bloom.com"
    monkeypatch.setenv("MANTLE_BLOOM_EMAIL_FROM", " noreply@mantle-bloom.com ")
    assert class_email.configured(origin)
    monkeypatch.setenv("RESEND_API_KEY", "Bearer secret")
    assert not class_email.configured(origin)
    monkeypatch.setenv("RESEND_API_KEY", "secret")
    monkeypatch.setenv("MANTLE_BLOOM_EMAIL_FROM", "someone@example.com")
    assert not class_email.configured(origin)


@pytest.mark.usefixtures("mail")
def test_email_contains_only_the_current_link_and_printable_png(monkeypatch, caplog):
    calls = []
    link = "https://mantle-bloom.com/join?c=private-token"

    def post(url, **kwargs):
        calls.append((url, kwargs))
        return httpx.Response(200, json={"id": "accepted"})

    monkeypatch.setattr(httpx, "post", post)
    class_email.submit("owner@example.org", "Period\r\n3", link)
    (url, request), = calls
    assert url == "https://api.resend.com/emails"
    assert request["headers"] == {"Authorization": "Bearer secret-test-only"}
    assert not request["follow_redirects"] and 0 < request["timeout"] <= 10
    body = request["json"]
    assert body["from"] == "Mantle Bloom <noreply@mantle-bloom.com>"
    assert body["to"] == ["owner@example.org"]
    assert link in body["text"] and "Period 3" in body["text"]
    assert "\n" not in body["subject"] and "html" not in body
    file, = body["attachments"]
    assert file["filename"] == "class-qr.png"
    png = Image.open(io.BytesIO(base64.b64decode(file["content"], validate=True)))
    assert png.format == "PNG"
    expected = segno.make_qr(link, error="M", boost_error=False)
    assert png.size == expected.symbol_size(scale=8, border=4)
    # Check every module including the white border against the exact URL.
    pixels = png.convert("L")
    for y, row in enumerate(expected.matrix_iter(border=4)):
        assert [pixels.getpixel((x * 8 + 4, y * 8 + 4)) == 0 for x in range(png.width // 8)] == list(row)
    assert "owner@example.org" not in caplog.text and link not in caplog.text


@pytest.mark.usefixtures("mail")
@pytest.mark.parametrize("status", [None, 200, 202, 302, 422, 500])
def test_provider_failure_never_echoes_secrets(monkeypatch, caplog, status):
    def post(*args, **kwargs):
        if status is None:
            raise httpx.ReadTimeout("private-token")
        if status == 202:
            return httpx.Response(status, json={"error": "private-token"})
        return httpx.Response(status, text="private-token")

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(class_email.DeliveryError) as error:
        class_email.submit("owner@example.org", "Class", "https://example.org/join?c=private-token")
    assert ("Check your inbox" in str(error.value)) == (status in (None, 200, 202, 500))
    assert "Class QR email" in caplog.text
    for sensitive in ("private-token", "owner@example.org", "secret-test-only"):
        assert sensitive not in caplog.text + str(error.value)


def test_concurrent_limits_are_atomic_and_denials_do_not_spend_other_quotas():
    limits = class_email.EmailLimits()
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(limits.allow, [1] * 100)) == 5
    assert sum(limits.allow(i // 5 + 2) for i in range(85)) == 85
    assert not limits.allow(100)
    assert not limits._hourly._events.get("100")


def test_daily_teacher_limit_survives_hourly_reset():
    limits = class_email.EmailLimits()
    for _ in range(2):
        assert all(limits.allow(1) for _ in range(5))
        limits._hourly._events.clear()
    assert not limits.allow(1)
    assert limits.allow(2)
