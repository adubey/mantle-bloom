"""Lightweight Railway entry point. Only its child process imports the simulator."""

from __future__ import annotations

import asyncio
import base64
import binascii
import logging
import os
import re
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.openapi.docs import get_redoc_html, get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.routing import Route

from . import (
    auth, billing, body_limit, checkpoint, class_email, class_routes, climate_status, lesson_ice_sea_route,
    lesson_limits, lesson_melting, lesson_params, lesson_water, memory_probe, public_view,
    security_headers, users,
)
from .frontend_files import mount_frontend
from .thread_options import configure as configure_threads
from .hosted_worker import HostedWorker, WorkerUnavailable

_logger = logging.getLogger(__name__)
_WORLD_PATH = "/public/worlds/{world_id}"
_WORLD_ID = re.compile(r"[0-9a-f]{32}")
_IDLE_SECONDS = 90.0
_RECOVERY_RETRY_SECONDS = 5.0
_STATE_POLL_INTERVAL = 0.5
_NO_STORE = {"Cache-Control": "no-store"}


def _root() -> checkpoint.CheckpointStore:
    store = checkpoint.CheckpointStore.from_env()
    if store is None:
        raise RuntimeError("hosted mode requires a checkpoint volume")
    return store


def _records(root: checkpoint.CheckpointStore) -> list[dict]:
    try:
        records = root.load_index() or []
    except (OSError, checkpoint.RegistryIndexError) as exc:
        raise HTTPException(503, "the world index is unavailable") from exc
    records.sort(key=lambda row: row["updated_at"], reverse=True)
    return records


def _idle_seconds() -> float:
    message = "MANTLE_BLOOM_IDLE_SECONDS must be positive and finite"
    try:
        seconds = float(os.environ.get("MANTLE_BLOOM_IDLE_SECONDS", _IDLE_SECONDS))
    except ValueError as exc:
        raise ValueError(message) from exc
    if not 0 < seconds < float("inf"):
        raise ValueError(message)
    return seconds


@asynccontextmanager
async def _lifespan(app: FastAPI):
    configure_threads(default="auto")  # Validate before the first on-demand worker starts.
    root = _root()
    root.check_writable()
    # Shared with every child in this container when OAuth signing is unconfigured.
    public_view.share_fallback_secret()
    idle_seconds = _idle_seconds()
    records = _records(root)
    stores = [root.for_world(row["world_id"]) for row in records]
    for store in stores:
        store.check_writable()
    with tempfile.TemporaryDirectory(prefix="mb-worker-") as directory:
        worker = HostedWorker(Path(directory) / "app.sock", idle_seconds)
        app.state.worker = worker
        app.state.warm_task = None
        app.state.public_warm_after = 0.0
        app.state.openapi_lock = asyncio.Lock()
        app.state.openapi = None
        app.state.lesson_limiter = lesson_limits.RateLimiter(_LESSON_REQUESTS, _LESSON_WINDOW_S)
        app.state.classroom_limiter = lesson_limits.RateLimiter(_LESSON_REQUESTS, _LESSON_WINDOW_S)
        supervisor = asyncio.create_task(_supervise_worker(root, worker))
        try:
            yield
        finally:
            tasks = [supervisor]
            if app.state.warm_task is not None:
                tasks.append(app.state.warm_task)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await worker.close()


def _saved_run_to_resume(root: checkpoint.CheckpointStore) -> bool:
    records = _records(root)
    stores = [root.for_world(row["world_id"]) for row in records]
    if not records:
        stores = [root]
    return any(store.has_world() and store.load_status().running for store in stores)


async def _supervise_worker(root: checkpoint.CheckpointStore, worker: HostedWorker) -> None:
    retry_at = 0.0
    clock = asyncio.get_running_loop().time
    while True:
        if worker.ready:
            await worker.retire_if_idle()
        elif clock() >= retry_at:
            try:
                if await asyncio.to_thread(_saved_run_to_resume, root):
                    await worker.prepare()
            except (OSError, WorkerUnavailable, httpx.RequestError, HTTPException):
                _logger.exception("could not resume saved Play sessions")
            retry_at = clock() + _RECOVERY_RETRY_SECONDS
        await asyncio.sleep(min(worker.idle_seconds, _RECOVERY_RETRY_SECONDS))


