"""World sampling into the globe mesh, the palette, and the payload `globe_mesh.encode` builds
from a world. The array-level mesh and encoder are tested in test_globe_mesh_core.py."""

import json
from types import SimpleNamespace

import numpy as np
import pytest
from app import elevation_palette, globe_mesh, globe_mesh_core, plates, render_image
from app.hydroclimate import biomes, climate, hydrology
from app.world import World, generate_world
from .quad_fixtures import node_points, quad_plate

from .conftest import climate_enabled
from .globe_fixtures import GOLDEN_FIXTURE, GOLDEN_HEADER, decode, fibonacci_sphere, octahedron_mesh_and_attributes


def _fake_world(**overrides) -> SimpleNamespace:
    fields = {"elapsed_years": 1.5e6, "steps_taken": 3, "sea_level_m": 12.5, "climate_density": 1.0}
    return SimpleNamespace(**(fields | overrides))


def _cloud_world(points: np.ndarray) -> SimpleNamespace:
    """Just enough World for globe_mesh: a filled node_kdtree_cache, as _node_cloud_and_tree
    returns it."""
    n = len(points)
    return _fake_world(node_kdtree_cache=(points, np.zeros(n), np.zeros(n, dtype=int), None))


def test_mesh_is_cached_until_the_node_cloud_changes():
    points = fibonacci_sphere(200)
    world = _cloud_world(points)
    first = globe_mesh.globe_mesh(world)
    assert globe_mesh.globe_mesh(world) is first
    # A step or a load replaces the node cloud tuple.
    world.node_kdtree_cache = tuple(world.node_kdtree_cache)[:3] + (None,)
    second = globe_mesh.globe_mesh(world)
    assert second is not first
    other = _cloud_world(fibonacci_sphere(100))
    assert len(globe_mesh.globe_mesh(other).positions) == 100
    assert globe_mesh.globe_mesh(world) is second


def test_mesh_cache_is_bounded():
    worlds = [_cloud_world(fibonacci_sphere(20)) for _ in range(globe_mesh._CACHE_LIMIT + 3)]
    for world in worlds:
        globe_mesh.globe_mesh(world)
    assert len(globe_mesh._mesh_cache) <= globe_mesh._CACHE_LIMIT


def test_empty_world_has_no_mesh_and_encodes_zero_counts():
    world = _fake_world(node_kdtree_cache=None, plates=[])
    assert globe_mesh.globe_mesh(world) is None
    for field in globe_mesh.FIELDS:
        header, arrays = decode(globe_mesh.encode(world, field, None, {}))
        assert header["vertex_count"] == 0
        assert header["triangle_count"] == 0
        assert all(len(values) == 0 for values in arrays.values())


@pytest.fixture(scope="module")
def small_world():
    return generate_world(5, num_plates=2, node_density=0.5)


@pytest.fixture(scope="module")
def climate_world():
    """A world that simulates climate, for the biome fields (which need one; GitHub #1295)."""
    with climate_enabled():
        return generate_world(5, num_plates=2, node_density=0.5)


def _first_land_node(world):
    offset = 0
    for plate in world.plates:
        land = plate.collect("elevation") > world.sea_level_m + 500.0
        if np.any(land):
            return plate, int(np.argmax(land)), offset
        offset += plate.node_count()
    raise AssertionError("no land node")


