"""Tests for the watershed lesson (#1223).

Uses `lesson_routes.create_router` on a local `FastAPI()` without importing `app.main` or
`app.hosted`, keeping import boundaries clean.
"""

from __future__ import annotations

import base64
import io

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app import lesson_params, lesson_routes, lesson_store, lesson_watershed, range_model

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture(scope="module")
def lesson() -> lesson_watershed.WatershedLesson:
    return lesson_watershed.WatershedLesson()


@pytest.fixture(scope="module")
def client(lesson: lesson_watershed.WatershedLesson) -> TestClient:
    class _Store(lesson_store.LessonStore):
        def watershed(self) -> lesson_watershed.WatershedLesson:
            return lesson

    app = FastAPI()
    app.include_router(lesson_routes.create_router(_Store(None)))
    return TestClient(app)


def test_guided_outlets_are_exact_disjoint_and_close_everywhere(lesson: lesson_watershed.WatershedLesson, client: TestClient):
    land = client.get("/public/lessons/watershed").json()
    guided = land["guided_outlets"]
    assert [g["id"] for g in guided] == ["icy", "lakes", "dry"]

    masks = {}
    for entry in guided:
        r, c = entry["row"], entry["col"]
        assert lesson._river_mask[r, c]
        assert lesson._closes_mask[r, c]
        masks[entry["id"]] = lesson_watershed._trace_mask(lesson._rec, (lesson._n, lesson._n), r, c)

        # Round-trip through the public /basin endpoint must return the exact same outlet and budgets.
        resp = client.get("/public/lessons/watershed/basin", params={"east": entry["east_km"], "north": entry["north_km"]})
        assert resp.status_code == 200
        basin = resp.json()
        assert basin["reason"] is None
        assert basin["outlet"]["row"] == r
        assert basin["outlet"]["col"] == c
        assert basin["outlet"]["guided_id"] == entry["id"]
        assert basin["budgets"] == entry["basin"]["budgets"]

        for pct in lesson_params.WATERSHED_RAIN_STOPS:
            b = basin["budgets"][str(pct)]
            assert b["residual_rel"] <= lesson_watershed.CLOSURE_TOL

    assert not (masks["icy"] & masks["lakes"]).any()
    assert not (masks["icy"] & masks["dry"]).any()
    assert not (masks["lakes"] & masks["dry"]).any()

    by_id = {g["id"]: g["basin"]["budgets"] for g in guided}
    assert by_id["lakes"]["100"]["lake_km3"] > 20 * by_id["icy"]["100"]["lake_km3"]
    assert by_id["icy"]["100"]["glacier_water_km3"] > 0.0
    assert by_id["lakes"]["100"]["glacier_water_km3"] > 0.0
    assert by_id["dry"]["100"]["glacier_water_km3"] > 0.0
    assert by_id["icy"]["100"]["precip_km3_yr"] / by_id["icy"]["100"]["area_km2"] > 4 * (
        by_id["dry"]["100"]["precip_km3_yr"] / by_id["dry"]["100"]["area_km2"]
    )
    assert by_id["dry"]["100"]["lake_km3"] < 2.0


def test_every_eligible_outlet_closes_at_all_four_rainfalls(lesson: lesson_watershed.WatershedLesson):
    eligible = lesson._eligible_mask
    assert eligible.any()
    for pct in lesson_params.WATERSHED_RAIN_STOPS:
        assert float(lesson._imbalances[pct][eligible].max()) <= lesson_watershed.CLOSURE_TOL


