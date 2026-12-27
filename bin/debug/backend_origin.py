"""Run a debug script against a chosen checkout's backend, and prove it did (#1288).

`PYTHONPATH` alone is not enough: shared gate helpers insert their own checkout's backend
ahead of it. Call `select_backend` before importing anything that touches `app`.
"""
from __future__ import annotations

import argparse
import json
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


def comparison_parser(doc: str) -> argparse.ArgumentParser:
    """Arguments shared by the two-checkout benchmarks."""
    parser = argparse.ArgumentParser(description=doc, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend-root", type=Path)
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("BASELINE", "CURRENT"))
    parser.add_argument("--out", type=Path, default=None)
    return parser


def run_comparison(args: argparse.Namespace, compare, measure) -> int:
    """Either compare two saved reports, or `measure` the backend named by `--backend-root`."""
    if args.compare:
        report = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in args.compare))
    else:
        report = measure(select_backend(args.backend_root))
    text = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0 if report.get("pass", True) else 1