def test_elevation_attributes_line_up_with_the_node_order(small_world):
    world = small_world
    plate, local, offset = _first_land_node(world)
    elevation = plate.collect("elevation").copy()
    lake_depth = plate.collect("lake_depth").copy()
    elevation[local] = 1234.0
    lake_depth[local] = 5.0 * hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    plate.set_fields_on_plate(elevation=elevation, lake_depth=lake_depth)
    world.node_kdtree_cache = None
    world.node_hillshade_cache = None
    mesh = globe_mesh.globe_mesh(world)
    attributes = globe_mesh.elevation_attributes(world, mesh)
    vertex = int(np.flatnonzero(mesh.source_index == offset + local)[0])
    glacier = render_image._grounded_glacier_depth(world, *render_image._node_cloud_and_tree(world)[:2])
    assert attributes["elevation_m"][vertex] == pytest.approx(1234.0 + glacier[offset + local])
    assert attributes["lake_shore_m"][vertex] >= 5.0 * hydrology.LAKE_MIN_VISIBLE_DEPTH_M
    points = plates.collect_all_points(world.plates)[0]
    expected_ocean = hydrology.sample_is_ocean(world, points[offset + local][None, :], np.array([False]))[0]
    assert bool(attributes["flags"][vertex] & globe_mesh_core.FLAG_OCEAN) == bool(expected_ocean)
    for name, dtype in globe_mesh_core.ATTRIBUTE_SECTIONS["elevation"]:
        assert attributes[name].shape == (len(mesh.positions),)
        assert attributes[name].dtype == np.dtype(dtype)


def _rain_source(nside=32):
    lat, lon, _ = climate._build_grid(90, 180)
    rain = np.full((90, 180), 420.0)
    return SimpleNamespace(
        lat_deg=lat, lon_deg=lon, precipitation_mm=rain, is_ocean=np.zeros_like(rain, dtype=bool),
        moisture_history=SimpleNamespace(moisture_nside=nside),
        forcing=climate.ClimateForcing(23.5, 1, 1, 1, 1, 1, 1),
    )


def test_display_rain_uses_moisture_scale_wraps_and_preserves_poles():
    source = _rain_source()
    source.precipitation_mm[:, 0] = 900
    source.precipitation_mm[0] = 1200
    source.precipitation_mm[-1] = 300
    original = source.precipitation_mm.copy()
    rain = globe_mesh._display_rain(source)
    assert 420 < rain[45, -1] == rain[45, 1] < rain[45, 0] < 900
    assert rain[0].min() > 1000 and rain[-1].max() < 400
    source.moisture_history.moisture_nside = 16
    assert globe_mesh._display_rain(source)[45, 0] < rain[45, 0]
    legacy = [SimpleNamespace(moisture_nside=n) for n in (None, 0, True)]
    for history in [None, *legacy]:
        source.moisture_history = history
        np.testing.assert_array_equal(globe_mesh._display_rain(source), rain)
    np.testing.assert_array_equal(source.precipitation_mm, original)


def _land_texture(monkeypatch, source, lat, lon, ids, temp):
    shape = ids.shape
    ocean = np.isin(ids, list(biomes.OCEAN_IDS))
    depth = np.zeros(shape)
    lake = np.zeros(shape, dtype=bool)
    if ids[0, 0] == biomes.ICE_CAP:
        depth[0, 0], lake[0, 1] = 100, True
    sea = SimpleNamespace(perennial=np.zeros_like(lake), temperature_c=np.zeros(shape))
    ice = render_image._SurfaceIce(depth, lake, sea)
    air = np.full(shape, temp)
    fields = (lat, lon, None, depth, ocean, air, air, None, None, ice, None, None)
    monkeypatch.setattr(render_image, "biome_grid_dimensions", lambda _: shape)
    monkeypatch.setattr(render_image, "_classify_biome_grid", lambda *_a, **_kw: (
        fields, ids.ravel(), np.ones(ids.size), ids.ravel(),
    ))
    return globe_mesh.biome_attributes(_fake_world(climate_cache=source), None)


