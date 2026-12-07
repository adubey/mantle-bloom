"""FastAPI routes -- several worlds in one process, each addressed by an
explicit world ID (see docs/architecture.md, #563)."""

from __future__ import annotations

import asyncio
import base64
import concurrent.futures
import contextlib
import json
import logging
import struct
import os
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, Field
from scipy.spatial import cKDTree

from . import (
    animation_job,
    auth,
    billing,
    body_limit,
    checkpoint,
    client_animation,
    continent_layout,
    cross_section as cross_section_view,
    debug_worlds,
    faults,
    geodesic,
    geometry,
    globe_mesh,
    healpix_grid,
    lithosphere_plate,
    mantle,
    map_layer_data,
    map_overlays,
    npz_save,
    painted_world,
    persistence,
    plates,
    projections,
    public_view,
    range_api,
    render_image,
    replay_log,
    rift_damage,
    security_headers,
    run_control,
    stats,
    synthetic_relief,
    torque,
    trace,
    users,
    world_names,
    worldsketch,
)
from .frontend_files import mount_frontend
from .world_registry import UnknownWorldError, WorldLimitReached, WorldRegistry, WorldSession
from .hydroclimate import climate, coastline, eustasy, hydrology, lakes, stranded_basins
from .elevation_lines import NODE_DENSITY_CHOICES
from .world import (
    DEFAULT_MANTLE_CENTERS,
    TUNING_MULTIPLIER_FIELDS,
    World,
    generate_world_progress,
    step_world_progress,
)

# A generous ceiling on requested image dimensions -- width/height come straight from the
# client's query string, and PIL will happily try to allocate whatever it's told, so an
# unbounded value here would let a malformed or malicious request force a huge allocation.
MAX_RENDER_DIMENSION_PX = 4000
# The largest world file /worlds/{world_id}/load accepts, in bytes -- a default-detail world
# pickles to tens of MB, so this is an order of magnitude of headroom, not a tight fit.
# Enforced while the body is still streaming in (see _spool_upload_to_tempfile): a hosted
# container with a few hundred MB of free RAM must refuse a huge upload before buffering it,
# not after unpickling has already doubled it.
MAX_LOAD_WORLD_BYTES = 512 * 1024 * 1024
# Generation controls have ample headroom over the UI's choices while preventing a
# request from multiplying the work and allocations without bound (#925).
MAX_GENERATE_PLATES = 64
MAX_GENERATE_MANTLE_CENTERS = 64
# Each animation frame costs a full step_world + render, so this bounds worst-case request
# time for POST /worlds/{world_id}/animate the same way MAX_RENDER_DIMENSION_PX bounds /worlds/{world_id}/render's
# own worst case. Also doubles as the safety ceiling for "keep going until Stop is pressed"
# (see _animation_stop_event below) -- that mode is meant to be ended by the user, not by
# this cap, but the cap still applies underneath so a forgotten run can't loop forever.
MAX_ANIMATION_FRAMES = 480
# Ceilings on one step's years for /worlds/{world_id}/step, /worlds/{world_id}/animate and /worlds/{world_id}/run
# (#557): the UI's largest "Years per step" choice is 10 Myr and debug replays
# step 10 Myr at a time, so 100 Myr leaves 10x headroom while stopping a single
# request from asking for an unbounded advance. Positivity/finiteness reuse
# checkpoint.valid_step_years, the same rule /worlds/{world_id}/run already applies.
MAX_STEP_YEARS = 100_000_000.0
# The animation dialog offers steps-per-frame 1/10/100, so this matches the largest
# offered choice exactly: a single frame can hold the session lock for at most 100
# real steps (down from 1000) -- and the whole run to the dialog's own maximum of
# 479 x 100 = 47,900 steps (down from 479,000). Any lower total would reject
# combinations the dialog itself offers, so the per-frame bound plus the per-frame
# lock release carry the fairness guarantee instead of a separate total.
MAX_STEPS_PER_FRAME = 100
_hosted_worker = os.environ.get("MANTLE_BLOOM_HOSTED_WORKER") == "1"
_public_render_slots = threading.BoundedSemaphore(public_view.GUEST_MAX_WAITERS)
_owner_step_waiters = threading.BoundedSemaphore(public_view.GUEST_MAX_WAITERS)

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    _restore_checkpoint()
    yield
    for session in _registry.list():
        session.animation_stop_event.set()
        if (job := session.get_animation_job()) is not None:
            job.request_stop()
        if session.runner is not None:
            session.runner.close()
        # The writer is a daemon thread: give a record of the last rare event time to land.
        if session.replay_log is not None and not session.replay_log.flush(timeout_s=REPLAY_LOG_SHUTDOWN_FLUSH_S):
            _logger.warning("replay log: shutting down with records still unwritten")


app = FastAPI(title="Mantle-Bloom", lifespan=_lifespan)

# FRONTEND_PORT lets bin/restart.sh --frontend-port point CORS at a non-default frontend
# port; 5174 stays allowed alongside it since that's Vite dev's own fallback when its primary
# port is taken.
_frontend_port = os.environ.get("FRONTEND_PORT", "5173")
_frontend_origins = frozenset({f"http://localhost:{_frontend_port}", "http://localhost:5174"})
# Added before CORSMiddleware so CORS stays outermost and its headers reach the auth guard's
# 401/403 refusals too (#372). The Vite dev origin counts as same-site for the CSRF check.
app.add_middleware(auth.AuthMiddleware, extra_origins=_frontend_origins)
app.include_router(auth.router)
app.include_router(billing.router)
app.include_router(range_api.router)


@app.get("/demo/", include_in_schema=False)
@app.get("/demo", include_in_schema=False)
def demo_login_page() -> RedirectResponse:
    """Show the login page in a local demo, even though local use skips authentication."""
    return RedirectResponse("/login?demo=true", status_code=302)


# Body-size cap (#920, body_limit.py). Before CORSMiddleware so CORS wraps it and the dev
# frontend can read a 413 instead of an opaque network error.
body_limit.install(app)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_frontend_origins),
    allow_methods=["*"],
    allow_headers=["*"],
)
# Last, so it is outermost: auth, body-size and CORS refusals carry the security headers too (#555 F5).
security_headers.install(app)

_logger = logging.getLogger(__name__)


# Every world in this process (#563). See world_registry.py.
_registry = WorldRegistry(max_worlds=checkpoint.max_worlds())

# The user/entitlement store (#620): SQLite at MANTLE_BLOOM_USER_DB_PATH, in-memory
# when unset. Nothing gates on tiers yet (items 2-4); the store just exists for them.
# Opened here, at import, so an unusable path stops startup; sign-in shares it (#929).
_user_store = users.shared_store()

# FastAPI runs sync `def` routes in a thread pool, so two requests can otherwise race on the
# same World's mutable numpy arrays. Each WorldSession's own lock protects that world's
# mutable state: replacement, mutation and stable reads. The /worlds/{id}/plates inspector
# holds it because overlap masks and per-node fields must come from one stable topology.
# The other read-mostly inspector routes (rivers, lakes, *_at) only snapshot the session's
# world reference.
#
# There is no process-wide compute gate (#1043): Numba is gone, so compute on different
# worlds may proceed concurrently, each under its own session lock. Long-running writes
# where an overlap on the *same* world is a genuine conflict (step, animate) still reject
# with a 503 rather than blocking (session.begin_operation); quick read-side holders just
# wait their brief window out.
_rust_render_semaphore_lock = threading.Lock()
_rust_render_semaphore: threading.Semaphore | None = None


def _rust_render_permit() -> threading.Semaphore:
    """Bound concurrent Rust renders in `/render` (#1039). Held only around the
    render itself, never across a blocking session-lock acquire: on a 1-permit
    host, a render queued behind a stepping world would otherwise stall renders
    of every other, idle world (#1043 review)."""
    global _rust_render_semaphore
    if _rust_render_semaphore is None:
        with _rust_render_semaphore_lock:
            if _rust_render_semaphore is None:
                from . import _render_rust

                _rust_render_semaphore = threading.Semaphore(max(_render_rust.render_pool_threads(), 1))
    return _rust_render_semaphore


class SketchRequest(BaseModel):
    # A PNG (see worldsketch.py's module docstring for the ink convention: near-black strokes
    # = coastline, blue-ish = rivers, brown/orange-ish = mountains, everything else unmarked),
    # base64-encoded so it rides along in the same JSON body as the rest of GenerateRequest --
    # produced either by the "Draw a map" in-app tool or a "Load an image" file picker.
    image_base64: str


class PaintPlateMotion(BaseModel):
    # A drawn plate's requested velocity at one point on it (painted_world.PlateMotion).
    lat_deg: float
    lon_deg: float
    east_cm_per_yr: float
    north_cm_per_yr: float


class PaintPlate(BaseModel):
    # One of painted_world.PLATE_CRUST_TYPES: whether the plate's water near land is
    # continental shelf.
    crust: str = "auto"
    motion: PaintPlateMotion | None = None


class PaintPlatesRequest(BaseModel):
    # The plate label map (painted_world.parse_plate_image): a PAINT_GRID_W x PAINT_GRID_H
    # PNG whose red channel is each pixel's index into `plates`, base64-encoded.
    image_base64: str
    plates: list[PaintPlate]


class PaintRequest(BaseModel):
    # A painted map (see painted_world.py): blue water, any other color land, brown land
    # mountains, base64-encoded -- the "Human-made" tab's painter output (#1161).
    image_base64: str
    # Seed the continents' deep interiors as starting cratons (cratons.seed_initial_cratons).
    cratons: bool = True
    # Plates drawn over the map; None lets generation lay them out.
    plates: PaintPlatesRequest | None = None


class PaintSuggestPlatesRequest(BaseModel):
    # The painted map to lay plates over, base64-encoded, and the generation inputs that
    # decide its layout.
    image_base64: str
    seed: int = 0
    num_plates: int | None = None
    node_density: float = 1.0


class PaintImportRequest(BaseModel):
    # An image from another program, base64-encoded (PNG, JPEG or WebP).
    image_base64: str


class GenerateRequest(BaseModel):
    seed: int = 0
    # Reorient random worlds to keep initial land outside 10-degree polar caps; ignored
    # for sketches and premade worlds.
    keep_land_off_poles: bool = False
    # Craton-first terrain/plate layout for random worlds (RFC 0009). None keeps
    # the configured default; sketches and premade worlds ignore this mode.
    cratons_first: bool | None = None
    # With cratons_first, relief from a synthetic tectonic history (#218, synthetic_relief.py).
    # None keeps the configured default; ignored when the cratons-first layout doesn't apply.
    synthetic_relief: bool | None = None
    # Optional plate count. In cratons-first random worlds this is the number of large/base
    # plates; six oceanic microplates are added when host and lattice constraints allow.
    # Other generation modes use this as their total plate count. The frontend omits it.
    num_plates: int | None = None
    # The UI's "Voronoi points" Advanced-settings slider -- the total number of Voronoi seed
    # points the plate tiling scatters before merging cells down to `num_plates` plates.
    # Optional; when omitted the tiling uses its fixed per-plate default (see
    # lithosphere_plate.EXTRA_SITES_PER_PLATE). More points -> lumpier plate outlines.
    voronoi_points: int | None = None
    # The UI's "continental plates" and "initial land" sliders (0 to 1) -- optional (each
    # falls back to its own default behavior, see plates.generate_plates) but the frontend
    # always sends both.
    continental_fraction: float | None = None
    land_fraction: float | None = None
    # The UI's "axial tilt" slider (degrees) -- optional, falls back to
    # world.DEFAULT_AXIAL_TILT_DEG, but the frontend always sends it.
    axial_tilt_deg: float | None = None
    num_mantle_centers: int = DEFAULT_MANTLE_CENTERS
    # The UI's "point density" choice -- how many surface nodes each plate starts
    # with, relative to elevation_lines.TARGET_LINE_SPACING_KM's own default spacing.
    # Validated against NODE_DENSITY_CHOICES below rather than accepted as an
    # arbitrary float -- there's no continuous "in-between" density the UI offers, only a
    # fixed set of multipliers.
    node_density: float = 1.0
    # The UI's "initial soil maturity" slider (0 to 1) -- optional, falls back to
    # world.generate_world's own default (no seeding, a fully barren starting world -- see
    # geology.seed_initial_soil), but the frontend always sends it.
    initial_soil_maturity: float | None = None
    # The UI's "climate & biome resolution" choice -- how finely climate.py's own grid
    # resolves temperature/wind/humidity/precipitation, and (scaled the same way) how finely
    # the Biome/Combined/Resources/Soil-Quality views' own render grid resolves them.
    # Validated against climate.CLIMATE_DENSITY_CHOICES below, same reasoning node_density's
    # own validation gives.
    climate_density: float = 1.0
    # Accepted for legacy generation clients (#1109).
    fluid_density: float = 1.0
    # An outline sketch, the "Premade worlds" tab's coastline (see worldsketch.py) -- when present, land/sea (and, where painted, mountains/rivers) come from this image
    # instead of the usual noise-driven generation, and plate sites/boundaries are fit to its
    # landmasses rather than scattered uniformly at random (see
    # lithosphere_plate.generate_plates's own `sketch` param). `land_fraction` above is
    # ignored when this is set -- the drawing decides land extent directly.
    sketch: SketchRequest | None = None
    # The "Premade worlds" tab's pick -- `"earth"`, `"pangaea"`, or `"got"` (see
    # premadeWorlds.ts's `backendId`) -- `sketch` above still supplies that world's coastline,
    # but its mountain belts/plateaus come from real-geography/lore regions instead of random
    # coverage, and for `"earth"`/`"pangaea"` specifically plate sites/mantle convection
    # additionally come from real plate geometry/motion (see world.generate_world's own
    # `premade_world_id` param). `None` (every other tab) is unaffected.
    premade_world_id: str | None = None
    # The "Human-made" tab's painted map (#1161, painted_world.py): every node is land
    # exactly where the painting is, and plates are laid over the painted continents.
    # Exclusive with `sketch` and `premade_world_id`; `land_fraction`,
    # `continental_fraction`, `voronoi_points`, `synthetic_relief` and `keep_land_off_poles`
    # don't apply.
    paint: PaintRequest | None = None
    # The Generate World dialog's name field and Public checkbox: applied to the
    # record being generated into (a fresh world keeps its automatic name when
    # this is omitted). Same bounds as PATCH /worlds/{world_id}'s renames.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_public: bool | None = None
    # The UI's glacier-march toggle default (see App.tsx's DEFAULT_SIMULATE_GLACIER_MARCH):
    # the frontend sends its own default on every generate so UI worlds start with the
    # march off; None keeps the model default (march on, see World.simulate_glacier_march).
    simulate_glacier_march: bool | None = None


class StepRequest(BaseModel):
    years: float


class ClientRenderRequest(BaseModel):
    """What the browser needs to draw a tessellated recording's frames (#1166): which WebGL line
    layers to include (as enabled when the recording started) and the globe camera distance, so
    the zoom is fixed for the whole run."""
    rivers: bool = False
    plate_boundaries: bool = False
    coastline: bool = False
    graticule: bool = False
    # The climate and motion layers (#1179): wind, ocean currents, plate motion, and at most one
    # scalar shading, named as its overlay layer.
    wind: bool = False
    ocean_currents: bool = False
    plate_motion: bool = False
    shading: Literal["temperatureLayer", "humidityLayer", "precipitationLayer"] | None = None
    globe_distance: float = 3.0

    def map_layers(self) -> set[str]:
        """The `map_layer_data` layers the enabled flags ask for."""
        flags = (
            (self.wind, map_overlays.WIND_LAYER),
            (self.ocean_currents, map_overlays.OCEAN_CURRENTS_LAYER),
            (self.plate_motion, map_layer_data.PLATE_MOTION_LAYER),
        )
        layers = {layer for on, layer in flags if on}
        if self.shading is not None:
            layers.add(self.shading)
        return layers

    def params(self) -> dict:
        """The fields as a recovery record and a reattaching tab read them. `graticule` needs no
        server data: it is drawn from the flag alone."""
        return {
            "rivers": self.rivers, "plate_boundaries": self.plate_boundaries, "coastline": self.coastline,
            "graticule": self.graticule, "wind": self.wind, "ocean_currents": self.ocean_currents,
            "plate_motion": self.plate_motion, "shading": self.shading, "globe_distance": self.globe_distance,
        }


# The tessellated views the browser renders itself, and the /globe field each one shows.
TESSELLATED_VIEW_FIELDS = {
    "combinedTessellated": "combined",
    "elevationTessellated": "elevation",
    "biomeTessellated": "biome",
}


class AnimateRequest(BaseModel):
    # Same shape/defaults as /worlds/{world_id}/render's own query params (see `render`), plus the two
    # animation-specific knobs below. `rotation` is a 9-comma-separated-float string, same
    # convention _parse_view_rotation already expects.
    projection: str = "behrmann"
    view: str = "elevation"
    width: int = 1100
    height: int = 611
    rotation: str | None = None
    # The UI's "Years per step" choice (same value /worlds/{world_id}/step's own `years` would use) --
    # sent explicitly rather than defaulted here so a future UI change doesn't need a matching
    # backend change.
    step_years: float
    # The UI's "Steps per frame" choice -- each frame after the first costs this many real
    # step_world calls of `step_years` each, only the last of which gets rendered (see
    # render_image.stream_animation_mp4's own docstring for why that's not the same thing as
    # one bigger step_world(world, steps_per_frame * step_years) call).
    steps_per_frame: int = 1
    # Total frames, including frame 0 (the world's current, unstepped state) -- so this
    # permanently advances the world by (num_frames - 1) * steps_per_frame * step_years years.
    num_frames: int
    # True when the user chose "keep going until Stop is pressed" so a reconnected tab
    # restores the same unbounded progress presentation instead of showing "Frame X of 480" (#1033).
    unbounded: bool = False
    # True when the user wants intermediate simulation steps (between encoded frames when
    # steps_per_frame > 1) rendered for live UI preview without encoding into the MP4;
    # uses non-blocking parallel Rust rendering when available (#1039), falling back to
    # synchronous rendering under the session lock on Python-only views.
    preview_intermediate_steps: bool = False
    # Required for (and only valid with) the tessellated views, which the browser renders (#1166).
    client_render: ClientRenderRequest | None = None


class ExportHexGridRequest(BaseModel):
    frequency: int = geodesic.DEFAULT_FREQUENCY


class ControlsRequest(BaseModel):
    # All optional and independently settable -- the UI's "Controls" window (see
    # StatsModal.tsx's "Controls" button) sends only whichever control the user actually
    # touched. Omitted fields leave that World attribute untouched. See World.sea_level_m/
    # World.solar_multiplier/World.simulate_plate_movement/World.simulate_climate_biomes/
    # World.ice_age_period_years for the climate controls.
    sea_level_m: float | None = None
    solar_multiplier: float | None = None
    # Full period (years) of the glacial<->interglacial cycle; 0 disables it. See
    # World.ice_age_period_years / climate.ice_age_cooling_c.
    ice_age_period_years: float | None = None
    simulate_plate_movement: bool | None = None
    simulate_climate_biomes: bool | None = None
    simulate_glacier_march: bool | None = None
    lake_step_years: float | None = None
    lake_stop_mode: str | None = None
    lake_max_substeps: int | None = None
    glacier_step_years: float | None = None
    glacier_stop_mode: str | None = None
    glacier_max_substeps: int | None = None
    wind_model: str | None = None  # Legacy field; both accepted values use seasonal climate.
    fault_deformation_mode: str | None = None
    split_method: str | None = None
    # RFC 0021's force forms (#971): B.1 ridge push, B.2 sunk-slab drag, B.3 the age force column. Experimental until G2.
    ridge_push_form: str | None = None
    slab_drag_form: str | None = None
    age_force_column: bool | None = None
    # Issue #133 phase-1 proving-out flag -- see World.node_cloud_resample_mode. "kdtree"
    # (default) or "healpix". Backend/API-only for now, no Controls-panel entry.
    node_cloud_resample_mode: str | None = None
    # Geomorphic-budget tuning knobs -- dimensionless multipliers, 1.0 == untuned (see
    # world.TUNING_MULTIPLIER_FIELDS and World's field group). Same "only the touched one is
    # sent" convention as the fields above; each is rejected below if negative.
    rain_erosion_multiplier: float | None = None
    river_erosion_multiplier: float | None = None
    wind_erosion_multiplier: float | None = None
    ocean_erosion_multiplier: float | None = None
    coastal_leveling_multiplier: float | None = None
    glacier_erosion_multiplier: float | None = None
    seismic_erosion_multiplier: float | None = None
    river_deposition_multiplier: float | None = None
    ocean_deposition_multiplier: float | None = None
    collision_uplift_multiplier: float | None = None
    collision_uplift_reach_multiplier: float | None = None
    contact_drag_multiplier: float | None = None
    craton_drag_multiplier: float | None = None
    mantle_flow_multiplier: float | None = None
    volcanism_multiplier: float | None = None
    fault_relief_multiplier: float | None = None
    plume_multiplier: float | None = None
    craton_formation_multiplier: float | None = None
    craton_decratonization_multiplier: float | None = None
    # Gate for the debug-only diagnostics (see World.debug_diagnostics) -- on by default for a
    # "Debugging Worlds" tab world, off/toggleable here for any other loaded save.
    debug_diagnostics: bool | None = None


WIND_MODEL_CHOICES = ("cfd", "diagnostic")
FAULT_DEFORMATION_MODE_CHOICES = faults.FAULT_DEFORMATION_MODES
SPLIT_METHOD_CHOICES = rift_damage.SPLIT_METHODS
NODE_CLOUD_RESAMPLE_MODE_CHOICES = healpix_grid.NODE_CLOUD_RESAMPLE_MODE_CHOICES
STOP_MODE_CHOICES = ("exhaust", "resolve", "max")
LAKE_STEP_YEARS_RANGE = (50.0, 1000.0)
GLACIER_STEP_YEARS_RANGE = (100.0, 1000.0)


def _parse_view_rotation(rotation: str | None) -> np.ndarray:
    """The map's current view orientation (see docs/simulation-model/rendering-and-inspectors.md#rotating-the-view),
    a row-major 3x3 rotation matrix as 9 comma-separated floats -- default identity (today's
    behavior, center at lat=0/lon=0) when omitted. This is purely a render-time transform;
    it's never stored on `World` (see world.py) since it's client-local view state, not
    simulation state. Only shape/finiteness is validated here, not strict orthonormality --
    the frontend only ever sends matrices built by composing exact rotation matrices, so any
    drift is negligible, and this guard exists to reject malformed/malicious input before it
    reaches numpy, not to re-derive a "correct" rotation from an arbitrary one."""
    if rotation is None:
        return np.eye(3)
    parts = rotation.split(",")
    if len(parts) != 9:
        raise HTTPException(status_code=400, detail=f"rotation must be 9 comma-separated floats, got {len(parts)}")
    try:
        values = [float(p) for p in parts]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="rotation must be 9 comma-separated floats") from exc
    if not all(np.isfinite(values)):
        raise HTTPException(status_code=400, detail="rotation values must be finite")
    return np.array(values, dtype=float).reshape(3, 3)


def _session_or_404(world_id: str, *, hydrate: bool = True) -> WorldSession:
    session = _registry.find(world_id)
    actor = auth.current_actor()
    if session is None or (not actor.is_admin and users.shared_store().world_owner(world_id) != actor.user_id):
        raise HTTPException(status_code=404, detail=f"unknown world {world_id!r}")
    if hydrate:
        _hydrate(session)
    return session


def _hydrate(session: WorldSession) -> None:
    if session.deferred_summary is None:
        return
    with session.lock:
        _hydrate_locked(session)


def _hydrate_locked(session: WorldSession) -> bool:
    if session.deferred_summary is None or session.deleted:
        return False
    # The runner already has its saved status from startup. A lazy load must
    # never reinstall it over a Play/Stop request or a runner error.
    if not _load_checkpoint_session(session, restore_run_status=False):
        raise HTTPException(status_code=503, detail="the checkpoint could not be opened")
    return True


def _session_running(session: WorldSession) -> bool:
    """Whether this world's run loop is on: what /view calls live (#597)."""
    runner = session.runner
    return runner is not None and runner.status().running


def _apply_generate_march_flag(world, req: GenerateRequest | GenerateDebugRequest) -> None:
    """The UI's march default rides the generate request (see GenerateRequest.
    simulate_glacier_march): None keeps the model default (march on)."""
    if req.simulate_glacier_march is not None:
        world.simulate_glacier_march = req.simulate_glacier_march


