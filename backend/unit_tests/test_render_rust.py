"""Rust map rendering against the all-Python reference: pixel parity, input validation,
constants and fallback when the extension is missing or disabled (#1039). Snapshot
construction, animation and routes have their own files (#1184)."""

from __future__ import annotations

import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from app import _render_rust, geometry, persistence, render_image
from app.hydroclimate import biomes, climate, sea_ice
from app.world import generate_world

from .render_fixtures import decode_png, force_python, stepped_world

# These render and read the climate, so they run with climate and biomes stepping (the
# suite default is off, see conftest.py; GitHub #1295).
pytestmark = pytest.mark.usefixtures("climate_on")


def test_rust_render_extension_available():
    assert _render_rust.RUST_AVAILABLE is True
    assert _render_rust.render_pool_threads() >= 1


@pytest.mark.parametrize("projection", ["behrmann", "eckert4", "globe"])
@pytest.mark.parametrize("view", ["combined", "biome"])
@pytest.mark.parametrize("rotated", [False, True])
def test_alpha_id_channel_bit_exact_parity(monkeypatch, projection, view, rotated):
    w = stepped_world(seed=11, steps=2, mutate=True)
    # Inject a visible lake, an inland sea, and a glacier so all ID codes are exercised.
    if w.hydrology_cache is not None and len(w.hydrology_cache.points) > 20:
        land_nodes = np.flatnonzero(~w.hydrology_cache.is_ocean)
        if len(land_nodes) >= 6:
            plate = w.plates[0]
            n0 = min(plate.node_count(), 6)
            ld = plate._field_storage("lake_depth").copy()
            ld[:n0] = 50.0
            plate.set_fields_on_plate(lake_depth=ld)
            w.hydrology_cache.is_sea[land_nodes[0]] = True

    rot = (
        geometry.rotation_matrix(np.array([0.3, 0.7, 0.2]), 0.65)
        if rotated
        else np.eye(3)
    )
    rust_bytes = render_image.render_png(w, projection, view, 440, 244, rot)
    force_python(monkeypatch)
    py_bytes = render_image.render_png(w, projection, view, 440, 244, rot)

    rust_rgba = decode_png(rust_bytes)
    py_rgba = decode_png(py_bytes)
    assert rust_rgba.shape == (244, 440, 4)
    assert py_rgba.shape == (244, 440, 4)
    np.testing.assert_array_equal(rust_rgba[:, :, 3], py_rgba[:, :, 3])


@pytest.mark.parametrize("projection", ["behrmann", "eckert4", "globe"])
@pytest.mark.parametrize("view", ["combined", "biome", "elevation"])
def test_rgb_visual_parity(monkeypatch, projection, view):
    w = stepped_world(seed=17, steps=2)
    rot = geometry.rotation_matrix(np.array([0.0, 1.0, 0.2]), 0.4)
    kwargs = {}
    if view == "elevation":
        kwargs = {"show_mountains": True, "show_plains_plateaus": True}
    rust_img = decode_png(render_image.render_png(w, projection, view, 440, 244, rot, **kwargs))
    force_python(monkeypatch)
    py_img = decode_png(render_image.render_png(w, projection, view, 440, 244, rot, **kwargs))

    rust_rgb = rust_img[:, :, :3].astype(np.int16)
    py_rgb = py_img[:, :, :3].astype(np.int16)
    diff = np.abs(rust_rgb - py_rgb)
    mean_abs = float(diff.mean())
    p99 = float(np.percentile(diff, 99.0))
    assert mean_abs <= 1.5, f"{projection}/{view} mean abs diff {mean_abs}"
    assert p99 <= 5.0, f"{projection}/{view} p99 diff {p99}"


def test_sea_ice_toggles_parity(monkeypatch):
    w = stepped_world(seed=5, steps=2)
    for smooth, soft in [(True, False), (False, True), (False, False)]:
        rust_img = decode_png(
            render_image.render_png(
                w, "behrmann", "combined", 320, 180, None,
                smooth_sea_ice=smooth, soft_sea_ice_edge=soft,
            )
        )
        with monkeypatch.context() as python_only:
            force_python(python_only)
            py_img = decode_png(
                render_image.render_png(
                    w, "behrmann", "combined", 320, 180, None,
                    smooth_sea_ice=smooth, soft_sea_ice_edge=soft,
                )
            )
        np.testing.assert_array_equal(rust_img[:, :, 3], py_img[:, :, 3])
        assert float(np.abs(rust_img[:, :, :3].astype(int) - py_img[:, :, :3].astype(int)).mean()) <= 1.5