async def _warm(app: FastAPI, world_id: str) -> None:
    worker = app.state.worker
    try:
        await worker.warm(world_id)
    except (OSError, WorkerUnavailable, httpx.RequestError):
        _logger.exception("could not warm the simulation")
    finally:
        app.state.public_warm_after = asyncio.get_running_loop().time() + 2 * worker.idle_seconds
        app.state.warm_task = None


def _public_record(world_id: str, *, include_running: bool = False) -> tuple[dict, checkpoint.CheckpointStore]:
    root = _root()
    for record in _records(root):
        if record["world_id"] == world_id:
            store = root.for_world(world_id)
            if public_view.is_publicly_visible(world_id, record["is_public"], include_running and store.load_status().running):
                return record, store
            break
    raise HTTPException(404, "no such public world")


def _summary(store: checkpoint.CheckpointStore) -> dict | None:
    saved = store.load_hosted_summary()
    return None if saved is None else _viewer_summary(saved)


def _viewer_summary(saved: dict) -> dict:
    return {key: saved[key] for key in ("revision", "seed", "elapsed_years", "climate_availability")}


def _presentation(record: dict, world: dict | None) -> tuple[str, list[float]]:
    """The shared view and orientation viewers are shown for `record` and its published `world`
    summary: the owner's view, except a biome-bearing one falls back to Elevation while the world
    has no current climate (GitHub #1295), exactly as the simulator itself answers."""
    view = record.get("viewer_view")
    view = view if view in public_view.GUEST_VIEWS else public_view.GUEST_DEFAULT_VIEW
    if world is not None:
        view = climate_status.effective_view(view, world.get("climate_availability"))
    return (view, record.get("viewer_rotation") or list(public_view.GUEST_IDENTITY_ROTATION))


def _state(record: dict, world: dict, request: Request, guest_demo: bool = False, *, running: bool = False) -> dict:
    view, rotation = _presentation(record, world)
    return {
        "name": record["name"], "world": world, "running": running,
        "is_default": record.get("is_default", False), "view": view, "rotation": rotation,
        "steps_remaining": public_view.steps_remaining(request, auth.load_config(request), guest_demo),
        "step_limit": public_view.GUEST_STEP_LIMIT, "step_years": public_view.GUEST_STEP_YEARS,
        "step_progress": None, "snapshot_first": True,
    }


def _snapshot(
    store: checkpoint.CheckpointStore, record: dict, *, revision: str | None = None,
) -> tuple[dict, str] | None:
    generation = store.world_generation()
    world = _summary(store)
    if generation is None or world is None or (revision is not None and world["revision"] != revision):
        return None
    entry = store.load_viewer_image()
    if entry is None or entry.get("generation") != generation:
        return None
    view, rotation = _presentation(record, world)
    expected = {
        "seed": world["seed"], "elapsed_years": world["elapsed_years"], "view": view, "rotation": rotation,
        "width": public_view.GUEST_DEFAULT_WIDTH, "height": public_view.GUEST_DEFAULT_HEIGHT,
        "climate_availability": world["climate_availability"],
    }
    if entry["key"] != expected or store.world_generation() != generation:
        return None
    return world, entry["image_base64"]


async def _active(request: Request) -> Response | None:
    return await request.app.state.worker.forward(request, wake=False, activity=False)


def _passive(request: Request) -> bool:
    path = auth._route_path(request.scope)[1].rstrip("/")
    return request.method == "GET" and (path == "/worlds" or path.endswith("/run"))


async def _proxy(request: Request) -> Response:
    worker = request.app.state.worker
    return await worker.forward(request, activity=not _passive(request))


def _admin_records(root: checkpoint.CheckpointStore, *, allowed_ids: set[str] | None = None) -> dict:
    worlds = []
    for row in _records(root):
        if allowed_ids is not None and row["world_id"] not in allowed_ids:
            continue
        store = root.for_world(row["world_id"])
        status = store.load_status()
        summary = store.load_hosted_summary()
        if summary is not None:
            summary["replay_logs"] = []
        worlds.append({
            **row, "load_error": None, "summary": summary,
            "run": {"running": status.running, "step_years": status.step_years, "stepping": False, "error": None},
        })
    return {"worlds": worlds}


