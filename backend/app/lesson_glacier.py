"""The glacier-and-climate lesson (#1218, #1248): a 2D valley glacier (`GlacierCrop2D`) on a
1 km mountain range responding to a step change in temperature.

The range is built in memory from a fixed seed (no save is needed), spun up to steady state at
0 deg C offset, and never mutated by requests. Each request steps a fresh `GlacierCrop2D`
from that steady state under the requested `temperature_offset_c` (snapped to -4..+4 C), so
answers are deterministic and cached per temperature stop."""

from __future__ import annotations

import base64
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from . import lesson_params, range_glacier, range_model

SEED = 22
GRID_CELLS = 1000  # 1 km cells
BUILD_STEPS = 15
BUILD_STEP_YEARS = 20_000.0
LATITUDE_DEG = 48.0
SPINUP_YEARS = 600.0
RESPONSE_STEP_YEARS = 25.0
RESPONSE_STEPS = 20  # 0 to 500 model years
# Slice the traced valley to the upper reach where the glacier forms and advances/retreats,
# with downstream margin so the profile chart stays focused on the glacier.
VALLEY_CELLS = 40
CROP_HALF_CELLS = 80


@dataclass(frozen=True)
class GlacierRun:
    temp_offset_c: int
    step_years: float
    distance_km: list[float]
    bed_m: list[int]
    snowline_m: int
    baseline_snowline_m: int
    # ice_frames[k][i]: ice thickness (m) at valley cell i after k steps (k=0 is before change).
    ice_frames: list[list[int]]
    # length_km[k]: glacier length (km) after k steps.
    length_km: list[float]
    # 2D crop arrays for Three.js 3D mesh rendering: float32 bed/rain, uint16 decimetre ice frames.
    crop_n: int
    crop_z_b64: str
    crop_rain_b64: str
    crop_ice_frames_b64: list[str]


def _b64_f32(arr: np.ndarray) -> str:
    return base64.b64encode(np.asarray(arr, dtype="<f4").tobytes()).decode("ascii")


def _b64_u16_dm(arr: np.ndarray) -> str:
    clipped = np.clip(np.asarray(arr, dtype=np.float64) * 10.0, 0.0, 65535.0)
    return base64.b64encode(np.rint(clipped).astype("<u2").tobytes()).decode("ascii")


def _trace_path(model: range_model.MountainRange) -> np.ndarray:
    """Cells (row, col) of the traced glacier valley, headwall first."""
    n = model.n
    glacier_cells = model.ice > 0.0
    target = np.where(glacier_cells, model.z, -np.inf) if glacier_cells.any() else model.z
    r0, c0 = np.unravel_index(int(np.argmax(target)), model.z.shape)
    path = [(int(r0), int(c0))]
    seen = {path[0]}
    while len(path) < VALLEY_CELLS:
        r, c = path[-1]
        d = int(model.flow_dir[r, c])
        if d >= 8:
            break
        dr, dc = range_glacier._OFFSETS[d]
        nr, nc = r + dr, c + dc
        if not (0 <= nr < n and 0 <= nc < n) or (nr, nc) in seen:
            break
        path.append((nr, nc))
        seen.add((nr, nc))
    return np.array(path, dtype=int)


