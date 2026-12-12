"""A mountain-range map for the river lesson (#1217), drawn the way `/range` shows its natural view:
vegetation by rainfall, hillshade, blue rivers and lakes, white ice. On top, the lesson marks the
river it follows (yellow), its outlet (a ringed dot) and, once the outlet has moved, the land that has
been cut lower than it would have been with no change (orange). The followed river is yellow down from its head, then red from the first
stretch that has cut or gone under the sea to its outlet (or the sea, where it is under water)."""

from __future__ import annotations

import io

import numpy as np
from PIL import Image
from scipy.ndimage import binary_dilation

from . import range_model

EXAGGERATION = 5.0
# Land is "cut" once it stands this far below where it would with no change (m).
CUT_THRESHOLD_M = 30.0
# Gaps this short in the river's cells under the sea are still counted as sea (cells).
SEA_GAP_CELLS = 12
JPEG_QUALITY = 78
CUT_RIVER_COLOR = (1.0, 0.10, 0.55)
RIVER_COLOR = (1.0, 0.85, 0.10)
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


def _hillshade(z: np.ndarray, dx: float, light_from: tuple[float, float] = (-1.0, 1.0)) -> np.ndarray:
    """Shading lit from the upper left of the picture; `light_from` is the (east, north) sign of the
    light's side in the model's own axes, which changes when the map is turned over."""
    dz_north, dz_east = np.gradient(z, dx)
    slope_east, slope_north = dz_east * EXAGGERATION, dz_north * EXAGGERATION
    norm = np.sqrt(slope_east**2 + slope_north**2 + 1.0)
    east, north = light_from[0] * abs(_LIGHT[0]), light_from[1] * abs(_LIGHT[1])
    light = np.maximum((-slope_east * east - slope_north * north + _LIGHT[2]) / norm, 0.0)
    return 0.45 + 0.9 * light


def render_map(
    model: range_model.MountainRange, path: np.ndarray, expected_z: np.ndarray | None, sea_z: float,
    cut_seen: np.ndarray | None = None,
) -> bytes:
    """The range as a JPEG, and the land cut lower as a separate transparent PNG of the same size (orange), so
    the page can show or hide it. `path` is the (row, column) cells of the followed river,
    outlet first, and the map is turned so the river flows down the picture to its outlet at the bottom
    (which puts north at the bottom when the outlet is on the north edge); `expected_z` is where the ground would stand with no erosion beyond the bowl's own sinking, and `sea_z` is the
    model height of sea level: ground below it is ocean. `cut_seen` is the land cut at any earlier step of this run; it is
    updated here."""
    z, n = model.z, model.n
    rain = range_model._upsample(model.precip, n)
    color = _ground(z, rain)
    # Low ground fades to pale coastal plain, so a gentle bowl reads as a slope toward the sea.
    above_sea = z - sea_z
    color = _mix(color, (0.80, 0.76, 0.52), 0.55 * (1.0 - _smoothstep(0.0, 350.0, above_sea)))
    color = _mix(color, (0.13, 0.36, 0.60), _smoothstep(8.0, 40.0, model.lake))
    discharge = model.discharge
    iced = model.ice >= 5.0
    rivers = (discharge >= 10.0) & ~iced
    rivers |= binary_dilation(discharge >= 300.0, iterations=1) & ~iced
    color = _mix(color, (0.10, 0.33, 0.72), rivers.astype(float))
    glacier = _mix(np.broadcast_to(np.array([0.93, 0.96, 0.98]), z.shape + (3,)), (0.66, 0.80, 0.90),
                   _smoothstep(80.0, 400.0, model.ice))
    color = _mix(color, glacier, _smoothstep(2.0, 25.0, model.ice))
    north_edge = int(path[0, 0]) > n // 2
    # Shaded as if lit from the upper left of the picture, whichever way the map is turned.
    shade = _hillshade(z, model.dx, (1.0, -1.0) if north_edge else (-1.0, 1.0))
    ocean = z < sea_z
    color = color * np.where(ocean, 1.0, shade)[..., None]
    depth = _smoothstep(0.0, 250.0, sea_z - z)
    sea_color = _mix(np.broadcast_to(np.array([0.22, 0.50, 0.74]), z.shape + (3,)), (0.06, 0.19, 0.44), depth)
    color = np.where(ocean[..., None], sea_color, color)
    on_path = np.zeros(z.shape, bool)
    on_path[path[:, 0], path[:, 1]] = True
    on_path &= ~ocean
    cut = (expected_z - z) > CUT_THRESHOLD_M if expected_z is not None else np.zeros(z.shape, bool)
    if cut_seen is not None:
        # Land that has cut stays marked: sediment settling back by a few metres must not make the cut retreat.
        cut_seen |= cut
        cut = cut_seen.copy()
    cut &= ~ocean
    # The river is yellow from its head down to the first stretch that has cut or sunk below the sea,
    # red from there on, and sea at its mouth: one change at each point, never back and forth. The mouth is
    # the run of the river's cells under the sea counted from the outlet, bridging gaps of a few cells where a
    # sediment bump pokes above it, so those bumps are not left as red dashes in the water.
    rows, cols = path[:, 0], path[:, 1]
    sea_cells = np.nonzero((z < sea_z)[rows, cols])[0]
    mouth = -1
    for i in sea_cells:
        if i - mouth > SEA_GAP_CELLS + 1:
            break
        mouth = int(i)
    changed = (z < sea_z)[rows, cols] | cut[rows, cols]
    reach = int(np.max(np.nonzero(changed)[0])) if changed.any() else -1
    red_path = np.zeros(z.shape, bool)
    red_path[rows[mouth + 1: reach + 1], cols[mouth + 1: reach + 1]] = True
    red_path &= ~ocean
    mouth_path = np.zeros(z.shape, bool)
    mouth_path[rows[: mouth + 1], cols[: mouth + 1]] = True
    yellow_path = on_path & ~red_path & ~mouth_path
    color = _mix(color, RIVER_COLOR, (binary_dilation(yellow_path, iterations=1) & ~red_path).astype(float))
    color = _mix(color, CUT_RIVER_COLOR, (binary_dilation(red_path, iterations=1) & ~ocean).astype(float))
    color = _mix(color, (0.22, 0.50, 0.74), binary_dilation(mouth_path, iterations=1).astype(float))
    row, col = path[0]
    yy, xx = np.ogrid[:n, :n]
    d2 = (yy - row) ** 2 + (xx - col) ** 2
    color = _mix(color, (0.1, 0.1, 0.1), (d2 <= 49).astype(float))
    color = _mix(color, (1.0, 1.0, 1.0), (d2 <= 25).astype(float))
    # Row 0 is the south edge. A river leaving by the south edge is already at the bottom once the
    # rows are flipped; one leaving by the north edge is at the bottom with the rows left as they are
    # and the columns flipped, which keeps the picture a turn, not a mirror image.
    turned = np.fliplr(color) if north_edge else np.flipud(color)
    pixels = np.clip(turned * 255.0, 0, 255).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, format="JPEG", quality=JPEG_QUALITY)
    overlay = np.zeros(z.shape + (4,), np.uint8)
    overlay[binary_dilation(cut, iterations=1)] = [*(int(255 * c) for c in CUT_LAND_COLOR), 150]
    turned_overlay = np.fliplr(overlay) if north_edge else np.flipud(overlay)
    cut_png = io.BytesIO()
    Image.fromarray(turned_overlay, "RGBA").save(cut_png, format="PNG", optimize=True)
    return out.getvalue(), cut_png.getvalue()
