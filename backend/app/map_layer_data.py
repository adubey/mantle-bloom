"""The tessellated views' climate and motion layers as data the browser draws itself (#1179).

The 2D maps composite server-drawn PNGs of these layers (map_overlays.py), which would have to
be re-rendered for every rotation of a tessellated map. Here the same fields, colours, isoline
levels and arrow geometry travel in the world's own frame instead, so rotating and zooming need
no server call.
"""

from __future__ import annotations

import base64

from . import compute_threads

import numpy as np

from . import geometry, map_overlays, mantle, planet, render_image
from .world import World

PLATE_MOTION_LAYER = "plateMotion"
LAYERS = (
    *map_overlays.SCALAR_OVERLAY_LAYERS,
    map_overlays.WIND_LAYER,
    map_overlays.OCEAN_CURRENTS_LAYER,
    PLATE_MOTION_LAYER,
)

_COORD_DECIMALS = 4

# Plate motion arrows sit on an even lattice (about 15 degrees apart), so a big plate gets many
# and its rotation shows as arrows turning and changing length across it.
PLATE_MOTION_SEEDS = 180
# Arrow arc length per cm/yr of surface speed, and the longest arrow, both in degrees.
PLATE_MOTION_DEG_PER_CM_YR = 2.5
PLATE_MOTION_MAX_DEG = 15.0
# Below this the arrow is shorter than its own head and says nothing about direction.
PLATE_MOTION_MIN_CM_YR = 0.4
PLATE_MOTION_RGB = (255, 214, 92)
_PLATE_MOTION_POINTS = 7


@compute_threads.bounded
def layer_data(world: World, layers: set[str]) -> dict:
    """JSON-serialisable data for each requested layer of `LAYERS`, keyed by layer name."""
    unknown = layers.difference(LAYERS)
    if unknown:
        raise ValueError(f"unknown map layers {sorted(unknown)}; choices are {LAYERS}")
    # The whole request first: a mixed one never returns the layers that could be drawn.
    map_overlays.require_climate_for(world, layers)
    out: dict = {}
    for layer in LAYERS:
        if layer not in layers:
            continue
        if layer in map_overlays.SCALAR_OVERLAYS:
            out[layer] = _scalar_data(world, layer)
        elif layer == PLATE_MOTION_LAYER:
            out[layer] = _plate_motion_data(world)
        else:
            out[layer] = _flow_data(world, layer)
    return out


def _scalar_data(world: World, layer: str) -> dict:
    """The wash as an equirectangular RGBA grid (row 0 north, column 0 at longitude -180): RGB is
    the layer's colour and alpha the encoded value the isolines are cut from, as in
    map_overlays._scalar_layer."""
    spec = map_overlays.SCALAR_OVERLAYS[layer]
    *_grid, values = map_overlays.scalar_field(world, layer)
    code = np.round(1.0 + 254.0 * np.clip(spec.encode(values), 0.0, 1.0)).astype(np.uint8)
    cells = np.concatenate([spec.colors(values).astype(np.uint8), code[:, None]], axis=1)
    low, high = spec.alpha if spec.alpha is not None else (map_overlays.SCALAR_WASH_ALPHA,) * 2
    return {
        "width": map_overlays.OVERLAY_GRID_WIDTH,
        "height": map_overlays.OVERLAY_GRID_HEIGHT,
        "rgba_base64": base64.b64encode(np.ascontiguousarray(cells).tobytes()).decode("ascii"),
        "levels": [
            {
                "code": float(1.0 + 254.0 * np.clip(spec.encode(np.array(level)), 0.0, 1.0)),
                "major": level in spec.major_levels,
            }
            for level in spec.levels
        ],
        "alpha": [float(low), float(high)],
    }


def _arrow(points_xyz: np.ndarray, width_frac: float, rgb: tuple[int, int, int]) -> dict:
    return {
        "points": np.round(points_xyz, _COORD_DECIMALS).tolist(),
        "width_frac": round(float(width_frac), 4),
        "color": list(rgb),
    }


def _flow_data(world: World, layer: str) -> dict:
    """The #805 super arrows, slowest first so faster ones are drawn on top, and the swell rings
    for ocean currents."""
    arrows, colors, swell_xyz = map_overlays.flow_arrow_set(world, layer)
    max_speed = max((a.mean_speed for a in arrows), default=0.0)
    order = np.argsort([a.mean_speed for a in arrows], kind="stable")
    return {
        "arrows": [
            _arrow(
                arrows[i].points_xyz,
                np.sqrt(arrows[i].mean_speed / max_speed) if max_speed > 0 else 1.0,
                colors[i],
            )
            for i in order
        ],
        "swells": np.round(swell_xyz, _COORD_DECIMALS).tolist(),
    }


def _lattice(count: int) -> np.ndarray:
    """`count` points spread evenly over the unit sphere (a Fibonacci spiral)."""
    z = 1.0 - (2.0 * np.arange(count) + 1.0) / count
    lon = np.arange(count) * np.pi * (3.0 - np.sqrt(5.0))
    r = np.sqrt(1.0 - z * z)
    return np.stack([r * np.cos(lon), r * np.sin(lon), z], axis=-1)


def _plate_motion_data(world: World) -> dict:
    """One arrow per lattice point, along the velocity (omega x r) of the plate that owns the
    nearest node, centred on the point, with length proportional to speed."""
    node_cloud = render_image._sampled_cloud(world)
    if node_cloud is None:
        return {"arrows": [], "swells": []}
    _points, _elevation, owner, sampler = node_cloud
    seeds = _lattice(PLATE_MOTION_SEEDS)
    nearest = sampler.indices(seeds)
    omegas = {p.plate_id: np.asarray(p.omega, dtype=float) for p in world.plates}
    arrows = []
    for seed, plate_id in zip(seeds, np.asarray(owner)[nearest]):
        velocity = np.cross(omegas[int(plate_id)], seed)
        rate = float(np.linalg.norm(velocity))
        speed = mantle.rad_per_yr_to_cm_per_yr(rate, planet.radius_km(world))
        if speed < PLATE_MOTION_MIN_CM_YR:
            continue
        direction = velocity / rate
        length = np.radians(min(speed * PLATE_MOTION_DEG_PER_CM_YR, PLATE_MOTION_MAX_DEG))
        angles = np.linspace(-0.5, 0.5, _PLATE_MOTION_POINTS) * length
        points = geometry.normalize(np.cos(angles)[:, None] * seed + np.sin(angles)[:, None] * direction)
        arrows.append(_arrow(points, 0.35, PLATE_MOTION_RGB))
    return {"arrows": arrows, "swells": []}
