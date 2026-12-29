"""Classroom access routes (#1236): teachers manage classes, students join with a link or code.

Teacher routes need a signed-in account (a Google sign-in today; the check that the account may
hold classes is `classes.can_own_classes`, where a paid entitlement will go). Student routes need
no account: `POST /class/join` trades a credential for a device session cookie, and
`require_class_session` is the dependency lesson routes use to demand one.
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import auth, class_email, classes
from .lesson_limits import RateLimiter

CLASS_COOKIE = "mb_class"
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


async def _empty_request(request: Request) -> None:
    # Reject even chunked uploads before assembling the body. No message fields come from the caller.
    if request.url.query:
        raise HTTPException(400, "Email requests take no parameters")
    async for chunk in request.stream():
        if chunk:
            raise HTTPException(400, "Email requests take no body")


def _join_url(base: str, record: classes.ClassRecord) -> str:
    return f"{base}/join?c={quote(record.link_token, safe='')}"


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
        "join_url": _join_url(base, record),
    }
    if sessions is not None:
        view["seats_used"] = sessions
    return view


def require_class_session(request: Request) -> tuple[classes.SessionRecord, classes.ClassRecord]:
    """FastAPI dependency: the live student session, or 401. For lesson routes that are not public."""
    found = classes.shared_store().session_for_token(request.cookies.get(CLASS_COOKIE))
    if found is None:
        raise HTTPException(401, "Join your class with its link or code first")
    return found


def _refuse(error: classes.ClassError) -> HTTPException:
    return HTTPException(error.status, str(error))


def _register_email_route(router: APIRouter, limits: class_email.EmailLimits) -> None:
    @router.post("/classes/{class_id}/email-qr", dependencies=[Depends(_empty_request)])
    def email_qr(class_id: str, request: Request) -> JSONResponse:
        teacher = _teacher_id(request)
        recipient = auth.google_session_email(request, teacher)
        headers = {"Cache-Control": "no-store"}
        if not recipient:
            return JSONResponse({
                "code": "google_sign_in_required",
                "detail": "Sign in again with a verified Google email to get the QR code.",
            }, status_code=403, headers=headers)
        try:
            record = classes.shared_store().owned_class(teacher, class_id, live=True)
        except classes.ClassError as exc:
            raise _refuse(exc) from exc
        base = auth.load_config(request).public_url
        if not class_email.configured(base):
            return JSONResponse({
                "code": "email_disabled", "detail": "Class email is unavailable. Download or print the QR code instead.",
            }, status_code=503, headers=headers)
        if not limits.allow(teacher):
            raise HTTPException(429, "Email limit reached. Try again later or download the QR code.")
        try:
            class_email.submit(recipient, record.name, _join_url(base, record))
        except class_email.DeliveryError as exc:
            return JSONResponse({"code": "email_service", "detail": str(exc)}, status_code=502, headers=headers)
        return JSONResponse({"status": "submitted"}, status_code=202, headers=headers)


def create_router(
    attempts: RateLimiter | None = None, client_failures: RateLimiter | None = None,
    global_failures: RateLimiter | None = None,
    email_limits: class_email.EmailLimits | None = None,
) -> APIRouter:
    router = APIRouter()
    _register_email_route(router, email_limits or class_email.EmailLimits())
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
    def list_classes(request: Request, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
        teacher = _teacher_id(request)
        store = classes.shared_store()
        seats = store.seats_used(teacher)
        return {"classes": [_class_view(record, request, seats.get(record.id, 0)) for record in store.list_classes(teacher)]}

    @router.get("/classes/{class_id}")
    def class_detail(class_id: str, request: Request, response: Response) -> dict:
        response.headers["Cache-Control"] = "no-store"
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
        # The cookie lives as long as the class: a shorter one would strand the device's seat.
        remaining = int((datetime.fromisoformat(record.expires_at) - datetime.now(UTC)).total_seconds())
        response.set_cookie(CLASS_COOKIE, token, max_age=max(1, remaining), path="/",
                            secure=True, httponly=True, samesite="lax")
        return response

    @router.get("/class/session")
    def class_session(found: tuple = Depends(require_class_session)) -> dict:
        session, record = found
        return {"class": record.name, "nickname": session.nickname}

    return router
