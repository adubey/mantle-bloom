"""Classroom access routes (#1236): teachers manage classes, students join with a link or code.

Teacher routes need a signed-in account (a Google sign-in today; the check that the account may
hold classes is `classes.can_own_classes`, where a paid entitlement will go). Student routes need
no account: `POST /class/join` trades a credential for a device session cookie, and
`require_class_session` is the dependency lesson routes use to demand one.
"""

from __future__ import annotations

import base64
import binascii
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import auth, classes, mailer, users
from .lesson_limits import RateLimiter

EMAIL_PER_HOUR = 6  # QR emails one teacher may send an hour
MAX_QR_PNG_BYTES = 200_000
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CLASS_COOKIE = "mb_class"
CLASS_COOKIE_MAX_AGE_S = 30 * 24 * 3600
# Wrong guesses lock one client out for a while; a service-wide cap bounds a spread-out guesser.
# A whole school can sit behind one address, and a class joins in the first minutes of a period,
# so these allow a few classes' worth of typos and joins from one address.
CLIENT_FAILURES = 60
CLIENT_FAILURE_WINDOW_S = 10 * 60
GLOBAL_FAILURES = 120
GLOBAL_FAILURE_WINDOW_S = 60.0
CLIENT_ATTEMPTS = 300
CLIENT_ATTEMPT_WINDOW_S = 5 * 60


class NewClass(BaseModel):
    name: str
    seat_cap: int


class Joining(BaseModel):
    open: bool


class EmailQr(BaseModel):
    png_base64: str = Field(max_length=300_000)


class JoinRequest(BaseModel):
    credential: str
    nickname: str | None = None


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    last = forwarded.rsplit(",", 1)[-1].strip()
    return last or (request.client.host if request.client else "unknown")


def _teacher_id(request: Request) -> int:
    actor = auth.request_actor(request, auth.load_config(request))
    if actor is None:
        raise HTTPException(401, "Sign in to manage classes")
    if actor.user_id is None or not classes.can_own_classes(actor.user_id):
        raise HTTPException(403, "A teacher account is required to manage classes")
    return actor.user_id


def _class_view(record: classes.ClassRecord, request: Request, sessions: int | None = None) -> dict:
    base = auth.load_config(request).public_url or str(request.base_url).rstrip("/")
    view = {
        "id": record.id,
        "name": record.name,
        "seat_cap": record.seat_cap,
        "short_code": record.short_code,
        "code_expires_at": record.code_expires_at,
        "joining_open": record.joining_open,
        "expires_at": record.expires_at,
        "expired": record.expired,
        "join_url": f"{base}/join?c={quote(record.link_token, safe='')}",
    }
    if sessions is not None:
        view["seats_used"] = sessions
    return view


def _teacher_email(teacher: int) -> str | None:
    """The teacher's own verified address, or None when mail is off or none is on file."""
    return users.shared_store().email_for_user(teacher) if mailer.configured() else None


def _decode_png(encoded: str) -> bytes:
    try:
        png = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(400, "The QR image is not valid") from exc
    if not png.startswith(PNG_MAGIC) or len(png) > MAX_QR_PNG_BYTES:
        raise HTTPException(400, "The QR image is not valid")
    return png


def _send_qr(teacher: int, class_id: str, body: EmailQr, request: Request, limiter: RateLimiter) -> None:
    to = _teacher_email(teacher)
    if to is None:
        raise HTTPException(409, "Email is not available for this account")
    png = _decode_png(body.png_base64)
    try:
        record = classes.shared_store().owned_class(teacher, class_id, live=True)
    except classes.ClassError as exc:
        raise _refuse(exc) from exc
    if not limiter.allow(str(teacher)):
        raise HTTPException(429, "Too many emails; try again later")
    link = _class_view(record, request)["join_url"]
    text = (
        f"Join {record.name} on Mantle-Bloom.\n\n"
        f"Code: {record.short_code} (stops working at {record.code_expires_at})\n"
        f"Link: {link}\n\nThe QR code is attached; students can scan it to join.\n"
    )
    try:
        mailer.send(to, f"Join code for {record.name}", text, [("join-qr.png", png)])
    except mailer.MailError as exc:
        raise HTTPException(502, str(exc)) from exc


def require_class_session(request: Request) -> tuple[classes.SessionRecord, classes.ClassRecord]:
    """FastAPI dependency: the live student session, or 401. For lesson routes that are not public."""
    found = classes.shared_store().session_for_token(request.cookies.get(CLASS_COOKIE))
    if found is None:
        raise HTTPException(401, "Join your class with its link or code first")
    return found


