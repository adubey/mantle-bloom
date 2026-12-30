"""Load the required simulation extension and check each caller's native API."""

from types import ModuleType

from . import compute_threads

# Keep in sync with backend/rust/src/lib.rs when a signature changes (#1354).
_API_VERSION = 5
_REBUILD = "Rebuild with `backend/.venv/bin/python bin/build_rust.py --locked` and restart."


def require_rust(*exports: str) -> ModuleType:
    """Check exports at their call sites so the affected-test graph stays precise."""
    try:
        import mantle_bloom_rust
    except ImportError as exc:
        raise ImportError(f"Cannot load mantle_bloom_rust. {_REBUILD}") from exc

    version = getattr(mantle_bloom_rust, "API_VERSION", None)
    if version != _API_VERSION:
        raise ImportError(f"Expected mantle_bloom_rust API {_API_VERSION}, found {version!r}. {_REBUILD}")
    missing = [name for name in exports if not callable(getattr(mantle_bloom_rust, name, None))]
    if missing:
        raise ImportError(f"mantle_bloom_rust is missing {', '.join(missing)}. {_REBUILD}")
    return mantle_bloom_rust


# Rayon reads its environment only once. Catch a pool already initialized by
# an embedding process instead of silently running with the wrong limit.
if compute_threads.LIMIT is not None:
    _actual = require_rust("simulation_pool_threads").simulation_pool_threads()
    if _actual != compute_threads.LIMIT:
        raise RuntimeError(f"Rayon already has {_actual} workers, requested {compute_threads.LIMIT}. Restart the process.")