class GlacierLesson:
    def __init__(self) -> None:
        controls = range_model.RangeControls(latitude_deg=LATITUDE_DEG)
        model = range_model.MountainRange(n=GRID_CELLS, seed=SEED, controls=controls)
        for _ in range(BUILD_STEPS):
            model.step(BUILD_STEP_YEARS)
        self._model = model
        self._path = _trace_path(model)
        rows, cols = self._path[:, 0], self._path[:, 1]
        self._window = self._crop_window(rows, cols, model.n)
        r0, r1, c0, c1 = self._window
        self._crop = range_glacier.GlacierCrop2D.from_range_window(model, r0, r1, c0, c1)
        self._crop.temperature_offset_c = 0.0

        self._local_rows = rows - r0
        self._local_cols = cols - c0
        ny, nx = self._crop.bed_m.shape
        assert np.all((self._local_rows >= 0) & (self._local_rows < ny))
        assert np.all((self._local_cols >= 0) & (self._local_cols < nx))

        baseline = range_glacier.GlacierCrop2D(
            bed_m=self._crop.bed_m,
            precip_m_per_yr=self._crop.precip_m_per_yr,
            dx_m=self._crop.dx_m,
            latitude_deg=LATITUDE_DEG,
            temperature_offset_c=0.0,
        )
        baseline.step(SPINUP_YEARS)
        self._start_ice = baseline.ice_m.copy()
        self._baseline_snowline_m = int(round(float(baseline.snowline_m().mean())))
        hops = np.hypot(np.diff(rows), np.diff(cols)) * model.dx / 1000.0
        self._distance_km = [round(float(v), 1) for v in np.concatenate(([0.0], np.cumsum(hops)))]
        self._bed_m = [int(round(float(v))) for v in self._crop.bed_m[self._local_rows, self._local_cols]]
        assert len(self._local_rows) == lesson_params.GLACIER_PROFILE_POINTS
        self._lock = threading.Lock()
        self._runs: dict[int, GlacierRun] = {}
        self._custom_runs: OrderedDict[tuple[tuple[int, ...], int], GlacierRun] = OrderedDict()

    @staticmethod
    def _crop_window(rows: np.ndarray, cols: np.ndarray, n: int) -> tuple[int, int, int, int]:
        focus = slice(0, min(20, len(rows)))
        mid_r = int(np.mean(rows[focus]))
        mid_c = int(np.mean(cols[focus]))
        r0 = max(0, min(mid_r - CROP_HALF_CELLS, n - 2 * CROP_HALF_CELLS))
        c0 = max(0, min(mid_c - CROP_HALF_CELLS, n - 2 * CROP_HALF_CELLS))
        return r0, r0 + 2 * CROP_HALF_CELLS, c0, c0 + 2 * CROP_HALF_CELLS

    def _valley_length_km(self, ice_crop: np.ndarray) -> float:
        return self._line_length_km(ice_crop[self._local_rows, self._local_cols], self._distance_km)

    def run(self, temp_offset_c: int) -> GlacierRun:
        cached = self._runs.get(temp_offset_c)
        if cached is not None:
            return cached
        with self._lock:
            cached = self._runs.get(temp_offset_c)
            if cached is not None:
                return cached
            result = self._simulate(temp_offset_c)
            self._runs[temp_offset_c] = result
            return result

    def _simulate(self, temp_offset_c: int) -> GlacierRun:
        crop = range_glacier.GlacierCrop2D(
            bed_m=self._crop.bed_m,
            precip_m_per_yr=self._crop.precip_m_per_yr,
            dx_m=self._crop.dx_m,
            latitude_deg=LATITUDE_DEG,
            temperature_offset_c=0.0,
            ice_m=self._start_ice.copy(),
        )
        return self._step_crop_run(
            crop=crop,
            bed_m=self._bed_m,
            distance_km=self._distance_km,
            baseline_snowline_m=self._baseline_snowline_m,
            temp_offset_c=temp_offset_c,
            extract_line=lambda m: m[self._local_rows, self._local_cols],
            measure_length=self._valley_length_km,
        )

    def custom_run(self, bed_m: list[float], temp_offset_c: int) -> GlacierRun:
        """Extrude a student-drawn 1D profile `bed_m` into a 2D valley and run 2D SIA."""
        nx = len(bed_m)
        ny = nx
        assert nx == len(self._local_rows)
        cache_key = (tuple(int(round(float(v))) for v in bed_m), temp_offset_c)
        with self._lock:
            cached = self._custom_runs.get(cache_key)
            if cached is not None:
                self._custom_runs.move_to_end(cache_key)
                return cached

        dx_m = self._crop.dx_m
        dx_km = dx_m / 1000.0
        distance_km = [round(i * dx_km, 1) for i in range(nx)]
        mid = ny // 2
        # Valley cross-section rises away from row `mid` (0 m at centreline) so ice converges into the valley.
        flanks = 40.0 * np.abs(np.arange(ny, dtype=np.float64) - mid)[:, None]
        bed_2d = np.asarray(bed_m, dtype=np.float64)[None, :] + flanks
        precip_1d = self._crop.precip_m_per_yr[self._local_rows, self._local_cols]
        precip_2d = np.tile(precip_1d, (ny, 1))

        crop = range_glacier.GlacierCrop2D(
            bed_m=bed_2d,
            precip_m_per_yr=precip_2d,
            dx_m=dx_m,
            latitude_deg=LATITUDE_DEG,
            temperature_offset_c=0.0,
        )
        crop.step(SPINUP_YEARS)
        baseline_snowline = int(round(float(crop.snowline_m().mean())))
        result = self._step_crop_run(
            crop=crop,
            bed_m=[int(round(float(v))) for v in bed_m],
            distance_km=distance_km,
            baseline_snowline_m=baseline_snowline,
            temp_offset_c=temp_offset_c,
            extract_line=lambda m: m[mid],
            measure_length=lambda m: self._line_length_km(m[mid], distance_km),
        )
        with self._lock:
            self._custom_runs[cache_key] = result
            self._custom_runs.move_to_end(cache_key)
            if len(self._custom_runs) > 64:
                self._custom_runs.popitem(last=False)
        return result

    def _step_crop_run(
        self,
        *,
        crop: range_glacier.GlacierCrop2D,
        bed_m: list[int],
        distance_km: list[float],
        baseline_snowline_m: int,
        temp_offset_c: int,
        extract_line: Callable[[np.ndarray], np.ndarray],
        measure_length: Callable[[np.ndarray], float],
    ) -> GlacierRun:
        """Step `crop` under `temp_offset_c` and package 1D profile + 3D crop arrays."""
        ice_frames = [[int(round(float(v))) for v in extract_line(crop.ice_m)]]
        length_km = [measure_length(crop.ice_m)]
        crop_ice = [_b64_u16_dm(crop.ice_m)]

        crop.temperature_offset_c = float(temp_offset_c)
        snowline_m = int(round(float(crop.snowline_m().mean())))
        for _ in range(RESPONSE_STEPS):
            crop.step(RESPONSE_STEP_YEARS)
            ice_frames.append([int(round(float(v))) for v in extract_line(crop.ice_m)])
            length_km.append(measure_length(crop.ice_m))
            crop_ice.append(_b64_u16_dm(crop.ice_m))

        return GlacierRun(
            temp_offset_c=temp_offset_c,
            step_years=RESPONSE_STEP_YEARS,
            distance_km=distance_km,
            bed_m=bed_m,
            snowline_m=snowline_m,
            baseline_snowline_m=baseline_snowline_m,
            ice_frames=ice_frames,
            length_km=length_km,
            crop_n=int(crop.bed_m.shape[0]),
            crop_z_b64=_b64_f32(crop.bed_m),
            crop_rain_b64=_b64_f32(crop.precip_m_per_yr),
            crop_ice_frames_b64=crop_ice,
        )

    def _line_length_km(self, line_ice: np.ndarray, distance_km: list[float]) -> float:
        mask = line_ice >= range_glacier.MIN_GLACIER_ICE_M
        if not mask.any():
            return 0.0
        # Sum contiguous ice-covered segments so two separate peaks don't count the bare valley between them.
        padded = np.concatenate(([False], mask, [False]))
        starts = np.flatnonzero(~padded[:-1] & padded[1:])
        ends = np.flatnonzero(padded[:-1] & ~padded[1:]) - 1
        total = sum(distance_km[int(e)] - distance_km[int(s)] for s, e in zip(starts, ends, strict=True))
        return round(float(total), 1)
