"""Run a debug script against a chosen checkout's backend, and prove it did (#1288).

`PYTHONPATH` alone is not enough: shared gate helpers insert their own checkout's backend
ahead of it. Call `select_backend` before importing anything that touches `app`.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from planet_earth_parity import (  # noqa: E402
    _configure_backend_path, _git_identity, _native_extension_sha256, assert_import_origin,
)


def select_backend(backend_root: Path) -> dict:
    """Import `app` and the Rust extension from `backend_root`; raise if anything else wins."""
    root = _configure_backend_path(Path(backend_root))
    import mantle_bloom_rust
    from app import _native, planet
    from app.hydroclimate import climate, ocean

    modules = assert_import_origin(root, {
        "app.planet": planet,
        "app._native": _native,
        "app.hydroclimate.ocean": ocean,
        "app.hydroclimate.climate": climate,
        "mantle_bloom_rust": mantle_bloom_rust,
    })
    return {
        **_git_identity(root.parent),
        "modules": modules,
        "native_api_version": getattr(mantle_bloom_rust, "API_VERSION", None),
        "native_extension_sha256": _native_extension_sha256(),
        "python": sys.version.split()[0],
    }


def backend_root_from_argv(argv: list[str]) -> Path | None:
    """The `--backend-root` value, read before argparse so it can precede `app` imports."""
    for index, arg in enumerate(argv):
        if arg == "--backend-root" and index + 1 < len(argv):
            return Path(argv[index + 1])
        if arg.startswith("--backend-root="):
            return Path(arg.split("=", 1)[1])
    return None