def _apply_generate_identity(session: WorldSession, name: str | None, is_public: bool | None) -> None:
    """Name (and publish) the record a generate/debug-generate is about to fill (#597)."""
    if name is None and is_public is None:
        return
    with session.lock:
        changed = False
        if name is not None and name != session.name:
            session.name = name
            changed = True
        if is_public is not None and is_public != session.is_public:
            session.is_public = is_public
            changed = True
    if changed:
        _save_index()


def _is_publicly_visible(world_id: str, is_public: bool, running: bool) -> bool:
    """Public worlds are always visible; private worlds only while running if admin-owned (#597, #953)."""
    return is_public or (running and users.shared_store().world_owner(world_id) is None)


def _public_session_or_404(world_id: str) -> WorldSession:
    """A session the public viewer may address. Private idle worlds and unknown
    IDs are indistinguishable (both 404) so the public API cannot reveal private
    worlds -- but an admin world whose run loop is on answers while it runs (#597), so
    anyone can watch a planet that is currently stepping."""
    session = _registry.find(world_id)
    if session is None or session.deleted or (session.world is None and session.deferred_summary is None):
        raise HTTPException(status_code=404, detail="no such public world")
    if not _is_publicly_visible(world_id, session.is_public, _session_running(session)):
        raise HTTPException(status_code=404, detail="no such public world")
    return session


def _world_changed(session: WorldSession, completed: bool = True) -> None:
    """Publish a new revision of `session`'s world to its viewers. Call it after every change
    to the world, before releasing the session lock: a viewer's render takes the lock and
    caches what it draws under the revision it reads there, so a change published after the
    release could leave the new world cached under the old revision.

    A completed change is also checkpointed (#375), under the same lock so nothing mutates
    the world mid-pickle. `completed=False` is for a step that raised partway: viewers still
    see what it left, but a restart goes back to the last whole step rather than resuming
    from a half-stepped world. The hosted worker rolls back immediately to the
    committed checkpoint so the failed step cannot prevent idle retirement."""
    if _hosted_worker and not completed:
        _rollback_hosted_world(session)
        return
    session.touch()
    if _hosted_worker:
        session.checkpoint_dirty = True
    # Persist the touched timestamp, not just the world: the frontend auto-selects
    # the most recently updated world, and without this a restart would fall back
    # to the stale updated_at from the record's creation. A tiny atomic write.
    _save_index()
    # Capture the audience before publishing: publish pops the waiter list, so a
    # check afterwards would always see nobody (#658).
    watched = session.feed.has_waiters()
    session.public_renders.clear()
    # Read once: another thread can move the default to a different world
    # mid-publish, and the clear/pre-render pair must agree on the answer
    # (review on #756).
    is_default = getattr(session, "is_default", False)
    if is_default and not _hosted_worker:
        # The disk image is keyed to the world this change replaces: drop it
        # before publishing, so no reader can serve it for the new world. The
        # pre-render below writes the new one (#755).
        _clear_disk_viewer_image(session)
    session.feed.publish(session.world, session.name)
    if _hosted_worker:
        _checkpoint_world(session)
    if watched or is_default or (_hosted_worker and completed and session.is_public):
        _prerender_viewer_image(session)
    if completed and not _hosted_worker:
        _checkpoint_world(session)


def _viewer_view(session: WorldSession) -> str:
    """The shared /view map view for this world (#755): the owner's choice,
    falling back to the canonical one if a restored record names a view the
    viewer no longer offers."""
    view = getattr(session, "viewer_view", public_view.GUEST_DEFAULT_VIEW)
    return view if view in public_view.GUEST_VIEWS else public_view.GUEST_DEFAULT_VIEW


def _viewer_rotation(session: WorldSession):
    """The shared /view orientation for this world (#755), as render_image
    takes it: the owner's 9 floats, or the identity when none was chosen."""
    rotation = getattr(session, "viewer_rotation", None)
    if rotation is None:
        return _parse_view_rotation(None)
    return np.array(rotation, dtype=float).reshape(3, 3)


def _viewer_rotation_list(session: WorldSession) -> list[float]:
    return [float(v) for v in _viewer_rotation(session).reshape(-1)]


def _viewer_image_key(session: WorldSession, world, view: str, width: int, height: int) -> dict:
    """What a cached viewer image is an image *of* (#755): the world at one
    age, under the shared presentation, at one size. A disk entry is served
    only when its key matches the published world exactly, so a changed world
    (or a changed presentation) can never be served a stale file; changes
    that leave this key untouched (Controls, a rename of the presentation)
    clear the file at publish time instead (see _world_changed)."""
    return {
        "seed": world.seed,
        "elapsed_years": float(world.elapsed_years),
        "view": view,
        "width": width,
        "height": height,
        "rotation": _viewer_rotation_list(session),
    }


def _save_disk_viewer_image(session: WorldSession, world, view: str, width: int, height: int, image_base64: str) -> None:
    """Cache the default world's rendered viewer image on disk (#755), beside
    its checkpoint, so a restart's cold in-memory cache is served from the
    file instead of re-rendering. Best-effort, like the checkpoint itself: a
    failed write only costs the next viewer a render."""
    store = getattr(session, "checkpoint_store", None)
    if store is None or not (_hosted_worker or getattr(session, "is_default", False)) or world is None or getattr(session, "deleted", False):
        return
    if _hosted_worker and session.checkpoint_dirty:
        return
    try:
        entry = {
            "version": checkpoint.VIEWER_IMAGE_VERSION,
            "key": _viewer_image_key(session, world, view, width, height),
            "image_base64": image_base64,
        }
        if _hosted_worker:
            entry["generation"] = store.world_generation()
        store.save_viewer_image(entry)
    except Exception:  # noqa: BLE001 -- the render itself already succeeded
        _logger.exception("viewer image disk cache: couldn't save for world %s", session.world_id)


def _clear_disk_viewer_image(session: WorldSession) -> None:
    store = getattr(session, "checkpoint_store", None)
    if store is None:
        return
    try:
        store.clear_viewer_image()
    except Exception:  # noqa: BLE001 -- a stale file is key-checked on read anyway
        _logger.exception("viewer image disk cache: couldn't clear for world %s", session.world_id)


def _disk_viewer_image(session: WorldSession, view: str, width: int, height: int) -> dict | None:
    """The default world's on-disk viewer image for exactly this request, as
    a render entry ({**summary, "image_base64"}), or None (#755). The entry
    keeps the summary it was validated against -- seed and age, readable
    without the world lock -- so the caller can carry that revision through
    and refuse to relabel the image if the world publishes while the file is
    being read (review on #756)."""
    store = getattr(session, "checkpoint_store", None)
    if store is None or not (_hosted_worker or getattr(session, "is_default", False)):
        return None
    summary = session.feed.summary()
    if summary is None:
        return None
    try:
        entry = store.load_viewer_image()
    except Exception:  # noqa: BLE001 -- a bad cache file is a miss, never an error
        _logger.exception("viewer image disk cache: couldn't load for world %s", session.world_id)
        return None
    if entry is None:
        return None
    if _hosted_worker:
        generation = store.world_generation()
        if session.checkpoint_dirty or generation is None or entry.get("generation") != generation:
            return None
    key = entry["key"]
    expected = {
        "seed": summary["seed"],
        "elapsed_years": summary["elapsed_years"],
        "view": view,
        "width": width,
        "height": height,
        "rotation": _viewer_rotation_list(session),
    }
    if any(key.get(name) != value for name, value in expected.items()):
        return None
    return {**summary, "image_base64": entry["image_base64"]}


def _prerender_viewer_image(session: WorldSession) -> None:
    """Render the canonical viewer PNG into the world's RenderCache right after a
    published change, so /view's first render request after a step is a cache hit,
    not a seconds-long computation behind the world lock (#658). The caller holds
    the session lock, same as the on-demand render path. Public worlds with a viewer
    following them only: with no audience a multi-second render on every change is
    pure cost (and slows the suite's public-by-default test sessions), and the
    owner's own sizes are rendered on demand. A failed render is logged, never
    raised -- the change itself already published and must not fail because its
    preview did. The caller checks the audience first (`WorldFeed.has_waiters`,
    captured before publishing pops the waiter list, or the world being the
    /view default, #755); this helper only enforces the public-world gate."""
    world = session.world
    if world is None or not session.is_public or getattr(session, "deleted", False):
        return
    try:
        revision = session.feed.revision()
        view = _viewer_view(session)
        image_base64 = render_image.render_png_base64(
            world,
            public_view.GUEST_PROJECTION,
            view,
            public_view.GUEST_DEFAULT_WIDTH,
            public_view.GUEST_DEFAULT_HEIGHT,
            _viewer_rotation(session),
            False,
            False,
        )
        session.public_renders.put(
            revision,
            (view, public_view.GUEST_DEFAULT_WIDTH, public_view.GUEST_DEFAULT_HEIGHT),
            {**session.feed.summary(), "image_base64": image_base64},
        )
        _save_disk_viewer_image(
            session, world, view, public_view.GUEST_DEFAULT_WIDTH, public_view.GUEST_DEFAULT_HEIGHT, image_base64
        )
    except Exception:  # noqa: BLE001 -- preview must not fail the change; see docstring
        _logger.exception("viewer pre-render failed for world %s", session.world_id)


def _set_world(session: WorldSession, world: World) -> None:
    """Replace `session`'s world; the caller holds the session lock."""
    session.world = world
    session.deferred_summary = None
    session.load_error = None
    session.clear_finished_animation_job()
    session.clear_pending_controls()
    session.set_controls_snapshot(_controls_state(world) if isinstance(world, World) else None)
    if session.replay_log is not None:
        session.replay_log.clear_recent_events()
    _world_changed(session)


def _require_world(session: WorldSession) -> World:
    world = session.world
    if world is None:
        raise HTTPException(status_code=404, detail="no world generated yet")
    return world


def _begin_world_operation(session: WorldSession) -> None:
    if not session.begin_operation():
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
    try:
        if session.deferred_summary is None:
            _require_world(session)
    except HTTPException:
        session.end_operation()
        raise


def _record_json(session: WorldSession) -> dict:
    """One registry record for the admin API: metadata plus, when populated,
    the world summary and run state."""
    record = session.record()
    record["load_error"] = session.load_error
    runner = session.runner
    record["run"] = None if runner is None else {
        "running": runner.status().running,
        "step_years": runner.status().step_years,
        "stepping": runner.stepping(),
        "error": runner.error(),
    }
    saved = session.deferred_summary
    if session.world is not None:
        record["summary"] = _summary(session, session.world)
    else:
        record["summary"] = None if saved is None else {**saved, "replay_logs": []}
    return record


def _require_valid_step_years(years: float, field: str = "years") -> None:
    """400 unless `years` is a positive, finite step of at most MAX_STEP_YEARS (#557)."""
    if not checkpoint.valid_step_years(years) or years > MAX_STEP_YEARS:
        raise HTTPException(
            status_code=400,
            detail=f"{field} must be positive, finite, and at most {MAX_STEP_YEARS:,.0f}",
        )


def _summary(session: WorldSession, world: World) -> dict:
    return {
        "world_id": session.world_id,
        "revision": session.feed.revision(),
        "seed": world.seed,
        "elapsed_years": world.elapsed_years,
        "num_plates": len(world.plates),
        "surface": persistence.world_surface(world),
        "surface_conversion": world.surface_conversion,
        # Full current log (bounded, see world.MAX_EVENT_LOG_LENGTH) every time -- simpler
        # for the frontend than diffing "new since last call", and small enough not to
        # matter on the wire.
        "events": [{"elapsed_years": e, "message": m} for e, m in world.events],
        # Replay-log records this process wrote (#442), for the ?deb Event Console. Kept out of
        # `events`, which is saved World state.
        "replay_logs": session.replay_log.recent_events() if session.replay_log is not None else [],
    }


#  Rounding every coordinate sent to the client to this many decimal places -- plenty for a
# unit sphere (1e-6 rad is sub-meter at planet scale, far finer than anything visible on
# screen) -- meaningfully shrinks the /worlds/{world_id}/plates payload now that it includes every node
# point per plate (`_plate_summary`'s "points" field), not just the much shorter outline/
# ellipse loops.
_COORD_DECIMALS = 6


def _round_coords(arr: np.ndarray) -> list:
    return np.round(arr, _COORD_DECIMALS).tolist()


def _plate_overlaps(world: World) -> dict[int, list[dict]]:
    """For every plate, which other plates its territory currently overlaps and by how much
    (`fraction` = share of *this* plate's own nodes that sit on top of that other plate),
    plus `since_years` -- the earliest `world.elapsed_years` at which any of this plate's
    still-overlapping nodes first went over that partner (the `overlap_onset_years` field,
    stamped by merge_split.update_overlap_tracking; None if the save predates the field or the
    overlap only appeared this step). The node-cloud overlap itself is
    `plates.compute_node_overlap`, shared with that tracker so the two can't drift."""
    overlap = plates.compute_node_overlap(world.plates)
    active = [p for p in world.plates if p.node_count() > 0]
    result: dict[int, list[dict]] = {p.plate_id: [] for p in active}
    for src_plate in active:
        info = overlap.get(src_plate.plate_id)
        if info is None or not info["by_partner"]:
            continue
        count = src_plate.node_count()
        mask = info["overlap_mask"]
        onset = src_plate.collect("overlap_onset_years")
        # A per-node partner id isn't tracked, so `since_years` is the earliest non-zero
        # onset over *all* of this plate's overlapping nodes -- close enough for "how long
        # has this plate been stuck on top of something", which is what the number is for.
        overlapping_onsets = onset[mask & (onset > 0.0)]
        since = float(overlapping_onsets.min()) if len(overlapping_onsets) else None
        for partner_id, n in info["by_partner"].items():
            result[src_plate.plate_id].append(
                {
                    "plate_id": partner_id,
                    "fraction": round(n / count, 4),
                    "since_years": since,
                }
            )
    for plate_id in result:
        result[plate_id].sort(key=lambda entry: -entry["fraction"])
    return result


def _plate_summary(plate: plates.Plate, world: World, overlaps: dict[int, list[dict]]) -> dict:
    outline = plate.get_bounding_polygon()
    node_points, node_elevation = plate.all_points_and_elevation()
    ellipse = plates.plate_bounding_ellipse(node_points)
    omega = np.asarray(plate.omega, dtype=float)
    rate_rad = float(np.linalg.norm(omega))
    euler_pole = None
    if rate_rad > 0.0:
        pole_lat, pole_lon = geometry.xyz_to_latlon((omega / rate_rad)[None, :])
        euler_pole = {"lat_deg": round(float(np.degrees(pole_lat[0])), 2), "lon_deg": round(float(np.degrees(pole_lon[0])), 2)}
    submerged = (
        float(np.mean(node_elevation <= world.sea_level_m)) if len(node_elevation) else 0.0
    )
    collisions = [
        {"plate_id": other, "years": years}
        for (a, b), years in world.collision_progress.items()
        for other in ((b,) if a == plate.plate_id else (a,) if b == plate.plate_id else ())
    ]
    return {
        "plate_id": plate.plate_id,
        "crust_type": plate.crust_type,
        # Plate motion (torque.py's dynamic omega): surface speed at the planet's radius, the
        # Euler-rotation pole, and whether the plate is pinned at mantle.MAX_PLATE_RATE (a
        # long-run pathology when it's true for most plates -- see GitHub issue #119).
        "speed_cm_per_yr": round(mantle.rad_per_yr_to_cm_per_yr(rate_rad), 3),
        "at_max_rate": bool(rate_rad >= mantle.MAX_PLATE_RATE - 1e-12),
        "euler_pole": euler_pole,
        "age_years": plate.age_years,
        # Median height of the plate's own nodes and the share of them at/below sea level --
        # a continental plate reading mostly-submerged is a red flag for over-stretching.
        "median_elevation_m": round(float(np.median(node_elevation)), 1) if len(node_elevation) else None,
        "submerged_fraction": round(submerged, 3),
        # Other plates this plate's territory currently sits on top of (see _plate_overlaps),
        # and any sustained-collision timers involving it (merge_split.update_collision_progress).
        "overlaps": overlaps.get(plate.plate_id, []),
        "collisions": collisions,
        "num_points": plate.node_count(),
        "outline": _round_coords(outline),
        # Every node's own position (not just the outline loop) -- lets the client plot each
        # point individually (see docs/simulation-model/rendering-and-inspectors.md#plate-inspector), highlighted for
        # the selected plate and dimmed for every other one.
        "points": _round_coords(node_points),
        "bounding_ellipse": None
        if ellipse is None
        else {
            "center_xyz": _round_coords(ellipse.center_xyz),
            "diameter_a_km": ellipse.diameter_a_km,
            "diameter_b_km": ellipse.diameter_b_km,
            "outline": _round_coords(ellipse.outline_xyz),
        },
    }


def _river_summary(fields: hydrology.HydrologyFields, river: hydrology.RiverInfo, river_id: int) -> dict:
    from_idx, to_idx, _, _ = hydrology.flow_segments(fields, river.member_idx)
    from_points = fields.points[from_idx]
    to_points = fields.points[to_idx]
    segments = np.round(np.stack([from_points, to_points], axis=1), _COORD_DECIMALS).tolist()
    return {
        "river_id": river_id,
        "num_nodes": int(len(river.member_idx)),
        "length_m": river.length_m,
        "segments": segments,
        "mouth_xyz": _round_coords(fields.points[river.mouth_idx]),
        "mouth_type": river.mouth_type,
        "flow_rate": river.flow_rate,
        "speed": river.speed,
        "num_tributaries": river.num_tributaries,
    }


def _coastline_segments_json(world: World) -> list:
    point_a, point_b = coastline.compute_coastline_segments(world)
    if len(point_a) == 0:
        return []
    return np.round(np.stack([point_a, point_b], axis=1), _COORD_DECIMALS).tolist()


def _map_rivers_json(world: World) -> dict:
    """2D map-filtered, meandered river segments and per-segment styling for WebGL tessellated lines."""
    from_xyz, to_xyz, water_alpha, canyon_alpha, width_frac = render_image.drawn_river_segments(
        world, hide_short_networks=True,
    )
    return {
        "segments": np.round(np.stack([from_xyz, to_xyz], axis=1), _COORD_DECIMALS).tolist() if len(from_xyz) else [],
        "water_alpha": np.round(water_alpha, 4).tolist(),
        "canyon_alpha": np.round(canyon_alpha, 4).tolist(),
        "width_frac": np.round(width_frac, 4).tolist(),
    }


def _empty_river_lines() -> dict:
    return {
        "coastline_segments": [],
        "map_rivers": {"segments": [], "water_alpha": [], "canyon_alpha": [], "width_frac": []},
    }


def _line_layers_payload(world: World, layers: ClientRenderRequest) -> dict:
    """The line data the enabled WebGL layers draw, as /rivers and /plates return it (the same
    helpers), for a client-rendered recording frame (#1166). Layers that are off are omitted."""
    payload: dict = {}
    if layers.rivers or layers.coastline:
        lines = _empty_river_lines() if world.hydrology_cache is None else {
            "coastline_segments": _coastline_segments_json(world), "map_rivers": _map_rivers_json(world),
        }
        if layers.rivers:
            payload["map_rivers"] = lines["map_rivers"]
        if layers.coastline:
            payload["coastline_segments"] = lines["coastline_segments"]
    if layers.plate_boundaries:
        payload["plates"] = _plates_payload(world)["plates"]
    if layers.map_layers():
        payload["map_layers"] = map_layer_data.layer_data(world, layers.map_layers())
    return payload


def _client_frame_snapshot(world: World, world_id: str, field: str, layers: ClientRenderRequest) -> bytes:
    """One recording frame's data for the tab to draw: a u32 little-endian length, that many
    bytes of `/globe` mesh container, then the enabled line layers as UTF-8 JSON."""
    mesh = _globe_payload(world, world_id, field, True, True)
    lines = json.dumps(_line_layers_payload(world, layers)).encode("utf-8")
    return struct.pack("<I", len(mesh)) + mesh + lines


def _leaf_lakes_by_node(forest: list[lakes.Lake]) -> dict[int, lakes.Lake]:
    """Every land node that belongs to some real catchment (i.e. isn't on a chain that drains
    straight to the ocean without ever passing a local minimum -- see lakes.py's own
    `_OCEAN_CATCHMENT`), mapped to its own *leaf* `Lake` -- the basin the Lake Inspector shows
    for a click that lands on dry, never-merged land."""
    by_node: dict[int, lakes.Lake] = {}
    for lake in lakes.iter_all_lakes(forest):
        if lake.children:
            continue
        for member in lake.members.tolist():
            by_node[member] = lake
    return by_node


def _smallest_lake_containing(forest: list[lakes.Lake], wet_set: set[int]) -> lakes.Lake | None:
    """The smallest `Lake` tree node (leaf or merged parent) whose own `members` fully contains
    `wet_set` -- i.e. the basin exactly as currently manifested by a connected body of standing
    water that may already span more than one original leaf catchment. Searches top-down rather
    than needing parent pointers on `Lake` (which nothing else in lakes.py needs): a level whose
    `members` doesn't yet contain the whole wet set can't be the answer, so every other branch at
    that level is skipped."""

    def search(lake: lakes.Lake) -> lakes.Lake | None:
        if not wet_set.issubset(lake.members.tolist()):
            return None
        for child in lake.children:
            found = search(child)
            if found is not None:
                return found
        return lake

    for root in forest:
        found = search(root)
        if found is not None:
            return found
    return None


def _river_by_node(rivers: list[hydrology.RiverInfo]) -> dict[int, tuple[int, hydrology.RiverInfo]]:
    """Every river-network member node mapped to `(river_id, river)` -- built once per request
    (same "compute the list, then look members up in it" shape as `_leaf_lakes_by_node`) so
    `_lake_basin_summary`'s outflow-river lookup (see its own docstring) doesn't re-scan every
    river's `member_idx` for every basin in a `/worlds/{world_id}/lakes` call."""
    by_node: dict[int, tuple[int, hydrology.RiverInfo]] = {}
    for river_id, river in enumerate(rivers):
        for member in river.member_idx.tolist():
            by_node[member] = (river_id, river)
    return by_node


def _lake_components_sorted(fields: hydrology.HydrologyFields) -> list[np.ndarray]:
    """Every currently-visible lake's node group (`hydrology.lake_components`), in a fixed,
    deterministic order (by each component's own lowest node index) -- so the index into this
    list (`lake_id`) means the same thing across a `/worlds/{world_id}/lakes` call and a same-step
    `/worlds/{world_id}/lake_at` call, the same "meaningful only against this step" contract `river_id`
    already has (see hydrology.group_rivers)."""
    components = hydrology.lake_components(fields.lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M, fields.neighbor_idx)
    components.sort(key=lambda members: int(members.min()))
    return components


