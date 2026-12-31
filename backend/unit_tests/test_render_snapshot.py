"""Render snapshots: built from a world, isolated from a concurrent step, and absent for a
world with no nodes (#1039, #1184)."""

from __future__ import annotations

import copy
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from app import _render_rust, plates, render_image
from app.hydroclimate import climate
from app.world import generate_world, step_world

from .render_fixtures import stepped_world

# Snapshots copy the climate, so these worlds simulate it (suite default is off; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


@pytest.mark.usefixtures("concurrent_compute")
def test_concurrent_rust_render_matches_sequential_while_stepping():
    w = stepped_world(seed=3, steps=1)
    climate.compute_climate_cached(w)
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 240, 136, None)
    seq_png, _ = _render_rust.render_snapshot(snap, want_png=True, want_rgb=False)
    assert seq_png is not None

    # Run step_world concurrently on a clone in automatic mode (#1043).
    # Rust snapshot rendering must still match sequential bytes.
    w_step = copy.deepcopy(w)
    stepping = threading.Event()
    step_done = threading.Event()
    step_err: list[BaseException] = []

    def _step():
        stepping.set()
        try:
            step_world(w_step, 500_000.0)
            step_done.set()
        except BaseException as exc:  # noqa: BLE001 -- re-assert cleanly on caller thread
            step_err.append(exc)

    t = threading.Thread(target=_step, daemon=True)
    t.start()
    assert stepping.wait(timeout=15.0)
    try:
        conc_png, _ = _render_rust.render_snapshot(snap, want_png=True, want_rgb=False)
        assert conc_png == seq_png
    finally:
        t.join(timeout=60.0)
    assert step_err == []
    assert step_done.is_set()


def test_empty_zero_node_plates_fall_back_gracefully(monkeypatch):
    w = generate_world(seed=5, num_plates=3, node_density=0.5, climate_density=0.5)
    for plate in w.plates:
        monkeypatch.setattr(
            plate,
            "all_points_and_elevation",
            lambda: (np.empty((0, 3), dtype=np.float64), np.empty(0, dtype=np.float64)),
        )
        monkeypatch.setattr(plate, "get_bounding_polygon", lambda: np.empty((0, 3), dtype=np.float64))
    assert plates.collect_all_points(w.plates) is None
    assert _render_rust.build_render_snapshot(w, "behrmann", "elevation", 120, 68, None) is None
    png_bytes = render_image.render_png(w, "behrmann", "elevation", 120, 68)
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"


def test_render_snapshot_captures_cached_ocean_radiative_factor():
    from app.hydroclimate import climate

    w = generate_world(seed=5, num_plates=3, node_density=0.5, climate_density=0.5, star_temperature_k=3000.0)
    fields = climate.compute_climate(w, *climate.grid_dimensions(w.climate_density), skip_moisture=True)
    climate.publish_climate(w, fields)
    expected_ocean_rf = float(fields.forcing.resolved_ocean_radiative_factor)
    assert expected_ocean_rf != float(fields.forcing.radiative_factor)

    # Mutate live albedos after climate publish; snapshot must still capture the cached forcing factor.
    w.ocean_albedo_short = 0.55
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None
    assert snap.radiative_factor == expected_ocean_rf
    assert snap.ice_contrast == float(fields.forcing.resolved_ice_melt_gain)


def test_render_snapshot_captures_cached_ice_melt_gain():
    from app.hydroclimate import climate

    w = generate_world(
        seed=5, num_plates=3, node_density=0.5, climate_density=0.5,
        star_temperature_k=3000.0, ice_albedo_short=0.45, snow_albedo_short=0.85,
    )
    fields = climate.compute_climate(w, *climate.grid_dimensions(w.climate_density), skip_moisture=True)
    climate.publish_climate(w, fields)
    expected_ice_gain = float(fields.forcing.resolved_ice_melt_gain)
    assert expected_ice_gain != float(fields.forcing.ice_contrast)
    from dataclasses import replace

    fields.forcing = replace(fields.forcing, ice_age_depression_c=4.)
    w.ice_age_period_years = 100.
    w.elapsed_years = 50.
    w.ice_albedo_short = 0.25
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None
    assert snap.ice_contrast == expected_ice_gain
    assert snap.ice_age_depression_c == 4.
    fields.forcing = replace(fields.forcing, ice_age_depression_c=None)
    legacy = _render_rust.build_render_snapshot(w, "behrmann", "elevation", 120, 68, None)
    assert legacy.ice_age_depression_c == 8.


def test_rust_relief_uses_exact_neighbors_after_healpix_render():
    world = stepped_world(seed=3, steps=1, mutate=True)
    world.node_cloud_resample_mode = "healpix"
    assert not _render_rust.can_render_rust(world, "behrmann", "elevation")
    points, elevations, _, pixels = render_image._node_cloud_and_tree(world)
    assert pixels is world.node_healpix_index_cache
    render_image._hillshade_for_world(world)
    world.node_cloud_resample_mode = "kdtree"
    assert _render_rust.can_render_rust(world, "behrmann", "elevation")
    # Build the snapshot before a Python render has a chance to refresh the tuple.
    snap = _render_rust.build_render_snapshot(world, "behrmann", "elevation", 120, 68, None, show_mountains=True)
    assert snap is not None
    assert snap.hillshade is None  # Rust recomputes at Earth radius after a mode change.
    expected = render_image._classify_terrain_relief(points, elevations, world.node_position_tree_cache[1], world.sea_level_m)
    np.testing.assert_array_equal(snap.terrain_relief, expected)

    render_image._hillshade_for_world(world)
    world.planet_radius_km = 3200.0
    resized = _render_rust.build_render_snapshot(world, "behrmann", "elevation", 120, 68, None)
    world.node_hillshade_cache = None
    np.testing.assert_array_equal(resized.hillshade, render_image._hillshade_for_world(world))


def _eligibility_world(*, simulate=True, steps=5, hydro_step=5, hydro=object(), climate_step=5):
    return SimpleNamespace(
        simulate_climate_biomes=simulate, steps_taken=steps, hydrology_cache=hydro, hydrology_cache_step=hydro_step,
        climate_cache=object(), climate_cache_step=climate_step,
    )


def test_a_snapshot_is_only_taken_of_a_world_with_a_current_climate_and_routing():
    assert _render_rust.snapshot_eligible(_eligibility_world())
    assert not _render_rust.snapshot_eligible(_eligibility_world(simulate=False))
    assert not _render_rust.snapshot_eligible(_eligibility_world(steps=6, hydro_step=5, climate_step=6))
    assert not _render_rust.snapshot_eligible(_eligibility_world(steps=6, hydro_step=6, climate_step=5))
    assert _render_rust.snapshot_eligible(_eligibility_world(hydro=None))