async def _public_records(request: Request) -> Response:
    worker = request.app.state.worker
    for _ in range(2):
        generation = worker.generation
        active = await _active(request)
        if active is not None:
            return active
        worlds = await asyncio.to_thread(_saved_public_records, _root())
        # A worker can unpublish and replace a world between the index and
        # summary reads, even if it has retired again by now (#1024).
        if worker.ready or generation != worker.generation:
            continue
        if worlds is None:
            return await _proxy(request)
        return JSONResponse({"worlds": worlds}, headers=_NO_STORE)
    raise HTTPException(503, "world list changed during startup; try again shortly")


def _saved_public_records(root: checkpoint.CheckpointStore) -> list[dict] | None:
    """Scan the full catalog off the event loop. Older checkpoints need a worker."""
    records = _records(root)
    worlds = []
    for row in records:
        store = root.for_world(row["world_id"])
        running = store.load_status().running
        if not public_view.is_publicly_visible(row["world_id"], row["is_public"], running):
            continue
        summary = _summary(store)
        if summary is None and store.has_world():
            # A checkpoint from an older version needs a one-time metadata upgrade.
            return None
        if summary is not None:
            worlds.append({
                **summary, "world_id": row["world_id"], "name": row["name"], "running": running,
                "is_default": row.get("is_default", False),
            })
    if not records and root.has_world():
        return None
    return worlds


async def _world_state(
    world_id: str, request: Request, after: str | None = None, guest_demo: bool = False,
    progress: int | None = None,
) -> Response:
    # Hold the long poll here, with only short worker reads. A read-only viewer
    # can stay open past the idle timeout without pinning the simulation.
    clock = asyncio.get_running_loop().time
    started = clock()
    deadline = started + public_view.GUEST_POLL_WAIT_S
    first = None
    previous = None
    state = None
    while True:
        worker = request.app.state.worker
        source = (worker.generation, worker.ready)
        # Only the worker writes these files. Reuse a sleeping response until
        # a worker starts or exits, even if it fails before becoming ready.
        if state is None or source[1] or source != previous:
            state = await _current_state(world_id, request, guest_demo)
        previous = source
        if state is None:
            return await _proxy(request)
        if first is None:
            first = state
        # A repeated poll with the same revision and progress should still
        # yield time to the step, even if the client immediately polls again.
        now = clock()
        # `progress` is the cursor of the viewer's last answer (#801): a phase change since then
        # answers at once, as in public_routes.public_world. A sleeping worker has no cursor, so it answers
        # once and the viewer drops its own, which ends the exchange rather than spinning.
        if (state["world"]["revision"] != after or state != first or now >= deadline
                or (progress is not None and state.get("progress_seq") != progress)
                or (state["step_progress"] is not None and now - started >= _STATE_POLL_INTERVAL)):
            return JSONResponse(state, headers=_NO_STORE)
        if await request.is_disconnected():
            return Response(status_code=204)
        await asyncio.sleep(_STATE_POLL_INTERVAL)


async def _live_world_state(world_id: str, request: Request) -> httpx.Response | None:
    if _WORLD_ID.fullmatch(world_id) is None:
        raise HTTPException(404, "no such public world")
    return await request.app.state.worker.read(
        f"/public/worlds/{world_id}/world", request,
        {
            "guest_demo": request.query_params.get("guest_demo", "false"),
            "following": "after" in request.query_params,
        },
    )


async def _current_state(world_id: str, request: Request, guest_demo: bool) -> dict | None:
    active = await _live_world_state(world_id, request)
    if active is not None:
        if active.status_code == 404:
            raise HTTPException(404, "no such public world")
        if not active.is_success:
            raise HTTPException(503, "public world state is unavailable")
        return {**active.json(), "snapshot_first": True}
    record, store = _public_record(world_id, include_running=True)
    world = _summary(store)
    if world is None:
        if store.has_world():
            return None
        raise HTTPException(404, "no such public world")
    return _state(record, world, request, guest_demo, running=store.load_status().running)