def _lake_basin_summary(
    fields: hydrology.HydrologyFields,
    lake: lakes.Lake,
    lake_id: int | None,
    rivers: list[hydrology.RiverInfo],
    river_by_node: dict[int, tuple[int, hydrology.RiverInfo]],
    is_lake: bool,
) -> dict:
    """One basin's full inspector payload, for both a currently-wet lake (`is_lake=True`, `lake`
    is whatever `_smallest_lake_containing` resolved) and a dry, never-flooded basin
    (`is_lake=False`, `lake` is the leaf catchment straight from `_leaf_lakes_by_node`) -- same
    shape either way, since "a basin nonetheless" (the user's own framing) should read as the
    same kind of information, just without live water. `outlet_*`/`water_elevation_m`/
    `is_spilling` are read directly off `lake` itself (`max_depth`/
    `current_water_elevation`/`is_spilling`, already resolved by `lakes.solve_lakes_prognostic` -- see
    `HydrologyFields.lake_forest`'s own docstring for why this must be the *same* `Lake` object
    that produced `fields.lake_depth`, not a hierarchy rebuilt from a different elevation/silt
    snapshot: the two can genuinely disagree on basin topology, which used to surface as a
    lake's own `outlet_elevation_m` reading *below* its `floor_elevation_m`) -- `outlet_*` is
    `None` for an unresolved closed/endorheic basin with no known spill (a legitimate case, see
    lakes.py's own docstring), not a bug. Rivers "feeding into" this basin are simply every
    `RiverInfo` whose own mouth lands on one of this basin's members, regardless of that
    river's own `mouth_type` label ("lake", or "other" for a river dead-ending in a currently-dry
    sink) -- from this basin's own point of view both are equally "a river that ends here".

    The river actually carrying this basin's *outflow* is different in kind, not just
    direction, from an inflow: an inflow is identified by its mouth landing somewhere inside
    `members` (this basin is wherever it ends), but a basin's own outflow starts just *outside*
    `members` -- at `lake.outlet_target_idx`, the node on the far side of the governing rim
    (see lakes.py's own `compute_spill_routing` docstring) -- so it's found by which river
    network (if any) that specific node belongs to, via `river_by_node`. `None` whenever
    there's no live outflow to show at all: a closed/endorheic basin with no known spill
    (`outlet_target_idx == -1`), a resolved rim that isn't currently `is_spilling` (nothing is
    actually flowing out this step), or -- a real, if narrow, gap right at the moment a lake
    first breaches -- a spilling rim whose own flow hasn't yet cleared
    `hydrology.RIVER_FLOW_PERCENTILE` to register as its own river network at all."""
    members = lake.members

    # `lake.members` is the *geometric* catchment -- every node on the way down to this basin's
    # own floor, not just whichever of them are currently underwater (a leaf's own catchment
    # routinely includes dry higher ground, see lakes.py's own docstring). For a currently-wet
    # lake, the *displayed* extent (what's drawn as water, and what a click needs to land on to
    # read back as "lake") should be the actual flooded subset (`fields.lake_depth`, this step's
    # real, continuity-resolved water state), not the full basin outline -- a dry basin has no
    # such distinction to make, so it keeps showing its whole catchment.
    wet_mask = fields.lake_depth[members] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    wet_members = members[wet_mask]
    display_members = wet_members if is_lake and len(wet_members) > 0 else members

    # Bare elevation only picks *which* node represents the floor for the map marker's
    # position. The reported value is the basin's lowest ground under the same hypsometry
    # `lakes.resolve_lakes` used: `lake.floor_elevation` is the lowest cell *mean*, and a lake
    # wet only in its floor cell's low ground has its surface below that (issue #344). That
    # ground is never above `lake.floor_elevation`, so it stays at or below `outlet_elev`.
    floor_node = int(display_members[np.argmin(fields.elevation[display_members])])
    floor_elevation = lake.floor_elevation if fields.hypsometry is None else fields.hypsometry.dry_level(members)
    outlet_elev = lake.max_depth
    outlet_node = lake.outlet_node_idx

    water_elevation = lake.current_water_elevation if len(wet_members) > 0 else None
    is_spilling = bool(lake.is_spilling) if water_elevation is not None else False

    # Rivers "feeding into" this basin are matched against the full geometric catchment, not
    # just `display_members` -- a river can plausibly end anywhere in the basin (e.g. a dry
    # higher-elevation sink not yet part of the standing water), and that's still meaningfully
    # "a river that ends in this basin" from the user's point of view.
    member_set = set(members.tolist())
    inflow_rivers = [
        {
            "mouth_xyz": _round_coords(fields.points[river.mouth_idx]),
            "flow_rate": river.flow_rate,
            "num_nodes": int(len(river.member_idx)),
            "length_m": river.length_m,
        }
        for river in rivers
        if river.mouth_idx in member_set
    ]

    # See this function's own docstring for why an outflow is looked up by river membership at
    # `outlet_target_idx`, not by mouth like an inflow -- and why `None` covers three distinct,
    # all-legitimate cases (no known spill at all, a resolved-but-dry rim, and a spilling rim
    # too fresh to have grown its own river network yet).
    outflow_river = None
    if is_spilling and lake.outlet_target_idx >= 0:
        found = river_by_node.get(lake.outlet_target_idx)
        if found is not None:
            river_id, river = found
            outflow_river = _river_summary(fields, river, river_id)

    return {
        "lake_id": lake_id,
        "is_lake": is_lake,
        "member_count": int(len(display_members)),
        "member_xyz": _round_coords(fields.points[display_members]),
        "floor_xyz": _round_coords(fields.points[floor_node]),
        "floor_elevation_m": float(floor_elevation),
        "outlet_xyz": None if outlet_elev is None else _round_coords(fields.points[outlet_node]),
        "outlet_elevation_m": outlet_elev,
        "water_elevation_m": None if water_elevation is None else float(water_elevation),
        "is_spilling": bool(is_spilling),
        "inflow_rivers": inflow_rivers,
        "outflow_river": outflow_river,
    }


def _drain_progress(progress) -> World | None:
    """Finishes driving a generate_world_progress/step_world_progress generator to
    completion with nobody left listening -- shared by generate()'s and step()'s own
    `except GeneratorExit` handling below (see either's comment on it for why a disconnected
    client can't just abandon one of these generators wherever it happened to be suspended).
    Returns the World from generate_world_progress's final `("done", world)` message, or
    `None` for step_world_progress (which mutates its own `world` argument in place and
    yields plain floats and `("heartbeat", ...)` ticks, never a `("done", ...)` tuple --
    there's nothing further for a caller to do with its return value).

    If generation/stepping itself raises while finishing up here, there's no request left to
    report it to (the client that would have received a `{"type": "error"}` line is already
    gone) -- letting that exception propagate out of this function would instead replace the
    caller's pending `GeneratorExit` mid-`.close()`, which Python can only report as an
    unreachable "exception ignored in generator" at GC time. Logging it here instead is the
    difference between a genuine failure (e.g. a degenerate-geometry edge case) being visible
    at all versus vanishing silently, at the cost of the session world being
    left however far the drain got before the error -- already true of a mid-request failure
    on a normal (non-disconnected) call, so no worse a guarantee than that."""
    world = None
    try:
        for message in progress:
            if isinstance(message, tuple) and message[0] == "done":
                world = message[1]
    except Exception:
        _logger.exception("world mutation failed while finishing up after a client disconnect")
    return world


class CreateWorldRequest(BaseModel):
    # Bounded: an empty name renders as a blank option (and restores as
    # "Untitled world", so live and persisted names would differ), while a
    # huge one is rewritten to worlds.json on every record save.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_public: bool = False


class PatchWorldRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_public: bool | None = None
    # The /view default (#755): True makes this the one default (and public, so
    # /view can show it); False clears it from this world only.
    is_default: bool | None = None
    # The shared /view presentation (#755): one of public_view.GUEST_VIEWS, and
    # the orientation as 9 row-major floats. Validated in patch_world.
    viewer_view: str | None = None
    viewer_rotation: list[float] | None = None


def _visible_sessions() -> list[WorldSession]:
    """All worlds for admin, or only the signed-in user's own worlds (#953, #1022)."""
    sessions = _registry.list()
    actor = auth.current_actor()
    if actor.is_admin:
        return sessions
    owned = set(users.shared_store().user_worlds(actor.user_id)) if actor.user_id is not None else set()
    return [s for s in sessions if s.world_id in owned]


def _create_owned_session(name: str | None = None, *, is_public: bool = False) -> WorldSession:
    """Create a world record enforcing per-user caps for paid callers (#953)."""
    actor = auth.current_actor()
    if not actor.is_admin and len(_visible_sessions()) >= _registry.max_worlds:
        raise HTTPException(status_code=409, detail=checkpoint.world_limit_error(_registry.max_worlds))
    try:
        session = _registry.create(name=name, is_public=is_public, enforce_limit=actor.is_admin)
    except WorldLimitReached as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not actor.is_admin and actor.user_id is not None:
        try:
            users.shared_store().add_world(session.world_id, actor.user_id)
        except Exception:
            _registry.remove(session.world_id)
            raise
    return session


@app.get("/worlds")
def list_worlds() -> dict:
    """Every world record visible to the caller (#563, #953)."""
    worlds = []
    for session in _visible_sessions():
        # The summary reads world arrays a concurrent step mutates in place;
        # hold the session lock so a record can't tear mid-step.
        with session.lock:
            worlds.append(_record_json(session))
    return {"worlds": worlds}


@app.post("/worlds", status_code=201)
def create_world(req: CreateWorldRequest) -> dict:
    """Create an empty world record. Generate or Load populates it afterwards."""
    session = _create_owned_session(name=req.name, is_public=req.is_public)
    _wire_session(session)
    _save_index()
    return _record_json(session)


@app.post("/worlds/paint/import")
def import_paint_image(req: PaintImportRequest) -> dict:
    """An image from another program converted to a painted map the "Human-made" tab's
    painter can open (#1161): blue is water and everything else land, or, for an image with
    almost no blue, a dark coastline or silhouette on a light background flood-filled from
    the corners (see painted_world.import_image). Returns `{"image_base64": PNG}`; 400 for
    bytes that aren't a PNG, JPEG or WebP image."""
    try:
        masks = painted_world.import_image(base64.b64decode(req.image_base64))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid image: {exc}") from exc
    return {"image_base64": base64.b64encode(painted_world.render_png(masks)).decode("ascii")}


@app.post("/worlds/paint/plates")
def suggest_paint_plates(req: PaintSuggestPlatesRequest) -> dict:
    """Plate boundaries for a painted map, as generation would lay them out without drawn
    plates (painted_world.suggest_plate_boundaries), for the painter's Plates step (#1161).
    Returns `{"image_base64": PNG}` of white lines on transparent; 400 for an invalid map or
    density, plate count or seed."""
    if req.node_density not in NODE_DENSITY_CHOICES:
        raise HTTPException(status_code=400, detail=f"unknown node_density {req.node_density!r}; choices are {NODE_DENSITY_CHOICES}")
    if req.num_plates is not None and not 1 <= req.num_plates <= MAX_GENERATE_PLATES:
        raise HTTPException(status_code=400, detail=f"num_plates must be between 1 and {MAX_GENERATE_PLATES}")
    if req.seed < 0:
        raise HTTPException(status_code=400, detail="seed must not be negative")
    try:
        masks = painted_world.parse_painted_image(base64.b64decode(req.image_base64))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid painted map: {exc}") from exc
    png = painted_world.suggest_plate_boundaries(masks, req.seed, req.num_plates, req.node_density)
    return {"image_base64": base64.b64encode(png).decode("ascii")}


@app.get("/worlds/suggest-name")
def suggest_world_name() -> dict:
    """An unused exoplanet-style name for the Generate World dialog to offer up
    front (#597): advisory only, duplicate display names are allowed (identity
    is the world_id)."""
    return {"name": world_names.default_world_name({s.name for s in _visible_sessions()})}


@app.get("/worlds/{world_id}")
def get_world(world_id: str) -> dict:
    session = _session_or_404(world_id, hydrate=False)
    # Like list_worlds and get_summary: the record carries a world summary over
    # mutable arrays, so hold the lock against a mid-step torn read.
    with session.lock:
        return _record_json(session)


def _validate_viewer_patch(req: PatchWorldRequest) -> None:
    if req.viewer_view is not None and req.viewer_view not in public_view.GUEST_VIEWS:
        raise HTTPException(
            status_code=400, detail=f"unknown viewer_view {req.viewer_view!r}; choices are {public_view.GUEST_VIEWS}"
        )
    if req.viewer_rotation is not None and (
        len(req.viewer_rotation) != 9 or not all(np.isfinite(req.viewer_rotation))
    ):
        raise HTTPException(status_code=400, detail="viewer_rotation must be 9 finite floats")


def _apply_viewer_patch(session: WorldSession, req: PatchWorldRequest) -> None:
    """Apply a patch's /view fields (#755). The caller holds the session lock.

    Setting the default goes through the registry, whose lock makes the
    exactly-one check atomic against another tab doing the same; it also
    publishes the world, since a default nobody can view is no default. A new
    presentation (or a newly default world) clears the cached renders and
    re-renders the canonical image, so the next viewer is served the owner's
    choice from cache, not a re-render of their own."""
    changed_defaults: list[WorldSession] = []
    try:
        if req.is_default:
            changed_defaults = _registry.set_default(session.world_id)
            session.is_public = True
        elif req.is_default is False and session.is_default:
            changed_defaults = _registry.set_default(None)
    except UnknownWorldError:
        # Deleted between the route's lookup and here (review on #756): the
        # outcome the owner asked for is a world that no longer exists.
        raise HTTPException(status_code=404, detail=f"unknown world {session.world_id!r}") from None
    presentation_changed = False
    if req.viewer_view is not None and req.viewer_view != session.viewer_view:
        session.viewer_view = req.viewer_view
        presentation_changed = True
    if req.viewer_rotation is not None and req.viewer_rotation != session.viewer_rotation:
        session.viewer_rotation = [float(v) for v in req.viewer_rotation]
        presentation_changed = True
    if req.is_default is None and not presentation_changed:
        return
    for other in changed_defaults:
        if other is not session:
            other.feed.wake()
    session.public_renders.clear()
    if presentation_changed:
        _clear_disk_viewer_image(session)
    if (session.is_default or (_hosted_worker and session.is_public)) and session.world is not None:
        _prerender_viewer_image(session)


@app.patch("/worlds/{world_id}")
def patch_world(world_id: str, req: PatchWorldRequest) -> dict:
    _validate_viewer_patch(req)
    if req.is_default is not None and not auth.current_actor().is_admin:
        raise HTTPException(status_code=403, detail="Admin required")
    session = _session_or_404(world_id)
    # _patch_world_locked takes the session lock; a patch on another world is
    # never delayed by this world's compute (#1043).
    return _patch_world_locked(session, req)


def _patch_world_locked(session: WorldSession, req: PatchWorldRequest) -> dict:
    with session.lock:
        if req.name is not None:
            session.name = req.name
        if req.is_public is not None:
            session.is_public = req.is_public
            if req.is_public is False and session.is_default:
                # Unpublishing the default clears it: a default /view cannot
                # show is no default (review on #756). A same-request
                # is_default below can still re-set it (and re-publish).
                _registry.set_default(None)
        _apply_viewer_patch(session, req)
        if _hosted_worker and req.is_public is True and not session.is_default and session.world is not None:
            view_key = (_viewer_view(session), public_view.GUEST_DEFAULT_WIDTH, public_view.GUEST_DEFAULT_HEIGHT)
            if session.public_renders.get(session.feed.revision(), view_key) is None:
                _prerender_viewer_image(session)
        session.touch()
        _save_index()
        # Only a real rename: a toggle while a regenerate queues must not publish its new
        # name early (#711). Either way long polls wake, so a world made private stops
        # answering them right away.
        if req.name is not None:
            session.feed.set_name(session.name)
        else:
            session.feed.wake()
        return _record_json(session)


@app.delete("/worlds/{world_id}")
def delete_world(world_id: str) -> dict:
    session = _session_or_404(world_id, hydrate=False)
    if session.operation_busy():
        raise HTTPException(status_code=409, detail="a generation, step, or animation is in progress on this world")
    if session.guest_steps.busy():
        raise HTTPException(status_code=409, detail="a guest step is in progress on this world; try again in a moment")
    if session.runner is not None and session.runner.stepping():
        raise HTTPException(status_code=409, detail="a run step is under way on this world; try again in a moment")
    # Between steps the checks above pass, so a run started from another tab would
    # lose its world to a Manage Worlds list that hasn't polled it yet.
    if _session_running(session):
        raise HTTPException(status_code=409, detail="this world is running; stop it first")
    # Mark first: streams that waited on the session lock before this delete re-check
    # `deleted` under the session lock when their turn arrives and bail out instead
    # of working on a detached session (see each _stream's check). A runner waking
    # between here and close() sees the same flag in _run_step_once and stands down.
    session.deleted = True
    if session.runner is not None:
        session.runner.set_status(checkpoint.RunStatus(running=False, step_years=session.runner.status().step_years), persist=False)
        session.runner.close()
    _registry.remove(world_id)
    try:
        users.shared_store().remove_world(world_id)
    except KeyError:
        pass
    if _checkpoint_root is not None and session.checkpoint_store is not None:
        import shutil

        # Persist the removal before deleting the files: a crash between the two
        # must leave an orphaned directory (restore ignores it -- no record
        # references it), never an index entry pointing at files that no longer
        # exist. A checkpoint can't be mid-save here: writers either hold the
        # operation flag (refused above), are the runner (closed above), or are a
        # guest step (refused above).
        _save_index()
        shutil.rmtree(session.checkpoint_store.directory, ignore_errors=True)
    return {"deleted": world_id}


def _step_weights(world: World) -> dict[str, float]:
    """The overlay-bar weights for the phases this world's next step will run (#801)."""
    return trace.step_weights(
        plate_movement=world.simulate_plate_movement,
        climate_biomes=world.simulate_climate_biomes,
    )


def _phase_line(message) -> str:
    """The NDJSON progress line for a `trace.run_traced` ("phase", fraction, label, group)
    message (#801): the same shape as a generator progress line plus the label's group
    ("<bar>/<group>"), which the run overlay shows above the label."""
    _, fraction, phase, group = message
    return json.dumps({"type": "progress", "fraction": fraction, "phase": phase, "group": group}) + "\n"


def _generate_weights(req, sketch_masks, painted_masks=None) -> dict[str, float]:
    """The overlay-bar weights for the phases this generate request will actually run (#801):
    the layout and pseudo-history phases only for a random cratons-first world, river seeding
    whenever `cratons_first` is set."""
    cratons_first = continent_layout.CRATONS_FIRST_DEFAULT if req.cratons_first is None else req.cratons_first
    synthetic = synthetic_relief.SYNTHETIC_RELIEF_DEFAULT if req.synthetic_relief is None else req.synthetic_relief
    layout = lithosphere_plate.uses_cratons_first_layout(cratons_first, sketch_masks, req.premade_world_id, painted_masks)
    return trace.generate_weights(
        bool(synthetic), cratons_layout=layout, seeds_rivers=bool(cratons_first), painted=painted_masks is not None
    )


def _parse_generate_images(req: GenerateRequest):
    """`(sketch_masks, painted_masks)` decoded from the request, either None; a 400 for an
    image that doesn't decode."""
    sketch_masks = painted_masks = None
    if req.sketch is not None:
        try:
            sketch_masks = worldsketch.parse_sketch_image(base64.b64decode(req.sketch.image_base64))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"invalid sketch image: {exc}") from exc
    if req.paint is not None:
        try:
            painted_masks = painted_world.parse_painted_image(base64.b64decode(req.paint.image_base64))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"invalid painted map: {exc}") from exc
    return sketch_masks, painted_masks


def _parse_painted_plates(req: GenerateRequest) -> painted_world.PaintedPlates | None:
    """The request's drawn plates, or None; a 400 for an invalid plate map or setting."""
    if req.paint is None or req.paint.plates is None:
        return None
    settings = [
        painted_world.PaintedPlate(
            crust=p.crust,
            motion=painted_world.PlateMotion(**p.motion.model_dump()) if p.motion is not None else None,
        )
        for p in req.paint.plates.plates
    ]
    try:
        return painted_world.parse_plate_image(base64.b64decode(req.paint.plates.image_base64), settings)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"invalid plates: {exc}") from exc


def _generate_message_line(message):
    """Formats one generate_world_progress message as its NDJSON line.

    Returns `(line, world_or_None)`: `world_or_None` is set only for the final
    `("done", world)` message, which carries no line of its own. Raises ValueError
    on an unknown message kind -- the caller's except turns it into an error line,
    never a mislabeled payload. Split out of generate() so that function stays
    under the complexity cap."""
    if message[0] == "progress":
        _, fraction, phase = message
        return json.dumps({"type": "progress", "fraction": fraction, "phase": phase}) + "\n", None
    if message[0] == "phase":
        return _phase_line(message), None
    if message[0] == "heartbeat":
        # Slow sub-phase with no other output (#611): the frontend routes these
        # to its progress bar like any progress line.
        return json.dumps({"type": "heartbeat", "fraction": message[1]}) + "\n", None
    if message[0] == "done":
        return None, message[1]
    raise ValueError(f"unexpected generate progress message: {message!r}")


def _validate_generate_resource_limits(req: GenerateRequest) -> None:
    """Bound explicit generation counts before any compute is queued (#925)."""
    if req.num_plates is not None and not 1 <= req.num_plates <= MAX_GENERATE_PLATES:
        raise HTTPException(status_code=400, detail=f"num_plates must be between 1 and {MAX_GENERATE_PLATES}")
    if not 0 <= req.num_mantle_centers <= MAX_GENERATE_MANTLE_CENTERS:
        raise HTTPException(
            status_code=400,
            detail=f"num_mantle_centers must be between 0 and {MAX_GENERATE_MANTLE_CENTERS}",
        )


@app.post("/worlds/{world_id}/generate")
def generate(world_id: str, req: GenerateRequest) -> StreamingResponse:
    """Streams newline-delimited JSON progress while generating a fresh world, replacing
    whatever world previously existed -- same NDJSON progress/done/error contract as
    /worlds/{world_id}/animate (see that endpoint's own docstring): a `{"type": "progress", "fraction":
    f, "phase": label}` line (`f` from 0 to 1, `label` a human-readable phase name for the
    run overlay, #629) after each of world.generate_world_progress's three phase
    boundaries (plate/site generation, mantle-center fitting, the finish_generation
    bootstrap -- coarser-grained than /worlds/{world_id}/step's per-plate progress, see that generator's
    own docstring for why), then a final `{"type": "done", ...summary fields}` once the world
    is fully built, or a `{"type": "error", "detail": ...}` line if generation raises
    partway through (the HTTP status is already 200 by then, same as animate). Between the
    phase boundaries, an overdue-gated `{"type": "heartbeat", "fraction": f}` tick fires
    wherever a slow sub-phase runs with no other output (#611) -- same contract as
    /worlds/{world_id}/animate's own heartbeat lines, and routed to the progress bar the
    same way. `404` for an
    unknown world id (there's no existing world *content* required); `503` if a
    generation/step/animation is already in progress on this world (see
    `session.begin_operation` below). Every other validation
    (density/voronoi_points/premade_world_id/sketch) still happens synchronously before the
    stream starts, so a bad request still gets an ordinary 400 response rather than an error
    line."""
    session = _session_or_404(world_id)
    _validate_generate_resource_limits(req)
    if req.node_density not in NODE_DENSITY_CHOICES:
        raise HTTPException(status_code=400, detail=f"unknown node_density {req.node_density!r}; choices are {NODE_DENSITY_CHOICES}")
    if req.climate_density not in climate.CLIMATE_DENSITY_CHOICES:
        raise HTTPException(
            status_code=400, detail=f"unknown climate_density {req.climate_density!r}; choices are {climate.CLIMATE_DENSITY_CHOICES}"
        )
    if req.fluid_density not in climate.FLUID_DENSITY_CHOICES:
        raise HTTPException(
            status_code=400, detail=f"unknown fluid_density {req.fluid_density!r}; choices are {climate.FLUID_DENSITY_CHOICES}"
        )
    if req.voronoi_points is not None and not 1 <= req.voronoi_points <= 2000:
        raise HTTPException(status_code=400, detail="voronoi_points must be between 1 and 2000")
    if req.premade_world_id is not None and req.premade_world_id not in ("earth", "pangaea", "got"):
        raise HTTPException(status_code=400, detail=f"unknown premade_world_id {req.premade_world_id!r}")
    if req.paint is not None and (req.sketch is not None or req.premade_world_id is not None):
        raise HTTPException(status_code=400, detail="paint can't be combined with sketch or premade_world_id")
    if req.premade_world_id is not None and req.sketch is None:
        raise HTTPException(status_code=400, detail="premade_world_id requires sketch")
    sketch_masks, painted_masks = _parse_generate_images(req)
    painted_plates = _parse_painted_plates(req)

    # Mark synchronously (like animate's own, see its comment) -- an overlapping
    # generate/step/animation on this world still 503s before the stream starts.
    # The session lock itself is taken inside the stream, so work on another
    # world is never delayed by this one (#1043).
    if not session.begin_operation():
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")

    # After validation and the operation flag: a rejected (400) or conflicting
    # (503) request must not rename or publish the record (#599 review).
    _apply_generate_identity(session, req.name, req.is_public)

    def _stream():
        # Taken here, not synchronously above. Guard the release: a generator
        # closed before its first step holds nothing yet.
        acquired = False
        progress = None
        session.lock.acquire()
        acquired = True
        try:
            # The world may have been deleted while this stream waited on the lock.
            # Bail out quietly rather than generating into a detached session. This
            # check sits inside the try on purpose: returning before the try would
            # skip the finally below and leak the session lock and the operation flag.
            if session.deleted:
                return
            progress = generate_world_progress(
                req.seed,
                keep_land_off_poles=req.keep_land_off_poles,
                cratons_first=req.cratons_first,
                synthetic_relief=req.synthetic_relief,
                num_plates=req.num_plates,
                voronoi_points=req.voronoi_points,
                continental_fraction=req.continental_fraction,
                land_fraction=req.land_fraction,
                num_mantle_centers=req.num_mantle_centers,
                axial_tilt_deg=req.axial_tilt_deg,
                node_density=req.node_density,
                initial_soil_maturity=req.initial_soil_maturity,
                climate_density=req.climate_density,
                fluid_density=req.fluid_density,
                sketch=sketch_masks,
                premade_world_id=req.premade_world_id,
                painted=painted_masks,
                painted_cratons=req.paint.cratons if req.paint is not None else True,
                painted_plates=painted_plates,
            )
            # Labels come from the spans inside the work (trace.py), merged with the
            # generator's messages on a worker thread so they arrive as the work starts.
            progress = trace.run_traced(progress, _generate_weights(req, sketch_masks, painted_masks))
            world = None
            try:
                for message in progress:
                    line, done_world = _generate_message_line(message)
                    if done_world is None:
                        yield line
                    else:
                        world = done_world
                _apply_generate_march_flag(world, req)
                _set_world(session, world)
                yield json.dumps({"type": "done", **_summary(session, world)}) + "\n"
            except GeneratorExit:
                # The client disconnected mid-stream -- Starlette closes a sync generator behind
                # StreamingResponse by throwing this in at whichever `yield` above is suspended
                # (see iterate_in_threadpool), same as it would for a `for` loop that `break`s
                # early. Generation was never a resumable/abortable transaction (unlike
                # /worlds/{world_id}/animate's per-frame stopEvent, which is deliberate and cooperative, and
                # unlike animate's own `_stream` -- see its comment -- which doesn't need this at
                # all) -- world.py's generate_world_progress mutates its own local `world` across
                # multiple phases with no valid "half-generated" state to leave sitting in
                # `_state`, so _drain_progress finishes driving it to completion here regardless
                # of whether anyone is still listening, the same as this endpoint's single
                # synchronous response body used to unconditionally do before it streamed
                # progress. Only `_state` needs updating at this point -- there's no client left
                # to send progress/done lines to.
                world = _drain_progress(progress) or world
                if world is not None:
                    _apply_generate_march_flag(world, req)
                    _set_world(session, world)
                raise
            except Exception as exc:  # noqa: BLE001 -- status is already 200, so surface it as a data line
                # The rename stands, but no new world will publish it (#711).
                session.feed.set_name(session.name)
                yield json.dumps({"type": "error", "detail": f"{type(exc).__name__}: {exc}"}) + "\n"
        finally:
            try:
                if progress is not None:
                    # Wait for the generation's worker thread before the lock goes (#801),
                    # as in step(). A no-op once it has finished.
                    progress.close()
            finally:
                # Nested so a close() that raises can never leak the lock: a leak
                # blocks every later request on this world.
                if acquired:
                    session.lock.release()
                session.end_operation()

    return StreamingResponse(_stream(), media_type="application/x-ndjson")


