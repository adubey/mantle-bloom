"""Triangulation, mesh-edge helpers and the binary encoder over supplied arrays (#1184).
World sampling and the palette are tested in test_globe_mesh.py."""

import numpy as np
import pytest
from app import globe_mesh_core

from .globe_fixtures import (
    GOLDEN_FIXTURE,
    GOLDEN_HEADER,
    assert_closed_outward_surface,
    decode,
    fibonacci_sphere,
    octahedron_mesh_and_attributes,
)

_HEADER = {"world_id": "", "elapsed_years": 1.5e6, "steps_taken": 3, "sea_level_m": 12.5, "palette": {}}


def test_fibonacci_sphere_triangulates_to_a_closed_outward_surface():
    points = fibonacci_sphere(2000)
    triangles, kept = globe_mesh_core.triangulate_sphere(points)
    assert triangles.dtype == np.uint32
    np.testing.assert_array_equal(kept, np.arange(2000))
    assert_closed_outward_surface(points, triangles, 2000)


def test_duplicate_points_are_dropped_and_the_surface_stays_closed():
    base = fibonacci_sphere(500)
    rng = np.random.default_rng(0)
    exact = base[rng.choice(500, 50, replace=False)]
    near = base[rng.choice(500, 50, replace=False)] + 1e-9 * rng.standard_normal((50, 3))
    points = np.concatenate((base, exact, near))
    triangles, kept = globe_mesh_core.triangulate_sphere(points)
    assert len(kept) == 500
    unit = points / np.linalg.norm(points, axis=1, keepdims=True)
    assert len(np.unique(np.round(unit[kept], 6), axis=0)) == 500
    assert_closed_outward_surface(points[kept], triangles, 500)
    values = np.arange(len(points), dtype=float)
    assert values[kept].shape == (500,)


@pytest.mark.parametrize("points", [
    np.zeros((0, 3)),
    np.array([[1.0, 0.0, 0.0]]),
    np.eye(3),
    np.column_stack((np.cos(np.linspace(0, 6, 20)), np.sin(np.linspace(0, 6, 20)), np.zeros(20))),
])
def test_degenerate_input_gives_an_empty_triangulation(points):
    triangles, kept = globe_mesh_core.triangulate_sphere(points)
    assert triangles.shape == (0, 3)
    assert kept.shape == (0,)


def test_fill_from_nearest_wraps_across_the_seam():
    keep = np.zeros((3, 40), dtype=bool)
    keep[:, 1] = True
    keep[:, 20] = True
    rgb = np.zeros((3, 40, 3), dtype=np.uint8)
    rgb[:, 1] = 10
    rgb[:, 20] = 200
    filled = globe_mesh_core.fill_from_nearest(rgb, keep)
    assert np.all(filled[:, 38] == 10)  # three columns from column 1 across the seam
    assert np.all(filled[:, 17] == 200)
    np.testing.assert_array_equal(globe_mesh_core.fill_from_nearest(rgb, np.zeros((3, 40), bool)), rgb)


def _strip_mesh():
    """Vertices 0..4 in a row, joined by a triangle strip (only the edges matter)."""
    return globe_mesh_core.mesh_edges(np.array([[0, 1, 2], [1, 2, 3], [2, 3, 4]]))


def test_dilate_grows_a_mask_by_one_ring():
    edges = _strip_mesh()
    np.testing.assert_array_equal(edges, [[0, 1], [0, 2], [1, 2], [1, 3], [2, 3], [2, 4], [3, 4]])
    grown = globe_mesh_core.dilate(np.array([True, False, False, False, False]), edges)
    np.testing.assert_array_equal(grown, [True, True, True, False, False])


def test_lake_shore_field_crosses_the_threshold_where_terrain_meets_the_water():
    visible_depth_m = 0.5
    edges = globe_mesh_core.mesh_edges(np.array([[0, 1, 2], [1, 2, 3]]))
    wet = np.array([True, False, False, False])
    column = np.array([10.0, 0.0, 0.0, 0.0])
    elevation = np.array([100.0, 104.0, 130.0, 50.0])  # lake surface at 110 m
    shore = globe_mesh_core.lake_shore_field(edges, wet, column, elevation, visible_depth_m)
    # Vertex 1 sits below the lake surface (capped at 0), vertex 2 is 20 m above it, vertex 3
    # touches no lake vertex.
    np.testing.assert_array_equal(shore, [10.0, 0.0, -20.0, globe_mesh_core.FAR_FROM_LAKE_M])
    # A frozen lake with no liquid column still reads as water.
    frozen = globe_mesh_core.lake_shore_field(edges, wet, np.zeros(4), elevation, visible_depth_m)
    assert frozen[0] > visible_depth_m


def test_empty_mesh_encodes_zero_counts():
    for field in globe_mesh_core.FIELDS:
        header, arrays = decode(globe_mesh_core.encode_payload(field, None, {}, **_HEADER))
        assert header["vertex_count"] == 0
        assert header["triangle_count"] == 0
        assert all(len(values) == 0 for values in arrays.values())


def test_encoder_round_trips_and_reproduces_the_golden_fixture():
    golden = GOLDEN_FIXTURE.read_bytes()
    # The palette is the renderer's (test_globe_mesh.py checks the fixture carries the current
    # one); here it is an input like any other header value.
    golden_header, _ = decode(golden)
    mesh, attributes = octahedron_mesh_and_attributes()
    payload = globe_mesh_core.encode_payload(
        "elevation", mesh, attributes, **GOLDEN_HEADER, palette=golden_header["palette"],
    )
    header, arrays = decode(payload)
    assert header["world_id"] == "golden"
    assert header["steps_taken"] == 120
    assert header["vertex_count"] == 6
    assert header["triangle_count"] == 8
    assert header["grids"] == {}
    assert [s["name"] for s in header["sections"]] == ["positions", "triangles"] + [
        name for name, _ in globe_mesh_core.ATTRIBUTE_SECTIONS["elevation"]
    ]
    assert arrays["positions"].shape == (6, 3)
    assert_closed_outward_surface(arrays["positions"].astype(float), arrays["triangles"], 6)
    assert payload == golden


def test_encoder_rejects_misshapen_attributes():
    mesh = globe_mesh_core.GlobeMesh(fibonacci_sphere(6).astype(np.float32), np.zeros((0, 3), np.uint32), np.arange(6))
    elevation = {name: np.zeros(5) for name, _ in globe_mesh_core.ATTRIBUTE_SECTIONS["elevation"]}
    with pytest.raises(ValueError):
        globe_mesh_core.encode_payload("elevation", mesh, elevation, **_HEADER)
    with pytest.raises(ValueError):
        globe_mesh_core.encode_payload("biome", mesh, {
            "elevation_m": np.zeros(6), "flags": np.zeros(6),
            "biome_land_rgb": np.zeros((4, 8, 3)), "biome_ocean_rgb": np.zeros((4, 8, 4)),
        }, **_HEADER)
    with pytest.raises(ValueError):
        globe_mesh_core.encode_payload("temperature", mesh, {}, **_HEADER)
