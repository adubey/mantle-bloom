from pathlib import Path
import sys

import numpy as np

from app import geometry, lithosphere

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin" / "debug"))
import build_earth_save  # noqa: E402


def test_sample_equirectangular_bilinear_handles_wrap_and_poles():
    h, w = 18, 36
    # Linear gradient in latitude (-90..+90) and constant in longitude.
    lat_centers = 90.0 - (np.arange(h) + 0.5) * 180.0 / h
    grid = np.broadcast_to(lat_centers[:, None], (h, w)).astype(np.float32)

    pts = geometry.latlon_to_xyz(
        np.radians(np.array([90.0, 0.0, -90.0, 25.0, 25.0])),
        np.radians(np.array([0.0, 179.9, -180.0, -179.9, 179.9])),
    )
    vals = build_earth_save.sample_equirectangular_bilinear(grid, pts)
    assert np.isclose(vals[0], lat_centers[0], atol=1e-4)
    assert np.isclose(vals[1], 0.0, atol=1e-4)
    assert np.isclose(vals[2], lat_centers[-1], atol=1e-4)
    assert np.isclose(vals[3], vals[4], atol=1e-4)


def test_isostatic_column_for_elevation_round_trips_land_and_trenches():
    land_targets = np.array([-200.0, 0.0, 200.0, 2500.0, 7500.0])
    hc_c, hm_c = build_earth_save.isostatic_column_for_elevation(land_targets, "continental")
    z_c = lithosphere.isostatic_elevation(hc_c, hm_c, lithosphere.RHO_CONTINENTAL_CRUST)
    assert np.allclose(z_c, land_targets, atol=1.0)
    assert np.all(hc_c >= lithosphere.MIN_CRUSTAL_THICKNESS_M)
    assert np.all(hc_c <= lithosphere.MAX_CRUSTAL_THICKNESS_M)

    ocean_targets = np.array([-10500.0, -6000.0, -4500.0, -2500.0, -200.0, 1000.0])
    hc_o, hm_o = build_earth_save.isostatic_column_for_elevation(ocean_targets, "oceanic")
    z_o = lithosphere.isostatic_elevation(hc_o, hm_o, lithosphere.RHO_OCEANIC_CRUST)
    assert np.allclose(z_o, ocean_targets, atol=1.0)
    assert np.all(hc_o >= lithosphere.MIN_CRUSTAL_THICKNESS_M)
    assert np.all(hc_o <= lithosphere.MAX_CRUSTAL_THICKNESS_M)
    assert np.all(hm_o >= lithosphere.MIN_MANTLE_LITHOSPHERE_THICKNESS_M)
    assert np.all(hm_o <= lithosphere.MAX_MANTLE_LITHOSPHERE_THICKNESS_M)


def test_import_rejects_shelves_but_keeps_an_enclosed_deep_basin():
    bed = np.array([-500., -501., -600., -200., 3000.])
    surface = np.array([300., 300., 100., 2., 3004.])
    ocean = np.array([True, True, False, True, False])
    np.testing.assert_array_equal(build_earth_save.import_columns(bed, bed, surface, ocean), [800., 0., 700., 0., 0.])


def test_capped_airy_column_does_not_turn_bare_rock_into_ice():
    source = np.full(3, 5000.)
    hc, hm = build_earth_save.isostatic_column_for_elevation(source, "oceanic")
    bed = lithosphere.isostatic_elevation(hc, hm, lithosphere.RHO_OCEANIC_CRUST)
    assert np.all(bed < source - 5.)
    surface = source + [0., 5., 20.]
    ice = build_earth_save.import_columns(bed, source, surface, bed < 0.)
    np.testing.assert_array_equal(ice, [0., 0., 20.])
