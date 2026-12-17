"""Valley map renderer for the glacier-and-climate lesson (#1218, #1248).

Crops a window around the upper glacier valley so the advancing and retreating glacier tongue
and the snowline are clearly legible, using the `/range` natural palette from
`lesson_river_render.py`.
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation

from . import lesson_river_render, range_climate, range_model

MAP_SIZE_PX = 480
SNOWLINE_COLOR = (0.95, 0.72, 0.15)


def render_valley_map(
    model: range_model.MountainRange,
    ice_crop_m: np.ndarray,
    temp_offset_c: float,
    window: tuple[int, int, int, int],
) -> bytes:
    """Render the cropped mountain window `(r0, r1, c0, c1)` as a JPEG showing terrain,
    the local precipitation-dependent snowline contour, and the 2D glacier field `ice_crop_m`."""
    r0, r1, c0, c1 = window
    z = model.z[r0:r1, c0:c1]
    rain = range_model._upsample(model.precip, model.n)[r0:r1, c0:c1]
    color = lesson_river_render._ground(z, rain)

    # Mark the local snowline contour where terrain crosses the equilibrium line.
    snowline_grid = range_climate.snowline_elevation_m(
        rain, model.controls.latitude_deg, temp_offset_c,
    )
    above = z >= snowline_grid
    snowline_band = binary_dilation(above, iterations=1) & ~above
    color = lesson_river_render._mix(color, SNOWLINE_COLOR, snowline_band.astype(float) * 0.85)

    # Draw the 2D glacier field everywhere on the cropped mountain range.
    glacier_color = lesson_river_render._mix(
        np.broadcast_to(np.array([0.93, 0.96, 0.98]), z.shape + (3,)),
        (0.66, 0.80, 0.90),
        lesson_river_render._smoothstep(80.0, 300.0, ice_crop_m),
    )
    color = lesson_river_render._mix(color, glacier_color, lesson_river_render._smoothstep(1.0, 15.0, ice_crop_m))

    shade = lesson_river_render._hillshade(z, model.dx)
    color = color * shade[..., None]
    # Flip vertically so north (higher row index) is at the top of the image.
    pixels = np.clip(np.flipud(color) * 255.0, 0, 255).astype(np.uint8)
    img = Image.fromarray(pixels).resize((MAP_SIZE_PX, MAP_SIZE_PX), Image.Resampling.BILINEAR)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=lesson_river_render.JPEG_QUALITY)
    return out.getvalue()