def test_tracing_returned_flow_grid_agrees_with_mask(lesson: lesson_watershed.WatershedLesson, client: TestClient):
    land = client.get("/public/lessons/watershed").json()
    n = land["n"]
    flow = np.frombuffer(base64.b64decode(land["flow_dir_b64"]), dtype=np.uint8).reshape((n, n))
    icy = land["guided_outlets"][0]
    target = (icy["row"], icy["col"])
    mask = lesson_watershed._trace_mask(lesson._rec, (n, n), *target)

    def traces_to(r: int, c: int) -> bool:
        for _ in range(n * n):
            if (r, c) == target:
                return True
            d = int(flow[r, c])
            if d >= 8:
                return False
            dr, dc = range_model.FLOW_OFFSETS[d]
            r, c = r + dr, c + dc
        return False

    inside_pts = np.argwhere(mask)
    outside_pts = np.argwhere(~mask)
    assert traces_to(*inside_pts[len(inside_pts) // 2])
    assert traces_to(*target)
    assert not traces_to(*outside_pts[0])
    assert not traces_to(0, 0)  # edge cell with direction 8


def test_exact_river_cell_never_jumps_to_neighbor(lesson: lesson_watershed.WatershedLesson):
    rr, cc = np.nonzero(lesson._eligible_mask)
    r, c = int(rr[0]), int(cc[0])
    east, north = lesson_watershed._coord_from_rc(r, c, lesson._dx_km)
    answer = lesson.basin_at(east, north)
    assert answer["outlet"] is not None
    assert (answer["outlet"]["row"], answer["outlet"]["col"]) == (r, c)


def test_snap_ranks_by_fractional_click_distance(lesson: lesson_watershed.WatershedLesson, monkeypatch):
    # Synthetic mask with two rivers at centres (91, 101) km (col 45) and (111, 101) km (col 55), row 50.
    mask = np.zeros((lesson._n, lesson._n), dtype=bool)
    mask[50, 45] = True
    mask[50, 55] = True
    monkeypatch.setattr(lesson, "_river_mask", mask)
    # Click at (101.9, 101.0) is 9.1 km from col 55 and 10.9 km from col 45.
    assert lesson._snap_river(101.9, 101.0, 50, 50) == (50, 55)
    # Click at (100.5, 101.0) is 9.5 km from col 45 and 10.5 km from col 55.
    assert lesson._snap_river(100.5, 101.0, 50, 50) == (50, 45)
    # Click at (101.0, 101.0) is 10.0 km from both -> hits boundary inclusively.
    assert lesson._snap_river(101.0, 101.0, 50, 50) in ((50, 45), (50, 55))
    # Click > 10 km from both -> None.
    assert lesson._snap_river(101.0, 104.0, 50, 50) is None


def test_failing_closure_returns_ice_reason(lesson: lesson_watershed.WatershedLesson, monkeypatch):
    rr, cc = np.nonzero(lesson._river_mask)
    r, c = int(rr[len(rr) // 2]), int(cc[len(cc) // 2])
    closes = lesson._closes_mask.copy()
    closes[r, c] = False
    monkeypatch.setattr(lesson, "_closes_mask", closes)
    east, north = lesson_watershed._coord_from_rc(r, c, lesson._dx_km)
    answer = lesson.basin_at(east, north)
    assert answer["outlet"] is None
    assert answer["reason"] == "ice"


def test_no_river_and_error_responses(lesson: lesson_watershed.WatershedLesson, client: TestClient):
    # Pick a point strictly farther than SNAP_RADIUS_KM from any river cell.
    from scipy.ndimage import distance_transform_edt

    dist_km = distance_transform_edt(~lesson._river_mask) * lesson._dx_km
    far_r, far_c = np.unravel_index(int(np.argmax(dist_km)), dist_km.shape)
    assert dist_km[far_r, far_c] > lesson_watershed.SNAP_RADIUS_KM
    far_e, far_n = lesson_watershed._coord_from_rc(int(far_r), int(far_c), lesson._dx_km)
    empty = client.get("/public/lessons/watershed/basin", params={"east": far_e, "north": far_n})
    assert empty.status_code == 200
    assert empty.json()["outlet"] is None
    assert empty.json()["reason"] == "no_river"

    for bad in ("nan", "inf", "-inf"):
        assert client.get("/public/lessons/watershed/basin", params={"east": bad, "north": 500}).status_code == 400
    assert client.get("/public/lessons/watershed/basin", params={"east": "bad", "north": 500}).status_code == 422

    # 503 when range_model is unavailable.
    class _UnavailableStore(lesson_store.LessonStore):
        def watershed(self):
            raise lesson_store.LessonUnavailable("unavailable")

    app = FastAPI()
    app.include_router(lesson_routes.create_router(_UnavailableStore(None)))
    unavail_client = TestClient(app)
    assert unavail_client.get("/public/lessons/watershed").status_code == 503
    assert unavail_client.get("/public/lessons/watershed/basin", params={"east": 500, "north": 500}).status_code == 503


def test_explore_cache_is_bounded(lesson: lesson_watershed.WatershedLesson):
    guided_set = {(r, c) for _, r, c in lesson_watershed.GUIDED_OUTLETS}
    rr, cc = np.nonzero(lesson._eligible_mask)
    with lesson._lock:
        lesson._explore_cache.clear()
    seen = 0
    for r, c in zip(rr, cc, strict=True):
        if (int(r), int(c)) in guided_set:
            continue
        east, north = lesson_watershed._coord_from_rc(int(r), int(c), lesson._dx_km)
        lesson.basin_at(east, north)
        seen += 1
        if seen >= lesson_watershed.EXPLORE_CACHE_MAXSIZE + 10:
            break
    assert seen > lesson_watershed.EXPLORE_CACHE_MAXSIZE
    with lesson._lock:
        assert len(lesson._explore_cache) <= lesson_watershed.EXPLORE_CACHE_MAXSIZE


def test_maps_are_north_up_and_show_lakes(lesson: lesson_watershed.WatershedLesson, client: TestClient):
    land = client.get("/public/lessons/watershed").json()
    img = Image.open(io.BytesIO(base64.b64decode(land["maps"]["100"])))
    arr = np.asarray(img, dtype=np.float32)
    assert arr.shape[:2] == (lesson._n, lesson._n)

    # Confirm vertical flip matches row 0 = south = bottom of image using the deepest lake cell.
    base = lesson._wys[100]
    lr, lc = np.unravel_index(int(np.argmax(base.lake)), base.lake.shape)
    py = lesson._n - 1 - int(lr)
    r_ch, _, b_ch = arr[py, int(lc)]
    assert b_ch > r_ch + 20.0, f"expected blue lake pixel at ({py}, {lc}), got {arr[py, int(lc)]}"


def test_basin_overlay_matches_north_up_mask_and_glacier_units(
    lesson: lesson_watershed.WatershedLesson, client: TestClient,
):
    from app import lesson_watershed_render

    land = client.get("/public/lessons/watershed").json()
    icy = land["guided_outlets"][0]
    for entry_basin in (icy["basin"],):
        r, c = entry_basin["outlet"]["row"], entry_basin["outlet"]["col"]
        mask = lesson_watershed._trace_mask(lesson._rec, (lesson._n, lesson._n), r, c)
        png = Image.open(io.BytesIO(base64.b64decode(entry_basin["overlay_base64"]))).convert("RGBA")
        rgba = np.asarray(png)
        fill = np.all(rgba == np.array(lesson_watershed_render.BASIN_FILL_RGBA, dtype=np.uint8), axis=-1)
        np.testing.assert_array_equal(fill, mask[::-1])

        wy = lesson._wys[100]
        expected_ice_km3 = float(wy.ice[mask].sum()) * lesson._cell_area_m2 * 0.917 / 1e9
        assert entry_basin["budgets"]["100"]["glacier_water_km3"] == pytest.approx(expected_ice_km3, abs=1e-3)

    # Also verify a non-guided Explore basin overlay is north-up aligned.
    guided_set = {(r, c) for _, r, c in lesson_watershed.GUIDED_OUTLETS}
    rr, cc = np.nonzero(lesson._eligible_mask)
    er, ec = next((int(r), int(c)) for r, c in zip(rr, cc, strict=True) if (int(r), int(c)) not in guided_set)
    east, north = lesson_watershed._coord_from_rc(er, ec, lesson._dx_km)
    exp = client.get("/public/lessons/watershed/basin", params={"east": east, "north": north}).json()
    exp_mask = lesson_watershed._trace_mask(lesson._rec, (lesson._n, lesson._n), er, ec)
    exp_png = Image.open(io.BytesIO(base64.b64decode(exp["overlay_base64"]))).convert("RGBA")
    exp_fill = np.all(np.asarray(exp_png) == np.array(lesson_watershed_render.BASIN_FILL_RGBA, dtype=np.uint8), axis=-1)
    np.testing.assert_array_equal(exp_fill, exp_mask[::-1])
