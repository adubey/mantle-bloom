"""Native rendering input validation and model constants (#1039)."""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from app import _render_rust, elevation_palette, geometry, projections, render_image
from app.hydroclimate import biomes, climate, sea_ice

from .render_fixtures import stepped_world

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


def test_render_pool_has_workers():
    assert _render_rust.render_pool_threads() >= 1


def _checkerboard_snapshot(view, projection):
    # A one-cell error in either direction swaps Ice Cap and Hot Desert (#1420).
    rows, cols = 10, 20
    lat, _, xyz = render_image._biome_grid(rows, cols)
    n = rows * cols
    ice = (np.indices((rows, cols)).sum(axis=0) % 2 == 0).ravel()
    rotation = geometry.rotation_matrix(np.array([0., 0., 1.]), 0.98 * np.pi / cols)
    return _render_rust.RenderSnapshot(
        view=view, projection=projection, width=550, height=306, view_rotation=rotation,
        stroke_scale_override=1., grid_h=rows, grid_w=cols, grid_spacing_rad=np.pi / rows,
        sea_level_m=0., planet_radius_km=6371., axial_tilt_deg=0., solar_multiplier=1.,
        radiative_factor=1., pressure_factor=1., year_factor_land=1., year_factor_ocean=1.,
        ice_contrast=1., year_length_earth_years=1., ice_age_depression_c=0., smooth_sea_ice=False, soft_sea_ice_edge=False,
        show_mountains=False, show_plains_plateaus=False, tectonics_bbox=None,
        points=xyz.reshape(n, 3), elevation=np.full(n, 100.), lake_depth=np.zeros(n),
        lake_ice=np.zeros(n), glacier_depth=1000. * ice, hillshade=np.ones(n),
        channel_depth=None, channel_width=None, terrain_relief=None, hydro_points_same=False,
        hydro_points=None, hydro_is_ocean=None, hydro_is_sea=None, hydro_perennial_lake_ice=None,
        clim_air_temp=np.full(n, 25.), clim_ocean_temp=np.full(n, 25.), clim_precip=np.zeros(n),
        clim_lat_deg=lat, clim_elev_m=None, clim_is_ocean=None, clim_h=rows, clim_w=cols,
        river_from_xyz=np.empty((0, 3)), river_to_xyz=np.empty((0, 3)), river_width_frac=np.empty(0),
        river_color_alpha=np.empty(0), river_canyon_fill=np.empty(0, dtype=np.int32),
    )


@pytest.mark.parametrize("projection", ["behrmann", "eckert4"])
@pytest.mark.parametrize("view", ["biome", "combined"])
def test_native_seam_recovers_exact_class(view, projection):
    snap = _checkerboard_snapshot(view, projection)
    png, _ = _render_rust.render_snapshot(snap)
    alpha = np.asarray(Image.open(io.BytesIO(png)))[:, :, 3]
    ice = 254 - biomes.ICE_CAP
    desert = 254 - biomes.koppen_index("BWh")
    assert set(np.unique(alpha)) == {255, ice, desert}

    # Locate holes in the rectangle pass independently of Rust's repaired alpha.
    grid = render_image._biome_grid(snap.grid_h, snap.grid_w)
    padding = render_image.PADDING_PX * snap.width / render_image.REFERENCE_WIDTH_PX
    centers, hw, hh, scale, cx, cy = render_image._project_climate_grid(
        *grid, projection, snap.view_rotation, snap.width, snap.height, padding,
    )
    painted = np.zeros((*alpha.shape, 1), dtype=np.uint8)
    render_image._fill_rects(np.zeros_like(painted), centers, hw, hh, np.zeros(len(centers)), coverage=painted)
    a, b = render_image._sphere_extent(projection)[1]
    x = (np.arange(snap.width) + 0.5 - cx) / (scale * a)
    y = (cy - np.arange(snap.height)[:, None] - 0.5) / (scale * b)
    limit = 1 if projection == "behrmann" else (1 + np.sqrt(np.maximum(0, 1 - y*y))) / 2
    missing = (np.abs(y) <= 1) & (np.abs(x) <= limit) & (painted[:, :, 0] == 0)
    row, col = np.nonzero(missing)
    assert row.size and np.all(x[col] < 0)

    # The last column wraps west. Project latitude edges forward to get its row
    # without depending on the inverse projection used by the repair (#1420).
    edges = np.linspace(np.pi / 2, -np.pi / 2, snap.grid_h + 1)
    _, northing = projections.project(projection, edges, np.zeros_like(edges))
    source_row = np.searchsorted(cy - scale * northing, row + 0.5) - 1
    expected = np.where((source_row + snap.grid_w - 1) % 2 == 0, ice, desert)
    np.testing.assert_array_equal(alpha[row, col], expected)


