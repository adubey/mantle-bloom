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
   same for an image from another program with a blue sea; without one, it reads a filled
   colored map on a light background as land on near-white sea, and anything else with the
   outline convention (a black coastline or silhouette on white).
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
from dataclasses import dataclass
from collections.abc import Sequence
from typing import Any, Protocol


class PaintedWorldHost(Protocol):
    """Minimum host surface read/updated by painted coastline pinning."""

    plates: Sequence[Any]
    sea_level_m: float

from . import compute_threads

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

from . import geometry, lithosphere, mantle, worldsketch
from .continent_layout import ContinentGeography
from .layout_lattice import Lattice
from .plate_partition import MICROPLATE_MIN_CELLS, PlatePartition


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
# Reading an imported image (`import_image`). A region counts only where it survives a
# morphological opening `_REGION_OPENING_FRACTION` of the image height across (8 px on a
# 720-px-high map, about 2 degrees), so thin strokes -- an outline sketch's blue rivers or
# brown mountains -- never count as a painted sea or a filled landmass. An image is a painted
# map when at least `_REGION_MIN_SHARE` of it is such a blue region.
_REGION_OPENING_FRACTION = 1.0 / 90.0
_REGION_MIN_SHARE = 0.01
# Otherwise, when at least `_REGION_MIN_SHARE` of it is a filled colored region (chroma above
# `_FILLED_MIN_CHROMA`), it is a filled map on a light background: near-white (every channel
# at least `_LIGHT_MIN_CHANNEL`) is sea and the rest land. Failing both, it is an outline
# sketch (worldsketch.py): a dark coastline or silhouette on white.
_FILLED_MIN_CHROMA = 40
_LIGHT_MIN_CHANNEL = 200

# Submerged continental crust around painted land: the continental shelf. Earth's shelves
# average ~80 km wide but reach several hundred; 150 km is about one default node spacing,
# enough that a coast isn't a continent/ocean crust contact. Painted water inside it stays
# water: the shelf's crust is seeded below sea level.
PAINTED_SHELF_KM = 150.0

# Pinned coastline margins: a painted land node left at or below sea level is raised to this
# much above it, and a painted water node left above it is lowered to this much below.
PINNED_LAND_ELEVATION_M = 20.0
PINNED_WATER_DEPTH_M = 20.0

# Drawn plates (the painter's Plates, Motion and Type steps). A plate label map is a lossless
# PNG on the paint grid whose red channel is each pixel's plate index, at most
# `MAX_PAINTED_PLATES` plates. A drawn plate keeps only its largest connected piece on the
# layout lattice, and only if that has `MICROPLATE_MIN_CELLS` (times the node density) points,
# the smallest plate a random world's partition makes; the rest joins its neighbours.
MAX_PAINTED_PLATES = 64
PLATE_CRUST_TYPES = ("auto", "continental", "oceanic")
# The fastest motion a drawn plate may ask for: the plate solver's own cap.
MAX_PLATE_SPEED_CM_PER_YR = mantle.rad_per_yr_to_cm_per_yr(mantle.MAX_PLATE_RATE)
# Suggested plate boundaries (`suggest_plate_boundaries`) are drawn this many pixels wide.
_SUGGESTED_BOUNDARY_PX = 3
# Requested plate motions are fitted with mantle centers at `_FIT_CENTER_COUNT` fixed,
# evenly spread positions (about one per `mantle.FIT_CENTER_FALLOFF_RAD`), against
# `_FIT_SAMPLES_PER_PLATE` points on each plate. A center's flow is radial about it, so the
# fit cannot follow a large plate's rigid rotation everywhere: in a five-plate probe the
# first solved motion was within ~25% of a 4-12 cm/yr request and pointed within ~40
# degrees of it, while slow (~1 cm/yr) requests are dominated by boundary forces.
_FIT_CENTER_COUNT = 48
_FIT_SAMPLES_PER_PLATE = 48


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


def _region_share(mask: np.ndarray) -> float:
    """Share of `mask` left after an opening that erases strokes thinner than
    `_REGION_OPENING_FRACTION` of the image height."""
    size = max(3, round(mask.shape[0] * _REGION_OPENING_FRACTION))
    return float(np.mean(ndimage.binary_opening(mask, structure=np.ones((size, size), dtype=bool))))


