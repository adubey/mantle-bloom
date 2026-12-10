"""The unauthenticated lesson routes (#1229). Stateless: every answer depends only on the query."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from .lesson_params import snap_sea_level
from .lesson_store import LessonStore, LessonUnavailable

# A map for a given level never changes, so a browser or proxy may keep it.
_CACHEABLE = {"Cache-Control": "public, max-age=3600"}


def create_router(store: LessonStore) -> APIRouter:
    router = APIRouter()

    @router.get("/public/lessons/sea-level")
    def sea_level_lesson(level: float = 0.0) -> JSONResponse:
        """The ETOPO Earth map with the sea at `level` metres (snapped to the lesson's 10 m grid and
        clamped to its range) and the land area at that level."""
        try:
            snapped = snap_sea_level(level)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            frame = store.sea_level().frame(snapped)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            {"sea_level_m": frame.sea_level_m, "land_area_km2": frame.land_area_km2, "image_base64": frame.image_base64},
            headers=_CACHEABLE,
        )

    return router
