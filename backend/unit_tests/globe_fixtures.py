"""Point clouds, a payload reader and the golden octahedron shared by the globe mesh tests:
test_globe_mesh_core.py checks the array-level mesh and encoder, test_globe_mesh.py samples
worlds into them (#1184)."""

import json
import struct
from pathlib import Path

import numpy as np

from app import globe_mesh_core

# Shared with frontend/tests/globeMesh.test.ts, so the Python encoder and the TypeScript
# decoder can't drift apart. To regenerate after a deliberate format or palette change:
#   cd backend && .venv/bin/python -m unit_tests.test_globe_mesh
GOLDEN_FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "globe_mesh_v1.bin"
# The golden payload's header values besides the palette.
GOLDEN_HEADER = {"world_id": "golden", "elapsed_years": 1.2e8, "steps_taken": 120, "sea_level_m": 0.0}

_DTYPES = {"float32": np.dtype("<f4"), "uint32": np.dtype("<u4"), "uint8": np.dtype("u1")}


def fibonacci_sphere(n: int) -> np.ndarray:
    i = np.arange(n) + 0.5
    z = 1.0 - 2.0 * i / n
    r = np.sqrt(1.0 - z * z)
    theta = np.pi * (1.0 + 5.0**0.5) * i
    return np.column_stack((r * np.cos(theta), r * np.sin(theta), z))


def assert_closed_outward_surface(points: np.ndarray, triangles: np.ndarray, vertex_count: int) -> None:
    assert len(triangles) == 2 * vertex_count - 4
    p = points / np.linalg.norm(points, axis=1, keepdims=True)
    t = triangles.astype(np.intp)
    a, b, c = p[t[:, 0]], p[t[:, 1]], p[t[:, 2]]
    assert np.all(np.einsum("ij,ij->i", np.cross(b - a, c - a), a + b + c) > 0.0)
    edges = np.sort(np.concatenate((t[:, [0, 1]], t[:, [1, 2]], t[:, [2, 0]])), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    assert np.all(counts == 2)
    assert set(np.unique(t)) == set(range(vertex_count))


def decode(payload: bytes) -> tuple[dict, dict[str, np.ndarray]]:
    """A minimal independent reader of the format the encoder documents."""
    assert payload[:4] == globe_mesh_core.MAGIC
    version, header_len = struct.unpack_from("<II", payload, 4)
    assert version == globe_mesh_core.FORMAT_VERSION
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


def octahedron_mesh_and_attributes() -> tuple[globe_mesh_core.GlobeMesh, dict[str, np.ndarray]]:
    """The golden payload's Elevation-field mesh and per-vertex attributes."""
    positions = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]], dtype=np.float32)
    triangles, kept = globe_mesh_core.triangulate_sphere(positions)
    mesh = globe_mesh_core.GlobeMesh(positions[kept], triangles, kept)
    attributes = {
        "elevation_m": np.array([-4000.0, -200.0, 0.0, 40.0, 1200.0, 6000.0], dtype=np.float32)[kept],
        "hillshade": np.array([1.0, 0.9, 1.1, 1.0, 0.8, 1.2], dtype=np.float32)[kept],
        "lake_shore_m": np.array([-1000.0, -1000.0, -3.0, 12.0, -1000.0, -1000.0], dtype=np.float32)[kept],
        "flags": np.array([1, 1, 0, 2, 4, 8], dtype=np.uint8)[kept],
        "sea_ice_cover": np.array([255, 128, 0, 0, 0, 0], dtype=np.uint8)[kept],
    }
    return mesh, attributes
