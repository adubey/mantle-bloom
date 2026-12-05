import io
from types import SimpleNamespace

import numpy as np
import pytest
from app import painted_world, worldsketch
from app.elevation_lines import line_spacing_rad
from app.layout_lattice import arc_km, lattice
from app.lithosphere_plate import generate_plates
from app.plates import node_is_continental
from scipy.spatial import cKDTree
from PIL import Image, ImageDraw

H, W = painted_world.PAINT_GRID_H, painted_world.PAINT_GRID_W


def _png(rgb: np.ndarray, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    Image.fromarray(rgb).save(buf, format=fmt)
    return buf.getvalue()


def _rgb(color: str) -> tuple[int, int, int]:
    return painted_world._hex_rgb(color)


def _painted(land: np.ndarray, mountain: np.ndarray | None = None) -> np.ndarray:
    rgb = np.empty(land.shape + (3,), dtype=np.uint8)
    rgb[:] = _rgb(painted_world.PAINT_WATER_COLOR)
    rgb[land] = _rgb(painted_world.PAINT_LAND_COLOR)
    if mountain is not None:
        rgb[mountain] = _rgb(painted_world.PAINT_MOUNTAIN_COLOR)
    return rgb


def _ellipse(cx: float, cy: float, rx: float, ry: float, shape=(H, W)) -> np.ndarray:
    yy, xx = np.mgrid[0 : shape[0], 0 : shape[1]]
    return ((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2 < 1.0


def _masks(land: np.ndarray) -> worldsketch.SketchMasks:
    return worldsketch.SketchMasks(land=land, mountain=np.zeros_like(land), river=np.zeros_like(land))


def test_parse_painted_image_reads_land_water_and_mountains_exactly():
    land = _ellipse(500, 300, 300, 150)
    mountain = land & _ellipse(500, 300, 30, 100)
    masks = painted_world.parse_painted_image(_png(_painted(land, mountain)))
    assert np.array_equal(masks.land, land)
    assert np.array_equal(masks.mountain, mountain)
    assert not masks.river.any()


def test_parse_painted_image_reads_pale_map_blue_as_water():
    # OpenStreetMap's sea colour, with white and grey land: blue leads by 12.
    rgb = np.empty((H, W, 3), dtype=np.uint8)
    rgb[:] = (170, 211, 223)
    rgb[:, : W // 4] = (255, 255, 255)
    rgb[:, W // 4 : W // 2] = (128, 128, 128)
    masks = painted_world.parse_painted_image(_png(rgb))
    assert masks.land[:, : W // 2].all()
    assert not masks.land[:, W // 2 :].any()


def test_parse_painted_image_stretches_any_size_onto_the_grid():
    land = _ellipse(250, 150, 150, 75, shape=(H // 2, W // 2))
    masks = painted_world.parse_painted_image(_png(_painted(land)))
    assert masks.land.shape == (H, W)
    assert abs(masks.land.mean() - land.mean()) < 0.005


def test_parse_painted_image_rejects_bytes_that_are_not_an_image():
    with pytest.raises(ValueError):
        painted_world.parse_painted_image(b"not an image")


def test_render_png_round_trips_through_the_parser():
    land = _ellipse(700, 400, 200, 120)
    mountain = land & _ellipse(700, 400, 20, 80)
    masks = painted_world.parse_painted_image(_png(_painted(land, mountain)))
    again = painted_world.parse_painted_image(painted_world.render_png(masks))
    assert np.array_equal(again.land, masks.land)
    assert np.array_equal(again.mountain, masks.mountain)


def test_import_image_flood_fills_an_outline_drawing():
    img = Image.new("RGB", (worldsketch.SKETCH_GRID_W, worldsketch.SKETCH_GRID_H), "white")
    cx, cy, r = worldsketch.SKETCH_GRID_W // 2, worldsketch.SKETCH_GRID_H // 2, 60
    ImageDraw.Draw(img).ellipse((cx - r, cy - r, cx + r, cy + r), outline="black", width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    masks = painted_world.import_image(buf.getvalue())
    assert masks.land.shape == (H, W)
    assert masks.land[H // 2, W // 2]
    assert not masks.land[0, 0]
    assert 0.0 < masks.land.mean() < 0.2


def test_import_image_keeps_a_painted_map_as_painted():
    land = _ellipse(500, 300, 300, 150)
    masks = painted_world.import_image(_png(_painted(land)))
    assert np.array_equal(masks.land, land)


def _outline_with_rivers(river_width: int) -> bytes:
    """An outline island on white with many blue river strokes inside it: well over 1% of
    the image is blue, but only as thin lines."""
    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)
    draw.ellipse((420, 160, 1020, 560), outline="black", width=4)
    for x in range(480, 980, 25):
        draw.line((x, 220, x + 20, 500), fill=worldsketch.RIVER_COLOR, width=river_width)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_import_image_reads_thin_blue_rivers_as_an_outline_not_a_sea():
    image = _outline_with_rivers(river_width=5)
    rgb = np.asarray(Image.open(io.BytesIO(image)).convert("RGB"))
    assert np.mean(~painted_world._classify(rgb)[0]) > 0.01
    masks = painted_world.import_image(image)
    assert not masks.land[0, 0]
    assert masks.land[H // 2, W // 2]
    assert abs(masks.land.mean() - _ellipse(720, 360, 300, 200).mean()) < 0.03


def test_import_image_reads_a_filled_map_on_white_as_land_on_sea():
    land = _ellipse(500, 300, 300, 150) | _ellipse(1100, 450, 120, 90)
    mountain = land & _ellipse(500, 300, 30, 100)
    rgb = np.full((H, W, 3), 255, dtype=np.uint8)
    rgb[land] = (90, 170, 70)
    rgb[mountain] = _rgb(painted_world.PAINT_MOUNTAIN_COLOR)
    masks = painted_world.import_image(_png(rgb))
    assert np.array_equal(masks.land, land)
    assert np.array_equal(masks.mountain, mountain)


def test_import_image_still_reads_a_black_silhouette_on_white():
    rgb = np.full((H, W, 3), 255, dtype=np.uint8)
    land = _ellipse(700, 360, 250, 150)
    rgb[land] = 0
    masks = painted_world.import_image(_png(rgb))
    assert abs(masks.land.mean() - land.mean()) < 0.01
    assert not masks.land[0, 0]


def test_painted_geography_gives_each_landmass_its_own_continent_with_a_shelf():
    land = _ellipse(400, 360, 120, 120) | _ellipse(1100, 360, 120, 120)
    lat = lattice(line_spacing_rad(1.0))
    geography, lattice_land = painted_world.painted_geography(lat, _masks(land))
    assert np.array_equal(lattice_land, _masks(land).sample_land(lat.xyz))
    continents = np.unique(geography.continent[lattice_land])
    assert len(continents) == 2
    shelf = geography.is_continental & ~lattice_land
    assert shelf.any()
    assert not geography.is_core.any()
    assert not geography.belt.any()
    # Every shelf point lies within the shelf width of painted land.
    gap_km = arc_km(cKDTree(lat.xyz[lattice_land]).query(lat.xyz[shelf])[0])
    assert np.all(gap_km <= painted_world.PAINTED_SHELF_KM + 1e-6)


def test_painted_geography_with_no_land_is_all_ocean():
    lat = lattice(line_spacing_rad(1.0))
    geography, land = painted_world.painted_geography(lat, _masks(np.zeros((H, W), dtype=bool)))
    assert not land.any()
    assert not geography.is_continental.any()


def test_generate_plates_painted_puts_land_exactly_where_painted():
    # Three landmasses, one across the antimeridian, at the default node density.
    land = _ellipse(500, 300, 300, 150) | _ellipse(1000, 500, 40, 40)
    land[200:330, :80] = True
    land[200:330, 1380:] = True
    masks = _masks(land)
    plates = generate_plates(seed=3, num_plates=10, node_density=1.0, painted=masks)
    wrong = 0
    for plate in plates:
        points, elevation = plate.all_points_and_elevation()
        wrong += int(np.count_nonzero(masks.sample_land(points) != (elevation > 0.0)))
    assert wrong == 0
    assert len(plates) >= 10


def test_generate_plates_painted_land_is_continental_crust():
    masks = _masks(_ellipse(700, 360, 250, 150))
    for plate in generate_plates(seed=5, num_plates=10, node_density=0.5, painted=masks):
        points, _ = plate.all_points_and_elevation()
        assert np.all(node_is_continental(plate)[masks.sample_land(points)])


def test_generate_plates_painted_with_no_land_is_all_ocean():
    plates = generate_plates(seed=5, num_plates=10, node_density=0.5, painted=_masks(np.zeros((H, W), dtype=bool)))
    assert all(np.all(p.collect("elevation") < 0.0) for p in plates)


def test_generate_plates_painted_all_land_is_all_dry_continental_crust():
    masks = _masks(np.ones((H, W), dtype=bool))
    lat = lattice(line_spacing_rad(0.5))
    geography, land = painted_world.painted_geography(lat, masks)
    assert land.all()
    assert len(np.unique(geography.continent)) == 1
    plates = generate_plates(seed=5, num_plates=10, node_density=0.5, painted=masks)
    for plate in plates:
        assert np.all(plate.collect("elevation") > 0.0)
        assert np.all(node_is_continental(plate))


def test_pin_painted_coastline_moves_only_nodes_on_the_wrong_side():
    masks = _masks(_ellipse(700, 360, 250, 150))
    plates = generate_plates(seed=5, num_plates=10, node_density=0.5, painted=masks)
    world = SimpleNamespace(plates=plates, sea_level_m=0.0)
    # Sink one painted land node and lift one painted water node.
    sunk = raised = None
    for plate in plates:
        points, elevation = plate.all_points_and_elevation()
        is_land = masks.sample_land(points)
        if sunk is None and is_land.any():
            sunk = (plate, int(np.flatnonzero(is_land)[0]))
        if raised is None and (~is_land).any():
            raised = (plate, int(np.flatnonzero(~is_land)[0]))
    for (plate, i), value in ((sunk, -300.0), (raised, 400.0)):
        elevation = plate.collect("elevation").copy()
        elevation[i] = value
        plate.set_fields_on_plate(elevation=elevation)
    before = {id(p): p.collect("elevation").copy() for p in plates}

    assert painted_world.coastline_mismatch(world, masks) == 2
    assert painted_world.pin_painted_coastline(world, masks) == 2
    assert painted_world.coastline_mismatch(world, masks) == 0
    (sunk_plate, si), (raised_plate, ri) = sunk, raised
    assert sunk_plate.collect("elevation")[si] == pytest.approx(painted_world.PINNED_LAND_ELEVATION_M, abs=1.0)
    assert raised_plate.collect("elevation")[ri] == pytest.approx(-painted_world.PINNED_WATER_DEPTH_M, abs=1.0)
    for plate in plates:
        changed = plate.collect("elevation") != before[id(plate)]
        assert changed.sum() <= 2
