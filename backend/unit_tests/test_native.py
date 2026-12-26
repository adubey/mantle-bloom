"""The simulation requires an extension with the current API before stepping (#1354)."""

import ast
import os
from pathlib import Path
import subprocess
import sys

import pytest

from app._native import require_rust

BACKEND = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(("fault", "message"), [
    ("sys.modules['mantle_bloom_rust'] = None", "Cannot load mantle_bloom_rust"),
    ("rust.API_VERSION = -1", "found -1"),
    ("del rust.KdIndex", "missing KdIndex"),
])
def test_unusable_extension_reports_forced_rebuild_before_stepping(fault, message):
    code = f"import sys, mantle_bloom_rust as rust; {fault}; import app.spatial_index"
    result = subprocess.run(
        [sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(BACKEND)},
        capture_output=True, text=True,
    )
    assert result.returncode != 0
    assert message in result.stderr
    assert "backend/.venv/bin/python bin/build_rust.py --locked" in result.stderr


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
