"""The unauthenticated lesson routes (#1229). Stateless: every answer depends only on the query."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import compute_threads, lesson_floating_crust, lesson_ice_sea_route, lesson_limits, lesson_melting, lesson_params, lesson_rain_render, lesson_rain_sandbox, lesson_water, range_model
from .lesson_params import (
    clamp_glacier_bed, parse_sandbox_terrain, snap_glacier_temp, snap_rain_wind,
    snap_river_change, snap_sandbox_wind, snap_sea_level, snap_watershed_point,
)
from .lesson_store import LessonStore, LessonUnavailable

# A map for a given level never changes, so a browser may keep it. Only the public lesson may sit
# in a shared cache: a gated copy there would be served to people who have not joined a class.
_PUBLIC_CACHE = {"Cache-Control": "public, max-age=3600"}
_CLASSROOM_CACHE = {"Cache-Control": "private, max-age=3600"}


def _glacier_payload(run) -> dict:
    return {
        "temp_offset_c": run.temp_offset_c,
        "step_years": run.step_years,
        "distance_km": run.distance_km,
        "bed_m": run.bed_m,
        "snowline_m": run.snowline_m,
        "baseline_snowline_m": run.baseline_snowline_m,
        "ice_frames": run.ice_frames,
        "length_km": run.length_km,
        "crop_n": run.crop_n,
        "crop_z_b64": run.crop_z_b64,
        "crop_rain_b64": run.crop_rain_b64,
        "crop_ice_frames_b64": run.crop_ice_frames_b64,
    }


async def _parse_glacier_custom_request(request: Request) -> tuple[list[float], int]:
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid JSON body") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("bed_m"), list):
        raise HTTPException(status_code=400, detail="bed_m list is required")
    try:
        bed = clamp_glacier_bed([float(v) for v in payload["bed_m"]])
        snapped = snap_glacier_temp(float(payload.get("temp_offset_c", 0.0)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return bed, snapped


def _water_router() -> APIRouter:
    """The water lesson (#1220): a prepared dataset, so it needs no store and no simulation."""
    router = APIRouter()

    @router.get("/public/lessons/water")
    def water_lesson(sunlight: float = 0.0, planet: str = lesson_params.WATER_PLANET_DEFAULT) -> JSONResponse:
        """The water lesson's prepared answer (#1220): every reservoir's stock and outflow at the sunlight change
        (percent) nearest `sunlight` among the five prepared stops, on a prepared `planet`. It reads a committed
        dataset, never the simulation; the hosted process answers the same request itself."""
        try:
            answer = lesson_water.shared(planet).response(sunlight)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except lesson_water.WaterDataUnavailable as exc:
            raise HTTPException(status_code=503, detail=lesson_water.UNAVAILABLE_MESSAGE) from exc
        return JSONResponse(answer, headers=lesson_water.CACHE_HEADERS)

    @router.get("/public/lessons/water/map")
    def water_lesson_map(planet: str = lesson_params.WATER_PLANET_DEFAULT) -> JSONResponse:
        """The planet's prepared map for the water view (#1220): a class raster, the lake and ice figures, the largest
        rivers and each river's discharge at the five stops. The same committed dataset as the numbers."""
        try:
            answer = lesson_water.shared(planet).map_response()
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except lesson_water.WaterDataUnavailable as exc:
            raise HTTPException(status_code=503, detail=lesson_water.UNAVAILABLE_MESSAGE) from exc
        return JSONResponse(answer, headers=lesson_water.CACHE_HEADERS)

    return router


def _prepared_router() -> APIRouter:
    """Prepared datasets need no store or simulation."""
    router = APIRouter()

    limiter = lesson_limits.RateLimiter(60, 10)

    @router.get(lesson_ice_sea_route.PATH)
    def ice_sea_lesson(request: Request) -> JSONResponse:
        return lesson_ice_sea_route.answer(request, limiter, request.client.host if request.client else "unknown")

    @router.get("/public/lessons/melting")
    def melting_lesson() -> JSONResponse:
        """The melting lesson's prepared planet: each place's cross-section from the model, and the lesson's own guide
        depths. A committed dataset, never the simulation; the hosted process answers the same request itself."""
        try:
            answer = lesson_melting.shared()
        except lesson_melting.MeltingDataUnavailable as exc:
            raise HTTPException(status_code=503, detail=lesson_melting.UNAVAILABLE_MESSAGE) from exc
        return JSONResponse(answer, headers=lesson_melting.CACHE_HEADERS)

    return router


def _watershed_router(store: LessonStore) -> APIRouter:
    """The watershed lesson (#1223): four rainfall maps, flow grid, guided outlets, and Explore lookup."""
    router = APIRouter()

    @router.get("/public/lessons/watershed")
    @compute_threads.bounded
    def watershed_lesson() -> JSONResponse:
        try:
            answer = store.watershed().land()
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(answer, headers=_PUBLIC_CACHE)

    @router.get("/public/lessons/watershed/basin")
    @compute_threads.bounded
    def watershed_basin(east: float, north: float) -> JSONResponse:
        try:
            east_km, north_km = snap_watershed_point(east, north)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            answer = store.watershed().basin_at(east_km, north_km)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(answer, headers=_PUBLIC_CACHE)

    return router


def create_router(store: LessonStore) -> APIRouter:
    router = APIRouter()
    router.include_router(_water_router())
    router.include_router(_prepared_router())
    router.include_router(_watershed_router(store))

    # The same lesson under two prefixes (#1236): /public is open to everyone, and the hosted
    # front process admits /classroom only to students who have joined a class. A lesson that is
    # costly to compute is registered under /classroom alone. The worker trusts no one by path,
    # but it is reachable only through the front process, which does the gating.
    @router.get("/public/lessons/sea-level")
    @router.get("/classroom/lessons/sea-level")
    @compute_threads.bounded
    def sea_level_lesson(request: Request, level: float = 0.0) -> JSONResponse:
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
            headers=_CLASSROOM_CACHE if request.url.path.startswith("/classroom/") else _PUBLIC_CACHE,
        )

    @router.get("/public/lessons/river")
    @compute_threads.bounded
    def river_lesson(change: float = 0.0) -> JSONResponse:
        """One river on a relaxed mountain range after its outlet moves by `change` metres (snapped
        to the lesson's 100 m grid and clamped): its bed height along the river after each 20,000-year
        step, from the starting profile on."""
        try:
            snapped = snap_river_change(change)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            run = store.river().run(snapped)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(
            {
                "change_m": run.change_m, "step_years": run.step_years, "distance_km": run.distance_km,
                "frames": run.frames, "lake_depth_m": run.lake_depth_m, "carve_along": run.carve_along, "lake_along": run.lake_along, "images": run.images, "cut_overlays": run.cut_overlays,
            },
            headers=_PUBLIC_CACHE,
        )

    @router.get("/public/lessons/glacier")
    @compute_threads.bounded
    def glacier_lesson(temp: float = 0.0) -> JSONResponse:
        """A 1D valley glacier on a young mountain range after a step temperature change `temp`
        (deg C, snapped to 1 C and clamped to -4..+4 C): snowline, ice thickness along the valley,
        glacier length, and cropped valley maps at each 25-year step from 0 to 500 model years."""
        try:
            snapped = snap_glacier_temp(temp)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            run = store.glacier().run(snapped)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(_glacier_payload(run), headers=_PUBLIC_CACHE)

    @compute_threads.bounded
    def run_custom_glacier(bed, snapped):
        return store.glacier().custom_run(bed, snapped)

    @router.post("/public/lessons/glacier/custom")
    async def glacier_custom_lesson(request: Request) -> JSONResponse:
        """Run the 1D glacier solver on a student-drawn mountain profile."""
        bed, snapped = await _parse_glacier_custom_request(request)
        try:
            # Waiting for another world to yield must not block the event loop (#1409).
            run = await run_in_threadpool(run_custom_glacier, bed, snapped)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return JSONResponse(_glacier_payload(run))

    @router.get("/public/lessons/floating-crust")
    def floating_crust_lesson() -> JSONResponse:
        return JSONResponse(lesson_floating_crust.sections(), headers=_PUBLIC_CACHE)

    @router.get("/public/lessons/rain-shadow")
    @compute_threads.bounded
    def rain_shadow_lesson(wind_from: float = 180.0) -> JSONResponse:
        """The rain on one mountain range under a wind from the south (180) or the north (0): `wind_from` is
        snapped to whichever is nearer. The reply is the rain across the range lined up on its crest, and a map
        of the rain. The picture is the same for both winds: 180 blows toward the right of it, 0 toward the left."""
        try:
            snapped = snap_rain_wind(wind_from)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            run = store.rain().run(snapped)
        except LessonUnavailable as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        transect = run.transect
        return JSONResponse(
            {
                "wind_from_deg": run.wind_from_deg, "distance_km": transect.distance_km,
                "height_m": transect.height_m, "rain_mm_per_yr": transect.rain_mm_per_yr,
                "upwind_mm_per_yr": transect.upwind_mm_per_yr, "lee_mm_per_yr": transect.lee_mm_per_yr,
                "upwind_side": transect.upwind_side,
                "rain_ramp": [{"mm_per_yr": mm, "rgb": list(rgb)} for mm, rgb in lesson_rain_render.RAIN_RAMP],
                "image_base64": run.image_base64, "relief_base64": run.relief_base64,
            },
            headers=_PUBLIC_CACHE,
        )

    @router.get("/public/lessons/rain-shadow/sandbox")
    @compute_threads.bounded
    def rain_shadow_sandbox(terrain: str, wind_from: float = 270.0) -> JSONResponse:
        """The rain on a range the student drew: `terrain` is 1,600 digits (a 40 x 40 grid of height levels 0 to 9,
        500 m each, top row of the picture first) and `wind_from` a compass bearing snapped to the nearest 45 degrees.
        Computed fresh from the request, so nothing is stored and nothing is shared."""
        try:
            levels = parse_sandbox_terrain(terrain)
            snapped = snap_sandbox_wind(wind_from)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not range_model.available():
            raise HTTPException(status_code=503, detail="the mountain-range model is not built on this server")
        return JSONResponse(lesson_rain_sandbox.sandbox_answer(levels, snapped), headers=_PUBLIC_CACHE)

    return router