def test_tessellated_land_colours_cross_seasonal_threshold_without_an_id_step(monkeypatch):
    source = _rain_source()
    lat, lon = np.array([38., 37.53, 37.31]), np.array([-179.9, -20., 20., 179.9])
    ids = np.full((3, 4), biomes.koppen_index("BSh"))
    ids[2] = biomes.koppen_index("Cfa")
    ids[0, :2] = biomes.ICE_CAP
    grids = _land_texture(monkeypatch, source, lat, lon, ids, 19.)
    rgb = grids["biome_land_rgb"].astype(float)
    assert np.linalg.norm(rgb[1] - rgb[2], axis=1).max() < 5
    np.testing.assert_array_equal(grids["biome_land_id"][..., 0], ids + 1)
    np.testing.assert_array_equal(grids["biome_ocean_rgb"], biomes.BIOME_COLORS[ids])
    assert np.all(rgb[0, :2] == biomes.BIOME_COLORS[biomes.ICE_CAP])
    # A rain peak just west of the seam should also affect its eastern neighbour.
    source.precipitation_mm[:, -1] = 1500
    wrapped = _land_texture(monkeypatch, source, lat, lon, ids, 19.)["biome_land_rgb"]
    assert np.any(wrapped[1:, 0] != rgb[1:, 0])
    assert np.abs(wrapped[1:, 0].astype(int) - wrapped[1:, -1]).max() < 5


def test_fully_submerged_biome_grid_preserves_ocean_colours(monkeypatch):
    # The sampled terrain and the climate mask can disagree on a tiny island.
    ocean_id = min(biomes.OCEAN_IDS)
    ids = np.full((2, 2), ocean_id)
    grids = _land_texture(monkeypatch, _rain_source(), np.array([1., -1.]), np.array([-1., 1.]), ids, 25.)
    assert np.all(grids["biome_ocean_rgb"] == biomes.BIOME_COLORS[ocean_id])
    np.testing.assert_array_equal(grids["biome_land_rgb"], grids["biome_ocean_rgb"])


def test_warm_dry_transition_retains_a_gradual_colour_change(monkeypatch):
    source = _rain_source()
    source.precipitation_mm[:] = np.linspace(640, 1000, 180)
    ids = np.full((2, 180), biomes.koppen_index("BSh"))
    ids[0, :2] = biomes.ICE_CAP
    ids[:, 90:] = biomes.koppen_index("Aw")
    grids = _land_texture(monkeypatch, source, np.array([14., 12.]), source.lon_deg, ids, 27.)
    # Through the 820 mm/year warm aridity threshold, the hard ID jumps but the red
    # channel should change progressively from the drier to the wetter palette.
    red = grids["biome_land_rgb"][1, 30:-30, 0].astype(int)
    assert red[0] > red[-1] + 20
    assert np.abs(np.diff(red)).max() < 5


def test_coastal_and_island_colours_use_only_land_rain_and_saved_forcing(monkeypatch):
    source = _rain_source()
    source.forcing = climate.ClimateForcing(31, 0.75, 1.2, 1, 1, 1, 1, eccentricity=0.2, perihelion_sin_mean=0.6)
    source.is_ocean[:] = True
    source.is_ocean[39, 0] = False
    lat, lon = np.array([13., 11.]), np.array([-180., -178., 0., 179.9])
    ocean_id = min(biomes.OCEAN_IDS)
    ids = np.array([[biomes.ICE_CAP, biomes.ICE_CAP, ocean_id, ocean_id], [3, 3, 3, 3]])
    source.precipitation_mm[source.is_ocean] = 5000
    source.precipitation_mm[39, 1] = np.nan
    source.precipitation_mm[39, 0] = 820
    grids = _land_texture(monkeypatch, source, lat, lon, ids, 27.)
    rain = np.full(4, 820.)
    weights = biomes.classify_koppen_soft(
        np.full(4, 27.), rain, np.full(4, 11.), biomes.grid_continentality(ids == ocean_id)[1],
        axial_tilt_deg=31, **source.forcing.seasonal_kwargs("land"),
    )
    np.testing.assert_array_equal(grids["biome_land_rgb"][1], np.rint(weights.T @ biomes.BIOME_COLORS))
    assert np.all(grids["biome_ocean_rgb"] == biomes.BIOME_COLORS[ocean_id])
    assert np.all(grids["biome_ocean_id"] == ocean_id + 1)
    np.testing.assert_allclose(globe_mesh._display_rain(source), 820.)
    source.is_ocean[:] = True
    fallback = _land_texture(monkeypatch, source, lat, lon, ids, 27.)
    assert np.all(fallback["biome_land_rgb"][1] == biomes.BIOME_COLORS[3])