async def _preview(world_id: str, request: Request, revision: str, view: str, rotation: str) -> Response:
    record, store = _public_record(world_id)
    saved_view, saved_rotation = _presentation(record, _summary(store))
    try:
        matching_rotation = [float(value) for value in rotation.split(",")] == saved_rotation
    except ValueError:
        matching_rotation = False
    if view != saved_view or not matching_rotation:
        raise HTTPException(404, "no such public preview")
    snapshot = _snapshot(store, record, revision=revision)
    if snapshot is None:
        raise HTTPException(404, "no such public preview")
    try:
        png = base64.b64decode(snapshot[1], validate=True)
    except binascii.Error as exc:
        raise HTTPException(404, "no such public preview") from exc
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(404, "no such public preview")
    # Recheck visibility after reading the file. The same request must not
    # authorize a preview against an older index after an unpublish.
    active = await _live_world_state(world_id, request)
    if active is not None and not _matches_active_preview(active, revision, saved_view, saved_rotation):
        raise HTTPException(404, "no such public preview")
    current, current_store = _public_record(world_id)
    if _presentation(current, _summary(current_store)) != (saved_view, saved_rotation) or _summary(current_store) != snapshot[0]:
        raise HTTPException(404, "no such public preview")
    return Response(png, media_type="image/png", headers=_NO_STORE)


def _matches_active_preview(response: httpx.Response, revision: str, view: str, rotation: list[float]) -> bool:
    if not response.is_success:
        return False
    state = response.json()
    return ((state.get("world") or {}).get("revision"), state["view"], state["rotation"]) == (revision, view, rotation)


async def _warm_world(world_id: str, request: Request) -> Response:
    _, store = _public_record(world_id)
    if not store.has_world():
        raise HTTPException(404, "no such public world")
    now = asyncio.get_running_loop().time()
    # Apply the cooldown across worlds so rotating IDs cannot keep the worker
    # resident. Admin and step requests do not go through this hint.
    if request.app.state.warm_task is None and now >= request.app.state.public_warm_after:
        request.app.state.warm_task = asyncio.create_task(_warm(request.app, world_id))
    return Response(status_code=202)


async def _step(world_id: str, request: Request, guest_demo: bool = False) -> Response:
    worker = request.app.state.worker
    if not worker.running:
        record, store = _public_record(world_id, include_running=True)
        if not store.has_world():
            raise HTTPException(404, "no such public world")
        # Exhausted and stale requests can be answered from committed metadata.
        # Bound the body this process inspects. Request.stream() can forward
        # the cached body to the worker if an actual step is needed.
        world = _summary(store)
        size = request.headers.get("content-length", "")
        if world is not None and size.isdigit() and len(size) <= 4 and int(size) <= 1024:
            body = await request.body()
            try:
                payload = public_view.PublicStepRequest.model_validate_json(body)
            except ValueError:
                return await _proxy(request)
            if worker.running:
                return await _proxy(request)
            remaining = public_view.steps_remaining(request, auth.load_config(request), guest_demo)
            if payload.revision != world["revision"]:
                return JSONResponse({
                    "world": world, "computed": False, "steps_remaining": remaining,
                    "view": _presentation(record, world)[0],
                })
            if remaining == 0:
                raise HTTPException(429, "step allowance used up")
    return await _proxy(request)


async def _render(
    world_id: str, request: Request, view: str = "elevation", width: int = 1100, height: int = 611,
) -> Response:
    if view not in public_view.GUEST_VIEWS:
        raise HTTPException(400, "unknown public view")
    limit = public_view.GUEST_MAX_RENDER_PX
    if not (1 <= width <= limit and 1 <= height <= limit):
        raise HTTPException(400, f"width/height must be in [1, {limit}]")
    if not request.app.state.worker.running:
        record, store = _public_record(world_id, include_running=True)
        if not store.has_world():
            raise HTTPException(404, "no such public world")
        if (width, height) == (public_view.GUEST_DEFAULT_WIDTH, public_view.GUEST_DEFAULT_HEIGHT):
            snapshot = _snapshot(store, record)
            if snapshot is not None:
                world, image = snapshot
                return JSONResponse({**world, "image_base64": image}, headers=_NO_STORE)
    return await _proxy(request)


