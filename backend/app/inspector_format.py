"""Shared numeric formatting for API inspector payloads."""

from __future__ import annotations

import numpy as np

COORD_DECIMALS = 6


def round_coords(values: np.ndarray) -> list:
    """Round coordinates to a stable, sub-meter precision well below visible detail."""
    return np.round(values, COORD_DECIMALS).tolist()
