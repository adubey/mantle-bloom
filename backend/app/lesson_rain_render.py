"""The rain map for the rain-shadow lesson (#1221): the model's rainfall in the colours the lesson's chart uses.

One colour ramp (`RAIN_RAMP`) is the single source for both, so a colour means the same rainfall on the map
and in the chart's legend. The ground under the rain is shaded relief only, with no rivers, ice or vegetation
colours, so a colour on the map is rain and nothing else. The map is turned so the wind always blows from the
left of the picture to the right, the way the chart reads (upwind on its left)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

from . import lesson_rain, lesson_river_render, range_model

# (annual rain in mm, sRGB colour): dry sand, then light to deep blue. Rain beyond the last stop keeps its colour.
RAIN_RAMP: tuple[tuple[int, tuple[int, int, int]], ...] = (
    (0, (245, 236, 208)),
    (500, (201, 224, 238)),
    (1000, (123, 182, 220)),
    (2000, (58, 127, 193)),
    (3000, (18, 56, 143)),
)
CREST_COLOR = (255, 255, 255)
JPEG_QUALITY = 80
# Relief is shaded gently, so the rain colour stays readable on the slopes.
RELIEF_STRENGTH = 0.5
# The no-rain map is as dark as it gets at this height (m), about the lesson range's crest.
HEIGHT_FOR_DARKEST_M = 4500.0


def rain_colors(rain_mm: np.ndarray) -> np.ndarray:
    """Colours (0..1, shape `rain_mm.shape + (3,)`) for annual rain in mm."""
    stops = np.array([mm for mm, _ in RAIN_RAMP], float)
    colors = np.array([c for _, c in RAIN_RAMP], float) / 255.0
    return np.stack([np.interp(rain_mm, stops, colors[:, k]) for k in range(3)], axis=-1)


def turn_for_wind(grid: np.ndarray, wind_from_deg: int) -> np.ndarray:
    """Turn a map array (row 0 the south edge, column 0 the west edge) a quarter turn so the wind blows left
    to right: with the wind from the south the south edge is on the left, from the north the north edge is."""
    if wind_from_deg == lesson_rain.WIND_FROM_SOUTH:
        return np.swapaxes(grid, 0, 1)
    if wind_from_deg == lesson_rain.WIND_FROM_NORTH:
        return np.swapaxes(grid, 0, 1)[::-1, ::-1]
    raise ValueError(f"wind must be one of {lesson_rain.WIND_CHOICES}")


def _crest_mask(model: range_model.MountainRange) -> np.ndarray:
    """The crest line, three cells wide, so it survives JPEG and a small screen."""
    n = model.n
    crest = lesson_rain.crest_rows(range_model._block_mean(model.z, model.coarse_n), SIZE_COARSE_DX)
    scale = n // model.coarse_n
    middle = np.repeat(crest, scale) * scale + scale // 2
    on_crest = np.zeros((n, n), bool)
    for shift in (-1, 0, 1):
        on_crest[np.clip(middle + shift, 0, n - 1), np.arange(n)] = True
    return on_crest


def _jpeg(color: np.ndarray, wind_from_deg: int) -> bytes:
    pixels = np.clip(turn_for_wind(color, wind_from_deg) * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def _relief(model: range_model.MountainRange, wind_from_deg: int) -> np.ndarray:
    # Lit from the upper left of the picture, which is a different side of the map for each wind.
    light = (-1.0, -1.0) if wind_from_deg == lesson_rain.WIND_FROM_SOUTH else (1.0, 1.0)
    return lesson_river_render._hillshade(model.z, model.dx, light)


def render_rain_map(model: range_model.MountainRange, precip: np.ndarray, wind_from_deg: int) -> bytes:
    """A JPEG of `precip` (m/yr on the model's coarse grid) over the range's relief, with the crest marked."""
    rain_mm = range_model._upsample(precip, model.n) * 1000.0
    relief = _relief(model, wind_from_deg)
    color = rain_colors(rain_mm) * (1.0 + RELIEF_STRENGTH * (relief - 1.0))[..., None]
    color = np.where(_crest_mask(model)[..., None], np.array(CREST_COLOR) / 255.0, color)
    return _jpeg(color, wind_from_deg)


def render_relief_map(model: range_model.MountainRange, wind_from_deg: int) -> bytes:
    """The same view with no rain, for the steps before the student has seen it: grey ground, darker where
    higher (the ramp's blues and sand are kept for rain), shaded relief and the crest line."""
    height = np.clip(model.z / HEIGHT_FOR_DARKEST_M, 0.0, 1.0)
    grey = (0.90 - 0.55 * height) * np.clip(0.5 + 0.5 * _relief(model, wind_from_deg), 0.0, 1.4)
    color = np.repeat(grey[..., None], 3, axis=-1)
    color = np.where(_crest_mask(model)[..., None], np.array(CREST_COLOR) / 255.0, color)
    return _jpeg(color, wind_from_deg)


SIZE_COARSE_DX = range_model.SIZE_M / range_model.COARSE_N
