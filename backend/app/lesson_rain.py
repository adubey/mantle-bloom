"""The rain-shadow lesson's measurements (#1221): rainfall across a mountain range, lined up on its crest.

`/range` has the rain (`range_climate.precipitation`) but not a way to read it as one curve across the
range. The range is sinuous, so a plain average of rows would smear the crest. `crest_transect` instead
lines every column up on its own crest, so "20 km upwind of the crest" means the same thing everywhere,
and averages the rain and the ground height at each distance. `crest_transect` is pure numpy and works on any height grid; `RainLesson` builds the lesson's range.
"""

from __future__ import annotations

import base64
import threading
from dataclasses import dataclass

import numpy as np
from scipy.ndimage import gaussian_filter

from . import lesson_params, range_model
from .range_climate import precipitation

# The two winds the lesson offers, as compass bearings the wind blows from. Both cross the range
# (which runs east-west), one from each side.
WIND_FROM_SOUTH = 180
WIND_FROM_NORTH = 0
WIND_CHOICES = lesson_params.RAIN_WINDS  # the same two, in the numpy-free module the hosted process reads

# How far each side of the crest the curve runs (km), and the bands the contrast is read in (km upwind
# or downwind of the crest). The bands skip the first 20 km, where the crest itself is.
TRANSECT_REACH_KM = 200.0
BAND_NEAR_KM = 20.0
BAND_FAR_KM = 100.0
# The crest is the highest ground of a column in the middle of the map, so the map edges (held at base
# level) and the foothills at the far side of a foreland never count as the crest.
CREST_SEARCH_KM = (250.0, 750.0)
# Crests are found on ground smoothed over this width (km), so one tall peak does not move the line.
CREST_SMOOTH_KM = 20.0


@dataclass(frozen=True)
class Transect:
    """Mean ground height and rainfall by distance from the crest, as the picture shows them.

    `distance_km` runs from the left of the picture (negative) to the right (positive); 0 is the crest. The
    picture is never turned, so the chart and the map agree; which side the wind comes from is `upwind_side`."""

    distance_km: list[float]
    height_m: list[int]
    rain_mm_per_yr: list[int]
    upwind_mm_per_yr: int
    lee_mm_per_yr: int
    # "left" when the wind blows toward the right of the picture, "right" when it blows toward the left.
    upwind_side: str

    @property
    def shadow_ratio(self) -> float:
        """Lee rain over upwind rain: 1 means no rain shadow, and the smaller, the stronger. 1 when there is
        no upwind rain to compare with."""
        return self.lee_mm_per_yr / self.upwind_mm_per_yr if self.upwind_mm_per_yr else 1.0


def rain_for_wind(height: np.ndarray, dx: float, wind_from_deg: float, rainfall_m_per_yr: float) -> np.ndarray:
    """Annual rain (m/yr) on `height` for this wind: `range_climate.precipitation`, the call the range model
    itself makes each step, so the lesson shows the model's own rain."""
    return precipitation(height, dx, float(wind_from_deg), rainfall_m_per_yr)


def crest_rows(height: np.ndarray, dx: float) -> np.ndarray:
    """The row of each column's crest (row 0 is the south edge), found in the middle of the map."""
    smooth = gaussian_filter(height, CREST_SMOOTH_KM * 1000.0 / dx)
    lo, hi = (int(km * 1000.0 / dx) for km in CREST_SEARCH_KM)
    return lo + np.argmax(smooth[lo:hi], axis=0)


def crest_transect(
    height: np.ndarray, rain: np.ndarray, dx: float, wind_from_deg: float,
) -> Transect:
    """Ground height and rain lined up on the crest, left to right as the picture shows them (row 0 of the
    grids is the picture's left edge).

    Only the two cross-range winds in `WIND_CHOICES` are measured this way: a wind along the range has no
    windward side across it. The wind from the south blows toward increasing rows, so the picture's left is
    upwind; the wind from the north blows toward decreasing rows, so its right is."""
    if wind_from_deg not in WIND_CHOICES:
        raise ValueError(f"the transect is only defined for winds from {WIND_CHOICES}")
    n = height.shape[0]
    crest = crest_rows(height, dx)
    reach = int(TRANSECT_REACH_KM * 1000.0 / dx)
    offsets = np.arange(-reach, reach + 1)
    rows = np.clip(crest[None, :] + offsets[:, None], 0, n - 1)
    cols = np.arange(n)[None, :]
    mean_height = height[rows, cols].mean(axis=1)
    mean_rain = rain[rows, cols].mean(axis=1) * 1000.0
    distance = offsets * dx / 1000.0
    upwind_sign = -1 if wind_from_deg == WIND_FROM_SOUTH else 1

    def band(sign: int) -> float:
        inside = (sign * distance >= BAND_NEAR_KM) & (sign * distance <= BAND_FAR_KM)
        return float(mean_rain[inside].mean())

    return Transect(
        [round(float(v), 1) for v in distance],
        [int(round(v)) for v in mean_height],
        [int(round(v)) for v in mean_rain],
        int(round(band(upwind_sign))),
        int(round(band(-upwind_sign))),
        "left" if upwind_sign < 0 else "right",
    )


# The world the lesson uses: the river lesson's seed, brought to 40 steps of collision (800,000 years). The
# crest is then about 4.2 km high and the lee side gets about a fifth of the upwind rain from either side
# (seeds 1 to 24 at 10, 20, 30 and 40 steps were compared; the median lee-to-upwind ratio was 0.27).
SEED = 22
GRID_CELLS = 500
BUILD_STEPS = 40
STEP_YEARS = 20_000.0
RAINFALL_M_PER_YR = 1.0


@dataclass(frozen=True)
class RainRun:
    wind_from_deg: int
    transect: Transect
    image_base64: str
    # The same view with no rain on it, for the steps before the student has seen the rain.
    relief_base64: str


class RainLesson:
    """The frozen range and its rain under each wind. The range is built once and never stepped again: the wind
    only changes where the rain falls, so each answer depends on the wind alone."""

    def __init__(self) -> None:
        model = range_model.MountainRange(
            n=GRID_CELLS, seed=SEED, controls=range_model.RangeControls(rainfall_m_per_yr=RAINFALL_M_PER_YR),
        )
        for _ in range(BUILD_STEPS):
            model.step(STEP_YEARS)
        self._model = model
        self._height = range_model._block_mean(model.z, model.coarse_n)
        self._dx = range_model.SIZE_M / model.coarse_n
        self._lock = threading.Lock()
        self._runs: dict[int, RainRun] = {}

    def run(self, wind_from_deg: int) -> RainRun:
        with self._lock:
            cached = self._runs.get(wind_from_deg)
            if cached is not None:
                return cached
            from . import lesson_rain_render

            rain = rain_for_wind(self._height, self._dx, wind_from_deg, RAINFALL_M_PER_YR)
            transect = crest_transect(self._height, rain, self._dx, wind_from_deg)
            picture = lesson_rain_render.render_rain_map(self._model, rain)
            relief = lesson_rain_render.render_relief_map(self._model)
            run = RainRun(
                wind_from_deg, transect, base64.b64encode(picture).decode("ascii"), base64.b64encode(relief).decode("ascii"),
            )
            self._runs[wind_from_deg] = run
            return run
