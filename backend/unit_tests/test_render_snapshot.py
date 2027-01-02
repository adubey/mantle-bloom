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
    assert snap.hillshade is not None  # Recomputed at Earth radius and cached after a mode change (#1543).
    assert snap.channel_depth is None
    assert snap.channel_width is None
    assert world.node_hillshade_cache is not None
    assert world.node_hillshade_cache[0] == "kdtree"
    assert world.node_hillshade_cache[1] == world.planet_radius_km * 1000.0
    np.testing.assert_array_equal(snap.hillshade, world.node_hillshade_cache[2])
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


def test_extract_river_arrays_cached_per_hydrology_revision_and_not_pickled(monkeypatch):
    w = stepped_world(seed=3, steps=1, mutate=True)
    climate.compute_climate_cached(w)
    hydro = w.hydrology_cache
    assert hydro is not None

    calls = 0
    orig_drawn = render_image.drawn_river_segments

    def _counting_drawn(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_drawn(*args, **kwargs)

    monkeypatch.setattr(render_image, "drawn_river_segments", _counting_drawn)

    first = _render_rust._extract_river_arrays(w)
    second = _render_rust._extract_river_arrays(w)
    assert calls == 1
    assert first is second
    assert all(not arr.flags.writeable for arr in first)

    # Pickling must strip the transient render cache from HydrologyFields.
    assert "_render_river_arrays_cache" in hydro.__dict__
    assert "_render_river_arrays_cache" not in hydro.__getstate__()

    # Changing planet radius or node density invalidates the cached entry.
    w.planet_radius_km = 5000.0
    third = _render_rust._extract_river_arrays(w)
    assert calls == 2
    assert third is not first


def test_snapshot_reuses_aligned_hydro_ocean_for_glaciers(monkeypatch):
    from app import node_sampling
    from app.hydroclimate import hydrology

    w = stepped_world(seed=3, steps=1, mutate=True)
    climate.compute_climate_cached(w)
    # Seed glacier depth on the first plate so the glacier-grounding branch executes.
    w.plates[0].set_fields_on_plate(glacier_depth=np.full(w.plates[0].node_count(), 200.0))

    # Baseline via hydrology.sample_is_ocean.
    collected = plates.collect_all_points(w.plates)
    assert collected is not None
    all_points, all_elevation, _ = collected
    expected_ocean = hydrology.sample_is_ocean(w, all_points, all_elevation <= w.sea_level_m)

    def _forbid_snapshot_indices(*args, **kwargs):
        raise AssertionError("aligned hydro_is_ocean should be reused without resampling")

    monkeypatch.setattr(node_sampling, "snapshot_indices", _forbid_snapshot_indices)
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None
    assert snap.hydro_points_same
    np.testing.assert_array_equal(snap.hydro_is_ocean, expected_ocean)

    # Dry-world ocean_water_volume_m3 == 0.0 must still treat all nodes as non-ocean.
    w.ocean_water_volume_m3 = 0.0
    dry_snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert dry_snap is not None
    np.testing.assert_array_equal(dry_snap.glacier_depth, plates.collect_all_glacier_depth(w.plates))


def test_rust_hillshade_cached_across_renders_and_invalidates_cleanly(monkeypatch):
    from app import node_sampling

    w = stepped_world(seed=3, steps=1, mutate=True)
    climate.compute_climate_cached(w)
    w.node_hillshade_cache = None

    # Biome view does not need or populate hillshade.
    biome_snap = _render_rust.build_render_snapshot(w, "behrmann", "biome", 120, 68, None)
    assert biome_snap is not None
    assert biome_snap.hillshade is None
    assert w.node_hillshade_cache is None

    calls = 0
    orig_compute = _render_rust._rust.compute_hillshade_rs

    def _counting_compute(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_compute(*args, **kwargs)

    monkeypatch.setattr(_render_rust._rust, "compute_hillshade_rs", _counting_compute)

    # First combined render computes hillshade in Rust and caches it read-only on world.
    snap1 = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap1 is not None
    assert snap1.hillshade is not None
    assert not snap1.hillshade.flags.writeable
    assert snap1.channel_depth is None
    assert snap1.channel_width is None
    assert calls == 1
    assert w.node_hillshade_cache is not None
    assert w.node_hillshade_cache[2] is snap1.hillshade

    # Repeat combined render and switch to elevation reuse the cached hillshade.
    snap2 = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    snap_elev = _render_rust.build_render_snapshot(w, "behrmann", "elevation", 120, 68, None)
    assert calls == 1
    np.testing.assert_array_equal(snap2.hillshade, snap1.hillshade)
    np.testing.assert_array_equal(snap_elev.hillshade, snap1.hillshade)

    # Cached PNG/RGB matches uncached Rust hillshade bit-for-bit.
    png_cached, rgb_cached = _render_rust.render_snapshot(snap1, want_png=True, want_rgb=True)
    from dataclasses import replace

    cdepth = np.ascontiguousarray(plates.collect_all_channel_depth(w.plates), dtype=np.float64)
    cwidth = np.ascontiguousarray(plates.collect_all_channel_width(w.plates), dtype=np.float64)
    snap_uncached = replace(snap1, hillshade=None, channel_depth=cdepth, channel_width=cwidth)
    png_uncached, rgb_uncached = _render_rust.render_snapshot(snap_uncached, want_png=True, want_rgb=True)
    assert png_cached == png_uncached
    np.testing.assert_array_equal(rgb_cached, rgb_uncached)

    # Invalidating geometry clears the cache and forces recomputation.
    node_sampling.invalidate_geometry(w)
    assert w.node_hillshade_cache is None
    snap3 = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap3 is not None
    assert calls == 2
    np.testing.assert_array_equal(snap3.hillshade, snap1.hillshade)

    # Changing glacier depth after invalidation produces updated hillshade.
    node_sampling.invalidate_geometry(w)
    w.plates[0].set_fields_on_plate(glacier_depth=np.full(w.plates[0].node_count(), 1500.0))
    snap_ice = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap_ice is not None
    assert calls == 3
    assert not np.array_equal(snap_ice.hillshade, snap1.hillshade)


def test_biome_grid_node_indices_cached_across_views_and_rotations(monkeypatch):
    from dataclasses import replace

    from app import geometry, node_sampling

    w = stepped_world(seed=3, steps=1, mutate=True)
    climate.compute_climate_cached(w)
    w.node_biome_grid_idx_cache = None

    # Elevation view does not populate the biome-grid lookup cache.
    elev_snap = _render_rust.build_render_snapshot(w, "behrmann", "elevation", 120, 68, None)
    assert elev_snap is not None
    assert elev_snap.biome_grid_node_indices is None
    assert w.node_biome_grid_idx_cache is None

    calls = 0
    orig_compute = _render_rust._rust.compute_biome_grid_node_indices_rs

    def _counting_compute(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig_compute(*args, **kwargs)

    monkeypatch.setattr(_render_rust._rust, "compute_biome_grid_node_indices_rs", _counting_compute)

    # First combined render computes and caches the unrotated lookup table read-only.
    snap1 = _render_rust.build_render_snapshot(w, "eckert4", "combined", 160, 90, None)
    assert snap1 is not None
    assert snap1.biome_grid_node_indices is not None
    assert not snap1.biome_grid_node_indices.flags.writeable
    assert calls == 1
    assert w.node_biome_grid_idx_cache is not None
    assert w.node_biome_grid_idx_cache[:3] == (snap1.grid_h, snap1.grid_w, len(snap1.points))
    assert w.node_biome_grid_idx_cache[3] is snap1.biome_grid_node_indices

    # Switching view, projection, dimensions, and camera rotation reuses the exact same array.
    rot = geometry.rotation_matrix(np.array([0.0, 0.0, 1.0]), 0.7)
    snap_biome = _render_rust.build_render_snapshot(w, "behrmann", "biome", 200, 112, rot)
    assert snap_biome is not None
    assert calls == 1
    assert snap_biome.biome_grid_node_indices is snap1.biome_grid_node_indices

    # Bit-exact parity against uncached Rust lookup for both combined and biome (rotated).
    for snap in (snap1, snap_biome):
        png_c, rgb_c = _render_rust.render_snapshot(snap, want_png=True, want_rgb=True)
        png_u, rgb_u = _render_rust.render_snapshot(
            replace(snap, biome_grid_node_indices=None), want_png=True, want_rgb=True,
        )
        assert png_c == png_u
        np.testing.assert_array_equal(rgb_c, rgb_u)

    # Invalidating geometry clears the cache and forces recomputation.
    node_sampling.invalidate_geometry(w)
    assert w.node_biome_grid_idx_cache is None
    snap2 = _render_rust.build_render_snapshot(w, "eckert4", "combined", 160, 90, None)
    assert snap2 is not None
    assert calls == 2
    np.testing.assert_array_equal(snap2.biome_grid_node_indices, snap1.biome_grid_node_indices)