def test_biome_attributes_send_land_and_ocean_colour_grids(monkeypatch):
    height, width = 18, 36
    _rows, cols = np.indices((height, width))
    ocean_id = min(biomes.OCEAN_IDS)
    ids = np.where(cols < 18, 3, ocean_id)  # land in the western half
    monkeypatch.setattr(render_image, "biome_grid_dimensions", lambda _density: (height, width))
    monkeypatch.setattr(
        render_image, "_classify_biome_grid",
        lambda _world, **_kw: (None, ids.reshape(-1), np.ones(height * width), ids.reshape(-1)),
    )
    source = _rain_source()
    source.is_ocean[:] = True
    grids = globe_mesh.biome_attributes(_fake_world(climate_cache=source), None)
    land, ocean = grids["biome_land_rgb"], grids["biome_ocean_rgb"]
    assert land.shape == ocean.shape == (height, width, 3) and land.dtype == np.uint8
    # Each grid is its own side's colour everywhere: the land grid's ocean half takes the
    # nearest land cell's colour, and the reverse.
    assert np.all(land == biomes.BIOME_COLORS[3])
    assert np.all(ocean == biomes.BIOME_COLORS[ocean_id])
    assert "elevation_m" not in grids


def test_combined_attributes_sample_per_vertex_biome_shade_and_keep_unshaded_grids(monkeypatch):
    height, width = 18, 36
    _rows, cols = np.indices((height, width))
    ocean_id = min(biomes.OCEAN_IDS)
    land_id = 3
    ids = np.where(cols < 18, land_id, ocean_id)
    # Western half ramps from 0 m to 1700 m; eastern ocean sits at -2000 m .. -300 m.
    bed = np.where(cols < 18, cols * 100.0, -2000.0 + (cols - 18) * 100.0)
    ice = SimpleNamespace(glacier_depth_m=np.zeros((height, width)))
    fields = (None, None, None, bed, None, None, None, None, None, ice, None, None)

    points = np.array([
        geometry_pt
        for lat, lon in ((0.0, -175.0), (0.0, -5.0), (0.0, 20.0), (0.0, 175.0))
        for geometry_pt in [[
            np.cos(np.radians(lat)) * np.cos(np.radians(lon)),
            np.cos(np.radians(lat)) * np.sin(np.radians(lon)),
            np.sin(np.radians(lat)),
        ]]
    ], dtype=np.float32)
    mesh = globe_mesh_core.GlobeMesh(points, np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32), np.arange(4))

    monkeypatch.setattr(render_image, "biome_grid_dimensions", lambda _density: (height, width))
    monkeypatch.setattr(
        render_image, "_classify_biome_grid",
        lambda _world, **_kw: (fields, ids.reshape(-1), np.ones(height * width), ids.reshape(-1)),
    )
    monkeypatch.setattr(
        globe_mesh, "elevation_attributes",
        lambda _w, _m, **_kw: {
            "elevation_m": np.zeros(4, np.float32), "hillshade": np.ones(4, np.float32),
            "lake_shore_m": np.full(4, -1000.0, np.float32),
            "flags": np.zeros(4, np.uint8), "sea_ice_cover": np.zeros(4, np.uint8),
        },
    )
    source = _rain_source()
    source.is_ocean[:] = True
    attrs = globe_mesh.combined_attributes(_fake_world(climate_cache=source), mesh)
    # Grids stay unshaded, matching the Biome view.
    assert np.all(attrs["biome_land_rgb"] == biomes.BIOME_COLORS[land_id])
    assert np.all(attrs["biome_ocean_rgb"] == biomes.BIOME_COLORS[ocean_id])
    expected_shade = biomes.biome_relative_shade_factor(ids.reshape(-1), bed.reshape(-1)).reshape(height, width)
    row, col = climate.grid_cell_indices(np.zeros(4), np.array([-175.0, -5.0, 20.0, 175.0]), (height, width))
    # Vertex 0 (-175 deg) and vertex 1 (-5 deg) sit in land cols 0 and 17.
    # Vertex 2 (20 deg) sits in ocean col 20 -> nearest land col 17; vertex 3 (175 deg) -> nearest land col 0.
    np.testing.assert_allclose(
        attrs["biome_shade"],
        np.array([expected_shade[row[0], col[0]], expected_shade[row[1], col[1]], expected_shade[row[1], 17], expected_shade[row[0], 0]], dtype=np.float32),
    )
    assert attrs["biome_shade"][0] < attrs["biome_shade"][1]


