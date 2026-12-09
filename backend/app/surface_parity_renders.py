"""Checkpoint PNGs for surface-parity runs and legacy-save conversions.

Kept out of `surface_parity` so the parity metrics, and the tests that import them, don't
depend on the renderer: `surface_parity.run_world` takes `render_views` as an argument (#1184).
"""

from __future__ import annotations

import time
from pathlib import Path

from . import render_image


def render_views(world, renders_dir: Path, name: str, size: tuple[int, int]) -> float:
    """Write `world`'s elevation and platesDetail views as `<name>-<age>myr-<view>.png` under
    `renders_dir`, and return the seconds spent."""
    renders_dir.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    for view in ("elevation", "platesDetail"):
        png = render_image.render_png(world, "eckert4", view, size[0], size[1])
        (renders_dir / f"{name}-{world.elapsed_years / 1e6:g}myr-{view}.png").write_bytes(png)
    return time.perf_counter() - started