# Lesson requests allowed per client in a window. A student dragging the slider asks for a few
# maps a second at most, and every map is cached after its first render.
_LESSON_REQUESTS = 60
_LESSON_WINDOW_S = 10.0


def _client_key(request: Request) -> str:
    """Who a request counts against: the address the platform's proxy appended last to
    `X-Forwarded-For` (a client can only add to the left of it), else the socket's peer."""
    forwarded = request.headers.get("x-forwarded-for", "")
    last = forwarded.rsplit(",", 1)[-1].strip()
    return last or (request.client.host if request.client else "unknown")


async def _lesson_sea_level(request: Request, level: float = 0.0) -> Response:
    """A lesson map (#1229). Validated and rate-limited here, so a bad or excessive request never
    wakes the simulation; every valid one is the worker's to render and cache."""
    return await _lesson(request, level, request.app.state.lesson_limiter, _client_key(request))


async def _classroom_sea_level(
    request: Request, level: float = 0.0, found: tuple = Depends(class_routes.require_class_session),
) -> Response:
    """The same lesson for a student who has joined a class (#1236). It is limited per device
    session, not per address: a whole class behind one school connection shares an address."""
    return await _lesson(request, level, request.app.state.classroom_limiter, found[0].id)


async def _lesson(request: Request, level: float, limiter: lesson_limits.RateLimiter, key: str) -> Response:
    try:
        lesson_params.snap_sea_level(level)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not limiter.allow(key):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_floating_crust(request: Request) -> Response:
    """The solver stays on the worker. There are no student inputs to validate (#1410)."""
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_river(request: Request, change: float = 0.0) -> Response:
    """A river lesson run (#1217), validated and limited like the sea-level map."""
    try:
        lesson_params.snap_river_change(change)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_glacier(request: Request, temp: float = 0.0) -> Response:
    """A glacier lesson run (#1248), validated and limited like the river lesson."""
    try:
        lesson_params.snap_glacier_temp(temp)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_rain_shadow(request: Request, wind_from: float = 180.0) -> Response:
    """A rain-shadow lesson answer (#1221), validated and limited like the river route."""
    try:
        lesson_params.snap_rain_wind(wind_from)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_watershed(request: Request) -> Response:
    """The watershed lesson land payload (#1223), limited like the other lesson routes."""
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_watershed_basin(request: Request, east: float, north: float) -> Response:
    """One watershed Explore lookup (#1223), validated without waking the worker on bad input."""
    try:
        lesson_params.snap_watershed_point(east, north)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_water(request: Request, sunlight: float = 0.0, planet: str = lesson_params.WATER_PLANET_DEFAULT) -> Response:
    """The water lesson's prepared answer (#1220), served here from the committed dataset: no simulation, so it never
    wakes the worker. Validated and limited like the other lesson routes, before the dataset is read."""
    try:
        stop = lesson_params.snap_water_sunlight(sunlight)
        lesson_params.check_water_planet(planet)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    try:
        answer = lesson_water.shared(planet).response(stop)
    except lesson_water.WaterDataUnavailable as exc:
        raise HTTPException(503, lesson_water.UNAVAILABLE_MESSAGE) from exc
    return JSONResponse(answer, headers=lesson_water.CACHE_HEADERS)


async def _lesson_water_map(request: Request, planet: str = lesson_params.WATER_PLANET_DEFAULT) -> Response:
    """The water lesson's prepared map (#1220), served from the same dataset with the same checks and limiter as the
    numbers: the planet is validated and the request counted before the file is read."""
    try:
        lesson_params.check_water_planet(planet)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    try:
        answer = lesson_water.shared(planet).map_response()
    except lesson_water.WaterDataUnavailable as exc:
        raise HTTPException(503, lesson_water.UNAVAILABLE_MESSAGE) from exc
    return JSONResponse(answer, headers=lesson_water.CACHE_HEADERS)


async def _lesson_ice_sea(request: Request) -> Response:
    return lesson_ice_sea_route.answer(request, request.app.state.lesson_limiter, _client_key(request))


