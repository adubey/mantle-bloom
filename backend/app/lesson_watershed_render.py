"""North-up maps and basin overlays for the watershed lesson (#1223).

Reuses the natural terrain palette and hillshade from `lesson_river_render` so mountains, forests
and dry slopes look familiar across lessons. Rivers are drawn from the same `river_mask` on every
rainfall map so students can compare line widths directly; river cells that fail closure due to
ice flux remain visible and are explained if clicked in Explore. Lakes are painted at full colour
because the lesson's deepest lake is only 16.6 m, which the river lesson's 8-40 m ramp would
nearly hide.
"""

from __future__ import annotations

import base64
import io

import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation

from . import lesson_river_render, range_model

JPEG_QUALITY = 80
LAKE_COLOR = (0.11, 0.42, 0.78)
RIVER_COLOR = (0.08, 0.28, 0.68)
BASIN_FILL_RGBA = (245, 196, 48, 86)
BASIN_EDGE_RGBA = (255, 224, 96, 220)


def _encode_jpeg(rgb: np.ndarray) -> str:
    pixels = np.clip(rgb[::-1] * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return base64.b64encode(out.getvalue()).decode("ascii")


def render_stage_map(
    z: np.ndarray,
    wy: range_model.WaterYear,
    river_mask: np.ndarray,
    dx: float,
    *,
    show_rivers: bool,
    show_lakes: bool,
    show_snow: bool,
    show_glaciers: bool,
) -> str:
    """Render a north-up JPEG showing only the requested hydrological layers (#1223)."""
    color = lesson_river_render._ground(z, wy.rain + wy.snow)
    lake_mask = wy.lake > 1.0
    if show_lakes:
        color = lesson_river_render._mix(color, LAKE_COLOR, lake_mask.astype(float))
    if show_rivers:
        iced = (wy.ice >= 5.0) & show_glaciers
        exclude_lake = lake_mask if show_lakes else np.zeros_like(lake_mask)
        rivers = river_mask & ~iced & ~exclude_lake
        thick = rivers & (wy.discharge >= 300.0)
        wide = binary_dilation(thick, iterations=1) & ~iced & ~exclude_lake
        color = lesson_river_render._mix(color, RIVER_COLOR, (rivers | wide).astype(float))
    if show_snow:
        snow_cover = lesson_river_render._smoothstep(0.05, 0.35, wy.snow)
        color = lesson_river_render._mix(color, (0.94, 0.96, 0.99), 0.72 * snow_cover)
    if show_glaciers:
        glacier = lesson_river_render._mix(
            np.broadcast_to(np.array([0.93, 0.96, 0.98]), z.shape + (3,)),
            (0.66, 0.80, 0.90),
            lesson_river_render._smoothstep(80.0, 400.0, wy.ice),
        )
        color = lesson_river_render._mix(color, glacier, lesson_river_render._smoothstep(2.0, 25.0, wy.ice))
    shade = lesson_river_render._hillshade(z, dx, (-1.0, 1.0))
    return _encode_jpeg(color * shade[..., None])


def render_land_map(
    z: np.ndarray,
    wy: range_model.WaterYear,
    river_mask: np.ndarray,
    dx: float,
) -> str:
    """Render a north-up JPEG (row 0 = south = bottom of image) for one rainfall stop."""
    return render_stage_map(
        z, wy, river_mask, dx,
        show_rivers=True, show_lakes=True, show_snow=False, show_glaciers=True,
    )


def render_basin_overlay(mask: np.ndarray) -> str:
    """Render a north-up transparent PNG highlighting the watershed interior and its divide."""
    ny, nx = mask.shape
    rgba = np.zeros((ny, nx, 4), dtype=np.uint8)
    edge = binary_dilation(mask, iterations=1) & ~mask
    # Flip vertically so row 0 (south) sits at the bottom of the PNG, matching render_land_map.
    rgba[mask[::-1]] = BASIN_FILL_RGBA
    rgba[edge[::-1]] = BASIN_EDGE_RGBA
    out = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode("ascii")