def import_image(image_bytes: bytes) -> worldsketch.SketchMasks:
    """An image from another program as land and mountain masks (see `_REGION_*` above):
    - a painted map when it has a blue sea: blue is water, everything else land;
    - a filled map on a light background when it has a filled colored region and no blue
      sea: near-white is water, everything else land;
    - otherwise an outline sketch (a dark coastline or silhouette on white,
      `worldsketch.parse_sketch_image`), flood-filled from the corners.
    Raises `ValueError` for bytes that aren't an image."""
    rgb = worldsketch.decode_rgb(image_bytes)
    land, mountain = _classify(rgb)
    if _region_share(~land) >= _REGION_MIN_SHARE:
        return _masks(land, mountain)
    chroma = rgb.max(axis=-1).astype(np.int16) - rgb.min(axis=-1).astype(np.int16)
    if _region_share(chroma > _FILLED_MIN_CHROMA) >= _REGION_MIN_SHARE:
        light = np.all(rgb >= _LIGHT_MIN_CHANNEL, axis=-1)
        return _masks(~light, mountain & ~light)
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


def painted_geography(
    lat: Lattice, masks: worldsketch.SketchMasks, shelf_allowed: np.ndarray | None = None
) -> tuple[ContinentGeography, np.ndarray]:
    """The painted map on the layout lattice: `(geography, land)`. `land` is each lattice
    point's painted land; the geography's continents are its connected landmasses, each
    widened by the `PAINTED_SHELF_KM` shelf (a shelf point joins its nearest landmass) where
    `shelf_allowed` (default everywhere), with no cores or belts and every continental point
    margin."""
    land = masks.sample_land(lat.xyz)
    continent = np.full(lat.size, -1, dtype=np.int64)
    if np.any(land):
        graph = lat.graph(ring=True).tocsr()
        sub = graph[land][:, land]
        _, labels = connected_components(sub, directed=False)
        land_idx = np.flatnonzero(land)
        continent[land_idx] = labels
        shelf_chord = 2.0 * np.sin(PAINTED_SHELF_KM / lat.planet_radius_km / 2.0)
        dist, nearest = cKDTree(lat.xyz[land_idx]).query(lat.xyz, distance_upper_bound=shelf_chord, workers=compute_threads.QUERY_WORKERS)
        shelf = ~land & np.isfinite(dist)
        if shelf_allowed is not None:
            shelf &= shelf_allowed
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


@dataclass(frozen=True)
class PlateMotion:
    """A drawn plate's requested motion: its velocity at one point on it, east and north."""

    lat_deg: float
    lon_deg: float
    east_cm_per_yr: float
    north_cm_per_yr: float

    def omega(self, planet_radius_km: float = mantle.PLANET_RADIUS_KM) -> np.ndarray:
        """The world-frame angular velocity (rad/yr) that moves the point at this velocity:
        the rotation about the pole 90 degrees from the point, so `omega x p` is the
        velocity. Converts cm/yr to angular rate at the world's own radius (RFC 0025 §1)."""
        lat, lon = np.radians(self.lat_deg), np.radians(self.lon_deg)
        p = geometry.latlon_to_xyz(np.array(lat), np.array(lon))
        east = np.array([-np.sin(lon), np.cos(lon), 0.0])
        north = np.array([-np.sin(lat) * np.cos(lon), -np.sin(lat) * np.sin(lon), np.cos(lat)])
        velocity = mantle.cm_per_yr_to_rad_per_yr(1.0, planet_radius_km) * (
            self.east_cm_per_yr * east + self.north_cm_per_yr * north
        )
        return np.cross(p, velocity)


@dataclass(frozen=True)
class PaintedPlate:
    """A drawn plate's settings. `crust` (one of `PLATE_CRUST_TYPES`) decides its painted
    water's crust: "continental" keeps the `PAINTED_SHELF_KM` shelf near land, "oceanic"
    makes all of it oceanic crust, and "auto" is continental when the plate has painted land.
    `motion` is fitted by the mantle (`fit_plate_motions`) when set."""

    crust: str = "auto"
    motion: PlateMotion | None = None


@dataclass
class PaintedPlates:
    """Drawn plates: `label` is each paint-grid pixel's index into `plates`."""

    label: np.ndarray
    plates: list[PaintedPlate]

    def sample(self, xyz: np.ndarray) -> np.ndarray:
        row, col = worldsketch.grid_rowcol(xyz, self.label.shape[0], self.label.shape[1])
        return self.label[row, col]


