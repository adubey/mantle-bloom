"""A mountain-range map for the river lesson (#1217), drawn the way `/range` shows its natural view:
vegetation by rainfall, hillshade, blue rivers and lakes, white ice. On top, the lesson marks the
river it follows (yellow), its outlet (a ringed dot) and, once the outlet has moved, the land that has
been cut lower than it would have been with no change (orange; the followed river itself turns pink
where it has been cut)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation

from . import range_model

EXAGGERATION = 5.0
# Land is "cut" once it stands this far below where it would with no change (m).
CUT_THRESHOLD_M = 20.0
JPEG_QUALITY = 86
RIVER_COLOR = (1.0, 0.85, 0.10)
CUT_RIVER_COLOR = (1.0, 0.10, 0.55)
CUT_LAND_COLOR = (0.95, 0.50, 0.10)
_LIGHT = np.array([-0.6, 0.6, 0.55])
_LIGHT = _LIGHT / np.linalg.norm(_LIGHT)


def _smoothstep(lo: float, hi: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - lo) / (hi - lo), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _mix(a: np.ndarray, b: np.ndarray | tuple, t: np.ndarray) -> np.ndarray:
    return a + (np.asarray(b) - a) * t[..., None]


def _ground(z: np.ndarray, rain: np.ndarray) -> np.ndarray:
    """The `/range` natural colours: dry, grass and forest by rainfall, bare rock with height."""
    dry, grass, forest = np.array([0.72, 0.62, 0.44]), np.array([0.46, 0.52, 0.27]), np.array([0.13, 0.30, 0.15])
    color = _mix(np.broadcast_to(dry, z.shape + (3,)), grass, _smoothstep(0.2, 0.8, rain))
    color = _mix(color, forest, _smoothstep(0.8, 2.0, rain))
    color = _mix(color, (0.52, 0.46, 0.36), _smoothstep(2800.0, 3800.0, z))
    return _mix(color, (0.50, 0.48, 0.47), _smoothstep(3800.0, 4800.0, z))


def _hillshade(z: np.ndarray, dx: float) -> np.ndarray:
    dz_north, dz_east = np.gradient(z, dx)
    slope_east, slope_north = dz_east * EXAGGERATION, dz_north * EXAGGERATION
    norm = np.sqrt(slope_east**2 + slope_north**2 + 1.0)
    light = np.maximum((-slope_east * _LIGHT[0] - slope_north * _LIGHT[1] + _LIGHT[2]) / norm, 0.0)
    return 0.45 + 0.9 * light


def render_map(
    model: range_model.MountainRange, path: np.ndarray, unchanged_z: np.ndarray | None = None,
) -> bytes:
    """A JPEG of the range with north up. `path` is the (row, column) cells of the followed river,
    outlet first; `unchanged_z` is the elevation the same moment would have with no outlet change."""
    z, n = model.z, model.n
    rain = range_model._upsample(model.precip, n)
    color = _ground(z, rain)
    color = _mix(color, (0.13, 0.36, 0.60), _smoothstep(8.0, 40.0, model.lake))
    discharge = model.discharge
    iced = model.ice >= 5.0
    rivers = (discharge >= 10.0) & ~iced
    rivers |= binary_dilation(discharge >= 300.0, iterations=1) & ~iced
    color = _mix(color, (0.10, 0.33, 0.72), rivers.astype(float))
    glacier = _mix(np.broadcast_to(np.array([0.93, 0.96, 0.98]), z.shape + (3,)), (0.66, 0.80, 0.90),
                   _smoothstep(80.0, 400.0, model.ice))
    color = _mix(color, glacier, _smoothstep(2.0, 25.0, model.ice))
    color = color * _hillshade(z, model.dx)[..., None]
    on_path = np.zeros(z.shape, bool)
    on_path[path[:, 0], path[:, 1]] = True
    cut = (unchanged_z - z) > CUT_THRESHOLD_M if unchanged_z is not None else np.zeros(z.shape, bool)
    color = _mix(color, CUT_LAND_COLOR, binary_dilation(cut, iterations=1) * 0.55)
    thick = binary_dilation(on_path, iterations=1)
    color = _mix(color, RIVER_COLOR, thick.astype(float))
    color = _mix(color, CUT_RIVER_COLOR, (thick & binary_dilation(cut & on_path, iterations=2)).astype(float))
    row, col = path[0]
    yy, xx = np.ogrid[:n, :n]
    d2 = (yy - row) ** 2 + (xx - col) ** 2
    color = _mix(color, (0.1, 0.1, 0.1), (d2 <= 49).astype(float))
    color = _mix(color, (1.0, 1.0, 1.0), (d2 <= 25).astype(float))
    pixels = np.clip(np.flipud(color) * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    return out.getvalue()
