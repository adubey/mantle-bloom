"""Focused legacy CFD migration rendering test isolated from test_render_image.py (#1342)."""

from __future__ import annotations

import io
import pickle

import numpy as np
import pytest
from PIL import Image

from app import persistence, render_image
from app.hydroclimate import atmosphere_cfd_solver, climate
from app.world import generate_world

pytestmark = pytest.mark.usefixtures("climate_on")


def _load_selector():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "bin" / "list_affected_tests.py"
    spec = importlib.util.spec_from_file_location("list_affected_tests", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_climate_views_render_a_world_loaded_from_a_legacy_cfd_save():
    # The render half of test_persistence.py's legacy CFD migration (#1184, #1342): the migrated
    # humidity cache, with the CFD state dropped, still draws temperature and wind arrows.
    world = generate_world(
        seed=3, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5,
        cratons_first=False,
    )
    cache = climate.compute_climate_cached(world)
    world.wind_model = "cfd"
    world.atmosphere_cfd_state = atmosphere_cfd_solver.init_atmosphere_cfd(world, cache)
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


def test_solver_cannot_reach_state_world_climate_or_render_image():
    # Reverse-reachability guard (#1342): editing the standalone solver must not propagate
    # back into world, climate, state, or the broad test_render_image.py suite.
    from pathlib import Path

    selector = _load_selector()
    app_files = {
        selector.module_name(path): path
        for path in sorted(selector.APP_DIR.rglob("*.py"))
        if path.name != "__init__.py"
    }
    known = set(app_files)
    text_cache = {mod: path.read_text() for mod, path in app_files.items()}
    parsed_cache: dict[str, set[str]] = {}

    def deps_of(mod: str) -> set[str]:
        if mod not in parsed_cache:
            parsed = selector.imported_app_modules(app_files[mod], known)
            assert parsed is not None, mod
            parsed_cache[mod] = parsed
        return parsed_cache[mod]

    state = "hydroclimate.atmosphere_cfd"
    solver = "hydroclimate.atmosphere_cfd_solver"
    assert state in deps_of("world")

    reached: set[str] = set()
    frontier = [solver]
    while frontier:
        target = frontier.pop()
        if target in reached:
            continue
        reached.add(target)
        leaf = target.rsplit(".", 1)[-1]
        for mod, src in text_cache.items():
            if mod in reached or leaf not in src:
                continue
            if target in deps_of(mod):
                frontier.append(mod)

    assert not reached & {state, "world", "hydroclimate.climate", "render_image"}

    this_file = Path(__file__)
    legacy_deps = selector.imported_app_modules(this_file, known)
    assert legacy_deps is not None
    assert solver in legacy_deps
    broad_render_test = this_file.with_name("test_render_image.py")
    broad_deps = selector.imported_app_modules(broad_render_test, known)
    assert broad_deps is not None
    assert not broad_deps & reached
