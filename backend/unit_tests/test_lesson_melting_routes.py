"""`GET /public/lessons/melting` leaves the cached dataset alone (#1219); both entry points are
in test_lesson_hosted.py."""

import copy

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import lesson_melting, lesson_routes, lesson_store
ROUTE = "/public/lessons/melting"


@pytest.fixture(autouse=True)
def fresh_cache():
    lesson_melting.shared.cache_clear()
    yield
    lesson_melting.shared.cache_clear()


def test_answering_does_not_modify_the_cached_dataset():
    before = copy.deepcopy(lesson_melting.shared())
    app = FastAPI()
    app.include_router(lesson_routes.create_router(lesson_store.LessonStore(None)))
    with TestClient(app) as client:
        assert client.get(ROUTE).status_code == 200
    assert lesson_melting.shared() == before
