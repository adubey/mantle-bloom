"""Startup controls and cross-world worker sharing (#1409)."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from app import compute_threads, thread_options

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("value", ["0", "-1", "1.0", "", "0x10", "two", " 2", "1025", "٥"])
def test_bad_count_is_rejected(value):
    with pytest.raises(ValueError, match="MANTLE_BLOOM_THREADS"):
        thread_options.configure(value)


def test_auto_preserves_existing_pool_defaults(monkeypatch):
    monkeypatch.setenv("RAYON_NUM_THREADS", "3")
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "5")
    monkeypatch.setenv("MANTLE_BLOOM_THREADS", "1")
    assert thread_options.configure("auto") is None
    assert os.environ["MANTLE_BLOOM_THREADS"] == "auto"
    assert os.environ["RAYON_NUM_THREADS"] == "3"
    assert os.environ["OPENBLAS_NUM_THREADS"] == "5"


@pytest.mark.parametrize("count", [1, 3])
def test_launcher_wins_before_library_imports_and_shares_native_pool(count):
    # Pools are process globals. Never try to resize one in the pytest worker.
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), MANTLE_BLOOM_THREADS="bad",
               RAYON_NUM_THREADS="5", MANTLE_BLOOM_RENDER_THREADS="4")
    code = """
import json, os
from app import compute_threads, spatial_index
import mantle_bloom_rust as native
print(json.dumps([native.simulation_pool_threads(), native.render_pool_threads(),
                  spatial_index.query_workers(10), spatial_index.query_workers(10000),
                  compute_threads.SEASON_WORKERS, os.environ['OPENBLAS_NUM_THREADS']]))
"""
    output = subprocess.check_output(
        [sys.executable, str(ROOT / "bin/with_threads.py"), "--threads", str(count), sys.executable, "-c", code],
        env=env, text=True,
    )
    assert json.loads(output) == [count, count, 1, count, min(count, 2), "1"]


def test_direct_environment_and_auto_render_override():
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), MANTLE_BLOOM_THREADS="auto",
               RAYON_NUM_THREADS="3", MANTLE_BLOOM_RENDER_THREADS="2")
    code = """
from app import compute_threads
from app._native import require_rust
rust = require_rust()
print(compute_threads.LIMIT, rust.simulation_pool_threads(), rust.render_pool_threads())
"""
    assert subprocess.check_output([sys.executable, "-c", code], env=env, text=True).strip() == "None 3 2"
    env["MANTLE_BLOOM_THREADS"] = "1"
    assert subprocess.check_output([sys.executable, "-c", code], env=env, text=True).strip() == "1 1 1"


def test_limit_gates_concurrent_work_but_releases_between_progress_messages(monkeypatch):
    monkeypatch.setattr(compute_threads, "LIMIT", 2)
    entered, release, waiting = Event(), Event(), Event()

    @compute_threads.bounded
    def other_world():
        return 42

    @compute_threads.bounded_progress
    def step():
        assert other_world() == 42
        entered.set()
        assert release.wait(3)
        yield "progress"
        raise ValueError("cancelled")

    def contend():
        waiting.set()
        return other_world()

    iterator = step()
    with ThreadPoolExecutor(2) as pool:
        current = pool.submit(next, iterator)
        assert entered.wait(3)
        contender = pool.submit(contend)
        try:
            assert waiting.wait(3)
            assert not contender.done()
        finally:
            release.set()
        assert current.result(timeout=3) == "progress"
        assert contender.result(timeout=3) == 42
        with pytest.raises(ValueError, match="cancelled"):
            next(iterator)
        assert pool.submit(other_world).result(timeout=3) == 42


def test_automatic_does_not_serialize_worlds(monkeypatch):
    monkeypatch.setattr(compute_threads, "LIMIT", None)
    assert compute_threads.bounded(len) is len
    assert compute_threads.bounded_progress(iter) is iter


def test_restart_rejects_bad_values_before_stopping_a_server(tmp_path):
    # Give the copied launcher a harmless stop script even if guard order regresses.
    scripts = tmp_path / "bin"
    scripts.mkdir()
    (tmp_path / "backend").symlink_to(ROOT / "backend", target_is_directory=True)
    (tmp_path / "frontend").symlink_to(ROOT / "frontend", target_is_directory=True)
    (scripts / "restart.sh").write_bytes((ROOT / "bin/restart.sh").read_bytes())
    (scripts / "stop.sh").write_text("#!/bin/sh\ntouch stopped\nexit 1\n")
    (scripts / "stop.sh").chmod(0o755)
    result = subprocess.run(["bash", str(scripts / "restart.sh"), "--dev", "--threads", "0"],
                            text=True, capture_output=True)
    assert result.returncode != 0 and "MANTLE_BLOOM_THREADS" in result.stderr
    assert not (tmp_path / "stopped").exists()


def test_explicit_limit_applies_to_video(monkeypatch):
    from app import render_image

    monkeypatch.setattr(compute_threads, "LIMIT", 1)
    encoder = render_image.Mp4FrameEncoder(64, 64)
    try:
        assert encoder.stream.codec_context.thread_count == 1
    finally:
        encoder.close()
