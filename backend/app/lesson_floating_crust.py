"""The five equilibrium sections for Floating crust (#1410), from the experiment in #1213."""

from functools import cache

import numpy as np

from .range_tectonics import flexure

_SPACING_KM = 4
_SUMMIT = 64
_CAP_M = 1000
_MARKER_KM = 52


def _shore(distance: np.ndarray, surface: np.ndarray) -> list[int] | None:
    """Bracket the first dry sample seen from the sea at the right, at grid precision."""
    dry = np.flatnonzero(surface > 0)
    if not dry.size or dry[-1] == surface.size - 1:
        return None
    return distance[dry[-1]:dry[-1] + 2].tolist()


@cache
def sections() -> dict:
    """One bounded answer for the whole slider. Only crop after solving on the square plate."""
    x = np.arange(-_SUMMIT, _SUMMIT + 1) * _SPACING_KM
    radius = np.hypot(x[:, None], x[None, :])
    cap = _CAP_M / 2 * (1 + np.cos(np.pi * np.minimum(radius / 40, 1)))
    coast = 120 - 4 * np.maximum(x - 32, 0)
    spacing_m = _SPACING_KM * 1000
    before = coast + cap[_SUMMIT] - flexure(cap, spacing_m)[_SUMMIT]
    view = (x >= -48) & (x <= 96)
    distance = x[view]
    frames = []
    for removed in range(0, _CAP_M + 1, 250):
        # flexure returns positive *down*. The base moves with the plate, while the
        # surface also loses the prescribed rock. Each stop starts from the same cap.
        change = -cap * (removed / _CAP_M)
        rise = -flexure(change, spacing_m)[_SUMMIT, view]
        surface = before[view] + change[_SUMMIT, view] + rise
        frames.append({
            "removed_m": removed,
            "surface_m": surface.tolist(),
            "base_rise_m": rise.tolist(),
            "shore_km": _shore(distance, surface),
        })
    return {"distance_km": distance.tolist(), "marker_km": _MARKER_KM, "frames": frames}
