"""Native rendering input validation and model constants (#1039)."""

from __future__ import annotations

import numpy as np
import pytest

from app import _render_rust, render_image
from app.hydroclimate import biomes, climate, sea_ice

from .render_fixtures import stepped_world

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


def test_render_pool_has_workers():
    assert _render_rust.render_pool_threads() >= 1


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
    np.testing.assert_allclose(c["elevation_stop_e"], render_image._ELEVATION_STOP_E)
    np.testing.assert_allclose(c["elevation_stop_rgb"], render_image._ELEVATION_STOP_RGB)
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
