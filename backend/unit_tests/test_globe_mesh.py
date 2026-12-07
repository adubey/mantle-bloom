import json
import struct
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from app import globe_mesh, plates, render_image
from app.hydroclimate import biomes, hydrology
from app.world import generate_world

# Shared with frontend/tests/globeMesh.test.ts, so the Python encoder and the TypeScript
# decoder can't drift apart. To regenerate after a deliberate format or palette change:
#   cd backend && .venv/bin/python -m unit_tests.test_globe_mesh
GOLDEN_FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "globe_mesh_v1.bin"

_DTYPES = {"float32": np.dtype("<f4"), "uint32": np.dtype("<u4"), "uint8": np.dtype("u1")}


def _fibonacci_sphere(n: int) -> np.ndarray:
    i = np.arange(n) + 0.5
    z = 1.0 - 2.0 * i / n
    r = np.sqrt(1.0 - z * z)
    theta = np.pi * (1.0 + 5.0**0.5) * i
    return np.column_stack((r * np.cos(theta), r * np.sin(theta), z))


def _assert_closed_outward_surface(points: np.ndarray, triangles: np.ndarray, vertex_count: int) -> None:
    assert len(triangles) == 2 * vertex_count - 4
    p = points / np.linalg.norm(points, axis=1, keepdims=True)
    t = triangles.astype(np.intp)
    a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
    assert np.all(np.einsum("ij,ij->i", np.cross(b - a, c - a), a + b + c) > 0.0)
    edges = np.sort(np.concatenate((t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]])), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    assert np.all(counts == 2)
    assert set(np.unique(t)) == set(range(vertex_count))


def _decode(payload: bytes) -> tuple[dict, dict[str, np.ndarray]]:
    """A minimal independent reader of the format the encoder documents."""
    assert payload[:4] == globe_mesh.MAGIC
    version, header_len = struct.unpack_from("<II", payload, 4)
    assert version == globe_mesh.FORMAT_VERSION
    assert (12 + header_len) % 4 == 0
    header = json.loads(payload[12 : 12 + header_len].decode("utf-8"))
    arrays = {}
    for section in header["sections"]:
        assert section["offset"] % 4 == 0
        assert section["offset"] >= 12 + header_len
        dtype = _DTYPES[section["dtype"]]
        count = section["count"]
        if section["name"] in header["grids"]:
            grid = header["grids"][section["name"]]
            assert count == grid["height"] * grid["width"]
        else:
            assert count == (header["vertex_count"] if section["name"] != "triangles" else header["triangle_count"])
        assert section["byte_length"] == count * section["components"] * dtype.itemsize
        end = section["offset"] + section["byte_length"]
        assert end <= len(payload)
        values = np.frombuffer(payload[section["offset"] : end], dtype=dtype)
        arrays[section["name"]] = values.reshape(-1, section["components"]) if section["components"] > 1 else values
    return header, arrays


def _fake_world(**overrides) -> SimpleNamespace:
    fields = {"elapsed_years": 1.5e6, "steps_taken": 3, "sea_level_m": 12.5, "climate_density": 1.0}
    return SimpleNamespace(**(fields | overrides))


def _cloud_world(points: np.ndarray) -> SimpleNamespace:
    """Just enough World for globe_mesh: a filled node_kdtree_cache, as _node_cloud_and_tree
    returns it."""
    n = len(points)
    return _fake_world(node_kdtree_cache=(points, np.zeros(n), np.zeros(n, dtype=int), None))


def test_fibonacci_sphere_triangulates_to_a_closed_outward_surface():
    points = _fibonacci_sphere(2000)
    triangles, kept = globe_mesh.triangulate_sphere(points)
    assert triangles.dtype == np.uint32
    np.testing.assert_array_equal(kept, np.arange(2000))
    _assert_closed_outward_surface(points, triangles, 2000)


