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


# --- Drawn plates -----------------------------------------------------------------------


def _label_png(label: np.ndarray) -> bytes:
    rgb = np.zeros(label.shape + (3,), dtype=np.uint8)
    rgb[..., 0] = label
    return _png(rgb)


def _quarters() -> np.ndarray:
    """Four plates, one per 90 degrees of longitude."""
    return np.broadcast_to(np.arange(W) // (W // 4), (H, W)).copy()


def _plates(label: np.ndarray, settings=None) -> painted_world.PaintedPlates:
    count = int(label.max()) + 1
    return painted_world.PaintedPlates(label=label, plates=settings or [painted_world.PaintedPlate()] * count)


@pytest.mark.parametrize("radius_ratio", [0.5, 1.0, 2.0])
def test_plate_motion_omega_moves_its_point_at_the_requested_velocity(radius_ratio):
    from app import geometry, mantle

    radius_km = radius_ratio * mantle.PLANET_RADIUS_KM
    motion = painted_world.PlateMotion(lat_deg=30.0, lon_deg=60.0, east_cm_per_yr=3.0, north_cm_per_yr=-4.0)
    p = geometry.latlon_to_xyz(np.radians(30.0), np.radians(60.0))
    velocity = np.cross(motion.omega(radius_km), p)
    east = np.array([-np.sin(np.radians(60.0)), np.cos(np.radians(60.0)), 0.0])
    to_cm = lambda v: mantle.rad_per_yr_to_cm_per_yr(v, radius_km)  # noqa: E731
    assert to_cm(np.linalg.norm(velocity)) == pytest.approx(5.0)
    assert to_cm(velocity @ east) == pytest.approx(3.0)
    assert to_cm(velocity @ np.cross(p, east)) == pytest.approx(-4.0)


def test_painted_layout_converts_plate_motion_at_planet_radius():
    from app import mantle
    from app.lithosphere_plate import painted_layout

    masks = _masks(_ellipse(500, 300, 300, 150))
    motion = painted_world.PlateMotion(lat_deg=0.0, lon_deg=-135.0, east_cm_per_yr=4.0, north_cm_per_yr=0.0)
    settings = [painted_world.PaintedPlate(motion=motion)] + [painted_world.PaintedPlate()] * 3
    earth = painted_layout(
        5, masks, node_density=0.5, plates=_plates(_quarters(), settings),
        planet_radius_km=mantle.PLANET_RADIUS_KM,
    )
    large = painted_layout(
        5, masks, node_density=0.5, plates=_plates(_quarters(), settings),
        planet_radius_km=2.0 * mantle.PLANET_RADIUS_KM,
    )
    assert np.allclose(large.plate_motions[0], motion.omega(2.0 * mantle.PLANET_RADIUS_KM))
    assert np.linalg.norm(large.plate_motions[0]) == pytest.approx(0.5 * np.linalg.norm(earth.plate_motions[0]))


def test_parse_plate_image_reads_each_pixels_plate():
    settings = [painted_world.PaintedPlate()] * 4
    plates = painted_world.parse_plate_image(_label_png(_quarters()), settings)
    assert np.array_equal(plates.label, _quarters())
    assert plates.plates == settings


@pytest.mark.parametrize(
    "label, settings, message",
    [
        (np.zeros((H // 2, W // 2), dtype=int), [painted_world.PaintedPlate()] * 2, "must be"),
        (_quarters(), [painted_world.PaintedPlate()] * 3, "no settings"),
        (np.zeros((H, W), dtype=int), [painted_world.PaintedPlate()], "2 to"),
        (_quarters(), [painted_world.PaintedPlate(crust="granite")] * 4, "crust type"),
        (_quarters(), [painted_world.PaintedPlate(motion=painted_world.PlateMotion(0.0, 0.0, 20.0, 0.0))] * 4, "cm/yr"),
        (_quarters(), [painted_world.PaintedPlate(motion=painted_world.PlateMotion(0.0, float("nan"), 3.0, 0.0))] * 4, "finite"),
        (_quarters(), [painted_world.PaintedPlate(motion=painted_world.PlateMotion(0.0, float("inf"), 3.0, 0.0))] * 4, "finite"),
    ],
)
def test_parse_plate_image_rejects_bad_maps_and_settings(label, settings, message):
    with pytest.raises(ValueError, match=message):
        painted_world.parse_plate_image(_label_png(label), settings)


def test_drawn_partition_keeps_each_drawn_plate_and_its_settings():
    lat = lattice(line_spacing_rad(1.0))
    settings = [painted_world.PaintedPlate(crust=c) for c in ("auto", "continental", "oceanic", "auto")]
    partition, kept = painted_world.drawn_partition(lat, _plates(_quarters(), settings))
    assert kept == settings
    assert np.array_equal(partition.plate, _plates(_quarters()).sample(lat.xyz))
    # Each site lies on its own plate.
    assert np.array_equal(partition.plate[lat.tree.query(partition.sites)[1]], np.arange(4))


def test_drawn_partition_merges_a_plate_too_small_to_keep():
    label = _quarters()
    label[355:365, 175:185] = 4  # ~250 km across: a few lattice points
    settings = [painted_world.PaintedPlate()] * 4 + [painted_world.PaintedPlate(crust="oceanic")]
    lat = lattice(line_spacing_rad(1.0))
    partition, kept = painted_world.drawn_partition(lat, _plates(label, settings))
    assert len(kept) == 4
    assert np.array_equal(np.unique(partition.plate), np.arange(4))


def test_drawn_partition_with_fewer_than_two_plates_is_none():
    label = np.zeros((H, W), dtype=int)
    label[355:365, 175:185] = 1
    assert painted_world.drawn_partition(lattice(line_spacing_rad(1.0)), _plates(label)) is None


def test_plate_crust_type_decides_the_shelf_near_its_land():
    from app.lithosphere_plate import painted_layout

    # One continent split down the middle by the boundary between plates 0 and 1.
    masks = _masks(_ellipse(360, 360, 200, 150))
    settings = [painted_world.PaintedPlate(crust="continental"), painted_world.PaintedPlate(crust="oceanic")]
    settings += [painted_world.PaintedPlate()] * 2
    layout = painted_layout(5, masks, node_density=1.0, plates=_plates(_quarters(), settings)).layout
    shelf = layout.is_continental & ~layout.land
    assert shelf[layout.plate == 0].any()
    assert not shelf[layout.plate == 1].any()
    assert layout.land[layout.plate == 1].any()


def test_generate_plates_with_drawn_plates_keeps_the_coastline_and_the_plates():
    from app.lithosphere_plate import painted_layout

    masks = _masks(_ellipse(500, 300, 300, 150))
    drawn = _plates(_quarters())
    setup = painted_layout(5, masks, node_density=0.5, plates=drawn)
    plates = generate_plates(seed=5, node_density=0.5, painted=masks, cratons_first_setup=setup)
    assert len(plates) == 4
    for plate in plates:
        points, elevation = plate.all_points_and_elevation()
        assert np.all(masks.sample_land(points) == (elevation > 0.0))
        assert np.mean(drawn.sample(points) == plate.plate_id) > 0.97


def test_fit_plate_motions_steers_the_flow_under_a_requested_plate():
    from app import mantle
    from app.lithosphere_plate import painted_layout

    masks = _masks(_ellipse(500, 300, 300, 150))
    motion = painted_world.PlateMotion(lat_deg=0.0, lon_deg=-135.0, east_cm_per_yr=6.0, north_cm_per_yr=0.0)
    setup = painted_layout(5, masks, node_density=0.5, plates=_plates(_quarters(), [painted_world.PaintedPlate(motion=motion)] + [painted_world.PaintedPlate()] * 3))
    plates = generate_plates(seed=5, node_density=0.5, painted=masks, cratons_first_setup=setup)
    assert set(setup.plate_motions) == {0}
    base = mantle.generate_convection_centers(np.random.default_rng(1), 8)
    assert painted_world.fit_plate_motions(plates, {}, base) is base
    centers = painted_world.fit_plate_motions(plates, setup.plate_motions, base)
    assert len(centers) > len(base)
    points = plates[0].all_points_and_elevation()[0]
    target = np.cross(setup.plate_motions[0], points)

    def mean_cosine(flow):
        return float(np.mean(np.sum(flow * target, axis=1) / (np.linalg.norm(flow, axis=1) * np.linalg.norm(target, axis=1))))

    assert mean_cosine(mantle.flow_at(points, centers)) > max(0.5, mean_cosine(mantle.flow_at(points, base)) + 0.2)


def test_suggest_plate_boundaries_close_off_the_layouts_plates():
    from scipy import ndimage

    from app.lithosphere_plate import painted_layout

    masks = _masks(_ellipse(500, 300, 300, 150))
    png = painted_world.suggest_plate_boundaries(masks, seed=5, num_plates=10, node_density=0.5)
    image = np.asarray(Image.open(io.BytesIO(png)))
    assert image.shape == (H, W, 4)
    line = image[..., 3] > 0
    assert np.all(image[line] == 255)
    # The regions between the lines, joined across the antimeridian, are the layout's plates.
    regions, _ = ndimage.label(~line)
    joined = {(a, b) for a, b in zip(regions[:, 0], regions[:, -1]) if a and b}
    parent = {}

    def find(x):
        while parent.get(x, x) != x:
            x = parent[x]
        return x

    for a, b in joined:
        parent[find(a)] = find(b)
    count = len({find(r) for r in np.unique(regions) if r})
    assert count == painted_layout(5, masks, 10, 0.5).layout.num_plates