def test_uncached_biome_texture_shares_one_climate_solve(climate_world, monkeypatch):
    snapshot = climate.require_climate(climate_world)
    monkeypatch.setattr(climate_world, "steps_taken", 0)
    monkeypatch.setattr(climate_world, "climate_cache", None)
    calls = []

    def solve(world, height, width):
        calls.append((height, width))
        return snapshot

    monkeypatch.setattr(climate, "compute_climate", solve)
    globe_mesh.biome_attributes(climate_world, None)
    assert calls == [climate.grid_dimensions(climate_world.climate_density)]
    assert climate_world.climate_cache is None


def test_combined_attributes_combine_elevation_and_biome_sections(climate_world):
    mesh = globe_mesh.globe_mesh(climate_world)
    current = climate.require_climate(climate_world)
    arrays_to_preserve = [current.precipitation_mm, current.biome_ids]
    if current.moisture_history is not None:
        arrays_to_preserve.append(current.moisture_history.rain_mm)
    originals = [a.copy() for a in arrays_to_preserve]
    attributes = globe_mesh.field_attributes(climate_world, mesh, "combined")
    biome = globe_mesh.biome_attributes(climate_world, mesh)
    for key in ("biome_land_rgb", "biome_ocean_rgb", "biome_land_id", "biome_ocean_id"):
        np.testing.assert_array_equal(attributes[key], biome[key])
    for original, array in zip(originals, arrays_to_preserve, strict=True):
        np.testing.assert_array_equal(original, array)
    payload = globe_mesh.encode(climate_world, "combined", mesh, attributes, world_id="combo")
    header, arrays = decode(payload)
    assert header["field"] == "combined"
    assert header["grids"]["biome_land_rgb"] == header["grids"]["biome_ocean_rgb"]
    for name, dtype in globe_mesh_core.ATTRIBUTE_SECTIONS["combined"]:
        assert arrays[name].shape == (len(mesh.positions),)
        assert arrays[name].dtype == np.dtype(dtype)
    for name, _dtype, components in globe_mesh_core.GRID_SECTIONS["combined"]:
        grid = header["grids"][name]
        cells = grid["height"] * grid["width"]
        assert arrays[name].shape == ((cells,) if components == 1 else (cells, components))
    # Class codes are `biome_id + 1`, as the 2D maps carry them, for the legend highlight.
    assert arrays["biome_land_id"].min() >= 1
    assert arrays["biome_land_id"].max() <= len(biomes.BIOME_NAMES)


