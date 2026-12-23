"""Small stepped worlds and PNG helpers shared by the render tests: kernel parity
(test_render_rust.py), snapshot construction (test_render_snapshot.py), animation
(test_render_animation.py) and the render and animation routes (test_render_routes.py)
(#1039, #1184)."""

from __future__ import annotations

import copy
import functools
import io

import numpy as np
from PIL import Image

from app import _render_rust
from app.hydroclimate import _biomes_rust, _spill_path_rust
from app.world import World, generate_world, step_world

from .conftest import climate_default_on, climate_enabled


@functools.lru_cache(maxsize=8)
def _cached_stepped_world(seed: int, steps: int, climate: bool) -> World:
    # The world is built for the requested `climate` whatever the suite default is, so the cache
    # key and the world agree.
    with climate_enabled(climate):
        w = generate_world(seed=seed, num_plates=6, node_density=0.5, climate_density=0.5)
        for _ in range(steps):
            step_world(w, 1_000_000.0)
    return w


def cached_stepped_world(seed: int = 11, steps: int = 2, climate: bool | None = None) -> World:
    """A shared stepped world. `climate=None` follows the suite default (`climate_on`): the cache is
    keyed on it, so a world first made without climate is never handed to a test that reads one
    (GitHub #1295)."""
    return _cached_stepped_world(seed, steps, climate_default_on() if climate is None else climate)


def stepped_world(seed: int = 11, steps: int = 2, *, mutate: bool = False, climate: bool | None = None) -> World:
    w = cached_stepped_world(seed, steps, climate)
    return copy.deepcopy(w) if mutate else w


def decode_png(png_bytes: bytes) -> np.ndarray:
    return np.asarray(Image.open(io.BytesIO(png_bytes)))


def force_python(monkeypatch) -> None:
    """Turn off the Rust render pipeline and the native kernels the Python render path calls
    (biome classification and shading, lake spill paths), for an all-Python reference image."""
    for module in (_render_rust, _biomes_rust, _spill_path_rust):
        monkeypatch.setattr(module, "RUST_AVAILABLE", False)
