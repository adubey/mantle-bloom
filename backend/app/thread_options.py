"""Startup options shared by the desktop, server and offline launchers (#1409).

Keep this module free of numerical imports. Native libraries may read their
environment once, even before the first world is loaded.
"""

# The preflight in restart.sh can run on the system Python before setup.
from __future__ import annotations

import argparse
import os

SETTING = "MANTLE_BLOOM_THREADS"
# Bound requests before creating OS threads. This is also SciPy's worker count.
MAX_THREADS = 1024


def add_option(parser: argparse.ArgumentParser, *, default: str = "1") -> None:
    parser.add_argument("--threads", metavar="N|auto", default=os.environ.get(SETTING, default),
                        help=f"Compute workers (default: ${SETTING} or {default})")


def configure(value: str | None = None, *, default: str = "1") -> int | None:
    """Resolve CLI over environment at startup. Auto preserves library defaults."""
    raw = os.environ.get(SETTING, default) if value is None else value
    if raw == "auto":
        os.environ[SETTING] = raw
        return None
    if not (raw.isascii() and raw.isdecimal() and len(raw) <= 4 and 1 <= int(raw) <= MAX_THREADS):
        raise ValueError(f"--threads / {SETTING} must be auto or an integer from 1 to {MAX_THREADS}")
    count = int(raw)
    os.environ[SETTING] = os.environ["RAYON_NUM_THREADS"] = str(count)
    # The two seasonal solves can run concurrently. Keep their inner libraries
    # serial instead of giving every outer worker another full team.
    for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS",
                 "VECLIB_MAXIMUM_THREADS", "NUMEXPR_NUM_THREADS", "BLIS_NUM_THREADS"):
        os.environ[name] = "1"
    return count


def apply_option(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    try:
        configure(args.threads)
    except ValueError as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    try:
        print("Compute threads:", configure() or "auto")
    except ValueError as error:
        raise SystemExit(str(error)) from None
