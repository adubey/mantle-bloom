"""Independent area and attribution checks for the #1485 replay."""
from pathlib import Path
import sys

import numpy as np
import pytest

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


def test_late_settlement_still_runs_full_followup():
    assert probe.checkpoint_label(29750, 250, 29750) == "settled"
    assert probe.checkpoint_label(30000, 250, 29750) is None
    assert probe.checkpoint_label(30750, 250, 29750) == "later"
    assert probe.checkpoint_label(30000, 250, None) == "limit"


def test_python_only_change_invalidates_saved_build(tmp_path):
    saved = tmp_path / "start.bloom"
    saved.write_bytes(b"same")
    meta = dict(commit="new", rust="same")
    with pytest.raises(ValueError, match="mismatched build"):
        probe.check_build(saved, meta, dict(commit="old", rust="same", sha256=probe.sha256_file(saved)))


def test_audit_counts_ungrounded_opening_once_and_rejects_deep_closing():
    audit = probe.Audit()
    depth = np.array([10., 10., 800.])
    closing = np.array([0., 0., 800.])
    audit.solve = lambda *args: (closing, None, None)
    # Last bed is 500 m unloaded. First is both floating and deep.
    args = (None, None, np.full(3, 1e9), np.array([-501., -100., -600.]),
            np.array([0., 0., -100.]), 0., depth, None, None, np.ones(3, bool), 100.)
    audit.observe(*args)
    assert audit.losses == {"deep_km3": 10., "flotation_km3": 10.}
    closing[0] = 1.
    with pytest.raises(ValueError, match="deep ocean"):
        audit.observe(*args)


def test_shared_ocean_preserves_both_coastal_estimates(tmp_path):
    from types import SimpleNamespace

    lat = np.array([80., 0., -80.])
    lon = np.array([-90., 90.])
    wet = np.ones((3, 2), bool)
    filled = np.ones((3, 2))
    np.savez(tmp_path / "sea.npz", lat=lat, lon=lon, ocean=wet, fraction=filled, unfilled=0 * filled)
    fields = SimpleNamespace(lat_deg=lat, lon_deg=lon, ocean_temperature_c=filled, is_ocean=wet,
                             biome_ids=np.full(wet.shape, probe.biomes.POLAR_SEA_ICE))
    blocked = np.zeros_like(wet)
    blocked[-1, 0] = True
    for name, y in (("greenland", 80.), ("antarctica", -80.)):
        np.savez(tmp_path / f"{name}.npz", lat=np.array([y]), lon=np.array([90.]), grounded=[False])
    result = probe.sea_snapshot(SimpleNamespace(axial_tilt_deg=23.5, solar_multiplier=1.,
                                               ice_age_period_years=0., elapsed_years=0.),
                                fields, blocked, tmp_path, tmp_path / "map.npz")
    assert result["overlap_cells"] == 1
    assert result["overlap_km2"] == probe.cell_areas_km2(lat, 2)[-1, 0]
    assert result["shared_obs"]["unfilled"]["north"] == [0.] * 3
    assert result["shared_obs"]["coast_filled"]["north"][0] == pytest.approx(
        probe.cell_areas_km2(lat, 2)[0, 0] / 1e6, abs=1e-5)
    assert result["shared_obs"]["coast_filled"]["south"] == [0.] * 3


def test_import_bins_are_disjoint_on_thin_deep_ice():
    raw = np.array([4., 50., 80.])
    columns = probe.import_bins(raw, np.array([-501., -501., -10.]), np.array([0., 0., 80.]))
    columns.pop("raw")
    np.testing.assert_array_equal(sum(columns.values()), raw)
    np.testing.assert_array_equal(sum(c > 0 for c in columns.values()), np.ones(3))


def test_rising_shoreline_separates_floating_and_grounded_samples():
    from types import SimpleNamespace

    h = SimpleNamespace(is_ocean=np.ones(2, bool), glacier_depth=np.array([100., 200.]))
    grounded = probe.ice_sheet.is_grounded(h.glacier_depth, np.full(2, -80.), 20., h.is_ocean)
    marine, floating = probe.wet_columns(h, grounded)
    assert marine.tolist() == [False, True]
    assert floating.tolist() == [True, False]


def test_regional_transfer_removes_snow_and_lake_input():
    from types import SimpleNamespace

    both = np.arange(2)
    body = SimpleNamespace(nodes=both, domain_nodes=both, accumulation_m3=9.)
    ice = SimpleNamespace(bodies=[body], thickness=np.ones(2), covered=np.ones(2))
    forcing = SimpleNamespace(rates=lambda _: (np.array([1., 2.]), np.ones(2), None))
    snow = probe.snowfall(ice, forcing, np.ones(2))
    # 4 units move east, one arrives via a lake in the west and two melt in the east.
    net = probe.net_import(np.array([0., 8.]), snow, np.array([1., 0.]), np.array([0., 2.]), 0.)
    np.testing.assert_array_equal(net, [-4., 4.])