def parse_plate_image(image_bytes: bytes, plates: list[PaintedPlate]) -> PaintedPlates:
    """A plate label map: a PNG of exactly `PAINT_GRID_W` x `PAINT_GRID_H` whose red channel
    is each pixel's plate index into `plates`. Raises `ValueError` for anything else, or for
    more than `MAX_PAINTED_PLATES` plates."""
    if not 2 <= len(plates) <= MAX_PAINTED_PLATES:
        raise ValueError(f"a plate map needs 2 to {MAX_PAINTED_PLATES} plates")
    try:
        img = Image.open(io.BytesIO(image_bytes), formats=("PNG",))
        img.load()
    except Exception as exc:
        raise ValueError("could not decode the plate map") from exc
    if img.size != (PAINT_GRID_W, PAINT_GRID_H):
        raise ValueError(f"the plate map must be {PAINT_GRID_W}x{PAINT_GRID_H}")
    label = np.asarray(img.convert("RGB"))[..., 0].astype(np.int64)
    if int(label.max()) >= len(plates):
        raise ValueError("the plate map names a plate it has no settings for")
    for plate in plates:
        if plate.crust not in PLATE_CRUST_TYPES:
            raise ValueError(f"unknown plate crust type {plate.crust!r}")
        m = plate.motion
        if m is None:
            continue
        values = (m.lat_deg, m.lon_deg, m.east_cm_per_yr, m.north_cm_per_yr)
        if not (np.all(np.isfinite(values)) and abs(m.lat_deg) <= 90.0 and np.hypot(m.east_cm_per_yr, m.north_cm_per_yr) <= MAX_PLATE_SPEED_CM_PER_YR):
            raise ValueError(f"a plate motion needs finite values, a latitude within 90 degrees and at most {MAX_PLATE_SPEED_CM_PER_YR:g} cm/yr")
    return PaintedPlates(label=label, plates=list(plates))


