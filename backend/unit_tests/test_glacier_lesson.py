"""The glacier-and-climate lesson (#1218, #1248): parameter snapping, transient runs, and route."""

import base64
import math

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_glacier, lesson_params, lesson_routes, lesson_store, range_model

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture(scope="module")
def lesson():
    return lesson_glacier.GlacierLesson()


def test_temperature_snaps_to_grid_and_clamps():
    assert lesson_params.snap_glacier_temp(-2.4) == -2
    assert lesson_params.snap_glacier_temp(1e9) == lesson_params.GLACIER_TEMP_MAX_C
    assert lesson_params.snap_glacier_temp(-1e9) == lesson_params.GLACIER_TEMP_MIN_C
    with pytest.raises(ValueError):
        lesson_params.snap_glacier_temp(math.nan)


def test_glacier_advances_under_cooling_and_retreats_with_lag_under_warming(lesson, monkeypatch):
    assert lesson._model.ice.max() > 0.0
    assert lesson._start_ice.max() > 0.0
    base = lesson.run(0)
    assert base.distance_km[0] == 0.0
    assert base.distance_km == sorted(base.distance_km)
    assert len(base.ice_frames) == lesson_glacier.RESPONSE_STEPS + 1
    assert len(base.length_km) == lesson_glacier.RESPONSE_STEPS + 1
    assert base.length_km[0] == pytest.approx(base.length_km[-1])

    # Three steps show a lag. Keep short runs out of the shared cache and check
    # the complete 500-year response through run() in the nightly suite (#1340).
    with monkeypatch.context() as patch:
        patch.setattr(lesson_glacier, "RESPONSE_STEPS", 3)
        cool = lesson._simulate(-3)
        warm = lesson._simulate(3)

    assert cool.snowline_m < base.snowline_m < warm.snowline_m
    assert cool.length_km[-1] > base.length_km[0]
    assert warm.length_km[0] == base.length_km[0]
    assert warm.length_km[-1] < warm.length_km[0]
    assert warm.length_km[1] > warm.length_km[-1]


def test_glacier_crop_arrays_match_dimensions(lesson):
    run = lesson.run(0)
    n = run.crop_n
    assert n == 2 * lesson_glacier.CROP_HALF_CELLS
    assert len(run.crop_ice_frames_b64) == lesson_glacier.RESPONSE_STEPS + 1
    z = np.frombuffer(base64.b64decode(run.crop_z_b64), dtype="<f4")
    rain = np.frombuffer(base64.b64decode(run.crop_rain_b64), dtype="<f4")
    ice0 = np.frombuffer(base64.b64decode(run.crop_ice_frames_b64[0]), dtype="<u2")
    assert z.shape == (n * n,)
    assert rain.shape == (n * n,)
    assert ice0.shape == (n * n,)
    assert ice0.max() > 0


def test_glacier_route_returns_run_and_validates_query(lesson):
    store = lesson_store.LessonStore(None)
    store._glacier = lesson
    app = FastAPI()
    app.include_router(lesson_routes.create_router(store))
    client = TestClient(app)

    ok = client.get("/public/lessons/glacier?temp=2.2")
    assert ok.status_code == 200
    body = ok.json()
    assert body["temp_offset_c"] == 2
    assert body["step_years"] == lesson_glacier.RESPONSE_STEP_YEARS
    assert len(body["ice_frames"]) == lesson_glacier.RESPONSE_STEPS + 1
    assert ok.headers["cache-control"] == "public, max-age=3600"

    bad = client.get("/public/lessons/glacier?temp=nan")
    assert bad.status_code == 400

    custom_bed = [2600 - 60 * i for i in range(lesson_params.GLACIER_PROFILE_POINTS)]
    custom_ok = client.post("/public/lessons/glacier/custom", json={"bed_m": custom_bed, "temp_offset_c": 3})
    assert custom_ok.status_code == 200
    custom_body = custom_ok.json()
    assert custom_body["temp_offset_c"] == 3
    assert custom_body["distance_km"] == [float(i) for i in range(lesson_params.GLACIER_PROFILE_POINTS)]
    assert custom_body["bed_m"] == custom_bed
    custom_z = np.frombuffer(base64.b64decode(custom_body["crop_z_b64"]), dtype="<f4").reshape(
        custom_body["crop_n"], custom_body["crop_n"]
    )
    assert list(custom_z[custom_body["crop_n"] // 2]) == pytest.approx(custom_bed)
    assert len(custom_body["ice_frames"]) == lesson_glacier.RESPONSE_STEPS + 1
    assert len(custom_body["crop_ice_frames_b64"]) == lesson_glacier.RESPONSE_STEPS + 1
    assert custom_body["length_km"][-1] < custom_body["length_km"][0]

    custom_bad = client.post("/public/lessons/glacier/custom", json={"bed_m": [1000.0], "temp_offset_c": 0})
    assert custom_bad.status_code == 400


def test_two_separate_glacier_segments_exclude_bare_valley(lesson):
    ice = np.zeros(lesson_params.GLACIER_PROFILE_POINTS, dtype=np.float64)
    ice[2:6] = 20.0
    ice[30:35] = 20.0
    expected = round(
        (lesson._distance_km[5] - lesson._distance_km[2])
        + (lesson._distance_km[34] - lesson._distance_km[30]),
        1,
    )
    assert lesson._line_length_km(ice, lesson._distance_km) == expected
