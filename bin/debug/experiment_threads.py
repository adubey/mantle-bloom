"""Compute limits for standalone comparisons, including historical backends.

A replay may import a different checkout's app package after creating its pool.
Read our startup helper without importing app or changing that import path.
"""

import runpy
from pathlib import Path

_options = runpy.run_path(str(Path(__file__).resolve().parents[2] / "backend/app/thread_options.py"))
_limit = _options["configure"]()
QUERY_WORKERS = _limit or -1
# A single wind task can fill Rayon and then do more work on its caller.
# Do not overlap those callers with another full native team (#1409).
EXPERIMENT_WORKERS = 1 if _limit is not None else 4
