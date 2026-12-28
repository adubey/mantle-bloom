"""The elevation maps' hypsometric colours.

A leaf, so code that only needs to colour a height (the section explorer's matching maps) does
not import the renderer (#1184). `render_image` imports `elevation_colors` from here.
"""

from __future__ import annotations

import numpy as np

# A simple hypsometric tint: deep blue -> shallow blue -> coastal green -> tan -> brown ->
# pale rocky gray peaks. Kept in sync with the elevation color table in
# backend/rust/src/render/raster.rs (enforced by unit_tests/test_render_rust.py;
# frontend/src/elevationColor.ts was deleted). Deliberately no
# stop here is pure (255, 255, 255) white, even at the highest peaks -- white is reserved
# exclusively for actual ice cover (render_image.GLACIER_COLOR_RGB, applied there as an overlay) so it
# reads unambiguously as "glaciated," not "merely high/rocky."
# The whole ocean ramp stays blue right up to the waterline: the 0 stop is a pale light
# blue (shallowest water), and the sandy beach tan sits just above sea level (the +40 stop)
# so it colors the first sliver of dry land rather than bleeding back into shallow water.
_ELEVATION_STOP_E = np.array([-11000, -4000, -1500, -200, 0, 40, 200, 1200, 3000, 6000, 9000], dtype=float)
_ELEVATION_STOP_RGB = np.array(
    [
        (10, 10, 40), (15, 40, 110), (40, 110, 190), (90, 160, 205), (150, 195, 222),
        (205, 205, 155), (90, 150, 60), (170, 160, 90), (120, 90, 60), (195, 188, 178),
        (222, 217, 210),
    ],
    dtype=float,
)


def elevation_colors(elevations: np.ndarray, sea_level_m: float = 0.0) -> np.ndarray:
    """Vectorized elevation -> RGB: piecewise-linear interpolation through the hypsometric
    stops above, clamped at the ends (numpy.interp's default behavior already matches the
    old manual clamp). `sea_level_m` (World.sea_level_m, live-adjustable -- see
    World.sea_level_m/main.py's /world/controls) shifts every stop together, so the
    ocean/land color transition (the stop at 0) always tracks the *current* sea level rather
    than the fixed elevation value 0 -- the whole point of a real-time sea-level control is
    seeing the coastline visibly rise or recede on this same map."""
    channels = [np.interp(elevations - sea_level_m, _ELEVATION_STOP_E, _ELEVATION_STOP_RGB[:, c]) for c in range(3)]
    return np.clip(np.round(np.stack(channels, axis=-1)), 0, 255).astype(np.uint8)
