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
def fresh_cache():
    lesson_melting.shared.cache_clear()
    yield
    lesson_melting.shared.cache_clear()


@pytest.fixture
def hosted_app(tmp_path, monkeypatch):
    """A function that builds the hosted app over a throwaway volume. The volume is set only then: set any earlier,
    the local app's per-process world store would pick it up and keep it for later tests."""

    def build():
        checkpoint_fixture(tmp_path, monkeypatch)
        return hosted.create_app()

    return build


def test_both_entry_points_answer_the_committed_dataset(hosted_app):
    for build in (lambda: main.app, hosted_app):
        with TestClient(build()) as client:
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


def test_the_limit_applies_before_the_file_is_read(hosted_app, monkeypatch):
    def unreachable():
        raise AssertionError("read the file")

    app = hosted_app()
    with TestClient(app) as client:
        app.state.lesson_limiter.allow = lambda key: False
        monkeypatch.setattr(lesson_melting, "load", unreachable)
        assert client.get(ROUTE).status_code == 429


def test_a_missing_file_answers_503_for_this_route_only(hosted_app, monkeypatch, tmp_path):
    monkeypatch.setattr(lesson_melting.load, "__defaults__", (tmp_path / "absent.json",))
    for build in (lambda: main.app, hosted_app):
        with TestClient(build()) as client:
            assert client.get(ROUTE).status_code == 503
            assert client.get("/public/lessons/water").status_code == 200


def test_a_fresh_hosted_process_answers_without_numpy(tmp_path, monkeypatch):
    checkpoint_fixture(tmp_path, monkeypatch)
    code = (
        "import sys\n"
        "from fastapi.testclient import TestClient\n"
        "from app import hosted\n"
        "with TestClient(hosted.create_app()) as client:\n"
        f"    assert client.get('{ROUTE}').status_code == 200\n"
        "assert 'numpy' not in sys.modules, 'numpy was imported'\n"
    )
    subprocess.run([sys.executable, "-c", code], cwd=BACKEND, check=True)