def test_render_entrypoints_validate_inputs_without_panicking():
    rust = _render_rust._rust

    w = stepped_world(seed=7, steps=1)
    climate.compute_climate_cached(w)
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None

    with pytest.raises(ValueError, match="point array length mismatch"):
        rust.render_biome_or_combined(
            "combined", snap.projection, snap.width, snap.height, snap.view_rotation,
            snap.grid_h, snap.grid_w, snap.sea_level_m, snap.planet_radius_km,
            snap.axial_tilt_deg, snap.solar_multiplier,
            snap.smooth_sea_ice, snap.soft_sea_ice_edge,
            snap.points, snap.elevation[:-1], snap.lake_depth, snap.lake_ice, snap.glacier_depth,
            snap.hillshade, snap.channel_depth, snap.channel_width,
            snap.hydro_points_same, snap.hydro_points, snap.hydro_is_ocean, snap.hydro_is_sea,
            snap.hydro_perennial_lake_ice,
            snap.clim_air_temp, snap.clim_ocean_temp, snap.clim_precip, snap.clim_lat_deg,
            snap.clim_elev_m, snap.clim_is_ocean, snap.clim_h, snap.clim_w,
            snap.river_from_xyz, snap.river_to_xyz, snap.river_width_frac,
            snap.river_color_alpha, snap.river_canyon_fill, True, False, snap.stroke_scale_override,
        )

    snap_elev = _render_rust.build_render_snapshot(w, "behrmann", "elevation", 120, 68, None)
    assert snap_elev is not None
    with pytest.raises(ValueError, match="render dimensions"):
        rust.render_elevation(
            snap_elev.projection, 0, 68, snap_elev.view_rotation,
            snap_elev.grid_spacing_rad, snap_elev.sea_level_m, snap_elev.axial_tilt_deg,
            snap_elev.solar_multiplier, snap_elev.smooth_sea_ice, snap_elev.soft_sea_ice_edge,
            snap_elev.show_mountains, snap_elev.show_plains_plateaus, snap_elev.tectonics_bbox,
            snap_elev.points, snap_elev.elevation, snap_elev.lake_depth, snap_elev.lake_ice,
            snap_elev.glacier_depth, snap_elev.hillshade, snap_elev.channel_depth,
            snap_elev.channel_width, snap_elev.terrain_relief,
            snap_elev.hydro_points_same, snap_elev.hydro_points, snap_elev.hydro_is_ocean,
            snap_elev.hydro_is_sea, snap_elev.hydro_perennial_lake_ice,
            snap_elev.clim_air_temp, snap_elev.clim_ocean_temp, snap_elev.clim_lat_deg,
            snap_elev.clim_elev_m, snap_elev.clim_is_ocean, snap_elev.clim_h, snap_elev.clim_w,
            snap_elev.river_from_xyz, snap_elev.river_to_xyz, snap_elev.river_width_frac[:-1],
            snap_elev.river_color_alpha, snap_elev.river_canyon_fill, True, False,
            snap_elev.stroke_scale_override,
        )


def test_rust_render_constants_match_python_tables():
    rust = _render_rust._rust
    c = rust.render_constants_rs()

    assert np.array_equal(np.asarray([list(row) for row in c["biome_colors"]], dtype=np.uint8), biomes.BIOME_COLORS)
    np.testing.assert_allclose(c["elevation_stop_e"], elevation_palette._ELEVATION_STOP_E)
    np.testing.assert_allclose(c["elevation_stop_rgb"], elevation_palette._ELEVATION_STOP_RGB)
    assert tuple(c["background_rgb"]) == render_image.BACKGROUND_RGB
    assert tuple(c["lake_color_rgb"]) == render_image.LAKE_COLOR_RGB
    assert tuple(c["sea_color_rgb"]) == render_image.SEA_COLOR_RGB
    assert tuple(c["glacier_color_rgb"]) == render_image.GLACIER_COLOR_RGB
    assert tuple(c["river_color_rgb"]) == render_image.RIVER_COLOR_RGB
    assert tuple(c["mountain_overlay_rgb"]) == render_image.MOUNTAIN_OVERLAY_RGB
    assert tuple(c["plains_plateau_overlay_rgb"]) == render_image.PLAINS_PLATEAU_OVERLAY_RGB
    assert c["terrain_overlay_alpha"] == pytest.approx(render_image.TERRAIN_OVERLAY_ALPHA)
    assert c["cell_overlap_factor"] == pytest.approx(render_image.CELL_OVERLAP_FACTOR)
    assert c["cell_blur_radius_px"] == pytest.approx(render_image.CELL_BLUR_RADIUS_PX)
    assert c["biome_shade_amplitude"] == pytest.approx(biomes.BIOME_SHADE_AMPLITUDE)
    assert c["continentality_saturation_rad"] == pytest.approx(biomes.CONTINENTALITY_SATURATION_RAD)
    assert c["shelf_range_rad"] == pytest.approx(biomes.SHELF_RANGE_RAD)
    assert c["cooling_days"] == pytest.approx(sea_ice.COOLING_DAYS)
    assert c["seawater_freezing_c"] == pytest.approx(sea_ice.SEAWATER_FREEZING_C)
    assert c["ocean_heat_flux_w_m2"] == pytest.approx(sea_ice.OCEAN_HEAT_FLUX_W_M2)
    assert c["polar_sea_ice_fraction"] == pytest.approx(sea_ice.POLAR_SEA_ICE_FRACTION)
    assert c["perennial_cover_low"] == pytest.approx(sea_ice.PERENNIAL_COVER_LOW)
    assert c["perennial_cover_high"] == pytest.approx(sea_ice.PERENNIAL_COVER_HIGH)
    assert c["combined_lake_id_code"] == render_image.COMBINED_LAKE_ID_CODE
    assert c["combined_sea_id_code"] == render_image.COMBINED_SEA_ID_CODE


