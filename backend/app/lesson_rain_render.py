"""The rain map for the rain-shadow lesson (#1221): the model's rainfall in the colours the lesson's chart uses.

One colour ramp (`RAIN_RAMP`) is the single source for both, so a colour means the same rainfall on the map
and in the chart's legend. The ground under the rain is shaded relief only, with no rivers, ice or vegetation
colours, so a colour on the map is rain and nothing else. The map is never turned: the picture shows one fixed
view of the range and the chart beside it reads the same way, so the wind is shown by arrows, not by rotating
the map."""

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


def to_picture(grid: np.ndarray) -> np.ndarray:
    """A map array (row 0 the south edge, column 0 the west edge) as the lesson draws it: rows run left to right
    and columns top to bottom, so the range runs up and down the picture and a wind along the rows blows across it.
    Both winds use this one picture; only the arrows and the rain change, so nobody has to turn a map in their head."""
    return np.swapaxes(grid, 0, 1)


def _crest_mask(model: range_model.MountainRange) -> np.ndarray:
    """The crest line, three cells wide, so it survives JPEG and a small screen."""
    n = model.n
    crest = lesson_rain.crest_rows(range_model._block_mean(model.z, model.coarse_n), range_model.SIZE_M / model.coarse_n)
    scale = n // model.coarse_n
    middle = np.repeat(crest, scale) * scale + scale // 2
    on_crest = np.zeros((n, n), bool)
    for shift in (-1, 0, 1):
        on_crest[np.clip(middle + shift, 0, n - 1), np.arange(n)] = True
    return on_crest


def _jpeg(color: np.ndarray) -> bytes:
    pixels = np.clip(to_picture(color) * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def _relief(model: range_model.MountainRange) -> np.ndarray:
    # Lit from the upper left of the picture, whose left edge is the south edge and top edge the west.
    return lesson_river_render._hillshade(model.z, model.dx, (-1.0, -1.0))


def render_rain_map(model: range_model.MountainRange, precip: np.ndarray) -> bytes:
    """A JPEG of `precip` (m/yr on the model's coarse grid) over the range's relief, with the crest marked."""
    rain_mm = range_model._upsample(precip, model.n) * 1000.0
    relief = _relief(model)
    color = rain_colors(rain_mm) * (1.0 + RELIEF_STRENGTH * (relief - 1.0))[..., None]
    color = np.where(_crest_mask(model)[..., None], np.array(CREST_COLOR) / 255.0, color)
    return _jpeg(color)


def render_relief_map(model: range_model.MountainRange) -> bytes:
    """The same view with no rain, for the steps before the student has seen it: grey ground, darker where
    higher (the ramp's blues and sand are kept for rain), shaded relief and the crest line."""
    height = np.clip(model.z / HEIGHT_FOR_DARKEST_M, 0.0, 1.0)
    grey = (0.90 - 0.55 * height) * np.clip(0.5 + 0.5 * _relief(model), 0.0, 1.4)
    color = np.repeat(grey[..., None], 3, axis=-1)
    color = np.where(_crest_mask(model)[..., None], np.array(CREST_COLOR) / 255.0, color)
    return _jpeg(color)



def render_sandbox_map(height: np.ndarray, rain: np.ndarray) -> bytes:
    """The rain over a student-drawn terrain (both on the 4 km coarse grid, row 0 the south edge) as a JPEG with north
    at the top, the way the student drew it. The same ramp and relief strength as the lesson's own map."""
    relief = lesson_river_render._hillshade(height, range_model.SIZE_M / range_model.COARSE_N, (-1.0, 1.0))
    color = rain_colors(rain * 1000.0) * (1.0 + RELIEF_STRENGTH * (relief - 1.0))[..., None]
    pixels = np.clip(color[::-1] * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()
