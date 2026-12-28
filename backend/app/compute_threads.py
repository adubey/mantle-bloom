"""Process-wide compute policy. Import before NumPy and the native extension."""

from contextlib import nullcontext
from functools import wraps
from threading import RLock

from .thread_options import configure

LIMIT = configure()
QUERY_WORKERS = LIMIT or -1
SEASON_WORKERS = min(2, LIMIT or 2)

# A phase may already use the entire requested budget. Share admission across
# worlds and map renders, but never hold it across a streamed progress yield.
# Nested generation, stepping and rendering on the same thread are safe.
_compute = RLock()


def admission():
    """For routes that must acquire their session lock before the compute lock."""
    return _compute if LIMIT is not None else nullcontext()


def bounded(function):
    if LIMIT is None:
        return function

    @wraps(function)
    def run(*args, **kwargs):
        with _compute:
            return function(*args, **kwargs)

    return run


def bounded_progress(function):
    if LIMIT is None:
        return function

    @wraps(function)
    def run(*args, **kwargs):
        progress = function(*args, **kwargs)
        try:
            while True:
                with _compute:
                    try:
                        message = next(progress)
                    except StopIteration as done:
                        return done.value
                yield message
        finally:
            with _compute:
                progress.close()

    return run


if __name__ == "__main__":
    # Inspect in a fresh process without making automatic server launches
    # allocate either pool just to report its size (#1409).
    import json

    from ._native import require_rust

    native = require_rust("simulation_pool_threads", "render_pool_threads")
    print(json.dumps({
        "limit": LIMIT or "auto",
        "rayon": native.simulation_pool_threads(),
        "render": native.render_pool_threads(),
        "season_max": SEASON_WORKERS,
        "scipy": LIMIT or "all",
    }))