def test_duplicate_points_are_dropped_and_the_surface_stays_closed():
    base = _fibonacci_sphere(500)
    rng = np.random.default_rng(0)
    exact = base[rng.choice(500, 50, replace=False)]
    near = base[rng.choice(500, 50, replace=False)] + 1e-9 * rng.standard_normal((50, 3))
    points = np.concatenate((base, exact, near))
    triangles, kept = globe_mesh.triangulate_sphere(points)
    assert len(kept) == 500
    unit = points / np.linalg.norm(points, axis=1, keepdims=True)
    assert len(np.unique(np.round(unit[kept], 6), axis=0)) == 500
    _assert_closed_outward_surface(points[kept], triangles, 500)
    values = np.arange(len(points), dtype=float)
    assert values[kept].shape == (500,)


@pytest.mark.parametrize("points", [
    np.zeros((0, 3)),
    np.array([[1.0, 0.0, 0.0]]),
    np.eye(3),
    np.column_stack((np.cos(np.linspace(0, 6, 20)), np.sin(np.linspace(0, 6, 20)), np.zeros(20))),
])
def test_degenerate_input_gives_an_empty_triangulation(points):
    triangles, kept = globe_mesh.triangulate_sphere(points)
    assert triangles.shape == (0, 3)
    assert kept.shape == (0,)


def test_mesh_is_cached_until_the_node_cloud_changes():
    points = _fibonacci_sphere(200)
    world = _cloud_world(points)
    first = globe_mesh.globe_mesh(world)
    assert globe_mesh.globe_mesh(world) is first
    # A step or a load replaces the node cloud tuple.
    world.node_kdtree_cache = tuple(world.node_kdtree_cache)[:3] + (None,)
    second = globe_mesh.globe_mesh(world)
    assert second is not first
    other = _cloud_world(_fibonacci_sphere(100))
    assert len(globe_mesh.globe_mesh(other).positions) == 100
    assert globe_mesh.globe_mesh(world) is second


def test_mesh_cache_is_bounded():
    worlds = [_cloud_world(_fibonacci_sphere(20)) for _ in range(globe_mesh._CACHE_LIMIT + 3)]
    for world in worlds:
        globe_mesh.globe_mesh(world)
    assert len(globe_mesh._mesh_cache) <= globe_mesh._CACHE_LIMIT


def test_empty_world_has_no_mesh_and_encodes_zero_counts():
    world = _fake_world(node_kdtree_cache=None, plates=[])
    assert globe_mesh.globe_mesh(world) is None
    for field in globe_mesh.FIELDS:
        header, arrays = _decode(globe_mesh.encode(world, field, None, {}))
        assert header["vertex_count"] == 0
        assert header["triangle_count"] == 0
        assert all(len(values) == 0 for values in arrays.values())


@pytest.fixture(scope="module")
def small_world():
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
    assert bool(attributes["flags"][vertex] & globe_mesh.FLAG_OCEAN) == bool(expected_ocean)
    for name, dtype in globe_mesh.ATTRIBUTE_SECTIONS["elevation"]:
        assert attributes[name].shape == (len(mesh.positions),)
        assert attributes[name].dtype == np.dtype(dtype)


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
    grids = globe_mesh.biome_attributes(_fake_world(), None)
    land, ocean = grids["biome_land_rgb"], grids["biome_ocean_rgb"]
    assert land.shape == ocean.shape == (height, width, 3) and land.dtype == np.uint8
    # Each grid is its own side's colour everywhere: the land grid's ocean half takes the
    # nearest land cell's colour, and the reverse.
    assert np.all(land == biomes.BIOME_COLORS[3])
    assert np.all(ocean == biomes.BIOME_COLORS[ocean_id])
    assert "elevation_m" not in grids


def test_combined_attributes_sample_per_vertex_biome_shade_and_keep_unshaded_grids(monkeypatch):
    from app.hydroclimate import climate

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
    mesh = globe_mesh.GlobeMesh(points, np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32), np.arange(4))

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
    attrs = globe_mesh.combined_attributes(_fake_world(), mesh)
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


