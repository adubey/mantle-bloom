"""The river-and-base-level lesson (#1217): one river on a relaxed mountain range, and what it
does when the height it drains to moves.

The world is built in memory from a fixed seed (no save is needed), brought to rest with the
collision switched off, and never stepped itself. Each request copies it, moves the base level
and steps the copy, so an answer depends only on the outlet change asked for."""

from __future__ import annotations

import base64
import copy
import threading
from dataclasses import dataclass

import numpy as np

from . import lesson_river_render, range_model

# A young range: 10 steps of collision (200,000 years) give crests near 2 km, so a 500 m change at the
# outlet is a quarter of the relief. Seeds 1 to 40 were tried at that age for a big river that starts near
# the crest (in many, the mountains' rain is caught in the foreland basins on the way to the north or south
# edge, so the biggest river there starts on the plain) and that has no lake on it or within 20 km. Only
# seed 22 qualifies: its biggest river (6,979 m^3/s at the mouth) starts at 1,694 m under a 2,003 m crest.
SEED = 22
# The lesson shows the outlet 400 m above sea level, so that sinking it by 500 m puts the middle of the
# bowl 100 m under the sea. The model's own base level is lower; this only moves the zero of the heights.
OUTLET_ABOVE_SEA_M = 400
# The bowl (or dome) the student makes at the outlet: a circle this wide, centred on the outlet, which sits
# on the map edge, so half the circle is off the map.
BOWL_RADIUS_KM = 250.0
GRID_CELLS = 500  # 2 km cells
BUILD_STEPS = 10
RELAX_STEPS = 8
STEP_YEARS = 20_000.0
# The response runs a million years in 20 steps of 50,000 years (the range model's longest step), so a run
# is 20 maps rather than 50.
RESPONSE_STEP_YEARS = 50_000.0
RESPONSE_STEPS = 20

# Flow directions as the Rust model numbers them: (row, column) offset to the receiver.
_OFFSETS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))


@dataclass(frozen=True)
class RiverRun:
    change_m: int
    step_years: float
    distance_km: list[float]  # from the outlet, upstream
    # frames[k][i]: bed height (m) at distance i after k steps; frames[0] is the starting profile.
    frames: list[list[int]]
    # Deepest standing water on the river's cells after each step (0 for a free-flowing river).
    lake_depth_m: list[int]
    # How far the bowl (negative) or dome (positive) moved the ground at each cell of the river (m).
    carve_along: list[int]
    # lake_along[k][i]: depth of standing water (m) on the river's cell i after k steps (0 if none).
    lake_along: list[list[int]]
    # images[k]: the range after k steps, as base64 JPEG, with the river and its cut marked, and
    # cut_overlays[k]: the other land cut lower, as a transparent base64 PNG of the same size.
    images: list[str]
    cut_overlays: list[str]


def trace_main_river(model: range_model.MountainRange) -> list[tuple[int, int]]:
    """Cells of the largest river, outlet first, found by walking upstream from the edge cell
    with the most discharge and always taking the largest tributary."""
    q, d, n = model.discharge, model.flow_dir, model.n
    edge_cells = [(0, int(np.argmax(q[0]))), (n - 1, int(np.argmax(q[n - 1])))]
    path = [max(edge_cells, key=lambda c: q[c])]
    seen = set(path)
    while True:
        y, x = path[-1]
        best, best_q = None, 0.0
        for dy, dx in _OFFSETS:
            yy, xx = y + dy, x + dx
            if not (0 <= yy < n and 0 <= xx < n) or d[yy, xx] >= 8 or (yy, xx) in seen:
                continue
            ry, rx = _OFFSETS[d[yy, xx]]
            if (yy + ry, xx + rx) == (y, x) and q[yy, xx] > best_q:
                best, best_q = (yy, xx), float(q[yy, xx])
        if best is None:
            return path
        path.append(best)
        seen.add(best)


