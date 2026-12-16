"""Draw-your-own-range rain for the rain-shadow lesson (#1221).

The student paints a coarse height map and picks a wind; this runs the model's own rain
(`range_climate.precipitation`) on it and draws the answer. Nothing is kept: the answer depends only on the
request, and it costs a few milliseconds, so there is no cache and no shared world.
"""

from __future__ import annotations

import base64

import numpy as np
from scipy.ndimage import gaussian_filter

from . import lesson_params, lesson_rain, lesson_rain_render, range_model
from .lesson_rain_render import RAIN_RAMP

COARSE_N = range_model.COARSE_N
DX = range_model.SIZE_M / COARSE_N
# Painted cells are 25 km; the upsampling already slopes them, and this blur (in 4 km coarse cells) rounds the
# corners so the rain sees a ridge rather than a staircase. It stays small, so a wide stroke keeps its height.
BLEND_CELLS = 3.0
BASE_HEIGHT_M = 200.0


def terrain_from_levels(levels: tuple[int, ...]) -> np.ndarray:
    """Heights (m) on the model's coarse grid, row 0 the south edge, from levels sent top row first."""
    n = lesson_params.SANDBOX_CELLS
    painted = np.array(levels, float).reshape(n, n)[::-1] * lesson_params.SANDBOX_LEVEL_M  # south row first
    coarse = range_model._upsample(painted.astype(np.float32), COARSE_N).astype(float)
    return BASE_HEIGHT_M + gaussian_filter(coarse, BLEND_CELLS, mode="nearest")


def sandbox_answer(levels: tuple[int, ...], wind_from_deg: int) -> dict:
    """The rain map (north up, as drawn) and how much rain the terrain's mean ground gets, for one request."""
    height = terrain_from_levels(levels)
    rain = lesson_rain.rain_for_wind(height, DX, wind_from_deg, lesson_rain.RAINFALL_M_PER_YR)
    picture = lesson_rain_render.render_sandbox_map(height, rain)
    return {
        "wind_from_deg": wind_from_deg,
        "rain_ramp": [{"mm_per_yr": mm, "rgb": list(rgb)} for mm, rgb in RAIN_RAMP],
        "image_base64": base64.b64encode(picture).decode("ascii"),
        "driest_mm_per_yr": int(round(float(rain.min()) * 1000.0)),
        "wettest_mm_per_yr": int(round(float(rain.max()) * 1000.0)),
    }