def test_combined_attributes_combine_elevation_and_biome_sections(small_world):
    mesh = globe_mesh.globe_mesh(small_world)
    attributes = globe_mesh.field_attributes(small_world, mesh, "combined")
    payload = globe_mesh.encode(small_world, "combined", mesh, attributes, world_id="combo")
    header, arrays = _decode(payload)
    assert header["field"] == "combined"
    assert header["grids"]["biome_land_rgb"] == header["grids"]["biome_ocean_rgb"]
    for name, dtype in globe_mesh.ATTRIBUTE_SECTIONS["combined"]:
        assert arrays[name].shape == (len(mesh.positions),)
        assert arrays[name].dtype == np.dtype(dtype)
    for name, _dtype, components in globe_mesh.GRID_SECTIONS["combined"]:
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
    terrain = globe_mesh.FLAG_MOUNTAIN | globe_mesh.FLAG_PLAINS_PLATEAU
    plain = globe_mesh.field_attributes(small_world, mesh, "elevation")
    assert not np.any(plain["flags"] & terrain)
    flagged = globe_mesh.field_attributes(small_world, mesh, "elevation", terrain_relief=True)["flags"]
    _points, elevation, *_ = render_image._node_cloud_and_tree(small_world)
    on_land = elevation[mesh.source_index] > small_world.sea_level_m
    np.testing.assert_array_equal((flagged & terrain) != 0, on_land)
    assert not np.any((flagged & terrain) == terrain)


def test_fill_from_nearest_wraps_across_the_seam():
    keep = np.zeros((3, 40), dtype=bool)
    keep[:, 1] = True
    keep[:, 20] = True
    rgb = np.zeros((3, 40, 3), dtype=np.uint8)
    rgb[:, 1] = 10
    rgb[:, 20] = 200
    filled = globe_mesh._fill_from_nearest(rgb, keep)
    assert np.all(filled[:, 38] == 10)  # three columns from column 1 across the seam
    assert np.all(filled[:, 17] == 200)
    np.testing.assert_array_equal(globe_mesh._fill_from_nearest(rgb, np.zeros((3, 40), bool)), rgb)


def _strip_mesh():
    """Vertices 0..4 in a row, joined by a triangle strip (only the edges matter)."""
    return globe_mesh.mesh_edges(np.array([[0, 1, 2], [1, 2, 3], [2, 3, 4]]))


def test_dilate_grows_a_mask_by_one_ring():
    edges = _strip_mesh()
    np.testing.assert_array_equal(edges, [[0, 1], [0, 2], [1, 2], [1, 3], [2, 3], [2, 4], [3, 4]])
    grown = globe_mesh.dilate(np.array([True, False, False, False, False]), edges)
    np.testing.assert_array_equal(grown, [True, True, True, False, False])


def test_lake_shore_field_crosses_the_threshold_where_terrain_meets_the_water():
    edges = globe_mesh.mesh_edges(np.array([[0, 1, 2], [1, 2, 3]]))
    wet = np.array([True, False, False, False])
    column = np.array([10.0, 0.0, 0.0, 0.0])
    elevation = np.array([100.0, 104.0, 130.0, 50.0])  # lake surface at 110 m
    shore = globe_mesh.lake_shore_field(edges, wet, column, elevation)
    # Vertex 1 sits below the lake surface (capped at 0), vertex 2 is 20 m above it, vertex 3
    # touches no lake vertex.
    np.testing.assert_array_equal(shore, [10.0, 0.0, -20.0, globe_mesh.FAR_FROM_LAKE_M])
    # A frozen lake with no liquid column still reads as water.
    frozen = globe_mesh.lake_shore_field(edges, wet, np.zeros(4), elevation)
    assert frozen[0] > hydrology.LAKE_MIN_VISIBLE_DEPTH_M


