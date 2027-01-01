"""Verify generated cross-language constants stay in sync with constants/shared_constants.json (#1504)."""

from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

from app import _generated_constants as gc

ROOT = Path(__file__).resolve().parents[2]


def test_generated_constants_are_up_to_date() -> None:
    proc = subprocess.run(
        [sys.executable, str(ROOT / "bin" / "generate_constants.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_generated_math_identities() -> None:
    assert gc.SECONDS_PER_YEAR == gc.EARTH_YEAR_DAYS * gc.SECONDS_PER_DAY
    assert math.isclose(gc.ECKERT4_C, 2.0 / math.sqrt(math.pi * (4.0 + math.pi)), rel_tol=0, abs_tol=1e-15)
    assert math.isclose(gc.ECKERT4_RHS_SCALE, 2.0 + math.pi / 2.0, rel_tol=0, abs_tol=1e-15)
