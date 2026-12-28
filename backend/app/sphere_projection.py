"""How the flat maps place the sphere on an image: rotate, project, fit, then pixels.

A leaf beside `projections`, so code that only needs to know where a point falls on a picture
(the melting lesson's buttons) does not import the renderer (#1184). `render_image` re-exports
these names.
"""

from __future__ import annotations

import functools

import numpy as np

from . import geometry, projections

# Visual constants below are all in pixel terms tuned at this reference width; render_png
# scales them by (requested width / REFERENCE_WIDTH_PX) so a higher-resolution request (e.g.
# doubling it for a sharper, same-*displayed*-size map) doesn't also make lines/dots/padding
# look proportionally thinner -- see render_image.render_png's `px` scale factor.
REFERENCE_WIDTH_PX = 1100
PADDING_PX = 20


def _project_points(projection: str, world_pts: np.ndarray) -> np.ndarray:
    """World unit vectors (N, 3) -> projected (x, y), shape (N, 2)."""
    lat, lon = geometry.xyz_to_latlon(world_pts)
    x, y = projections.project(projection, lat, lon)
    return np.stack([x, y], axis=-1)


def _rotate(world_pts: np.ndarray, view_rotation: np.ndarray) -> np.ndarray:
    """Applies the current view rotation to real world positions -- `view_rotation @ p` for
    each column-vector p, vectorized over row-shaped points as `world_pts @ view_rotation.T`
    (see geometry.py's to_world for the same row/column convention). Named `view_rotation`
    (not just `rotation`) here and in `render_image` to keep it unambiguous next to
    `render_image._plate_tectonics`'s unrelated `rotation_arc` (a plate's own Euler-pole tectonic
    rotation). This is a pure render-time transform: it only ever runs on positions
    immediately before they're projected to pixels, never on anything climate.py uses for
    actual physics (insolation, Coriolis, latitude-banded wind/currents all key off the
    true, un-rotated planetary frame -- see docs/simulation-model/maps-and-inspectors.md)."""
    return world_pts @ view_rotation.T


def _fit_view(all_xy: np.ndarray, width: int, height: int, padding_px: float) -> tuple[float, float, float]:
    """`(scale, offset_x, offset_y)` that fit projected points `all_xy` (N, 2) inside the
    image, `padding_px` from every edge, centred (see `_to_pixels`)."""
    min_x, min_y = all_xy.min(axis=0)
    max_x, max_y = all_xy.max(axis=0)
    data_w = max(max_x - min_x, 1e-9)
    data_h = max(max_y - min_y, 1e-9)
    scale = min((width - 2 * padding_px) / data_w, (height - 2 * padding_px) / data_h)
    offset_x = width / 2 - scale * (min_x + max_x) / 2
    offset_y = height / 2 + scale * (min_y + max_y) / 2
    return scale, offset_x, offset_y


@functools.lru_cache(maxsize=None)
def _sphere_extent(projection: str) -> np.ndarray:
    """The full sphere's projected bounding box, `[[min_x, min_y], [max_x, max_y]]`, sampled on
    the same 1-degree lat/lon lattice rotation.ts's computeExtent uses, so a fit to it matches
    the frontend's render transform. A grid's cell centres stop half a cell short of the poles
    and the antimeridian, so fitting them instead left climate views a few pixels off what the
    frontend unprojects clicks with (#497)."""
    lat, lon = np.meshgrid(np.radians(np.linspace(-90.0, 90.0, 181)), np.radians(np.linspace(-180.0, 180.0, 361)))
    x, y = projections.project(projection, lat, lon)
    return np.array([[x.min(), y.min()], [x.max(), y.max()]])


def _fit_and_project_sphere(
    flat_xyz: np.ndarray, projection: str, view_rotation: np.ndarray, width: int, height: int, padding_px: float,
) -> tuple[np.ndarray, np.ndarray, float, float, float]:
    """Fits the view's scale/offset to a full sphere's projected extent (identical regardless
    of rotation -- rotation only permutes which physical points land at which lat/lon, never
    changes the set of lat/lon values a full sphere covers) and projects `flat_xyz` (N, 3) to
    pixel-space `centers` (N, 2). Shared by `render_image._project_climate_grid`'s (H, W) equirectangular
    grid and `render_image._project_healpix_grid`'s flat (npix,) HEALPix point cloud, so every view places
    the sphere identically and never rescales or re-centers relative to one another when the
    user switches views."""
    flat_xy = _project_points(projection, _rotate(flat_xyz, view_rotation))

    scale, offset_x, offset_y = _fit_view(_sphere_extent(projection), width, height, padding_px)

    centers = _to_pixels(scale, offset_x, offset_y, flat_xy)
    return centers, flat_xy, scale, offset_x, offset_y


def _to_pixels(scale: float, offset_x: float, offset_y: float, xy: np.ndarray) -> np.ndarray:
    """(N, 2) projected coords -> (N, 2) pixel coords. y is flipped: projected y grows
    "up" (north), image y grows down, same as MapCanvas.tsx's old toPixel."""
    px = scale * xy[:, 0] + offset_x
    py = -scale * xy[:, 1] + offset_y
    return np.stack([px, py], axis=-1)
