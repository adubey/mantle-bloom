"""The simulation requires an extension with the current API before stepping (#1354)."""

import ast
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app._native import require_rust

BACKEND = Path(__file__).resolve().parents[1]
REBUILD_COMMAND = "backend/.venv/bin/python bin/build_rust.py --locked"


def _run_isolated(code):
    # The child runs plain Python, so optimization would strip its assertions.
    env = {**os.environ, "PYTHONPATH": str(BACKEND), "PYTHONOPTIMIZE": "0"}
    subprocess.run([sys.executable, "-c", code], env=env, check=True)


def _assert_import_error(fault, target, message):
    # A chained traceback can mention ImportError even when a different exception escaped (#1390).
    code = f"""
import sys
import mantle_bloom_rust as rust
{fault}
try:
    import {target}
except ImportError as exc:
    assert {message!r} in str(exc)
    assert {REBUILD_COMMAND!r} in str(exc)
else:
    raise AssertionError("unusable extension accepted")
"""
    _run_isolated(code)


@pytest.mark.parametrize(("fault", "message"), [
    ("sys.modules['mantle_bloom_rust'] = None", "Cannot load mantle_bloom_rust"),
    ("rust.API_VERSION = -1", "found -1"),
    ("rust.API_VERSION = 1", "found 1"),  # pre-#1288 extension without the tidal keyword
    ("rust.API_VERSION = 2", "found 2"),  # pre-#1288 follow-up: no tidal_min_depth_m keyword
    ("rust.API_VERSION = 3", "found 3"),  # pre-#1287 wind balance, or without the tidal keyword
    ("rust.API_VERSION = 5", "found 5"),  # pre-#1485 renderers lack snapshot cooling
    ("rust.API_VERSION = 4", "found 4"),  # pre-#1399 atmospheric forcing layout
    ("del rust.KdIndex", "missing KdIndex"),
])
def test_unusable_extension_reports_forced_rebuild_before_stepping(fault, message):
    _assert_import_error(fault, "app.spatial_index", message)


def test_missing_face_wind_kernel_fails_at_world_import():
    # Ocean defaults load face winds eagerly. This import also lets the affected-test
    # selector see the world dependency of both the wind and LFPM subprocesses (#1390).
    from app import world

    _assert_import_error("del rust.project_face_wind_rs", world.__name__, "missing project_face_wind_rs")


def test_missing_lfpm_kernel_leaves_world_untouched():
    code = f"""
import mantle_bloom_rust as rust
del rust.solve_lfpm_rs
from app.world import World, step_world
world = World(seed=42, simulate_plate_movement=False, simulate_climate_biomes=True)
try:
    step_world(world, 5000)
except ImportError as exc:
    assert "missing solve_lfpm_rs" in str(exc)
    assert {REBUILD_COMMAND!r} in str(exc)
else:
    raise AssertionError("incomplete extension accepted")
assert (world.steps_taken, world.elapsed_years) == (0, 0.0)
"""
    _run_isolated(code)


def test_surface_kernel_loads_without_glacier_support():
    code = """
import mantle_bloom_rust as rust
del rust.range_glacier_sia_step_rs
from app import range_model
assert range_model.available()
assert not range_model.glacier_available()
"""
    _run_isolated(code)


def test_native_consumers_cover_the_simulation_exports():
    # Keep the inventory out of the shared loader so changes to one Rust kernel
    # reach only the modules that use it in bin/list_affected_tests.py.
    required = set()
    for path in (BACKEND / "app").rglob("*.py"):
        source = path.read_text()
        if "require_rust(" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "require_rust":
                required.update(ast.literal_eval(arg) for arg in node.args)
    rust = require_rust(*required)
    diagnostics = {"healpix_probe_pressure", "healpix_probe_balance", "render_constants_rs"}
    exports = {name for name in dir(rust) if not name.startswith("_") and callable(getattr(rust, name))}
    assert required == exports - diagnostics
