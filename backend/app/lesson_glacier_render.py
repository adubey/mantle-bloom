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
# Minimum ice thickness (m) drawn as glacier ice on the valley map.
MIN_DRAWN_ICE_M = 1.0
SNOWLINE_COLOR = (0.95, 0.72, 0.15)


def render_valley_map(
    model: range_model.MountainRange,
    path: np.ndarray,
    ice_m: np.ndarray,
    temp_offset_c: float,
    window: tuple[int, int, int, int],
) -> bytes:
    """Render the cropped valley window `(r0, r1, c0, c1)` as a JPEG showing terrain,
    the local precipitation-dependent snowline contour, and the 1D glacier thickness
    `ice_m` along `path`."""
    r0, r1, c0, c1 = window
    z = model.z[r0:r1, c0:c1]
    rain = range_model._upsample(model.precip, model.n)[r0:r1, c0:c1]
    color = lesson_river_render._ground(z, rain)

    # Cover ground above the local snowline with snow so high peaks match the snowline contour,
    # then draw the amber snowline contour and the blue-white valley glacier tongue.
    snowline_grid = range_climate.snowline_elevation_m(
        rain, model.controls.latitude_deg, temp_offset_c,
    )
    above = z >= snowline_grid
    snow_cover = lesson_river_render._smoothstep(0.0, 120.0, z - snowline_grid) * 0.85
    color = lesson_river_render._mix(color, (0.94, 0.96, 0.98), snow_cover)
    snowline_band = binary_dilation(above, iterations=1) & ~above
    color = lesson_river_render._mix(color, SNOWLINE_COLOR, snowline_band.astype(float) * 0.9)

    # Paint the 1D glacier thickness onto the valley path inside the cropped window.
    ice_grid = np.zeros(z.shape, dtype=float)
    for (r, c), h in zip(path, ice_m):
        if h >= MIN_DRAWN_ICE_M and r0 <= r < r1 and c0 <= c < c1:
            ice_grid[r - r0, c - c0] = max(ice_grid[r - r0, c - c0], float(h))
    # Dilate by 1 cell so the valley glacier has visible width in the cropped view.
    has_ice = binary_dilation(ice_grid >= MIN_DRAWN_ICE_M, iterations=1)
    glacier_color = lesson_river_render._mix(
        np.broadcast_to(np.array([0.74, 0.88, 0.97]), z.shape + (3,)),
        (0.50, 0.72, 0.88),
        lesson_river_render._smoothstep(80.0, 300.0, ice_grid),
    )
    color = lesson_river_render._mix(color, glacier_color, has_ice.astype(float) * 0.94)

    shade = lesson_river_render._hillshade(z, model.dx)
    color = color * shade[..., None]
    # Flip vertically so north (higher row index) is at the top of the image.
    pixels = np.clip(np.flipud(color) * 255.0, 0, 255).astype(np.uint8)
    img = Image.fromarray(pixels).resize((MAP_SIZE_PX, MAP_SIZE_PX), Image.Resampling.BILINEAR)
    out = io.BytesIO()
    img.save(out, format="JPEG", quality=lesson_river_render.JPEG_QUALITY)
    return out.getvalue()