def test_palette_carries_the_render_constants():
    elevation = globe_mesh.palette("elevation")
    np.testing.assert_array_equal(elevation["stops_m"], render_image._ELEVATION_STOP_E)
    np.testing.assert_array_equal(elevation["stops_rgb"], render_image._ELEVATION_STOP_RGB)
    assert elevation["glacier_tone_full_elevation_m"] == render_image.GLACIER_TONE_FULL_ELEVATION_M
    assert globe_mesh.palette("biome") == {}
    combined = globe_mesh.palette("combined")
    np.testing.assert_array_equal(combined["stops_m"], render_image._ELEVATION_STOP_E)
    np.testing.assert_array_equal(combined["stops_rgb"], render_image._ELEVATION_STOP_RGB)
    assert combined["relief_blend_max"] == render_image.RELIEF_BLEND_MAX
    assert combined["relief_elevation_range_m"] == render_image.RELIEF_ELEVATION_RANGE_M
    assert combined["ocean_pelagic_relief_blend"] == render_image.OCEAN_PELAGIC_RELIEF_BLEND
    assert "glacier_tone_base" not in combined
    assert "glacier_tone_range" not in combined
    assert "glacier_tone_full_elevation_m" not in combined
    json.dumps(elevation)
    json.dumps(combined)


def _octahedron_payload() -> bytes:
    positions = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=np.float32)
    triangles, kept = globe_mesh.triangulate_sphere(positions)
    mesh = globe_mesh.GlobeMesh(positions[kept], triangles, kept)
    attributes = {
        "elevation_m": np.array([-4000.0, -200.0, 0.0, 40.0, 1200.0, 6000.0], dtype=np.float32)[kept],
        "hillshade": np.array([1.0, 0.9, 1.1, 1.0, 0.8, 1.2], dtype=np.float32)[kept],
        "lake_shore_m": np.array([-1000.0, -1000.0, -3.0, 12.0, -1000.0, -1000.0], dtype=np.float32)[kept],
        "flags": np.array([1, 1, 0, 2, 4, 8], dtype=np.uint8)[kept],
        "sea_ice_cover": np.array([255, 128, 0, 0, 0, 0], dtype=np.uint8)[kept],
    }
    world = _fake_world(elapsed_years=1.2e8, steps_taken=120, sea_level_m=0.0)
    return globe_mesh.encode(world, "elevation", mesh, attributes, world_id="golden")


def write_golden_fixture() -> None:
    GOLDEN_FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_FIXTURE.write_bytes(_octahedron_payload())


def test_encoder_round_trips_and_matches_the_golden_fixture():
    payload = _octahedron_payload()
    header, arrays = _decode(payload)
    assert header["world_id"] == "golden"
    assert header["steps_taken"] == 120
    assert header["vertex_count"] == 6
    assert header["triangle_count"] == 8
    assert header["grids"] == {}
    assert [s["name"] for s in header["sections"]] == ["positions", "triangles"] + [
        name for name, _ in globe_mesh.ATTRIBUTE_SECTIONS["elevation"]
    ]
    assert arrays["positions"].shape == (6, 3)
    _assert_closed_outward_surface(arrays["positions"].astype(float), arrays["triangles"], 6)
    assert payload == GOLDEN_FIXTURE.read_bytes()


def test_encoder_rejects_misshapen_attributes():
    mesh = globe_mesh.GlobeMesh(_fibonacci_sphere(6).astype(np.float32), np.zeros((0, 3), np.uint32), np.arange(6))
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "elevation", mesh, {name: np.zeros(5) for name, _ in globe_mesh.ATTRIBUTE_SECTIONS["elevation"]})
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "biome", mesh, {
            "elevation_m": np.zeros(6), "flags": np.zeros(6),
            "biome_land_rgb": np.zeros((4, 8, 3)), "biome_ocean_rgb": np.zeros((4, 8, 4)),
        })
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "temperature", mesh, {})


if __name__ == "__main__":
    write_golden_fixture()