async def _lesson_melting(request: Request) -> Response:
    """The melting lesson's prepared planet (#1219), served here from the committed dataset so it never wakes the
    worker. The request is counted before the file is read."""
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    try:
        answer = lesson_melting.shared()
    except lesson_melting.MeltingDataUnavailable as exc:
        raise HTTPException(503, lesson_melting.UNAVAILABLE_MESSAGE) from exc
    return JSONResponse(answer, headers=lesson_melting.CACHE_HEADERS)


async def _lesson_rain_sandbox(request: Request, terrain: str, wind_from: float = 270.0) -> Response:
    """A drawn-range rain answer (#1221). The terrain is checked here, so a malformed or oversized request never wakes the
    simulation; it is counted against the same per-client allowance as every other lesson request."""
    try:
        lesson_params.parse_sandbox_terrain(terrain)
        lesson_params.snap_sandbox_wind(wind_from)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _lesson_glacier_custom(request: Request) -> Response:
    """A custom-profile glacier lesson run (#1249), validated and rate-limited."""
    try:
        payload = await request.json()
    except Exception as exc:
        raise HTTPException(400, "invalid JSON body") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("bed_m"), list):
        raise HTTPException(400, "bed_m list is required")
    try:
        lesson_params.clamp_glacier_bed([float(v) for v in payload["bed_m"]])
        lesson_params.snap_glacier_temp(float(payload.get("temp_offset_c", 0.0)))
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, str(exc)) from exc
    if not request.app.state.lesson_limiter.allow(_client_key(request)):
        raise HTTPException(429, "too many lesson requests; wait a moment")
    return await _proxy(request)


async def _overlay(
    world_id: str, request: Request, layer: str = "",
    width: int = public_view.GUEST_DEFAULT_WIDTH, height: int = public_view.GUEST_DEFAULT_HEIGHT,
) -> Response:
    """A /view overlay layer (#1132). Validated here so a bad request never wakes the
    simulation; every valid one is the worker's to render and cache. Overlays start off on
    /view, so this never sits on the snapshot-first paint path `_render` serves."""
    if layer not in public_view.GUEST_OVERLAY_LAYERS:
        raise HTTPException(400, "unknown overlay layer")
    limit = public_view.GUEST_MAX_RENDER_PX
    if not (1 <= width <= limit and 1 <= height <= limit):
        raise HTTPException(400, f"width/height must be in [1, {limit}]")
    _, store = _public_record(world_id, include_running=True)
    # A running worker is the authority: its checkpointed summary can lag a change it just made.
    availability = None if request.app.state.worker.running else (_summary(store) or {}).get("climate_availability")
    # A sleeping world's saved summary already says it has no climate: refuse without waking it.
    if layer in climate_status.CLIMATE_OVERLAY_LAYERS and availability is not None and availability != "available":
        return JSONResponse({"detail": climate_status.unavailable_detail(availability)}, status_code=409, headers=_NO_STORE)
    return await _proxy(request)


def _filter_worlds_for_actor(worlds: list[dict], actor: auth.Actor) -> list[dict]:
    if actor.is_admin:
        return worlds
    owned = set(users.shared_store().user_worlds(actor.user_id)) if actor.user_id is not None else set()
    return [row for row in worlds if row.get("world_id") in owned]


async def _admin_list(request: Request) -> Response:
    worker = request.app.state.worker
    for _ in range(2):
        generation = worker.generation
        response = await _owner_catalog(request, generation)
        if response is not None:
            return response
    raise HTTPException(503, "world list changed during startup; try again shortly")


async def _owner_catalog(request: Request, generation: int) -> Response | None:
    actor = auth.current_actor()
    if actor.is_admin:
        active = await _active(request)
        if active is not None:
            return active
        allowed_ids: set[str] | None = None
    else:
        resp = await request.app.state.worker.read("/worlds", request)
        if resp is not None:
            if resp.status_code != 200:
                return Response(
                    content=resp.content,
                    status_code=resp.status_code,
                    media_type=resp.headers.get("content-type"),
                )
            data = resp.json()
            data["worlds"] = _filter_worlds_for_actor(data.get("worlds", []), actor)
            return JSONResponse(data, headers=_NO_STORE)
        allowed_ids = set(users.shared_store().user_worlds(actor.user_id)) if actor.user_id is not None else set()
    root = _root()
    payload = await asyncio.to_thread(_admin_records, root, allowed_ids=allowed_ids)
    worker = request.app.state.worker
    if worker.ready or worker.generation != generation:
        return None
    if any(
        row["summary"] is None and row["load_error"] is None and root.for_world(row["world_id"]).has_world()
        for row in payload["worlds"]
    ) or (actor.is_admin and not payload["worlds"] and root.has_world()):
        return await _proxy(request)
    return JSONResponse(payload, headers=_NO_STORE)


