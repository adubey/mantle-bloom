"""Focused legacy CFD migration rendering test isolated from test_render_image.py (#1342)."""

from __future__ import annotations

import io
import pickle

import numpy as np
import pytest
from PIL import Image

from app import persistence, render_image
from app.hydroclimate import atmosphere_cfd, climate
from app.world import generate_world

pytestmark = pytest.mark.usefixtures("climate_on")


def test_climate_views_render_a_world_loaded_from_a_legacy_cfd_save():
    # The render half of test_persistence.py's legacy CFD migration (#1184, #1342): the migrated
    # humidity cache, with the CFD state dropped, still draws temperature and wind arrows.
    world = generate_world(
        seed=3, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        cratons_first=False,
    )
    cache = climate.compute_climate_cached(world)
    world.wind_model = "cfd"
    world.atmosphere_cfd_state = atmosphere_cfd.init_atmosphere_cfd(world, cache)
    cache.__dict__["humidity"] = np.full_like(cache.__dict__.pop("humidity_g_kg"), 0.5)
    loaded = persistence.load_world_bytes(pickle.dumps({"format": persistence.SAVE_FORMAT, "version": 2, "world": world}))
    assert loaded.atmosphere_cfd_state is None

    for view in ("temperature", "wind"):
        png = render_image.render_png(loaded, "eckert4", view, 400, 222)
        with Image.open(io.BytesIO(png)) as image:
            pixels = np.asarray(image.convert("RGB"))
        assert np.any(np.any(pixels != render_image.BACKGROUND_RGB, axis=-1))
        if view == "wind":
            assert np.any(np.all(pixels == render_image.WIND_ARROW_COLOR, axis=-1))