def _refuse(error: classes.ClassError) -> HTTPException:
    return HTTPException(error.status, str(error))


def create_router(
    attempts: RateLimiter | None = None, client_failures: RateLimiter | None = None,
    global_failures: RateLimiter | None = None,
) -> APIRouter:
    router = APIRouter()
    email_limiter = RateLimiter(EMAIL_PER_HOUR, 3600.0)
    attempts = attempts or RateLimiter(CLIENT_ATTEMPTS, CLIENT_ATTEMPT_WINDOW_S)
    client_failures = client_failures or RateLimiter(CLIENT_FAILURES, CLIENT_FAILURE_WINDOW_S)
    global_failures = global_failures or RateLimiter(GLOBAL_FAILURES, GLOBAL_FAILURE_WINDOW_S, max_keys=1)

    @router.post("/classes")
    def create_class(body: NewClass, request: Request) -> dict:
        teacher = _teacher_id(request)
        try:
            return _class_view(classes.shared_store().create_class(teacher, body.name, body.seat_cap), request, 0)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc

    @router.get("/classes")
    def list_classes(request: Request) -> dict:
        teacher = _teacher_id(request)
        store = classes.shared_store()
        seats = store.seats_used(teacher)
        can_email = _teacher_email(teacher) is not None
        return {
            "classes": [
                {**_class_view(record, request, seats.get(record.id, 0)), "can_email": can_email}
                for record in store.list_classes(teacher)
            ]
        }

    @router.get("/classes/{class_id}")
    def class_detail(class_id: str, request: Request) -> dict:
        teacher = _teacher_id(request)
        store = classes.shared_store()
        try:
            record = store.owned_class(teacher, class_id)
            sessions = store.list_sessions(teacher, class_id)
            audit = store.audit_log(teacher, class_id)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc
        return {
            **_class_view(record, request, len(sessions)),
            "sessions": [{"id": s.id, "nickname": s.nickname, "joined_at": s.created_at} for s in sessions],
            "audit": audit,
        }

    @router.post("/classes/{class_id}/rotate-code")
    def rotate(class_id: str, request: Request) -> dict:
        teacher = _teacher_id(request)
        try:
            return _class_view(classes.shared_store().rotate_code(teacher, class_id), request)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc

    @router.post("/classes/{class_id}/joining")
    def joining(class_id: str, body: Joining, request: Request) -> dict:
        teacher = _teacher_id(request)
        try:
            return _class_view(classes.shared_store().set_joining(teacher, class_id, body.open), request)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc

    @router.post("/classes/{class_id}/email-qr")
    def email_qr(class_id: str, body: EmailQr, request: Request) -> dict:
        """Mail the join code, link and QR image to the teacher's own address, and only that."""
        teacher = _teacher_id(request)
        _send_qr(teacher, class_id, body, request, email_limiter)
        return {"sent": True}

    @router.delete("/classes/{class_id}/sessions/{session_id}")
    def remove_session(class_id: str, session_id: str, request: Request) -> dict:
        teacher = _teacher_id(request)
        try:
            classes.shared_store().remove_session(teacher, class_id, session_id)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc
        return {"removed": session_id}

    @router.delete("/classes/{class_id}")
    def close_class(class_id: str, request: Request) -> dict:
        teacher = _teacher_id(request)
        try:
            classes.shared_store().close_class(teacher, class_id)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc
        return {"closed": class_id}

    @router.post("/class/join")
    def join(body: JoinRequest, request: Request) -> Response:
        key = _client_key(request)
        if client_failures.exhausted(key) or not attempts.allow(key) or global_failures.exhausted("all"):
            raise HTTPException(429, "too many attempts; wait a few minutes and try again")
        store = classes.shared_store()
        try:
            token, session, record = store.join(
                body.credential[:200], body.nickname, request.cookies.get(CLASS_COOKIE),
            )
        except classes.ClassError as exc:
            if exc.status == 404:
                client_failures.allow(key)
                global_failures.allow("all")
            raise _refuse(exc) from exc
        response = JSONResponse({"class": record.name, "nickname": session.nickname})
        response.set_cookie(CLASS_COOKIE, token, max_age=CLASS_COOKIE_MAX_AGE_S, path="/",
                            secure=True, httponly=True, samesite="lax")
        return response

    @router.get("/class/session")
    def class_session(found: tuple = Depends(require_class_session)) -> dict:
        session, record = found
        return {"class": record.name, "nickname": session.nickname}

    return router
