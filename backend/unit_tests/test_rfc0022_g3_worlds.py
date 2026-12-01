"""Regression checks for the RFC 0022 tuning diagnostic (#1093)."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np
import pytest
from scipy.sparse import csr_matrix

from app.geometry import latlon_to_xyz
from app.healpix_grid import build

SCRIPT = Path(__file__).resolve().parents[2] / "bin/debug/rfc0022_g3_worlds.py"
SPEC = spec_from_file_location("rfc0022_g3_worlds", SCRIPT)
g3 = module_from_spec(SPEC)
SPEC.loader.exec_module(g3)


def test_transect_samples_the_actual_windward_and_lee_slopes():
    grid = build(64)
    crest = int(grid.ang2pix(np.array([1.35]), np.array([-0.28]))[0])
    longitude = grid.lon_rad[crest]
    land = np.zeros(grid.npix, dtype=bool)
    land[crest] = True
    terrain = np.zeros(grid.npix)
    terrain[crest] = 1800.0
    east = g3.geographic_basis(grid.world_xyz, grid.lon_rad)[0]
    # At this isolated crest the prescribed eastward wind sees 800 mm/yr
    # upstream and 200 mm/yr downstream, independent of the solver.
    rain = np.where(grid.lon_rad < longitude, 800.0, 200.0)
    result = g3._transect_metrics(grid, terrain, land, 5.0 * east, rain)
    assert result["eligible_transects"] == 1
    assert result["windward_wetter_fraction"] == 1.0
    assert result["median_windward_minus_lee_mm_yr"] == 600.0
    assert result["downwind_profile_mm_yr"] == [200.0] * 3
    assert g3._pixels_at_xyz(grid, latlon_to_xyz(grid.lat_rad[crest], longitude)) == crest


def test_sst_projection_uses_wet_overlap_and_falls_back_to_wet_sample():
    experiment = g3.WorldExperiment.__new__(g3.WorldExperiment)
    experiment.fine = experiment.coarse = object()
    experiment.ocean = np.array([[True, False, True]])
    experiment.sst_overlap = csr_matrix([[1.0, 3.0, 0.0], [0.0, 2.0, 0.0], [1.0, 0.0, 3.0]])
    experiment.sst_weights = np.array([1.0, 0.0, 4.0])
    experiment.sst_fallback = np.array([False, True, False]), np.array([2])
    result = experiment._project_sst(np.array([[24.0, np.nan, 16.0]]))
    np.testing.assert_allclose(result, [24.0, 16.0, 18.0])


def test_saturation_column_scales_with_mixing_depth():
    temperature = np.array([0.0, 25.0])
    baseline = g3.saturation_column(temperature)
    assert g3.saturation_column(temperature, 3000.0) == pytest.approx(1.5 * baseline)
    assert g3.saturation_column(temperature, 1500.0) == pytest.approx(0.75 * baseline)


def test_missing_terrain_and_currents_are_unscored():
    metrics = {
        "windward_wetter_fraction": None,
        "median_windward_minus_lee_mm_yr": None,
        "equatorial_subtropical_ratio": 2.0,
        "interior_coast_ratio": None,
        "region_mean_mm_yr": {"polar_land": None},
        "matched_boundary_currents": [],
        "global_min_mm_yr": 2.0,
        "global_max_mm_yr": 4000.0,
    }
    checks = g3._fidelity_checks(metrics)
    assert checks["rain_shadow_fallback"] is None
    assert checks["interior_fallback"] is None
    assert checks["polar_land"] is None
    assert checks["western_eastern_boundary"] is None
    assert checks["equatorial_subtropical"] is True
    assert checks["dynamic_range"] is True


def test_recycling_is_bounded_and_zero_for_desert_and_tundra():
    codes = ["Af", "Cfb", "Aw", "BWh", "ET"]
    ids = np.array([g3.biomes.koppen_index(code) for code in codes])
    np.testing.assert_allclose(g3._recycling_fractions(ids), [0.30, 0.18, 0.07, 0.0, 0.0])


def test_broad_thermal_smoother_preserves_a_constant_field():
    grid = build(32)
    smooth = g3._thermal_smoother(grid, 8)
    np.testing.assert_allclose(smooth(np.full(grid.npix, 24.0)), 24.0, atol=1e-12)


def test_coverage_keeps_unscored_worlds_separate_from_failures():
    cases = [
        {"density": 1, "fidelity_checks": {"polar_land": True}},
        {"density": 1, "fidelity_checks": {"polar_land": None}},
        {"density": 4, "fidelity_checks": {"polar_land": False}},
    ]
    assert g3._coverage(cases) == {
        "1": {"polar_land": {"pass": 1, "fail": 0, "unscored": 1}},
        "4": {"polar_land": {"pass": 0, "fail": 1, "unscored": 0}},
    }


def test_zonal_temperature_does_not_create_anomalous_pressure_gradients():
    grid = build(32)
    rings = g3._latitude_rings(grid.lat_rad)
    temperature = 20 - 40 * np.sin(grid.lat_rad)**2
    anomaly = temperature - g3._zonal_mean(temperature, rings)
    np.testing.assert_allclose(anomaly, 0, atol=1e-12)


def test_masked_zonal_mean_interpolates_empty_rings():
    rings = g3._latitude_rings(np.array([-0.2, -0.2, 0.0, 0.2, 0.2]))
    values = np.array([10.0, -100.0, -100.0, 20.0, -100.0])
    wet = values > 0
    np.testing.assert_allclose(g3._zonal_mean(values, rings, mask=wet), [10, 10, 15, 20, 20])


def test_local_to_geographic_wind_rotation_matches_cartesian_projection():
    grid = build(32)
    geo_e, geo_n = g3.geographic_basis(grid.world_xyz, grid.lon_rad)
    c, s = g3._wind_basis_rotation(grid, geo_e)
    local_u, local_v = 2.0, -3.0
    wind = local_u * grid.east + local_v * grid.north
    np.testing.assert_allclose(local_u * c + local_v * s, np.sum(wind * geo_e, axis=1), atol=1e-12)
    np.testing.assert_allclose(-local_u * s + local_v * c, np.sum(wind * geo_n, axis=1), atol=1e-12)
