"""Painted worlds: land and water taken exactly from a painted map (#1161).

The "Human-made" Generate World tab paints land over water on an equirectangular canvas:
green land, blue water, and optional brown mountains on land. Unlike the older outline
sketches (`worldsketch.py`), which trace a coastline and flood-fill it, and whose land only
survives on plates that happen to be continental, a painted map is the land mask itself, and
generation keeps it: after generation every surface node is above sea level exactly where
the painting is land at that node's position.

The pipeline:

1. `parse_painted_image` classifies each pixel as water (blue leads red and green by
   `_WATER_BLUE_MARGIN`) or land, and marks brown land as mountain. `import_image` does the
   same for an image from another program, falling back to the outline convention when the
   image has almost no blue in it (a black coastline or silhouette on white).
2. `painted_geography` turns the mask into a `continent_layout.ContinentGeography` on the
   whole-sphere layout lattice: the painted land plus a `PAINTED_SHELF_KM` apron of
   submerged continental crust, one continent per connected landmass, and no generated
   cores or belts.
3. `lithosphere_plate.painted_layout` lays plates over it with the same partition random
   worlds use (`plate_partition`), and `lithosphere_plate._generate_cratons_first` builds
   the mixed-crust plates, reading each node's land/sea from the painting rather than from
   the relief noise.
4. `pin_painted_coastline` runs after the generation-time relief passes and corrects any
   node the noise or the passes pushed across sea level, by thickening or thinning its crust
   by just enough.

Cratons come from the usual generation seeding (`cratons.seed_initial_cratons`, the deep
interiors of the continents) unless the request turns them off.
"""

from __future__ import annotations

import io
from typing import TYPE_CHECKING

import numpy as np
from PIL import Image

from . import lithosphere, worldsketch
from .continent_layout import ContinentGeography
from .elevation_lines import PLANET_RADIUS_KM
from .layout_lattice import Lattice

if TYPE_CHECKING:
    from .world import World

# The painted map's grid: the in-app canvas's own resolution, 0.25 degree cells (~28 km at
# the equator), finer than the default node spacing (125 km) so every node reads its own
# pixel. Row 0 is the north pole, column 0 the antimeridian, as in worldsketch.
PAINT_GRID_W = 1440
PAINT_GRID_H = 720

# The in-app painter's colors (PlanetPainter.tsx). The classifier below only needs water to
# be clearly blue and mountains clearly brown, so maps from other programs work too.
PAINT_WATER_COLOR = "#2b5d9e"
PAINT_LAND_COLOR = "#4f9a3e"
PAINT_MOUNTAIN_COLOR = "#8b5a2b"

# A pixel is water when its blue channel leads both red and green by more than this (0-255).
# Small enough for the pale blue seas of common map styles (OpenStreetMap's #aad3df leads by
# 12), large enough that grey, white and green land never qualify.
_WATER_BLUE_MARGIN = 8
# Brown mountains: red leads blue by more than this, and red >= green.
_MOUNTAIN_RED_MARGIN = 40
# An imported image with less than this share of water pixels isn't a painted map: it is
# read with the outline convention instead (worldsketch.py).
_PAINTED_MIN_WATER_SHARE = 0.01

# Submerged continental crust around painted land: the continental shelf. Earth's shelves
# average ~80 km wide but reach several hundred; 150 km is about one default node spacing,
# enough that a coast isn't a continent/ocean crust contact. Painted water inside it stays
# water: the shelf's crust is seeded below sea level.
PAINTED_SHELF_KM = 150.0

# Pinned coastline margins: a painted land node left at or below sea level is raised to this
# much above it, and a painted water node left above it is lowered to this much below.
PINNED_LAND_ELEVATION_M = 20.0
PINNED_WATER_DEPTH_M = 20.0


