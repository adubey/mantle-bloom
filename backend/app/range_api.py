"""Routes for the mountain-range view (`/range`, range_model.py).

One range per process, held in memory. The routes are owner-only (auth.py): a step at full
resolution is seconds of CPU and the grid is hundreds of megabytes.
"""

from __future__ import annotations

import json
import struct
import threading
from typing import Literal

from . import compute_threads

import numpy as np
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from . import range_bloom, range_model
from ._generated_constants import (
    RANGE_DISCHARGE_CODES_PER_DECADE as DISCHARGE_CODES_PER_DECADE,
    RANGE_ELEVATION_OFFSET_M as ELEVATION_OFFSET_M,
    RANGE_ELEVATION_STEP_M as ELEVATION_STEP_M,
)

router = APIRouter(prefix="/range/api", tags=["mountain range"])
_lock = threading.Lock()
_range: range_model.MountainRange | None = None
_bloom_preview: range_bloom.BloomPreview | None = None

FRAME_MAGIC = b"MBR2"


class Controls(BaseModel):
    convergence_mm_per_yr: float = Field(20.0, ge=0, le=80)
    wind_from_deg: float = Field(200.0, ge=0, le=360)
    rainfall_m_per_yr: float = Field(1.0, ge=0.05, le=4)
    temperature_offset_c: float = Field(0.0, ge=-15, le=10)
    latitude_deg: float = Field(32.0, ge=0, le=70)
    surface_gravity_m_s2: float = Field(9.81, ge=1.962, le=29.43)


class NewRange(BaseModel):
    resolution_m: int = Field(500, description="Grid spacing: 500, 1000 or 2000 m.")
    seed: int = Field(1, ge=0, le=2**31 - 1)
    controls: Controls = Controls()


class Step(BaseModel):
    steps: int = Field(1, ge=1, le=20)
    step_years: float = Field(20_000.0, ge=5000, le=50_000)
    controls: Controls | None = None


class Lower(BaseModel):
    """One dab of the elevation-lowering brush, in map kilometres."""

    east_km: float = Field(ge=0, le=1000)
    north_km: float = Field(ge=0, le=1000)
    radius_km: float = Field(10.0, gt=0, le=100)
    depth_m: float = Field(100.0, gt=0, le=2000)


class Brush(BaseModel):
    """One dab of the drawing brush, in map kilometres."""

    mode: Literal["lower", "raise", "blend"]
    east_km: float = Field(ge=0, le=1000)
    north_km: float = Field(ge=0, le=1000)
    radius_km: float = Field(10.0, gt=0, le=100)
    strength_m: float = Field(100.0, gt=0, le=2000)


class SutureStroke(BaseModel):
    """A point or segment of a user-drawn plate suture, in map kilometres."""

    east_km: float = Field(ge=0, le=1000)
    north_km: float = Field(ge=0, le=1000)
    prev_east_km: float | None = Field(default=None, ge=0, le=1000)
    prev_north_km: float | None = Field(default=None, ge=0, le=1000)


class BloomSeed(BaseModel):
    """Select a 1,000 x 1,000 km patch on the loaded `.bloom` world."""

    lat_deg: float = Field(ge=-90, le=90)
    lon_deg: float = Field(ge=-180, le=180)
    resolution_m: int = Field(1000, description="Grid spacing: 500, 1000 or 2000 m.")


class CustomTerrain(BaseModel):
    """Load an arbitrary 2D square elevation grid (metres) directly into /range mode."""

    elevation_m: list[list[float]]
    controls: Controls = Controls()


def _current() -> range_model.MountainRange:
    if _range is None:
        raise HTTPException(404, "no mountain range yet")
    return _range


def _describe(model: range_model.MountainRange) -> dict:
    suture = model.collision.suture_y / 1000.0
    return {
        **model.stats(),
        "controls": vars(model.controls),
        "suture_km": [round(float(v), 2) for v in suture],
        # The thrust that builds the foothills, in the same coordinates as the suture.
        "faults_km": {"frontal_thrust": [round(float(v), 2) for v in model.collision.front_y() / 1000.0]},
    }


@compute_threads.bounded
def encode_frame(model: range_model.MountainRange) -> bytes:
    """Header `MBR2, n, coarse_n, state_bytes` (little-endian uint32), the state as JSON
    (space-padded to a multiple of 4), then row-major arrays, south row first: uint16
    elevation, uint16 ice (decimetres), uint16 precipitation (mm/yr, coarse grid), uint8
    log-discharge, uint8 flow direction, uint8 lake depth (m).

    The state travels with the grids so a page can't pair one range's terrain with another's."""
    def u16(values: np.ndarray) -> bytes:
        return np.clip(np.rint(values), 0, 65535).astype("<u2").tobytes()

    def u8(values: np.ndarray) -> bytes:
        return np.clip(np.rint(values), 0, 255).astype(np.uint8).tobytes()

    state = json.dumps(_describe(model)).encode()
    state += b" " * (-len(state) % 4)
    return b"".join((
        FRAME_MAGIC,
        struct.pack("<III", model.n, model.precip.shape[0], len(state)),
        state,
        u16((model.z - ELEVATION_OFFSET_M) / ELEVATION_STEP_M),
        u16(model.ice * 10.0),
        u16(model.precip * 1000.0),
        u8(np.log10(1.0 + model.discharge) * DISCHARGE_CODES_PER_DECADE),
        model.flow_dir.tobytes(),
        u8(model.lake),
    ))


