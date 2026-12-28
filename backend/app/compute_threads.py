"""Process-wide compute policy. Import before NumPy and the native extension."""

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