def test_unequal_ocean_and_global_factor_render_snapshot(monkeypatch):
    from app.hydroclimate import sea_ice

    w = stepped_world(seed=11, steps=1, mutate=True)
    w.star_temperature_k = 3000.0
    w.solar_multiplier = 0.85
    w.greenhouse_optical_depth = 0.9
    w.atmosphere_pressure_bar = 0.8
    w.year_length_earth_years = 1.5
    w.ocean_albedo_short = 0.04
    w.ground_albedo_short = 0.45
    w.ice_albedo_short = 0.45
    w.snow_albedo_short = 0.85
    fields = climate.compute_climate(w, *climate.grid_dimensions(w.climate_density))
    assert fields.forcing.resolved_ocean_radiative_factor != fields.forcing.radiative_factor
    assert fields.forcing.resolved_ice_melt_gain != fields.forcing.ice_contrast
    climate.publish_climate(w, fields)
    ice_new = sea_ice.climate_grid_balance(
        w, fields.lat_deg, fields.ocean_temperature_c, fields.is_ocean, forcing=fields.forcing,
    )
    legacy_forcing = fields.forcing.__class__(
        **{**fields.forcing.__dict__, "ice_melt_gain": fields.forcing.ice_contrast}
    )
    ice_legacy = sea_ice.climate_grid_balance(
        w, fields.lat_deg, fields.ocean_temperature_c, fields.is_ocean, forcing=legacy_forcing,
    )
    assert np.any(ice_new.perennial_cover != ice_legacy.perennial_cover)
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 220, 122, None)
    assert snap is not None
    assert snap.ice_contrast == float(fields.forcing.resolved_ice_melt_gain)
    seen_ice_contrasts = []
    orig_render_snap = _render_rust.render_snapshot

    def _spy_render_snap(snap_arg, *args, **kw):
        seen_ice_contrasts.append(snap_arg.ice_contrast)
        return orig_render_snap(snap_arg, *args, **kw)

    monkeypatch.setattr(_render_rust, "render_snapshot", _spy_render_snap)
    for view in ("combined", "biome", "elevation"):
        png = render_image.render_png(w, "behrmann", view, 220, 122, None)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert seen_ice_contrasts == [float(fields.forcing.resolved_ice_melt_gain)] * 3


def test_cached_kdtree_matches_uncached_bit_for_bit():
    from dataclasses import replace

    from app import node_sampling

    w = stepped_world(seed=7, steps=1)
    climate.compute_climate_cached(w)
    for view in ("combined", "biome", "elevation"):
        snap = _render_rust.build_render_snapshot(w, "behrmann", view, 160, 90, None)
        assert snap is not None
        assert snap.points_tree is not None
        png_cached, rgb_cached = _render_rust.render_snapshot(snap, want_png=True, want_rgb=True)
        snap_uncached = replace(snap, points_tree=None, hydro_tree=None)
        png_uncached, rgb_uncached = _render_rust.render_snapshot(snap_uncached, want_png=True, want_rgb=True)
        assert png_cached == png_uncached
        assert rgb_cached is not None and rgb_uncached is not None
        np.testing.assert_array_equal(rgb_cached, rgb_uncached)

    # Also verify mismatched hydro_points with cached hydro_tree matches uncached build.
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None and w.hydrology_cache is not None
    hydro_tree = node_sampling.snapshot_tree(w.hydrology_cache)._native
    snap_sep_cached = replace(
        snap,
        hydro_points_same=False,
        hydro_points=np.array(w.hydrology_cache.points, dtype=np.float64, copy=True),
        hydro_tree=hydro_tree,
    )
    snap_sep_uncached = replace(snap_sep_cached, hydro_tree=None)
    png_a, rgb_a = _render_rust.render_snapshot(snap_sep_cached, want_png=True, want_rgb=True)
    png_b, rgb_b = _render_rust.render_snapshot(snap_sep_uncached, want_png=True, want_rgb=True)
    assert png_a == png_b
    np.testing.assert_array_equal(rgb_a, rgb_b)


