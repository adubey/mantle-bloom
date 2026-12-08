"""Optional Rust kernel for hydrology's lake spill paths (#1039, #1184).

Depends only on the extension and NumPy, so hydrology can dispatch to it without importing
the rendering bridge (`app._render_rust`). The Numba reference algorithm, and the choice
between it and this kernel, stay in `hydrology._spill_path`."""

import logging
import os

import numpy as np

try:
    if os.environ.get("MANTLE_BLOOM_DISABLE_RUST") == "1":
        raise ImportError
    import mantle_bloom_rust as _imported_rust
except ImportError:
    _imported_rust = None

_REQUIRED_RUST_EXPORTS = ("spill_path_rs",)


def _resolve_rust_module(mod):
    """`mod` when it has every export this adapter calls, else None after a stale-build warning."""
    if mod is None:
        return None
    missing = [name for name in _REQUIRED_RUST_EXPORTS if not hasattr(mod, name)]
    if missing:
        logging.getLogger(__name__).warning(
            "mantle_bloom_rust is missing spill-path exports %s (stale build?); falling back to "
            "Python. Rebuild with `backend/.venv/bin/python bin/build_rust.py` or `./bin/setup.sh`.",
            missing,
        )
        return None
    return mod


_rust = _resolve_rust_module(_imported_rust)
RUST_AVAILABLE: bool = _rust is not None


def spill_path(
    indptr: np.ndarray,
    indices: np.ndarray,
    elevation: np.ndarray,
    is_ocean: np.ndarray,
    source: int,
    target: int,
    ceiling: float,
    max_nodes: int,
) -> list[int]:
    """The minimax, then fewest-hop, spill path from `source` to `target` over the CSR
    neighbour graph (`indptr`, `indices`), never rising above `ceiling` nor searching more than
    `max_nodes` nodes; ocean nodes other than `target` are excluded. Empty when unreachable.
    Same contract as `hydrology._spill_pass_level` followed by `hydrology._fewest_hops_path`."""
    return list(
        _rust.spill_path_rs(
            np.ascontiguousarray(indptr, dtype=np.int64),
            np.ascontiguousarray(indices, dtype=np.int64),
            np.ascontiguousarray(elevation, dtype=np.float64),
            np.ascontiguousarray(is_ocean, dtype=np.bool_),
            int(source),
            int(target),
            float(ceiling),
            int(max_nodes),
        )
    )