def test_disable_rust_env_falls_back_cleanly(tmp_path):
    # The world is generated here, with Rust, and only loaded and rendered in the Rust-disabled
    # child. Generating inside the child ran the whole seasonal moisture solve in pure Python
    # (131 s, and slower with each moisture change, #1184), which is not what this test is about:
    # it checks that the adapters report unavailable and the render path still produces a PNG.
    save = tmp_path / "world.bloom"
    save.write_bytes(
        persistence.save_world_bytes(
            generate_world(seed=1, num_plates=4, node_density=0.5, climate_density=0.5, fluid_density=0.5)
        )
    )
    env = os.environ.copy()
    env["MANTLE_BLOOM_DISABLE_RUST"] = "1"
    code = (
        "import sys; "
        "from app import _render_rust, render_image, persistence; "
        "from app.hydroclimate import _biomes_rust, _spill_path_rust, hydrology; "
        "assert _render_rust.RUST_AVAILABLE is False; "
        "assert _biomes_rust.RUST_AVAILABLE is False; "
        "assert _spill_path_rust.RUST_AVAILABLE is False; "
        "assert hydrology._spill_path_can_use_rust() is False; "
        "w = persistence.load_world_bytes(open(sys.argv[1], 'rb').read()); "
        "b = render_image.render_png(w, 'behrmann', 'combined', 120, 68); "
        "assert b[:8] == b'\\x89PNG\\r\\n\\x1a\\n'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code, str(save)],
        cwd=os.path.dirname(os.path.dirname(__file__)),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_render_entrypoints_validate_inputs_without_panicking():
    rust = _render_rust._rust
    assert rust is not None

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
    assert rust is not None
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


def test_stale_rust_module_missing_render_exports_falls_back_cleanly(caplog):
    assert _render_rust._resolve_rust_module(_render_rust._rust) is _render_rust._rust
    with caplog.at_level("WARNING", logger=_render_rust.__name__):
        resolved = _render_rust._resolve_rust_module(SimpleNamespace(step_ice=object()))
    assert resolved is None
    assert "bin/build_rust.py" in caplog.text


def test_nondefault_forcing_render_parity(monkeypatch):
    w = stepped_world(seed=11, steps=1, mutate=True)
    w.solar_multiplier = 1.3
    w.greenhouse_optical_depth = 0.9
    w.star_temperature_k = 4500.0
    w.atmosphere_pressure_bar = 0.8
    w.year_length_earth_years = 1.5
    w.obliquity_wobble_deg = 5.0
    w.obliquity_wobble_period_years = 1000.0
    climate.publish_climate(w, climate.compute_climate(w, *climate.grid_dimensions(w.climate_density)))
    rust_img = decode_png(render_image.render_png(w, "behrmann", "combined", 220, 122, None))
    force_python(monkeypatch)
    py_img = decode_png(render_image.render_png(w, "behrmann", "combined", 220, 122, None))
    np.testing.assert_array_equal(rust_img[:, :, 3], py_img[:, :, 3])
    diff = np.abs(rust_img[:, :, :3].astype(np.int16) - py_img[:, :, :3].astype(np.int16))
    assert float(diff.mean()) <= 1.5


@pytest.mark.parametrize("year_length", [0.3, 4.0])
def test_nondefault_year_length_sea_ice_render_parity(monkeypatch, year_length):
    from dataclasses import replace

    from app import planet

    w = stepped_world(seed=11, steps=1, mutate=True)
    w.year_length_earth_years = year_length
    climate.publish_climate(w, climate.compute_climate(w, *climate.grid_dimensions(w.climate_density)))
    # Pin SST across the global ocean to a threshold band where P=1 and P!=1 disagree.
    cc = w.climate_cache
    heating = climate.compute_heating_index(cc.lat_deg, cc.forcing.effective_axial_tilt_deg, 1.0)
    ocean_base = planet.scale_radiative_temperature_c(
        climate.WATER_TEMP_MIN_C + climate.WATER_TEMP_RANGE_C * heating[:, None],
        cc.forcing.radiative_factor,
    )
    land_base = planet.scale_radiative_temperature_c(
        climate.LAND_TEMP_MIN_C + climate.LAND_TEMP_RANGE_C * heating[:, None],
        cc.forcing.radiative_factor,
    )
    cc.ocean_temperature_c = np.full_like(cc.ocean_temperature_c, -1.5) - (land_base - ocean_base)

    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 220, 122, None)
    assert snap.year_length_earth_years == pytest.approx(year_length)
    rust_img = decode_png(render_image.render_png(w, "behrmann", "combined", 220, 122, None))

    # Non-vacuity guard: Rust rendered at P=1 must differ from Rust rendered at the test's P.
    w_p1 = stepped_world(seed=11, steps=1, mutate=True)
    w_p1.year_length_earth_years = year_length
    w_p1.climate_cache = replace(cc, forcing=replace(cc.forcing, year_length_earth_years=1.0))
    rust_p1 = decode_png(render_image.render_png(w_p1, "behrmann", "combined", 220, 122, None))
    assert not np.array_equal(rust_img[:, :, :3], rust_p1[:, :, :3])

    force_python(monkeypatch)
    py_img = decode_png(render_image.render_png(w, "behrmann", "combined", 220, 122, None))
    np.testing.assert_array_equal(rust_img[:, :, 3], py_img[:, :, 3])
    diff = np.abs(rust_img[:, :, :3].astype(np.int16) - py_img[:, :, :3].astype(np.int16))
    assert float(diff.mean()) <= 1.5


def test_render_snapshot_reads_year_length_from_forcing_not_world():
    from dataclasses import replace

    w = stepped_world(seed=11, steps=1, mutate=True)
    w.year_length_earth_years = 4.0
    w.climate_cache.forcing = replace(w.climate_cache.forcing, year_length_earth_years=0.5)
    snap = _render_rust.build_render_snapshot(w, "behrmann", "combined", 220, 122, None)
    assert snap.year_length_earth_years == pytest.approx(0.5)


def test_eccentric_orbit_falls_back_to_python_renderer():
    from dataclasses import replace

    w = stepped_world(seed=11, steps=1, mutate=True)
    assert _render_rust.snapshot_eligible(w) is True
    assert _render_rust.build_render_snapshot(w, "behrmann", "combined", 220, 122, None) is not None
    # Cached forcing with eccentricity > 0 disables Rust mid-animation even if world.eccentricity is 0.
    w.climate_cache = replace(
        w.climate_cache, forcing=replace(w.climate_cache.forcing, eccentricity=0.1, perihelion_sin_mean=1.0),
    )
    assert _render_rust.snapshot_eligible(w) is False
    assert _render_rust.build_render_snapshot(w, "behrmann", "combined", 220, 122, None) is None
