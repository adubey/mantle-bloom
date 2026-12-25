"""`GET /public/lessons/melting` from both entry points (#1219)."""

import copy
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import hosted, lesson_melting, main
from unit_tests.hosted_test_helpers import checkpoint_fixture

BACKEND = Path(__file__).resolve().parents[1]
ROUTE = "/public/lessons/melting"


@pytest.fixture(autouse=True)
def fresh_cache(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    lesson_melting.shared.cache_clear()
    yield
    lesson_melting.shared.cache_clear()


def test_both_entry_points_answer_the_committed_dataset():
    for app in (main.app, hosted.create_app()):
        with TestClient(app) as client:
            response = client.get(ROUTE)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "public, max-age=3600"
            assert response.json() == lesson_melting.load()
            assert len(response.content) <= lesson_melting.MAX_BYTES


def test_answering_does_not_modify_the_cached_dataset():
    before = copy.deepcopy(lesson_melting.shared())
    with TestClient(main.app) as client:
        client.get(ROUTE)
    assert lesson_melting.shared() == before


def test_the_limit_applies_before_the_file_is_read(monkeypatch):
    def unreachable():
        raise AssertionError("read the file")

    app = hosted.create_app()
    with TestClient(app) as client:
        app.state.lesson_limiter.allow = lambda key: False
        monkeypatch.setattr(lesson_melting, "load", unreachable)
        assert client.get(ROUTE).status_code == 429


def test_a_missing_file_answers_503_for_this_route_only(monkeypatch, tmp_path):
    monkeypatch.setattr(lesson_melting.load, "__defaults__", (tmp_path / "absent.json",))
    for app in (main.app, hosted.create_app()):
        with TestClient(app) as client:
            assert client.get(ROUTE).status_code == 503
            assert client.get("/public/lessons/water").status_code == 200


def test_a_fresh_hosted_process_answers_without_numpy():
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from app import hosted\n"
        "with TestClient(hosted.create_app()) as client:\n"
        f"    assert client.get('{ROUTE}').status_code == 200\n"
        "assert 'numpy' not in sys.modules, 'numpy was imported'\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=True)
