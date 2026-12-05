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
#   cd backend && .venv/bin/python -c "from unit_tests.test_globe_mesh import write_golden_fixture; write_golden_fixture()"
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
        count = header["vertex_count"] if section["name"] != "triangles" else header["triangle_count"]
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
    assert attributes["flags"][vertex] & globe_mesh.FLAG_LAKE
    points = plates.collect_all_points(world.plates)[0]
    expected_ocean = hydrology.sample_is_ocean(world, points[offset + local][None, :], np.array([False]))[0]
    assert bool(attributes["flags"][vertex] & globe_mesh.FLAG_OCEAN) == bool(expected_ocean)
    for name, dtype in globe_mesh.ATTRIBUTE_SECTIONS["elevation"]:
        assert attributes[name].shape == (len(mesh.positions),)
        assert attributes[name].dtype == np.dtype(dtype)


def test_biome_attributes_sample_the_biome_grid_by_cell(monkeypatch):
    height, width = 18, 36
    rows, cols = np.indices((height, width))
    monkeypatch.setattr(render_image, "biome_grid_dimensions", lambda _density: (height, width))
    monkeypatch.setattr(
        render_image, "_classify_biome_grid",
        lambda _world, **_kw: (None, cols.reshape(-1), np.full(height * width, 0.25), rows.reshape(-1)),
    )
    lat = np.radians([0.0, 0.0, 0.0, 89.9, -89.9])
    lon = np.radians([-179.9, 0.0, 179.9, 10.0, 10.0])
    positions = np.column_stack((np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)))
    mesh = globe_mesh.GlobeMesh(positions.astype(np.float32), np.zeros((0, 3), np.uint32), np.arange(5))
    attributes = globe_mesh.biome_attributes(_fake_world(), mesh)
    np.testing.assert_array_equal(attributes["biome_id"], [0, 18, 35, 19, 19])
    np.testing.assert_array_equal(attributes["runner_up_id"], [9, 9, 9, 0, 17])
    np.testing.assert_array_equal(attributes["winner_share"], [64] * 5)


def test_palette_carries_the_render_constants():
    elevation = globe_mesh.palette("elevation")
    np.testing.assert_array_equal(elevation["stops_m"], render_image._ELEVATION_STOP_E)
    np.testing.assert_array_equal(elevation["stops_rgb"], render_image._ELEVATION_STOP_RGB)
    assert elevation["glacier_tone_full_elevation_m"] == render_image.GLACIER_TONE_FULL_ELEVATION_M
    biome = globe_mesh.palette("biome")
    assert len(biome["rgb"]) == len(biomes.BIOME_NAMES) == len(biome["names"])
    json.dumps(elevation)
    json.dumps(biome)


def _octahedron_payload() -> bytes:
    positions = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=np.float32)
    triangles, kept = globe_mesh.triangulate_sphere(positions)
    mesh = globe_mesh.GlobeMesh(positions[kept], triangles, kept)
    attributes = {
        "elevation_m": np.array([-4000.0, -200.0, 0.0, 40.0, 1200.0, 6000.0], dtype=np.float32)[kept],
        "hillshade": np.array([1.0, 0.9, 1.1, 1.0, 0.8, 1.2], dtype=np.float32)[kept],
        "flags": np.array([1, 1, 0, 2, 8, 16], dtype=np.uint8)[kept],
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
    assert [s["name"] for s in header["sections"]] == ["positions", "triangles"] + [
        name for name, _ in globe_mesh.ATTRIBUTE_SECTIONS["elevation"]
    ]
    assert arrays["positions"].shape == (6, 3)
    _assert_closed_outward_surface(arrays["positions"].astype(float), arrays["triangles"], 6)
    assert payload == GOLDEN_FIXTURE.read_bytes()


def test_encoder_rejects_misshapen_attributes():
    mesh = globe_mesh.GlobeMesh(_fibonacci_sphere(6).astype(np.float32), np.zeros((0, 3), np.uint32), np.arange(6))
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "biome", mesh, {"biome_id": np.zeros(5), "runner_up_id": np.zeros(6), "winner_share": np.zeros(6)})
    with pytest.raises(ValueError):
        globe_mesh.encode(_fake_world(), "temperature", mesh, {})
