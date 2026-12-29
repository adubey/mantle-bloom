"""The same read-only endpoint on the local server and lightweight hosted front (#1436)."""

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from . import lesson_ice_sea, lesson_limits

PATH = "/public/lessons/ice-sea"


def answer(request: Request, limiter: lesson_limits.RateLimiter, client: str) -> JSONResponse:
    if request.query_params:
        raise HTTPException(400, "this lesson takes no parameters")
    if not limiter.allow(client):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    try:
        pair = lesson_ice_sea.shared()
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "the ice and sea lesson is temporarily unavailable") from exc
    return JSONResponse(pair, headers={"Cache-Control": "public, max-age=3600"})
