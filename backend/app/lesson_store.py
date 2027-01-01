"""Lesson worlds for the unauthenticated lesson routes (#1229).

A lesson world is loaded from a save, never stepped, never checkpointed and never listed:
it lives here, outside `WorldRegistry`, so it does not count toward `MANTLE_BLOOM_MAX_WORLDS`.
It is shared read-only between students. A student's state is one number (the sea level) that
the browser holds; the server answers each request by setting that level on the shared world,
rendering and returning, under a lock. Every answer depends only on the level asked for, so two
students never see each other, and nothing per student needs clearing when they leave.
"""

from __future__ import annotations

import base64
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import checkpoint, lesson_glacier, lesson_rain, lesson_river, lesson_watershed, persistence, range_model, stats
from .hydroclimate import climate, eustasy
from .lesson_params import (
    LESSON_SAVE_FILES, SEA_LEVEL_LESSON_HEIGHT, SEA_LEVEL_LESSON_WIDTH,
)

_logger = logging.getLogger(__name__)

LESSON_DIR_ENV = "MANTLE_BLOOM_LESSON_DIR"
LESSONS_SUBDIR = "lessons"

# (world, projection, view, width, height) -> PNG bytes. The app passes the renderer in, so the
# store and everything that imports it stay clear of `render_image` (#1184).
RenderPng = Callable[[object, str, str, int, int], bytes]


class LessonUnavailable(RuntimeError):
    """The lesson's save is not in place, or could not be read."""


@dataclass(frozen=True)
class SeaLevelFrame:
    sea_level_m: int
    land_area_km2: float
    image_base64: str


class SeaLevelLesson:
    def __init__(self, world, render_png: RenderPng) -> None:
        # The climate grid is built lazily, once, at whatever sea level is rendered first, and
        # nothing refreshes it here. Build it now at the save's own level so that every
        # level renders against the same grid; otherwise a map would depend on which levels
        # earlier students asked for. The sea ice and climate stay as saved while the water moves.
        # (Only a world with a current climate has one to fix; any other renders terrain alone.)
        if climate.climate_availability(world) == "available" and world.climate_cache is None:
            climate.publish_climate(world, climate.compute_climate(world, *climate.grid_dimensions(world.climate_density)))
        self._world = world
        self._render_png = render_png
        self._lock = threading.Lock()
        self._frames: dict[int, SeaLevelFrame] = {}

    def frame(self, sea_level_m: int) -> SeaLevelFrame:
        with self._lock:
            cached = self._frames.get(sea_level_m)
            if cached is not None:
                return cached
            world = self._world
            # The same call the planet app's sea-level control makes, without its climate
            # recompute: a lesson changes the water level and nothing else.
            eustasy.set_sea_level_via_water_budget(world, float(sea_level_m))
            world.node_hillshade_cache = None
            png = self._render_png(
                world, "eckert4", "elevation", SEA_LEVEL_LESSON_WIDTH, SEA_LEVEL_LESSON_HEIGHT,
            )
            frame = SeaLevelFrame(sea_level_m, stats.land_area_km2(world), base64.b64encode(png).decode("ascii"))
            self._frames[sea_level_m] = frame
            return frame


class LessonStore:
    """Loads each lesson's world on first use and keeps it."""

    def __init__(self, directory: str | os.PathLike[str] | None, *, render_png: RenderPng | None = None) -> None:
        self.directory = Path(directory) if directory else None
        self._render_png = render_png
        self._lock = threading.Lock()
        self._sea_level: SeaLevelLesson | None = None
        self._river: lesson_river.RiverLesson | None = None
        self._glacier: lesson_glacier.GlacierLesson | None = None
        self._rain: lesson_rain.RainLesson | None = None
        self._watershed: lesson_watershed.WatershedLesson | None = None

    @classmethod
    def from_env(cls, *, render_png: RenderPng | None = None) -> LessonStore:
        configured = os.environ.get(LESSON_DIR_ENV, "").strip()
        if configured:
            return cls(configured, render_png=render_png)
        volume = checkpoint.CheckpointStore.from_env()
        return cls(volume.directory / LESSONS_SUBDIR if volume else None, render_png=render_png)

    def sea_level(self) -> SeaLevelLesson:
        # A wiring mistake, not a missing save, so not the LessonUnavailable that becomes a 503.
        if self._render_png is None:
            raise RuntimeError("the sea-level lesson needs a renderer: pass render_png to LessonStore")
        with self._lock:
            if self._sea_level is None:
                world = self._load(LESSON_SAVE_FILES["sea-level"])
                try:
                    self._sea_level = SeaLevelLesson(world, self._render_png)
                except Exception as exc:  # a save that reads but cannot be set up is also unavailable
                    raise LessonUnavailable("the lesson save could not be set up") from exc
            return self._sea_level

    def river(self) -> lesson_river.RiverLesson:
        """The river lesson needs no save: its range is built from a fixed seed on first use."""
        with self._lock:
            if self._river is None:
                if not range_model.available():
                    raise LessonUnavailable("the mountain-range model is not built on this server")
                self._river = lesson_river.RiverLesson()
            return self._river

    def glacier(self) -> lesson_glacier.GlacierLesson:
        """The glacier lesson needs no save: its range is built from a fixed seed on first use."""
        with self._lock:
            if self._glacier is None:
                if not range_model.glacier_available():
                    raise LessonUnavailable("the mountain-range model is not built on this server")
                self._glacier = lesson_glacier.GlacierLesson()
            return self._glacier

    def rain(self) -> lesson_rain.RainLesson:
        """The rain-shadow lesson needs no save either: its range is built from a fixed seed on first use."""
        with self._lock:
            if self._rain is None:
                if not range_model.available():
                    raise LessonUnavailable("the mountain-range model is not built on this server")
                self._rain = lesson_rain.RainLesson()
            return self._rain

    def watershed(self) -> lesson_watershed.WatershedLesson:
        """The watershed lesson needs no save: its range is built from a fixed seed on first use."""
        with self._lock:
            if self._watershed is None:
                if not range_model.available():
                    raise LessonUnavailable("the mountain-range model is not built on this server")
                self._watershed = lesson_watershed.WatershedLesson()
            return self._watershed

    def _load(self, filename: str):
        if self.directory is None:
            raise LessonUnavailable("lessons are not set up on this server")
        path = self.directory / filename
        try:
            return persistence.load_world_bytes(path.read_bytes())
        except FileNotFoundError as exc:
            raise LessonUnavailable(f"the lesson save {filename} is not on this server") from exc
        except Exception as exc:  # a damaged save must not take the server down
            _logger.exception("could not load lesson save %s", path)
            raise LessonUnavailable(f"the lesson save {filename} could not be read") from exc