class RiverLesson:
    def __init__(self) -> None:
        model = range_model.MountainRange(n=GRID_CELLS, seed=SEED)
        for _ in range(BUILD_STEPS):
            model.step(STEP_YEARS)
        model.set_controls(convergence_mm_per_yr=0.0)
        for _ in range(RELAX_STEPS):
            model.step(STEP_YEARS)
        self._start = model
        self._path = trace_main_river(model)
        rows = np.array([c[0] for c in self._path])
        cols = np.array([c[1] for c in self._path])
        self._rows, self._cols = rows, cols
        hops = np.hypot(np.diff(rows), np.diff(cols)) * model.dx / 1000.0
        self._distance_km = [round(float(v), 1) for v in np.concatenate(([0.0], np.cumsum(hops)))]
        self._path_array = np.stack([rows, cols], axis=1)
        # Elevation of the unchanged range after each step, for marking where land has been cut.
        self._still_z: list[np.ndarray] | None = None
        self._lock = threading.Lock()
        self._runs: dict[int, RiverRun] = {}

    def _profile(self, model: range_model.MountainRange, downhill: bool) -> list[int]:
        """Bed heights above the lesson's sea level (see `OUTLET_ABOVE_SEA_M`). With `downhill`, the bed
        never rises toward the outlet: a bump on the fixed path (a sediment bar, or a cell the river has
        left) is not part of the river, so each cell takes the lowest height anywhere above it. The outlet
        cell itself is held by the model at an exact height, so it keeps it."""
        shift = OUTLET_ABOVE_SEA_M - range_model.BASE_ELEVATION_M
        bed = model.z[self._rows, self._cols] + shift
        if downhill:
            bed[1:] = np.minimum.accumulate(bed[:0:-1])[::-1]
        return [int(round(v)) for v in bed]

    def _water(self, model: range_model.MountainRange) -> list[int]:
        return [int(round(v)) for v in model.lake[self._rows, self._cols]]

    def _image(self, model: range_model.MountainRange, k: int, delta: np.ndarray, seen: np.ndarray) -> tuple[str, str]:
        # Where the ground would stand with no erosion beyond the bowl's own sinking: cut land is lower than this.
        expected = self._still_z[k] + delta if self._still_z is not None else None
        sea_z = range_model.BASE_ELEVATION_M - OUTLET_ABOVE_SEA_M
        picture, cut = lesson_river_render.render_map(model, self._path_array, expected, sea_z, seen)
        return base64.b64encode(picture).decode("ascii"), base64.b64encode(cut).decode("ascii")

    def run(self, change_m: int) -> RiverRun:
        with self._lock:
            cached = self._runs.get(change_m)
            if cached is not None:
                return cached
            if self._still_z is None:
                self._runs[0] = self._simulate(0)
            run = self._runs.get(change_m) or self._simulate(change_m)
            self._runs[change_m] = run
            return run

    def _simulate(self, change_m: int) -> RiverRun:
        """Step a copy of the starting range. The unchanged run is made first and keeps its
        elevations, which every other run is compared with."""
        model = copy.deepcopy(self._start)
        keep = change_m == 0
        zs = [model.z.copy()] if keep else []
        if keep:
            self._still_z = zs  # images of this run compare with themselves: nothing is cut
        # A raised dome dams the river, so its bed really does climb toward the outlet: only a sinking or
        # unchanged outlet gets the downhill-only profile.
        downhill = change_m <= 0
        frames = [self._profile(model, True)]
        water = [self._water(model)]
        delta = np.zeros_like(model.z)
        seen = np.zeros(model.z.shape, bool)
        pictures = [self._image(model, 0, delta, seen)]
        if change_m:
            row, col = self._path[0]
            delta = model.reshape_ground((col + 0.5) * model.dx / 1000.0, (row + 0.5) * model.dx / 1000.0, BOWL_RADIUS_KM, float(change_m))
        lakes = [max(water[0])]
        for k in range(1, RESPONSE_STEPS + 1):
            model.step(RESPONSE_STEP_YEARS)
            if keep:
                zs.append(model.z.copy())
            frames.append(self._profile(model, downhill))
            pictures.append(self._image(model, k, delta, seen))
            water.append(self._water(model))
            lakes.append(max(water[-1]))
        carve = [int(round(v)) for v in delta[self._rows, self._cols]]
        return RiverRun(change_m, RESPONSE_STEP_YEARS, self._distance_km, frames, lakes, carve, water, [p[0] for p in pictures], [p[1] for p in pictures])
