"""Unit tests for bin/debug/probe_1451_grounding.py classification and validation helpers."""

import importlib.util
from pathlib import Path

import numpy as np
import pytest

_PROBE_PATH = Path(__file__).resolve().parents[2] / "bin" / "debug" / "probe_1451_grounding.py"
_SPEC = importlib.util.spec_from_file_location("probe_1451_grounding", _PROBE_PATH)
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)


def test_classify_bathymetry_bins_are_disjoint_and_sum_to_total():
    wd = np.array([100.0, 200.0, 350.0, 500.0, 750.0, 3000.0, 0.0])
    ocean = np.array([True, True, True, True, True, True, False])
    area = np.array([1e6, 2e6, 3e6, 4e6, 5e6, 6e6, 9e6])
    lat = np.array([70.0, 0.0, -65.0, 62.0, -70.0, 10.0, 0.0])
    gd = np.array([10.0, 0.0, 50.0, 20.0, 0.0, 100.0, 500.0])
    out = probe.classify_bathymetry(wd, ocean, area, lat, gd)
    assert out["total_ocean_km2"] == pytest.approx(21.0)
    assert out["bin_area_residual_km2"] == pytest.approx(0.0)
    assert out["bins"]["0_200m"]["global_area_km2"] == pytest.approx(3.0)
    assert out["bins"]["200_500m"]["global_area_km2"] == pytest.approx(7.0)
    assert out["bins"]["500_1000m"]["global_area_km2"] == pytest.approx(5.0)
    assert out["bins"]["gt_1000m"]["global_area_km2"] == pytest.approx(6.0)
    assert out["removed_500_4585_km2"] == pytest.approx(11.0)


def test_summarize_field_uses_unloaded_bed_and_separates_shelf_from_deep():
    # Node 0: land (+200 m). Node 1: shelf (loaded -400 m, defl +50 m -> unloaded -450 m).
    # Node 2: deep (loaded -400 m, defl +200 m -> unloaded -600 m).
    gd = np.array([100.0, 600.0, 800.0])
    th = np.array([100.0, 600.0, 800.0])
    cov = np.array([1.0, 0.5, 1.0])
    elev = np.array([200.0, -400.0, -400.0])
    defl = np.array([0.0, 50.0, 200.0])
    ocean = np.array([False, True, True])
    area = np.array([1e9, 2e9, 4e9])
    lat = np.array([-70.0, -70.0, 0.0])
    lon = np.array([0.0, 0.0, 0.0])
    s = probe.summarize_field(gd, th, cov, elev, defl, 0.0, ocean, area, lat, lon)
    assert s["land_vol_km3"] == pytest.approx(100.0)
    assert s["shelf_vol_km3"] == pytest.approx(1200.0)
    assert s["deep_ocean_vol_km3"] == pytest.approx(3200.0)
    assert s["tropical_deep_vol_km3"] == pytest.approx(3200.0)
    assert s["polar_shelf_grounded_covered_km2"] == pytest.approx(1000.0)
    assert s["polar_shelf_occupied_area_km2"] == pytest.approx(2000.0)


def test_check_finite_nonneg_rejects_bad_inputs():
    with pytest.raises(ValueError, match="nonfinite"):
        probe.check_finite_nonneg("x", np.array([1.0, np.nan]))
    with pytest.raises(ValueError, match="negative"):
        probe.check_finite_nonneg("x", np.array([1.0, -0.1]))
