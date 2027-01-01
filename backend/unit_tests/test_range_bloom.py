from types import SimpleNamespace

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from scipy.spatial import cKDTree

from app import range_api, range_bloom, range_model

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


def _synthetic_preview():
    # Two plates meeting along the equator (lat = 0) near lon = 0:
    # north plate moves south (-y/lat), south plate moves north (+y/lat) -> active collision.
    lats = np.linspace(-10.0, 10.0, 21)
    lons = np.linspace(-10.0, 10.0, 21)
    ll, oo = np.meshgrid(np.radians(lats), np.radians(lons), indexing="ij")
    xyz = np.stack([np.cos(ll) * np.cos(oo), np.cos(ll) * np.sin(oo), np.sin(ll)], axis=-1).reshape(-1, 3)
    elev = np.where(np.abs(ll.ravel()) < np.radians(2.0), 2500.0, 300.0)
    plate_ids = np.where(ll.ravel() >= 0.0, 1, 2).astype(np.int32)
    # Rotation about +y axis moves points near (1, 0, 0) south (negative z) for +omega_y.
    omegas = {
        1: np.array([0.0, 5e-9, 0.0]),
        2: np.array([0.0, -5e-9, 0.0]),
    }
    tree = cKDTree(xyz)
    collisions = range_bloom.detect_collisions(xyz, elev, plate_ids, omegas, tree, min_mm_per_yr=1.0)
    world = SimpleNamespace(seed=7, elapsed_years=20_000_000.0, plates=[1, 2], surface_gravity_m_s2=9.81, temperature_offset_c=0.0)
    return range_bloom.BloomPreview(
        world=world, xyz=xyz, elevation_m=elev, plate_ids=plate_ids,
        tree=tree, collisions=collisions, map_png=b"\x89PNG\r\n\x1a\n",
    )


def test_detect_collisions_finds_active_continental_boundary():
    preview = _synthetic_preview()
    c = preview.collisions
    assert len(c.lat_deg) > 0
    assert c.continental.any()
    assert np.all(np.abs(c.lat_deg) <= 1.1)
    assert np.all(c.closing_mm_per_yr > 10.0)
    markers = c.ui_markers(max_count=10)
    assert len(markers) == 10
    assert all("lat_deg" in m and "continental" in m for m in markers)


def test_seed_range_from_patch_projects_elevation_and_suture():
    preview = _synthetic_preview()
    model = range_bloom.seed_range_from_patch(preview, lat_deg=0.0, lon_deg=0.0, resolution_m=10_000)

    assert model.n == 100
    assert model.controls.convergence_mm_per_yr > 10.0
    # Ridge runs along the equator (middle row of the patch) and is higher than north/south edges.
    assert model.z[50, 50] > model.z[10, 50] + 1000.0
    assert np.median(model.collision.suture_y) == pytest.approx(500_000.0, abs=120_000.0)


def test_load_bloom_preview_rejects_non_v5_saves():
    with pytest.raises(ValueError, match="empty"):
        range_bloom.load_bloom_preview(b"")
    with pytest.raises(ValueError, match="v5"):
        range_bloom.load_bloom_preview(b"not-a-bloom-zip")


def test_bloom_api_routes(monkeypatch):
    preview = _synthetic_preview()
    monkeypatch.setattr(range_api, "_range", None)
    monkeypatch.setattr(range_api, "_bloom_preview", None)
    monkeypatch.setattr(range_bloom, "load_bloom_preview", lambda _data: preview)
    real_seed = range_bloom.seed_range_from_patch
    monkeypatch.setattr(
        range_bloom, "seed_range_from_patch",
        lambda p, lat, lon, res: real_seed(p, lat, lon, 10_000),
    )

    app = FastAPI()
    app.include_router(range_api.router)
    client = TestClient(app)

    assert client.get("/range/api/bloom/state").status_code == 404
    loaded = client.post("/range/api/bloom/load", content=b"fake-bloom")
    assert loaded.status_code == 200
    body = loaded.json()
    assert body["seed"] == 7
    assert body["continental_collision_count"] > 0

    img = client.get("/range/api/bloom/map")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"

    seeded = client.post("/range/api/bloom/seed", json={"lat_deg": 0.0, "lon_deg": 0.0, "resolution_m": 2000})
    assert seeded.status_code == 200
    assert seeded.json()["max_elevation_m"] > 1500.0
    assert client.post("/range/api/bloom/seed", json={"lat_deg": 0.0, "lon_deg": 0.0, "resolution_m": 123}).status_code == 422