def test_cached_kdtree_length_mismatch_raises():
    from dataclasses import replace

    from app.spatial_index import SpatialIndex

    w = stepped_world(seed=7, steps=1)
    climate.compute_climate_cached(w)
    wrong_tree = SpatialIndex(np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float64))._native
    for view in ("combined", "elevation"):
        snap = _render_rust.build_render_snapshot(w, "behrmann", view, 120, 68, None)
        assert snap is not None
        with pytest.raises(ValueError, match="points_tree length does not match points"):
            _render_rust.render_snapshot(replace(snap, points_tree=wrong_tree), want_png=False, want_rgb=True)
        if w.hydrology_cache is not None:
            bad_hydro = replace(
                snap,
                hydro_points_same=False,
                hydro_points=np.array(w.hydrology_cache.points, dtype=np.float64, copy=True),
                hydro_tree=wrong_tree,
            )
            with pytest.raises(ValueError, match="hydro_tree length does not match points"):
                _render_rust.render_snapshot(bad_hydro, want_png=False, want_rgb=True)


def test_compute_hillshade_rs_validates_and_matches_unindexed():
    from app import node_sampling, plates

    rust = _render_rust._rust
    w = stepped_world(seed=7, steps=1)
    all_points, all_elevation, _ = plates.collect_all_points(w.plates)
    all_points = np.ascontiguousarray(all_points, dtype=np.float64)
    all_elevation = np.ascontiguousarray(all_elevation, dtype=np.float64)
    glac = np.ascontiguousarray(plates.collect_all_glacier_depth(w.plates), dtype=np.float64)
    cdepth = np.ascontiguousarray(plates.collect_all_channel_depth(w.plates), dtype=np.float64)
    cwidth = np.ascontiguousarray(plates.collect_all_channel_width(w.plates), dtype=np.float64)
    tree = node_sampling.cached_node_position_tree(w, all_points)._native

    with_idx = rust.compute_hillshade_rs(all_points, all_elevation, glac, cdepth, cwidth, tree)
    without_idx = rust.compute_hillshade_rs(all_points, all_elevation, glac, cdepth, cwidth, None)
    np.testing.assert_array_equal(with_idx, without_idx)

    with pytest.raises(ValueError, match="point array length mismatch"):
        rust.compute_hillshade_rs(all_points, all_elevation[:-1], glac, cdepth, cwidth, tree)
    with pytest.raises(ValueError, match="index length mismatch"):
        bad_tree = node_sampling.SpatialIndex(all_points[:-1])._native
        rust.compute_hillshade_rs(all_points, all_elevation, glac, cdepth, cwidth, bad_tree)


def test_biome_grid_node_indices_validates_and_matches_unindexed():
    from dataclasses import replace

    from app import node_sampling, plates

    rust = _render_rust._rust
    w = stepped_world(seed=7, steps=1)
    climate.compute_climate_cached(w)
    all_points, _, _ = plates.collect_all_points(w.plates)
    all_points = np.ascontiguousarray(all_points, dtype=np.float64)
    tree = node_sampling.cached_node_position_tree(w, all_points)._native
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 120, 68, None)
    assert snap is not None

    with_idx = rust.compute_biome_grid_node_indices_rs(snap.grid_h, snap.grid_w, all_points, tree)
    without_idx = rust.compute_biome_grid_node_indices_rs(snap.grid_h, snap.grid_w, all_points, None)
    np.testing.assert_array_equal(with_idx, without_idx)

    with pytest.raises(ValueError, match="grid_h and grid_w must be positive"):
        rust.compute_biome_grid_node_indices_rs(0, snap.grid_w, all_points, tree)
    with pytest.raises(ValueError, match="biome_grid_node_indices length"):
        _render_rust.render_snapshot(
            replace(snap, biome_grid_node_indices=with_idx[:-1]), want_png=False, want_rgb=True,
        )
    oob = np.array(with_idx, copy=True)
    oob[0] = len(all_points)
    with pytest.raises(ValueError, match="out-of-range node index"):
        _render_rust.render_snapshot(
            replace(snap, biome_grid_node_indices=oob), want_png=False, want_rgb=True,
        )
