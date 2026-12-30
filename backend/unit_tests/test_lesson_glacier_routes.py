"""The glacier-and-climate lesson HTTP integration tests (#1218, #1248, #1343).

Kept separate from `test_glacier_lesson.py` so broad imports (`lesson_routes`, `lesson_store`)
do not pull the physics checks into rendering and persistence test selections.
"""

import base64

import numpy as np
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_glacier, lesson_params, lesson_routes, lesson_store, range_model
from unit_tests.test_glacier_lesson import _shared_glacier_lesson

pytestmark = pytest.mark.skipif(not range_model.available(), reason="needs the Rust extension")


@pytest.fixture(scope="module")
def lesson() -> lesson_glacier.GlacierLesson:
    return _shared_glacier_lesson()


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
