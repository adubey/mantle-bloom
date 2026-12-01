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