def _require_owned_world_id(request: Request) -> str:
    world_id = request.path_params["world_id"]
    if _WORLD_ID.fullmatch(world_id) is None:
        raise HTTPException(404, "unknown world")
    actor = auth.current_actor()
    if not actor.is_admin and users.shared_store().world_owner(world_id) != actor.user_id:
        raise HTTPException(404, "unknown world")
    return world_id


async def _admin_run(request: Request) -> Response:
    world_id = _require_owned_world_id(request)
    # An active run already vetoes sleep. Preserve its existing event-driven
    # poll and use a disk response once the worker is gone.
    active = await _active(request)
    if active is not None:
        return active
    world = next(iter(_admin_records(_root(), allowed_ids={world_id})["worlds"]), None)
    if world is None:
        raise HTTPException(404, "unknown world")
    status = world["run"]
    saved = world["summary"]
    if saved is None and world["load_error"] is None and _root().for_world(world_id).has_world():
        return await _proxy(request)
    if status["running"]:
        return await _proxy(request)
    return JSONResponse({
        **status, "run_version": 0, "phase": None,
        "world": None if saved is None else _viewer_summary(saved),
    }, headers=_NO_STORE)


async def _save_world(request: Request) -> Response:
    _require_owned_world_id(request)
    return await _proxy(request)


def _health() -> dict:
    root = _root()
    try:
        root.check_writable()
    except OSError as exc:
        raise HTTPException(503, "the checkpoint volume is not writable") from exc
    return {"status": "ok"}


def _statusz(request: Request) -> JSONResponse:
    """Memory of the container, this process and the worker (#1229). Reads only: it never starts
    the worker, so measuring a sleeping service leaves it asleep."""
    return JSONResponse(memory_probe.snapshot(request.app.state.worker), headers=_NO_STORE)


def _require_admin(request: Request) -> None:
    if not auth.is_admin(request, auth.load_config(request)):
        raise HTTPException(401, "Login required")