class GenerateDebugRequest(BaseModel):
    scenario: str
    seed: int = 0
    # Same dialog name/public choice as GenerateRequest above.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    is_public: bool | None = None
    # Same UI march default as GenerateRequest above: without it a debug world would
    # march while the fresh-world checkbox shows off (#806 review).
    simulate_glacier_march: bool | None = None


@app.post("/worlds/{world_id}/generate_debug")
def generate_debug(world_id: str, req: GenerateDebugRequest) -> dict:
    """The "Debugging Worlds" Generate World tab -- tiny, hand-scripted plate configurations
    with pinned motion (see debug_worlds.py), for fast iteration on the gap-filling problem
    independent of any real save. Unlike `/worlds/{world_id}/generate`, there's no Voronoi tiling, plate
    count, or land/continental fraction to choose -- each scenario name is its own complete,
    fixed configuration; only `seed` (for the per-node terrain texture, see
    `lithosphere_plate.new_plate`) varies. `400` for an unknown scenario name, `404`
    for an unknown world id, `503` while a generation, step, or animation is in
    progress."""
    session = _session_or_404(world_id)
    if req.scenario not in debug_worlds.DEBUG_SCENARIOS:
        raise HTTPException(
            status_code=400,
            detail=f"unknown scenario {req.scenario!r}; choices are {sorted(debug_worlds.DEBUG_SCENARIOS)}",
        )
    # Joins the operation-flag protocol like every other world replacer: step
    # captures its world object at request time and then waits on the session
    # lock, so a debug generation slipping in between would swap session.world
    # out from under it -- the step would mutate a detached world whose work
    # never reaches the published state.
    if not session.begin_operation():
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
    # After validation and the operation flag: see generate() above (#599 review).
    _apply_generate_identity(session, req.name, req.is_public)
    try:
        with session.lock:
            if session.deleted:
                raise HTTPException(status_code=404, detail="no such world")
            world = debug_worlds.generate_debug_world(req.scenario, req.seed)
            _apply_generate_march_flag(world, req)
            _set_world(session, world)
            # Summarized under the lock: the arrays a concurrent step mutates in
            # place must not be read mid-step.
            return _summary(session, world)
    finally:
        # A failure's rename stands, but no new world published it (#711).
        session.feed.set_name(session.name)
        session.end_operation()


@app.get("/debug/scenarios")
def debug_scenarios() -> dict:
    """The "Debugging Worlds" tab's scenario picker options -- name plus a short human label
    (debug_worlds.DEBUG_SCENARIO_LABELS), so the frontend doesn't hardcode the list."""
    return {
        "scenarios": [
            {"name": name, "label": debug_worlds.DEBUG_SCENARIO_LABELS[name]}
            for name in debug_worlds.DEBUG_SCENARIOS
        ]
    }