@pytest.mark.parametrize("key", ["probe", "inputs"])
def test_changed_build_wrapper_or_raster_rejects_start(tmp_path, key):
    saved = tmp_path / "start.bloom"
    saved.write_bytes(b"same")
    meta = dict(commit="same", rust="same", probe="same", inputs={"bed": "same"})
    old = dict(meta, sha256=probe.sha256_file(saved))
    old[key] = "changed"
    with pytest.raises(ValueError, match="mismatched build"):
        probe.check_build(saved, meta, old)


def test_reject_nan_and_excess_inventory(monkeypatch):
    from types import SimpleNamespace
    from dataclasses import replace

    ice = probe.ice_sheet.IceLedger(opening_m3=1., closing_m3=1.)
    land = SimpleNamespace(rain_m3=1., meltwater_m3=0., residual_m3=0.)
    water = SimpleNamespace(opening_m3=1., external_input_m3=0., residual_m3=0.)
    hydro = SimpleNamespace(ice=SimpleNamespace(ledger=ice), glacier_depth=np.ones(1),
                            glacier_water_ledger=water, land_water_ledger=land)
    world = SimpleNamespace(hydrology_cache=hydro)
    monkeypatch.setattr(probe, "inventory", lambda w: dict(water_error_m3=2., tolerance_m3=1.))
    with pytest.raises(ValueError, match="inventory"):
        probe.Audit().check(world, np.ones(1))
    hydro.ice.ledger = replace(ice, opening_m3=float("nan"))
    with pytest.raises(ValueError, match="ice budget"):
        probe.Audit().check(world, np.ones(1))


def test_marine_forcing_bias_excludes_floating_and_distinguishes_coast(monkeypatch):
    from types import SimpleNamespace

    xyz = probe.geometry.latlon_to_xyz(np.zeros(3), np.radians([-120., 0., 120.]))
    hydro = SimpleNamespace(points=xyz, glacier_depth=np.array([100., 10., 0.]), is_ocean=np.array([1, 1, 0], bool))
    fields = SimpleNamespace(elevation_m=np.zeros((1, 3)), land_temperature_c=np.full((1, 3), -10.),
                             is_ocean=np.ones((1, 3), bool))
    monkeypatch.setattr(probe.plates, "collect_all_elevation", lambda _: np.zeros(3))
    monkeypatch.setattr(probe.erosion, "sample_climate_at_nodes",
                        lambda *a: SimpleNamespace(temperature_c=np.array([8., 2., -2.])))
    world = SimpleNamespace(hydrology_cache=hydro, plates=[])
    groups = probe.forcing_audit(world, fields, np.ones(3), {"test": np.ones(3, bool)}, np.array([1, 0, 0], bool))
    assert groups["test_marine"]["mean_bias_c"] == 18
    assert groups["test_floating"]["mean_bias_c"] == 12
    assert groups["test_coastal"]["mean_bias_c"] == 8


def test_other_glacier_groups_partition_fractional_cover_without_either_sheet():
    from polar_compare import remaining

    y = np.array([70., -71., 70., 39., -45., 51.])
    x = np.array([-40., -40., -100., 86., -71., 55.])
    result = remaining(y, x, np.array([1., 1., .5, .3, .2, .4]), np.full(6, 10e6))
    assert result == {"north_america": 5., "high_asia": 3., "south": 2., "rest": 4.}


def test_interval_comparison_rejects_new_engine_or_short_followup(tmp_path):
    import json
    from polar_compare import check_pairing

    saved = tmp_path / "start.bloom"
    saved.write_bytes(b"fixture")
    build = dict(commit="123", rust="456", inputs={}, references={}, probe="abc", sha256=probe.sha256_file(saved))
    for dt in (100, 250):
        folder = tmp_path / str(dt)
        folder.mkdir()
        record = dict(**build, interval=dt, start_sha256=build["sha256"],
                      checkpoints={"settled": {"year": 2000}, "later": {"year": 3000}})
        path = folder / "summary.json"
        path.write_text(json.dumps(record))
    check_pairing(tmp_path, tmp_path, build)
    path.write_text(json.dumps(dict(record, rust="789")))
    with pytest.raises(ValueError, match="rust"):
        check_pairing(tmp_path, tmp_path, build)
    record["checkpoints"]["later"]["year"] = 2750
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="follow-up"):
        check_pairing(tmp_path, tmp_path, build)


def test_corrected_regional_snow_weights_exclude_only_the_bare_marine_share():
    from types import SimpleNamespace

    n = probe.ice_sheet.ICE_BODY_MIN_NODES
    idx = np.arange(n)
    body = SimpleNamespace(nodes=idx, domain_nodes=idx, accumulation_m3=n)
    ice = SimpleNamespace(bodies=[body], thickness=np.ones(n), covered=np.full(n, .5))
    forcing = SimpleNamespace(rates=lambda _: (np.ones(n), np.zeros(n), None))
    np.testing.assert_allclose(probe.snowfall(ice, forcing, np.ones(n)), 1.)
    corrected = probe.snowfall(ice, forcing, np.ones(n), ocean=idx == 0)
    assert corrected[0] == pytest.approx(.5 * corrected[1])
    assert corrected.sum() == pytest.approx(n)
