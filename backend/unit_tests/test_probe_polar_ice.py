"""Independent area and attribution checks for the #1485 replay."""
from pathlib import Path
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "bin/debug"))
import probe_polar_ice as probe  # noqa: E402


def test_sheet_domains_and_fractional_margins_do_not_count_volume_twice():
    masks = probe.regions(np.array([70., -71., 70.]), np.array([-40., -40., -100.]))
    assert np.all(sum(masks.values()) == 1)
    totals = probe.land_totals(np.array([4., 2., 1.]) * 1e6, np.array([500., 100., 0.]),
                               np.array([0.25, 1., 0.]), masks)
    assert totals["greenland"] == {"km2": 1., "km3": 2.}
    assert totals["antarctica"] == {"km2": 2., "km3": 0.2}
    assert totals["other"] == {"km2": 0., "km3": 0.}


def test_disentangle_seed_gain_and_overwrite_on_unequal_cells():
    assert probe.changes(np.array([2., 1.]) * 1e9, np.array([500., 0.]), np.full(2, 150.)) == {
        "lost_km3": 700., "gained_km3": 150.,
    }


def test_observed_shelf_and_enclosed_bed_are_not_deep_ocean():
    obs = dict(bed=np.array([-500., -501., -600., -700.]), h=np.full(4, 2000.),
               grounded=np.array([True, True, False, True]), area=np.arange(1., 5.))
    bands = probe.band_totals(obs, np.array([True, True, True, False]))
    assert bands["connected"]["km3"] == [0., 0., 2., 4., 0.]
    assert bands["inland"]["km2"] == [0., 0., 0., 4., 0.]


def test_sea_categories_use_latitude_area_and_exclude_grounded_cells():
    wet = np.array([[True, False], [True, True], [True, True], [True, True]])
    fraction = np.array([[1., 1.], [0.5, 0.2], [0., 0.], [0., 0.]])
    state = probe.sea_ice.SeaIce(fraction, fraction == 1, fraction > 0, fraction, fraction)
    totals = probe.sea_totals(np.array([67.5, 22.5, -22.5, -67.5]), wet, state)
    polar, tropical = np.diff(np.sin(np.radians([0., 45., 90.])))[::-1] * np.pi * 6.371**2
    np.testing.assert_allclose(totals["north"], [polar, polar + tropical, polar + 2*tropical], atol=1e-5)
    assert totals["south"] == [0., 0., 0.]