@app.get("/worlds/{world_id}/summary")
def get_summary(world_id: str) -> dict:
    """The addressed world's summary (same shape its generate and step return) --
    lets the client re-sync with whatever world is already sitting in server memory (e.g.
    after a browser refresh, see App.tsx's restore-on-mount effect and its view-state cookie)
    without generating a new one. `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    # Under the lock: a concurrent step mutates the world's numpy arrays in place,
    # and reading them mid-step would report a torn, half-stepped world.
    with session.lock:
        world = _require_world(session)
        return _summary(session, world)


@app.post("/worlds/{world_id}/step")
def step(world_id: str, req: StepRequest) -> StreamingResponse:
    """Advances plate tectonics/climate/erosion by `req.years` (see world.step_world_progress)
    and streams newline-delimited
    JSON progress the same shape /worlds/{world_id}/generate and /worlds/{world_id}/animate do: a `{"type":
    "progress", "fraction": f, "phase": label}` line (`f` from 0 to 1, `label` a
    human-readable phase name for the run overlay, #629) after each per-plate
    shift()/deform() call and at each phase boundary of the tail (see
    step_world_progress's own docstring for why that's a real, if coarse, measure of
    completion), then a final `{"type": "done", ...summary fields}`, or a `{"type": "error",
    ...}` line if the step raises partway through. Past the per-plate loops the tail has
    no loop of its own, so an overdue-gated `{"type": "heartbeat", "fraction": f}` tick
    fires at its slow sub-boundaries instead (#611) -- same fraction the progress line
    would carry, routed to the progress bar the same way. `404` if no world has been generated yet,
    `503` (before the stream starts, same as /worlds/{world_id}/animate) if a generation, step, or
    animation is already in progress."""
    session = _session_or_404(world_id, hydrate=False)
    _require_valid_step_years(req.years)
    # Claim the mutation before waiting on the session lock.
    _begin_world_operation(session)

    def _stream():
        acquired = False
        progress = None
        session.lock.acquire()
        acquired = True
        try:
            # The world may have been deleted while this stream waited on the lock.
            # Bail out quietly rather than stepping a detached session. Inside the
            # try on purpose: returning before it would skip the finally and leak
            # the session lock and the operation flag (see generate).
            # Initialized before the bail: the finally below reads it.
            completed = False
            if session.deleted:
                return
            # Labels come from the spans inside the work (trace.py), merged with the
            # generator's messages on a worker thread so they arrive as the work starts.
            try:
                _hydrate_locked(session)
                world = _require_world(session)
                progress = trace.run_traced(_step_progress(session, world, req.years), _step_weights(world))
                for message in progress:
                    if not isinstance(message, tuple):
                        # Anything but a tagged tuple is a protocol violation --
                        # fail loudly rather than serializing it as a progress fraction.
                        raise ValueError(f"unexpected step progress message: {message!r}")
                    if message[0] == "phase":
                        _publish_phase(session, message[2], message[3], message[1])
                        yield _phase_line(message)
                        continue
                    if message[0] == "heartbeat":
                        # Still inside the step's slow tail (#611): same fraction the
                        # progress line would carry, no progress implied. The frontend
                        # routes these to its progress bar like any progress line.
                        yield json.dumps({"type": "heartbeat", "fraction": message[1]}) + "\n"
                        continue
                    if message[0] != "progress" or len(message) != 3:
                        raise ValueError(f"unexpected step progress message: {message!r}")
                    _, fraction, phase = message
                    yield json.dumps({"type": "progress", "fraction": fraction, "phase": phase}) + "\n"
                completed = True
                yield json.dumps({"type": "done", **_summary(session, world)}) + "\n"
            except GeneratorExit:
                # The client disconnected mid-stream (see /worlds/{world_id}/generate's own comment on this
                # exact exception for why Starlette raises it here). A step mutates `world` in
                # place across many per-plate checkpoints with no valid "half-stepped" state to
                # leave it in -- world.elapsed_years not yet advanced but some plates already
                # shifted/deformed, no topology/climate/erosion/sea-level pass -- so finish
                # driving step_world_progress to completion here regardless, the same as this
                # endpoint's single synchronous response body used to unconditionally do before
                # it streamed progress. `world` is mutated in place (unlike generate_world_progress,
                # which builds a fresh World to hand back), so there's nothing further to write to
                # `_state` here -- just let the step finish.
                if progress is not None:
                    _drain_progress(progress)
                    completed = True
                raise
            except Exception as exc:  # noqa: BLE001 -- status is already 200, so surface it as a data line
                yield json.dumps({"type": "error", "detail": f"{type(exc).__name__}: {exc}"}) + "\n"
        finally:
            try:
                if progress is not None:
                    # Wait for the step's worker thread before the lock goes (#801): an
                    # error on this side (a bad message, a failed write) must not leave it stepping
                    # the world under whoever takes the lock next. A no-op once it has finished.
                    try:
                        progress.close()
                    finally:
                        _publish_phase(session, None)
            finally:
                # Nested so a close() that raises can never leak the lock (see generate()).
                try:
                    if acquired and progress is not None:
                        _world_changed(session, completed)
                finally:
                    if acquired:
                        session.lock.release()
                    session.end_operation()

    return StreamingResponse(_stream(), media_type="application/x-ndjson")


@app.get("/worlds/{world_id}/save")
def save_world(world_id: str) -> Response:
    """The "File > Save World" download -- the *entire* current world (every plate/line,
    mantle field, caches, event log -- see World) as a single opaque v5 save (see
    persistence.py, and docs/save-compatibility.md for which older saves load).
    `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    # Serialized under the lock: a concurrent step mutates the world's numpy arrays in
    # place, and pickling them mid-step would write a torn, unloadable file. The
    # record's display name rides in the manifest so a later import restores it
    # (see `POST /worlds/import` and docs/save-compatibility.md §7).
    with session.lock:
        world = _require_world(session)
        body = persistence.save_world_bytes(world, name=session.name)
        filename = f"mantle-bloom-seed{world.seed}-{int(world.elapsed_years)}y.bloom"
    return Response(
        content=body, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


def _discard_stale_hydrology_cache(world: World) -> None:
    """Drop a loaded world's routing cache when it predates fields current API consumers
    read (see `_hydrology_cache_is_stale`). Shared by the replace-load and import routes:
    an old save's cache must never reach the inspectors. A world whose cache is dropped
    rebuilds it on its next step."""
    if world.hydrology_cache is not None and _hydrology_cache_is_stale(world.hydrology_cache):
        world.hydrology_cache = None
        world.hydrology_cache_step = None


def _hydrology_cache_is_stale(cache) -> bool:
    """Whether a persisted routing cache predates fields read by current API consumers."""
    flow_accum = getattr(cache, "flow_accum", None)
    if flow_accum is None:
        return True
    expected_shape = np.asarray(flow_accum).shape
    required_fields = (
        "discharge_m3_s",
        "lake_external_supply_m3_per_yr",
        "lake_external_wet_precip_m3_per_yr",
        "lake_external_dry_runoff_m3_per_yr",
        "lake_external_meltwater_m3_per_yr",
    )
    return any(
        getattr(cache, name, None) is None
        or np.asarray(getattr(cache, name)).shape != expected_shape
        for name in required_fields
    )


def _require_v5_upload(head: bytes) -> None:
    """Refuse an upload that isn't a v5 `.bloom` zip, before it is read any further. A
    legacy v1-v4 save is a pickle, and unpickling runs code, so the UI and API never load
    one (#555 F1); `bin/convert_saves.py` converts old saves offline."""
    if not npz_save.is_v5(head):
        raise HTTPException(
            status_code=400,
            detail=(
                "not a v5 .bloom save: legacy pickled (.mbworld) saves are not loaded from uploads; "
                "convert them offline with bin/convert_saves.py"
            ),
        )


async def _load_uploaded_world(upload_path: str, *, read_manifest_name: bool = False) -> tuple[str | None, World]:
    """Load one spooled upload off the event loop and always remove its temp file."""
    try:
        with open(upload_path, "rb") as upload, persistence.enforcing_size_limits():
            saved_name = None
            if read_manifest_name:
                saved_name = await asyncio.to_thread(persistence.load_world_name_file, upload)
                upload.seek(0)
            world = await asyncio.to_thread(persistence.load_world_file, upload)
        return saved_name, world
    except persistence.SaveFormatError as exc:
        raise HTTPException(status_code=400, detail=f"invalid or incompatible world file: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="invalid or incompatible world file") from exc
    finally:
        try:
            os.unlink(upload_path)
        except OSError:
            pass


async def _spool_upload_to_tempfile(request: Request) -> str:
    """Stream the request body to a temp file, returning its path. The upload route reads
    the world back from disk (see persistence.load_world_file) instead of holding the whole
    body in RAM as bytes alongside the unpickled world -- a default-detail save is tens of
    MB, and a hosted container has no RAM to spare for both copies at once. Bodies past
    MAX_LOAD_WORLD_BYTES are refused with a `413` while still streaming, before any of
    that work starts. Only v5 saves are accepted (see `_require_v5_upload`)."""
    fd, path = tempfile.mkstemp(prefix="mantle-bloom-upload-", suffix=".mbworld")
    size = 0
    head = b""
    try:
        with os.fdopen(fd, "wb") as tmp:
            async for chunk in request.stream():
                size += len(chunk)
                if len(head) < 4:
                    head += chunk[:4 - len(head)]
                    if len(head) == 4:
                        _require_v5_upload(head)
                if size > MAX_LOAD_WORLD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail=f"world file exceeds the {MAX_LOAD_WORLD_BYTES // (1024 * 1024)} MB upload limit",
                    )
                tmp.write(chunk)
        _require_v5_upload(head)
    except BaseException:
        # os.fdopen raising leaves fd open (the `with` never took it); closing an
        # already-closed fd just raises OSError, which the suppress below absorbs.
        try:
            os.close(fd)
        except OSError:
            pass
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return path


@app.post("/worlds/{world_id}/load")
async def load_world(world_id: str, request: Request) -> dict:
    """A save-file upload that replaces one record's world in place -- the raw bytes of a
    file /worlds/{world_id}/save previously produced, as the request body (not JSON --
    see persistence.py). Same as /worlds/{world_id}/generate, whatever world previously
    existed is gone. Only v5 saves load: a legacy (pickled, possibly line-backed) save is
    refused and converted offline -- see docs/save-compatibility.md. The body streams to a temp file and
    loads from disk, so a large upload never sits in RAM twice (as bytes and as a
    world). `400` with the reason if the
    bytes are corrupt or in a save format this build doesn't read; any other failure is
    still a `400`, without detail. `413` when the upload passes MAX_LOAD_WORLD_BYTES.
    `503` while a generation, step, or animation is in
    progress. Kept for scripts and API use; File > Load World now imports through
    `POST /worlds/import`, which adds the planet as a new record instead of destroying
    the open one (#652)."""
    # Refuse an unknown world before touching disk: unpickling is wasted work when there
    # is no record to replace. (begin_operation stays where it is -- holding the busy
    # flag across a slow upload would stall every other operation on this world.)
    session = _session_or_404(world_id, hydrate=False)
    upload_path = await _spool_upload_to_tempfile(request)
    _, world = await _load_uploaded_world(upload_path)
    _discard_stale_hydrology_cache(world)
    # Under the lock, so a step can't still be mutating the world viewers are told replaced it.
    if not session.begin_operation():
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
    try:
        # Non-blocking: this route is `async`, so parking on the session lock here
        # would freeze the event loop -- every long-poll and async route on every
        # world -- for as long as the step or animation holding it runs. The runner
        # and guest steps hold the lock without setting the busy flag, so refuse
        # instead, like an overlapping manual operation would. Only this world's
        # lock matters: another world's compute no longer blocks a load (#1043).
        if not session.lock.acquire(blocking=False):
            raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
        try:
            if session.deleted:
                raise HTTPException(status_code=404, detail="no such world")
            _set_world(session, world)
            return _summary(session, world)
        finally:
            session.lock.release()
    finally:
        session.end_operation()


def _suggest_import_name(base: str, used: set[str]) -> str:
    """First `"<base> (1)"`, `"<base> (2)"`, ... not in `used` -- the duplicate-name
    import dialog's option (b) default (#652)."""
    n = 1
    while True:
        candidate = f"{base} ({n})"
        if candidate not in used:
            return candidate
        n += 1


def _duplicate_import_conflict(name: str, existing: WorldSession, world: World) -> dict:
    """The `409` payload when an import's resolved name is already taken: which record
    holds it, whether the upload looks like the same planet at another date (equal
    seeds -- a re-generated same-seed world *is* the same planet, so seed equality
    is the right signal, not a false positive), both dates for the dialog's notice,
    and the option (b) default name."""
    existing_world = existing.world
    saved = existing.deferred_summary or {}
    seed = saved.get("seed") if existing_world is None else existing_world.seed
    age = saved.get("elapsed_years") if existing_world is None else existing_world.elapsed_years
    return {
        "duplicate_name": name,
        "existing_world_id": existing.world_id,
        "same_planet": seed == world.seed,
        "uploaded_elapsed_years": world.elapsed_years,
        "existing_elapsed_years": age,
        "suggested_name": _suggest_import_name(name, {s.name for s in _registry.list()}),
    }


@app.post("/worlds/import", status_code=201)
async def import_world(
    request: Request,
    name: str | None = Query(default=None, min_length=1, max_length=100),
    allow_duplicate: bool = False,
) -> dict:
    """The "File > Load World" upload -- the raw bytes of a save file as the request body
    (not JSON, same spooling, size cap and `400` contract as `/worlds/{world_id}/load`).
    Unlike that route this one never destroys anything: the save becomes a brand-new
    world record, so loading works with no worlds yet and leaves the open planet alone
    (#652). The record name is the `name` query param, else the display name stamped
    into the save's manifest at save time (see `persistence.load_world_name`), else a
    fresh generated name. A resolved name another record already holds is a `409`
    (unless `allow_duplicate`): the payload names the existing record, says whether
    the upload looks like the same planet at another date, and suggests an unused
    `"<name> (1)"` -- the File dialog's three options (keep both, rename, cancel)
    are built on exactly this. `409` past the world cap, like `POST /worlds`. The new
    session is private; publish it afterwards like any created world."""
    upload_path = await _spool_upload_to_tempfile(request)
    saved_name, world = await _load_uploaded_world(upload_path, read_manifest_name=True)
    _discard_stale_hydrology_cache(world)
    visible = _visible_sessions()
    resolved = name or saved_name
    if not resolved:
        resolved = world_names.default_world_name({s.name for s in visible})
    existing = next((s for s in visible if s.name == resolved), None)
    if existing is not None and not allow_duplicate:
        raise HTTPException(status_code=409, detail=_duplicate_import_conflict(resolved, existing, world))
    session = _create_owned_session(name=resolved)
    _wire_session(session)
    _save_index()
    # Fresh session, nothing contends with it -- the lock just honors `_set_world`'s contract.
    with session.lock:
        _set_world(session, world)
    return _record_json(session)


@app.get("/worlds/{world_id}/render")
def render(
    world_id: str,
    projection: str = "behrmann",
    view: str = "elevation",
    width: int = 1100,
    height: int = 611,
    rotation: str | None = None,
    show_mountains: bool = False,
    show_plains_plateaus: bool = False,
    smooth_sea_ice: bool = True,
    soft_sea_ice_edge: bool = True,
) -> dict:
    """Renders `view` of the current world, in `projection`, as a `width`x`height` PNG,
    returned base64-encoded in `image_base64` -- see render_image.py for the actual
    rasterization. `rotation` is the map's current view orientation (see
    _parse_view_rotation), default identity. `400` for an unrecognized projection/view, an
    out-of-range width/height, or a malformed rotation, `404` if no world has been generated
    yet.

    `view` may also name a transparent layer: render_image.LAYER_VIEWS (the Plates & Faults
    view's own) or map_overlays.OVERLAY_LAYERS, the climate and plate-boundary overlays the
    client composites over the Elevation, Biome and Elevation & Biome maps (#1132).

    `show_mountains`/`show_plains_plateaus` are the Elevation view's own legend toggles (see
    render_image._classify_terrain_relief) -- both default `False`, and are silently ignored
    (no validation error) on every `view` but `"elevation"`, same as any other view-specific
    param in this codebase.

    Takes the session lock (blocking) around the actual read, unlike
    step/animate which 503 on a busy world and let the caller retry. A render is a read, called far more often (every view
    switch, every post-step refresh, each animation frame) and each mutation-collecting pass
    it makes (plates.collect_all_points, collect_all_lake_depth, ...) walks world.plates
    independently -- concurrently with an in-flight step actually mutating those same plates
    (deform() grows/shrinks nodes), those passes can see different node counts and desync,
    which crashes with an IndexError rather than just rendering a stale frame. Blocking here
    (confirmed to actually reproduce that IndexError without it, via a deliberately raced
    step+render) waits out that brief window instead of failing every render that happens to
    land during one -- a hard failure on nearly every routine step->refresh overlap would be
    a far worse trade for a request this frequent and this cheap to just wait a moment for."""
    session = _session_or_404(world_id)
    if projection not in projections.PROJECTIONS:
        raise HTTPException(status_code=400, detail=f"unknown projection {projection!r}")
    renderable = render_image.VIEWS + render_image.LAYER_VIEWS + map_overlays.OVERLAY_LAYERS
    if view not in renderable:
        raise HTTPException(status_code=400, detail=f"unknown view {view!r}; choices are {renderable}")
    if not (1 <= width <= MAX_RENDER_DIMENSION_PX and 1 <= height <= MAX_RENDER_DIMENSION_PX):
        raise HTTPException(status_code=400, detail=f"width/height must be in [1, {MAX_RENDER_DIMENSION_PX}]")
    view_rotation = _parse_view_rotation(rotation)

    from . import _render_rust

    if (
        _render_rust.RUST_AVAILABLE
        and view in _render_rust.RUST_RENDER_VIEWS
        and projection in _render_rust.RUST_RENDER_PROJECTIONS
        and render_image.render_png is render_image._ORIG_RENDER_PNG
        and render_image.render_png_base64 is render_image._ORIG_RENDER_PNG_BASE64
    ):
        snap = None
        elapsed_years = 0.0
        with session.lock:
            world = _require_world(session)
            custom_options = show_mountains or show_plains_plateaus or not smooth_sea_ice or not soft_sea_ice_edge
            cached = _admin_preview(session, projection, view, width, height, view_rotation, custom_options)
            if cached is not None:
                return {"projection": projection, "elapsed_years": world.elapsed_years, "image_base64": cached}
            if world.climate_cache is not None and _render_rust.can_render_rust(
                world,
                projection,
                view,
                orig_render_map_png=render_image._ORIG_RENDER_MAP_PNG,
                current_render_map_png=render_image._render_map_png,
            ):
                elapsed_years = world.elapsed_years
                snap = _render_rust.build_render_snapshot(
                    world,
                    projection,
                    view,
                    width,
                    height,
                    view_rotation,
                    show_mountains=show_mountains,
                    show_plains_plateaus=show_plains_plateaus,
                    smooth_sea_ice=smooth_sea_ice,
                    soft_sea_ice_edge=soft_sea_ice_edge,
                )
        if snap is not None:
            # Permit taken only here, after the lock is released (see
            # _rust_render_permit): the snapshot is self-contained, so the
            # render needs no lock at all.
            with _rust_render_permit():
                png_bytes, _ = _render_rust.render_snapshot(snap, want_png=True, want_rgb=False)
            assert png_bytes is not None
            return {
                "projection": projection,
                "elapsed_years": elapsed_years,
                "image_base64": base64.b64encode(png_bytes).decode("ascii"),
            }

    with session.lock:
        world = _require_world(session)
        custom_options = show_mountains or show_plains_plateaus or not smooth_sea_ice or not soft_sea_ice_edge
        cached = _admin_preview(session, projection, view, width, height, view_rotation, custom_options)
        if cached is None:
            cached = render_image.render_png_base64(
                world, projection, view, width, height, view_rotation, show_mountains, show_plains_plateaus,
                smooth_sea_ice, soft_sea_ice_edge,
            )
        return {"projection": projection, "elapsed_years": world.elapsed_years, "image_base64": cached}


def _admin_preview(session, projection, view, width, height, rotation, has_relief_overlays) -> str | None:
    if not (_hosted_worker and session.is_public and projection == public_view.GUEST_PROJECTION
            and view == _viewer_view(session) and not has_relief_overlays
            and np.array_equal(rotation, _viewer_rotation(session))):
        return None
    entry = session.public_renders.get(session.feed.revision(), (view, width, height))
    if entry is None:
        entry = _disk_viewer_image(session, view, width, height)
    return None if entry is None else entry["image_base64"]


def _globe_payload(
    world: World, world_id: str, field: str, smooth_sea_ice: bool, soft_sea_ice_edge: bool,
    terrain_relief: bool = False,
) -> bytes:
    """`/globe`'s binary mesh for `world`; the caller holds the session lock (or the run does)."""
    started = time.perf_counter()
    mesh = globe_mesh.globe_mesh(world)
    meshed = time.perf_counter()
    attributes = globe_mesh.field_attributes(
        world, mesh, field, smooth_sea_ice=smooth_sea_ice, soft_sea_ice_edge=soft_sea_ice_edge,
        terrain_relief=terrain_relief,
    )
    sampled = time.perf_counter()
    payload = globe_mesh.encode(world, field, mesh, attributes, world_id=world_id)
    encoded = time.perf_counter()
    _logger.debug(
        "globe %s field=%s: mesh %.0f ms, attributes %.0f ms, encode %.0f ms, %d bytes",
        world_id, field, 1e3 * (meshed - started), 1e3 * (sampled - meshed), 1e3 * (encoded - sampled), len(payload),
    )
    return payload


@app.get("/worlds/{world_id}/globe")
def globe(
    world_id: str, field: str = "elevation", smooth_sea_ice: bool = True, soft_sea_ice_edge: bool = True,
    terrain_relief: bool = False,
) -> Response:
    """The tessellated views' mesh: the node triangulation plus `field`'s per-vertex values, in
    globe_mesh's binary container (docs/api-reference.md). The browser colours and rotates it,
    so a rotation needs no new request. `400` for an unknown field, `404` before generate.

    Holds the session lock like `render`: the collect_all_* passes would race a step."""
    session = _session_or_404(world_id)
    if field not in globe_mesh.FIELDS:
        raise HTTPException(status_code=400, detail=f"unknown globe field {field!r}; choices are {globe_mesh.FIELDS}")
    with session.lock:
        world = _require_world(session)
        payload = _globe_payload(world, world_id, field, smooth_sea_ice, soft_sea_ice_edge, terrain_relief)
    return Response(content=payload, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@app.get("/worlds/{world_id}/map-layers")
def map_layers(world_id: str, layers: str) -> dict:
    """The tessellated views' climate and motion layers as data in the world's own frame
    (map_layer_data.py), so the browser can rotate them with the mesh (#1179). `layers` is a
    comma-separated list. `400` for an unknown layer, `404` before generate."""
    session = _session_or_404(world_id)
    wanted = {name for name in layers.split(",") if name}
    if not wanted or wanted.difference(map_layer_data.LAYERS):
        raise HTTPException(status_code=400, detail=f"unknown map layers {layers!r}; choices are {map_layer_data.LAYERS}")
    with session.lock:
        return map_layer_data.layer_data(_require_world(session), wanted)


@app.get("/worlds/{world_id}/cross-section")
def cross_section(
    world_id: str,
    plane_angle_deg: float = 0.0,
    position_index: int = 0,
    width: int = 1100,
    height: int = 611,
    show_boundaries: bool = False,
    show_faults: bool = False,
    show_plumes: bool = False,
) -> dict:
    """Render one surface-sampled section for the shallow mantle view (#360).

    The image uses existing per-column crust/lithosphere thicknesses and an illustrative
    geotherm; the mantle below modeled lithosphere is schematic. `404` if no world exists.
    """
    session = _session_or_404(world_id)
    with session.lock:
        world = _require_world(session)
        if not -90.0 <= plane_angle_deg <= 90.0:
            raise HTTPException(status_code=400, detail="plane_angle_deg must be in [-90, 90]")
        if not 0 <= position_index < 120:
            raise HTTPException(status_code=400, detail="position_index must be in [0, 119]")
        if not (1 <= width <= MAX_RENDER_DIMENSION_PX and 1 <= height <= MAX_RENDER_DIMENSION_PX):
            raise HTTPException(status_code=400, detail=f"width/height must be in [1, {MAX_RENDER_DIMENSION_PX}]")
        try:
            _, result = cross_section_view.render_png_base64(
                world, plane_angle_deg, position_index, width, height,
                show_boundaries=show_boundaries, show_faults=show_faults,
                show_plumes=show_plumes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    return result


def _record_animation_progress(session, payload: dict) -> None:
    """Persist one completed animation frame's recovery record next to the world
    checkpoint (#638). Same contract as _checkpoint_world: skipped without a store,
    logged rather than raised on failure -- a recording must never die because its
    bookkeeping did."""
    store = session.checkpoint_store
    if store is None or session.deleted:
        return
    try:
        store.save_animation_progress(payload)
    except Exception:  # noqa: BLE001 -- see _checkpoint_world's own comment
        _logger.exception("checkpoint: couldn't save animation progress")


def _clear_animation_progress(session) -> None:
    """Forget a finished run's recovery record: its video exists, so there is
    nothing left to recover (#638). Same skip/log contract as _checkpoint_world."""
    store = session.checkpoint_store
    if store is None or session.deleted:
        return
    try:
        store.clear_animation_progress()
    except Exception:  # noqa: BLE001 -- see _checkpoint_world's own comment
        _logger.exception("checkpoint: couldn't clear animation progress")


# While one animation step (and its frame's render) runs, the stream sends a heartbeat this often so
# the client's idle watchdog (3 minutes) doesn't mistake a slow step on a mature world for a dead
# server. The generator can only yield between steps, so a step longer than the watchdog
# went silent (#801).
ANIMATION_KEEPALIVE_INTERVAL_S = 30.0
# ...but only while the run is visibly moving. A step whose phase hasn't changed for this long is
# treated as hung: the keepalives stop and the watchdog reports it, rather than hiding it forever.
ANIMATION_KEEPALIVE_STALL_LIMIT_S = 30 * 60.0


def _next_animation_message(session, world, animation, last_frame: int, total: int, pool, boundary=None):
    """Advance `animation` one message on a worker thread, yielding a heartbeat line every
    ANIMATION_KEEPALIVE_INTERVAL_S while it runs (#801), and return the message (None once the
    animation has finished) -- use as `message = yield from ...`. `pool` is the run's one
    single-worker executor, so every step and the native encoder stay on one thread. The caller holds the session lock
    throughout, as for its other heartbeats. If the consumer closes the stream
    mid-wait, this waits for the worker first, so the caller never closes or releases the world
    under a step still running (the same guarantee as `trace.run_traced`)."""
    future = pool.submit(next, animation, None)
    seen_phase = None
    changed_at = time.monotonic()
    try:
        while True:
            try:
                return future.result(timeout=ANIMATION_KEEPALIVE_INTERVAL_S)
            except concurrent.futures.TimeoutError:
                pass
            phase = session.runner.phase() if session.runner is not None else None
            now = time.monotonic()
            if phase != seen_phase:
                seen_phase, changed_at = phase, now
            if now - changed_at >= ANIMATION_KEEPALIVE_STALL_LIMIT_S:
                continue
            hb_elapsed = world.elapsed_years
            if boundary is not None and last_frame < boundary[0]:
                hb_elapsed = min(hb_elapsed, boundary[1])
            yield json.dumps({
                "type": "heartbeat",
                "frame": min(last_frame + 1, total),
                "total": total,
                "elapsed_years": hb_elapsed,
            }) + "\n"
    finally:
        concurrent.futures.wait([future])


def _animate_step(session: WorldSession, world: World, years: float) -> None:
    """One animation step, publishing its phase labels for the recording tab's overlay and for
    /view's viewers (#801); `_publishing_phases` is defined with the run loop below."""
    with _publishing_phases(session, world):
        _step_world(session, world, years)


def _record_frame_checkpoint_locked(session, world, anim_spec: dict, frame: int) -> None:
    """Persist world checkpoint, recovery sidecar, and viewer feed at one exact whole-frame boundary."""
    watched = session.feed.has_waiters()
    if _hosted_worker:
        session.checkpoint_dirty = True
        session.public_renders.clear()
        session.feed.publish(world)
    # The sidecar must never get ahead of the checkpoint: if this frame's
    # world save failed, recovery keeps pointing at the older checkpointed
    # frame (resuming may redo a little work, but never silently skips any).
    if _checkpoint_world(session):
        _record_animation_progress(session, {**anim_spec, "completed_frames": frame})
    if not _hosted_worker:
        session.public_renders.clear()
        session.feed.publish(world)
    if watched:
        _prerender_viewer_image(session)


def _animate_message_line(
    session,
    world,
    message,
    last_frame,
    anim_spec: dict,
    *,
    job_id: str | None = None,
    seconds_per_step: float | None = None,
    already_checkpointed: bool = False,
):
    """Folds one stream_animation_mp4 message into its NDJSON line plus stream state.

    Returns `(line, last_frame, completed)`. A progress line checkpoints the world
    first (unless already checkpointed at the frame boundary for pipelined Rust
    renders, #1039) -- each frame ends on a whole step, so a run that ends badly
    later still keeps the frames before it -- and records the frame in the recovery
    sidecar (#638). Split out of animate() so that function stays under the complexity cap."""
    if message[0] == "heartbeat":
        _, frame, total, elapsed_years = message
        return json.dumps({
            "type": "heartbeat",
            "frame": frame,
            "total": total,
            "elapsed_years": elapsed_years,
        }) + "\n", last_frame, False
    if message[0] == "frame_ready":
        _, index, total, elapsed_years = message
        return json.dumps({
            "type": "frame_ready", "frame": index, "total": total, "elapsed_years": elapsed_years,
        }) + "\n", last_frame, False
    if message[0] == "progress":
        _, frame, total, frame_png, elapsed_years = message
        if not already_checkpointed:
            _record_frame_checkpoint_locked(session, world, anim_spec, frame)
        stats_snap = next(
            (s for s in reversed(world.stats_history) if s.get("elapsed_years") == elapsed_years),
            world.stats_history[-1] if world.stats_history else None,
        )
        progress_payload = {
            "type": "progress",
            "frame": frame,
            "total": total,
            "elapsed_years": elapsed_years,
            # Each frame's step_fn call already records a stats.py snapshot onto
            # World.stats_history (see World.record_stats, called from step_world)
            # -- ride the matching one along here so the Stats panel updates live
            # even when parallel_render pipelines the next step ahead (#155, #1033).
            "stats": stats_snap,
        }
        if frame_png is not None:  # client-rendered frames carry no image: the tab drew it (#1166)
            progress_payload["image_base64"] = base64.b64encode(frame_png).decode("ascii")
        if seconds_per_step is not None:
            progress_payload["seconds_per_step"] = seconds_per_step
        return json.dumps(progress_payload) + "\n", frame, False
    _, mp4_bytes, stopped_early, *failure = message
    error = failure[0] if failure else None
    if _hosted_worker and not error:
        # Stop can leave whole steps beyond the final encoded frame. Commit
        # those steps before sending done, which the client may disconnect on.
        _world_changed(session)
    # Keep the last whole-frame checkpoint when a step may have failed partway.
    if not error:
        _clear_animation_progress(session)
    done_payload = {
        "type": "done",
        "mime": "video/mp4",
        "video_base64": base64.b64encode(mp4_bytes).decode("ascii"),
        "stopped_early": stopped_early,
        "error": error,
        **_summary(session, world),
    }
    if job_id is not None:
        done_payload["job_id"] = job_id
    return json.dumps(done_payload) + "\n", last_frame, not bool(error)


def _consume_animation_step(gen, job: animation_job.AnimationJob):
    """Drain `_next_animation_message`, forwarding keepalive ticks to `job`."""
    while True:
        try:
            heartbeat_line = next(gen)
        except StopIteration as stop:
            return stop.value
        job.publish_heartbeat(heartbeat_line)


def _make_animation_preview_callback(job: animation_job.AnimationJob, total_frames: int):
    """Build intermediate preview callback for `stream_animation_mp4` (#1033, #1039)."""

    def _on_preview(
        png_bytes: bytes,
        elapsed_years: float,
        stats_snapshot: dict | None,
        rate: float | None,
    ) -> None:
        preview_payload: dict = {
            "type": "preview",
            "frame": job.frame(),
            "total": total_frames,
            "image_base64": base64.b64encode(png_bytes).decode("ascii"),
            "elapsed_years": elapsed_years,
            "stats": stats_snapshot,
        }
        if rate is not None:
            preview_payload["seconds_per_step"] = rate
        job.publish_preview(
            json.dumps(preview_payload) + "\n",
            elapsed_years=elapsed_years,
            seconds_per_step=rate,
        )

    return _on_preview


def _animation_spec(req: AnimateRequest) -> dict:
    """The run's static parameters, as the recovery sidecar records them (#638)."""
    spec = {
        "total_frames": req.num_frames,
        "steps_per_frame": req.steps_per_frame,
        "step_years": req.step_years,
        "projection": req.projection,
        "view": req.view,
        "width": req.width,
        "height": req.height,
    }
    if req.client_render is not None:
        spec["client_render"] = req.client_render.params()
    return spec


def _make_animation_stream(session, world, req: AnimateRequest, view_rotation, job, on_preview, on_frame_boundary):
    """The run's message generator: server-rendered frames, or a tessellated view's
    browser-rendered ones (#1166). Both yield the shapes `_animate_message_line` folds."""
    step_fn = lambda w, y: _animate_step(session, w, y)  # noqa: E731
    if req.client_render is not None and job.exchange is not None:
        layers = req.client_render
        field = TESSELLATED_VIEW_FIELDS[req.view]
        return client_animation.stream_client_rendered_animation(
            world, job.exchange,
            lambda: _client_frame_snapshot(world, session.world_id, field, layers),
            req.step_years, req.steps_per_frame, req.num_frames,
            step_fn=step_fn, stop_event=job.stop_event,
            on_step_timing=job.set_seconds_per_step, on_frame_boundary=on_frame_boundary,
        )
    return render_image.stream_animation_mp4(
        world, req.projection, req.view, req.width, req.height, view_rotation,
        req.step_years, req.steps_per_frame, req.num_frames,
        step_fn=step_fn, stop_event=job.stop_event, on_preview=on_preview,
        on_step_timing=job.set_seconds_per_step, on_frame_boundary=on_frame_boundary,
    )


def _run_animation_worker(
    session: WorldSession,
    req: AnimateRequest,
    view_rotation,
    job: animation_job.AnimationJob,
) -> None:
    """Execute an animation on a background thread independent of HTTP disconnects (#1033)."""
    acquired = False
    completed = False
    done_payload: tuple[str, bool, str | None, float] | None = None
    error_payload: tuple[str, str] | None = None
    try:
        session.lock.acquire()
    except BaseException:
        session.finish_animation_operation(job.finish_empty)
        raise
    acquired = True
    try:
        last_frame = 0
        if session.deleted:
            return
        animation = None
        pool = None
        try:
            _hydrate_locked(session)
            world = _require_world(session)
            on_preview = (
                _make_animation_preview_callback(job, req.num_frames)
                if req.preview_intermediate_steps
                else None
            )

            anim_spec = _animation_spec(req)
            boundary = [0, 0.0]

            def _on_frame_boundary(frame_num: int, boundary_elapsed: float) -> None:
                boundary[0] = frame_num
                boundary[1] = boundary_elapsed
                _record_frame_checkpoint_locked(session, world, anim_spec, frame_num)
                _apply_pending_controls_locked(session, world)

            animation = _make_animation_stream(
                session, world, req, view_rotation, job, on_preview, _on_frame_boundary
            )
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="animate-step")
            while True:
                step_gen = _next_animation_message(
                    session, world, animation, last_frame, req.num_frames, pool, boundary=boundary
                )
                message = _consume_animation_step(step_gen, job)
                if message is None:
                    break
                step_rate = job.seconds_per_step()
                already_checkpointed = message[0] == "progress" and message[1] <= boundary[0]
                line, last_frame, completed = _animate_message_line(
                    session,
                    world,
                    message,
                    last_frame,
                    anim_spec,
                    job_id=job.job_id,
                    seconds_per_step=step_rate,
                    already_checkpointed=already_checkpointed,
                )
                if message[0] == "heartbeat":
                    job.publish_heartbeat(line, elapsed_years=message[3], seconds_per_step=step_rate)
                    continue
                if message[0] == "frame_ready":
                    job.publish_frame_ready(line, frame=message[1])
                    continue
                if message[0] == "done":
                    _, _, stopped_early, *failure = message
                    err = failure[0] if failure else None
                    done_payload = (line, stopped_early, err, world.elapsed_years)
                    break
                # Progress frame: release the lock while publishing so this
                # world's readers aren't starved.
                frame_elapsed = message[4]
                session.lock.release()
                acquired = False
                job.publish_progress(
                    line, frame=last_frame, elapsed_years=frame_elapsed, seconds_per_step=step_rate,
                )
                session.lock.acquire()
                acquired = True
                if not already_checkpointed:
                    _apply_pending_controls_locked(session, world)
        except Exception as exc:  # noqa: BLE001 -- status is already 200, so surface it as a data line
            _logger.exception(
                "animation stream failed at frame %s/%s (projection=%s view=%s size=%sx%s steps_per_frame=%s)",
                last_frame,
                req.num_frames,
                req.projection,
                req.view,
                req.width,
                req.height,
                req.steps_per_frame,
            )
            detail = f"{type(exc).__name__}: {exc}"
            error_payload = (json.dumps({"type": "error", "detail": detail}) + "\n", detail)
        finally:
            if animation is not None:
                animation.close()
            if pool is not None:
                pool.shutdown(wait=False)
    finally:
        try:
            if acquired:
                if session.world is not None:
                    # Atomically close queue admission before the final drain so no POST /controls
                    # can enqueue after this drain and get stranded (#1033).
                    _apply_pending_controls_locked(session, session.world, close_queue=True)
                else:
                    session.drain_pending_controls(close_queue=True)
                if not (completed and _hosted_worker):
                    _world_changed(session, completed)
        finally:
            if acquired:
                session.lock.release()

            def _complete_job() -> None:
                if done_payload is not None:
                    line, stopped_early, err, elapsed = done_payload
                    job.finish_done(line, stopped_early=stopped_early, error=err, elapsed_years=elapsed)
                elif error_payload is not None:
                    line, detail = error_payload
                    job.finish_error(line, detail=detail)
                else:
                    job.finish_empty()

            session.finish_animation_operation(_complete_job)


def _client_render_summary(req: AnimateRequest) -> dict | None:
    """What a reattaching tab needs to render a client-rendered job's frames the same way."""
    if req.client_render is None:
        return None
    return {**req.client_render.params(), "width": req.width, "height": req.height, "rotation": req.rotation}


@app.post("/worlds/{world_id}/animate")
def animate(world_id: str, req: AnimateRequest) -> StreamingResponse:
    """The "File > Make Animation" action: starts a server-side background animation job
    and streams newline-delimited JSON progress while rendering an H.264/MP4 video of
    `view`/`projection`'s progress -- one frame for the world's current state plus
    `req.num_frames - 1` more, each `req.steps_per_frame` real steps of `req.step_years`
    further along, with only the last of those steps rendered (see
    render_image.stream_animation_mp4). Disconnecting the HTTP client (e.g. a page refresh)
    does not stop the animation: the background job keeps running and a refreshed tab can
    reconnect via `GET /worlds/{world_id}/animate/stream` (#1033).

    **This permanently advances the world** by
    `(req.num_frames - 1) * req.steps_per_frame * req.step_years` years, the same as calling
    /worlds/{world_id}/step that many times -- not a side-effect-free preview. `404` if no
    world has been generated yet, `503` if a generation, step, or animation is already in
    progress."""
    session = _session_or_404(world_id)
    if req.projection not in projections.PROJECTIONS:
        raise HTTPException(status_code=400, detail=f"unknown projection {req.projection!r}")
    tessellated = req.view in TESSELLATED_VIEW_FIELDS
    if tessellated != (req.client_render is not None):
        raise HTTPException(
            status_code=400,
            detail="client_render is required for the tessellated views and invalid for the others",
        )
    if req.view not in render_image.VIEWS and not tessellated:
        raise HTTPException(status_code=400, detail=f"unknown view {req.view!r}; choices are {render_image.VIEWS}")
    if not (1 <= req.width <= MAX_RENDER_DIMENSION_PX and 1 <= req.height <= MAX_RENDER_DIMENSION_PX):
        raise HTTPException(status_code=400, detail=f"width/height must be in [1, {MAX_RENDER_DIMENSION_PX}]")
    if req.client_render is not None and not np.isfinite(req.client_render.globe_distance):
        raise HTTPException(status_code=400, detail="globe_distance must be finite")
    if not (1 <= req.num_frames <= MAX_ANIMATION_FRAMES):
        raise HTTPException(status_code=400, detail=f"num_frames must be in [1, {MAX_ANIMATION_FRAMES}]")
    if not 1 <= req.steps_per_frame <= MAX_STEPS_PER_FRAME:
        raise HTTPException(
            status_code=400, detail=f"steps_per_frame must be in [1, {MAX_STEPS_PER_FRAME}]"
        )
    _require_valid_step_years(req.step_years, field="step_years")
    view_rotation = _parse_view_rotation(req.rotation)

    initial_elapsed = session.world.elapsed_years if session.world is not None else (
        float(session.deferred_summary.get("elapsed_years", 0.0)) if session.deferred_summary else 0.0
    )
    job = animation_job.AnimationJob(
        total=req.num_frames,
        unbounded=req.unbounded,
        projection=req.projection,
        view=req.view,
        elapsed_years=initial_elapsed,
        client_render=_client_render_summary(req),
        exchange=client_animation.ClientFrameExchange(req.width, req.height) if tessellated else None,
    )
    sub = job.subscribe(replay_latest=False)

    # Atomically reserve the world and publish `job` under `_busy_lock` so an
    # overlapping step/generate/animation 503s, an uncollected MP4 409s, and
    # GET /run never observes busy without the animation job (#1033).
    refusal = session.begin_animation_operation(job)
    if refusal == "busy":
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
    if refusal == "pending_result":
        raise HTTPException(
            status_code=409,
            detail="a completed animation video is still waiting to be saved or discarded",
        )
    if refusal == "no_world":
        raise HTTPException(status_code=404, detail="no world generated yet")

    worker = threading.Thread(
        target=_run_animation_worker,
        args=(session, req, view_rotation, job),
        name=f"animate-{session.world_id[:8]}",
        daemon=True,
    )
    worker.start()

    return StreamingResponse(job.iter_stream_async(sub), media_type="application/x-ndjson")


@app.get("/worlds/{world_id}/animate/stream")
def animate_stream(world_id: str) -> StreamingResponse:
    """Reconnect to an in-progress or finished-but-uncollected background animation (#1033).

    Streams the same newline-delimited JSON protocol as `POST /worlds/{world_id}/animate`:
    immediately emits the latest progress frame if active (or the final `done`/`error` line
    if already finished), then forwards subsequent lines until completion. `404` when no
    animation job is active or waiting to be collected."""
    session = _session_or_404(world_id, hydrate=False)
    job = session.get_animation_job()
    if job is None:
        raise HTTPException(status_code=404, detail="no active or pending animation for this world")
    sub = job.subscribe(replay_latest=True)
    return StreamingResponse(job.iter_stream_async(sub), media_type="application/x-ndjson")


def _client_rendered_job(world_id: str) -> animation_job.AnimationJob:
    job = _session_or_404(world_id, hydrate=False).get_animation_job()
    if job is None or not job.is_active():
        raise HTTPException(status_code=404, detail="no active animation for this world")
    if job.exchange is None:
        raise HTTPException(status_code=409, detail="the active animation is rendered on the server")
    return job


@app.get("/worlds/{world_id}/animate/frames/{frame}")
def animate_frame_snapshot(world_id: str, frame: int) -> Response:
    """The data for one frame of a client-rendered (tessellated) recording: a u32 little-endian
    mesh length, the `/globe` mesh, then the enabled line layers as JSON. `404` if the frame
    isn't waiting to be rendered (never published, or already encoded); `409` if the active
    animation is rendered on the server (#1166)."""
    job = _client_rendered_job(world_id)
    assert job.exchange is not None
    snapshot = job.exchange.snapshot(frame)
    if snapshot is None:
        raise HTTPException(status_code=404, detail=f"frame {frame} is not waiting to be rendered")
    return Response(content=snapshot, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@app.post("/worlds/{world_id}/animate/frames/{frame}")
async def animate_frame_upload(world_id: str, frame: int, request: Request) -> dict:
    """Upload the browser's rendered PNG for `frame`. It must be exactly the job's width x
    height. Frames are encoded in order, out-of-order uploads wait for their predecessors, and
    repeating an upload of an encoded frame is a no-op (`200`), so two tabs can both render.
    `400` for a wrong-size or unreadable image, `404` for a frame that was never published."""
    job = _client_rendered_job(world_id)
    assert job.exchange is not None
    body = await request.body()
    try:
        accepted = await asyncio.to_thread(job.exchange.submit, frame, body)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"frame {frame} is not waiting to be rendered") from None
    except client_animation.FrameUploadError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok", "accepted": accepted}


@app.delete("/worlds/{world_id}/animate/result")
def animate_dismiss_result(world_id: str, job_id: str | None = None) -> dict:
    """Discard a finished animation's buffered MP4 after the user saves or dismisses it (#1033).

    No-op when no finished animation is present or `job_id` doesn't match; never clears an
    animation that is still running."""
    session = _session_or_404(world_id, hydrate=False)
    session.clear_finished_animation_job(job_id=job_id)
    return {"status": "ok"}


@app.post("/worlds/{world_id}/animate/stop")
def animate_stop(world_id: str) -> dict:
    """Signals an in-progress animation job (the "Stop" button while recording -- see App.tsx)
    to end cleanly after its current frame: the job still flushes the encoder and produces the
    video made so far. A no-op (still 200) if no animation is currently running or it already
    finished."""
    session = _session_or_404(world_id)
    session.animation_stop_event.set()
    job = session.get_animation_job()
    if job is not None:
        job.request_stop()
    return {"status": "ok"}


@app.get("/worlds/{world_id}/animate/recovery")
def animation_recovery(world_id: str) -> dict:
    """Reports an interrupted animation run's recoverable state (#638): the recovery
    sidecar's completed-frame count plus the run's static parameters, so the client
    can offer resuming the remaining frames from the checkpointed world instead of
    redoing the whole run. 404 when no interrupted run is on record (never recorded,
    already finished with a video, or already recovered); 503 while a run is still
    in progress on this world. Read-only: it never mutates the world or the sidecar
    (a resume clears it when the resumed run finishes)."""
    session = _session_or_404(world_id, hydrate=False)
    if session.operation_busy():
        raise HTTPException(status_code=503, detail="a generation, step, or animation is already in progress")
    store = session.checkpoint_store
    progress = store.load_animation_progress() if store is not None else None
    if progress is None:
        raise HTTPException(status_code=404, detail="no interrupted animation to recover")
    return progress


def _validate_controls_request(req: ControlsRequest) -> dict[str, float]:
    """Validate choice fields, time-step bounds, and tuning multipliers on a ControlsRequest."""
    choice_fields = (
        ("wind_model", req.wind_model, WIND_MODEL_CHOICES),
        ("fault_deformation_mode", req.fault_deformation_mode, FAULT_DEFORMATION_MODE_CHOICES),
        ("split_method", req.split_method, SPLIT_METHOD_CHOICES),
        ("ridge_push_form", req.ridge_push_form, torque.RIDGE_PUSH_FORMS),
        ("slab_drag_form", req.slab_drag_form, torque.SLAB_DRAG_FORMS),
        ("node_cloud_resample_mode", req.node_cloud_resample_mode, NODE_CLOUD_RESAMPLE_MODE_CHOICES),
        ("lake_stop_mode", req.lake_stop_mode, STOP_MODE_CHOICES),
        ("glacier_stop_mode", req.glacier_stop_mode, STOP_MODE_CHOICES),
    )
    for name, value, choices in choice_fields:
        if value is not None and value not in choices:
            raise HTTPException(status_code=400, detail=f"unknown {name} {value!r}; choices are {choices}")
    for name, value, (lo, hi) in (
        ("lake_step_years", req.lake_step_years, LAKE_STEP_YEARS_RANGE),
        ("glacier_step_years", req.glacier_step_years, GLACIER_STEP_YEARS_RANGE),
    ):
        if value is not None and (not np.isfinite(value) or value < lo or value > hi):
            raise HTTPException(status_code=400, detail=f"{name} must be in [{lo:g}, {hi:g}] (got {value})")
    for name, value in (
        ("lake_max_substeps", req.lake_max_substeps),
        ("glacier_max_substeps", req.glacier_max_substeps),
    ):
        if value is not None and value < 1:
            raise HTTPException(status_code=400, detail=f"{name} must be >= 1 (got {value})")
    tuning_updates = {name: getattr(req, name) for name in TUNING_MULTIPLIER_FIELDS if getattr(req, name) is not None}
    for name, value in tuning_updates.items():
        if not np.isfinite(value) or value < 0.0:
            raise HTTPException(status_code=400, detail=f"{name} must be finite and >= 0 (got {value})")
    return tuning_updates


def _apply_time_controls(world: World, req: ControlsRequest) -> None:
    """Apply optional lake/glacier substep and stop-mode updates (#999)."""
    if req.simulate_glacier_march is not None:
        world.simulate_glacier_march = req.simulate_glacier_march
    if req.lake_step_years is not None:
        world.lake_step_years = float(req.lake_step_years)
    if req.lake_stop_mode is not None:
        world.lake_stop_mode = req.lake_stop_mode
    if req.lake_max_substeps is not None:
        world.lake_max_substeps = int(req.lake_max_substeps)
    if req.glacier_step_years is not None:
        world.glacier_step_years = float(req.glacier_step_years)
    if req.glacier_stop_mode is not None:
        world.glacier_stop_mode = req.glacier_stop_mode
    if req.glacier_max_substeps is not None:
        world.glacier_max_substeps = int(req.glacier_max_substeps)


def _apply_controls_locked(
    session: WorldSession,
    world: World,
    req: ControlsRequest,
    tuning_updates: dict[str, float],
) -> dict:
    """Apply validated control updates to `world` and `session`; caller holds session.lock."""
    if req.sea_level_m is not None:
        # Sea level is eustatic now (see eustasy.py) -- the slider sets the conserved
        # ocean water volume to whatever floats the current hypsometry at this level,
        # rather than pinning sea_level_m directly (which the next step would re-solve away).
        eustasy.set_sea_level_via_water_budget(world, req.sea_level_m)
        world.node_hillshade_cache = None  # The new water level can float grounded ice.
    if req.solar_multiplier is not None:
        world.solar_multiplier = req.solar_multiplier
    if req.ice_age_period_years is not None:
        world.ice_age_period_years = max(0.0, float(req.ice_age_period_years))
    if req.simulate_plate_movement is not None:
        world.simulate_plate_movement = req.simulate_plate_movement
    if req.simulate_climate_biomes is not None:
        world.simulate_climate_biomes = req.simulate_climate_biomes
    _apply_time_controls(world, req)
    if req.wind_model is not None:
        world.wind_model = req.wind_model
    if req.fault_deformation_mode is not None:
        world.fault_deformation_mode = req.fault_deformation_mode
    if req.split_method is not None:
        if req.split_method == "rift_lines":
            try:
                rift_damage.RiftLineParams.with_overrides(world.rift_line_params)
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        world.split_method = req.split_method
    if req.ridge_push_form is not None:
        world.ridge_push_form = req.ridge_push_form
    if req.slab_drag_form is not None:
        world.slab_drag_form = req.slab_drag_form
    if req.age_force_column is not None:
        world.age_force_column = req.age_force_column
    if req.node_cloud_resample_mode is not None:
        world.node_cloud_resample_mode = req.node_cloud_resample_mode
    if req.debug_diagnostics is not None:
        world.debug_diagnostics = req.debug_diagnostics
    for name, value in tuning_updates.items():
        setattr(world, name, float(value))
    world.climate_cache = climate.compute_climate(world, *climate.grid_dimensions(world.climate_density))
    state = _controls_state(world)
    session.set_controls_snapshot(state)
    return state


def _apply_pending_controls_locked(
    session: WorldSession, world: World, *, close_queue: bool = False,
) -> bool:
    """Drain and apply any controls queued while an animation frame was running (#1033)."""
    pending = session.drain_pending_controls(close_queue=close_queue)
    if not pending:
        return False
    try:
        req = ControlsRequest(**pending)
        tuning_updates = _validate_controls_request(req)
        _apply_controls_locked(session, world, req, tuning_updates)
        return True
    except Exception:  # noqa: BLE001 -- queued control error must not crash an active animation
        _logger.exception("failed to apply queued animation controls")
        return False


@app.post("/worlds/{world_id}/controls")
def set_controls(world_id: str, req: ControlsRequest) -> dict:
    """Live-adjusts sea level, solar heat, ice-age frequency, the plate-movement/climate-biomes
    step toggles, the wind model, fault deformation mode, plate split method, and/or the
    geomorphic-budget tuning multipliers on the current world. When an animation is actively
    accepting queued edits on this world, changes are validated and cached on the server
    (`pending: true`) and applied cleanly once the current frame finishes rendering (#1033)."""
    session = _session_or_404(world_id)
    tuning_updates = _validate_controls_request(req)
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    queued, pending = session.try_queue_pending_controls(updates)
    if queued:
        base = session.get_controls_snapshot() or {}
        return {**base, **pending, "pending": True}
    with session.lock:
        _hydrate_locked(session)
        world = _require_world(session)
        state = _apply_controls_locked(session, world, req, tuning_updates)
        # Sea level and climate change what the viewer's renders show.
        _world_changed(session)
        return {**state, "pending": False}


@app.get("/worlds/{world_id}/controls")
def get_controls(world_id: str) -> dict:
    session = _session_or_404(world_id)
    job = session.get_animation_job()
    if job is not None and job.is_active():
        snap = session.get_controls_snapshot()
        if snap is not None:
            pending = session.get_pending_controls()
            return {**snap, **pending, "pending": bool(pending)}
    with session.lock:
        state = _controls_state(_require_world(session))
        session.set_controls_snapshot(state)
        return {**state, "pending": False}


def _controls_state(world: World) -> dict:
    return {
        "sea_level_m": world.sea_level_m,
        "solar_multiplier": world.solar_multiplier,
        "ice_age_period_years": world.ice_age_period_years,
        "simulate_plate_movement": world.simulate_plate_movement,
        "simulate_climate_biomes": world.simulate_climate_biomes,
        "simulate_glacier_march": world.simulate_glacier_march,
        "lake_step_years": world.lake_step_years,
        "lake_stop_mode": world.lake_stop_mode,
        "lake_max_substeps": world.lake_max_substeps,
        "glacier_step_years": world.glacier_step_years,
        "glacier_stop_mode": world.glacier_stop_mode,
        "glacier_max_substeps": world.glacier_max_substeps,
        "wind_model": world.wind_model,
        "fault_deformation_mode": world.fault_deformation_mode,
        "split_method": world.split_method,
        "ridge_push_form": world.ridge_push_form,
        "slab_drag_form": world.slab_drag_form,
        "age_force_column": world.age_force_column,
        "node_cloud_resample_mode": world.node_cloud_resample_mode,
        "debug_diagnostics": world.debug_diagnostics,
        **{name: getattr(world, name) for name in TUNING_MULTIPLIER_FIELDS},
    }


def _plates_payload(world: World) -> dict:
    overlaps = _plate_overlaps(world)
    return {
        "elapsed_years": world.elapsed_years,
        "plates": [_plate_summary(p, world, overlaps) for p in world.plates],
    }


@app.get("/worlds/{world_id}/plates")
def list_plates(world_id: str) -> dict:
    """Every plate's outline + metadata (point count, bounding ellipse) as JSON, for the
    "Plate Inspector" map mode -- unlike /worlds/{world_id}/render, the client renders this itself
    interactively rather than receiving a baked PNG. Un-rotated/true-frame throughout (no
    `rotation` param): the client applies its current view rotation only at draw time, same
    philosophy as climate/render-grid geometry (see docs/simulation-model/rendering-and-inspectors.md#rotating-the-view).
    `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    with session.lock:
        return _plates_payload(_require_world(session))


@app.get("/worlds/{world_id}/stats")
def get_stats(world_id: str) -> dict:
    """Aggregate physical/temperature/precipitation statistics for the Stats panel -- see
    stats.py. Stateless: recomputed fresh from the current world state every call. Separate
    from the actual recorded time series (see /worlds/{world_id}/stats_history / World.stats_history) --
    this is just the current instant, for a caller that only wants "right now" without paying
    for a full-history response. `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    with session.lock:
        return stats.compute_stats(world)


@app.get("/worlds/{world_id}/stats_history")
def get_stats_history(world_id: str) -> dict:
    """The full recorded stats time series (see World.stats_history) -- one compute_stats
    snapshot per generate/step, persisted on `World` itself (and so in every saved .mbworld,
    see persistence.py) rather than only kept in the frontend's own React state. The frontend
    calls this once after a Load (see App.tsx's handleWorldReplaced) to restore the Stats
    panel's history charts from a save, instead of the pre-history-persistence behaviour of
    just resetting them to empty. `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    # Under the lock: record_stats appends to stats_history at the end of every step,
    # so transposing it mid-step would read a torn list.
    with session.lock:
        world = _require_world(session)
        history = list(world.stats_history)
    return _columnar_stats_history(history)


def _columnar_stats_history(history: list[dict]) -> dict:
    """Transpose recorded stats snapshots into per-field arrays for compact transfer."""
    fields = list(dict.fromkeys(key for snapshot in history for key in snapshot))
    columns: dict[str, object] = {}
    for field in fields:
        values = [snapshot.get(field) for snapshot in history]
        # The stats breakdowns are maps whose keys repeat in every snapshot. Transpose those
        # too, so biome names and ledger categories are sent once for the whole time series.
        if any(isinstance(value, dict) for value in values) and all(
            value is None or isinstance(value, dict) for value in values
        ):
            map_keys = list(dict.fromkeys(key for value in values if isinstance(value, dict) for key in value))
            columns[field] = {
                "keys": map_keys,
                "columns": {
                    key: [value.get(key) if isinstance(value, dict) and key in value else None for value in values]
                    for key in map_keys
                },
                # 0 = null/missing, 1 = empty map, 2 = non-empty map.
                "states": [0 if value is None else 2 if value else 1 for value in values],
            }
        else:
            columns[field] = values
    return {"format": "columnar-v1", "length": len(history), "columns": columns}


@app.get("/worlds/{world_id}/plate_at")
def plate_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """Which plate owns the node nearest (lat_deg, lon_deg) -- the Plate Inspector's click
    hit-test. The client unprojects its click (through whatever view rotation is currently
    active) to a true lat/lon before calling this, so this endpoint itself never needs to
    know about rotation. `400` for non-finite input, `404` if no world has been generated
    yet."""
    world = _require_world(_session_or_404(world_id))
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    return {"plate_id": plates.nearest_plate_id(world.plates, query_xyz)}


# A click near a genuinely removed point should register as "there was something here" even
# though the click itself is unlikely to land exactly on the old node's position -- this is
# the same order of magnitude as gaps.CLUSTER_RADIUS_MULT's own line-spacing multiple, just
# expressed as a flat angular radius since /worlds/{world_id}/node_at has no single plate's spacing to
# scale against (a removed point's own owning plate may no longer even exist).
_REMOVED_POINT_MATCH_RAD = 0.02  # ~127 km at PLANET_RADIUS_KM


@app.get("/worlds/{world_id}/node_at")
def node_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """The "Added/Removed Points" (`nodeAge`) debug view's click-to-inspect popup: the single
    live surface node nearest (lat_deg, lon_deg) -- its owning plate, plate-local
    `phi`/`theta`, elevation, and `node_created_years` -- plus, independently, the nearest
    `World.removed_points_log` entry if one sits within `_REMOVED_POINT_MATCH_RAD` of the
    click (a removed point has no live node to report instead, so this is reported alongside,
    not merged with, whatever live node was also found).

    Unlike `/worlds/{world_id}/sample_at` (which reads the climate grid), this reports the actual nearest
    node's own plate-local coordinates -- recovered by inverse-transforming its world position
    through its owning plate's frame, which round-trips exactly to the value the node was
    created with (see geometry.py's module docstring for the phi/theta convention). `node` is `null` if no world has any live nodes yet (shouldn't happen via the
    API, but see `plates.nearest_node_index`'s own docstring). `400` for non-finite input,
    `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    with session.lock:
        node_info = None
        idx = plates.nearest_node_index(world.plates, query_xyz)
        if idx is not None:
            points, elevation, owner = plates.collect_all_points(world.plates)
            plate_id = int(owner[idx])
            plate = next((p for p in world.plates if p.plate_id == plate_id), None)
            if plate is not None:
                phi, theta = geometry.xyz_to_latlon(geometry.to_local(plate.frame, points[idx]))
                created = plates.collect_all_node_created_years(world.plates)
                node_info = {
                    "plate_id": plate_id,
                    "phi": float(phi),
                    "theta": float(theta),
                    "elevation_m": float(elevation[idx]),
                    "node_created_years": float(created[idx]),
                }

        removed_info = None
        if world.removed_points_log:
            removed_xyz = np.array([point for point, _, _ in world.removed_points_log])
            dist_rad = geometry.angular_distance(removed_xyz, query_xyz)
            best = int(np.argmin(dist_rad))
            if dist_rad[best] < _REMOVED_POINT_MATCH_RAD:
                _, removed_years, removed_plate_id = world.removed_points_log[best]
                removed_info = {
                    "removed_years": float(removed_years),
                    "plate_id": int(removed_plate_id),
                    "distance_rad": float(dist_rad[best]),
                }

    return {"lat_deg": lat_deg, "lon_deg": lon_deg, "node": node_info, "removed": removed_info}


def _surface_point_summary(plate: plates.Plate, point_index: int) -> dict:
    """The Points-view payload for one node: its real plate-local coordinates, authoritative
    surface fields, and world position (`point_xyz`, for the map highlight)."""
    nodes = plate.surface_nodes("elevation", "node_created_years")
    point_index = max(0, min(point_index, len(nodes.world_xyz) - 1))
    phi, theta = geometry.xyz_to_latlon(nodes.local_xyz[point_index])
    return {
        "plate_id": plate.plate_id,
        "point": {
            "phi": float(phi),
            "theta": float(theta),
            "elevation_m": float(nodes.fields["elevation"][point_index]),
            "node_created_years": float(nodes.fields["node_created_years"][point_index]),
        },
        "point_xyz": [float(value) for value in nodes.world_xyz[point_index]],
    }


def _surface_node_summary(plate, flat_index: int) -> dict:
    """Representation-neutral inspector payload for one current surface node."""
    nodes = plate.surface_nodes("elevation", "node_created_years")
    if not 0 <= flat_index < len(nodes.world_xyz):
        raise IndexError("surface node index out of range")
    return {
        "plate_id": plate.plate_id,
        # Decimal strings, not JSON numbers: the hash word spans uint64 and would lose
        # precision in a browser's IEEE-754 Number before being sent back to the lookup API.
        "node_id": [str(int(word)) for word in nodes.node_ids[flat_index]],
        "topology_revision": plate.topology_revision,
        "geometry_revision": plate.geometry_revision,
        "local_xyz": [float(value) for value in nodes.local_xyz[flat_index]],
        "world_xyz": [float(value) for value in nodes.world_xyz[flat_index]],
        "area_m2": float(nodes.area_m2[flat_index]),
        "area_is_exact": nodes.area_is_exact,
        "elevation_m": float(nodes.fields["elevation"][flat_index]),
        "node_created_years": float(nodes.fields["node_created_years"][flat_index]),
    }


def _parse_node_id_word(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="node ID words must be decimal uint64 strings") from exc
    if not 0 <= parsed < 2**64:
        raise HTTPException(status_code=400, detail="node ID words must be decimal uint64 strings")
    return parsed


@app.get("/worlds/{world_id}/surface_node")
def surface_node(world_id: str, plate_id: int, node_id_hi: str, node_id_lo: str) -> dict:
    """Look up a live node by its storage-neutral current surface address."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    with session.lock:
        plate = next((p for p in world.plates if p.plate_id == plate_id), None)
        if plate is None:
            raise HTTPException(status_code=404, detail=f"no plate {plate_id}")
        flat_index = plate.node_index_for_id(
            (_parse_node_id_word(node_id_hi), _parse_node_id_word(node_id_lo))
        )
        if flat_index is None:
            raise HTTPException(status_code=404, detail="node is not live on this plate")
        return _surface_node_summary(plate, flat_index)


@app.get("/worlds/{world_id}/elevation_point_at")
def elevation_point_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """The "Points" (`platesDetail`) debug view's click-to-inspect: the nearest terrain node
    (see `_surface_point_summary`). `400` for non-finite input, `404` if no world has been
    generated yet or no plate has any live nodes."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    with session.lock:
        idx = plates.nearest_node_index(world.plates, query_xyz)
        if idx is None:
            raise HTTPException(status_code=404, detail="world has no live nodes")
        points, _elevation, owner = plates.collect_all_points(world.plates)
        plate_id = int(owner[idx])
        plate = next((p for p in world.plates if p.plate_id == plate_id), None)
        if plate is None:
            raise HTTPException(status_code=404, detail="owning plate not found")
        tree = plate.get_node_kdtree()
        if tree is None:
            raise HTTPException(status_code=404, detail="owning plate has no live nodes")
        _distance, point_index = tree.query(points[idx])
        return _surface_point_summary(plate, int(point_index))


def _fault_summary(fault, plate, other_plate_tree) -> dict:
    """One fault's inspector payload -- trace in true world coords (rounded like
    `_plate_summary`'s points), plus its type/motion/age metadata and how far the trace
    midpoint currently sits from the nearest cross-plate boundary node."""
    trace = faults.fault_world_points(fault, plate)
    mid = trace[len(trace) // 2]
    if other_plate_tree is not None:
        dist_rad = float(other_plate_tree.query(mid)[0])
    else:
        dist_rad = 0.0
    lifespan = float(fault.lifespan_myr)
    return {
        "fault_id": fault.fault_id,
        "plate_id": fault.plate_id,
        "kind": fault.kind,
        "trace": _round_coords(trace),
        "active": bool(fault.active),
        # A boundary fault (see faults.generate_boundary_faults) is regenerated every step
        # tracking its plate-boundary segment -- no age / lifespan / scar.
        "boundary": bool(getattr(fault, "boundary", False)),
        "slip_rate_m_per_myr": round(float(fault.slip_rate_m_per_myr), 1),
        "cumulative_offset_m": round(float(fault.cumulative_offset_m), 1),
        "age_myr": round(float(fault.age_myr), 2),
        "lifespan_myr": None if not np.isfinite(lifespan) else round(lifespan, 2),
        "dip_deg": round(float(fault.dip_deg), 1),
        "length_km": round(float(fault.length_km()), 1),
        "set_id": fault.set_id,
        "system_id": fault.system_id,
        "birth_distance_from_boundary_km": round(float(fault.birth_distance_from_boundary_km), 1),
        "distance_from_boundary_km": round(float(dist_rad) * mantle.PLANET_RADIUS_KM, 1),
    }


def _fault_system_summary(system, plate) -> dict:
    """One fault system's inspector payload -- its master lineament in true world coords,
    plus the belt-scale metadata. The strand `Fault`s carry `system_id` and are returned in
    the same `faults` list."""
    master = faults.system_world_points(system, plate)
    return {
        "system_id": system.system_id,
        "plate_id": system.plate_id,
        "kind": system.kind,
        "trace": _round_coords(master),
        "active": bool(system.active),
        "length_km": round(float(system.length_km), 1),
        "age_myr": round(float(system.age_myr), 2),
        "lifespan_myr": round(float(system.lifespan_myr), 2),
    }


def _other_plate_trees(world: World) -> dict:
    """plate_id -> cKDTree over every *other* plate's nodes, so a fault's distance to the
    nearest cross-plate boundary is one query. Built once per /worlds/{world_id}/faults call."""
    collected = plates.collect_all_points(world.plates)
    if collected is None:
        return {}
    points, _, owner = collected
    trees: dict[int, cKDTree] = {}
    for pid in {p.plate_id for p in world.plates}:
        mask = owner != pid
        trees[pid] = cKDTree(points[mask]) if np.any(mask) else None
    return trees


@app.get("/worlds/{world_id}/faults")
def list_faults(world_id: str) -> dict:
    """Every intraplate fault line (see faults.py) as plain JSON, for the "Fault Line
    Inspector" map mode -- same philosophy as /worlds/{world_id}/plates: un-rotated/true-frame, the
    client renders and drives interaction itself. `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    with session.lock:
        by_id = {p.plate_id: p for p in world.plates}
        trees = _other_plate_trees(world)
        summaries = [
            _fault_summary(fault, by_id[fault.plate_id], trees.get(fault.plate_id))
            for fault in (*world.faults, *world.boundary_faults)
            if fault.plate_id in by_id
        ]
        systems = [
            _fault_system_summary(system, by_id[system.plate_id])
            for system in world.fault_systems
            if system.plate_id in by_id
        ]
        return {"elapsed_years": world.elapsed_years, "faults": summaries, "fault_systems": systems}


@app.get("/worlds/{world_id}/earthquakes")
def list_earthquakes(world_id: str) -> dict:
    """Recent earthquakes (see faults.Earthquake / faults._generate_earthquakes) as plain
    JSON, for the fading epicentre overlay in the "Fault lines" view. The backend prunes this
    list after faults.EARTHQUAKE_RETAIN_MYR, so it only ever holds the last few Myr. `404` if
    no world has been generated yet."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    with session.lock:
        elapsed = world.elapsed_years
        quakes = [
            {
                "earthquake_id": q.earthquake_id,
                "fault_id": q.fault_id,
                "plate_id": q.plate_id,
                "kind": q.kind,
                "epicenter": _round_coords(np.asarray(q.epicenter_world)),
                "magnitude": round(float(q.magnitude), 2),
                "age_myr": round((elapsed - q.birth_years) / 1e6, 3),
                "birth_years": q.birth_years,
                "trigger": getattr(q, "trigger", faults.TRIGGER_TECTONIC),
            }
            for q in world.earthquakes
        ]
        return {"elapsed_years": elapsed, "earthquakes": quakes}


@app.get("/worlds/{world_id}/volcanoes")
def list_volcanoes(world_id: str) -> dict:
    """Every current volcano node (see volcanism.py / elevation_lines.is_volcano) as plain
    JSON, for the "Plates & Faults" view's overlay -- un-rotated/true-frame world positions,
    the client projects and draws them itself. `active` is true while the node still has
    eruption potential (`volcano_active_years_remaining > 0`). `404` if no world yet."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    with session.lock:
        collected = plates.collect_all_points(world.plates)
        if collected is None:
            return {"elapsed_years": world.elapsed_years, "volcanoes": []}
        points, _elev, _owner = collected
        is_volcano = plates.collect_all_is_volcano(world.plates)
        active_remaining = plates.collect_all_volcano_active_years_remaining(world.plates)
        idx = np.flatnonzero(is_volcano)
        volcanoes = [
            {"position": _round_coords(points[i]), "active": bool(active_remaining[i] > 0)}
            for i in idx
        ]
        return {"elapsed_years": world.elapsed_years, "volcanoes": volcanoes}


@app.get("/worlds/{world_id}/fault_at")
def fault_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """Which fault trace is nearest (lat_deg, lon_deg), or `null` if none is within a small
    threshold -- the Fault Line Inspector's click hit-test. Same true-frame / finite-input
    contract as `/worlds/{world_id}/plate_at`."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    with session.lock:
        by_id = {p.plate_id: p for p in world.plates}
        threshold_rad = 120.0 / mantle.PLANET_RADIUS_KM
        best_id = None
        best_dist = threshold_rad
        for fault in world.faults:
            plate = by_id.get(fault.plate_id)
            if plate is None:
                continue
            trace = faults.fault_world_points(fault, plate)
            d = float(np.min(np.arccos(np.clip(trace @ query_xyz, -1.0, 1.0))))
            if d < best_dist:
                best_dist = d
                best_id = fault.fault_id
    return {"fault_id": best_id}


@app.get("/worlds/{world_id}/sample_at")
def sample_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """Sample terrain and surface climate in the unrotated frame, including D6/D7 ice."""
    session = _session_or_404(world_id)
    world = _require_world(session)
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    with session.lock:
        surface = render_image.sample_surface_at(world, lat_deg, lon_deg)
    return {"lat_deg": lat_deg, "lon_deg": lon_deg, **surface}


@app.get("/worlds/{world_id}/rivers")
def list_rivers(world_id: str) -> dict:
    """Every distinct river network's path + endpoint metadata, plus the current coastline, as
    JSON, for the "River Inspector" map mode -- same philosophy as /worlds/{world_id}/plates: the client
    renders and drives this itself rather than receiving a baked PNG (see
    docs/simulation-model/hydrology.md#hydrology and docs/simulation-model/hydrology.md#river-inspector). Rivers are grouped fresh from
    the current world.hydrology_cache (see hydrology.group_rivers) on every call rather than
    persisted -- hydrology_cache itself is already at most one step stale by design (see
    World.hydrology_cache), and grouping it is cheap. `coastline_segments` is computed the
    same way and drawn server-side in the temperature/humidity/precipitation views (see
    coastline.py) -- included here too since this view has no other land/ocean cue at all
    (unlike those, it draws no filled backdrop). Both are `[]` before the first step
    (climate_cache/hydrology_cache are None until erosion.py runs once). Un-rotated/
    true-frame throughout, same as /worlds/{world_id}/plates. `404` if no world has been generated yet."""
    world = _require_world(_session_or_404(world_id))
    if world.hydrology_cache is None:
        return {"elapsed_years": world.elapsed_years, "rivers": [], **_empty_river_lines()}
    rivers = hydrology.group_rivers(world.hydrology_cache)
    return {
        "elapsed_years": world.elapsed_years,
        "rivers": [_river_summary(world.hydrology_cache, river, i) for i, river in enumerate(rivers)],
        "coastline_segments": _coastline_segments_json(world),
        "map_rivers": _map_rivers_json(world),
    }


@app.get("/worlds/{world_id}/river_at")
def river_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """Which river network owns the node nearest (lat_deg, lon_deg) -- the River Inspector's
    click hit-test, same pattern as /worlds/{world_id}/plate_at. `river_id` is an index into whatever
    /worlds/{world_id}/rivers returns for *this same step* (rivers are regrouped fresh every call, not
    given a persistent identity -- see hydrology.group_rivers), so the client should treat it
    as only meaningful against its most recent /worlds/{world_id}/rivers response. `400` for non-finite
    input, `404` if no world has been generated yet."""
    world = _require_world(_session_or_404(world_id))
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    if world.hydrology_cache is None:
        return {"river_id": None}
    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    rivers = hydrology.group_rivers(world.hydrology_cache)
    return {"river_id": hydrology.river_at(world.hydrology_cache, rivers, query_xyz)}


@app.get("/worlds/{world_id}/lakes")
def list_lakes(world_id: str) -> dict:
    """Every currently-visible lake's basin info, for the "Lake Inspector" map mode -- same
    "raw JSON, client renders it" philosophy as `/worlds/{world_id}/rivers`. A "lake" here means one
    connected component of `lake_depth > hydrology.LAKE_MIN_VISIBLE_DEPTH_M` nodes (see
    `hydrology.lake_components`) -- exactly what's drawn as standing water everywhere else in
    this codebase -- resolved back up to its own basin in `fields.lake_forest`, this step's
    already-resolved depression hierarchy (see `HydrologyFields.lake_forest`'s own docstring
    for why this must be the *same* tree `lakes.step_lakes` used, not a separately rebuilt
    one), so a lake that's currently the result of several original catchments merging
    together reports its own *current* outlet, not some interior saddle that's already
    flooded. Regrouped fresh from `world.hydrology_cache` on
    every call, same as `/worlds/{world_id}/rivers` -- `lake_id` is only meaningful against this same
    response, not a stable identity across steps. `coastline_segments` included for the same
    reason `/worlds/{world_id}/rivers` includes it: this view draws no filled backdrop of its own. Both are
    `[]` before the first step. `404` if no world has been generated yet."""
    world = _require_world(_session_or_404(world_id))
    fields = world.hydrology_cache
    if fields is None:
        return {"elapsed_years": world.elapsed_years, "lakes": [], "coastline_segments": []}
    forest = fields.lake_forest
    components = _lake_components_sorted(fields)
    rivers = hydrology.group_rivers(fields)
    river_by_node = _river_by_node(rivers)
    result = []
    for lake_id, members in enumerate(components):
        lake_obj = _smallest_lake_containing(forest, set(members.tolist()))
        if lake_obj is None:
            continue  # defensive only -- every wet node belongs to some catchment by construction
        result.append(_lake_basin_summary(fields, lake_obj, lake_id, rivers, river_by_node, is_lake=True))
    return {"elapsed_years": world.elapsed_years, "lakes": result, "coastline_segments": _coastline_segments_json(world)}


@app.get("/worlds/{world_id}/lake_at")
def lake_at(world_id: str, lat_deg: float, lon_deg: float) -> dict:
    """The Lake Inspector's click hit-test, resolving to whichever *basin* owns the node
    nearest `(lat_deg, lon_deg)` -- not just a currently-wet lake, so a click on ordinary dry
    land still returns "the basin nonetheless" (the user's own spec), including its lowest
    point, as long as that land actually drains into some enclosed catchment at all (see
    `kind` below). `400` for non-finite input, `404` if no world has been generated yet.

    `kind` is one of:
    - `"lake"` -- the node is currently flooded; `basin` is that connected lake's own info
      (`lake_id` set, matching the same node's `/worlds/{world_id}/lakes` entry for this same step).
    - `"basin"` -- dry land, but part of a real (possibly still-unresolved/endorheic) basin;
      `basin` is that basin's own leaf catchment info (`lake_id` is `None` -- a dry basin has
      no visible-lake identity to be stable against).
    - `"no_basin"` -- dry land whose own steepest-descent chain drains straight to the ocean
      without ever passing through a local minimum first -- an ordinary hillslope, never part
      of any basin (see lakes.py's own `_OCEAN_CATCHMENT`). `basin` is `null`.
    - `"ocean"` -- the nearest node is open ocean. `basin` is `null`.
    """
    world = _require_world(_session_or_404(world_id))
    if not (np.isfinite(lat_deg) and np.isfinite(lon_deg)):
        raise HTTPException(status_code=400, detail="lat_deg/lon_deg must be finite")
    fields = world.hydrology_cache
    if fields is None or len(fields.points) == 0:
        return {"kind": "no_basin", "basin": None}

    query_xyz = geometry.latlon_to_xyz(np.radians(lat_deg), np.radians(lon_deg))
    tree = cKDTree(fields.points)
    _, nearest = tree.query(query_xyz.reshape(1, 3), k=1)
    node_idx = int(nearest[0])

    if fields.is_ocean[node_idx]:
        return {"kind": "ocean", "basin": None}

    forest = fields.lake_forest
    leaf = _leaf_lakes_by_node(forest).get(node_idx)
    if leaf is None:
        return {"kind": "no_basin", "basin": None}

    rivers = hydrology.group_rivers(fields)
    river_by_node = _river_by_node(rivers)
    if fields.lake_depth[node_idx] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M:
        components = _lake_components_sorted(fields)
        lake_id, members = next((i, m) for i, m in enumerate(components) if node_idx in m.tolist())
        lake_obj = _smallest_lake_containing(forest, set(members.tolist())) or leaf
        basin = _lake_basin_summary(fields, lake_obj, lake_id, rivers, river_by_node, is_lake=True)
        return {"kind": "lake", "basin": basin}

    basin = _lake_basin_summary(fields, leaf, None, rivers, river_by_node, is_lake=False)
    return {"kind": "basin", "basin": basin}


@app.get("/worlds/{world_id}/stranded_basins")
def list_stranded_basins(world_id: str) -> dict:
    """Endorheic depressions whose floor sits below sea level and that have no drainage path
    to the ocean at all -- the "land-locked coastal pit" pathology from GitHub issue #122's
    coastal-speckle section, which the event log records but drowns in near-sea-level
    transient-pond churn (see docs/debugging/debug-ui.md). Read straight off this step's already-
    resolved depression hierarchy (`world.hydrology_cache.lake_forest`): a top-level basin
    with no known spill (`Lake.max_depth is None`) whose floor is below `world.sea_level_m`.
    `persisted_years`/`steps_seen` come from `world.stranded_basin_tracks`, the cross-step
    centroid-matched tracker `world.step_world` maintains (at most one step stale, same as
    `hydrology_cache` itself). `stranded_basins` is `[]` before the first step. `404` if no
    world has been generated yet."""
    world = _require_world(_session_or_404(world_id))
    fields = world.hydrology_cache
    if fields is None or len(fields.points) == 0:
        return {"elapsed_years": world.elapsed_years, "sea_level_m": world.sea_level_m, "stranded_basins": []}
    basins = stranded_basins.find_stranded_basins(
        fields.lake_forest, fields.elevation, fields.points, fields.lake_depth, world.sea_level_m
    )
    stranded_basins.enrich_with_persistence(basins, world.stranded_basin_tracks, world.elapsed_years)
    return {
        "elapsed_years": world.elapsed_years,
        "sea_level_m": world.sea_level_m,
        "stranded_basins": [_stranded_basin_summary(b) for b in basins],
    }


def _stranded_basin_summary(basin: stranded_basins.StrandedBasin) -> dict:
    return {
        "floor_elevation_m": round(basin.floor_elevation_m, 1),
        "depth_below_sea_level_m": round(basin.depth_below_sea_level_m, 1),
        "catchment_node_count": basin.catchment_node_count,
        "flooded_node_count": basin.flooded_node_count,
        "water_elevation_m": None if basin.water_elevation_m is None else round(basin.water_elevation_m, 1),
        "centroid_xyz": [round(c, _COORD_DECIMALS) for c in basin.centroid_xyz],
        "centroid_lat_deg": basin.centroid_lat_deg,
        "centroid_lon_deg": basin.centroid_lon_deg,
        "floor_xyz": [round(c, _COORD_DECIMALS) for c in basin.floor_xyz],
        "first_seen_years": basin.first_seen_years,
        "persisted_years": basin.persisted_years,
        "steps_seen": basin.steps_seen,
    }


@app.post("/worlds/{world_id}/export_hexgrid")
def export_hexgrid(world_id: str, req: ExportHexGridRequest) -> dict:
    """The "File > Export Hex Grid" action: tiles the sphere into a geodesic-icosahedron
    hex/pentagon dome (independent of the plate simulation's own node cloud -- see
    geodesic.py) at `req.frequency`, samples the current world's elevation/ocean/biome onto
    each tile, and returns the whole tiling as JSON for an external application (see
    docs/hex-export-format.md for the file format and the neighbor-finding pseudocode its
    own `neighbor_ids`/`corner_vertex_ids` fields back). `400` if `frequency` isn't one of
    `geodesic.FREQUENCY_CHOICES`, `404` if no world has been generated yet."""
    session = _session_or_404(world_id)
    if req.frequency not in geodesic.FREQUENCY_CHOICES:
        raise HTTPException(status_code=400, detail=f"unknown frequency {req.frequency!r}; choices are {geodesic.FREQUENCY_CHOICES}")
    # Sampling reads elevation/ocean/biome arrays a step mutates in place, so hold the
    # session lock; deleted worlds 404 rather than exporting a detached session's leftovers.
    with session.lock:
        if session.deleted:
            raise HTTPException(status_code=404, detail="no such world")
        return geodesic.export_hexgrid(_require_world(session), req.frequency)


# --- Public viewer --------------------------------------------------------------------------
# The logged-out viewer's routes (#373): read-only renders plus an allowance-limited step,
# answering to anyone. AuthMiddleware only guards /worlds/*, so these are the whole of what
# an anonymous client can do to a world. Each public route addresses one world that the
# owner has marked public (#563); private and unknown IDs both 404. See public_view.py.


def _guest_allowance(request: Request, guest_demo: bool = False) -> tuple[auth.AuthConfig, int | None]:
    """(config, steps left). None means unlimited: the owner viewing /view isn't charged.

    The local viewer demo opts into the guest allowance so the guest UI can be previewed."""
    config = auth.load_config()
    return config, public_view.steps_remaining(request, config, guest_demo)


@app.get("/public/worlds")
def public_worlds() -> dict:
    """The public worlds a logged-out viewer may open (#563)."""
    worlds = []
    for session in _registry.list():
        # name/is_public are mutated under the session lock by patch_world; the
        # feed summary has its own mutex.
        with session.lock:
            summary = session.feed.summary()
            running = _session_running(session)
            # A generated world answers while it is public -- and while its run
            # loop is on even when private, so /view can watch a planet that is
            # currently stepping (#597). It drops back out when the run stops.
            if summary is not None and _is_publicly_visible(session.world_id, session.is_public, running):
                worlds.append({
                    "world_id": session.world_id, "name": session.feed.name(), "running": running,
                    "is_default": session.is_default, **summary,
                })
    return {"worlds": worlds}


@app.get("/public/worlds/{world_id}/world")
async def public_world(
    world_id: str, request: Request, after: str | None = None, guest_demo: bool = False, following: bool = False,
    progress: int | None = None,
) -> dict:
    """What the viewer shows for one public world: its revision and age, this
    browser's remaining step allowance, and a guest step's live progress, if one
    is computing.

    With `after`, a long poll (#374): while `after` is still the current revision, wait up to
    public_view.GUEST_POLL_WAIT_S for the world to change before answering. This is how every
    viewer follows steps that others (or the owner) take without computing anything itself.
    The poll also answers when a guest step publishes new progress without a new revision
    yet, which is what drives /view's wait progress bar mid-step (#653), and on any owner
    change to the world's record (#711), then 404s if that made the world private.
    Async, so a waiting viewer holds no worker thread."""
    session = _public_session_or_404(world_id)
    if _hosted_worker and following:
        session.feed.note_follower()
    if after is not None:
        # `progress` is the cursor of the last answer this viewer saw: a phase change that landed
        # since then answers at once, instead of becoming the baseline of a fresh wait (#801).
        seen_seq = session.progress_seq() if progress is None else progress
        await session.feed.wait_past(
            after, public_view.GUEST_POLL_WAIT_S,
            changed=lambda: session.progress_seq() != seen_seq,
        )
        # The world may have gone private during the wait (#711).
        session = _public_session_or_404(world_id)
    _, remaining = _guest_allowance(request, guest_demo)
    # The cursor first, like `_run_summary`: a change landing after it is read can pair newer
    # progress with an older cursor (one harmless extra answer), never the reverse (#801).
    progress_seq = session.progress_seq()
    return {
        "name": session.feed.name(),
        "world": session.feed.summary(),
        "running": _session_running(session),
        # The shared presentation every viewer of this world sees (#755).
        "is_default": session.is_default,
        "view": _viewer_view(session),
        "rotation": _viewer_rotation_list(session),
        "steps_remaining": remaining,
        "step_limit": public_view.GUEST_STEP_LIMIT,
        "step_years": public_view.GUEST_STEP_YEARS,
        "step_progress": _public_step_progress(session),
        "progress_seq": progress_seq,
    }


@app.get("/public/worlds/{world_id}/render")
def public_render(world_id: str, view: str = "elevation", width: int = 1100, height: int = 611) -> dict:
    """The admin render restricted to the viewer's fixed choices: Eckert IV and the
    world's shared view and orientation (#755), so every caller is served the one
    image the owner chose -- a `view` naming another viewer view is answered with
    the shared one, not a render of its own (review on #756). Each (view, size) is
    rendered once per world revision and then served from that world's RenderCache
    without touching the world. `503` if the owner holds the world for longer than
    GUEST_LOCK_WAIT_S."""
    session = _public_session_or_404(world_id)
    if view not in public_view.GUEST_VIEWS:
        raise HTTPException(status_code=400, detail=f"unknown view {view!r}; choices are {public_view.GUEST_VIEWS}")
    limit = public_view.GUEST_MAX_RENDER_PX
    if not (1 <= width <= limit and 1 <= height <= limit):
        raise HTTPException(status_code=400, detail=f"width/height must be in [1, {limit}]")
    view = _viewer_view(session)
    key = (view, width, height)
    cached = session.public_renders.get(session.feed.revision(), key)
    if cached is not None:
        return cached
    # A cold in-memory cache (a restart restored the world from its
    # checkpoint) is served the default world's on-disk image instead of
    # re-rendering (#755): repopulate memory from it and answer. The entry
    # keeps the revision it was validated against; if the world published
    # while the file was read, fall through to the locked path rather than
    # relabel the old image with the new revision (review on #756).
    disk_entry = _disk_viewer_image(session, view, width, height)
    if disk_entry is not None and session.feed.revision() == disk_entry["revision"]:
        session.public_renders.put(disk_entry["revision"], key, disk_entry)
        return disk_entry
    if not _public_render_slots.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="the world is busy; try again shortly")
    try:
        return _render_uncached_public_world(session, width, height)
    finally:
        _public_render_slots.release()


@app.get("/public/worlds/{world_id}/overlay")
def public_overlay(world_id: str, layer: str, width: int = public_view.GUEST_DEFAULT_WIDTH, height: int = public_view.GUEST_DEFAULT_HEIGHT) -> dict:
    """One overlay layer (public_view.GUEST_OVERLAY_LAYERS, see map_overlays.py) of the world's
    shared presentation -- Eckert IV, the owner's orientation -- as a transparent PNG the
    viewer composites over the shared map (#1132). Each (layer, size) is rendered once per world
    revision and then served from the world's RenderCache, in a store of its own so overlays
    never evict the map image itself. Nothing is pre-rendered: overlays start off, so /view's
    first paint is the map alone, as before. Same limits as `public_render`: `400` for an
    unknown layer or a size past GUEST_MAX_RENDER_PX, `503` if the owner holds the world for
    longer than GUEST_LOCK_WAIT_S or too many renders are already waiting."""
    session = _public_session_or_404(world_id)
    if layer not in public_view.GUEST_OVERLAY_LAYERS:
        raise HTTPException(status_code=400, detail=f"unknown layer {layer!r}; choices are {public_view.GUEST_OVERLAY_LAYERS}")
    limit = public_view.GUEST_MAX_RENDER_PX
    if not (1 <= width <= limit and 1 <= height <= limit):
        raise HTTPException(status_code=400, detail=f"width/height must be in [1, {limit}]")
    key = (layer, width, height)
    cached = session.public_renders.get_overlay(session.feed.revision(), key)
    if cached is not None:
        return cached
    if not _public_render_slots.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="the world is busy; try again shortly")
    try:
        if not session.lock.acquire(timeout=public_view.GUEST_LOCK_WAIT_S):
            raise HTTPException(status_code=503, detail="the world is busy; try again shortly")
        try:
            _public_session_or_404(session.world_id)
            _hydrate_locked(session)
            _public_session_or_404(session.world_id)
            revision = session.feed.revision()
            entry = session.public_renders.get_overlay(revision, key)
            if entry is None:
                image_base64 = render_image.render_png_base64(
                    _require_world(session), public_view.GUEST_PROJECTION, layer, width, height, _viewer_rotation(session),
                )
                entry = {**session.feed.summary(), "image_base64": image_base64}
                session.public_renders.put_overlay(revision, key, entry)
        finally:
            session.lock.release()
    finally:
        _public_render_slots.release()
    return entry


def _render_uncached_public_world(session: WorldSession, width: int, height: int) -> dict:
    # Timed, not blocking: the owner can hold the session lock for minutes, and
    # parking here would pin a viewer thread for that long.
    if not session.lock.acquire(timeout=public_view.GUEST_LOCK_WAIT_S):
        raise HTTPException(status_code=503, detail="the world is busy; try again shortly")
    try:
        _public_session_or_404(session.world_id)
        _hydrate_locked(session)
        _public_session_or_404(session.world_id)
        view = _viewer_view(session)
        key = (view, width, height)
        # Look again: viewers that arrive together after a step queue here, and only
        # the first of them needs to render.
        revision = session.feed.revision()
        entry = session.public_renders.get(revision, key)
        if entry is None:
            world = _require_world(session)
            image_base64 = render_image.render_png_base64(
                world, public_view.GUEST_PROJECTION, view, width, height, _viewer_rotation(session), False, False
            )
            entry = {**session.feed.summary(), "image_base64": image_base64}
            session.public_renders.put(revision, key, entry)
            # The canonical viewer image of the default world is also
            # written through to disk (#755); other sizes and views stay
            # memory-only, as before.
            if (view, width, height) == (
                _viewer_view(session), public_view.GUEST_DEFAULT_WIDTH, public_view.GUEST_DEFAULT_HEIGHT
            ):
                _save_disk_viewer_image(session, world, view, width, height, image_base64)
    finally:
        session.lock.release()
    return entry


def _await_owner_step(session: WorldSession, seen_revision: str) -> bool:
    """True when the world moved past `seen_revision` within the share window. Called
    after the guest coordinator reports `busy` -- almost always the owner's step or
    animation holding the world -- so a viewer asking for the same advance shares the
    owner's result instead of failing (#653). Sync polling, not the feed's async wait:
    this route is sync (it may compute), and a waiter that arrived here holds a worker
    thread either way. Costs nothing when the owner already finished."""
    if not _owner_step_waiters.acquire(blocking=False):
        return False
    try:
        deadline = time.monotonic() + public_view.GUEST_OWNER_STEP_WAIT_S
        while session.feed.revision() == seen_revision:
            if time.monotonic() >= deadline:
                return False
            time.sleep(public_view.GUEST_OWNER_STEP_POLL_S)
        return True
    finally:
        _owner_step_waiters.release()


def _run_guest_step(session: WorldSession) -> None:
    # Runs with the session lock held (via the coordinator). A delete that slipped in between the
    # coordinator's acquire and here stands down instead of stepping a detached world.
    # Each progress message is also published to the session's progress slot (waking the
    # world's long-polling viewers) so /view shows a live wait progress bar for the
    # step, whatever viewer triggered it (#653). Heartbeats carry no new position, so
    # they don't republish.
    _public_session_or_404(session.world_id)
    _hydrate_locked(session)
    world = _require_world(_public_session_or_404(session.world_id))
    completed = False
    try:
        # The span labels (published by `_publishing_phases`) take over from the generator's
        # progress lines once the first one speaks; those lines are the fallback for a step that
        # runs no spans, and their labels arrive after the work they name (#801).
        with _publishing_phases(session, world):
            for message in _step_progress(session, world, public_view.GUEST_STEP_YEARS):
                if isinstance(message, tuple) and message[0] == "progress" and len(message) == 3:
                    session.set_guest_step_progress((message[1], message[2]))
        completed = True
    finally:
        session.set_guest_step_progress(None)
        _world_changed(session, completed)


@app.post("/public/worlds/{world_id}/step")
def public_step(world_id: str, req: public_view.PublicStepRequest, request: Request, response: Response, guest_demo: bool = False) -> dict:
    """Advances one public world by public_view.GUEST_STEP_YEARS, charging this browser's
    allowance only if this request is the one that computes it. The allowance is per
    browser across all public worlds, not per world. `computed` says whether it did; a
    stale `revision`, or a step another viewer already has running, is answered with the
    resulting world for free. `429` when a computation is needed and the allowance is
    spent, `503` if the owner is using the world, `404` for a private or unknown world.
    A `busy` owner step is shared, not refused, when it lands in time: viewers all
    asking for the same advance get the resulting world however it was computed (#653)."""
    session = _public_session_or_404(world_id)
    config, remaining = _guest_allowance(request, guest_demo)
    outcome = session.guest_steps.request_step(
        req.revision,
        may_compute=remaining is None or remaining > 0,
        current_revision=session.feed.revision,
        world_lock=session.lock,
        compute=lambda: _run_guest_step(session),
    )
    if outcome.status == "exhausted":
        raise HTTPException(status_code=429, detail="step allowance used up")
    if outcome.status == "busy" and _await_owner_step(session, req.revision):
        outcome = public_view.StepOutcome("shared")
    if outcome.status == "busy":
        raise HTTPException(status_code=503, detail="the world is busy; try again shortly")
    if outcome.status == "computed" and remaining is not None:
        remaining -= 1
        public_view.set_steps_used(response, public_view.GUEST_STEP_LIMIT - remaining, config)
    return {
        "world": session.feed.summary(),
        "computed": outcome.status == "computed",
        "steps_remaining": remaining,
    }


# --- Run status and checkpoint (#375, #563) -------------------------------------------------
# The owner's Play/Stop is a server-side status per world, stepped by that world's
# background thread (run_control.py), and each world and its status are checkpointed to
# persistent storage when one is configured (checkpoint.py), so a hosted instance that
# sleeps or restarts resumes them.
_checkpoint_root: checkpoint.CheckpointStore | None = None
# Why a configured checkpoint directory couldn't be used at startup, for /healthz to report.
_checkpoint_error: str | None = None


# Serializes _save_index's read-all-records + atomic write. Without it, a step's
# per-change save on one world interleaves with a rename/create/delete save on
# another and the last writer wins with a stale snapshot (lost update), and a
# save can catch a half-mutated record. Every mutation is followed by its own
# save, so serialized saves always converge on current memory. The registry lock
# inside list() stays a leaf (never held across a session lock), so this adds no
# lock-order edge. Deadlock audit: index -> registry only.
_index_lock = threading.Lock()
_index_dirty = False


def _save_index() -> None:
    # Best-effort, like _checkpoint_world below: a failing index write (a full or
    # unmounted volume) is logged rather than raised, so it can never skip the
    # lock releases in a stream's finally or wedge every world.
    if _checkpoint_root is None:
        return
    global _index_dirty
    with _index_lock:
        try:
            _checkpoint_root.save_index([session.record() for session in _registry.list()])
            _index_dirty = False
        except Exception:  # noqa: BLE001 -- e.g. a full volume mustn't fail the request
            # Sleep would expose stale visibility from disk. Retry at the idle
            # probe even if there are no more edits to trigger another write.
            _index_dirty = True
            _logger.exception("checkpoint: couldn't save the registry index")


def _checkpoint_world(session: WorldSession) -> bool:
    """Write `session`'s world to its checkpoint; the caller holds the session
    lock. A failed write is logged rather than raised: the world in memory is
    fine, and the next change retries. Returns whether the checkpoint now matches
    the world -- false only when a save was attempted and failed, so dependents
    (the animation recovery sidecar, #638) can stay consistent with it rather than
    running ahead of what is actually on disk."""
    world = session.world
    if session.checkpoint_store is None or world is None or session.deleted:
        return True
    try:
        session.checkpoint_store.save_world(world)
    except Exception:  # noqa: BLE001 -- e.g. a full or unmounted volume mustn't fail the step
        session.checkpoint_dirty = True
        _logger.exception("checkpoint: couldn't save the world")
        return False
    session.checkpoint_dirty = False
    if _hosted_worker:
        _save_hosted_summary(session)
    if session.runner is not None:
        session.runner.retry_unsaved_status()
    return True


def _save_hosted_summary(session: WorldSession) -> None:
    try:
        summary = _summary(session, session.world)
        summary.pop("replay_logs")
        session.checkpoint_store.save_hosted_summary(summary)
    except Exception:  # noqa: BLE001 - keep the worker resident and retry on the next checkpoint
        session.checkpoint_dirty = True
        _logger.exception("checkpoint: couldn't save summary for world %s", session.world_id)


def _rollback_hosted_world(session: WorldSession) -> None:
    """Drop partial compute and retain the last committed revision and image."""
    if session.deleted:
        return
    store = session.checkpoint_store
    session.public_renders.clear()
    session.deferred_summary = store.load_hosted_summary() if store else None
    session.world = None
    if session.deferred_summary is not None:
        session.feed.restore(session.deferred_summary, session.name)
        session.checkpoint_dirty = False
    elif store is None or not _load_checkpoint_session(session, restore_run_status=False):
        session.feed.publish(None, session.name)
        session.checkpoint_dirty = False
    _logger.warning("discarded incomplete operation for world %s", session.world_id)


def _save_run_status(session: WorldSession, status: checkpoint.RunStatus) -> None:
    if session.checkpoint_store is not None and not session.deleted:
        session.checkpoint_store.save_status(status)


def _publish_phase(session: WorldSession, label: str | None, group: str | None = None, fraction: float = 0.0) -> None:
    """Set (or, with `label=None`, clear) the phase /run and /view report for `session`. A new label
    wakes /view's long poll; a clear only bumps the cursor, because waking would pop the waiter list
    just before `_world_changed` captures its pre-render audience (#658). The cursor still makes the
    clear visible on the viewer's next poll, and the step's own publish wakes right after."""
    if session.runner is not None:
        session.runner.set_phase(label, group, fraction)
    session.bump_progress()
    if label is not None:
        session.feed.wake()


@contextlib.contextmanager
def _publishing_phases(session: WorldSession, world: World):
    """Publish the step's user-visible trace spans (trace.py) as the session's phase for the
    duration of the block, whoever started the step: Play, a guest's Advance on /view, or an
    animation frame (#801). `/run` returns it to the owner's tab and `/public/worlds/{id}/world`
    to /view's viewers. The phase is cleared on exit."""
    tracker = trace.PhaseTracker(_step_weights(world))
    recorder = trace.Recorder(
        sink=lambda label, group: _publish_phase(session, label, group, tracker.fraction),
        on_finish=tracker.finish,
    )
    try:
        with trace.recording(recorder):
            yield
    finally:
        _publish_phase(session, None)


def _public_step_progress(session: WorldSession) -> dict | None:
    """What /view shows while a step computes, whoever started it (#801): the running span's
    label, group and fraction, else a guest step's own progress line (before its first span).
    Every step that publishes spans qualifies: Play, a recording, a manual Step and a guest's."""
    phase = session.runner.phase() if session.runner is not None else None
    if phase is not None:
        return {"fraction": phase["fraction"], "phase": phase["label"], "group": phase["group"]}
    guest = session.guest_step_progress()
    return None if guest is None else {"fraction": guest[0], "phase": guest[1], "group": None}


def _run_step_once(session: WorldSession, step_years: float, should_step) -> bool:
    """One step of `session`'s run loop. Waits on the session lock rather than
    refusing like POST /worlds/{id}/step: the owner's own step or animation on
    this world just delays the run."""
    with session.lock:
        if session.deleted:
            return True
        if not should_step():
            return True
        _hydrate_locked(session)
        world = session.world
        if world is None:
            return False
        completed = False
        try:
            # The overlay's phase text for a run comes from the step's own spans (trace.py),
            # published on the runner for the UI's short poll of /run.
            with _publishing_phases(session, world):
                for _ in _step_progress(session, world, step_years):
                    pass
            completed = True
        finally:
            _world_changed(session, completed)
    return True


def _wire_session(session: WorldSession) -> WorldSession:
    """Attach the per-session services that need main.py's helpers: the runner,
    the replay log, and (when checkpointing is on) the per-world store."""
    if session.runner is None:
        session.runner = run_control.WorldRunner(
            lambda years, should_step: _run_step_once(session, years, should_step),
            lambda status: _save_run_status(session, status),
            on_change=session.feed.wake,
        )
    if session.replay_log is None:
        session.replay_log = _make_replay_log(session.world_id)
    if _checkpoint_root is not None and session.checkpoint_store is None:
        session.checkpoint_store = _checkpoint_root.for_world(session.world_id)
    return session


def _restore_checkpoint() -> None:
    """At startup: load every checkpointed world and run status, if checkpointing
    is configured, and resume running where it was. Worlds are restored exactly
    as saved; the time the server spent asleep isn't simulated."""
    global _checkpoint_root, _checkpoint_error
    store = checkpoint.CheckpointStore.from_env()
    if store is None:
        _logger.info("checkpoint: %s isn't set; worlds won't survive a restart", checkpoint.CHECKPOINT_DIR_ENV)
        return
    _checkpoint_root = store
    try:
        records = store.load_index()
    except checkpoint.RegistryIndexError as exc:
        _logger.exception("checkpoint: can't use %s; running without checkpoints", store.directory)
        _checkpoint_error = str(exc)
        # Detach: later creates/renames/deletes must not _save_index() over the corrupt
        # worlds.json and destroy the evidence the fail-closed path preserved.
        _checkpoint_root = None
        return
    except OSError as exc:
        _logger.exception("checkpoint: can't use %s; running without checkpoints", store.directory)
        _checkpoint_error = f"can't use checkpoint directory {store.directory}: {exc}"
        _checkpoint_root = None
        return
    _checkpoint_error = None
    if records is None:
        _import_legacy_checkpoint(store)
        return
    # Most recently updated first: when the index holds more worlds than the cap
    # allows (a lowered cap, a tampered index), the least relevant ones are the
    # ones left unloaded below.
    by_recency = sorted(records, key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
    restored = 0
    # At most one record is the /view default (#755): a tampered index naming
    # two keeps the most recently updated one and demotes the rest.
    default_claimed = False
    for record in by_recency:
        # Reuse a live session with this ID when there is one (a restart in the
        # same process, as in tests): update it in place so references held by
        # callers stay valid.
        session = _registry.find(record["world_id"])
        is_default = bool(record.get("is_default")) and not default_claimed
        default_claimed = default_claimed or is_default
        viewer_view = record.get("viewer_view")
        viewer_rotation = record.get("viewer_rotation")
        if session is None:
            session = WorldSession(
                world_id=record["world_id"],
                name=record.get("name") or "Untitled world",
                is_public=bool(record.get("is_public")),
                is_default=is_default,
                viewer_view=viewer_view if viewer_view in public_view.GUEST_VIEWS else public_view.GUEST_DEFAULT_VIEW,
                viewer_rotation=None if viewer_rotation is None else [float(v) for v in viewer_rotation],
                created_at=float(record.get("created_at") or 0.0),
                updated_at=float(record.get("updated_at") or 0.0),
            )
            _registry.adopt(session)
        else:
            session.name = record.get("name") or session.name
            session.is_public = bool(record.get("is_public"))
            session.is_default = is_default
            if viewer_view in public_view.GUEST_VIEWS:
                session.viewer_view = viewer_view
            session.viewer_rotation = None if viewer_rotation is None else [float(v) for v in viewer_rotation]
        _wire_session(session)
        if restored >= _registry.max_worlds:
            # Memory bound: adopt() deliberately bypasses the create cap so saved
            # work is never lost, but eagerly loading every indexed world would let
            # an over-cap index (or a lowered cap) exhaust RAM and spawn unbounded
            # runners. The record stays visible and deletable, its files stay on
            # disk, and raising the cap + restarting resumes it.
            session.load_error = checkpoint.world_limit_error(_registry.max_worlds)
            if session.world is not None:
                # Same-process restart (tests) reusing a live populated session:
                # don't keep serving a world that is over the cap.
                with session.lock:
                    session.world = None
                    session.feed.publish(None)
            continue
        restored += 1
        with session.lock:
            _restore_checkpoint_session(session)


def _restore_checkpoint_session(session: WorldSession) -> None:
    store = session.checkpoint_store
    if _hosted_worker:
        status = store.load_status()
        summary = store.load_hosted_summary()
        if summary is not None and not status.running:
            session.world = None
            session.load_error = None
            session.deferred_summary = summary
            session.feed.restore(summary, session.name)
            session.runner.set_status(status, persist=False)
            return
    _load_checkpoint_session(session)


def _load_checkpoint_session(session: WorldSession, *, restore_run_status: bool = True) -> bool:
    """Restore one world with the session locked, keeping a committed revision on wake."""
    store = session.checkpoint_store
    had_world_file = store.world_path.exists()
    try:
        world, status = store.load()
    except OSError as exc:
        _logger.exception("checkpoint: couldn't load world %s", session.world_id)
        session.load_error = f"couldn't load the checkpointed world: {exc}"
        return False
    saved = store.load_hosted_summary() if _hosted_worker else None
    session.world = world
    session.load_error = None
    if world is not None and saved is not None and (world.seed, world.elapsed_years) == (saved["seed"], saved["elapsed_years"]):
        session.feed.restore(saved, session.name)
    else:
        session.feed.publish(world, session.name)
    if world is None and had_world_file:
        session.load_error = (
            "the checkpointed world couldn't be loaded; the unreadable file "
            "was moved aside with an `.invalid-` suffix for inspection"
        )
    if _hosted_worker and world is not None:
        # A pre-sleep checkpoint can acquire metadata without rewriting its arrays.
        session.checkpoint_dirty = False
        if saved is None or saved["revision"] != session.feed.revision():
            _save_hosted_summary(session)
    if restore_run_status:
        session.runner.set_status(status, persist=False)
    session.deferred_summary = None
    return True


def _import_legacy_checkpoint(store: checkpoint.CheckpointStore) -> None:
    """First startup after multi-world support: import the single root
    checkpoint as one public world, leaving the legacy files in place. The
    registry index takes precedence on later starts."""
    global _checkpoint_error, _checkpoint_root
    try:
        world, status = store.load()
    except OSError as exc:
        _logger.exception("checkpoint: can't use %s; running without checkpoints", store.directory)
        _checkpoint_error = f"can't use checkpoint directory {store.directory}: {exc}"
        _checkpoint_root = None
        return
    if world is None:
        return
    import uuid

    session = WorldSession(
        world_id=uuid.uuid4().hex,
        name=world_names.default_world_name({s.name for s in _registry.list()}),
        is_public=True,
    )
    _wire_session(session)
    _registry.adopt(session)
    with session.lock:
        session.world = world
        session.feed.publish(world, session.name)
    session.runner.set_status(status, persist=False)
    _save_index()
    _checkpoint_world(session)
    session.checkpoint_store.save_status(status)


# --- Replay log (#442, #563) ------------------------------------------------------------------
# Every step of a world goes through `_step_progress`, which, when
# MANTLE_BLOOM_REPLAY_LOG_DIR is set, saves the pre-step world of any step whose health
# metrics go askew (replay_log.py). Each world session gets its own log under
# `<dir>/<world_id>` so records and recent events never mix across worlds.
# How long shutdown waits for queued replay-log records (a 60 MB write each).
REPLAY_LOG_SHUTDOWN_FLUSH_S = 10.0


def _make_replay_log(world_id: str) -> replay_log.ReplayLog | None:
    directory = os.environ.get(replay_log.REPLAY_LOG_DIR_ENV, "").strip()
    if not directory:
        return None
    try:
        return replay_log.ReplayLog(Path(directory).expanduser() / world_id)
    except OSError:
        _logger.exception("replay log: can't use %s; running without it", directory)
        return None


def _step_progress(session: WorldSession, world: World, years: float):
    if session.replay_log is None:
        return step_world_progress(world, years)
    return session.replay_log.step(world, years)


def _step_world(session: WorldSession, world: World, years: float) -> None:
    for _ in _step_progress(session, world, years):
        pass


@app.get("/worlds/{world_id}/replay-logs")
def replay_logs(world_id: str) -> dict:
    """The replay-log records on disk for this world, newest first (`enabled:
    false` and none when MANTLE_BLOOM_REPLAY_LOG_DIR isn't set). Each names the
    triggers that fired and the record's directory, which
    `bin/debug/replay_logged_event.py` replays."""
    session = _session_or_404(world_id)
    if session.replay_log is None:
        return {"enabled": False, "directory": None, "records": []}
    return {"enabled": True, "directory": str(session.replay_log.directory), "records": session.replay_log.records()}


class RunRequest(BaseModel):
    running: bool
    # The UI's "Years per step". Omitted: keep the current one.
    step_years: float | None = None


def _run_summary(session: WorldSession) -> dict:
    runner = session.runner
    # The version first: anything that changes after it's read moves it again, so a poller
    # can't miss a change by having seen a newer status under an older version.
    run_version = runner.version()
    status = runner.status()
    return {
        "running": status.running,
        "step_years": status.step_years,
        "stepping": runner.stepping(),
        "error": runner.error(),
        "run_version": run_version,
        "phase": runner.phase(),
        "world": session.feed.summary(),
        "animation": (
            job.summary() if (job := session.get_animation_job()) is not None else None
        ),
    }


@app.get("/worlds/{world_id}/run")
async def get_run(world_id: str, after: str | None = None, run_version: int | None = None) -> dict:
    """The run status (`running`, `step_years`, `stepping`: a step is under way, which can
    still be true just after Stop, and `error`: why the run last stopped on its own, or null),
    its `run_version`, and the world's current revision. With `after`, a long poll like
    /public/worlds/{world_id}/world's that also answers when the run state moves past
    `run_version`: the full app follows the running world with it, and sees Stop pressed in
    another tab."""
    session = _session_or_404(world_id, hydrate=False)
    if after is not None:
        runner = session.runner
        changed = None if run_version is None else (lambda: runner.version() != run_version)
        await session.feed.wait_past(after, public_view.GUEST_POLL_WAIT_S, changed)
    return _run_summary(session)


@app.post("/worlds/{world_id}/run")
def set_run(world_id: str, req: RunRequest) -> dict:
    """Play (`running: true`) or Stop. While running, the server steps the world by `step_years`
    after each run_control.RUN_INTERVAL_S pause, whether or not anyone is watching, and the
    status survives a restart when checkpointing is configured. Stop takes effect before the
    next step; a step already under way finishes. `400` for a non-positive `step_years`, `404`
    to start without a world, `500` if the status took effect but couldn't be saved (it's
    retried with the next world checkpoint)."""
    session = _session_or_404(world_id)
    runner = session.runner
    current = runner.status()
    step_years = current.step_years if req.step_years is None else req.step_years
    _require_valid_step_years(step_years, field="step_years")
    if req.running:
        _require_world(session)
    try:
        runner.set_status(checkpoint.RunStatus(running=req.running, step_years=float(step_years)))
    except run_control.StatusNotSaved as exc:
        # In effect now, but a restart would go back to the saved status (#375 review).
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return _run_summary(session)


@app.get("/healthz", include_in_schema=False)
def healthz() -> dict:
    """Railway's deploy health check (.railway/railway.ts, #376). Public and lock-free: a step
    or render holding the world lock mustn't fail a deploy. It can't answer before the
    lifespan's checkpoint restore finishes. `503` when a checkpoint directory is configured
    but couldn't be used, so a deploy whose volume can't be written fails instead of running
    a world that the next sleep would lose."""
    if _checkpoint_error is not None:
        raise HTTPException(status_code=503, detail=_checkpoint_error)
    return {"status": "ok"}


def _worker_idle() -> dict:
    if _checkpoint_root is None:
        return {"idle": False}
    if _index_dirty:
        _save_index()
    return {"idle": not _index_dirty and all(_session_can_sleep(session) for session in _registry.list())}


def _session_can_sleep(session: WorldSession) -> bool:
    if (
        session.operation_busy()
        or session.has_pending_animation_result()
        or session.guest_steps.busy()
        or not session.lock.acquire(blocking=False)
    ):
        return False
    try:
        session.runner.retry_unsaved_status()
        if not session.runner.can_sleep():
            return False
        if session.checkpoint_dirty and session.deferred_summary is None and session.world is not None:
            _checkpoint_world(session)
        return not session.checkpoint_dirty and (
            session.replay_log is None or session.replay_log.flush(timeout_s=0)
        )
    finally:
        session.lock.release()


def _worker_warm(world_id: str) -> dict:
    session = _public_session_or_404(world_id)
    if session.deferred_summary is None:
        return {"warmed": False}
    with session.lock:
        _public_session_or_404(world_id)
        return {"warmed": _hydrate_locked(session)}


if _hosted_worker:
    app.add_api_route("/_worker/idle", _worker_idle, include_in_schema=False)
    app.add_api_route("/_worker/warm/{world_id}", _worker_warm, methods=["POST"], include_in_schema=False)


# In the packaged single-process app and the Railway image (Dockerfile, #376) there is no
# separate Vite server: FastAPI serves the built React bundle itself, from the same origin as
# the API (so api.ts's API_BASE is ""). The dev workflow (bin/restart.sh) is unaffected -- it
# runs its own frontend server and never sets MANTLE_BLOOM_FRONTEND_DIST.


_frontend_dist = os.environ.get("MANTLE_BLOOM_FRONTEND_DIST")
if _frontend_dist:
    mount_frontend(app, _frontend_dist)