def _hex_rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _classify(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(land, mountain) boolean masks for an (H, W, 3) uint8 image."""
    r = rgb[..., 0].astype(np.int16)
    g = rgb[..., 1].astype(np.int16)
    b = rgb[..., 2].astype(np.int16)
    water = b - np.maximum(r, g) > _WATER_BLUE_MARGIN
    mountain = ~water & (r - b > _MOUNTAIN_RED_MARGIN) & (r >= g)
    return ~water, mountain


def _resample(mask: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    """Boolean `mask` resampled to (out_h, out_w) by majority (box filter), so a painted
    region keeps its outline at any source size."""
    if mask.shape == (out_h, out_w):
        return mask.copy()
    img = Image.fromarray(mask.astype(np.uint8) * 255)
    return np.asarray(img.resize((out_w, out_h), Image.BOX)) >= 128


def _masks(land: np.ndarray, mountain: np.ndarray) -> worldsketch.SketchMasks:
    land = _resample(land, PAINT_GRID_H, PAINT_GRID_W)
    mountain = _resample(mountain, PAINT_GRID_H, PAINT_GRID_W) & land
    return worldsketch.SketchMasks(land=land, mountain=mountain, river=np.zeros_like(land))


def parse_painted_image(image_bytes: bytes) -> worldsketch.SketchMasks:
    """A painted map (PNG, JPEG or WebP) as land and mountain masks on the
    `PAINT_GRID_H` x `PAINT_GRID_W` grid; any size is stretched onto it. Raises `ValueError`
    for bytes that aren't an image."""
    land, mountain = _classify(worldsketch.decode_rgb(image_bytes))
    return _masks(land, mountain)


def import_image(image_bytes: bytes) -> worldsketch.SketchMasks:
    """An image from another program as land and mountain masks: a painted map when at
    least `_PAINTED_MIN_WATER_SHARE` of it is blue, else an outline sketch (a dark coastline
    or silhouette on a light background, `worldsketch.parse_sketch_image`), flood-filled
    from the corners. Raises `ValueError` for bytes that aren't an image."""
    rgb = worldsketch.decode_rgb(image_bytes)
    land, mountain = _classify(rgb)
    if np.mean(~land) >= _PAINTED_MIN_WATER_SHARE:
        return _masks(land, mountain)
    outline = worldsketch.parse_sketch_rgb(rgb)
    return _masks(outline.land, outline.mountain)


def render_png(masks: worldsketch.SketchMasks) -> bytes:
    """`masks` painted in the in-app colors, as a PNG the painter can open and edit."""
    rgb = np.empty(masks.land.shape + (3,), dtype=np.uint8)
    rgb[:] = _hex_rgb(PAINT_WATER_COLOR)
    rgb[masks.land] = _hex_rgb(PAINT_LAND_COLOR)
    rgb[masks.mountain & masks.land] = _hex_rgb(PAINT_MOUNTAIN_COLOR)
    out = io.BytesIO()
    Image.fromarray(rgb).save(out, format="PNG", optimize=True)
    return out.getvalue()


def painted_geography(lat: Lattice, masks: worldsketch.SketchMasks) -> tuple[ContinentGeography, np.ndarray]:
    """The painted map on the layout lattice: `(geography, land)`. `land` is each lattice
    point's painted land; the geography's continents are its connected landmasses, each
    widened by the `PAINTED_SHELF_KM` shelf (a shelf point joins its nearest landmass), with
    no cores or belts and every continental point margin."""
    from scipy.sparse.csgraph import connected_components

    land = masks.sample_land(lat.xyz)
    continent = np.full(lat.size, -1, dtype=np.int64)
    if np.any(land):
        graph = lat.graph(ring=True).tocsr()
        sub = graph[land][:, land]
        _, labels = connected_components(sub, directed=False)
        land_idx = np.flatnonzero(land)
        continent[land_idx] = labels
        shelf_chord = 2.0 * np.sin(PAINTED_SHELF_KM / PLANET_RADIUS_KM / 2.0)
        from scipy.spatial import cKDTree

        dist, nearest = cKDTree(lat.xyz[land_idx]).query(lat.xyz, distance_upper_bound=shelf_chord, workers=-1)
        shelf = ~land & np.isfinite(dist)
        continent[shelf] = labels[nearest[shelf]]
    continental = continent >= 0
    areas = np.bincount(continent[continental], weights=lat.area_km2[continental]) if np.any(continental) else np.zeros(0)
    geography = ContinentGeography(
        lattice=lat,
        continent=continent,
        core=np.full(lat.size, -1, dtype=np.int64),
        belt=np.zeros(lat.size, dtype=bool),
        margin=continental,
        nuclei=np.zeros((0, 3)),
        nucleus_craton=np.zeros(0, dtype=np.int64),
        nucleus_continent=np.zeros(0, dtype=np.int64),
        continent_area_km2=areas,
        requested_continent_count=len(areas),
    )
    return geography, land


def coastline_mismatch(world: "World", masks: worldsketch.SketchMasks) -> int:
    """How many surface nodes sit on the wrong side of sea level for the painting."""
    wrong = 0
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if len(points):
            wrong += int(np.count_nonzero(masks.sample_land(points) != (elevation > world.sea_level_m)))
    return wrong


def pin_painted_coastline(world: "World", masks: worldsketch.SketchMasks) -> int:
    """Put every surface node back on its painted side of sea level, changing crustal
    thickness (via `lithosphere.back_elevation_gain_fields`) by just enough to stand
    `PINNED_LAND_ELEVATION_M` above it or `PINNED_WATER_DEPTH_M` below it. Returns how many
    nodes moved."""
    moved = 0
    sea = world.sea_level_m
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if not len(points):
            continue
        painted_land = masks.sample_land(points)
        sunk = painted_land & (elevation <= sea)
        raised = ~painted_land & (elevation > sea)
        fix = sunk | raised
        if not np.any(fix):
            continue
        target = np.where(painted_land, sea + PINNED_LAND_ELEVATION_M, sea - PINNED_WATER_DEPTH_M)
        hc, new_elevation = lithosphere.back_elevation_gain_fields(
            elevation,
            plate.collect("crustal_thickness_m"),
            plate.collect("mantle_lithosphere_thickness_m"),
            plate.collect("crust_type_code"),
            plate.crust_type,
            target - elevation,
            fix,
        )
        plate.set_fields_on_plate(crustal_thickness_m=hc, elevation=new_elevation)
        moved += int(np.count_nonzero(fix))
    return moved