@compute_threads.bounded
def suggest_plate_boundaries(masks: worldsketch.SketchMasks, seed: int, num_plates: int | None = None, node_density: float = 1.0) -> bytes:
    """The plate boundaries a painted world without drawn plates would get
    (`lithosphere_plate.painted_layout`), as a PNG on the paint grid: opaque white lines
    `_SUGGESTED_BOUNDARY_PX` wide on transparent, for the painter to start from. The lines
    close every plate off from its neighbours under 4-connectivity, so a flood fill between
    them gives the plates back."""
    from . import lithosphere_plate

    layout = lithosphere_plate.painted_layout(seed, masks, num_plates, node_density).layout
    rows, cols = np.mgrid[0 : PAINT_GRID_H // 2, 0 : PAINT_GRID_W // 2]
    lat_rad = np.radians(90.0 - (rows + 0.5) * 360.0 / PAINT_GRID_H)
    lon_rad = np.radians((cols + 0.5) * 720.0 / PAINT_GRID_W - 180.0)
    half = layout.plate[layout.nearest(geometry.latlon_to_xyz(lat_rad, lon_rad).reshape(-1, 3))].reshape(rows.shape)
    label = np.repeat(np.repeat(half, 2, axis=0), 2, axis=1)
    edge = label != np.roll(label, -1, axis=1)
    edge[:-1] |= label[:-1] != label[1:]
    pad = _SUGGESTED_BOUNDARY_PX
    line = ndimage.binary_dilation(np.pad(edge, ((0, 0), (pad, pad)), mode="wrap"), iterations=_SUGGESTED_BOUNDARY_PX // 2)[:, pad:-pad]
    rgba = np.zeros((PAINT_GRID_H, PAINT_GRID_W, 4), dtype=np.uint8)
    rgba[line] = (255, 255, 255, 255)
    out = io.BytesIO()
    Image.fromarray(rgba, mode="RGBA").save(out, format="PNG", optimize=True)
    return out.getvalue()


def _fill_unassigned(lat: Lattice, label: np.ndarray) -> np.ndarray:
    """`label` with every -1 point given the label of an assigned neighbour, growing inwards
    from the assigned points until none is left (or nothing is assigned)."""
    graph = lat.graph().tocoo()
    label = label.copy()
    while np.any(label < 0):
        edge = (label[graph.row] < 0) & (label[graph.col] >= 0)
        if not np.any(edge):
            break
        label[graph.row[edge]] = label[graph.col[edge]]
    return label


def drawn_partition(lat: Lattice, plates: PaintedPlates, node_density: float = 1.0) -> tuple[PlatePartition, list[PaintedPlate]] | None:
    """The drawn plates on the layout lattice, as a partition and the settings of each of its
    plates. Each lattice point takes its pixel's plate; a plate keeps its largest connected
    piece if that has at least `MICROPLATE_MIN_CELLS` (times `node_density`) points, and every
    other point joins a neighbouring kept plate. A plate's site is its point nearest its
    centroid. `None` when fewer than two plates are kept."""
    label = plates.sample(lat.xyz).astype(np.int64)
    graph = lat.graph().tocoo()
    same = label[graph.row] == label[graph.col]
    same_plate = coo_matrix((np.ones(int(same.sum())), (graph.row[same], graph.col[same])), shape=graph.shape)
    _, piece = connected_components(same_plate, directed=False)
    sizes = np.bincount(piece)
    min_cells = int(np.ceil(MICROPLATE_MIN_CELLS * node_density))
    kept = np.full(lat.size, -1, dtype=np.int64)
    kept_plates: list[PaintedPlate] = []
    for user_index in np.unique(label):
        own = np.unique(piece[label == user_index])
        largest = own[np.argmax(sizes[own])]
        if sizes[largest] >= min_cells:
            kept[piece == largest] = len(kept_plates)
            kept_plates.append(plates.plates[user_index])
    if len(kept_plates) < 2:
        return None
    kept = _fill_unassigned(lat, kept)
    sites = np.empty((len(kept_plates), 3))
    for i in range(len(kept_plates)):
        members = np.flatnonzero(kept == i)
        centroid = (lat.xyz[members] * lat.area_km2[members, None]).sum(axis=0)
        sites[i] = lat.xyz[members[np.argmax(lat.xyz[members] @ centroid)]]
    partition = PlatePartition(plate=kept, initial_plate=kept.copy(), sites=sites, refine_costs=[], attempts=0)
    return partition, kept_plates


def continental_plates(partition: PlatePartition, land: np.ndarray, settings: list[PaintedPlate]) -> np.ndarray:
    """Whether each plate of `partition` is continental (see `PaintedPlate.crust`)."""
    has_land = np.bincount(partition.plate[land], minlength=len(settings)) > 0
    return np.array([s.crust == "continental" or (s.crust == "auto" and has_land[i]) for i, s in enumerate(settings)], dtype=bool)


def fit_plate_motions(
    plates: list, motions: dict[int, np.ndarray], base: list[mantle.ConvectionCenter],
    *, planet_radius_km: float = mantle.PLANET_RADIUS_KM,
) -> list[mantle.ConvectionCenter]:
    """Mantle convection centers that move the plates in `motions` (plate id -> requested
    world-frame angular velocity, rad/yr) as requested: `base` plus centers at
    `_FIT_CENTER_COUNT` fixed, evenly spread positions whose strengths are fitted
    (`mantle.fit_center_strengths`, as premade Earth's are) to the difference between the
    requested velocity and `base`'s flow at `_FIT_SAMPLES_PER_PLATE` points on each requested
    plate. The plates follow the mantle by basal drag against ridge push, slab pull and
    contact forces, so they start near the requested motion and then evolve; the other
    plates keep `base`'s flow except near the fitted centers."""
    points, residuals = [], []
    for plate in plates:
        omega = motions.get(plate.plate_id)
        if omega is None or plate.node_count() == 0:
            continue
        xyz = plate.all_points_and_elevation()[0]
        xyz = xyz[np.unique(np.linspace(0, len(xyz) - 1, _FIT_SAMPLES_PER_PLATE).astype(int))]
        points.append(xyz)
        residuals.append(np.cross(omega, xyz) - mantle.flow_at(xyz, base))
    if not points:
        return base
    return base + mantle.fit_center_strengths(
        np.concatenate(points), np.concatenate(residuals), geometry.fibonacci_sphere(_FIT_CENTER_COUNT),
        planet_radius_km=planet_radius_km,
    )


def coastline_mismatch(world: PaintedWorldHost, masks: worldsketch.SketchMasks) -> int:
    """How many surface nodes sit on the wrong side of sea level for the painting."""
    wrong = 0
    for plate in world.plates:
        points, elevation = plate.all_points_and_elevation()
        if len(points):
            wrong += int(np.count_nonzero(masks.sample_land(points) != (elevation > world.sea_level_m)))
    return wrong


def pin_painted_coastline(world: PaintedWorldHost, masks: worldsketch.SketchMasks) -> int:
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
            gravity_m_s2=float(getattr(plate, "surface_gravity_m_s2", lithosphere.GRAVITY_M_S2)),
        )
        plate.set_fields_on_plate(crustal_thickness_m=hc, elevation=new_elevation)
        moved += int(np.count_nonzero(fix))
    return moved