@router.post("/new")
def new_range(request: NewRange) -> dict:
    global _range
    if request.resolution_m not in (500, 1000, 2000):
        raise HTTPException(422, "resolution_m must be 500, 1000 or 2000")
    if not range_model.available():
        raise HTTPException(503, "the Rust extension is not built (run ./bin/setup.sh)")
    with _lock:
        _range = None  # release the old grid before allocating the new one
        _range = range_model.MountainRange(
            n=int(range_model.SIZE_M // request.resolution_m),
            seed=request.seed,
            controls=range_model.RangeControls(**request.controls.model_dump()),
        )
        return _describe(_range)


@router.get("/state")
def state() -> dict:
    with _lock:
        return _describe(_current())


@router.post("/step")
def step(request: Step) -> dict:
    with _lock:
        model = _current()
        if request.controls is not None:
            model.set_controls(**request.controls.model_dump())
        for _ in range(request.steps):
            model.step(request.step_years)
        return _describe(model)


@router.post("/lower")
def lower(request: Lower) -> dict:
    with _lock:
        model = _current()
        model.lower_terrain(request.east_km, request.north_km, request.radius_km, request.depth_m)
        return _describe(model)


@router.post("/brush")
def brush(request: Brush) -> dict:
    with _lock:
        model = _current()
        if request.mode == "lower":
            model.lower_terrain(request.east_km, request.north_km, request.radius_km, request.strength_m)
        elif request.mode == "raise":
            model.raise_terrain(request.east_km, request.north_km, request.radius_km, request.strength_m)
        else:
            model.blend_terrain(request.east_km, request.north_km, request.radius_km, request.strength_m)
        return _describe(model)


@router.post("/suture")
def suture(request: SutureStroke) -> dict:
    with _lock:
        model = _current()
        model.set_suture(request.east_km, request.north_km, request.prev_east_km, request.prev_north_km)
        return _describe(model)


@router.get("/frame")
def frame() -> Response:
    with _lock:
        return Response(encode_frame(_current()), media_type="application/octet-stream")


@router.get("/save")
def save_range() -> Response:
    """Download the current /range terrain and state as a pickle-free NPZ archive."""
    with _lock:
        payload = _current().to_npz_bytes()
    return Response(
        payload,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="range.mbrange.npz"'},
    )


@router.post("/load")
async def load_range(request: Request) -> dict:
    """Load a /range archive saved by `/range/api/save`."""
    global _range
    if not range_model.available():
        raise HTTPException(503, "the Rust extension is not built (run ./bin/setup.sh)")
    data = await request.body()
    if not data:
        raise HTTPException(400, "empty archive body")
    try:
        model = range_model.load_range_npz(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with _lock:
        _range = model
        return _describe(_range)


@router.post("/custom")
def custom_terrain(request: CustomTerrain) -> dict:
    """Replace the current /range terrain with an arbitrary 2D square elevation grid."""
    global _range
    if not range_model.available():
        raise HTTPException(503, "the Rust extension is not built (run ./bin/setup.sh)")
    try:
        model = range_model.range_from_elevation(
            np.asarray(request.elevation_m, dtype=np.float64),
            controls=range_model.RangeControls(**request.controls.model_dump()),
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with _lock:
        _range = model
        return _describe(_range)


def _current_bloom() -> range_bloom.BloomPreview:
    if _bloom_preview is None:
        raise HTTPException(404, "no .bloom save loaded")
    return _bloom_preview


@router.post("/bloom/load")
async def load_bloom(request: Request) -> dict:
    """Load a v5 `.bloom` save, detect colliding plates, and prepare its map preview."""
    global _bloom_preview
    data = await request.body()
    try:
        preview = range_bloom.load_bloom_preview(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    with _lock:
        _bloom_preview = preview
        return range_bloom.describe_preview(preview)


@router.get("/bloom/state")
def bloom_state() -> dict:
    with _lock:
        return range_bloom.describe_preview(_current_bloom())


@router.get("/bloom/map")
def bloom_map() -> Response:
    with _lock:
        return Response(_current_bloom().map_png, media_type="image/png")


@router.post("/bloom/seed")
def bloom_seed(request: BloomSeed) -> dict:
    """Seed the active `/range` grid from a 1,000 x 1,000 km patch of the loaded `.bloom` save."""
    global _range
    if request.resolution_m not in (500, 1000, 2000):
        raise HTTPException(422, "resolution_m must be 500, 1000 or 2000")
    if not range_model.available():
        raise HTTPException(503, "the Rust extension is not built (run ./bin/setup.sh)")
    with _lock:
        preview = _current_bloom()
        model = range_bloom.seed_range_from_patch(
            preview, request.lat_deg, request.lon_deg, request.resolution_m,
        )
        _range = None
        _range = model
        return _describe(_range)
