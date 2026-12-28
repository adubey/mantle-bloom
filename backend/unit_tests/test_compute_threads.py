"""Startup controls and cross-world worker sharing (#1409)."""

import io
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
    command = [sys.executable, "-m", "app.compute_threads"]
    assert json.loads(subprocess.check_output(command, env=env)) == {
        "limit": "auto", "rayon": 3, "render": 2, "season_max": 2, "scipy": "all",
    }
    env["MANTLE_BLOOM_THREADS"] = "1"
    assert json.loads(subprocess.check_output(command, env=env)) == {
        "limit": 1, "rayon": 1, "render": 1, "season_max": 1, "scipy": 1,
    }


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


def test_video_pixels_do_not_depend_on_compute_budget(monkeypatch):
    import av
    import numpy as np

    from app import render_image

    pattern = np.random.default_rng(1409).integers(256, size=(144, 256, 3), dtype=np.uint8)
    sequences = []
    for limit in (None, 1, 4):
        monkeypatch.setattr(compute_threads, "LIMIT", limit)
        encoder = render_image.Mp4FrameEncoder(256, 144)
        try:
            for offset in range(5):
                encoder.add_rgb(np.roll(pattern, offset, axis=1))
            encoder.flush()
            threads = encoder.stream.codec_context.thread_count
        finally:
            encoder.close()
        with av.open(io.BytesIO(encoder.getvalue())) as recording:
            frames = [frame.to_ndarray(format="rgb24").tobytes() for frame in recording.decode(video=0)]
        assert len(frames) == 5
        sequences.append((threads, frames))
    assert all(frames == sequences[0][1] for _, frames in sequences)
    assert [threads for threads, _ in sequences] == [1, 1, 1]


def test_render_and_range_entry_points_share_compute_admission():
    # These decorators are chosen at import. Exercise the real entry points in
    # a fresh process and stop at their first expensive operation.
    code = """
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace
from app import compute_threads, cross_section, lithosphere_plate, painted_world, range_model, render_image, main
from threading import Lock

entered = Event()

def probe(*args, **kwargs):
    entered.set()
    raise StopIteration

lithosphere_plate.painted_layout = cross_section._build_section_frame = probe
render_image.climate.optional_climate = range_model.available = probe
model = SimpleNamespace(collision=SimpleNamespace(thickening=probe), controls=range_model.RangeControls())
main._session_or_404 = lambda _: SimpleNamespace(lock=Lock(), world=SimpleNamespace(plates=[]))
main.stats.compute_stats = main._other_plate_trees = probe
calls = [
    (main.get_stats, "stats"),
    (main.list_faults, "faults"),
    (painted_world.suggest_plate_boundaries, None, 0),
    (cross_section.render_png_base64, None, 0, 0, 32, 32),
    (render_image.sample_surface_at, None, 0, 0),
    (range_model.MountainRange,),
    (range_model.MountainRange.step, model),
]
started = Barrier(len(calls) + 1)

def call(fn, *args):
    started.wait(timeout=5)
    try:
        fn(*args)
    except StopIteration:
        return True

with ThreadPoolExecutor(len(calls)) as pool:
    with compute_threads._compute:
        jobs = [pool.submit(call, *args) for args in calls]
        started.wait(timeout=5)
        assert not entered.wait(0.1)
    assert all(job.result(timeout=5) for job in jobs)
"""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), PYTHONOPTIMIZE="0", MANTLE_BLOOM_THREADS="2")
    subprocess.run([sys.executable, "-c", code], check=True, env=env, timeout=30)


def test_offline_launcher_precedes_numpy_even_without_app_import():
    env = dict(os.environ, PYTHONOPTIMIZE="0", MANTLE_BLOOM_THREADS="2", OPENBLAS_NUM_THREADS="8")
    code = "import os; assert os.environ['OPENBLAS_NUM_THREADS'] == '1'; import numpy"
    subprocess.run([sys.executable, str(ROOT / "bin/with_threads.py"), sys.executable, "-c", code],
                   env=env, check=True)


def test_desktop_resolves_option_before_startup(monkeypatch):
    from app import desktop

    def inspect_startup():
        assert os.environ["MANTLE_BLOOM_THREADS"] == os.environ["RAYON_NUM_THREADS"] == "3"
        raise StopIteration

    monkeypatch.setattr(desktop, "_frontend_dist", inspect_startup)
    monkeypatch.setattr(sys, "argv", ["desktop", "--threads", "3"])
    monkeypatch.setattr(os, "environ", dict(os.environ, MANTLE_BLOOM_THREADS="bad"))
    with pytest.raises(StopIteration):
        desktop.main()


@pytest.mark.parametrize("module", [
    "measure_initial_relief", "measure_plate_layout", "render_craton_map",
    "rfc0022_g3_current_bands", "rfc0022_g4_coupled",
])
@pytest.mark.parametrize("as_module", [True, False])
def test_diagnostics_start_as_modules_and_files(module, as_module):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "backend"), MANTLE_BLOOM_THREADS="2")
    args = ["-m", f"bin.debug.{module}"] if as_module else [f"bin/debug/{module}.py"]
    subprocess.run([sys.executable, *args, "--help"], cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL)


@pytest.mark.parametrize(("limit", "outer", "native"), [("auto", 4, 2), ("1", 1, 1), ("3", 1, 3)])
def test_wind_diagnostics_do_not_stack_seasons_on_native_workers(limit, outer, native):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "bin/debug"), MANTLE_BLOOM_THREADS=limit, RAYON_NUM_THREADS="2")
    code = """
import rfc0022_runtime as runtime
import rfc0022_healpix_native as probe
print(runtime.EXPERIMENT_WORKERS, probe.EXPERIMENT_WORKERS, runtime.rust.simulation_pool_threads())
"""
    result = subprocess.check_output([sys.executable, "-c", code], env=env, text=True)
    assert result.strip() == f"{outer} {outer} {native}"

def test_stepped_gate_starts_without_pythonpath():
    env = dict(os.environ, MANTLE_BLOOM_THREADS="1")
    env.pop("PYTHONPATH", None)
    subprocess.run([sys.executable, "bin/debug/planet_stepped_gate.py", "--help"],
                   cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL)


def test_sweep_child_can_use_rayon_after_parent_initialization():
    # Use a subprocess timeout so a fork regression cannot hang pytest (#1409).
    code = """
from run_sweep import _worker_pool
from app.spatial_index import SpatialIndex
import numpy as np
import mantle_bloom_rust as native

assert native.simulation_pool_threads() == 2
index = SpatialIndex(np.zeros((1, 3)))
with _worker_pool(1) as pool:
    distances, _ = pool.submit(index.query, np.ones((2048, 3))).result(timeout=10)
    assert len(distances) == 2048 and np.isfinite(distances).all()
"""
    env = dict(os.environ, PYTHONPATH=str(ROOT / "bin/debug"), MANTLE_BLOOM_THREADS="2", PYTHONOPTIMIZE="0")
    subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=20)
