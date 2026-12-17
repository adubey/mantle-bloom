"""Valley map renderer for the glacier-and-climate lesson (#1218, #1248).

Crops a window around the upper glacier valley so the advancing and retreating glacier tongue
and the snowline are clearly legible, using the `/range` natural palette from
`lesson_river_render.py`.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation, zoom

from . import lesson_river_render, range_climate, range_model

MAP_SIZE_PX = 960
SNOWLINE_COLOR = (0.95, 0.72, 0.15)
JPEG_QUALITY = 92


def render_2d_map(
    z: np.ndarray,
    rain: np.ndarray,
    ice_crop_m: np.ndarray,
    dx: float,
    latitude_deg: float,
    temp_offset_c: float,
) -> bytes:
    """Render a 2D mountain-range crop `(ny, nx)` at crisp `MAP_SIZE_PX` resolution by
    upsampling terrain, rainfall, and ice before shading and contouring the snowline."""
    ny, nx = z.shape
    scale_y = MAP_SIZE_PX / ny
    scale_x = MAP_SIZE_PX / nx
    z_hi = zoom(z, (scale_y, scale_x), order=3)
    rain_hi = np.maximum(zoom(rain, (scale_y, scale_x), order=3), 0.0)
    ice_hi = np.maximum(zoom(ice_crop_m, (scale_y, scale_x), order=1), 0.0)
    dx_hi = dx / scale_x

    color = lesson_river_render._ground(z_hi, rain_hi)

    # Crisp snowline contour at full display resolution.
    snowline_grid = range_climate.snowline_elevation_m(rain_hi, latitude_deg, temp_offset_c)
    above = z_hi >= snowline_grid
    snowline_band = binary_dilation(above, iterations=3) & ~above
    color = lesson_river_render._mix(color, SNOWLINE_COLOR, snowline_band.astype(float) * 0.9)

    glacier_color = lesson_river_render._mix(
        np.broadcast_to(np.array([0.93, 0.96, 0.98]), z_hi.shape + (3,)),
        (0.66, 0.80, 0.90),
        lesson_river_render._smoothstep(80.0, 300.0, ice_hi),
    )
    color = lesson_river_render._mix(color, glacier_color, lesson_river_render._smoothstep(1.0, 15.0, ice_hi))

    shade = lesson_river_render._hillshade(z_hi, dx_hi)
    color = color * shade[..., None]
    pixels = np.clip(np.flipud(color) * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()


def render_valley_map(
    model: range_model.MountainRange,
    ice_crop_m: np.ndarray,
    temp_offset_c: float,
    window: tuple[int, int, int, int],
) -> bytes:
    """Render the cropped mountain window `(r0, r1, c0, c1)` as a crisp JPEG."""
    r0, r1, c0, c1 = window
    z = model.z[r0:r1, c0:c1]
    rain = range_model._upsample(model.precip, model.n)[r0:r1, c0:c1]
    return render_2d_map(z, rain, ice_crop_m, model.dx, model.controls.latitude_deg, temp_offset_c)