def create_app(dist: str | None = None) -> FastAPI:
    app = FastAPI(title="Mantle-Bloom", lifespan=_lifespan, openapi_url=None)
    # Sign-in runs in this process (#929): open its user store now, so an unusable
    # MANTLE_BLOOM_USER_DB_PATH stops startup instead of failing someone's first sign-in.
    users.shared_store()
    app.add_middleware(auth.AuthMiddleware, allow_local=False)

    @app.exception_handler(checkpoint.MetadataUnavailable)
    async def unavailable_metadata(request: Request, exc: checkpoint.MetadataUnavailable):
        _logger.warning("hosted: failed to read %s: %s", request.url.path, exc)
        return JSONResponse({"detail": "service temporarily unavailable"}, status_code=503)

    # Bodies are capped here as well as in the worker (#920): a declared oversize is refused
    # before it reaches the worker, and a chunked one stops streaming to it at the cap.
    body_limit.install(app)
    # After the auth guard, so it wraps it: a 401 or the /view redirect carries the headers too.
    security_headers.install(app)
    app.include_router(auth.router)
    app.include_router(billing.router)
    app.include_router(class_routes.create_router(email_limits=class_email.EmailLimits()))
    app.add_api_route("/healthz", _health)
    # The schema describes the admin API and waking the worker to build it costs memory, so
    # the schema and its viewers are owner-only (#555 follow-up). Guarded here, not in
    # auth.gate: the worker answers its own /openapi.json to this process without a cookie.
    owner_only = [Depends(_require_admin)]
    app.add_api_route("/openapi.json", _openapi, include_in_schema=False, dependencies=owner_only)
    app.add_api_route("/docs", _swagger, include_in_schema=False, dependencies=owner_only)
    app.add_api_route("/docs/oauth2-redirect", get_swagger_ui_oauth2_redirect_html, include_in_schema=False,
                      dependencies=owner_only)
    app.add_api_route("/redoc", _redoc, include_in_schema=False, dependencies=owner_only)
    app.add_api_route("/statusz", _statusz, include_in_schema=False, dependencies=owner_only)
    app.add_api_route("/demo", _demo)
    app.add_api_route("/public/worlds", _public_records)
    app.add_api_route(_WORLD_PATH + "/world", _world_state)
    app.add_api_route(_WORLD_PATH + "/render", _render)
    app.add_api_route(_WORLD_PATH + "/overlay", _overlay)
    app.add_api_route(_WORLD_PATH + "/preview.png", _preview)
    app.add_api_route(_WORLD_PATH + "/warm", _warm_world, methods=["POST"])
    app.add_api_route(_WORLD_PATH + "/step", _step, methods=["POST"])
    app.add_api_route("/public/lessons/sea-level", _lesson_sea_level)
    app.add_api_route("/public/lessons/river", _lesson_river)
    app.add_api_route("/public/lessons/glacier", _lesson_glacier)
    app.add_api_route("/public/lessons/floating-crust", _lesson_floating_crust)
    app.add_api_route("/public/lessons/water", _lesson_water)
    app.add_api_route("/public/lessons/water/map", _lesson_water_map)
    app.add_api_route(lesson_ice_sea_route.PATH, _lesson_ice_sea)
    app.add_api_route("/public/lessons/melting", _lesson_melting)
    app.add_api_route("/public/lessons/rain-shadow", _lesson_rain_shadow)
    app.add_api_route("/public/lessons/rain-shadow/sandbox", _lesson_rain_sandbox)
    app.add_api_route("/public/lessons/watershed", _lesson_watershed)
    app.add_api_route("/public/lessons/watershed/basin", _lesson_watershed_basin)
    app.add_api_route("/public/lessons/glacier/custom", _lesson_glacier_custom, methods=["POST"])
    app.add_api_route("/classroom/lessons/sea-level", _classroom_sea_level)
    app.add_api_route("/worlds", _admin_list)
    app.add_api_route("/_worker/{path:path}", _private_route, include_in_schema=False)
    app.routes.append(Route("/worlds/{world_id}/run", _admin_run, methods=["GET"]))
    app.routes.append(Route("/worlds/{world_id}/save", _save_world, methods=["GET", "HEAD"]))
    for path in ("/worlds", "/worlds/{path:path}", "/debug/{path:path}"):
        app.routes.append(Route(path, _proxy, methods=["GET", "POST", "PATCH", "DELETE", "PUT", "OPTIONS"]))
    if dist:
        mount_frontend(app, dist)
    return app


async def _openapi(request: Request) -> dict:
    app = request.app
    async with app.state.openapi_lock:
        if app.state.openapi is None:
            try:
                worker_schema = await app.state.worker.openapi()
            except (OSError, WorkerUnavailable, httpx.HTTPError) as exc:
                raise HTTPException(503, "the API schema is temporarily unavailable") from exc
            # The simulator owns admin operations and their request/response
            # models. Add only public operations implemented by this process.
            public_schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
            for path, operations in public_schema["paths"].items():
                worker_schema["paths"].setdefault(path, operations)
            schemas = worker_schema.setdefault("components", {}).setdefault("schemas", {})
            for name, schema in public_schema.get("components", {}).get("schemas", {}).items():
                schemas.setdefault(name, schema)
            app.state.openapi = worker_schema
    return app.state.openapi


def _swagger(request: Request) -> Response:
    root = request.scope.get("root_path", "")
    return get_swagger_ui_html(
        openapi_url=f"{root}/openapi.json", title="Mantle-Bloom API",
        oauth2_redirect_url=f"{root}/docs/oauth2-redirect",
    )


def _redoc(request: Request) -> Response:
    return get_redoc_html(openapi_url=f'{request.scope.get("root_path", "")}/openapi.json', title="Mantle-Bloom API")


def _demo() -> RedirectResponse:
    return RedirectResponse("/login?demo=true", status_code=302)


def _private_route(path: str) -> None:
    raise HTTPException(404, "not found")


app = create_app(os.environ.get("MANTLE_BLOOM_FRONTEND_DIST"))