@pytest.mark.parametrize("resample_mode", ["kdtree", "healpix"])
def test_terrain_flags_are_sent_only_when_asked_and_only_on_land(small_world, monkeypatch, resample_mode):
    # HEALPix's pixel index has no radius search, so the relief pass builds its own KD-tree.
    monkeypatch.setattr(small_world, "node_cloud_resample_mode", resample_mode)
    mesh = globe_mesh.globe_mesh(small_world)
    terrain = globe_mesh_core.FLAG_MOUNTAIN | globe_mesh_core.FLAG_PLAINS_PLATEAU
    plain = globe_mesh.field_attributes(small_world, mesh, "elevation")
    assert not np.any(plain["flags"] & terrain)
    flagged = globe_mesh.field_attributes(small_world, mesh, "elevation", terrain_relief=True)["flags"]
    _points, elevation, *_ = render_image._node_cloud_and_tree(small_world)
    on_land = elevation[mesh.source_index] > small_world.sea_level_m
    np.testing.assert_array_equal((flagged & terrain) != 0, on_land)
    assert not np.any((flagged & terrain) == terrain)


def test_palette_carries_the_render_constants():
    elevation = globe_mesh.palette("elevation")
    np.testing.assert_array_equal(elevation["stops_m"], elevation_palette._ELEVATION_STOP_E)
    np.testing.assert_array_equal(elevation["stops_rgb"], elevation_palette._ELEVATION_STOP_RGB)
    assert elevation["glacier_tone_full_elevation_m"] == render_image.GLACIER_TONE_FULL_ELEVATION_M
    assert globe_mesh.palette("biome") == {}
    combined = globe_mesh.palette("combined")
    np.testing.assert_array_equal(combined["stops_m"], elevation_palette._ELEVATION_STOP_E)
    np.testing.assert_array_equal(combined["stops_rgb"], elevation_palette._ELEVATION_STOP_RGB)
    assert combined["relief_blend_max"] == render_image.RELIEF_BLEND_MAX
    assert combined["relief_elevation_range_m"] == render_image.RELIEF_ELEVATION_RANGE_M
    assert combined["ocean_pelagic_relief_blend"] == render_image.OCEAN_PELAGIC_RELIEF_BLEND
    assert "glacier_tone_base" not in combined
    assert "glacier_tone_range" not in combined
    assert "glacier_tone_full_elevation_m" not in combined
    json.dumps(elevation)
    json.dumps(combined)


def _golden_payload() -> bytes:
    mesh, attributes = octahedron_mesh_and_attributes()
    world = _fake_world(elapsed_years=GOLDEN_HEADER["elapsed_years"], steps_taken=GOLDEN_HEADER["steps_taken"],
                        sea_level_m=GOLDEN_HEADER["sea_level_m"])
    return globe_mesh.encode(world, "elevation", mesh, attributes, world_id=GOLDEN_HEADER["world_id"])


def write_golden_fixture() -> None:
    GOLDEN_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_FIXTURE.write_bytes(_golden_payload())


def test_encode_from_a_world_matches_the_golden_fixture_and_its_palette():
    # The fixture must carry the renderer's current palette: a palette change regenerates it.
    assert _golden_payload() == GOLDEN_FIXTURE.read_bytes()


def test_encode_rejects_an_unknown_field():
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "temperature", None, {})


@pytest.mark.parametrize(("mode", "expected"), [("kdtree", [11, 0, 1, 5, 7, 0]), ("healpix", [0] * 6)])
def test_node_selection_and_terrain_flags_match_each_modes_baseline(mode, expected):
    # Captured at b65af81f (#1374). All twelve nodes share one coarse pixel,
    # but the 50 km relief search still distinguishes the plain from the ridge.
    plate = quad_plate(1, rows=range(3), n=240, elevation=np.tile([-10., 100., 120., 800.], 3))
    world = World(seed=1, plates=[plate], node_cloud_resample_mode=mode)
    xyz = node_points(plate)[[11, 0, 1, 5, 7, 0]]
    np.testing.assert_array_equal(render_image._nearest_node_indices(world, xyz), expected)
    np.testing.assert_array_equal(globe_mesh._terrain_flags(world), [0, 32, 16, 16] * 3)
    sampled = climate._sample_elevation_and_crust_with_indices(world, xyz.reshape(2, 3, 3))
    np.testing.assert_array_equal(sampled[5], expected)


if __name__ == "__main__":
    write_golden_fixture()
